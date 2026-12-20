import { ButtonItem } from "@decky/ui";
import { useEffect } from "react";

import { Row, Section, Wrap } from "./ui";
import { GameCtx } from "./useGame";
import { toast } from "./util";

/** Full screen page: add or remove the launch option of this game, or delete the game's data. */
export function GameUninstallView({ s }: { s: GameCtx }) {
  const { loadLaunchOptions } = s;
  useEffect(() => {
    loadLaunchOptions();
  }, [loadLaunchOptions]);

  const state =
    s.launchOpts === undefined ? "Checking..." : s.launchOpts === null ? "Could not be read" : s.wrapperSet ? "Set" : "Not set";
  const onLaunchOption = () => {
    if (typeof s.launchOpts !== "string") {
      toast(s.launchOpts === null ? "The launch options could not be read." : "Still checking the launch options.");
      return;
    }
    if (s.wrapperSet) s.onRemoveLaunchOption();
    else s.onAddLaunchOption();
  };

  return (
    <>
      <Section title="Launch option">
        <Row>
          <ButtonItem label="Launch option" description={<Wrap>{state}</Wrap>} layout="inline" onClick={onLaunchOption}>
            {s.wrapperSet ? "Remove" : "Add"}
          </ButtonItem>
        </Row>
      </Section>
      <Section title="Game data">
        <Row>
          <ButtonItem
            label="Profiles, settings and backups"
            description={<Wrap>Delete this game's folder. The launch option is not changed.</Wrap>}
            layout="inline"
            onClick={s.onRemoveGameData}
          >
            Remove
          </ButtonItem>
        </Row>
      </Section>
    </>
  );
}
