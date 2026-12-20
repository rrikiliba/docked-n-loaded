import asyncio
import difflib
import filecmp
import fnmatch
import glob
import itertools
import json
import os
import re
import shutil
import ssl
import subprocess
import time
import urllib.error
import urllib.request
import zlib

# The decky plugin module is provided by decky-loader at runtime.
import decky

# ---------------------------------------------------------------------------
# Paths (must match the constants in docked-n-loaded.py)
# ---------------------------------------------------------------------------

HOME = decky.DECKY_USER_HOME
BASE_DIR = os.path.join(HOME, "Games", "Cachy", "EgpuSettings")
BY_ID_DIR = os.path.join(BASE_DIR, "by-id")
BY_NAME_DIR = os.path.join(BASE_DIR, "by-name")
GLOBAL_CONFIG_FILE = os.path.join(BASE_DIR, "global_settings.json")
SCRIPT_PATH = os.path.join(HOME, "docked-n-loaded.py")
SCRIPT_LAUNCH_PATH = "~/docked-n-loaded.py"  # what goes into the Steam launch options (not expanded)
BUNDLED_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin", "docked-n-loaded.py")

# Communication with docked-n-loaded.py (must match the constants in the script)
EVENTS_FILE = os.path.join(BASE_DIR, "events.jsonl")
HEARTBEAT_FILE = os.path.join(BASE_DIR, ".plugin-alive")

IGPU_FILE = "igpu.conf"
EGPU_FILE = "egpu.conf"
PROFILE_FILES = {"igpu": IGPU_FILE, "egpu": EGPU_FILE}

# Ludusavi manifest cache (hidden folder inside the settings root)
CACHE_DIR = os.path.join(BASE_DIR, ".ludusavi")
MANIFEST_FILE = os.path.join(CACHE_DIR, "manifest.yaml")
INDEX_FILE = os.path.join(CACHE_DIR, "index.json")
META_FILE = os.path.join(CACHE_DIR, "meta.json")
MANIFEST_URL = "https://raw.githubusercontent.com/mtkennerly/ludusavi-manifest/refs/heads/data/data/manifest.yaml"
LOCAL_LUDUSAVI_MANIFESTS = [
    os.path.join(HOME, ".config", "ludusavi", "manifest.yaml"),
    os.path.join(HOME, ".var", "app", "com.github.mtkennerly.ludusavi", "config", "ludusavi", "manifest.yaml"),
]

DEFAULT_GLOBAL_CONFIG = {
    "target_egpu_identifiers": ["RTX 4090", "Radeon RX 7900", "eGPU_String_Here"],
    "show_dialogs": True,
    "notify_on_success": True,
    "env_igpu": {},
    "env_egpu": {},
    "egpu_names": {},
    "external_games": {},
}


# ---------------------------------------------------------------------------
# Small helpers (ported from docked-n-loaded.py)
# ---------------------------------------------------------------------------

# Small time-based cache for things that are expensive to compute and change rarely
_cache = {}


def cached(key, ttl, fn):
    now = time.time()
    hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    value = fn()
    _cache[key] = (now, value)
    return value


def clear_caches():
    _cache.clear()


def valid_app_id(app_id):
    return isinstance(app_id, str) and app_id.isdigit()


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)


def load_json(path):
    """Returns (data, error). error is None on success, 'missing' if the file doesn't exist."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None, "missing"
    except (OSError, json.JSONDecodeError) as e:
        return None, str(e)
    if not isinstance(data, dict):
        return None, "not a JSON object"
    return data, None


def sanitize_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name or "")
    name = re.sub(r"\s+", " ", name).strip().rstrip(".")
    return name


def is_unknown_name(name):
    return not name or name == "Unknown" or name.startswith("Unknown Game")


def ensure_symlink(link_path, target):
    """Creates (or repairs) a directory symlink. Returns (ok, created)."""
    try:
        if os.path.islink(link_path):
            if os.readlink(link_path) == target:
                return True, False
            os.remove(link_path)
        elif os.path.exists(link_path):
            decky.logger.warning(f"Cannot create symlink, a real file/folder is in the way: {link_path}")
            return False, False
        os.symlink(target, link_path, target_is_directory=True)
        decky.logger.info(f"Symlink: {link_path} -> {target}")
        return True, True
    except OSError as e:
        decky.logger.warning(f"Could not create symlink {link_path} -> {target}: {e}")
        return False, False


def next_unknown_name():
    highest = 0
    for entry in os.listdir(BY_NAME_DIR):
        match = re.fullmatch(r"Unknown (\d+)", entry)
        if match:
            highest = max(highest, int(match.group(1)))
    return f"Unknown {highest + 1}"


def update_name_link(game_dir, game_name, app_id):
    """Keeps exactly one by-name symlink pointing at this game's folder. Returns (name, ok, created)."""
    real_dir = os.path.realpath(game_dir)
    existing = []
    for entry in os.listdir(BY_NAME_DIR):
        path = os.path.join(BY_NAME_DIR, entry)
        if os.path.islink(path) and os.path.realpath(path) == real_dir:
            existing.append(entry)

    clean_name = sanitize_name(game_name)
    if is_unknown_name(game_name) or not clean_name:
        desired = next((e for e in existing if re.fullmatch(r"Unknown \d+", e)), None) or next_unknown_name()
    else:
        desired = clean_name
        desired_path = os.path.join(BY_NAME_DIR, desired)
        if os.path.lexists(desired_path) and desired not in existing:
            desired = f"{clean_name} ({app_id})"

    for entry in existing:
        if entry != desired:
            try:
                os.remove(os.path.join(BY_NAME_DIR, entry))
                decky.logger.info(f"Removed stale name link: {entry}")
            except OSError as e:
                decky.logger.warning(f"Could not remove stale link {entry}: {e}")

    target = os.path.relpath(real_dir, os.path.realpath(BY_NAME_DIR))
    ok, created = ensure_symlink(os.path.join(BY_NAME_DIR, desired), target)
    return desired, ok, created


def steam_library_roots():
    """Steam install folders plus every library listed in libraryfolders.vdf (cached for a few seconds)."""
    return cached("roots", 30, _scan_library_roots)


