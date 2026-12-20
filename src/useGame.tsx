import { FileSelectionType, openFilePicker } from "@decky/api";
import { ConfirmModal, Router, showModal } from "@decky/ui";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  Detection,
  FileKind,
  GameEntry,
  Mode,
  Status,
  detectConfig,
  addExternalGame,
  getStatus,
  initStructure,
  installScript,
  listGames,
  readFile,
  removeGame,
  removeManifest,
  removeScript,
  removeStructure,
  saveConfig,
  setConfigPath,
  setGameOption,
  updateManifest,
} from "./backend";
import {
  addWrapper,
  hasWrapper,
  readLaunchOptions,
  removeWrapper,
  removeWrapperFromAll,
  writeLaunchOptions,
} from "./launchOptions";
import { FileViewer } from "./FileViewer";
import { showFileFullscreen } from "./nav";
import { afterModal, markModalAction, toast, toastResult, withTimeout } from "./util";

const LAST_APP_KEY = "docked-n-loaded:last-app";
const APP_TYPE_GAME = 1;
const APP_TYPE_SHORTCUT = 1073741824; // non-Steam games

export interface GameOption {
  appid: number;
  name: string;
  running: boolean;
  initialized: boolean; // has a folder with profiles
}

// running game first, then the games that are already set up, then the rest
function sortGames(list: GameOption[]): GameOption[] {
  return list.sort(
    (a, b) =>
      Number(b.running) - Number(a.running) ||
      Number(b.initialized) - Number(a.initialized) ||
      a.name.localeCompare(b.name)
  );
}

/** Games known to Steam's UI (includes non-Steam shortcuts). Never throws; may return []. */
function steamGames(): GameOption[] {
  try {
    const w = window as any;
    const apps: any[] = Array.from(w.collectionStore?.localGamesCollection?.allApps ?? []);
    const games: GameOption[] = apps
      .filter((a) => a.app_type === undefined || a.app_type === APP_TYPE_GAME || a.app_type === APP_TYPE_SHORTCUT)
      .map((a) => ({ appid: Number(a.appid), name: String(a.display_name ?? `App ${a.appid}`), running: false, initialized: false }));

    const running = (Router as any)?.MainRunningApp;
    if (running?.appid) {
      const id = Number(running.appid);
      const existing = games.find((g) => g.appid === id);
      if (existing) existing.running = true;
      else games.push({ appid: id, name: String(running.display_name ?? `App ${id}`), running: true, initialized: false });
    }
    return sortGames(games);
  } catch {
    return [];
  }
}

function mergeGames(base: GameOption[], extra: GameEntry[]): GameOption[] {
  const map = new Map<number, GameOption>(base.map((g) => [g.appid, { ...g }]));
  for (const e of extra) {
    const existing = map.get(e.appid);
    if (existing) existing.initialized = e.initialized;
    else map.set(e.appid, { appid: e.appid, name: e.name, running: false, initialized: e.initialized });
  }
  return sortGames(Array.from(map.values()));
}

// Steam gives non-Steam shortcuts an App ID with the highest bit set; real Steam games are far below that
const SHORTCUT_APPID_MIN = 2147483648;

function runningApp(): { appid: number; name: string } | null {
  try {
    const app = (Router as any)?.MainRunningApp;
    if (!app?.appid) return null;
    return { appid: Number(app.appid), name: String(app.display_name ?? "") };
  } catch {
    return null;
  }
}

function runningAppId(): number | null {
  try {
    const id = (Router as any)?.MainRunningApp?.appid;
    return id ? Number(id) : null;
  } catch {
    return null;
  }
}

function loadLastApp(): number | null {
  try {
    const v = window.localStorage.getItem(LAST_APP_KEY);
    return v ? Number(v) : null;
  } catch {
    return null;
  }
}

function saveLastApp(appId: number) {
  try {
    window.localStorage.setItem(LAST_APP_KEY, String(appId));
  } catch {
    /* ignore */
  }
}

