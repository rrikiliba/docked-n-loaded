import { callable } from "@decky/api";

export type ProfileState = "missing" | "empty" | "filled";
export type ConfigState = "unknown" | "unset" | "missing" | "empty" | "ok";
export type Mode = "igpu" | "egpu";

export interface ProfileInfo {
  state: ProfileState;
  size: number;
  modified: number | null;
}

export interface GameStatus {
  folder_exists: boolean;
  settings_error: string | null;
  name: string | null;
  linux_path: string;
  browse_start: string;
  browse_source: "config" | "prefix" | "home"; // why the browser starts there
  save_on_exit: boolean;
  config_state: ConfigState;
  profiles: Record<Mode, ProfileInfo>;
  active_profile: "igpu" | "egpu" | "both" | "none" | null;
}

export interface ManifestInfo {
  ready: boolean;
  games: number;
  built: number | null;
  source: "github" | "local" | null;
}

export interface Candidate {
  path: string;
  found: boolean;
  kind: "file" | "dir";
}

export interface Detection {
  manifest_ready: boolean;
  in_manifest: boolean;
  game_name: string | null;
  prefix_found: boolean;
  candidates: Candidate[];
  auto_filled: string | null;
  browse_start: string | null; // a folder Ludusavi points to (preferably inside the prefix)
}

export type ScriptState = "missing" | "linked" | "copy-current" | "copy-outdated" | "other";

export interface ScriptInfo {
  state: ScriptState;
  bundled_exists: boolean;
  bundled_version: string | null;
  installed_version: string | null;
  path: string;
  launch_path: string; // "~/docked-n-loaded.py", used verbatim in the launch options
}

export interface Status {
  manifest: ManifestInfo;
  script: ScriptInfo;
  base_dir: string;
  structure_ready: boolean;
  script_path: string;
  script_exists: boolean;
  script_executable: boolean;
  game: GameStatus | null;
}

export interface ActionResult {
  ok: boolean;
  message: string;
}

// Pass "" as appId to get the global status only.
export const getStatus = callable<[appId: string], Status>("get_status");
// Creates the global folders; also the game's folder when appId is not "".
export const initStructure = callable<[appId: string, name: string], ActionResult>("init_structure");
// Copies the game's current config file into igpu.conf / egpu.conf.
export const saveConfig = callable<[appId: string, mode: Mode], ActionResult>("save_config");

// Downloads the Ludusavi manifest (or reuses a local Ludusavi copy) and indexes it. Can take a while.
export const updateManifest = callable<[], ActionResult>("update_manifest");
// Looks up the game's config location(s) in the manifest and checks which exist on disk.
export const detectConfig = callable<[appId: string], Detection>("detect_config");
// Stores the path of the game's real config file (linux_path in settings.json).
export const setConfigPath = callable<[appId: string, path: string], ActionResult>("set_config_path");

export interface InstallResult extends ActionResult {
  mode?: "linked" | "copy" | "copy-current";
}
// Links (or, if that is not possible, copies) the bundled docked-n-loaded.py to ~/docked-n-loaded.py.
export const installScript = callable<[], InstallResult>("install_script");

export interface Gpu {
  line: string; // the raw lspci line, used as the key
  name: string;
  is_egpu: boolean;
  identifier: string;
  custom_name: string; // the name given to this eGPU, "" if none
}

export interface GpuInfo {
  gpus: Gpu[];
  identifiers: string[];
  docked: boolean;
  matched: string | null;
  matched_label: string | null; // custom name of the active eGPU, if it has one
  error: string | null;
}

export const getGpus = callable<[], GpuInfo>("get_gpus");
export const setEgpu = callable<[line: string, enable: boolean], ActionResult>("set_egpu");
// Names an eGPU; the name is shown in the toast when a game starts with it. "" resets it.
export const setEgpuName = callable<[line: string, name: string], ActionResult>("set_egpu_name");

export type EnvMap = Record<string, string>;
export type EnvScope = "global" | "game";

export interface EnvData {
  global: Record<Mode, EnvMap>;
  game: Record<Mode, EnvMap> | null; // null if the game is not initialized
  error?: string;
}

