import { ButtonItem, Field, TextField, ToggleField } from "@decky/ui";
import { useCallback, useEffect, useRef, useState } from "react";

import { Gpu, GpuInfo, getGpus, setEgpu, setEgpuName } from "./backend";
import { Row, Section, Wrap } from "./ui";
import { toast, toastResult } from "./util";

// "NVIDIA Corporation AD102 [GeForce RTX 4090]" -> "GeForce RTX 4090"
function shortName(name: string): string {
  const m = name.match(/\[([^\]]+)\]\s*$/);
  return m ? m[1] : name;
}

export function GpuSection() {
  const [info, setInfo] = useState<GpuInfo | null>(null);
  const busyRef = useRef(false);
  const [drafts, setDrafts] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    try {
      setInfo(await getGpus());
    } catch (e) {
      toast(`Backend error: ${e}`);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const toggle = async (gpu: Gpu, enable: boolean) => {
    if (busyRef.current) return;
    busyRef.current = true;
    try {
      toastResult(await setEgpu(gpu.line, enable));
      await load();
    } catch (e) {
      toast(`Error: ${e}`);
    } finally {
      busyRef.current = false;
    }
  };

  const saveName = async (gpu: Gpu) => {
    if (busyRef.current) return;
    busyRef.current = true;
    try {
      toastResult(await setEgpuName(gpu.line, drafts[gpu.line] ?? gpu.custom_name));
      setDrafts((d) => {
        const { [gpu.line]: _removed, ...rest } = d;
        return rest;
      });
      await load();
    } catch (e) {
      toast(`Error: ${e}`);
    } finally {
      busyRef.current = false;
    }
  };

  return (
    <Section title="GPUs">
      <Row>
        <Field label="Current mode" focusable>
          {!info ? "..." : info.docked ? `eGPU (${info.matched_label ?? shortName(info.matched ?? "")})` : "iGPU only"}
        </Field>
      </Row>
      {info?.error && (
        <Row>
          <Field label="GPU detection" description={<Wrap>{info.error}</Wrap>} focusable />
        </Row>
      )}
      {info?.gpus.map((gpu) => (
        <div key={gpu.line}>
          <Row>
            <ToggleField
              label={shortName(gpu.name)}
              description="Treat as eGPU"
              checked={gpu.is_egpu}
              onChange={(checked: boolean) => toggle(gpu, checked)}
            />
          </Row>
          {gpu.is_egpu && (
            <>
              <Row>
                <TextField
                  label="Name in toasts"
                  description={`Shown when a game starts with this eGPU. Empty: ${shortName(gpu.name)}`}
                  value={drafts[gpu.line] ?? gpu.custom_name}
                  onChange={(e: any) => setDrafts((d) => ({ ...d, [gpu.line]: e.target.value }))}
                />
              </Row>
              <Row>
                <ButtonItem layout="below" onClick={() => saveName(gpu)}>
                  Save name
                </ButtonItem>
              </Row>
            </>
          )}
        </div>
      ))}
      {info && info.gpus.length === 0 && !info.error && (
        <Row>
          <Field label="No GPUs detected" focusable />
        </Row>
      )}
      <Row>
        <ButtonItem layout="below" onClick={load}>
          Rescan GPUs
        </ButtonItem>
      </Row>
    </Section>
  );
}
