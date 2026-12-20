#!/usr/bin/env python3

import os
import re
import sys
import json
import time
import shutil
import filecmp
import logging
import platform
import subprocess
import argparse
import urllib.request
import urllib.error
import zlib

# Bumped whenever this script changes. The Docked n Loaded Decky plugin reads this line.
SCRIPT_VERSION = "2.4.0"

# Default base directory for all Docked n Loaded configurations.
# Edit this variable to change the default location if you don't use --path.
DEFAULT_SWAPPER_DIR = os.path.join(os.path.expanduser('~'), 'Games', 'Cachy', 'EgpuSettings')

# live in by-id/<AppID>; by-name/<Game Name> are symlinks to them.
BY_ID_DIR = os.path.join(DEFAULT_SWAPPER_DIR, 'by-id')
BY_NAME_DIR = os.path.join(DEFAULT_SWAPPER_DIR, 'by-name')

os.makedirs(BY_ID_DIR, exist_ok=True)
os.makedirs(BY_NAME_DIR, exist_ok=True)

# Per-game profile files (named .conf so they open straight in Kate)
IGPU_FILE = 'igpu.conf'
EGPU_FILE = 'egpu.conf'

# Old file names that get renamed automatically the first time a game folder is loaded
LEGACY_CONF_NAMES = {
    'handheld': IGPU_FILE,
    'docked': EGPU_FILE,
    'igpu': IGPU_FILE,
    'egpu': EGPU_FILE,
}

# Set up logging in the default directory so it's easy to find
logging.basicConfig(
    filename=os.path.join(DEFAULT_SWAPPER_DIR, 'egpu_swapper.log'),
    level=logging.INFO,
    format='%(asctime)s - [%(levelname)s] - %(message)s'
)

GLOBAL_CONFIG_FILE = os.path.join(DEFAULT_SWAPPER_DIR, 'global_settings.json')

# Communication with the Decky plugin: while the plugin runs it touches HEARTBEAT_FILE every few
# seconds, and this script then reports messages as events (shown as toasts) instead of zenity dialogs.
EVENTS_FILE = os.path.join(DEFAULT_SWAPPER_DIR, 'events.jsonl')
HEARTBEAT_FILE = os.path.join(DEFAULT_SWAPPER_DIR, '.plugin-alive')
HEARTBEAT_MAX_AGE = 20          # seconds
EVENTS_MAX_BYTES = 512 * 1024   # the events file is emptied when it grows beyond this

DIALOG_TITLE = "Docked n Loaded"

# Dialog behaviour. 'enabled' / 'success' are overridden by global_settings.json
# ("show_dialogs", "notify_on_success"); 'dry_run' silences dialogs while testing.
DIALOGS = {'enabled': True, 'success': True, 'dry_run': False}

ENV_KEY_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

# Profile backups: <game folder>/backups/<profile file>.<YYYYmmdd-HHMMSS>, the newest BACKUP_KEEP are kept.
# The Decky plugin uses the same layout to show, diff and restore them.
BACKUP_DIR_NAME = 'backups'
BACKUP_KEEP = 5


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def plugin_alive():
    """True if the Decky plugin is running (its heartbeat file was touched recently)."""
    try:
        return (time.time() - os.path.getmtime(HEARTBEAT_FILE)) < HEARTBEAT_MAX_AGE
    except OSError:
        return False


def emit_event(level, title, text):
    """Appends one JSON line to the events file; the plugin turns it into a toast."""
    try:
        if os.path.exists(EVENTS_FILE) and os.path.getsize(EVENTS_FILE) > EVENTS_MAX_BYTES:
            os.truncate(EVENTS_FILE, 0)
        line = json.dumps({"ts": time.time(), "level": level, "title": title, "text": text},
                          ensure_ascii=False)
        with open(EVENTS_FILE, 'a', encoding='utf-8') as f:
            f.write(line + "\n")
    except Exception as e:
        logging.warning(f"Could not write event: {e}")


def notify(title, text, level='info', blocking=False, timeout=15, force=False):
    """
    Logs a message and shows it: as a plugin event (toast) when the Decky plugin is running,
    otherwise with zenity (nothing more than the terminal if zenity is unavailable).

    level:    'info' | 'warning' | 'error'
    blocking: (zenity only) wait for the dialog to be closed. Non-blocking dialogs don't delay the game launch.
    timeout:  (zenity only) auto-close non-blocking dialogs after N seconds (None = stay until closed).
    force:    show even if dialogs are disabled / dry run (used for save mode and fatal errors).
    """
    log_fn = {'info': logging.info, 'warning': logging.warning, 'error': logging.error}[level]
    log_fn(f"{title}: {text}")
    print(f"[{title}] {text}", file=sys.stdout if level == 'info' else sys.stderr)

    if not force and (DIALOGS['dry_run'] or not DIALOGS['enabled']):
        return

    if plugin_alive():
        emit_event(level, title, text)
        return

    has_display = os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')
    if not (shutil.which('zenity') and has_display):
        return

    cmd = ['zenity', f'--{level}', '--no-markup', '--title', title, '--text', text, '--width', '450']
    if timeout and not blocking:
        cmd += ['--timeout', str(timeout)]

    try:
        if blocking:
            subprocess.run(cmd, check=False)
        else:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    except Exception as e:
        logging.warning(f"zenity failed: {e}")


