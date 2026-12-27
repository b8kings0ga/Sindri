"use client";
/* eslint-disable @next/next/no-img-element */

import { useState } from "react";
import { ModelViewer } from "./ModelViewer";

export type SiteState = {
  status: "ready" | "empty" | "error";
  error?: string;
  captureId?: string;
  manufacturingStatus?: string;
  model?: { status: "ready" | "empty" | "error"; url?: string; error?: string };
  videoUrl?: string | null;
  previewUrl?: string | null;
  coverage?: { frames: number; surfaces: number; coverage_score: number; warnings: string[]; plane_candidates?: { id: string; alignment: string; classification: string; area_m2: number }[] } | null;
  validation?: { status: string; manufacturing_status: string; checks: Record<string, boolean>; warnings: string[] } | null;
  space?: {
    status: string;
    working_corner: { origin_mm: number[]; floor: string; walls: string[]; confidence: number };
    surfaces: { id: string; kind: string; size_mm: number[]; confidence: number; confirmed: boolean }[];
    obstacles: SiteRegion[];
    openings: SiteRegion[];
    installable_regions: SiteRegion[];
    required_confirmations: { id: string; label: string; value_mm: number; confirmed: boolean; source: string; uncertainty_mm: number }[];
  };
};

type MeasurementDraft = Record<string, { value_mm: number; confirmed: boolean; source: string; uncertainty_mm: number }>;
type SiteRegion = { id: string; kind: string; surface: string; origin_mm: number[]; size_mm: number[]; confirmed: boolean };

type Props = { site?: SiteState; project: string; apiBase: string; onRefresh: () => Promise<void> };
type EditorProps = Omit<Props, "site"> & { site: SiteState };

const EMPTY_SITE: SiteState = { status: "empty" };

export function SiteWorkspace(props: Props) {
  const site = props.site ?? EMPTY_SITE;
  const revision = JSON.stringify([site.captureId, site.space?.required_confirmations, site.space?.obstacles]);
  return <SiteWorkspaceEditor {...props} site={site} key={revision} />;
}

