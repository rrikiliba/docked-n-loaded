import { DialogBody, DialogButton, DialogHeader, DropdownItem, Field, ModalRoot, showModal } from "@decky/ui";
import { useEffect, useRef, useState } from "react";

import { DiffResult, DiffSource, getDiff, getDiffSources } from "./backend";
import { Row, Section } from "./ui";
import { GameCtx } from "./useGame";
import { toast, withTimeout } from "./util";

const COLORS = { hdr: "#8b949e", hunk: "#58a6ff", add: "#3fb950", del: "#f85149", ctx: "inherit" } as const;
const PRE_STYLE = { whiteSpace: "pre-wrap", fontSize: "12px", fontFamily: "monospace", wordBreak: "break-all" } as const;
const LINES_PER_BLOCK = 30;

/** git style unified diff: green added lines, red removed lines, blue hunk headers. */
export function DiffBlocks({ result }: { result: DiffResult }) {
  const lines = result.lines ?? [];
  const blocks: typeof lines[] = [];
  for (let i = 0; i < lines.length; i += LINES_PER_BLOCK) blocks.push(lines.slice(i, i + LINES_PER_BLOCK));

  return (
    <>
      <Field
        label="Changes"
        description={
          result.identical && !result.bytes_equal
            ? "Only the line endings differ"
            : result.truncated
            ? "Only the beginning is shown"
            : undefined
        }
        focusable
      >
        {result.identical ? "No differences" : `+${result.added ?? 0}  -${result.removed ?? 0}`}
      </Field>
      {blocks.map((block, i) => (
        <Field key={i} focusable childrenLayout="below" childrenContainerWidth="max">
          <div style={PRE_STYLE}>
            {block.map((l, j) => (
              <div key={j} style={{ color: COLORS[l.t] }}>
                {l.s === "" ? "\u00a0" : l.s}
              </div>
            ))}
          </div>
        </Field>
      ))}
    </>
  );
}

function DiffModal({ result, closeModal }: { result: DiffResult; closeModal?: () => void }) {
  return (
    <ModalRoot closeModal={closeModal} onCancel={closeModal}>
      <DialogHeader>{`${result.from_label ?? ""} > ${result.to_label ?? ""}`}</DialogHeader>
      <DialogBody>
        <DiffBlocks result={result} />
        <DialogButton onClick={closeModal}>Close</DialogButton>
      </DialogBody>
    </ModalRoot>
  );
}

/** Shows the diff of two sources in a popup. */
export async function openDiffModal(appId: string, fromId: string, toId: string) {
  try {
    const res = await withTimeout(getDiff(appId, fromId, toId));
    if (!res.ok) {
      toast(res.message);
      return;
    }
    showModal(<DiffModal result={res} />);
  } catch (e) {
    toast(`Error: ${e}`);
  }
}

/** Full screen page: pick any two of the profiles, the game's config and the backups. */
export function DiffView({ s }: { s: GameCtx }) {
  const appIdStr = s.appId !== null ? String(s.appId) : "";
  const ready = !!s.g?.folder_exists;
  const [sources, setSources] = useState<DiffSource[]>([]);
  const [from, setFrom] = useState<string | null>(null);
  const [to, setTo] = useState<string | null>(null);
  const [result, setResult] = useState<DiffResult | null>(null);
  const reqRef = useRef(0);

  useEffect(() => {
    if (!ready) {
      setSources([]);
      return;
    }
    getDiffSources(appIdStr)
      .then((list) => {
        setSources(list);
        const ids = list.map((x) => x.id);
        setFrom((cur) => (cur && ids.includes(cur) ? cur : ids.includes("igpu") ? "igpu" : ids[0] ?? null));
        setTo((cur) => (cur && ids.includes(cur) ? cur : ids.includes("egpu") ? "egpu" : ids[1] ?? null));
      })
      .catch((e) => toast(`Backend error: ${e}`));
  }, [appIdStr, ready]);

  useEffect(() => {
    if (!from || !to) {
      setResult(null);
      return;
    }
    const req = ++reqRef.current;
    withTimeout(getDiff(appIdStr, from, to))
      .then((r) => {
        if (req === reqRef.current) setResult(r);
      })
      .catch((e) => toast(`Error: ${e}`));
  }, [appIdStr, from, to]);

  const options = sources.map((x) => ({ data: x.id, label: x.label }));

  return (
    <>
      <Section title="Compare">
        {!ready && (
          <Row>
            <Field label="Initialize this game first" focusable />
          </Row>
        )}
        {ready && sources.length < 2 && (
          <Row>
            <Field label="Nothing to compare yet" description="Save an iGPU and an eGPU profile first." focusable />
          </Row>
        )}
        {ready && sources.length >= 2 && (
          <>
            <Row>
              <DropdownItem
                label="From (red, -)"
                rgOptions={options}
                selectedOption={from}
                onChange={(o: { data: any }) => setFrom(o.data as string)}
              />
            </Row>
            <Row>
              <DropdownItem
                label="To (green, +)"
                rgOptions={options}
                selectedOption={to}
                onChange={(o: { data: any }) => setTo(o.data as string)}
              />
            </Row>
          </>
        )}
      </Section>
      {ready && result && (
        <Section title="Diff">
          {result.ok ? (
            <DiffBlocks result={result} />
          ) : (
            <Row>
              <Field label="Cannot compare" description={result.message} focusable />
            </Row>
          )}
        </Section>
      )}
    </>
  );
}