def fatal(text):
    """Shows a blocking error dialog (or toast) and exits."""
    notify(f"{DIALOG_TITLE} - Error", text, level='error', blocking=True, force=True)
    sys.exit(1)


def save_json(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=4)


def ensure_symlink(link_path, target):
    """Creates (or repairs) a directory symlink. Never overwrites a real file/folder."""
    try:
        if os.path.islink(link_path):
            if os.readlink(link_path) == target:
                return True
            os.remove(link_path)
        elif os.path.exists(link_path):
            logging.warning(f"Cannot create symlink, a real file/folder is in the way: {link_path}")
            return False
        os.symlink(target, link_path, target_is_directory=True)
        logging.info(f"Symlink: {link_path} -> {target}")
        return True
    except OSError as e:
        logging.warning(f"Could not create symlink {link_path} -> {target}: {e}")
        return False


def sanitize_name(name):
    """Makes a game name safe to use as a folder name."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '', name or '')
    name = re.sub(r'\s+', ' ', name).strip().rstrip('.')
    return name


def backup_profile(game_dir, profile_file):
    """Copies the current profile into the backups folder before it gets overwritten. Returns the backup name or None."""
    profile = os.path.join(game_dir, profile_file)
    if not os.path.isfile(profile) or os.path.getsize(profile) == 0:
        return None
    backup_dir = os.path.join(game_dir, BACKUP_DIR_NAME)
    pattern = re.compile(r'^' + re.escape(profile_file) + r'\.\d{8}-\d{6}(-\d+)?$')

    def existing():
        try:
            return sorted((n for n in os.listdir(backup_dir) if pattern.match(n)), reverse=True)
        except OSError:
            return []

    names = existing()
    if names and filecmp.cmp(profile, os.path.join(backup_dir, names[0]), shallow=False):
        return None  # nothing new to keep
    os.makedirs(backup_dir, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    name, n = f"{profile_file}.{stamp}", 1
    while os.path.exists(os.path.join(backup_dir, name)):
        name = f"{profile_file}.{stamp}-{n}"
        n += 1
    shutil.copy2(profile, os.path.join(backup_dir, name))
    for old in existing()[BACKUP_KEEP:]:
        try:
            os.remove(os.path.join(backup_dir, old))
        except OSError as e:
            logging.warning(f"Could not remove old backup {old}: {e}")
    return name


def short_gpu_name(line):
    """'c4:00.0 VGA compatible controller: NVIDIA Corporation AD102 [GeForce RTX 4090] (rev a1)' -> 'GeForce RTX 4090'"""
    if not line:
        return "eGPU"
    brackets = re.findall(r'\[([^\]]+)\]', line)
    if brackets:
        return brackets[-1]
    return line.split(': ', 1)[-1].strip()


def custom_egpu_name(global_config, gpu_line):
    """The name given to this eGPU in the plugin (egpu_names in global_settings.json), or None."""
    names = global_config.get('egpu_names')
    if not isinstance(names, dict) or not gpu_line:
        return None
    for target in valid_egpu_identifiers(global_config.get('target_egpu_identifiers')):
        if target.lower() in gpu_line.lower():
            name = names.get(target)
            if isinstance(name, str) and name.strip():
                return name.strip()
    return None


def is_unknown_name(name):
    return not name or name == "Unknown" or name.startswith("Unknown Game")


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------

def load_global_config():
    """Loads or creates the global configuration (eGPU identifiers, dialog options, env vars)."""
    if not os.path.exists(GLOBAL_CONFIG_FILE):
        default_config = {
            "target_egpu_identifiers": [
                "RTX 4090",
                "Radeon RX 7900",
                "eGPU_String_Here"
            ],
            "show_dialogs": True,
            "notify_on_success": True,
            "env_igpu": {},
            "env_egpu": {},
            "egpu_names": {}
        }
        save_json(GLOBAL_CONFIG_FILE, default_config)
        logging.info(f"Created default global config at {GLOBAL_CONFIG_FILE}")
        return default_config

    with open(GLOBAL_CONFIG_FILE, 'r', encoding='utf-8') as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as e:
            fatal(f"Could not parse the global settings file:\n{GLOBAL_CONFIG_FILE}\n\n{e}")
    if not isinstance(data, dict):
        fatal(f"Could not parse the global settings file:\n{GLOBAL_CONFIG_FILE}\n\nNot a JSON object.")
    return data


def valid_egpu_identifiers(raw):
    """Non-empty string identifiers; malformed entries are ignored so they cannot match every GPU."""
    if not isinstance(raw, list):
        return []
    return [i.strip() for i in raw if isinstance(i, str) and i.strip()]


def normalize_app_id(value):
    """Returns a valid non-zero AppID string, or None."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text.isdigit():
        return None
    number = int(text)
    if number <= 0 or number >= 2 ** 32:
        return None
    return str(number)