export const getEnv = callable<[appId: string], EnvData>("get_env");
export const setEnvVar = callable<[scope: EnvScope, mode: Mode, appId: string, key: string, value: string], ActionResult>(
  "set_env_var"
);
export const removeEnvVar = callable<[scope: EnvScope, mode: Mode, appId: string, key: string], ActionResult>(
  "remove_env_var"
);

export const setGameOption = callable<[appId: string, option: "save_on_exit", value: boolean], ActionResult>(
  "set_game_option"
);

export interface GameEntry {
  appid: number;
  name: string;
  initialized: boolean;
}
// Installed Steam games (from the appmanifest files) plus every game that already has a folder.
export const listGames = callable<[], GameEntry[]>("list_games");

export interface LogsInfo {
  script: string[]; // tail of egpu_swapper.log (written by docked-n-loaded.py)
  plugin: string[]; // tail of the plugin backend log
}
export const getLogs = callable<[], LogsInfo>("get_logs");

export const removeStructure = callable<[], ActionResult>("remove_structure");
export const removeManifest = callable<[], ActionResult>("remove_manifest");
export const removeScript = callable<[], ActionResult>("remove_script");

export type FileKind = "config" | "igpu" | "egpu" | "path" | "backup"; // backup: path = "<mode>/<backup id>"

export interface FileContent {
  ok: boolean;
  message: string;
  label?: string;
  name?: string;
  path?: string;
  size?: number;
  mtime?: number;
  truncated?: boolean;
  binary?: boolean;
  text?: string | null;
}
// Reads a game's config file or profile ("path" = a file detected by Ludusavi) for display.
export const readFile = callable<[appId: string, kind: FileKind, path: string], FileContent>("read_file");

export interface BackupEntry {
  id: string;
  ts: number; // when the backup was made (epoch seconds)
  size: number;
  same_as_current: boolean;
}

export interface ProfileBackups {
  current: ProfileInfo;
  backups: BackupEntry[]; // newest first
}

export type BackupData = Record<Mode, ProfileBackups>;
export type BackupAction = "restore" | "delete" | "delete_all" | "delete_current";

export const listBackups = callable<[appId: string], BackupData>("list_backups");
// restore: backs up the current profile first. delete_all: all backups of that profile.
// delete_current: empties the current profile (no backup is kept).
export const backupAction = callable<[appId: string, action: BackupAction, mode: Mode, id: string], ActionResult>(
  "backup_action"
);

export interface DiffSource {
  id: string; // "igpu" | "egpu" | "config" | "backup:<mode>/<id>"
  label: string;
}
export interface DiffLine {
  t: "hdr" | "hunk" | "add" | "del" | "ctx";
  s: string;
}
export interface DiffResult {
  ok: boolean;
  message: string;
  identical?: boolean;
  bytes_equal?: boolean;
  added?: number;
  removed?: number;
  truncated?: boolean;
  lines?: DiffLine[];
  from_label?: string;
  to_label?: string;
}

export const getDiffSources = callable<[appId: string], DiffSource[]>("get_diff_sources");
export const getDiff = callable<[appId: string, fromId: string, toId: string], DiffResult>("get_diff");

// Deletes one game's folder (profiles, settings, backups). The launch option is left alone.
export const removeGame = callable<[appId: string], ActionResult>("remove_game");

export interface ExternalGame {
  appid: number;
  name: string;
  initialized: boolean; // has profiles / settings
}
export interface Shortcut {
  appid: number;
  name: string;
}

// External games = non-Steam shortcuts that are added by hand, so they show up in the game list
export const listExternalGames = callable<[], ExternalGame[]>("list_external_games");
// keepExisting: an entry that is already in the list is left as it is (used for the automatic adding)
export const addExternalGame = callable<[appId: string, name: string, keepExisting: boolean], ActionResult>(
  "add_external_game"
);
export const removeExternalGame = callable<[appId: string], ActionResult>("remove_external_game");
// Non-Steam shortcuts found in Steam's own shortcuts.vdf that are not in the list yet
export const findShortcuts = callable<[], Shortcut[]>("find_shortcuts");
