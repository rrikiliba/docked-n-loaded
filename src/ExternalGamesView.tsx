import { ButtonItem, ConfirmModal, Field, TextField, showModal } from "@decky/ui";
import { useCallback, useEffect, useRef, useState } from "react";

import { ExternalGame, Shortcut, addExternalGame, findShortcuts, listExternalGames, removeExternalGame } from "./backend";
import { Row, Section, Wrap } from "./ui";
import { invalidateGames } from "./useGame";
import { toast, toastResult, withTimeout } from "./util";

/**
 * Full screen page: games from other launchers that were added to Steam as non-Steam shortcuts.
 * Games in this list show up in the game list of the menu like any other game.
 */
export function ExternalGamesView() {
  const [games, setGames] = useState<ExternalGame[] | null>(null);
  const [shortcuts, setShortcuts] = useState<Shortcut[] | null>(null);
  const [name, setName] = useState("");
  const [appId, setAppId] = useState("");
  const busyRef = useRef(false);

  const load = useCallback(async () => {
    try {
      const [list, found] = await Promise.all([withTimeout(listExternalGames()), withTimeout(findShortcuts())]);
      setGames(list);
      setShortcuts(found);
    } catch (e) {
      toast(`Backend error: ${e}`);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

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

  const add = (id: string, gameName: string, onDone?: () => void) =>
    run(async () => {
      const res = await withTimeout(addExternalGame(id, gameName, false));
      toastResult(res);
      if (res.ok) {
        invalidateGames();
        onDone?.();
      }
      await load();
    });

  const remove = (game: ExternalGame) =>
    run(async () => {
      const res = await withTimeout(removeExternalGame(String(game.appid)));
      toastResult(res);
      invalidateGames();
      await load();
    });

  const confirmRemove = (game: ExternalGame) =>
    showModal(
      <ConfirmModal
        strTitle={`Remove ${game.name}?`}
        strDescription={
          (game.initialized ? "This game still has profiles and settings. " : "") +
          "Use Set up > Uninstall for this game first (select it in the menu): that removes its launch option and its data. " +
          "Once it is off this list you can no longer select it in the menu. Removing it here only takes it off the game list."
        }
        strOKButtonText="Remove from list"
        onOK={() => remove(game)}
      />
    );

  return (
    <>
      <Section title="External games">
        {games === null && (
          <Row>
            <Field label="Loading..." focusable />
          </Row>
        )}
        {games !== null && games.length === 0 && (
          <Row>
            <Field label="No external games yet" description="Add the non-Steam games you want to manage below." focusable />
          </Row>
        )}
        {games?.map((game) => (
          <Row key={game.appid}>
            <ButtonItem
              label={game.name}
              description={<Wrap>{`App ID ${game.appid}${game.initialized ? ", has data" : ""}`}</Wrap>}
              layout="inline"
              onClick={() => confirmRemove(game)}
            >
              Remove
            </ButtonItem>
          </Row>
        ))}
      </Section>

      <Section title="Add from your Steam shortcuts">
        {shortcuts !== null && shortcuts.length === 0 && (
          <Row>
            <Field
              label="No new shortcuts found"
              description="Steam's own list of non-Steam shortcuts has nothing that is not in the list yet."
              focusable
            />
          </Row>
        )}
        {shortcuts?.map((sc) => (
          <Row key={sc.appid}>
            <ButtonItem
              label={sc.name}
              description={<Wrap>{`App ID ${sc.appid}`}</Wrap>}
              layout="inline"
              onClick={() => add(String(sc.appid), sc.name)}
            >
              Add
            </ButtonItem>
          </Row>
        ))}
      </Section>

      <Section title="Add manually">
        <Row>
          <TextField label="Name" value={name} onChange={(e: any) => setName(e.target.value)} />
        </Row>
        <Row>
          <TextField
            label="App ID"
            description="The number Steam uses for the shortcut, normally above 2147483647"
            value={appId}
            onChange={(e: any) => setAppId(e.target.value.replace(/\D/g, ""))}
          />
        </Row>
        <Row>
          <ButtonItem
            layout="below"
            onClick={() => {
              if (!appId) {
                toast("Enter the App ID first.");
                return;
              }
              add(appId, name, () => {
                setName("");
                setAppId("");
              });
            }}
          >
            Add game
          </ButtonItem>
        </Row>
      </Section>
    </>
  );
}