// Games found by the backend (Steam library files), cached so opening the menu does not rescan every time
let backendGames: { list: GameEntry[]; at: number } | null = null;
const GAMES_TTL = 60000;

async function fetchBackendGames(): Promise<GameEntry[]> {
  if (backendGames && Date.now() - backendGames.at < GAMES_TTL) return backendGames.list;
  const list = await listGames();
  backendGames = { list, at: Date.now() };
  return list;
}

/** Forget the cached game list (after games were added to or removed from the external list). */
export function invalidateGames() {
  backendGames = null;
}

// non-Steam games that were already added automatically in this session
const autoAddedExternal = new Set<number>();

async function loadAllGames(): Promise<GameOption[]> {
  return mergeGames(steamGames(), await fetchBackendGames());
}

// The game selected in the quick access menu, so full screen pages open on the same game
let sharedAppId: number | null = null;

// A game the user picked by hand. It stays selected when the menu is closed and reopened, for as long as
// the same game is (or is not) running. When a different game starts, the running game is selected again.
let manualSelection: { appId: number; running: number | null } | null = null;

function initialAppId(): number | null {
  const running = runningAppId();
  if (manualSelection && manualSelection.running === running) return manualSelection.appId;
  return running ?? loadLastApp();
}

/**
 * All state and actions of the panel. Only the work a view needs is done:
 *  - "menu":   the quick access menu (game list, launch options, config detection when no path is set)
 *  - "game":   the per-game full screen page (starts on the game selected in the menu)
 *  - "global": the global settings page (no game data at all)
 */
export type HookMode = "menu" | "game" | "global";