def _scan_library_roots():
    steam_roots = [
        os.path.join(HOME, ".local", "share", "Steam"),
        os.path.join(HOME, ".steam", "steam"),
        os.path.join(HOME, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam"),
    ]
    roots = []
    for steam_root in steam_roots:
        if os.path.isdir(steam_root):
            roots.append(steam_root)
        vdf = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
        try:
            with open(vdf, "r", encoding="utf-8", errors="replace") as f:
                roots.extend(re.findall(r'"path"\s+"([^"]+)"', f.read()))
        except OSError:
            pass
    seen, unique = set(), []
    for r in roots:
        real = os.path.realpath(r)
        if real not in seen:
            seen.add(real)
            unique.append(r)
    return unique


def find_compdata(app_id):
    """Finds the Proton prefix root (compatdata/<AppID>) in any Steam library, or None."""
    return cached(("compdata", str(app_id)), 15, lambda: _find_compdata(app_id))


def _find_compdata(app_id):
    for root in steam_library_roots():
        path = os.path.join(root, "steamapps", "compatdata", str(app_id))
        if os.path.isdir(path):
            return path
    return None


def default_linux_path(app_id, compdata):
    if compdata:
        return os.path.join(compdata, "pfx", "drive_c", "users", "steamuser", "path", "to", "config.ini")
    return f"/path/to/proton/prefix/{app_id}/config.ini"


def expand_path(path):
    path = os.path.expandvars(path)
    if path == "~" or path.startswith("~/"):
        path = HOME + path[1:]
    return path


def resolve_target_file(settings):
    """Real game config path (Linux), or None if unset / still a placeholder."""
    target = settings.get("linux_path")
    if not target or "/path/to/" in target:
        return None
    return expand_path(target)


# ---------------------------------------------------------------------------
# Initialize folder structure
# ---------------------------------------------------------------------------

def ensure_dir(path, done, label):
    if not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
        done.append(label)


def ensure_script(done, warnings):
    """First-time setup: install the bundled script if there is none; otherwise just check it."""
    if not os.path.lexists(SCRIPT_PATH):
        res = do_install_script()
        if res["ok"]:
            done.append(f"installed docked-n-loaded.py ({res.get('mode')})")
        else:
            warnings.append(res["message"])
        return
    if not os.access(SCRIPT_PATH, os.X_OK):
        if os.path.islink(SCRIPT_PATH):
            warnings.append("docked-n-loaded.py is not executable (it is a link to a file I cannot change)")
            return
        try:
            os.chmod(SCRIPT_PATH, os.stat(SCRIPT_PATH).st_mode | 0o111)
            done.append("made docked-n-loaded.py executable")
        except OSError as e:
            warnings.append(f"Could not make docked-n-loaded.py executable: {e}")


def init_game(app_id, name, done, warnings):
    game_dir = os.path.join(BY_ID_DIR, app_id)
    ensure_dir(game_dir, done, f"game folder {app_id}")

    for fname in (IGPU_FILE, EGPU_FILE):
        p = os.path.join(game_dir, fname)
        if not os.path.exists(p):
            open(p, "a").close()
            done.append(fname)

    compdata = find_compdata(app_id)
    settings_path = os.path.join(game_dir, "settings.json")
    settings, err = load_json(settings_path)

    if err == "missing":
        settings = {
            "name": name or "Unknown",
            "windows_path": f"C:\\Path\\To\\{app_id}\\config.ini",
            "linux_path": default_linux_path(app_id, compdata),
            "save_on_exit": False,
            "env_igpu": {},
            "env_egpu": {},
        }
        save_json(settings_path, settings)
        done.append("settings.json")
    elif err:
        warnings.append(f"settings.json is unreadable ({err}); left untouched")
        settings = {"name": name}
    else:
        changed = False
        if name and is_unknown_name(settings.get("name")):
            settings["name"] = name
            changed = True
        if compdata and str(settings.get("linux_path", "")).startswith("/path/to/proton/prefix/"):
            settings["linux_path"] = default_linux_path(app_id, compdata)
            changed = True
        if changed:
            save_json(settings_path, settings)
            done.append("updated settings.json")

    if compdata:
        ok, created = ensure_symlink(os.path.join(game_dir, "compdata"), compdata)
        if created:
            done.append("compdata link")
        elif not ok:
            warnings.append("Could not create the compdata link")
    else:
        warnings.append("Proton prefix not found yet; the launch wrapper links it on first run")

    link_name, ok, created = update_name_link(game_dir, settings.get("name") or name, app_id)
    if created:
        done.append(f"by-name/{link_name}")
    elif not ok:
        warnings.append(f"Could not create the by-name link '{link_name}'")


def do_init(app_id, name):
    clear_caches()
    done, warnings = [], []
    ensure_dir(BASE_DIR, done, "base folder")
    ensure_dir(BY_ID_DIR, done, "by-id/")
    ensure_dir(BY_NAME_DIR, done, "by-name/")
    if not os.path.exists(GLOBAL_CONFIG_FILE):
        save_json(GLOBAL_CONFIG_FILE, DEFAULT_GLOBAL_CONFIG)
        done.append("global_settings.json")
    ensure_script(done, warnings)

    if app_id:
        if not valid_app_id(app_id):
            return {"ok": False, "message": f"Invalid AppID: {app_id}"}
        init_game(app_id, name, done, warnings)

    lines = ["Created: " + ", ".join(done) if done else "Everything was already set up."]
    lines += [f"Warning: {w}" for w in warnings]
    decky.logger.info("init: " + " | ".join(lines))
    return {"ok": True, "message": "\n".join(lines)}


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def profile_info(path):
    if not os.path.isfile(path):
        return {"state": "missing", "size": 0, "modified": None}
    size = os.path.getsize(path)
    if size == 0:
        return {"state": "empty", "size": 0, "modified": os.path.getmtime(path)}
    return {"state": "filled", "size": size, "modified": os.path.getmtime(path)}


def browse_start(compdata, target):
    """Folder for the file browser: (path, source). The current config's folder, else the Proton prefix, else home."""
    if target and os.path.isdir(os.path.dirname(target)):
        return os.path.dirname(target), "config"
    if compdata:
        for sub in (("pfx", "drive_c", "users", "steamuser"), ("pfx", "drive_c"), ()):
            p = os.path.join(compdata, *sub)
            if os.path.isdir(p):
                return p, "prefix"
    return HOME, "home"


def game_status(app_id):
    game_dir = os.path.join(BY_ID_DIR, app_id)
    compdata = find_compdata(app_id)
    start = browse_start(compdata, None)
    g = {
        "folder_exists": os.path.isdir(game_dir),
        "settings_error": None,
        "name": None,
        "linux_path": "",
        "save_on_exit": False,
        "browse_start": start[0],
        "browse_source": start[1],
        "config_state": "unknown",
        "profiles": {mode: profile_info(os.path.join(game_dir, fname)) for mode, fname in PROFILE_FILES.items()},
        "active_profile": None,
    }
    if not g["folder_exists"]:
        return g

    settings, err = load_json(os.path.join(game_dir, "settings.json"))
    if err:
        g["settings_error"] = err
        return g

    g["name"] = settings.get("name")
    g["save_on_exit"] = bool(settings.get("save_on_exit", False))
    target = resolve_target_file(settings)
    if target is not None:
        g["linux_path"] = settings.get("linux_path", "")
        g["browse_start"], g["browse_source"] = browse_start(compdata, target)
    if target is None:
        g["config_state"] = "unset"
    elif not os.path.isfile(target):
        g["config_state"] = "missing"
    elif os.path.getsize(target) == 0:
        g["config_state"] = "empty"
    else:
        g["config_state"] = "ok"
        matches = [
            mode for mode, fname in PROFILE_FILES.items()
            if g["profiles"][mode]["state"] == "filled"
            and filecmp.cmp(target, os.path.join(game_dir, fname), shallow=False)
        ]
        g["active_profile"] = "both" if len(matches) == 2 else matches[0] if matches else "none"
    return g


def do_status(app_id):
    structure_ready = (
        all(os.path.isdir(p) for p in (BASE_DIR, BY_ID_DIR, BY_NAME_DIR))
        and os.path.isfile(GLOBAL_CONFIG_FILE)
    )
    return {
        "base_dir": BASE_DIR,
        "structure_ready": structure_ready,
        "script_path": SCRIPT_PATH,
        "script": script_info(),
        "script_exists": os.path.isfile(SCRIPT_PATH),
        "script_executable": os.access(SCRIPT_PATH, os.X_OK),
        "game": game_status(app_id) if valid_app_id(app_id) else None,
        "manifest": manifest_info(),
    }


# ---------------------------------------------------------------------------
# Save current config as a profile
# ---------------------------------------------------------------------------

def do_save(app_id, mode):
    if mode not in PROFILE_FILES:
        return {"ok": False, "message": f"Unknown profile: {mode}"}
    if not valid_app_id(app_id):
        return {"ok": False, "message": "No game selected."}

    label = "eGPU" if mode == "egpu" else "iGPU"
    game_dir = os.path.join(BY_ID_DIR, app_id)
    if not os.path.isdir(game_dir):
        return {"ok": False, "message": "This game isn't initialized yet. Press Initialize first."}

    settings_path = os.path.join(game_dir, "settings.json")
    settings, err = load_json(settings_path)
    if err:
        return {"ok": False, "message": f"Cannot read settings.json ({err}):\n{settings_path}"}

    target = resolve_target_file(settings)
    if not target:
        return {"ok": False, "message": f"The game's config path isn't set yet. Edit linux_path in:\n{settings_path}"}
    if not os.path.isfile(target):
        return {"ok": False, "message": f"The game's config file does not exist:\n{target}"}
    if os.path.getsize(target) == 0:
        return {"ok": False, "message": f"The game's config file is empty:\n{target}"}

    dest = os.path.join(game_dir, PROFILE_FILES[mode])
    try:
        backup_profile(game_dir, mode)  # keep the profile that is about to be replaced
        shutil.copy2(target, dest)
    except Exception as e:
        decky.logger.error(f"Failed to save {label} profile: {e}")
        return {"ok": False, "message": f"Failed to save {label} profile: {e}"}

    size = os.path.getsize(dest)
    decky.logger.info(f"[{settings.get('name', app_id)}] saved {target} -> {dest} ({size} bytes)")
    return {"ok": True, "message": f"Saved current config as the {label} profile ({size} bytes)."}


# ---------------------------------------------------------------------------
# Ludusavi manifest: download, index, look up
# ---------------------------------------------------------------------------

_index_cache = {"mtime": None, "data": None}


def load_meta():
    data, _ = load_json(META_FILE)
    return data or {}


def manifest_info():
    meta = load_meta()
    return {
        "ready": os.path.isfile(INDEX_FILE),
        "games": meta.get("games", 0),
        "built": meta.get("built"),
        "source": meta.get("source"),
    }


def load_index():
    try:
        mtime = os.path.getmtime(INDEX_FILE)
    except OSError:
        return None
    if _index_cache["mtime"] != mtime:
        data, err = load_json(INDEX_FILE)
        if err:
            return None
        _index_cache.update(mtime=mtime, data=data)
    return _index_cache["data"]


def split_key(s):
    """Splits a YAML 'key: value' line (already lstripped). Returns (key, value) or (None, s)."""
    if s.startswith('"'):
        i = 1
        while i < len(s) and s[i] != '"':
            i += 2 if s[i] == "\\" else 1
        if i >= len(s):
            return None, s
        try:
            key = json.loads(s[: i + 1])
        except ValueError:
            key = s[1:i]
        rest = s[i + 1:].lstrip()
    elif s.startswith("'"):
        i = 1
        while i < len(s):
            if s[i] == "'":
                if s[i + 1:i + 2] == "'":
                    i += 2
                    continue
                break
            i += 1
        if i >= len(s):
            return None, s
        key = s[1:i].replace("''", "'")
        rest = s[i + 1:].lstrip()
    else:
        idx = s.find(": ")
        if idx == -1:
            if not s.endswith(":"):
                return None, s
            return s[:-1], ""
        return s[:idx], s[idx + 2:].strip()
    if not rest.startswith(":"):
        return None, s
    return key, rest[1:].strip()


def unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def build_index(manifest_path):
    """
    Streams the (large) manifest line by line and keeps only Steam games that have a
    'config'-tagged file entry. Returns {steam_id: {name, install, files:[{path, when}]}}.
    The parser relies on the regular block layout the manifest is generated with.
    """
    games = {}
    cur = None
    section = fentry = attr = when_cur = None
    when_indent = 0

    def flush():
        if not cur or not cur["steam"]:
            return
        files = [
            {"path": f["path"], "when": f["when"]}
            for f in cur["files"] if "config" in f["tags"]
        ]
        if not files:
            return
        rec = {"name": cur["name"], "install": cur["install"], "files": files}
        for sid in cur["steam"]:
            games[sid] = rec

    with open(manifest_path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            stripped = line.lstrip(" ")
            if not stripped or stripped.startswith("#"):
                continue
            indent = len(line) - len(stripped)
            is_item = stripped.startswith("- ") or stripped == "-"

            if indent == 0 and not is_item:
                flush()
                name, _ = split_key(stripped)
                cur = {"name": name, "steam": [], "install": [], "files": []} if name else None
                section = fentry = attr = when_cur = None
                continue
            if cur is None:
                continue

            if indent == 2 and not is_item:
                section, _ = split_key(stripped)
                fentry = attr = when_cur = None
                continue

            if section == "steam" and not is_item:
                key, val = split_key(stripped)
                if key == "id" and val.isdigit():
                    cur["steam"].append(val)
            elif section == "id":
                if is_item:
                    item = unquote(stripped[2:])
                    if attr == "steamExtra" and item.isdigit():
                        cur["steam"].append(item)
                else:
                    key, _ = split_key(stripped)
                    attr = key
            elif section == "installDir" and not is_item:
                key, _ = split_key(stripped)
                if key:
                    cur["install"].append(key)
            elif section == "files":
                if not is_item and indent == 4:
                    key, _ = split_key(stripped)
                    if key is None:
                        fentry = None
                        continue
                    fentry = {"path": key, "tags": [], "when": []}
                    cur["files"].append(fentry)
                    attr = when_cur = None
                elif fentry is None:
                    continue
                elif is_item:
                    item = stripped[2:].strip()
                    if attr == "tags":
                        fentry["tags"].append(unquote(item))
                    elif attr == "when":
                        when_cur = {}
                        when_indent = indent
                        fentry["when"].append(when_cur)
                        k, v = split_key(item)
                        if k in ("os", "store"):
                            when_cur[k] = unquote(v)
                else:
                    if attr == "when" and when_cur is not None and indent > when_indent:
                        k, v = split_key(stripped)
                        if k in ("os", "store"):
                            when_cur[k] = unquote(v)
                        continue
                    key, val = split_key(stripped)
                    attr = key
                    when_cur = None
                    if key == "tags" and val.startswith("["):
                        fentry["tags"] += [unquote(x) for x in val.strip("[]").split(",") if x.strip()]
    flush()
    return games


def download_manifest():
    """Downloads the manifest (using the saved ETag). Returns 'downloaded' or 'unchanged'."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    meta = load_meta()
    headers = {"User-Agent": "decky-docked-n-loaded"}
    if meta.get("etag") and meta.get("source") == "github" and os.path.isfile(MANIFEST_FILE):
        headers["If-None-Match"] = meta["etag"]

    contexts = [ssl.create_default_context()]
    for ca in ("/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem"):
        if os.path.isfile(ca):
            contexts.append(ssl.create_default_context(cafile=ca))

    part = MANIFEST_FILE + ".part"
    last_err = None
    for ctx in contexts:
        try:
            req = urllib.request.Request(MANIFEST_URL, headers=headers)
            with urllib.request.urlopen(req, timeout=60, context=ctx) as resp, open(part, "wb") as out:
                shutil.copyfileobj(resp, out, 1 << 20)
                etag = resp.headers.get("ETag")
            os.replace(part, MANIFEST_FILE)
            meta["etag"] = etag
            save_json(META_FILE, meta)
            return "downloaded"
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return "unchanged"
            raise
        except urllib.error.URLError as e:
            last_err = e
            if not isinstance(e.reason, ssl.SSLError):
                raise
        except ssl.SSLError as e:
            last_err = e
        finally:
            if os.path.exists(part):
                os.remove(part)
    raise last_err


def do_update_manifest():
    os.makedirs(CACHE_DIR, exist_ok=True)
    source, src_path, note = "github", MANIFEST_FILE, ""
    try:
        result = download_manifest()
        if result == "unchanged" and os.path.isfile(INDEX_FILE):
            return {"ok": True, "message": f"Manifest is already up to date ({manifest_info()['games']} games)."}
    except Exception as e:
        decky.logger.warning(f"Manifest download failed: {e}")
        local = next((p for p in LOCAL_LUDUSAVI_MANIFESTS if os.path.isfile(p)), None)
        if not local:
            return {"ok": False, "message": f"Download failed: {e}"}
        source, src_path, note = "local Ludusavi", local, f" (download failed: {e})"

    games = build_index(src_path)
    with open(INDEX_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(games, f, separators=(",", ":"))
    os.replace(INDEX_FILE + ".tmp", INDEX_FILE)
    meta = load_meta()
    meta.update(games=len(games), built=time.time(), source="github" if source == "github" else "local")
    save_json(META_FILE, meta)
    _index_cache["mtime"] = None
    decky.logger.info(f"Indexed {len(games)} Steam games with config entries from {src_path}")
    return {"ok": True, "message": f"Manifest ready: {len(games)} Steam games with config locations, from {source}{note}."}


def entry_modes(f):
    """Which path flavours ('windows' = inside the Proton prefix, 'linux' = native) apply to Steam."""
    when = f.get("when") or []
    if not when:
        return ["windows", "linux"]
    modes = []
    for cond in when:
        if cond.get("store") not in (None, "steam"):
            continue
        os_name = cond.get("os")
        if os_name is None:
            modes += ["windows", "linux"]
        elif os_name in ("windows", "linux"):
            modes.append(os_name)
    return list(dict.fromkeys(modes))


def expand_template(tpl, app_id, mode, compdata, libs, install_dirs):
    """Turns a manifest path template into concrete glob patterns for this machine."""
    if mode == "windows":
        if not compdata:
            return []
        drive_c = os.path.join(compdata, "pfx", "drive_c")
        user = os.path.join(drive_c, "users", "steamuser")
        mapping = {
            "<winAppData>": os.path.join(user, "AppData", "Roaming"),
            "<winLocalAppData>": os.path.join(user, "AppData", "Local"),
            "<winLocalAppDataLow>": os.path.join(user, "AppData", "LocalLow"),
            "<winDocuments>": os.path.join(user, "Documents"),
            "<winPublic>": os.path.join(drive_c, "users", "Public"),
            "<winProgramData>": os.path.join(drive_c, "ProgramData"),
            "<winDir>": os.path.join(drive_c, "windows"),
            "<home>": user,
            "<osUserName>": "steamuser",
        }
    else:
        mapping = {
            "<home>": HOME,
            "<xdgData>": os.path.join(HOME, ".local", "share"),
            "<xdgConfig>": os.path.join(HOME, ".config"),
            "<osUserName>": os.path.basename(HOME.rstrip("/")),
        }
    mapping["<storeGameId>"] = str(app_id)
    mapping["<storeUserId>"] = "*"
    for k, v in mapping.items():
        tpl = tpl.replace(k, v)

    choices = {}
    if "<base>" in tpl:
        choices["<base>"] = [os.path.join(lib, "steamapps", "common", d) for lib in libs for d in install_dirs]
    if "<root>" in tpl:
        choices["<root>"] = list(libs)
    if "<game>" in tpl:
        choices["<game>"] = list(install_dirs)
    keys = list(choices)
    out = []
    for combo in itertools.product(*(choices[k] for k in keys)):
        p = tpl
        for k, v in zip(keys, combo):
            p = p.replace(k, v)
        if "<" not in p:  # unresolved placeholder
            out.append(p)
    return out


def ci_glob(pattern, limit=25):
    """Glob that also matches names case-insensitively (Wine prefixes are often inconsistent)."""
    parts = [p for p in pattern.split("/") if p != ""]
    results = []

    def walk(base, idx):
        if len(results) >= limit:
            return
        if idx == len(parts):
            results.append(base)
            return
        part = parts[idx]
        if not any(c in part for c in "*?["):
            cand = os.path.join(base, part)
            if os.path.lexists(cand):
                walk(cand, idx + 1)
                return
        try:
            names = sorted(os.listdir(base))
        except OSError:
            return
        pat = part.replace("**", "*").lower()
        for n in names:
            if fnmatch.fnmatchcase(n.lower(), pat):
                walk(os.path.join(base, n), idx + 1)

    walk("/", 0)
    return results


def deepest_existing_dir(pattern):
    """Deepest existing folder along the literal (non-glob) part of a path pattern, matched case-insensitively."""
    current = "/"
    for part in [p for p in pattern.split("/") if p]:
        if any(c in part for c in "*?["):
            break
        nxt = os.path.join(current, part)
        if not os.path.isdir(nxt):
            try:
                match = next((n for n in sorted(os.listdir(current)) if n.lower() == part.lower()), None)
            except OSError:
                match = None
            if match is None or not os.path.isdir(os.path.join(current, match)):
                break
            nxt = os.path.join(current, match)
        current = nxt
    return current


def do_detect(app_id, capped=True):
    out = {
        "manifest_ready": False, "in_manifest": False, "game_name": None,
        "prefix_found": False, "candidates": [], "auto_filled": None, "browse_start": None,
    }
    index = load_index()
    if index is None:
        return out
    out["manifest_ready"] = True
    entry = index.get(app_id)
    if not entry:
        return out
    out["in_manifest"] = True
    out["game_name"] = entry["name"]

    compdata = find_compdata(app_id)
    out["prefix_found"] = bool(compdata)
    libs = steam_library_roots()

    found, missing, seen = [], [], set()
    for f in entry["files"]:
        for mode in entry_modes(f):
            for pattern in expand_template(f["path"], app_id, mode, compdata, libs,
                                           entry["install"] or [entry["name"]]):
                matches = ci_glob(pattern)
                if matches:
                    for m in matches:
                        if m not in seen:
                            seen.add(m)
                            found.append({"path": m, "found": True,
                                          "kind": "dir" if os.path.isdir(m) else "file"})
                elif pattern not in seen:
                    seen.add(pattern)
                    missing.append({"path": pattern, "found": False, "kind": "file"})
    found.sort(key=lambda c: c["kind"] != "file")

    # Where the file browser should start: a folder Ludusavi points to, preferably inside the Proton prefix
    prefix = os.path.realpath(compdata) + os.sep if compdata else None
    hints = []  # (outside prefix?, missing?, path)
    for c in found:
        d = c["path"] if c["kind"] == "dir" else os.path.dirname(c["path"])
        hints.append((c, False, d))
    for c in missing:
        hints.append((c, True, deepest_existing_dir(c["path"])))
    ranked = sorted(
        ((prefix is None or not (os.path.realpath(d) + os.sep).startswith(prefix), is_missing, d)
         for _c, is_missing, d in hints if d != "/" and os.path.isdir(d)),
        key=lambda h: (h[0], h[1]),
    )
    out["browse_start"] = ranked[0][2] if ranked else None

    out["candidates"] = found[:10] + (missing[:5] if not found else []) if capped else found + (missing if not found else [])
    return out


def detect_and_autofill(app_id):
    """
    Detection, plus: if the game's config path is still unset, exactly one config FILE was found,
    and it lives inside the game's Proton prefix, store it as linux_path.
    """
    det = do_detect(app_id)
    files = [c for c in det["candidates"] if c["found"] and c["kind"] == "file"]
    if len(files) != 1 or not det["prefix_found"]:
        return det
    settings_path = os.path.join(BY_ID_DIR, app_id, "settings.json")
    settings, err = load_json(settings_path)
    if err or resolve_target_file(settings) is not None:
        return det  # not initialized, or the user already has a real path: never overwrite
    prefix = os.path.realpath(find_compdata(app_id))
    found = os.path.realpath(files[0]["path"])
    if not found.startswith(prefix + os.sep):
        return det
    settings["linux_path"] = files[0]["path"]
    save_json(settings_path, settings)
    decky.logger.info(f"[{app_id}] auto-filled linux_path: {files[0]['path']}")
    det["auto_filled"] = files[0]["path"]
    return det


def do_set_path(app_id, path):
    if not valid_app_id(app_id):
        return {"ok": False, "message": "No game selected."}
    game_dir = os.path.join(BY_ID_DIR, app_id)
    settings_path = os.path.join(game_dir, "settings.json")
    settings, err = load_json(settings_path)
    if err == "missing":
        return {"ok": False, "message": "This game isn't initialized yet. Press Initialize first."}
    if err:
        return {"ok": False, "message": f"Cannot read settings.json ({err})"}

    path = (path or "").strip()
    expanded = expand_path(path)
    if not path or not os.path.isabs(expanded):
        return {"ok": False, "message": "Enter an absolute path (or one starting with ~/)."}
    if os.path.isdir(expanded):
        return {"ok": False, "message": "That is a folder. Enter the path of the config file itself."}

    settings["linux_path"] = path
    save_json(settings_path, settings)
    if os.path.isfile(expanded):
        return {"ok": True, "message": f"Config path saved. File found ({os.path.getsize(expanded)} bytes)."}
    return {"ok": True, "message": "Config path saved, but no file exists there (yet)."}



# ---------------------------------------------------------------------------
# Bundled script: install / status
# ---------------------------------------------------------------------------

_version_cache = {}


def parse_version(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    if key not in _version_cache:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                m = re.search(r'^SCRIPT_VERSION\s*=\s*["\']([^"\']+)["\']', f.read(), re.M)
            version = m.group(1) if m else None
        except OSError:
            return None
        if len(_version_cache) > 20:
            _version_cache.clear()
        _version_cache[key] = version
    return _version_cache[key]


def script_info():
    """
    state: missing | linked (symlink to the bundled script) | copy-current | copy-outdated | other
    ('other' = a file/link that isn't from this plugin, e.g. your original script).
    """
    bundled_exists = os.path.isfile(BUNDLED_SCRIPT)
    info = {
        "state": "missing",
        "bundled_exists": bundled_exists,
        "bundled_version": parse_version(BUNDLED_SCRIPT) if bundled_exists else None,
        "installed_version": None,
        "path": SCRIPT_PATH,
        "launch_path": SCRIPT_LAUNCH_PATH,
    }
    if not os.path.lexists(SCRIPT_PATH):
        return info
    info["installed_version"] = parse_version(SCRIPT_PATH)
    if os.path.islink(SCRIPT_PATH):
        same = os.path.realpath(SCRIPT_PATH) == os.path.realpath(BUNDLED_SCRIPT)
        info["state"] = "linked" if same and bundled_exists else "other"
    elif bundled_exists and filecmp.cmp(SCRIPT_PATH, BUNDLED_SCRIPT, shallow=False):
        info["state"] = "copy-current"
    else:
        info["state"] = "copy-outdated" if info["installed_version"] else "other"
    return info


def do_install_script():
    if not os.path.isfile(BUNDLED_SCRIPT):
        return {"ok": False, "message": f"The bundled script is missing from the plugin ({BUNDLED_SCRIPT})."}
    state = script_info()["state"]
    if state in ("linked", "copy-current"):
        return {"ok": True, "mode": state, "message": "docked-n-loaded.py is already up to date."}

    if not os.access(BUNDLED_SCRIPT, os.X_OK):
        try:
            os.chmod(BUNDLED_SCRIPT, os.stat(BUNDLED_SCRIPT).st_mode | 0o111)
        except OSError:
            pass
    can_link = os.access(BUNDLED_SCRIPT, os.X_OK)

    note = ""
    if os.path.lexists(SCRIPT_PATH):
        if os.path.islink(SCRIPT_PATH):
            os.remove(SCRIPT_PATH)
        else:
            bak = SCRIPT_PATH + ".bak"
            if os.path.exists(bak):
                bak += time.strftime("-%Y%m%d%H%M%S")
            os.replace(SCRIPT_PATH, bak)
            note = f" The previous script was saved as {os.path.basename(bak)}."

    if can_link:
        os.symlink(BUNDLED_SCRIPT, SCRIPT_PATH)
        mode = "linked"
        msg = "Installed docked-n-loaded.py (linked to the plugin, so plugin updates apply automatically)."
    else:
        shutil.copy2(BUNDLED_SCRIPT, SCRIPT_PATH)
        os.chmod(SCRIPT_PATH, os.stat(SCRIPT_PATH).st_mode | 0o111)
        mode = "copy"
        msg = ("Installed docked-n-loaded.py as a copy, because the plugin folder is not executable. "
               "Press Install script again after updating the plugin.")
    decky.logger.info(f"install_script: {mode}")
    return {"ok": True, "mode": mode, "message": msg + note}


# ---------------------------------------------------------------------------
# Global settings, GPUs
# ---------------------------------------------------------------------------

def load_global():
    data, err = load_json(GLOBAL_CONFIG_FILE)
    if err == "missing":
        return json.loads(json.dumps(DEFAULT_GLOBAL_CONFIG))
    if err:
        raise RuntimeError(f"Cannot read global_settings.json ({err}); left untouched.")
    return data


def egpu_identifiers(cfg):
    """Non-empty string identifiers; malformed entries are ignored so they cannot match every GPU."""
    raw = cfg.get("target_egpu_identifiers")
    if not isinstance(raw, list):
        return []
    return [i.strip() for i in raw if isinstance(i, str) and i.strip()]


def save_global(cfg):
    os.makedirs(BASE_DIR, exist_ok=True)
    save_json(GLOBAL_CONFIG_FILE, cfg)


def lspci_gpus():
    """GPU lines exactly as docked-n-loaded.py sees them. Returns (lines, error)."""
    exe = shutil.which("lspci") or "/usr/bin/lspci"
    try:
        out = subprocess.run([exe], capture_output=True, text=True, check=True).stdout
    except FileNotFoundError:
        return [], "lspci not found (install pciutils)"
    except subprocess.CalledProcessError as e:
        return [], f"lspci failed: {e}"
    lines = [l for l in out.splitlines()
             if "vga compatible controller" in l.lower() or "3d controller" in l.lower()]
    return lines, None


def gpu_name(line):
    name = line.split(": ", 1)[1] if ": " in line else line
    return re.sub(r"\s*\(rev [0-9a-f]+\)\s*$", "", name).strip()


def suggest_identifier(line, all_lines):
    """Shortest useful text that matches this GPU's line and none of the others."""
    name = gpu_name(line)
    candidates = []
    brackets = re.findall(r"\[([^\]]+)\]", name)
    if brackets:
        candidates.append(brackets[-1])
    candidates.append(name)
    for c in candidates:
        if all(c.lower() not in other.lower() for other in all_lines if other != line):
            return c
    return name


def do_gpus():
    cfg = load_global()
    idents = egpu_identifiers(cfg)
    names = cfg.get("egpu_names") if isinstance(cfg.get("egpu_names"), dict) else {}
    lines, err = lspci_gpus()
    gpus, matched, matched_label = [], None, None
    for line in lines:
        hit = next((i for i in idents if i.lower() in line.lower()), None)
        custom = str(names.get(hit, "")).strip() if hit else ""
        gpus.append({
            "line": line,
            "name": gpu_name(line),
            "is_egpu": hit is not None,
            "identifier": hit or suggest_identifier(line, lines),
            "custom_name": custom,
        })
        if hit and matched is None:
            matched, matched_label = gpu_name(line), custom or None
    return {"gpus": gpus, "identifiers": idents, "docked": matched is not None,
            "matched": matched, "matched_label": matched_label, "error": err}


def do_set_egpu(line, enable):
    lines, err = lspci_gpus()
    if line not in lines:
        return {"ok": False, "message": err or "That GPU is no longer detected. Refresh and try again."}
    cfg = load_global()
    idents = egpu_identifiers(cfg)
    if enable:
        if idents == DEFAULT_GLOBAL_CONFIG["target_egpu_identifiers"]:
            idents = []  # still the untouched placeholder list
        ident = suggest_identifier(line, lines)
        if not any(i.lower() == ident.lower() for i in idents):
            idents.append(ident)
        msg = f"'{ident}' is now treated as an eGPU."
    else:
        removed = [i for i in idents if i.lower() in line.lower()]
        idents = [i for i in idents if i.lower() not in line.lower()]
        names = cfg.get("egpu_names")
        if isinstance(names, dict):
            for i in removed:
                names.pop(i, None)
        msg = f"{gpu_name(line)} is no longer treated as an eGPU."
    cfg["target_egpu_identifiers"] = idents
    names = cfg.get("egpu_names")
    if isinstance(names, dict):  # no names for identifiers that are gone (e.g. the replaced placeholder list)
        cfg["egpu_names"] = {k: v for k, v in names.items() if k in idents}
    save_global(cfg)
    return {"ok": True, "message": msg}


def do_set_egpu_name(line, name):
    """Names an eGPU (shown in the toast at game start). An empty name goes back to the GPU model name."""
    lines, err = lspci_gpus()
    if line not in lines:
        return {"ok": False, "message": err or "That GPU is no longer detected. Rescan and try again."}
    name = " ".join((name or "").split())
    if len(name) > 40:
        return {"ok": False, "message": "Use at most 40 characters."}
    cfg = load_global()
    idents = egpu_identifiers(cfg)
    ident = next((i for i in idents if i.lower() in line.lower()), None)
    if ident is None:
        return {"ok": False, "message": "Mark this GPU as an eGPU first."}
    names = cfg.get("egpu_names") if isinstance(cfg.get("egpu_names"), dict) else {}
    if name:
        names[ident] = name
    else:
        names.pop(ident, None)
    cfg["egpu_names"] = names
    save_global(cfg)
    return {"ok": True, "message": f"The eGPU is shown as '{name}'." if name else "The eGPU name was reset."}


# ---------------------------------------------------------------------------
# Environment variables and per-game options
# ---------------------------------------------------------------------------

ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def clean_env(d):
    return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}


def game_settings_path(app_id):
    return os.path.join(BY_ID_DIR, app_id, "settings.json")


def do_get_env(app_id):
    cfg = load_global()
    out = {"global": {m: clean_env(cfg.get(f"env_{m}")) for m in PROFILE_FILES}, "game": None}
    if valid_app_id(app_id):
        settings, err = load_json(game_settings_path(app_id))
        if not err:
            out["game"] = {m: clean_env(settings.get(f"env_{m}")) for m in PROFILE_FILES}
    return out


def do_set_env(scope, mode, app_id, key, value):
    """value=None removes the variable."""
    if mode not in PROFILE_FILES or scope not in ("global", "game"):
        return {"ok": False, "message": "Invalid environment set."}
    key = (key or "").strip()
    if not ENV_KEY_RE.match(key):
        return {"ok": False, "message": f"'{key}' is not a valid variable name (letters, digits, underscore)."}
    if value is not None and ("\n" in value or "\x00" in value):
        return {"ok": False, "message": "The value must be a single line."}

    field = f"env_{mode}"
    if scope == "global":
        data = load_global()
        path = None
    else:
        if not valid_app_id(app_id):
            return {"ok": False, "message": "No game selected."}
        path = game_settings_path(app_id)
        data, err = load_json(path)
        if err == "missing":
            return {"ok": False, "message": "This game isn't initialized yet. Press Initialize first."}
        if err:
            return {"ok": False, "message": f"Cannot read settings.json ({err})"}

    env = clean_env(data.get(field))
    if value is None:
        env.pop(key, None)
    else:
        env[key] = value
    data[field] = env
    if path:
        save_json(path, data)
    else:
        save_global(data)
    label = "iGPU" if mode == "igpu" else "eGPU"
    return {"ok": True, "message": f"{key} {'removed from' if value is None else 'saved for'} {label} mode."}


def do_set_option(app_id, option, value):
    if option != "save_on_exit":
        return {"ok": False, "message": f"Unknown option: {option}"}
    if not valid_app_id(app_id):
        return {"ok": False, "message": "No game selected."}
    path = game_settings_path(app_id)
    settings, err = load_json(path)
    if err == "missing":
        return {"ok": False, "message": "This game isn't initialized yet. Press Initialize first."}
    if err:
        return {"ok": False, "message": f"Cannot read settings.json ({err})"}
    settings[option] = bool(value)
    save_json(path, settings)
    return {"ok": True, "message": "Save on exit " + ("enabled." if value else "disabled.")}


# ---------------------------------------------------------------------------
# Events from docked-n-loaded.py -> toasts, and the "plugin is alive" heartbeat
# ---------------------------------------------------------------------------

EVENTS_TRIM_BYTES = 256 * 1024


def read_new_events(pos):
    """Returns (new_pos, events). pos=None means 'first look': skip everything already in the file."""
    try:
        size = os.path.getsize(EVENTS_FILE)
    except OSError:
        return (0 if pos is None else pos), []
    if pos is None:
        return size, []
    if size < pos:
        pos = 0
    if size == pos:
        return pos, []
    with open(EVENTS_FILE, "rb") as f:
        f.seek(pos)
        data = f.read()
    end = data.rfind(b"\n")
    if end == -1:
        return pos, []
    events = []
    for raw in data[: end + 1].splitlines():
        try:
            events.append(json.loads(raw.decode("utf-8")))
        except ValueError:
            continue
    return pos + end + 1, events


def write_heartbeat():
    with open(HEARTBEAT_FILE, "w") as f:
        f.write(str(time.time()))


async def watch_events():
    pos, last_beat = None, 0.0
    while True:
        try:
            if os.path.isdir(BASE_DIR):
                now = time.time()
                if now - last_beat >= 10:
                    write_heartbeat()
                    last_beat = now
                pos, events = read_new_events(pos)
                for ev in events:
                    await decky.emit("egpu_event", str(ev.get("level", "info")),
                                     str(ev.get("title", "Docked n Loaded")), str(ev.get("text", "")))
                if pos >= EVENTS_TRIM_BYTES:
                    os.truncate(EVENTS_FILE, 0)
                    pos = 0
        except asyncio.CancelledError:
            raise
        except Exception:
            decky.logger.exception("event watcher error")
        await asyncio.sleep(1)


# ---------------------------------------------------------------------------
# Game list (so the panel does not depend on Steam's internal UI objects)
# ---------------------------------------------------------------------------

SKIP_NAME_PREFIXES = ("Proton", "Steam Linux Runtime", "Steamworks Common Redistributables", "SteamVR")


def do_list_games():
    return cached("games", 30, _scan_games)


def _scan_games():
    """Installed Steam games (from the appmanifest files of every library) plus every game that already has a folder here."""
    games = {}
    for root in steam_library_roots():
        steamapps = os.path.join(root, "steamapps")
        try:
            names = os.listdir(steamapps)
        except OSError:
            continue
        for fn in names:
            m = re.fullmatch(r"appmanifest_(\d+)\.acf", fn)
            if not m:
                continue
            try:
                with open(os.path.join(steamapps, fn), "r", encoding="utf-8", errors="replace") as f:
                    text = f.read(8192)
            except OSError:
                continue
            name_m = re.search(r'"name"\s+"([^"]*)"', text)
            name = name_m.group(1) if name_m else f"App {m.group(1)}"
            if not name.startswith(SKIP_NAME_PREFIXES):
                games[m.group(1)] = name

    initialized = set()
    try:
        entries = os.listdir(BY_ID_DIR)
    except OSError:
        entries = []
    for entry in entries:
        if not entry.isdigit() or not os.path.isdir(os.path.join(BY_ID_DIR, entry)):
            continue
        initialized.add(entry)
        settings, _ = load_json(os.path.join(BY_ID_DIR, entry, "settings.json"))
        name = (settings or {}).get("name")
        if not is_unknown_name(name):
            games[entry] = name
        else:
            games.setdefault(entry, f"App {entry}")

    # Games added by hand (non-Steam shortcuts): listed like any other game
    for k, v in external_map(load_global()).items():
        games[k] = v

    return sorted(
        ({"appid": int(k), "name": v, "initialized": k in initialized} for k, v in games.items()),
        key=lambda g: g["name"].lower(),
    )


# ---------------------------------------------------------------------------
# Logs and uninstall
# ---------------------------------------------------------------------------

def tail_file(path, n=40):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 65536))
            data = f.read()
    except OSError:
        return []
    return data.decode("utf-8", errors="replace").splitlines()[-n:]


