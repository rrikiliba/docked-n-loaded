import { addEventListener, definePlugin, removeEventListener, routerHook, toaster } from "@decky/api";
import { DialogButton, Field, Navigation, staticClasses } from "@decky/ui";
import { FaCog } from "react-icons/fa";

import { ErrorBoundary } from "./ErrorBoundary";
import { GameView } from "./GameView";
import { FileSlidersIcon } from "./icons";
import { GAME_ROUTE, GameRoute, SETTINGS_ROUTE, SettingsRoute } from "./routes";
import { Row, Section } from "./ui";
import { useGame } from "./useGame";
import { TITLE, addLog, recentlyClosedModal } from "./util";

function openRoute(route: string) {
  if (recentlyClosedModal()) return; // a leftover press from a confirmation dialog
  Navigation.CloseSideMenus();
  Navigation.Navigate(route);
}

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
    },
  };
});
