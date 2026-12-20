import { ButtonItem, DropdownItem, Field, ToggleField } from "@decky/ui";
import { useMemo } from "react";

import { Mode, ProfileInfo } from "./backend";
import { NavButton, Row, Section } from "./ui";
import { GameCtx } from "./useGame";

function formatSize(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KB`;
}

function profileText(p: ProfileInfo): string {
  if (p.state === "filled") return `Saved (${formatSize(p.size)})`;
  if (p.state === "empty") return "Empty";
  return "Missing";
}

const CONFIG_TEXT: Record<string, string> = {
  ok: "Found",
  unset: "Path not set",
  missing: "File not found",
  empty: "Empty",
  unknown: "-",
};

const ACTIVE_TEXT: Record<string, string> = {
  igpu: "iGPU profile",
  egpu: "eGPU profile",
  both: "Both (identical)",
  none: "Neither",
};

/** Main view: choose a game and handle only that game. */
export function GameView({ s, openGamePage }: { s: GameCtx; openGamePage: () => void }) {
  const { game, g, status } = s;
  // Same array between renders, so the open dropdown is not rebuilt underneath the gamepad
  const gameOptions = useMemo(
    () => s.games.map((x) => ({ data: x.appid, label: x.running ? `${x.name} (running)` : x.name })),
    [s.games]
  );
  const launchText =
    s.launchOpts === undefined ? "..." : s.launchOpts === null ? "Unavailable" : s.wrapperSet ? "Set" : "Not set";
  const folderText = !g
    ? "..."
    : g.settings_error && g.folder_exists
    ? "settings.json problem"
    : g.folder_exists
    ? "Ready"
    : "Not initialized";
  const canSave = !!g && g.folder_exists && g.config_state === "ok";
  const saveBtn = (mode: Mode, label: string) => (
    <Row>
      <ButtonItem layout="below" disabled={!canSave} onClick={() => s.onSave(mode)}>
        {label}
      </ButtonItem>
    </Row>
  );

  return (
    <>
      <Section title="Game">
        <Row>
          <DropdownItem
            label="Game"
            strDefaultLabel={s.games.length ? "Select a game" : "No games found"}
            rgOptions={gameOptions}
            selectedOption={s.appId}
            onChange={(opt: { data: any }) => s.selectGame(opt.data as number)}
          />
        </Row>
      </Section>

      {game && (
        <>
          <Section title="Status">
            <Row>
              <Field label="Game folder" focusable>
                {folderText}
              </Field>
            </Row>
            <Row>
              <Field label="Launch option" focusable>
                {launchText}
              </Field>
            </Row>
            <Row>
              <Field label="Config file" focusable onClick={() => s.viewFileFullscreen("config")}>
                {g ? CONFIG_TEXT[g.config_state] : "..."}
              </Field>
            </Row>
            <Row>
              <Field label="iGPU profile" focusable onClick={() => s.viewFileFullscreen("igpu")}>
                {g ? profileText(g.profiles.igpu) : "..."}
              </Field>
            </Row>
            <Row>
              <Field label="eGPU profile" focusable onClick={() => s.viewFileFullscreen("egpu")}>
                {g ? profileText(g.profiles.egpu) : "..."}
              </Field>
            </Row>
            {g?.active_profile && (
              <Row>
                <Field label="Config matches" focusable>
                  {ACTIVE_TEXT[g.active_profile]}
                </Field>
              </Row>
            )}
          </Section>

          <Section title="Save current config as">
            {saveBtn("igpu", "iGPU profile")}
            {saveBtn("egpu", "eGPU profile")}
            {g && (
              <Row>
                <ToggleField
                  label="Save config back on exit"
                  description="After the game closes, store its config in the profile that was active"
                  checked={g.save_on_exit}
                  disabled={!g.folder_exists}
                  onChange={s.onToggleSaveOnExit}
                />
              </Row>
            )}
          </Section>

          <Section title="This game">
            {g && !g.folder_exists ? (
              <NavButton label="Initialize this game" arrow={false} onClick={s.initGame} />
            ) : (
              <NavButton label="Set up" onClick={openGamePage} />
            )}
          </Section>
        </>
      )}

      {status && !status.structure_ready && (
        <Section>
          <Row>
            <Field label="Not set up yet" description="Open the settings (gear icon, top right) > Script and folders" />
          </Row>
        </Section>
      )}
    </>
  );
}
