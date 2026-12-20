import { Navigation } from "@decky/ui";

import type { FileKind } from "./backend";
import { recentlyClosedModal } from "./util";

export const SETTINGS_ROUTE = "/decky-plugin/settings";
export const GAME_ROUTE = "/decky-plugin/game";
export const FILE_ROUTE = "/decky-plugin/file";

export function openRoute(route: string) {
  if (recentlyClosedModal()) return; // a leftover press from a confirmation dialog
  Navigation.CloseSideMenus();
  Navigation.Navigate(route);
}

// A dialog opened from the quick access menu closes the menu, and Decky then reopens it on the plugin
// list instead of on this plugin. So the menu shows files on a full screen page instead of in a dialog.
export interface FileRequest {
  appId: number;
  kind: FileKind;
  path: string;
}

let pendingFile: FileRequest | null = null;

export function showFileFullscreen(appId: number, kind: FileKind, path = "") {
  pendingFile = { appId, kind, path };
  openRoute(FILE_ROUTE);
}

export function getPendingFile(): FileRequest | null {
  return pendingFile;
}
