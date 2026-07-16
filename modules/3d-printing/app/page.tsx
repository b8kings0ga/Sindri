"use client";

import { useCallback, useEffect, useState } from "react";
import { ModelViewer } from "./components/ModelViewer";

const API = process.env.NEXT_PUBLIC_SINDRI_3D_API || "http://localhost:8789";

type Metrics = {
  dimensions?: { x: number; y: number; z: number };
  volume?: number;
  surface_area?: number;
  face_count?: number;
  edge_count?: number;
  is_valid?: boolean;
};

type Version = {
  id: string;
  version: number;
  label: string;
  status: string;
  createdAt: string | null;
  metrics: Metrics;
  printValidation: {
    target: string;
    plate_mm: [number, number];
    safe_area_mm: [number, number];
    layout_mm: [number, number, number];
    part_count: number;
    parts_on_bed: number;
    within_plate: boolean;
    within_safe_area: boolean;
    all_parts_on_bed: boolean;
    all_parts_stable: boolean;
    support_free: boolean;
    support_required: boolean;
    slice_validation?: {
      valid: boolean;
      estimated_time_seconds: number;
      estimated_filament_g: number;
    };
    valid: boolean;
  } | null;
  artifacts: { step: string; stl: string; threeMf: string; glb: string; preview: string; diff: string };
};

type Job = { status: string; prompt?: string; error?: string; version?: number } | null;
type Activity = { type: string; at: string; source?: string; level?: string; message?: string };
type PrintJob = {
  id: string;
  state: string;
  artifactSha256?: string;
  approvalNonce?: string;
  approvalExpiresAt?: string;
  material?: string;
  support?: string;
  amsMatched?: boolean;
  amsResolution?: { ams_slots?: number[]; status?: string };
  estimates?: { timeSeconds: number; filamentG: number; supportFilamentG: number };
  preflightError?: string | null;
  error?: string;
  telemetry?: { print?: { progress?: number; timeRemaining?: number }; status?: string };
};
type State = {
  project: string; runtime: string; versions: Version[]; current: Version | null; activeJob: Job; activity: Activity[];
  printJob: PrintJob | null;
  printer: { configured: boolean; name?: string; reason?: string };
};

function artifactUrl(pathname: string) {
  return `${API}${pathname}`;
}

