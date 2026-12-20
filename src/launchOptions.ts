const WRAPPER_NAME = "docked-n-loaded.py";

export function hasWrapper(current: string): boolean {
  return current.includes(WRAPPER_NAME);
}

/**
 * Inserts the wrapper right before %command% and keeps everything else.
 *   ""                       -> "<script> %command%"
 *   "-novid"                 -> "<script> %command% -novid"   (no %command%: args go after it)
 *   "FOO=1 %command% -x"     -> "FOO=1 <script> %command% -x"
 *   "gamemoderun %command%"  -> "gamemoderun <script> %command%"
 */
export function addWrapper(current: string, scriptPath: string): { options: string; changed: boolean } {
  const opts = current.trim();
  if (hasWrapper(opts)) {
    return { options: current, changed: false };
  }
  const script = /\s/.test(scriptPath) ? `"${scriptPath}"` : scriptPath;
  const idx = opts.indexOf("%command%");
  if (idx === -1) {
    return { options: [script, "%command%", opts].filter(Boolean).join(" "), changed: true };
  }
  const before = opts.slice(0, idx).trim();
  const after = opts.slice(idx);
  return { options: [before, script, after].filter(Boolean).join(" "), changed: true };
}

/**
 * Removes the wrapper again and keeps everything else.
 *   "<script> %command%"          -> ""
 *   "<script> %command% -novid"   -> "-novid"
 *   "FOO=1 <script> %command%"    -> "FOO=1 %command%"
 */
export function removeWrapper(current: string): { options: string; changed: boolean } {
  if (!hasWrapper(current)) {
    return { options: current, changed: false };
  }
  const token = /(^|\s)(?:"[^"]*docked-n-loaded\.py"|'[^']*docked-n-loaded\.py'|[^\s"']*docked-n-loaded\.py)(\s+|$)/;
  let options = current.replace(token, (_m, lead: string) => lead).trim();
  // "%command% -novid" is the same as "-novid", so drop a leading %command% (nothing wraps it anymore)
  if (options.startsWith("%command%")) {
    options = options.slice("%command%".length).trim();
  }
  return { options, changed: true };
}

/**
 * Current launch options of an app, "" if none, or null if they could not be read.
 * Callers must never write launch options after a null result (it would clobber them).
 */
export async function readLaunchOptions(appId: number): Promise<string | null> {
  const w = window as any;
  const details = w.appDetailsStore?.GetAppDetails?.(appId);
  if (details && typeof details.strLaunchOptions === "string") {
    return details.strLaunchOptions;
  }
  return new Promise<string | null>((resolve) => {
    let reg: any;
    const finish = (value: string | null) => {
      clearTimeout(timer);
      setTimeout(() => reg?.unregister?.(), 0);
      resolve(value);
    };
    const timer = setTimeout(() => finish(null), 3000);
    try {
      reg = w.SteamClient?.Apps?.RegisterForAppDetails?.(appId, (d: any) => {
        finish(typeof d?.strLaunchOptions === "string" ? d.strLaunchOptions : null);
      });
      if (!reg) finish(null);
    } catch {
      finish(null);
    }
  });
}

export function writeLaunchOptions(appId: number, options: string): void {
  (window as any).SteamClient.Apps.SetAppLaunchOptions(appId, options);
}

/**
 * Removes the wrapper from the launch options of every given app.
 * Apps whose launch options cannot be read are left untouched and counted.
 */
export async function removeWrapperFromAll(appIds: number[]): Promise<{ removed: number; unreadable: number }> {
  let removed = 0;
  let unreadable = 0;
  const BATCH = 10;
  for (let i = 0; i < appIds.length; i += BATCH) {
    const batch = appIds.slice(i, i + BATCH);
    const results = await Promise.all(batch.map(async (id) => ({ id, opts: await readLaunchOptions(id) })));
    for (const { id, opts } of results) {
      if (opts === null) {
        unreadable++;
        continue;
      }
      const { options, changed } = removeWrapper(opts);
      if (changed) {
        writeLaunchOptions(id, options);
        removed++;
      }
    }
  }
  return { removed, unreadable };
}