def get_game_name(app_id):
    """Fetches the human-readable game name from the Steam API. Returns None on failure."""
    try:
        url = f"https://store.steampowered.com/api/appdetails?appids={app_id}"
        # Some endpoints require a standard user-agent
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=3) as response:
            data = json.loads(response.read().decode('utf-8'))
            if data and str(app_id) in data and data[str(app_id)].get('success'):
                return data[str(app_id)]['data']['name']
    except Exception as e:
        logging.warning(f"Could not fetch game name for AppID {app_id} (might be offline or non-Steam game): {e}")
    return None


def warn_name_lookup_failed(app_id, settings_file):
    notify(f"{DIALOG_TITLE} - Name lookup failed",
           f"Could not fetch the game name for AppID {app_id} from Steam "
           f"(offline, or a non-Steam game).\n\n"
           f"It is listed as 'Unknown N' in the by-name folder. The script retries on every "
           f"launch (silently), or you can set \"name\" yourself in:\n{settings_file}",
           level='warning')


def steam_roots():
    home = os.path.expanduser('~')
    return [
        os.path.join(home, '.local', 'share', 'Steam'),
        os.path.join(home, '.steam', 'steam'),
        os.path.join(home, '.var', 'app', 'com.valvesoftware.Steam', '.local', 'share', 'Steam'),
    ]


def library_roots():
    """Steam roots plus every library listed in their libraryfolders.vdf files."""
    roots = []
    for root in steam_roots():
        if os.path.isdir(root):
            roots.append(root)
        vdf = os.path.join(root, 'steamapps', 'libraryfolders.vdf')
        try:
            with open(vdf, 'r', encoding='utf-8', errors='replace') as f:
                roots.extend(re.findall(r'"path"\s+"([^"]+)"', f.read()))
        except OSError:
            pass
    seen, unique = set(), []
    for root in roots:
        real = os.path.realpath(root)
        if real not in seen:
            seen.add(real)
            unique.append(root)
    return unique


def parse_binary_kv(data):
    """Minimal parser for Steam's binary KeyValues format (shortcuts.vdf). Keys are lower-cased."""
    pos = 0

    def read_str():
        nonlocal pos
        end = data.index(b'\x00', pos)
        s = data[pos:end].decode('utf-8', errors='replace')
        pos = end + 1
        return s

    def read_obj():
        nonlocal pos
        obj = {}
        while pos < len(data):
            kind = data[pos]
            pos += 1
            if kind == 0x08:
                return obj
            key = read_str().lower()
            if kind == 0x00:
                obj[key] = read_obj()
            elif kind == 0x01:
                obj[key] = read_str()
            elif kind in (0x02, 0x03, 0x04, 0x06):
                obj[key] = int.from_bytes(data[pos:pos + 4], 'little')
                pos += 4
            elif kind in (0x07, 0x0A):
                obj[key] = int.from_bytes(data[pos:pos + 8], 'little')
                pos += 8
            elif kind == 0x05:
                start = pos
                while pos + 1 < len(data) and data[pos:pos + 2] != b'\x00\x00':
                    pos += 2
                if pos + 1 >= len(data):
                    raise ValueError('unterminated wstring')
                obj[key] = data[start:pos].decode('utf-16-le', errors='replace')
                pos += 2
            else:
                raise ValueError(f'unknown value type {kind}')
        return obj

    return read_obj()


def read_shortcuts(path):
    """[(app id, name, exe)] of the shortcuts in one shortcuts.vdf."""
    with open(path, 'rb') as f:
        tree = parse_binary_kv(f.read())
    out = []
    shortcuts = tree.get('shortcuts')
    if not isinstance(shortcuts, dict):
        return out
    for entry in shortcuts.values():
        if not isinstance(entry, dict):
            continue
        name = entry.get('appname') or entry.get('name')
        if not name:
            continue
        exe = str(entry.get('exe') or '')
        app_id = entry.get('appid')
        if isinstance(app_id, int) and 0 < app_id < 2 ** 32:
            app_id &= 0xFFFFFFFF
        else:
            app_id = (zlib.crc32((exe + str(name)).encode('utf-8')) & 0xFFFFFFFF) | 0x80000000
        out.append((app_id, str(name), exe))
    return out


def shortcut_files():
    files, seen = [], set()
    for root in steam_roots():
        userdata = os.path.join(root, 'userdata')
        try:
            users = sorted(os.listdir(userdata))
        except OSError:
            continue
        for user in users:
            path = os.path.join(userdata, user, 'config', 'shortcuts.vdf')
            if os.path.isfile(path):
                real = os.path.realpath(path)
                if real not in seen:
                    seen.add(real)
                    files.append(path)
    return files