export default function Home() {
  const [state, setState] = useState<State | null>(null);
  const [plateClear, setPlateClear] = useState(false);
  const [printBusy, setPrintBusy] = useState(false);
  const [printError, setPrintError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const response = await fetch(`${API}/api/state`, { cache: "no-store" });
      if (!response.ok) throw new Error("控制服务未响应");
      const next = await response.json() as State;
      setState(next);
    } catch {}
  }, []);

  useEffect(() => {
    const initial = window.setTimeout(refresh, 0);
    const polling = window.setInterval(refresh, 3000);
    const events = new EventSource(`${API}/api/events`);
    for (const type of ["job", "log", "version", "print-job"]) {
      events.addEventListener(type, () => void refresh());
    }
    return () => {
      window.clearInterval(polling);
      window.clearTimeout(initial);
      events.close();
    };
  }, [refresh]);

  const selected = state?.current ?? null;
  const busy = state?.activeJob && ["running", "building"].includes(state.activeJob.status);
  const printJob = state?.printJob ?? null;
  const canPrepare = !printJob || ["completed", "failed", "cancelled"].includes(printJob.state);

  const printAction = useCallback(async (action: "prepare" | "approve" | "pause" | "resume" | "cancel") => {
    setPrintBusy(true);
    setPrintError(null);
    try {
      const path = action === "prepare" ? "/api/print-jobs/prepare" : `/api/print-jobs/${printJob?.id}/${action}`;
      const payload = action === "approve" ? {
        artifactSha256: printJob?.artifactSha256,
        nonce: printJob?.approvalNonce,
        plateClear,
      } : {};
      const response = await fetch(`${API}${path}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(payload) });
      const value = await response.json();
      if (!response.ok) throw new Error(value.error || "打印操作失败");
      if (action === "approve") setPlateClear(false);
      await refresh();
    } catch (error) { setPrintError(error instanceof Error ? error.message : String(error)); }
    finally { setPrintBusy(false); }
  }, [plateClear, printJob, refresh]);

  return (
    <main className="app-shell">
      <section className="viewer-panel">
          <div className="viewer-toolbar">
            <div className="model-identity">
              <div className="model-title">{selected ? `v${selected.version} · ${selected.label}` : "等待模型"}</div>
              <span>A1 MINI · 180 × 180</span>
            </div>
            <div className="view-actions">
              {canPrepare && <button disabled={!selected?.printValidation?.valid || printBusy} onClick={() => void printAction("prepare")}>准备打印</button>}
              {selected && <>
                <a href={artifactUrl(selected.artifacts.threeMf)} download>3MF</a>
                <a href={artifactUrl(selected.artifacts.step)} download>STEP</a>
                <a href={artifactUrl(selected.artifacts.stl)} download>STL</a>
              </>}
            </div>
          </div>
          <div className="viewer-stage">
            <ModelViewer
              url={selected ? artifactUrl(selected.artifacts.glb) : null}
              printUrl={printJob?.artifactSha256 ? `${API}/print-artifacts/${printJob.id}/plate.gcode.3mf` : null}
              version={selected?.version ?? 0}
              printValid={selected?.printValidation?.valid}
            />
            {busy && <div className="build-overlay"><span className="spinner" /><strong>构建中</strong></div>}
            {printJob && <div className="print-console">
              <div className="print-console-main">
                <strong>{printJob.state.replaceAll("_", " ")}</strong>
                <span>{printJob.material}</span>
                {printJob.estimates && <span>{printJob.estimates.filamentG.toFixed(1)} g · {Math.ceil(printJob.estimates.timeSeconds / 60)} min</span>}
                {printJob.artifactSha256 && <span className="hash">SHA {printJob.artifactSha256.slice(0, 12)}</span>}
                {printJob.amsMatched && <span className="ok">AMS {printJob.amsResolution?.ams_slots?.map((slot) => slot + 1).join(", ")}</span>}
                <span className="unchecked">余料未校验</span>
              </div>
              {printJob.state === "ready_for_approval" && <div className="print-approval">
                <label><input type="checkbox" checked={plateClear} onChange={(event) => setPlateClear(event.target.checked)} />板面已清空</label>
                <button className="approve" disabled={!plateClear || !printJob.amsMatched || printBusy} onClick={() => void printAction("approve")}>确认并打印</button>
                <button disabled={printBusy} onClick={() => void printAction("cancel")}>取消</button>
              </div>}
              {printJob.state === "printing" && <div className="print-approval">
                <span>{Math.round(printJob.telemetry?.print?.progress || 0)}%</span>
                <button disabled={printBusy} onClick={() => void printAction("pause")}>暂停</button>
                <button disabled={printBusy} onClick={() => void printAction("cancel")}>取消</button>
              </div>}
              {printJob.state === "paused" && <div className="print-approval">
                <button className="approve" disabled={printBusy} onClick={() => void printAction("resume")}>恢复</button>
                <button disabled={printBusy} onClick={() => void printAction("cancel")}>取消</button>
              </div>}
              {printJob.artifactSha256 && <a className="print-download" href={`${API}/print-artifacts/${printJob.id}/plate.gcode.3mf`} download>切片文件</a>}
              {(printError || printJob.preflightError || printJob.error) && <div className="print-error">{printError || printJob.preflightError || printJob.error}</div>}
            </div>}
            <div className="axis-legend"><span className="axis-x">X</span><span className="axis-y">Y</span><span className="axis-z">Z</span></div>
          </div>

          <div className="metrics-strip">
            <div><span>尺寸 X</span><strong>{selected?.metrics.dimensions?.x?.toFixed(1) ?? "—"}<small> mm</small></strong></div>
            <div><span>尺寸 Y</span><strong>{selected?.metrics.dimensions?.y?.toFixed(1) ?? "—"}<small> mm</small></strong></div>
            <div><span>尺寸 Z</span><strong>{selected?.metrics.dimensions?.z?.toFixed(1) ?? "—"}<small> mm</small></strong></div>
            <div><span>体积</span><strong>{selected?.metrics.volume ? (selected.metrics.volume / 1000).toFixed(1) : "—"}<small> cm³</small></strong></div>
            <div><span>几何检查</span><strong className={selected?.metrics.is_valid ? "valid" : "invalid"}>{selected?.metrics.is_valid ? "VALID" : "—"}</strong></div>
            <div>
              <span>打印验证</span>
              <strong className={selected?.printValidation?.valid ? "valid" : "invalid"}>
                {selected?.printValidation
                  ? selected.printValidation.valid
                    ? selected.printValidation.support_required
                      ? "READY · SUPPORT"
                      : `READY · ${selected.printValidation.parts_on_bed}/${selected.printValidation.part_count}`
                    : "CHECK"
                  : "—"}
              </strong>
            </div>
          </div>
      </section>
    </main>
  );
}
