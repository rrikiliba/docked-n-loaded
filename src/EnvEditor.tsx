import { ButtonItem, DropdownItem, TextField } from "@decky/ui";
import { useCallback, useEffect, useRef, useState } from "react";

import { EnvData, EnvScope, Mode, getEnv, removeEnvVar, setEnvVar } from "./backend";
import { Row, Section, Wrap } from "./ui";
import { toast, toastResult, withTimeout } from "./util";

interface Props {
  scope: EnvScope; // "global" = all games, "game" = only the selected one
  appId: number | null;
  title: string;
}

const MODE_OPTIONS = [
  { data: "igpu", label: "iGPU mode" },
  { data: "egpu", label: "eGPU mode" },
];

export function EnvEditor({ scope, appId, title }: Props) {
  const [env, setEnv] = useState<EnvData | null>(null);
  const [mode, setMode] = useState<Mode>("egpu");
  const [input, setInput] = useState("");
  const busyRef = useRef(false);
  const appIdStr = appId !== null ? String(appId) : "";

  const load = useCallback(async () => {
    try {
      const data = await withTimeout(getEnv(appIdStr));
      if (data.error) toast(`Backend error: ${data.error}`);
      setEnv(data);
    } catch (e) {
      toast(`Backend error: ${e}`);
    }
  }, [appIdStr]);

  useEffect(() => {
    load();
  }, [load]);

  const current = scope === "global" ? env?.global[mode] : env?.game?.[mode];
  const entries = Object.entries(current ?? {});
  const unavailable = scope === "game" && env !== null && env.game === null;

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

  const onAdd = () =>
    run(async () => {
      const idx = input.indexOf("=");
      const key = idx > 0 ? input.slice(0, idx).trim() : "";
      const value = idx > 0 ? input.slice(idx + 1) : "";
      if (idx <= 0 || !key) {
        toast("Enter the variable as NAME=value");
        return;
      }
      const res = await withTimeout(setEnvVar(scope, mode, appIdStr, key, value));
      toastResult(res);
      if (res.ok) setInput("");
      await load();
    });

  const onRemove = (key: string) =>
    run(async () => {
      toastResult(await withTimeout(removeEnvVar(scope, mode, appIdStr, key)));
      await load();
    });

  return (
    <Section title={title}>
      <Row>
        <DropdownItem
          label="Mode"
          description={
            scope === "game"
              ? "Applied at launch in that mode. These override the all-games variables."
              : "Applied at launch in that mode, for every game."
          }
          rgOptions={MODE_OPTIONS}
          selectedOption={mode}
          onChange={(opt: { data: any }) => setMode(opt.data as Mode)}
        />
      </Row>
      {unavailable && (
        <Row>
          <ButtonItem layout="below" disabled>
            Initialize this game first
          </ButtonItem>
        </Row>
      )}
      {!unavailable &&
        entries.map(([key, value]) => (
          <Row key={key}>
            <ButtonItem label={key} description={<Wrap>{value}</Wrap>} layout="inline" onClick={() => onRemove(key)}>
              Remove
            </ButtonItem>
          </Row>
        ))}
      {!unavailable && env && entries.length === 0 && (
        <Row>
          <ButtonItem layout="below" disabled>
            No variables in this set
          </ButtonItem>
        </Row>
      )}
      {!unavailable && (
        <>
          <Row>
            <TextField
              label="Add variable"
              description="NAME=value"
              value={input}
              onChange={(e: any) => setInput(e.target.value)}
            />
          </Row>
          <Row>
            <ButtonItem layout="below" onClick={onAdd}>
              Add
            </ButtonItem>
          </Row>
        </>
      )}
    </Section>
  );
}