def shortcut_app_id_for_command(launch_command):
    """Finds the non-Steam shortcut whose executable matches the launched command."""
    if not launch_command:
        return None
    command = str(launch_command[0]).strip()
    if len(command) >= 2 and command[0] == command[-1] and command[0] in '"\'':
        command = command[1:-1]

    def norm(path):
        path = os.path.expanduser(os.path.expandvars(path))
        return os.path.realpath(path) if os.path.exists(path) else os.path.normpath(path)

    target = norm(command)
    target_base = os.path.basename(command)
    exact, by_base = set(), set()
    for path in shortcut_files():
        try:
            entries = read_shortcuts(path)
        except (OSError, ValueError, IndexError) as e:
            logging.warning(f"Could not read {path}: {e}")
            continue
        for app_id, _name, exe in entries:
            exe = exe.strip()
            if len(exe) >= 2 and exe[0] == exe[-1] and exe[0] in '"\'':
                exe = exe[1:-1]
            if not exe:
                continue
            if norm(exe) == target:
                exact.add(app_id)
            elif os.path.basename(exe) == target_base:
                by_base.add(app_id)
    candidates = exact or by_base
    if len(candidates) == 1:
        return str(next(iter(candidates)))
    return None


def get_compdata_path(app_id):
    """
    Finds the Proton prefix root (compatdata/<AppID>).
    Steam exports STEAM_COMPAT_DATA_PATH to launch wrappers, so that is the primary source.
    The fallbacks only matter when running the script by hand (e.g. --dry-run from a terminal).
    """
    env_path = os.environ.get('STEAM_COMPAT_DATA_PATH')
    if env_path:
        return os.path.abspath(os.path.expanduser(env_path))

    if platform.system() != "Linux":
        return None

    for root in library_roots():
        path = os.path.join(root, 'steamapps', 'compatdata', str(app_id))
        if os.path.isdir(path):
            return path
    return None


def default_linux_path(app_id, compdata):
    if compdata:
        # First part is real; edit the tail to point at the actual config file.
        return os.path.join(compdata, 'pfx', 'drive_c', 'users', 'steamuser', 'path', 'to', 'config.ini')
    return f"/path/to/proton/prefix/{app_id}/config.ini"


def migrate_legacy_game_dir(app_id):
    """Moves an old <base>/<AppID> folder into <base>/by-id/<AppID>."""
    old_dir = os.path.join(DEFAULT_SWAPPER_DIR, str(app_id))
    new_dir = os.path.join(BY_ID_DIR, str(app_id))
    if os.path.isdir(old_dir) and not os.path.islink(old_dir) and not os.path.exists(new_dir):
        try:
            shutil.move(old_dir, new_dir)
            logging.info(f"Migrated legacy folder {old_dir} -> {new_dir}")
        except Exception as e:
            logging.error(f"Failed to migrate legacy folder {old_dir}: {e}")


def load_game_settings(game_dir, app_id, compdata):
    """Loads or creates the specific folder and settings for a game."""
    os.makedirs(game_dir, exist_ok=True)

    # Rename old profile files (handheld/docked/igpu/egpu) to *.conf
    for old_name, new_name in LEGACY_CONF_NAMES.items():
        old_path = os.path.join(game_dir, old_name)
        new_path = os.path.join(game_dir, new_name)
        if os.path.isfile(old_path) and not os.path.exists(new_path):
            os.rename(old_path, new_path)
            logging.info(f"Renamed {old_name} -> {new_name} in {game_dir}")

    settings_file = os.path.join(game_dir, 'settings.json')
    igpu_file = os.path.join(game_dir, IGPU_FILE)
    egpu_file = os.path.join(game_dir, EGPU_FILE)

    # Create empty template files if they don't exist
    for template in (igpu_file, egpu_file):
        if not os.path.exists(template):
            open(template, 'a').close()

    if not os.path.exists(settings_file):
        game_name = get_game_name(app_id)
        default_settings = {
            "name": game_name or "Unknown",
            "windows_path": f"C:\\Path\\To\\{app_id}\\config.ini",
            "linux_path": default_linux_path(app_id, compdata),
            "save_on_exit": False,
            "env_igpu": {},
            "env_egpu": {}
        }
        if not game_name:
            default_settings["name_lookup_warned"] = True
        save_json(settings_file, default_settings)
        logging.info(f"Created default game settings for AppID {app_id} ({default_settings['name']})")
        if not game_name:
            warn_name_lookup_failed(app_id, settings_file)
        return default_settings

    with open(settings_file, 'r', encoding='utf-8') as f:
        try:
            settings = json.load(f)
        except json.JSONDecodeError as e:
            fatal(f"Could not parse the game settings file:\n{settings_file}\n\n{e}")

    changed = False

    # If the name is missing or we failed to get it previously, try again
    if is_unknown_name(settings.get("name")):
        new_name = get_game_name(app_id)
        if new_name:
            settings["name"] = new_name
            settings.pop("name_lookup_warned", None)
            changed = True
        else:
            if "name" not in settings:
                settings["name"] = "Unknown"
                changed = True
            # Only nag once per game; the lookup is retried silently on later launches
            if not settings.get("name_lookup_warned"):
                settings["name_lookup_warned"] = True
                changed = True
                warn_name_lookup_failed(app_id, settings_file)

    # Upgrade the old generic placeholder to the real compdata-based one
    if compdata and settings.get("linux_path", "").startswith("/path/to/proton/prefix/"):
        settings["linux_path"] = default_linux_path(app_id, compdata)
        changed = True

    if changed:
        save_json(settings_file, settings)

    return settings