def do_logs(n=40):
    return {
        "script": tail_file(os.path.join(BASE_DIR, "egpu_swapper.log"), n),
        "plugin": tail_file(getattr(decky, "DECKY_PLUGIN_LOG", "") or "", n),
    }


def do_remove_game(app_id):
    """Deletes one game's folder (profiles, settings, backups) and its by-name link. The launch option is not touched."""
    game_dir = game_folder(app_id)
    if not game_dir:
        return {"ok": True, "message": "This game has no data to remove."}
    real = os.path.realpath(game_dir)
    try:
        for entry in os.listdir(BY_NAME_DIR):
            link = os.path.join(BY_NAME_DIR, entry)
            if os.path.islink(link) and os.path.realpath(link) == real:
                os.remove(link)
    except OSError:
        pass
    shutil.rmtree(game_dir)  # symlinks inside (compdata) are removed, never followed
    clear_caches()
    return {"ok": True, "message": "Removed this game's profiles, settings and backups."}


def do_remove_structure():
    """Deletes the whole settings folder: profiles, per-game settings, global settings and the manifest cache."""
    if os.path.basename(BASE_DIR.rstrip("/")) != "EgpuSettings":
        return {"ok": False, "message": "Refusing to delete an unexpected folder."}
    if os.path.islink(BASE_DIR):
        os.remove(BASE_DIR)
    elif os.path.isdir(BASE_DIR):
        shutil.rmtree(BASE_DIR)  # symlinks inside (compdata, by-name) are removed, never followed
    else:
        return {"ok": True, "message": "There was no folder structure to remove."}
    _index_cache.update(mtime=None, data=None)
    decky.logger.info(f"Removed {BASE_DIR}")
    return {"ok": True, "message": "Removed the whole folder structure."}


