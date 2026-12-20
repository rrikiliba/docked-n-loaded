import { ButtonItem, ConfirmModal, DropdownItem, Field, showModal } from "@decky/ui";
import { useCallback, useEffect, useRef, useState } from "react";

import { BackupAction, BackupData, Mode, backupAction, listBackups } from "./backend";
import { openDiffModal } from "./DiffView";
import { Row, Section, Wrap } from "./ui";
import { GameCtx } from "./useGame";
import { afterModal, formatSize, markModalAction, toast, toastResult, withTimeout } from "./util";

const MODE_OPTIONS = [
  { data: "igpu", label: "iGPU profile" },
  { data: "egpu", label: "eGPU profile" },
];

/** Full screen page: backups of a profile, with view, diff, restore and delete. */
export function BackupsView({ s }: { s: GameCtx }) {
  const appIdStr = s.appId !== null ? String(s.appId) : "";
  const ready = !!s.g?.folder_exists;
  const [mode, setMode] = useState<Mode>("igpu");
  const [data, setData] = useState<BackupData | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const busyRef = useRef(false);

  const load = useCallback(async () => {
    if (!ready) {
      setData(null);
      return;
    }
    try {
      setData(await withTimeout(listBackups(appIdStr)));
    } catch (e) {
      toast(`Backend error: ${e}`);
    }
  }, [appIdStr, ready]);

  useEffect(() => {
    load();
  }, [load]);

  const label = mode === "egpu" ? "eGPU" : "iGPU";
  const current = data?.[mode]?.current;
  const entries = data?.[mode]?.backups ?? [];
  const selectedId = entries.some((e) => e.id === selected) ? selected : entries[0]?.id ?? null;

  const act = async (action: BackupAction, id = "") => {
    if (busyRef.current) return;
    busyRef.current = true;
    try {
      toastResult(await withTimeout(backupAction(appIdStr, action, mode, id)));
      await load();
      await s.refresh();
    } catch (e) {
      toast(`Error: ${e}`);
    } finally {
      busyRef.current = false;
    }
  };

  const confirm = (title: string, description: string, okText: string, action: () => void) =>
    showModal(
      <ConfirmModal
        strTitle={title}
        strDescription={description}
        strOKButtonText={okText}
        onOK={() => afterModal(action)}
        onCancel={markModalAction}
      />
    );

  if (!ready) {
    return (
      <Section title="Backups">
        <Row>
          <Field label="Initialize this game first" focusable />
        </Row>
      </Section>
    );
  }

  return (
    <>
      <Section title="Backups">
        <Row>
          <DropdownItem
            label="Profile"
            description="A backup is made before a profile is overwritten (saving, restoring, save on exit). The newest 5 are kept."
            rgOptions={MODE_OPTIONS}
            selectedOption={mode}
            onChange={(o: { data: any }) => setMode(o.data as Mode)}
          />
        </Row>
        <Row>
          <Field label={`Current ${label} profile`} focusable onClick={() => s.openFile(mode)}>
            {!current ? "..." : current.state === "filled" ? `Saved (${formatSize(current.size)})` : current.state === "empty" ? "Empty" : "Missing"}
          </Field>
        </Row>
        {entries.length === 0 ? (
          <Row>
            <Field label="No backups yet" focusable />
          </Row>
        ) : (
          <Row>
            <DropdownItem
              label="Backup"
              rgOptions={entries.map((e) => ({
                data: e.id,
                label: `${new Date(e.ts * 1000).toLocaleString()} (${formatSize(e.size)})${e.same_as_current ? ", same as current" : ""}`,
              }))}
              selectedOption={selectedId}
              onChange={(o: { data: any }) => setSelected(o.data as string)}
            />
          </Row>
        )}
      </Section>

      {selectedId && (
        <Section title="Selected backup">
          <Row>
            <ButtonItem layout="below" onClick={() => s.openFile("backup", `${mode}/${selectedId}`)}>
              View backup
            </ButtonItem>
          </Row>
          <Row>
            <ButtonItem
              layout="below"
              onClick={() => openDiffModal(appIdStr, `backup:${mode}/${selectedId}`, mode)}
            >
              Show diff to the current profile
            </ButtonItem>
          </Row>
          <Row>
            <ButtonItem
              layout="below"
              onClick={() =>
                confirm(
                  `Restore this ${label} backup?`,
                  `The current ${label} profile is replaced by this backup. The current one is kept as a backup first.`,
                  "Restore",
                  () => act("restore", selectedId)
                )
              }
            >
              Restore
            </ButtonItem>
          </Row>
          <Row>
            <ButtonItem
              layout="below"
              onClick={() =>
                confirm("Delete this backup?", "This backup is deleted. It cannot be undone.", "Delete", () =>
                  act("delete", selectedId)
                )
              }
            >
              Delete this backup
            </ButtonItem>
          </Row>
        </Section>
      )}

      <Section title="Delete">
        <Row>
          <ButtonItem
            layout="below"
            onClick={() =>
              entries.length === 0
                ? toast("There are no backups to delete.")
                : confirm(
                `Delete all ${label} backups?`,
                `All ${entries.length} backup${entries.length === 1 ? "" : "s"} of the ${label} profile are deleted. It cannot be undone.`,
                "Delete all",
                () => act("delete_all")
              )
            }
          >
            Delete all backups
          </ButtonItem>
        </Row>
        <Row>
          <ButtonItem
            layout="below"
            onClick={() =>
              !current || current.state === "missing" || current.state === "empty"
                ? toast("The current profile is already empty.")
                : confirm(
                `Empty the current ${label} profile?`,
                `The current ${label} profile is emptied, so no config is swapped in ${label} mode until you save a new one. No backup of it is kept. It cannot be undone.`,
                "Empty profile",
                () => act("delete_current")
              )
            }
          >
            Delete current profile
          </ButtonItem>
        </Row>
        <Row>
          <Field label="To start over" description={<Wrap>Delete the backups and the current profile, then save a fresh profile from the game's config.</Wrap>} />
        </Row>
      </Section>
    </>
  );
}