def next_unknown_name():
    """Returns 'Unknown 1', 'Unknown 2', ... (first number higher than any existing one)."""
    highest = 0
    for entry in os.listdir(BY_NAME_DIR):
        match = re.fullmatch(r'Unknown (\d+)', entry)
        if match:
            highest = max(highest, int(match.group(1)))
    return f"Unknown {highest + 1}"


def update_name_link(game_dir, game_name, app_id):
    """Keeps exactly one by-name symlink pointing at this game's folder. Returns (name, ok)."""
    real_dir = os.path.realpath(game_dir)
    existing = []
    for entry in os.listdir(BY_NAME_DIR):
        path = os.path.join(BY_NAME_DIR, entry)
        if os.path.islink(path) and os.path.realpath(path) == real_dir:
            existing.append(entry)

    clean_name = sanitize_name(game_name)
    if is_unknown_name(game_name) or not clean_name:
        # Reuse our current "Unknown N" link if we already have one
        desired = next((e for e in existing if re.fullmatch(r'Unknown \d+', e)), None) or next_unknown_name()
    else:
        desired = clean_name
        desired_path = os.path.join(BY_NAME_DIR, desired)
        if os.path.lexists(desired_path) and desired not in existing:
            # Name already taken by a different game/folder
            desired = f"{clean_name} ({app_id})"

    # Remove stale links for this game (e.g. old "Unknown 3" once the real name is known)
    for entry in existing:
        if entry != desired:
            try:
                os.remove(os.path.join(BY_NAME_DIR, entry))
                logging.info(f"Removed stale name link: {entry}")
            except OSError as e:
                logging.warning(f"Could not remove stale link {entry}: {e}")

    target = os.path.relpath(real_dir, os.path.realpath(BY_NAME_DIR))
    ok = ensure_symlink(os.path.join(BY_NAME_DIR, desired), target)
    return desired, ok


def update_links(game_dir, game_settings, app_id, compdata):
    """Creates the by-name link and the compdata shortcut inside the game folder."""
    problems = []

    if compdata:
        if not ensure_symlink(os.path.join(game_dir, 'compdata'), compdata):
            problems.append("Could not create the 'compdata' shortcut in the game folder.")
    elif platform.system() == "Linux" and not resolve_target_file(game_settings):
        problems.append("Proton prefix (compatdata) not found: STEAM_COMPAT_DATA_PATH is not set, "
                        "so there is no compdata shortcut and linux_path could not be prefilled.")

    link_name, ok = update_name_link(game_dir, game_settings.get('name'), app_id)
    if ok:
        logging.info(f"Name link: by-name/{link_name}")
    else:
        problems.append(f"Could not create the by-name link '{link_name}'.")

    if problems:
        notify(f"{DIALOG_TITLE} - Setup problem",
               f"Game: {game_settings.get('name', app_id)} (AppID {app_id})\n\n- " + "\n- ".join(problems),
               level='warning')


# ---------------------------------------------------------------------------
# GPU detection
# ---------------------------------------------------------------------------

def get_windows_gpus():
    """
    Uses standard library (ctypes) to query active display adapters via the Win32 API.
    """
    import ctypes
    user32 = ctypes.windll.user32

    class DISPLAY_DEVICE(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("DeviceName", ctypes.c_wchar * 32),
            ("DeviceString", ctypes.c_wchar * 128),
            ("StateFlags", ctypes.c_ulong),
            ("DeviceID", ctypes.c_wchar * 128),
            ("DeviceKey", ctypes.c_wchar * 128)
        ]

    gpus = []
    dev_num = 0
    while True:
        display_device = DISPLAY_DEVICE()
        display_device.cb = ctypes.sizeof(display_device)

        if not user32.EnumDisplayDevicesW(None, dev_num, ctypes.byref(display_device), 0):
            break

        gpu_name = display_device.DeviceString.strip()
        if gpu_name and gpu_name not in gpus:
            gpus.append(gpu_name)

        dev_num += 1

    return gpus


def get_linux_gpus():
    """
    Queries standard lspci and filters natively in Python.
    """
    gpus = []
    try:
        result = subprocess.run(['lspci'], capture_output=True, text=True, check=True)
        for line in result.stdout.splitlines():
            line_lower = line.lower()
            if 'vga compatible controller' in line_lower or '3d controller' in line_lower:
                gpus.append(line)
    except FileNotFoundError:
        logging.error("lspci command not found. Ensure pciutils is installed.")
    except subprocess.CalledProcessError as e:
        logging.error(f"lspci query failed: {e}")

    return gpus