function SiteWorkspaceEditor({ site, project, apiBase, onRefresh }: EditorProps) {
  const [measurements, setMeasurements] = useState<MeasurementDraft>(() => Object.fromEntries((site.space?.required_confirmations ?? []).map((item) => [item.id, { value_mm: item.value_mm, confirmed: item.confirmed, source: item.source, uncertainty_mm: item.uncertainty_mm }])));
  const [obstacles, setObstacles] = useState<SiteRegion[]>(() => site.space?.obstacles ?? []);
  const [installableRegions, setInstallableRegions] = useState<SiteRegion[]>(() => site.space?.installable_regions ?? []);
  const [workingCorner, setWorkingCorner] = useState(() => ({ floor: site.space?.working_corner.floor ?? "", walls: site.space?.working_corner.walls ?? ["", ""] }));
  const [pairing, setPairing] = useState<{ endpoint: string; expiresAt: string; qrDataUrl: string } | null>(null);
  const [message, setMessage] = useState("");

  const pair = async () => {
    setMessage("正在创建局域网配对…");
    const response = await fetch(`${apiBase}/api/scan/pair`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ project }) });
    const value = await response.json();
    if (!response.ok) throw new Error(value.error);
    setPairing(value);
    setMessage("用 Sindri Scan 扫描二维码；二维码十分钟后失效。");
  };

  const save = async () => {
    try {
      if (!site.captureId) throw new Error("当前项目没有扫描记录");
      setMessage("正在应用人工测量并重建…");
      const response = await fetch(`${apiBase}/api/site/confirm`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ project, captureId: site.captureId, working_corner: workingCorner, measurements, obstacles, surfaces: {}, openings: site.space?.openings ?? [], installable_regions: installableRegions }) });
      const value = await response.json();
      if (!response.ok) throw new Error(value.error);
      await onRefresh();
      setMessage("现场尺寸已保存并重新校验。");
    } catch (error) { setMessage(error instanceof Error ? error.message : String(error)); }
  };

  if (site.status === "empty") return <div className="site-empty"><span className="eyebrow">SITE CAPTURE</span><h1>还没有现场扫描</h1><p>创建一次性局域网配对，然后在 iPad 上完成双墙角落扫描。</p><button onClick={() => void pair().catch((error) => setMessage(String(error)))}>连接 Sindri Scan</button>{pairing && <div className="pairing-card"><img src={pairing.qrDataUrl} alt="Sindri Scan 配对二维码" /><code>{pairing.endpoint}</code><small>{pairing.expiresAt}</small></div>}<p>{message}</p></div>;
  if (site.status === "error") return <div className="artifact-error">{site.error}</div>;

  return <div className="site-workspace">
    <section className="site-hero"><div><span className="eyebrow">CAPTURED SITE / {site.captureId}</span><h1>现场空间</h1><p>扫描证据保持不可变；下方修正只写入独立 confirmations.json。</p></div><strong className={site.manufacturingStatus === "READY_FOR_SITE_VALIDATION" ? "pass" : "warn"}>{site.manufacturingStatus}</strong><button onClick={() => void pair().catch((error) => setMessage(String(error)))}>重新配对扫描</button></section>
    {pairing && <section className="pairing-card"><img src={pairing.qrDataUrl} alt="Sindri Scan 配对二维码" /><div><strong>等待 iPad</strong><code>{pairing.endpoint}</code><small>{pairing.expiresAt}</small></div></section>}
    <section className="site-evidence-grid"><div className="site-model">{site.model?.status === "ready" ? <ModelViewer url={`${apiBase}${site.model.url}`} printUrl={null} version={1} /> : <div className="artifact-error">{site.model?.error ?? "现场网格缺失"}</div>}</div><div className="site-camera">{site.videoUrl && <video src={`${apiBase}${site.videoUrl}`} controls poster={site.previewUrl ? `${apiBase}${site.previewUrl}` : undefined} />}{site.previewUrl && <img src={`${apiBase}${site.previewUrl}`} alt="现场扫描关键帧" />}{!site.videoUrl && !site.previewUrl && <div className="artifact-error">现场影像未登记</div>}</div></section>
    <section className="site-metrics"><article><span>覆盖率</span><strong>{Math.round((site.coverage?.coverage_score ?? 0) * 100)}%</strong></article><article><span>关键帧</span><strong>{site.coverage?.frames ?? 0}</strong></article><article><span>识别平面</span><strong>{site.coverage?.surfaces ?? 0}</strong></article><article><span>角点置信度</span><strong>{Math.round((site.space?.working_corner.confidence ?? 0) * 100)}%</strong></article></section>
    <section className="site-confirm"><div><span className="eyebrow">HUMAN IN THE LOOP</span><h2>制造关键尺寸</h2><p>逐项用卷尺确认。未全部确认时，型材和板材文件必须保持 UNVERIFIED_DO_NOT_ORDER。</p>{site.coverage?.warnings?.map((warning) => <p className="site-message" key={warning}>△ {warning}</p>)}</div><div className="site-measure-list">{site.space?.required_confirmations.map((item) => { const unit = item.id === "fixed_obstacles" ? "个" : item.id === "fixing_surface" ? "是/否" : "mm"; return <label key={item.id}><span>{item.label}</span>{item.id === "fixing_surface" ? <select value={(measurements[item.id]?.value_mm ?? item.value_mm) > 0 ? "1" : "0"} onChange={(event) => setMeasurements((current) => ({ ...current, [item.id]: { ...(current[item.id] ?? item), value_mm: Number(event.target.value), source: "human" } }))}><option value="0">未确认固定面</option><option value="1">已确认固定面</option></select> : <input type="number" step={item.id === "fixed_obstacles" ? "1" : "0.1"} value={measurements[item.id]?.value_mm ?? item.value_mm} onChange={(event) => setMeasurements((current) => ({ ...current, [item.id]: { ...(current[item.id] ?? item), value_mm: Number(event.target.value), source: "human" } }))} />}<em>{unit}</em><input aria-label={`确认${item.label}`} type="checkbox" checked={measurements[item.id]?.confirmed ?? false} onChange={(event) => setMeasurements((current) => ({ ...current, [item.id]: { ...(current[item.id] ?? item), confirmed: event.target.checked, source: "human" } }))} /></label>; })}</div><section className="site-corner-select"><strong>工作角平面</strong><select value={workingCorner.floor} onChange={(event) => setWorkingCorner((current) => ({ ...current, floor: event.target.value }))}>{site.coverage?.plane_candidates?.filter((item) => item.alignment === "horizontal").map((item) => <option value={item.id} key={item.id}>地面 · {item.id}</option>)}</select>{[0, 1].map((index) => <select value={workingCorner.walls[index]} onChange={(event) => setWorkingCorner((current) => ({ ...current, walls: current.walls.map((item, itemIndex) => itemIndex === index ? event.target.value : item) }))} key={index}>{site.coverage?.plane_candidates?.filter((item) => item.alignment === "vertical").map((item) => <option value={item.id} key={item.id}>墙 {index + 1} · {item.id}</option>)}</select>)}</section><RegionEditor title="障碍矩形" regions={obstacles} surfaces={site.space?.surfaces.map((item) => item.id) ?? []} onChange={setObstacles} defaultKind="obstacle" /><RegionEditor title="可钻孔 / 可安装区域" regions={installableRegions} surfaces={site.space?.surfaces.map((item) => item.id) ?? []} onChange={setInstallableRegions} defaultKind="drillable" /><button onClick={() => void save()}>保存确认并重建</button><p>{message}</p></section>
  </div>;
}

