import { ButtonItem, Field } from "@decky/ui";
import { useCallback, useEffect, useState } from "react";

import { EnvEditor } from "./EnvEditor";
import { GpuSection } from "./GpuSection";
import { Row, Section, Wrap } from "./ui";
import { LogsInfo, getLogs } from "./backend";
import { GameCtx } from "./useGame";
import { clearHistory, getHistory, onNotice, toast } from "./util";

export function ScriptPage({ s }: { s: GameCtx }) {
  const { status } = s;
  const sc = status?.script;
  const scriptText = !sc
    ? "..."
    : sc.state === "missing"
    ? "Not installed"
    : sc.state === "linked"
    ? `Linked${sc.installed_version ? ` (v${sc.installed_version})` : ""}`
    : sc.state === "copy-current"
    ? `Copy, current (v${sc.installed_version})`
    : sc.state === "copy-outdated"
    ? `Copy, outdated (v${sc.installed_version})`
    : "Other script (not from this plugin)";
  const upToDate = sc?.state === "linked" || sc?.state === "copy-current";

  return (
    <Section title="Script and folders">
      <Row>
        <Field label="Folder structure" focusable>
          {status ? (status.structure_ready ? "Ready" : "Not initialized") : "..."}
        </Field>
      </Row>
      <Row>
        <Field label="docked-n-loaded.py" focusable>
          {scriptText}
        </Field>
      </Row>
      <Row>
        <ButtonItem layout="below" onClick={s.initGlobal}>
          Initialize folders
        </ButtonItem>
      </Row>
      <Row>
        <ButtonItem layout="below" disabled={!sc || !sc.bundled_exists} onClick={s.onInstallScript}>
          {upToDate ? "Script is up to date" : sc?.state === "missing" ? "Install script" : "Update script"}
        </ButtonItem>
      </Row>
    </Section>
  );
}

export function GpusPage() {
  return <GpuSection />;
}

export function GlobalEnvPage() {
  return <EnvEditor scope="global" appId={null} title="Environment variables (all games)" />;
}

export function LudusaviPage({ s }: { s: GameCtx }) {
  const m = s.status?.manifest;
  const built = m?.built ? new Date(m.built * 1000).toLocaleDateString() : null;
  return (
    <Section title="Ludusavi manifest">
      <Row>
        <Field label="Status" focusable>
          {!m ? "..." : m.ready ? `${m.games} games` : "Not downloaded"}
        </Field>
      </Row>
      {m?.ready && (
        <Row>
          <Field label="Updated" description={m.source === "local" ? "From the local Ludusavi install" : "From GitHub"} focusable>
            {built ?? "-"}
          </Field>
        </Row>
      )}
      <Row>
        <ButtonItem layout="below" onClick={s.onUpdateManifest}>
          {m?.ready ? "Update manifest" : "Download manifest"}
        </ButtonItem>
      </Row>
    </Section>
  );
}

const PRE_STYLE = { whiteSpace: "pre-wrap", fontSize: "11px", fontFamily: "monospace", wordBreak: "break-all" } as const;

export function LogsPage({ s }: { s: GameCtx }) {
  const [logs, setLogs] = useState<LogsInfo | null>(null);
  const [, setTick] = useState(0);

  const load = useCallback(async () => {
    try {
      setLogs(await getLogs());
    } catch (e) {
      toast(`Could not read the logs: ${e}`);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => onNotice(() => setTick((n) => n + 1)), []);

  const messages = getHistory().slice(0, 30);
  const logBlock = (label: string, lines: string[] | undefined, empty: string) => (
    <Row>
      <Field label={label}>
        <div style={PRE_STYLE}>{lines && lines.length ? lines.join("\n") : empty}</div>
      </Field>
    </Row>
  );

  return (
    <>
      <Section title="Messages">
        {s.backendError && (
          <Row>
            <Field label="Plugin backend error" description={<Wrap>{s.backendError}</Wrap>} />
          </Row>
        )}
        {messages.length === 0 && !s.backendError && (
          <Row>
            <Field label="No messages yet" />
          </Row>
        )}
        {messages.map((m) => (
          <Row key={m.ts + m.text}>
            <Field label={new Date(m.ts).toLocaleTimeString()} description={<Wrap>{m.text}</Wrap>} />
          </Row>
        ))}
        <Row>
          <ButtonItem layout="below" onClick={clearHistory}>
            Clear messages
          </ButtonItem>
        </Row>
      </Section>
      <Section title="Logs">
        {logBlock("Launch log (egpu_swapper.log)", logs?.script, "Empty")}
        {logBlock("Plugin backend log", logs?.plugin, "Not available")}
        <Row>
          <ButtonItem layout="below" onClick={load}>
            Reload logs
          </ButtonItem>
        </Row>
      </Section>
    </>
  );
}

export function UninstallPage({ s }: { s: GameCtx }) {
  const item = (label: string, description: string, onClick: () => void) => (
    <Row>
      <ButtonItem label={label} description={description} layout="inline" onClick={onClick}>
        Remove
      </ButtonItem>
    </Row>
  );
  return (
    <Section title="Uninstall">
      {item("Launch options", "Take docked-n-loaded.py out of the launch options of all games", s.onRemoveAllLaunchOptions)}
      {item("Folder structure", "Delete the settings folder with all profiles and settings", s.onRemoveStructure)}
      {item("Ludusavi manifest", "Delete the downloaded manifest", s.onRemoveManifest)}
      {item("docked-n-loaded.py", "Delete ~/docked-n-loaded.py", s.onRemoveScript)}
    </Section>
  );
}
