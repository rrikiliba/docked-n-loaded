import { DialogBody, DialogButton, DialogHeader, Field, ModalRoot } from "@decky/ui";

import { FileContent } from "./backend";
import { Wrap } from "./ui";

const MAX_LINES = 500;
const LINES_PER_BLOCK = 25;
const PRE_STYLE = { whiteSpace: "pre-wrap", fontSize: "12px", fontFamily: "monospace", wordBreak: "break-all" } as const;

function formatSize(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KB`;
}

/**
 * Reusable read-only body for displaying a text file's metadata and contents.
 * The text is split into focusable blocks so the gamepad can scroll through it
 * in both modal and fullscreen views.
 */
export function FileBody({ data }: { data: FileContent }) {
  const lines = (data.text ?? "").split("\n");
  const shown = lines.slice(0, MAX_LINES);
  const blocks: string[] = [];
  for (let i = 0; i < shown.length; i += LINES_PER_BLOCK) {
    blocks.push(shown.slice(i, i + LINES_PER_BLOCK).join("\n"));
  }
  const modified = data.mtime ? new Date(data.mtime * 1000).toLocaleString() : "";
  const cut = data.truncated || lines.length > MAX_LINES;

  return (
    <>
    <Field label="Path" description={<Wrap>{data.path}</Wrap>} focusable />
    <Field label="Size" description={modified ? `Modified ${modified}` : undefined} focusable>
    {formatSize(data.size ?? 0)}
    </Field>
    {data.binary && <Field label="Binary file" description="This file is not text and cannot be shown." focusable />}
    {!data.binary && (data.text ?? "") === "" && <Field label="The file is empty" focusable />}
    {!data.binary &&
      blocks.map((block, i) => (
        <Field key={i} focusable childrenLayout="below" childrenContainerWidth="max">
        <div style={PRE_STYLE}>{block}</div>
        </Field>
      ))}
      {cut && !data.binary && <Field label="Only the beginning of the file is shown" focusable />}
      </>
  );
}

/**
 * Modal wrapper around FileBody for viewing a text file in a dialog.
 */
export function FileViewer({ data, closeModal }: { data: FileContent; closeModal?: () => void }) {
  return (
    <ModalRoot closeModal={closeModal} onCancel={closeModal}>
    <DialogHeader>{`${data.label ?? "File"}: ${data.name ?? ""}`}</DialogHeader>
    <DialogBody>
    <FileBody data={data} />
    <DialogButton onClick={closeModal}>Close</DialogButton>
    </DialogBody>
    </ModalRoot>
  );
}