function RegionEditor({ title, regions, surfaces, onChange, defaultKind }: { title: string; regions: SiteRegion[]; surfaces: string[]; onChange: (value: SiteRegion[]) => void; defaultKind: string }) {
  const update = (index: number, patch: Partial<SiteRegion>) => onChange(regions.map((item, itemIndex) => itemIndex === index ? { ...item, ...patch } : item));
  const vector = (index: number, field: "origin_mm" | "size_mm", axis: number, value: number) => update(index, { [field]: regions[index][field].map((item, itemAxis) => itemAxis === axis ? value : item) });
  const add = () => onChange([...regions, { id: `${defaultKind}-${regions.length + 1}`, kind: defaultKind, surface: surfaces[0] ?? "unassigned", origin_mm: [0, 0, 0], size_mm: [100, 100, 100], confirmed: false }]);
  return <section className="site-region-editor"><header><strong>{title}</strong><button type="button" onClick={add}>＋ 添加</button></header>{regions.map((region, index) => <article key={`${region.id}-${index}`}><input aria-label="区域名称" value={region.id} onChange={(event) => update(index, { id: event.target.value })} /><select aria-label="所属表面" value={region.surface} onChange={(event) => update(index, { surface: event.target.value })}>{surfaces.map((surface) => <option value={surface} key={surface}>{surface}</option>)}</select><div><span>位置</span>{region.origin_mm.map((value, axis) => <input aria-label={`位置${axis}`} type="number" value={value} onChange={(event) => vector(index, "origin_mm", axis, Number(event.target.value))} key={axis} />)}</div><div><span>尺寸</span>{region.size_mm.map((value, axis) => <input aria-label={`尺寸${axis}`} min="0.1" type="number" value={value} onChange={(event) => vector(index, "size_mm", axis, Number(event.target.value))} key={axis} />)}</div><label><input type="checkbox" checked={region.confirmed} onChange={(event) => update(index, { confirmed: event.target.checked })} />人工确认</label><button type="button" onClick={() => onChange(regions.filter((_, itemIndex) => itemIndex !== index))}>删除</button></article>)}</section>;
}