def is_egpu_active(target_identifiers):
    """
    Detects active GPUs based on OS and cross-references against config identifiers.
    Returns (is_docked, description_of_match_or_None).
    """
    active_gpus = []
    current_os = platform.system()

    if current_os == "Windows":
        active_gpus = get_windows_gpus()
    elif current_os == "Linux":
        active_gpus = get_linux_gpus()
    else:
        notify(f"{DIALOG_TITLE} - Unsupported OS",
               f"Unsupported OS: {current_os}. Defaulting to the iGPU profile.", level='warning')
        return False, None

    logging.info(f"Detected GPUs: {active_gpus}")

    if not active_gpus:
        notify(f"{DIALOG_TITLE} - No GPUs detected",
               "GPU detection returned nothing (is 'pciutils' / lspci installed?). "
               "Defaulting to the iGPU profile.", level='warning')
        return False, None

    for gpu in active_gpus:
        for target in valid_egpu_identifiers(target_identifiers):
            if target.lower() in gpu.lower():
                logging.info(f"Matched eGPU target '{target}' in detected device '{gpu}'.")
                return True, gpu

    return False, None


# ---------------------------------------------------------------------------
# Environment variables
# ---------------------------------------------------------------------------

def collect_env(global_config, game_settings, is_docked):
    """
    Environment variables for the current mode: the global set for iGPU/eGPU first,
    then the game's own set on top (the game wins on conflicts).
    """
    key = 'env_egpu' if is_docked else 'env_igpu'
    merged = {}
    for source in (global_config.get(key), game_settings.get(key)):
        if not isinstance(source, dict):
            continue
        for name, value in source.items():
            if ENV_KEY_RE.match(str(name)) and isinstance(value, (str, int, float)) and not isinstance(value, bool):
                merged[str(name)] = str(value)
            else:
                logging.warning(f"Ignoring invalid environment entry in {key}: {name!r}={value!r}")
    return merged


# ---------------------------------------------------------------------------
# Swap / save
# ---------------------------------------------------------------------------

def resolve_target_file(game_settings):
    """Returns the real game config path for this OS, or None if it's unset/still a placeholder."""
    current_os = platform.system()
    target_file = game_settings.get('windows_path') if current_os == "Windows" else game_settings.get('linux_path')

    if not target_file or "Path\\To" in target_file or "/path/to/" in target_file:
        return None

    return os.path.expanduser(os.path.expandvars(target_file))


def swap_config(game_dir, app_id, game_settings, is_docked, matched_gpu=None, dry_run=False, extra_note=None,
                egpu_name=None):
    """
    Swaps the config files based on the hardware mode.
    Returns 'applied', 'skipped' (nothing to do / not configured yet) or 'failed'.
    """
    game_name = game_settings.get('name', str(app_id))
    settings_path = os.path.join(game_dir, 'settings.json')

    target_file = resolve_target_file(game_settings)
    if not target_file:
        notify(f"{DIALOG_TITLE} - Config path not set",
               f"Game: {game_name}\n\nNo config was swapped because the real config path isn't set yet.\n"
               f"Edit it in:\n{settings_path}",
               level='warning')
        return 'skipped'

    profile_file = EGPU_FILE if is_docked else IGPU_FILE
    source_file = os.path.join(game_dir, profile_file)
    mode_str = "DOCKED (eGPU)" if is_docked else "HANDHELD (iGPU)"

    logging.info(f"[{game_name}] Executing swap -> Mode: {mode_str}")
    if dry_run:
        logging.info(f"Hardware mode evaluated as: {mode_str}")

    if not os.path.exists(source_file) or os.path.getsize(source_file) == 0:
        flag = '--save-egpu' if is_docked else '--save-igpu'
        notify(f"{DIALOG_TITLE} - Profile empty",
               f"Game: {game_name}\nMode: {mode_str}\n\n{profile_file} is missing or empty, so nothing was swapped.\n"
               f"Fill it in:\n{source_file}\n\n"
               f"Tip: set the game up the way you want, then save it as the profile from the plugin "
               f"(or launch once with {flag}).",
               level='warning')
        return 'skipped'

    try:
        if dry_run:
            logging.info(f"Would copy {profile_file} to {target_file}")
        else:
            os.makedirs(os.path.dirname(target_file), exist_ok=True)
            shutil.copy2(source_file, target_file)
            logging.info(f"[{game_name}] Successfully copied {profile_file} to {target_file}")
            if DIALOGS['success']:
                # Short on purpose: just which profile was applied, readable at a glance
                label = "eGPU" if is_docked else "iGPU"
                detail = (egpu_name or short_gpu_name(matched_gpu)) if is_docked else "No eGPU detected"
                text = detail + (f"\n{extra_note}" if extra_note else "")
                notify(f"{label} profile applied", text, level='info', timeout=4)
    except Exception as e:
        notify(f"{DIALOG_TITLE} - Copy failed",
               f"Game: {game_name}\n\nFailed to copy {profile_file} to:\n{target_file}\n\n{e}",
               level='error', timeout=None)
        return 'failed'
    return 'applied'


