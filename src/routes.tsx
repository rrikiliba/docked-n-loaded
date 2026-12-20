import { Field, SidebarNavigation } from "@decky/ui";
import { useEffect, useState } from "react";
import type { ReactNode } from "react";

import { BackupsView } from "./BackupsView";
import { ConfigView } from "./ConfigView";
import { DiffView } from "./DiffView";
import { EnvEditor } from "./EnvEditor";
import { ErrorBoundary } from "./ErrorBoundary";
import { ExternalGamesView } from "./ExternalGamesView";
import { FileBody } from "./FileViewer";
import { GameUninstallView } from "./GameUninstall";
import { GlobalEnvPage, GpusPage, LogsPage, LudusaviPage, ScriptPage, UninstallPage } from "./GlobalView";
import { FileContent, readFile } from "./backend";
import { FILE_ROUTE, getPendingFile } from "./nav";
import { PageBody, Wrap } from "./ui";
import { useGame } from "./useGame";
import { TITLE, withTimeout } from "./util";

/** Route paths registered with Decky's routerHook. */
export const SETTINGS_ROUTE = "/decky-plugin/settings";
export const GAME_ROUTE = "/decky-plugin/game";
export { FILE_ROUTE };

/** Full screen: settings that apply to every game. */
function SettingsPage() {
  const s = useGame("global");
  const page = (content: ReactNode) => <PageBody>{content}</PageBody>;
  return (
    <SidebarNavigation
    title={TITLE}
    showTitle
    pages={[
      { title: "Script and folders", content: page(<ScriptPage s={s} />) },
          { title: "GPUs", content: page(<GpusPage />) },
          { title: "Environment variables", content: page(<GlobalEnvPage />) },
          { title: "External games", content: page(<ExternalGamesView />) },
          { title: "Ludusavi manifest", content: page(<LudusaviPage s={s} />) },
          { title: "Logs", content: page(<LogsPage s={s} />) },
          { title: "Uninstall", content: page(<UninstallPage s={s} />) },
    ]}
    />
  );
}

/** Full screen: config file location and environment variables of the game selected in the QAM. */
function GamePage() {
  const s = useGame("game");
  const page = (content: ReactNode) => <PageBody>{content}</PageBody>;
  return (
    <SidebarNavigation
    title={s.game?.name ?? TITLE}
    showTitle
    pages={[
      { title: "Config file", content: page(<ConfigView s={s} />) },
          {
            title: "Environment variables",
            content: page(<EnvEditor scope="game" appId={s.appId} title="Environment variables (this game)" />),
          },
          { title: "Profile diff", content: page(<DiffView s={s} />) },
          { title: "Backups", content: page(<BackupsView s={s} />) },
          { title: "Uninstall", content: page(<GameUninstallView s={s} />) },
    ]}
    />
  );
}

/** Full screen: one file (config file, profile or backup) opened from the quick access menu. */
function FilePage() {
  const req = getPendingFile();
  const [data, setData] = useState<FileContent | null>(null);

  useEffect(() => {
    if (!req) return;
    withTimeout(readFile(String(req.appId), req.kind, req.path))
    .then(setData)
    .catch((e) => setData({ ok: false, message: `${e}` }));
  }, []);

  const body = !req ? (
    <Field label="Nothing to show" focusable />
  ) : !data ? (
    <Field label="Loading..." focusable />
  ) : data.ok ? (
    <FileBody data={data} />
  ) : (
    <Field label="Cannot show the file" description={<Wrap>{data.message}</Wrap>} focusable />
  );

  return (
    <SidebarNavigation
    title={data?.label ?? TITLE}
    showTitle
    pages={[{ title: data?.name ?? "File", content: <PageBody>{body}</PageBody> }]}
    />
  );
}

export const FileRoute = () => (
  <ErrorBoundary>
  <FilePage />
  </ErrorBoundary>
);

export const SettingsRoute = () => (
  <ErrorBoundary>
  <SettingsPage />
  </ErrorBoundary>
);

export const GameRoute = () => (
  <ErrorBoundary>
  <GamePage />
  </ErrorBoundary>
);
