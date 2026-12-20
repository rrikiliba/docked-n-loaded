import { addEventListener, definePlugin, removeEventListener, routerHook, toaster } from "@decky/api";
import { DialogButton, Field, staticClasses } from "@decky/ui";
import { FaCog } from "react-icons/fa";

import { ErrorBoundary } from "./ErrorBoundary";
import { GameView } from "./GameView";
import { FileSlidersIcon } from "./icons";
import { openRoute } from "./nav";
import { FILE_ROUTE, FileRoute, GAME_ROUTE, GameRoute, SETTINGS_ROUTE, SettingsRoute } from "./routes";
import { Row, Section } from "./ui";
import { useGame } from "./useGame";
import { TITLE, addLog } from "./util";

/** The quick access menu: pick a game and handle that game. Everything else is on full screen pages. */
function Root() {
  const s = useGame();
  return (
    <>
      {s.backendError && (
        <Section>
          <Row>
            <Field label="Plugin backend not responding" description="Open the settings (gear icon) > Logs" />
          </Row>
        </Section>
      )}
      <GameView s={s} openGamePage={() => openRoute(GAME_ROUTE)} />
    </>
  );
}

export default definePlugin(() => {
  routerHook.addRoute(SETTINGS_ROUTE, SettingsRoute, { exact: true });
  routerHook.addRoute(GAME_ROUTE, GameRoute, { exact: true });
  routerHook.addRoute(FILE_ROUTE, FileRoute, { exact: true });

  // Messages from docked-n-loaded.py (written to the events file, forwarded by the backend)
  const onEvent = (_level: string, title: string, text: string) => {
    toaster.toast({ title: title || TITLE, body: text });
    addLog(text ? `${title}: ${text}` : title);
  };
  addEventListener<[level: string, title: string, text: string]>("egpu_event", onEvent);

  return {
    name: TITLE,
    titleView: (
      <div className={staticClasses.Title} style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <div style={{ marginRight: "auto" }}>{TITLE}</div>
        <DialogButton
          style={{ height: "28px", width: "40px", minWidth: "40px", padding: "10px 12px" }}
          onClick={() => openRoute(SETTINGS_ROUTE)}
        >
          <FaCog style={{ marginTop: "-4px", display: "block" }} />
        </DialogButton>
      </div>
    ),
    content: (
      <ErrorBoundary>
        <Root />
      </ErrorBoundary>
    ),
    icon: <FileSlidersIcon />,
    onDismount() {
      removeEventListener("egpu_event", onEvent);
      routerHook.removeRoute(SETTINGS_ROUTE);
      routerHook.removeRoute(GAME_ROUTE);
      routerHook.removeRoute(FILE_ROUTE);
    },
  };
});