def save_back_on_exit(game_dir, game_settings, is_docked):
    """After the game closed: stores its (possibly changed) config in the profile that was active."""
    game_name = game_settings.get('name', 'Unknown')
    target_file = resolve_target_file(game_settings)
    if not target_file or not os.path.isfile(target_file) or os.path.getsize(target_file) == 0:
        logging.info(f"[{game_name}] Save on exit: config file missing or empty, nothing saved.")
        return

    label = "eGPU" if is_docked else "iGPU"
    profile = os.path.join(game_dir, EGPU_FILE if is_docked else IGPU_FILE)
    try:
        if os.path.isfile(profile) and filecmp.cmp(target_file, profile, shallow=False):
            logging.info(f"[{game_name}] Save on exit: config unchanged.")
            return
        # Keep the previous version so a bad write (e.g. a crash) never destroys a good profile
        backup_profile(game_dir, EGPU_FILE if is_docked else IGPU_FILE)
        shutil.copy2(target_file, profile)
    except Exception as e:
        notify(f"{DIALOG_TITLE} - Save on exit failed",
               f"Game: {game_name}\n\nCould not store the config in the {label} profile:\n{e}",
               level='error', timeout=None)
        return

    logging.info(f"[{game_name}] Save on exit: stored config in {os.path.basename(profile)}")
    if DIALOGS['success']:
        notify(f"Saved to {label} profile", "Config copied back after the game closed",
               level='info', timeout=4)