def do_remove_manifest():
    if not os.path.isdir(CACHE_DIR):
        return {"ok": True, "message": "No Ludusavi manifest to remove."}
    shutil.rmtree(CACHE_DIR)
    _index_cache.update(mtime=None, data=None)
    return {"ok": True, "message": "Removed the Ludusavi manifest."}


def do_remove_script():
    if not os.path.lexists(SCRIPT_PATH):
        return {"ok": True, "message": "docked-n-loaded.py is not installed."}
    os.remove(SCRIPT_PATH)  # a link is removed itself, the plugin's bundled file stays
    return {"ok": True, "message": f"Removed {SCRIPT_LAUNCH_PATH}."}


# ---------------------------------------------------------------------------
# File viewer (config files and profiles)
# ---------------------------------------------------------------------------

MAX_VIEW_BYTES = 256 * 1024


def decode_text(data):
    """Returns (text, is_binary)."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16"), False
        except UnicodeDecodeError:
            pass
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if b"\x00" in data[:8192]:
        return None, True
    return data.decode("utf-8", errors="replace"), False


def do_read_file(app_id, kind, path):
    fail = lambda msg: {"ok": False, "message": msg}
    if not valid_app_id(app_id):
        return fail("No game selected.")
    game_dir = os.path.join(BY_ID_DIR, app_id)

    if kind in PROFILE_FILES:
        target = os.path.join(game_dir, PROFILE_FILES[kind])
        label = "iGPU profile" if kind == "igpu" else "eGPU profile"
    elif kind == "config":
        settings, err = load_json(os.path.join(game_dir, "settings.json"))
        if err:
            return fail("This game isn't initialized yet.")
        target = resolve_target_file(settings)
        if not target:
            return fail("The config path isn't set yet.")
        label = "Config file"
    elif kind == "backup":
        mode, _, name = (path or "").partition("/")
        target = backup_path(game_dir, mode, name)
        if not target:
            return fail("That backup no longer exists.")
        label = ("eGPU" if mode == "egpu" else "iGPU") + " backup"
    elif kind == "path":
        # only files that Ludusavi detection points to for this game
        allowed = {c["path"] for c in do_detect(app_id, capped=False)["candidates"] if c["found"] and c["kind"] == "file"}
        if path not in allowed:
            return fail("That file is not one of the detected files.")
        target, label = path, "Detected file"
    else:
        return fail(f"Unknown file kind: {kind}")

    if not os.path.isfile(target):
        return fail(f"{label} not found:\n{target}")
    try:
        with open(target, "rb") as f:
            data = f.read(MAX_VIEW_BYTES + 1)
        st = os.stat(target)
    except OSError as e:
        return fail(f"Could not read the file: {e}")

    truncated = len(data) > MAX_VIEW_BYTES
    text, binary = decode_text(data[:MAX_VIEW_BYTES])
    return {
        "ok": True, "message": "", "label": label, "name": os.path.basename(target), "path": target,
        "size": st.st_size, "mtime": st.st_mtime, "truncated": truncated, "binary": binary, "text": text,
    }


# ---------------------------------------------------------------------------
# Profile backups (same layout as docked-n-loaded.py)
# ---------------------------------------------------------------------------

BACKUP_DIR_NAME = "backups"
BACKUP_KEEP = 5


def backup_dir(game_dir):
    return os.path.join(game_dir, BACKUP_DIR_NAME)


def backup_pattern(mode):
    return re.compile(r"^" + re.escape(PROFILE_FILES[mode]) + r"\.\d{8}-\d{6}(-\d+)?$")


def list_profile_backups(game_dir, mode):
    """Backup file names, newest first."""
    pattern = backup_pattern(mode)
    try:
        return sorted((n for n in os.listdir(backup_dir(game_dir)) if pattern.match(n)), reverse=True)
    except OSError:
        return []


def migrate_legacy_prev(game_dir, mode):
    """Older script versions kept one '<profile>.prev'. Move it into the backups folder."""
    prev = os.path.join(game_dir, PROFILE_FILES[mode] + ".prev")
    if not os.path.isfile(prev):
        return
    os.makedirs(backup_dir(game_dir), exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(os.path.getmtime(prev)))
    name, n = f"{PROFILE_FILES[mode]}.{stamp}", 1
    while os.path.exists(os.path.join(backup_dir(game_dir), name)):
        name = f"{PROFILE_FILES[mode]}.{stamp}-{n}"
        n += 1
    os.replace(prev, os.path.join(backup_dir(game_dir), name))


def backup_profile(game_dir, mode):
    """Copies the current profile into the backups folder before it is overwritten. Returns the name or None."""
    profile = os.path.join(game_dir, PROFILE_FILES[mode])
    if not os.path.isfile(profile) or os.path.getsize(profile) == 0:
        return None
    names = list_profile_backups(game_dir, mode)
    if names and filecmp.cmp(profile, os.path.join(backup_dir(game_dir), names[0]), shallow=False):
        return None  # identical to the newest backup, nothing new to keep
    os.makedirs(backup_dir(game_dir), exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name, n = f"{PROFILE_FILES[mode]}.{stamp}", 1
    while os.path.exists(os.path.join(backup_dir(game_dir), name)):
        name = f"{PROFILE_FILES[mode]}.{stamp}-{n}"
        n += 1
    shutil.copy2(profile, os.path.join(backup_dir(game_dir), name))
    for old in list_profile_backups(game_dir, mode)[BACKUP_KEEP:]:
        try:
            os.remove(os.path.join(backup_dir(game_dir), old))
        except OSError:
            pass
    return name


def backup_time(name):
    """Epoch seconds from a backup file name (when the backup was made)."""
    m = re.search(r"\.(\d{8}-\d{6})(?:-\d+)?$", name)
    try:
        return time.mktime(time.strptime(m.group(1), "%Y%m%d-%H%M%S"))
    except (AttributeError, ValueError):
        return 0.0


def game_folder(app_id):
    if not valid_app_id(app_id):
        return None
    path = os.path.join(BY_ID_DIR, app_id)
    return path if os.path.isdir(path) else None


def do_list_backups(app_id):
    game_dir = game_folder(app_id)
    if not game_dir:
        return None
    out = {}
    for mode, fname in PROFILE_FILES.items():
        migrate_legacy_prev(game_dir, mode)
        profile = os.path.join(game_dir, fname)
        entries = []
        for name in list_profile_backups(game_dir, mode):
            path = os.path.join(backup_dir(game_dir), name)
            entries.append({
                "id": name,
                "ts": backup_time(name),
                "size": os.path.getsize(path),
                "same_as_current": os.path.isfile(profile) and filecmp.cmp(profile, path, shallow=False),
            })
        out[mode] = {"current": profile_info(profile), "backups": entries}
    return out


def backup_path(game_dir, mode, name):
    if mode not in PROFILE_FILES or not backup_pattern(mode).match(name or ""):
        return None
    path = os.path.join(backup_dir(game_dir), name)
    return path if os.path.isfile(path) else None


def do_backup_action(app_id, action, mode, name):
    game_dir = game_folder(app_id)
    if not game_dir:
        return {"ok": False, "message": "This game isn't initialized yet."}
    if mode not in PROFILE_FILES:
        return {"ok": False, "message": f"Unknown profile: {mode}"}
    label = "eGPU" if mode == "egpu" else "iGPU"
    profile = os.path.join(game_dir, PROFILE_FILES[mode])

    if action == "restore":
        src = backup_path(game_dir, mode, name)
        if not src:
            return {"ok": False, "message": "That backup no longer exists."}
        tmp = profile + ".restoring"
        shutil.copy2(src, tmp)  # copy first: keeping the current profile may prune the oldest backup
        backup_profile(game_dir, mode)
        os.replace(tmp, profile)
        return {"ok": True, "message": f"Restored the {label} profile from the backup."}

    if action == "delete":
        src = backup_path(game_dir, mode, name)
        if not src:
            return {"ok": False, "message": "That backup no longer exists."}
        os.remove(src)
        return {"ok": True, "message": "Backup deleted."}

    if action == "delete_all":
        names = list_profile_backups(game_dir, mode)
        for n in names:
            os.remove(os.path.join(backup_dir(game_dir), n))
        return {"ok": True, "message": f"Deleted {len(names)} {label} backup{'s' if len(names) != 1 else ''}."}

    if action == "delete_current":
        open(profile, "w").close()  # an empty profile means "nothing to swap" for the script
        return {"ok": True, "message": f"Emptied the current {label} profile."}

    return {"ok": False, "message": f"Unknown action: {action}"}


# ---------------------------------------------------------------------------
# Diff between profiles, the game's config and backups
# ---------------------------------------------------------------------------

MAX_DIFF_LINES = 800


def resolve_source(app_id, source_id):
    """Returns (path, display name) for 'igpu' | 'egpu' | 'config' | 'backup:<mode>/<name>', or (None, error)."""
    game_dir = game_folder(app_id)
    if not game_dir:
        return None, "This game isn't initialized yet."
    if source_id in PROFILE_FILES:
        return os.path.join(game_dir, PROFILE_FILES[source_id]), PROFILE_FILES[source_id]
    if source_id == "config":
        settings, err = load_json(os.path.join(game_dir, "settings.json"))
        target = resolve_target_file(settings) if not err else None
        if not target:
            return None, "The game's config path isn't set yet."
        return target, "config/" + os.path.basename(target)
    if source_id.startswith("backup:") and "/" in source_id:
        mode, name = source_id[7:].split("/", 1)
        path = backup_path(game_dir, mode, name)
        if not path:
            return None, "That backup no longer exists."
        return path, f"backups/{name}"
    return None, f"Unknown source: {source_id}"


def do_diff_sources(app_id):
    game_dir = game_folder(app_id)
    if not game_dir:
        return []
    out = []
    for mode, fname in PROFILE_FILES.items():
        if os.path.isfile(os.path.join(game_dir, fname)):
            out.append({"id": mode, "label": ("eGPU" if mode == "egpu" else "iGPU") + " profile"})
    path, _ = resolve_source(app_id, "config")
    if path and os.path.isfile(path):
        out.append({"id": "config", "label": "Game config file"})
    for mode in PROFILE_FILES:
        for name in list_profile_backups(game_dir, mode):
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(backup_time(name)))
            out.append({"id": f"backup:{mode}/{name}", "label": f"{'eGPU' if mode == 'egpu' else 'iGPU'} backup {when}"})
    return out


def read_for_diff(path):
    with open(path, "rb") as f:
        data = f.read(MAX_VIEW_BYTES + 1)
    truncated = len(data) > MAX_VIEW_BYTES
    text, binary = decode_text(data[:MAX_VIEW_BYTES])
    return data, text, binary, truncated


def do_diff(app_id, from_id, to_id):
    fail = lambda msg: {"ok": False, "message": msg}
    a_path, a_name = resolve_source(app_id, from_id)
    if not a_path:
        return fail(a_name)
    b_path, b_name = resolve_source(app_id, to_id)
    if not b_path:
        return fail(b_name)
    for p, n in ((a_path, a_name), (b_path, b_name)):
        if not os.path.isfile(p):
            return fail(f"{n} does not exist.")
    try:
        a_raw, a_text, a_bin, a_cut = read_for_diff(a_path)
        b_raw, b_text, b_bin, b_cut = read_for_diff(b_path)
    except OSError as e:
        return fail(f"Could not read the files: {e}")
    if a_bin or b_bin:
        return fail("One of the files is binary, so no text diff can be shown.")

    lines = [
        {"t": "hdr", "s": f"diff --git a/{a_name} b/{b_name}"},
        {"t": "hdr", "s": f"--- a/{a_name}"},
        {"t": "hdr", "s": f"+++ b/{b_name}"},
    ]
    added = removed = 0
    body = list(difflib.unified_diff((a_text or "").splitlines(), (b_text or "").splitlines(),
                                     fromfile="", tofile="", lineterm="", n=3))[2:]
    for ln in body:
        if ln.startswith("@@"):
            kind = "hunk"
        elif ln.startswith("+"):
            kind, added = "add", added + 1
        elif ln.startswith("-"):
            kind, removed = "del", removed + 1
        else:
            kind = "ctx"
        lines.append({"t": kind, "s": ln})
    truncated = a_cut or b_cut or len(lines) > MAX_DIFF_LINES
    return {
        "ok": True, "message": "", "identical": not body, "bytes_equal": a_raw == b_raw,
        "added": added, "removed": removed, "truncated": truncated,
        "lines": lines[:MAX_DIFF_LINES] if body else [],
        "from_label": a_name, "to_label": b_name,
    }


# ---------------------------------------------------------------------------
# External games (non-Steam shortcuts: games from other launchers that were added to Steam)
# ---------------------------------------------------------------------------

def external_map(cfg):
    """{app id (str): name} of the external games stored in the global settings."""
    ext = cfg.get("external_games")
    if not isinstance(ext, dict):
        return {}
    return {str(k): str(v) for k, v in ext.items() if str(k).isdigit()}


def do_list_external():
    out = [
        {"appid": int(k), "name": v, "initialized": os.path.isdir(os.path.join(BY_ID_DIR, k))}
        for k, v in external_map(load_global()).items()
    ]
    return sorted(out, key=lambda g: g["name"].lower())


def do_add_external(app_id, name, keep_existing):
    """Adds (or renames) an external game. keep_existing: leave an entry that is already there untouched."""
    if not (isinstance(app_id, str) and app_id.strip().isdigit() and 0 < int(app_id) < 2 ** 32):
        return {"ok": False, "message": "The App ID must be a number."}
    app_id = str(int(app_id))
    cfg = load_global()
    ext = external_map(cfg)
    if app_id in ext and keep_existing:
        return {"ok": True, "message": "This game is already in the list."}
    name = " ".join((name or "").split())[:60] or f"App {app_id}"
    existed = app_id in ext
    ext[app_id] = name
    cfg["external_games"] = ext
    save_global(cfg)
    clear_caches()
    note = " (App IDs of non-Steam games are normally above 2147483647)" if int(app_id) < 2 ** 31 else ""
    return {"ok": True, "message": f"{'Updated' if existed else 'Added'} '{name}'.{note}"}


def do_remove_external(app_id):
    cfg = load_global()
    ext = external_map(cfg)
    if app_id not in ext:
        return {"ok": True, "message": "This game is not in the list."}
    name = ext.pop(app_id)
    cfg["external_games"] = ext
    save_global(cfg)
    clear_caches()
    if os.path.isdir(os.path.join(BY_ID_DIR, app_id)):
        return {"ok": True, "message": f"Removed '{name}' from the list. Its profiles and settings are still there, so it stays in the game list."}
    return {"ok": True, "message": f"Removed '{name}' from the list."}


def parse_binary_kv(data):
    """Minimal parser for Steam's binary KeyValues format (shortcuts.vdf). Keys are lower-cased."""
    pos = 0

    def read_str():
        nonlocal pos
        end = data.index(b"\x00", pos)
        s = data[pos:end].decode("utf-8", errors="replace")
        pos = end + 1
        return s

    def read_obj():
        nonlocal pos
        obj = {}
        while pos < len(data):
            kind = data[pos]
            pos += 1
            if kind == 0x08:  # end of object
                return obj
            key = read_str().lower()
            if kind == 0x00:
                obj[key] = read_obj()
            elif kind == 0x01:
                obj[key] = read_str()
            elif kind in (0x02, 0x03, 0x04, 0x06):  # int32 / float / pointer / color: 4 bytes
                obj[key] = int.from_bytes(data[pos:pos + 4], "little")
                pos += 4
            elif kind in (0x07, 0x0A):  # uint64 / int64
                obj[key] = int.from_bytes(data[pos:pos + 8], "little")
                pos += 8
            elif kind == 0x05:  # UTF-16LE string
                start = pos
                while pos + 1 < len(data) and data[pos:pos + 2] != b"\x00\x00":
                    pos += 2
                if pos + 1 >= len(data):
                    raise ValueError("unterminated wstring")
                obj[key] = data[start:pos].decode("utf-16-le", errors="replace")
                pos += 2
            else:
                raise ValueError(f"unknown value type {kind}")
        return obj

    return read_obj()


