import { ButtonItem, DropdownItem, Field, TextField } from "@decky/ui";

import { Row, Section, Wrap } from "./ui";
import { useEffect } from "react";

import { GameCtx } from "./useGame";

function shortPath(p: string, max = 44): string {
  return p.length <= max ? p : `...${p.slice(p.length - max + 3)}`;
}

/** Where the selected game's config file lives: Ludusavi detection, file browser, manual path. */
export function ConfigView({ s }: { s: GameCtx }) {
  const { g, detection, detect } = s;
  useEffect(() => {
    detect();
  }, [detect]);
  const foundFiles = detection?.candidates.filter((c) => c.found && c.kind === "file") ?? [];
  const foundDirs = detection?.candidates.filter((c) => c.found && c.kind === "dir") ?? [];
  const missing = detection?.candidates.filter((c) => !c.found) ?? [];
  const ready = !!g && g.folder_exists;

  const manifestReady = s.status?.manifest.ready;
  const detectText = !manifestReady
    ? "Manifest not downloaded"
    : !detection
    ? "-"
    : !detection.in_manifest
    ? "Game not in manifest"
    : foundFiles.length
    ? `${foundFiles.length} file${foundFiles.length > 1 ? "s" : ""} found`
    : foundDirs.length
    ? "Only folders found"
    : !detection.prefix_found
    ? "Not found (no Proton prefix yet)"
    : "Not found";

  return (
    <Section title="Config file location">
      <Row>
        <Field
          label="Current path"
          description={<Wrap>{g?.linux_path ? g.linux_path : "Not set"}</Wrap>}
          focusable
        >
          {g ? (g.config_state === "ok" ? "Found" : g.config_state === "missing" ? "File not found" : "") : "..."}
        </Field>
      </Row>
      <Row>
        <ButtonItem layout="below" disabled={g?.config_state !== "ok"} onClick={() => s.openFile("config")}>
          Inspect current config file
        </ButtonItem>
      </Row>
      <Row>
        <Field label="Ludusavi detection" focusable>
          {detectText}
        </Field>
      </Row>
      {foundFiles.length > 0 && (
        <>
          <Row>
            <DropdownItem
              label="Detected file"
              rgOptions={foundFiles.map((c) => ({ data: c.path, label: shortPath(c.path) }))}
              selectedOption={s.picked}
              onChange={(opt: { data: any }) => s.setPicked(opt.data as string)}
            />
          </Row>
          {s.picked && (
            <Row>
              <Field label="Selected file" description={<Wrap>{s.picked}</Wrap>} focusable />
            </Row>
          )}
          <Row>
            <ButtonItem layout="below" disabled={!s.picked} onClick={() => s.picked && s.openFile("path", s.picked)}>
              Inspect detected file
            </ButtonItem>
          </Row>
          <Row>
            <ButtonItem
              layout="below"
              disabled={!ready || !s.picked}
              onClick={() => s.picked && s.onSetPath(s.picked)}
            >
              Use detected path
            </ButtonItem>
          </Row>
        </>
      )}
      {foundFiles.length === 0 && foundDirs.length > 0 && (
        <Row>
          <Field label="Folder found" description={<Wrap>{foundDirs[0].path}</Wrap>} focusable />
        </Row>
      )}
      {foundFiles.length === 0 && foundDirs.length === 0 && missing.length > 0 && (
        <Row>
          <Field label="Expected at" description={<Wrap>{missing[0].path}</Wrap>} focusable />
        </Row>
      )}
      <Row>
        <ButtonItem layout="below" disabled={!ready} onClick={s.onBrowse}>
          Browse for config file
        </ButtonItem>
      </Row>
      <Row>
        <TextField
          label="Manual path"
          description={ready ? "Absolute path to the game's config file" : "Initialize this game first"}
          value={s.manualPath}
          disabled={!ready}
          onChange={(e: any) => s.editManualPath(e.target.value)}
        />
      </Row>
      <Row>
        <ButtonItem layout="below" disabled={!ready || !s.manualPath.trim()} onClick={() => s.onSetPath(s.manualPath)}>
          Save manual path
        </ButtonItem>
      </Row>
    </Section>
  );
}
