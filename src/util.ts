import { toaster } from "@decky/api";
import type { ActionResult } from "./backend";

export const TITLE = "Docked n Loaded";

// Every message is shown as a toast AND kept in a history that the Logs page displays.
export interface LogEntry {
  ts: number;
  text: string;
}

const history: LogEntry[] = [];
const listeners = new Set<() => void>();

export function getHistory(): LogEntry[] {
  return history;
}

export function addLog(text: string) {
  history.unshift({ ts: Date.now(), text });
  if (history.length > 100) history.length = 100;
  listeners.forEach((cb) => cb());
}

export function clearHistory() {
  history.length = 0;
  listeners.forEach((cb) => cb());
}

export function onNotice(cb: () => void): () => void {
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}

export function toast(body: string) {
  toaster.toast({ title: TITLE, body });
  addLog(body);
}

export function toastResult(res: ActionResult) {
  toast(res.message);
}

// After a confirmation dialog closes, Steam moves the gamepad focus and the same button press can
// still reach whatever gets focus (the title bar buttons of the plugin or of Decky). So the action
// starts a moment after the dialog closed, and our own title bar button ignores presses right after.
let lastModalActionAt = 0;

export function markModalAction() {
  lastModalActionAt = Date.now();
}

export function recentlyClosedModal(): boolean {
  return Date.now() - lastModalActionAt < 800;
}

export function afterModal(fn: () => void) {
  markModalAction();
  setTimeout(fn, 300);
}

export function formatSize(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KB`;
}

/** Rejects if the plugin backend does not answer, instead of leaving buttons disabled forever. */
export function withTimeout<T>(p: Promise<T>, ms = 20000): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new Error("The plugin backend did not respond. Check the Decky logs (~/homebrew/logs).")),
      ms
    );
    p.then(
      (v) => {
        clearTimeout(timer);
        resolve(v);
      },
      (e) => {
        clearTimeout(timer);
        reject(e);
      }
    );
  });
}