def read_shortcuts(path):
    """[(app id, name)] of the shortcuts in one shortcuts.vdf."""
    with open(path, "rb") as f:
        tree = parse_binary_kv(f.read())
    out = []
    for entry in (tree.get("shortcuts") or {}).values():
        if not isinstance(entry, dict):
            continue
        name = entry.get("appname") or entry.get("name")
        if not name:
            continue
        app_id = entry.get("appid")
        if not isinstance(app_id, int):
            # older shortcuts have no stored id: Steam derives it from the executable and the name
            app_id = (zlib.crc32((str(entry.get("exe", "")) + str(name)).encode("utf-8")) & 0xFFFFFFFF) | 0x80000000
        out.append((app_id & 0xFFFFFFFF, str(name)))
    return out


def do_find_shortcuts():
    """Non-Steam shortcuts from Steam's own shortcuts.vdf that are not in the external list yet."""
    known = set(external_map(load_global()))
    steam_roots = [
        os.path.join(HOME, ".local", "share", "Steam"),
        os.path.join(HOME, ".steam", "steam"),
        os.path.join(HOME, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam"),
    ]
    files, seen = [], set()
    for root in steam_roots:
        for path in sorted(glob.glob(os.path.join(root, "userdata", "*", "config", "shortcuts.vdf"))):
            real = os.path.realpath(path)
            if real not in seen:
                seen.add(real)
                files.append(path)
    found = {}
    for path in files:
        try:
            for app_id, name in read_shortcuts(path):
                found[str(app_id)] = name
        except (OSError, ValueError, IndexError) as e:
            decky.logger.warning(f"Could not read {path}: {e}")
    return sorted(
        ({"appid": int(k), "name": v} for k, v in found.items() if k not in known),
        key=lambda s: s["name"].lower(),
    )


# ---------------------------------------------------------------------------
# Decky plugin class
# ---------------------------------------------------------------------------

class Plugin:
    async def get_status(self, app_id: str) -> dict:
        return do_status(app_id)

    async def init_structure(self, app_id: str, name: str) -> dict:
        try:
            return do_init(app_id, name)
        except Exception as e:
            decky.logger.exception("init_structure failed")
            return {"ok": False, "message": f"Initialization failed: {e}"}

    async def save_config(self, app_id: str, mode: str) -> dict:
        try:
            return do_save(app_id, mode)
        except Exception as e:
            decky.logger.exception("save_config failed")
            return {"ok": False, "message": f"Save failed: {e}"}

    async def update_manifest(self) -> dict:
        try:
            return await asyncio.get_running_loop().run_in_executor(None, do_update_manifest)
        except Exception as e:
            decky.logger.exception("update_manifest failed")
            return {"ok": False, "message": f"Manifest update failed: {e}"}

    async def detect_config(self, app_id: str) -> dict:
        try:
            return await asyncio.get_running_loop().run_in_executor(None, detect_and_autofill, app_id)
        except Exception:
            decky.logger.exception("detect_config failed")
            return {"manifest_ready": False, "in_manifest": False, "game_name": None,
                    "prefix_found": False, "candidates": [], "auto_filled": None}

    async def set_config_path(self, app_id: str, path: str) -> dict:
        try:
            return do_set_path(app_id, path)
        except Exception as e:
            decky.logger.exception("set_config_path failed")
            return {"ok": False, "message": f"Could not save the path: {e}"}

    async def list_games(self) -> list:
        try:
            return await asyncio.get_running_loop().run_in_executor(None, do_list_games)
        except Exception:
            decky.logger.exception("list_games failed")
            return []

    async def list_backups(self, app_id: str) -> dict:
        try:
            return do_list_backups(app_id) or {}
        except Exception:
            decky.logger.exception("list_backups failed")
            return {}

    async def backup_action(self, app_id: str, action: str, mode: str, name: str) -> dict:
        try:
            return do_backup_action(app_id, action, mode, name)
        except Exception as e:
            decky.logger.exception("backup_action failed")
            return {"ok": False, "message": f"Failed: {e}"}

    async def get_diff_sources(self, app_id: str) -> list:
        try:
            return do_diff_sources(app_id)
        except Exception:
            decky.logger.exception("get_diff_sources failed")
            return []

    async def get_diff(self, app_id: str, from_id: str, to_id: str) -> dict:
        try:
            return do_diff(app_id, from_id, to_id)
        except Exception as e:
            decky.logger.exception("get_diff failed")
            return {"ok": False, "message": f"Could not compute the diff: {e}"}

    async def read_file(self, app_id: str, kind: str, path: str) -> dict:
        try:
            return do_read_file(app_id, kind, path)
        except Exception as e:
            decky.logger.exception("read_file failed")
            return {"ok": False, "message": f"Could not read the file: {e}"}

    async def get_logs(self) -> dict:
        try:
            return do_logs()
        except Exception as e:
            decky.logger.exception("get_logs failed")
            return {"script": [], "plugin": [f"Could not read logs: {e}"]}

    async def remove_game(self, app_id: str) -> dict:
        try:
            return do_remove_game(app_id)
        except Exception as e:
            decky.logger.exception("remove_game failed")
            return {"ok": False, "message": f"Could not remove the game's data: {e}"}

    async def remove_structure(self) -> dict:
        try:
            return do_remove_structure()
        except Exception as e:
            decky.logger.exception("remove_structure failed")
            return {"ok": False, "message": f"Could not remove the folder structure: {e}"}

    async def remove_manifest(self) -> dict:
        try:
            return do_remove_manifest()
        except Exception as e:
            decky.logger.exception("remove_manifest failed")
            return {"ok": False, "message": f"Could not remove the manifest: {e}"}

    async def remove_script(self) -> dict:
        try:
            return do_remove_script()
        except Exception as e:
            decky.logger.exception("remove_script failed")
            return {"ok": False, "message": f"Could not remove the script: {e}"}

    async def install_script(self) -> dict:
        try:
            return do_install_script()
        except Exception as e:
            decky.logger.exception("install_script failed")
            return {"ok": False, "message": f"Install failed: {e}"}

    async def get_gpus(self) -> dict:
        try:
            return await asyncio.get_running_loop().run_in_executor(None, do_gpus)
        except Exception as e:
            decky.logger.exception("get_gpus failed")
            return {"gpus": [], "identifiers": [], "docked": False,
                    "matched": None, "matched_label": None, "error": str(e)}

    async def set_egpu(self, line: str, enable: bool) -> dict:
        try:
            return do_set_egpu(line, enable)
        except Exception as e:
            decky.logger.exception("set_egpu failed")
            return {"ok": False, "message": f"Could not update the eGPU list: {e}"}

    async def set_egpu_name(self, line: str, name: str) -> dict:
        try:
            return do_set_egpu_name(line, name)
        except Exception as e:
            decky.logger.exception("set_egpu_name failed")
            return {"ok": False, "message": f"Could not save the name: {e}"}

    async def list_external_games(self) -> list:
        try:
            return do_list_external()
        except Exception:
            decky.logger.exception("list_external_games failed")
            return []

    async def add_external_game(self, app_id: str, name: str, keep_existing: bool) -> dict:
        try:
            return do_add_external(app_id, name, keep_existing)
        except Exception as e:
            decky.logger.exception("add_external_game failed")
            return {"ok": False, "message": f"Could not add the game: {e}"}

    async def remove_external_game(self, app_id: str) -> dict:
        try:
            return do_remove_external(app_id)
        except Exception as e:
            decky.logger.exception("remove_external_game failed")
            return {"ok": False, "message": f"Could not remove the game: {e}"}

    async def find_shortcuts(self) -> list:
        try:
            return await asyncio.get_running_loop().run_in_executor(None, do_find_shortcuts)
        except Exception:
            decky.logger.exception("find_shortcuts failed")
            return []

    async def get_env(self, app_id: str) -> dict:
        try:
            return do_get_env(app_id)
        except Exception as e:
            decky.logger.exception("get_env failed")
            return {"global": {m: {} for m in PROFILE_FILES}, "game": None, "error": str(e)}

    async def set_env_var(self, scope: str, mode: str, app_id: str, key: str, value: str) -> dict:
        try:
            return do_set_env(scope, mode, app_id, key, value)
        except Exception as e:
            decky.logger.exception("set_env_var failed")
            return {"ok": False, "message": f"Could not save: {e}"}

    async def remove_env_var(self, scope: str, mode: str, app_id: str, key: str) -> dict:
        try:
            return do_set_env(scope, mode, app_id, key, None)
        except Exception as e:
            decky.logger.exception("remove_env_var failed")
            return {"ok": False, "message": f"Could not save: {e}"}

    async def set_game_option(self, app_id: str, option: str, value: bool) -> dict:
        try:
            return do_set_option(app_id, option, value)
        except Exception as e:
            decky.logger.exception("set_game_option failed")
            return {"ok": False, "message": f"Could not save: {e}"}

    async def _main(self):
        self._watcher = asyncio.get_running_loop().create_task(watch_events())
        decky.logger.info("Docked n Loaded loaded")

    async def _unload(self):
        task = getattr(self, "_watcher", None)
        if task:
            task.cancel()
        try:
            os.remove(HEARTBEAT_FILE)  # the script falls back to zenity right away
        except OSError:
            pass
        decky.logger.info("Docked n Loaded unloaded")