export function useGame(mode: HookMode = "menu") {
  const [games, setGames] = useState<GameOption[]>(() =>
    mode === "global" ? [] : mergeGames(steamGames(), backendGames?.list ?? [])
  );
  const [appId, setAppId] = useState<number | null>(() =>
    mode !== "menu" && sharedAppId !== null ? sharedAppId : initialAppId()
  );
  useEffect(() => {
    sharedAppId = appId;
  }, [appId]);
  const [status, setStatus] = useState<Status | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  // undefined = loading / no game, null = could not be read
  const [launchOpts, setLaunchOpts] = useState<string | null | undefined>(undefined);
  const [detection, setDetection] = useState<Detection | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [manualPath, setManualPath] = useState("");
  const busyRef = useRef(false);
  const manualDirty = useRef(false);
  const reqRef = useRef(0);

  const game = games.find((g) => g.appid === appId) ?? null;
  const g = status?.game ?? null;

  // Add the games found by the backend (Steam library manifests + already initialized games)
  useEffect(() => {
    if (mode === "global") return;
    fetchBackendGames()
      .then((extra) => setGames((cur) => mergeGames(cur, extra)))
      .catch((e) => setBackendError(`${e}`));
  }, [mode]);

  // A non-Steam game that is running when the menu opens is remembered in the external game list,
  // so it stays in the game list after it has been closed.
  useEffect(() => {
    if (mode !== "menu") return;
    const running = runningApp();
    if (!running || running.appid < SHORTCUT_APPID_MIN || autoAddedExternal.has(running.appid)) return;
    autoAddedExternal.add(running.appid);
    addExternalGame(String(running.appid), running.name, true)
      .then(() => {
        invalidateGames();
        return fetchBackendGames();
      })
      .then((extra) => setGames((cur) => mergeGames(cur, extra)))
      .catch(() => autoAddedExternal.delete(running.appid));
  }, [mode]);

  const selectGame = (id: number) => {
    manualSelection = { appId: id, running: runningAppId() };
    setAppId(id);
    saveLastApp(id);
  };

  // Looks up where the game's config file is (Ludusavi manifest). Only when needed: the config page asks for it,
  // and the menu asks for it while the game has no config path yet (so it can be filled in automatically).
  const detectReq = useRef(0);
  const detect = useCallback(async () => {
    if (appId === null) return;
    const req = ++detectReq.current;
    const idStr = String(appId);
    try {
      const d = await withTimeout(detectConfig(idStr));
      if (req !== detectReq.current) return;
      if (d.auto_filled) {
        toast(`Config path set automatically:\n${d.auto_filled}`);
        const s2 = await withTimeout(getStatus(idStr));
        if (req === detectReq.current) {
          setStatus(s2);
          if (!manualDirty.current) setManualPath(s2.game?.linux_path ?? "");
        }
      }
      if (req !== detectReq.current) return;
      setDetection(d);
      const files = d.candidates.filter((c) => c.found && c.kind === "file");
      setPicked((prev) => (files.some((c) => c.path === prev) ? prev : files[0]?.path ?? null));
    } catch {
      if (req === detectReq.current) setDetection(null);
    }
  }, [appId]);

  const refresh = useCallback(async () => {
    const req = ++reqRef.current;
    const idStr = appId !== null ? String(appId) : "";
    let s: Status;
    try {
      s = await withTimeout(getStatus(idStr));
    } catch (e) {
      if (req === reqRef.current) setBackendError(`${e}`);
      return;
    }
    if (req !== reqRef.current) return;
    setBackendError(null);
    setStatus(s);
    if (!manualDirty.current) setManualPath(s.game?.linux_path ?? "");

    if (mode === "menu" && appId !== null) {
      if (s.manifest.ready && s.game?.folder_exists && s.game.config_state === "unset") {
        void detect();
      }
      const opts = await readLaunchOptions(appId);
      if (req === reqRef.current) setLaunchOpts(opts);
    }
  }, [appId, mode, detect]);

  // Slightly delayed, so the heavy work does not run while the dropdown is still closing
  useEffect(() => {
    setLaunchOpts(undefined);
    setDetection(null);
    setPicked(null);
    manualDirty.current = false;
    const timer = setTimeout(refresh, 250);
    return () => clearTimeout(timer);
  }, [refresh]);

  // Guarded with a ref instead of a disabled state: disabling the button that has the gamepad focus makes
  // Steam move the focus away (to the title bar buttons), which caused random pages to open.
  const run = async (fn: () => Promise<void>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    try {
      await fn();
    } catch (e) {
      toast(`Error: ${e}`);
    } finally {
      busyRef.current = false;
    }
  };

  const wrapperSet = typeof launchOpts === "string" && hasWrapper(launchOpts);

  // ---- setup actions
  const initGlobal = () =>
    run(async () => {
      toastResult(await withTimeout(initStructure("", "")));
      await refresh();
    });

  // Adds the wrapper to the launch options of the selected game (reads them fresh, never writes after a failed read)
  const addLaunchOption = async (st: Status | null): Promise<void> => {
    if (appId === null || !st) return;
    const opts = await readLaunchOptions(appId);
    if (opts === null) {
      toast("Could not read the current launch options, nothing was changed.");
      return;
    }
    if (!st.script_exists) {
      toast(`${st.script.launch_path} is not installed. Install it from the settings (gear icon).`);
      return;
    }
    if (!st.script_executable) {
      toast("The script is not executable. Install it again from the settings (gear icon).");
      return;
    }
    const { options, changed } = addWrapper(opts, st.script.launch_path);
    setLaunchOpts(changed ? options : opts);
    if (!changed) {
      toast("The launch option is already set.");
      return;
    }
    writeLaunchOptions(appId, options);
    toast(`Launch options for ${game?.name ?? "the game"}:\n${options}`);
  };

  // First time setup of a game: create its folder and set the launch option
  const initGame = () =>
    run(async () => {
      const idStr = appId !== null ? String(appId) : "";
      const res = await withTimeout(initStructure(idStr, game?.name ?? ""));
      toastResult(res);
      if (res.ok) {
        const s2 = await withTimeout(getStatus(idStr));
        setStatus(s2);
        await addLaunchOption(s2);
      }
      await refresh();
    });

  const doInstallScript = () =>
    run(async () => {
      toastResult(await withTimeout(installScript()));
      await refresh();
    });

  const onInstallScript = () => {
    const state = status?.script.state;
    if (state === "linked" || state === "copy-current") {
      toast("The script is already up to date.");
      return;
    }
    if (state === "copy-outdated" || state === "other") {
      showModal(
        <ConfirmModal
          strTitle="Replace docked-n-loaded.py?"
          strDescription="The existing ~/docked-n-loaded.py will be saved as docked-n-loaded.py.bak and replaced by the version bundled with this plugin."
          strOKButtonText="Replace"
          onOK={() => afterModal(doInstallScript)}
          onCancel={markModalAction}
        />
      );
    } else {
      doInstallScript();
    }
  };

  const onUpdateManifest = () =>
    run(async () => {
      toast("Fetching the Ludusavi manifest, this can take a minute...");
      toastResult(await withTimeout(updateManifest(), 600000));
      await refresh();
    });

  // ---- launch options (used by the per-game "Uninstall" page)
  const loadLaunchOptions = useCallback(async () => {
    if (appId === null) return;
    setLaunchOpts(await readLaunchOptions(appId));
  }, [appId]);

  const onAddLaunchOption = () =>
    run(async () => {
      await addLaunchOption(status);
    });

  // ---- uninstall (every action asks for confirmation first)
  const confirmThen = (title: string, description: string, okText: string, action: () => void) => {
    showModal(
      <ConfirmModal
        strTitle={title}
        strDescription={description}
        strOKButtonText={okText}
        onOK={() => afterModal(action)}
        onCancel={markModalAction}
      />
    );
  };

  const onRemoveLaunchOption = () =>
    confirmThen(
      "Remove the launch option?",
      "The script is taken out of this game's launch options. Your other launch options are kept.",
      "Remove",
      () =>
        run(async () => {
          const opts = appId !== null ? await readLaunchOptions(appId) : null;
          if (appId === null || opts === null) {
            toast("Could not read the current launch options, nothing was changed.");
            return;
          }
          const { options, changed } = removeWrapper(opts);
          if (!changed) {
            toast("The launch option is not set.");
            setLaunchOpts(opts);
            return;
          }
          writeLaunchOptions(appId, options);
          setLaunchOpts(options);
          toast(options ? `Launch options for ${game?.name ?? "the game"}:\n${options}` : "Launch options cleared.");
        })
    );

  const onRemoveGameData = () =>
    confirmThen(
      "Remove this game's data?",
      "This deletes the game's folder: both profiles, its backups, its settings and environment variables. The launch option is not changed. It cannot be undone.",
      "Delete",
      () =>
        run(async () => {
          toastResult(await withTimeout(removeGame(appId !== null ? String(appId) : "")));
          await refresh();
        })
    );

  const onRemoveAllLaunchOptions = () =>
    confirmThen(
      "Remove the launch option from all games?",
      "docked-n-loaded.py is taken out of the launch options of every game that has it. Your other launch options are kept.",
      "Remove",
      () =>
        run(async () => {
          const all = await loadAllGames();
          toast(`Checking ${all.length} games...`);
          const { removed, unreadable } = await removeWrapperFromAll(all.map((x) => x.appid));
          toast(
            `Removed the launch option from ${removed} game${removed === 1 ? "" : "s"}.` +
              (unreadable ? ` ${unreadable} could not be read and were left untouched.` : "")
          );
          await refresh();
        })
    );

  const onRemoveStructure = () =>
    confirmThen(
      "Remove the whole folder structure?",
      "This deletes the settings folder with ALL saved iGPU/eGPU profiles, per-game settings, environment variables, GPU settings and the Ludusavi manifest. It cannot be undone.",
      "Delete everything",
      () =>
        run(async () => {
          toastResult(await withTimeout(removeStructure()));
          await refresh();
        })
    );

  const onRemoveManifest = () =>
    confirmThen(
      "Remove the Ludusavi manifest?",
      "The downloaded manifest is deleted. Config files are not detected automatically until you download it again.",
      "Remove",
      () =>
        run(async () => {
          toastResult(await withTimeout(removeManifest()));
          await refresh();
        })
    );

  const onRemoveScript = () =>
    confirmThen(
      "Remove docked-n-loaded.py from your home folder?",
      (status?.script.state === "other"
        ? "This file was not installed by the plugin, it is your own script. "
        : "") +
        "Games that still have it in their launch options will not start until you remove it there.",
      "Remove",
      () =>
        run(async () => {
          toastResult(await withTimeout(removeScript()));
          await refresh();
        })
    );

  // ---- profiles
  const doSave = (mode: Mode) =>
    run(async () => {
      if (appId === null) return;
      toastResult(await withTimeout(saveConfig(String(appId), mode)));
      await refresh();
    });

  // No confirmation dialog: the profile that gets replaced is kept as a backup, and a dialog opened from the
  // quick access menu would close the menu.
  const onSave = (mode: Mode) => {
    void doSave(mode);
  };

  const onToggleSaveOnExit = (value: boolean) =>
    run(async () => {
      if (appId === null) return;
      toastResult(await withTimeout(setGameOption(String(appId), "save_on_exit", value)));
      await refresh();
    });

  // ---- config file location
  const onSetPath = (path: string) =>
    run(async () => {
      if (appId === null) return;
      const res = await withTimeout(setConfigPath(String(appId), path));
      toastResult(res);
      if (res.ok) manualDirty.current = false;
      await refresh();
    });

  // ---- show a file (config file, profile, or a detected file) in a viewer
  const openFile = async (kind: FileKind, path = "") => {
    if (appId === null) return;
    try {
      const res = await withTimeout(readFile(String(appId), kind, path));
      if (!res.ok) {
        toast(res.message);
        return;
      }
      showModal(<FileViewer data={res} />);
    } catch (e) {
      toast(`Error: ${e}`);
    }
  };

  // from the quick access menu: a full screen page instead of a dialog (a dialog would close the menu)
  const viewFileFullscreen = (kind: FileKind, path = "") => {
    if (appId !== null) showFileFullscreen(appId, kind, path);
  };

  const onBrowse = async () => {
    if (appId === null || !g) return;
    // Keep the folder of the current config file; otherwise start where Ludusavi points
    // (inside the game's prefix if possible), then the prefix itself.
    const start = g.browse_source !== "config" && detection?.browse_start ? detection.browse_start : g.browse_start;
    let chosen: { path: string; realpath: string };
    try {
      chosen = await openFilePicker(
        FileSelectionType.FILE,
        start,
        true, // include files
        true, // include folders (needed to navigate)
        undefined,
        undefined,
        true, // show hidden files/folders
        true // allow any file extension
      );
    } catch {
      return; // cancelled
    }
    await onSetPath(chosen.path);
  };

  const editManualPath = (value: string) => {
    manualDirty.current = true;
    setManualPath(value);
  };

  return {
    games, appId, game, selectGame, status, g, backendError, launchOpts, wrapperSet,
    detection, picked, setPicked, manualPath, editManualPath,
    refresh, detect, openFile, viewFileFullscreen, initGlobal, initGame, onInstallScript, onUpdateManifest,
    loadLaunchOptions, onAddLaunchOption, onRemoveLaunchOption, onRemoveGameData, onRemoveAllLaunchOptions, onRemoveStructure,
    onRemoveManifest, onRemoveScript, onSave, onToggleSaveOnExit, onSetPath, onBrowse,
  };
}

export type GameCtx = ReturnType<typeof useGame>;