def save_current_config(game_dir, game_settings, mode, dry_run=False):
    """
    Copies the game's CURRENT config file into igpu.conf or egpu.conf.
    mode is 'igpu' or 'egpu'. Shows the result with zenity. Never launches the game.
    """
    game_name = game_settings.get('name', 'Unknown')
    label = "eGPU" if mode == 'egpu' else "iGPU"
    dest_file = os.path.join(game_dir, EGPU_FILE if mode == 'egpu' else IGPU_FILE)
    title = f"{DIALOG_TITLE} - Save {label}"

    def show(text, level='info'):
        notify(title, text, level=level, blocking=True, force=True)

    settings_path = os.path.join(game_dir, 'settings.json')
    target_file = resolve_target_file(game_settings)
    if not target_file:
        show(f"Cannot save: the real config path for this OS is not set yet.\n\n"
             f"Game: {game_name}\n"
             f"Edit the path in:\n{settings_path}", 'error')
        return False

    if not os.path.isfile(target_file):
        show(f"Cannot save: the game's config file does not exist.\n\n"
             f"Game: {game_name}\n"
             f"Looked for:\n{target_file}", 'error')
        return False

    if os.path.getsize(target_file) == 0:
        show(f"Cannot save: the game's config file is empty.\n\n"
             f"Game: {game_name}\n"
             f"File:\n{target_file}", 'error')
        return False

    if dry_run:
        show(f"[DRY RUN] Would save {label} config.\n\n"
             f"Game: {game_name}\n"
             f"From: {target_file}\n"
             f"To: {dest_file}")
        return True

    try:
        backup_profile(game_dir, EGPU_FILE if mode == 'egpu' else IGPU_FILE)
        shutil.copy2(target_file, dest_file)
    except Exception as e:
        show(f"Failed to save {label} config:\n{e}", 'error')
        return False

    show(f"Saved current config as the {label} profile.\n\n"
         f"Game: {game_name}\n"
         f"From: {target_file}\n"
         f"To: {dest_file}\n"
         f"Size: {os.path.getsize(dest_file)} bytes")
    return True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    logging.info("--- Docked n Loaded Started ---")

    parser = argparse.ArgumentParser(
        description="Docked n Loaded: per-game iGPU/eGPU config swapper for Steam. Launch via: /path/to/docked-n-loaded.py %command%"
    )
    parser.add_argument("--version", action="version", version=f"docked-n-loaded {SCRIPT_VERSION}")
    parser.add_argument("--path", help="Absolute path to a custom config folder. Overrides default AppID folder.")
    parser.add_argument("--app-id", help="Steam AppID of the game (defaults to SteamAppId / SteamGameId or shortcuts.vdf).")
    parser.add_argument("--dry-run", action="store_true", help="Simulate process without copying files or launching the game.")
    save_group = parser.add_mutually_exclusive_group()
    save_group.add_argument("--save-egpu", action="store_true",
                            help="Save the game's current config as egpu.conf, show the result and exit (game is not launched).")
    save_group.add_argument("--save-igpu", action="store_true",
                            help="Save the game's current config as igpu.conf, show the result and exit (game is not launched).")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="The actual game launch command (Steam's %%command%%).")

    args = parser.parse_args()

    save_mode = 'egpu' if args.save_egpu else 'igpu' if args.save_igpu else None
    launch_command = args.command
    dry_run = args.dry_run
    DIALOGS['dry_run'] = dry_run

    # 1. Resolve the AppID: explicit flag/env, Steam's env vars, prefix folder name, or shortcuts.vdf
    explicit = args.app_id if args.app_id is not None else os.environ.get('DOCKED_APP_ID')
    if explicit not in (None, ""):
        app_id = normalize_app_id(explicit)
        if not app_id:
            fatal(f"Invalid AppID: {explicit}\n\nExpected a positive number up to 4294967295.")
    else:
        app_id = None
        for env_name in ('SteamAppId', 'SteamGameId'):
            app_id = normalize_app_id(os.environ.get(env_name))
            if app_id:
                break
        if not app_id:
            env_path = os.environ.get('STEAM_COMPAT_DATA_PATH')
            if env_path:
                app_id = normalize_app_id(os.path.basename(os.path.normpath(env_path)))
        if not app_id:
            app_id = shortcut_app_id_for_command(launch_command)
        if not app_id:
            fatal("Could not determine the game's AppID.\n\n"
                  "Run this as a Steam launch wrapper, or pass --app-id <id> "
                  "(or set DOCKED_APP_ID=<id>) when testing from a terminal:\n"
                  "python docked-n-loaded.py --app-id <id> --dry-run")

    if dry_run:
        # Output logs directly to the console during a dry run so the user can read them in the terminal
        console = logging.StreamHandler()
        console.setLevel(logging.INFO)
        formatter = logging.Formatter('[DRY-RUN] %(message)s')
        console.setFormatter(formatter)
        logging.getLogger('').addHandler(console)
        logging.info("=== DRY RUN MODE ACTIVATED ===")

    if args.path:
        game_dir = os.path.abspath(os.path.expanduser(args.path))
    else:
        migrate_legacy_game_dir(app_id)
        game_dir = os.path.join(BY_ID_DIR, app_id)

    if not launch_command and not dry_run and not save_mode:
        fatal("No launch command provided.\n\nAdd %command% to the Steam launch options, e.g.:\n"
              "/path/to/docked-n-loaded.py %command%")

    compdata = get_compdata_path(app_id)

    logging.info(f"AppID: {app_id}")
    logging.info(f"Config Directory: {game_dir}")
    logging.info(f"Compdata Path: {compdata}")

    # 2. Load config, create folders/links
    global_config = load_global_config()
    DIALOGS['enabled'] = bool(global_config.get("show_dialogs", True))
    DIALOGS['success'] = bool(global_config.get("notify_on_success", True))

    game_settings = load_game_settings(game_dir, app_id, compdata)
    update_links(game_dir, game_settings, app_id, compdata)

    if dry_run:
        logging.info(f"Steam API Lookup Result -> Game Name: {game_settings.get('name', 'Unknown')}")

    # 3a. Save mode: store the current game config as a profile, then stop (no launch)
    if save_mode:
        save_current_config(game_dir, game_settings, save_mode, dry_run=dry_run)
        logging.info("--- Docked n Loaded Finished (SAVE MODE, game not launched) ---")
        return

    # 3b. Normal mode: detect hardware, swap the files and prepare the environment
    identifiers = valid_egpu_identifiers(global_config.get("target_egpu_identifiers"))
    if dry_run:
        logging.info(f"Loaded Target eGPU Identifiers: {identifiers}")

    is_docked, matched_gpu = is_egpu_active(identifiers)

    env_vars = collect_env(global_config, game_settings, is_docked)
    env_note = f"Environment: {len(env_vars)} variable{'s' if len(env_vars) != 1 else ''} set" if env_vars else None

    egpu_name = custom_egpu_name(global_config, matched_gpu) if is_docked else None
    swap_result = swap_config(game_dir, app_id, game_settings, is_docked, matched_gpu,
                              dry_run=dry_run, extra_note=env_note, egpu_name=egpu_name)

    if env_vars:
        logging.info(f"Environment variables for this launch: {sorted(env_vars)}")
        if swap_result != 'applied' and not dry_run and DIALOGS['success']:
            notify(f"{'eGPU' if is_docked else 'iGPU'} mode", env_note, level='info', timeout=4)

    # 4. Launch the game
    # Strip any potential leading '--' that argparse might leave if arguments look weird
    if launch_command and launch_command[0] == '--':
        launch_command = launch_command[1:]

    if dry_run:
        if launch_command:
            logging.info(f"Would launch game executable: {launch_command[0]}")
            logging.info(f"Full command length: {len(launch_command)} arguments passed")
        else:
            logging.info("Skipping game launch (no %command% provided, which is okay for dry runs).")
        if env_vars:
            logging.info(f"Would set environment variables: {env_vars}")
        if game_settings.get("save_on_exit"):
            logging.info("Would save the config back to the active profile after the game exits.")
        logging.info("--- Docked n Loaded Finished (DRY RUN) ---")
        return

    if not launch_command:
        fatal("No launch command left after parsing the arguments. Check the Steam launch options.")

    logging.info(f"Launching game executable: {launch_command[0]}")
    launched = False
    try:
        env = os.environ.copy()
        env.update(env_vars)
        process = subprocess.Popen(launch_command, env=env)
        launched = True
        process.wait()
    except Exception as e:
        notify(f"{DIALOG_TITLE} - Launch failed",
               f"Failed to launch the game:\n{launch_command[0]}\n\n{e}",
               level='error', blocking=True, force=True)

    # 5. Optionally store the config the game changed while running
    if launched and game_settings.get("save_on_exit") and swap_result != 'failed':
        save_back_on_exit(game_dir, game_settings, is_docked)

    logging.info("--- Docked n Loaded Finished ---")


if __name__ == "__main__":
    main()
