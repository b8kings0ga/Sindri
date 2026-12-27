"use client";
/* eslint-disable @next/next/no-img-element */

import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { StructureCandidate as ViewerCandidate, StructureCategory, StructureSelection } from "./components/StructureViewer";
import type { CircuitDesign } from "./components/CircuitViewer";
import type { FemData } from "./components/FemReport";
import type { SiteState } from "./components/SiteWorkspace";

const ModelViewer = lazy(() => import("./components/ModelViewer").then((module) => ({ default: module.ModelViewer })));
const StructureViewer = lazy(() => import("./components/StructureViewer").then((module) => ({ default: module.StructureViewer })));
const CircuitViewer = lazy(() => import("./components/CircuitViewer").then((module) => ({ default: module.CircuitViewer })));
const FemReport = lazy(() => import("./components/FemReport").then((module) => ({ default: module.FemReport })));
const SiteWorkspace = lazy(() => import("./components/SiteWorkspace").then((module) => ({ default: module.SiteWorkspace })));

const API = process.env.NEXT_PUBLIC_SINDRI_VIEWER_API || "http://localhost:8789";
const VIEWS = [
  { id: "summary", label: "总览", icon: "◎" },
  { id: "site", label: "现场空间", icon: "⌖" },
  { id: "engineering", label: "整体工程", icon: "⌁" },
  { id: "components", label: "元器件", icon: "⌘" },
  { id: "printing", label: "3D 打印", icon: "◇" },
  { id: "assembly", label: "装配与文件", icon: "⇣" },
] as const;
type View = typeof VIEWS[number]["id"];
type ArtifactState = { status: "ready" | "empty" | "error"; url?: string; path?: string; bytes?: number; sha256?: string; error?: string };
type Download = { id: string; task: string; module: string; type: string; path: string; bytes: number; sha256: string; status: "ready" | "error"; url?: string; error?: string };
type PrintedPart = { id: string; quantity: number; interface: string; occurrenceId?: string; dimensionsMm?: number[]; status: "ready" | "error"; previewUrl?: string; stepUrl?: string; stlUrl?: string; threeMfUrl?: string; error?: string; files?: Record<string, { path: string; bytes: number; sha256: string }> };
type SliceValidation = {
  status?: string; valid?: boolean; reason?: string | null; slicer?: string;
  plateCount?: number; objectCount?: number; expectedObjectCount?: number; slicedObjectCount?: number;
  assignedObjectCount?: number; unassignedObjectCount?: number; unassignedInstances?: string[];
  plates?: { index: number; objectCount: number; slicedObjectCount: number; instanceNames: string[]; parts: { id: string; quantity: number; instances: string[] }[]; estimatedTimeSeconds?: number | null; estimatedFilamentGrams?: number | null }[];
  estimatedTimeSeconds?: number | null; estimatedFilamentGrams?: number | null; warnings?: string[];
};
type ViewerMeta = { checkedAt: string; ageMs: number; state: "fresh" | "stale"; refreshing: boolean; version: string; error?: string };
type ProductGraph = {
  schemaVersion: number; revision: number; status: string; changedSystems: string[]; impactedSystems: string[];
  systems: Record<string, { id: string; module: string; command: string; update: "CHANGED" | "LINKED_UPDATE" | "CURRENT"; consumes: string[] }>;
  interfaces: { id: string; kind: string; systems: string[]; values: string[]; resolvedValues: Record<string, number>; notes: string[] }[];
  links: { id: string; interface: string; from: string; to: string; values: string[] }[];
  assetLock: { ref: string; domain: string; status: string }[];
  site?: { source: string; fingerprint: string; status: string; captureId?: string | null } | null;
};
type Workspace = {
  id: string; prompt: string; title: string; objective: string; status: string; successCriteria: string[];
  constraints: Record<string, unknown>; assumptions: string[]; openQuestions: string[];
  decisions: { id: string; question: string; decision: string; rationale: string; decidedAt: string }[];
  designHighlights: string[]; referenceImages: { id: string; title: string; caption: string; sourceName: string; sourceUrl: string; imageUrl?: string | null }[];
  updatedAt: string | null; generation: { status: string; revision?: number; generatedAt: string; outputs: number } | null;
  productGraph: ProductGraph | null;
  site: SiteState;
  artifacts: Download[]; downloads: Download[];
  fem: ArtifactState & FemData;
  printing: ArtifactState & {
    threeMf?: ArtifactState;
    kit?: ArtifactState;
    parts?: PrintedPart[];
    cadViewer?: { status: "ready" | "unavailable" | "error"; version: string; url?: string; error?: string; evidenceSha256?: string; evidenceCount?: number };
    validation?: { status?: string; valid?: boolean; geometryValid?: boolean; artifactIntegrity?: boolean; partLabelGate?: boolean; release?: string; error?: string; slice_validation?: SliceValidation } | null;
  };
  electronics: { status: "ready" | "empty" | "error"; packageStatus?: string; error?: string; components: { id: string; category?: string; description: string; quantity: number; rating: string; status: string; asset_ref?: string | null; asset_status?: string; manufacturer?: string | null; mpn?: string | null; asset_url?: string; procurement?: { supplier: string; url: string }[] }[]; validation?: { status: string; checks: Record<string, boolean>; statistics?: { parts: number; connections: number; bom_categories: number; bom_line_items?: number } } | null; viewer?: CircuitDesign };
  firmware: { status: "ready" | "empty" | "error"; error?: string; manifest?: { status: string; boardAssetRef: string; platform: string; fqbn: string; firmwareSha256: string; testContractSha256: string }; report?: { toolchain: { version: string }; offline: boolean }; hil?: { status: string }; tests: { id: string; op: string; result?: { passed: boolean } | null }[] };
  structure: { status: "ready" | "empty" | "error"; error?: string; recommendedCandidateId?: string; request?: { envelope: { width_mm: number; depth_mm: number; height_mm: number } }; candidates?: StructureCandidate[]; assembly?: { status: "ready" | "empty" | "error"; error?: string; candidateId?: string; steps: { id: string; title: string; depends_on: string[]; member_ids: string[]; joint_ids?: string[]; hardware_instance_ids?: string[] }[] }; fabrication?: { status: "ready" | "empty" | "error"; error?: string; extrusionUtilization?: number; panelUtilization?: number; stockBars?: number; panelSheets?: number; procurementStatus?: string }; designPolicy?: { preset: { status: "ready" | "empty" | "error"; document?: { preset_ref: string; status: string; policy_sha256: string }; error?: string }; coverage: { status: "ready" | "empty" | "error"; document?: { status: string; scope: string; present: string[]; missing: unknown[]; generation_network_access: boolean }; error?: string } } };
};
type StructureCandidate = ViewerCandidate & { status: string; profileId: string; profileSeries: string; estimatedCostCny: number; estimatedMassKg: number; partCount: number; screening: { estimated_deflection_mm?: number; connection_utilization?: number | null; extrusion_utilization?: number; panel_utilization?: number; failures: string[] }; printedConnectorRequirements: unknown[]; blockers: string[]; preview: ArtifactState };
type State = { workspace: Workspace | null; meta?: ViewerMeta; unchanged?: boolean };

function artifactUrl(pathname?: string) { return pathname ? `${API}${pathname}` : ""; }
function initialView(): View {
  if (typeof window === "undefined") return "summary";
  const value = new URLSearchParams(window.location.search).get("view") as View | null;
  return VIEWS.some((item) => item.id === value) ? value! : "summary";
}
function formatValue(value: unknown) { return typeof value === "string" ? value : JSON.stringify(value); }
function formatPrintTime(seconds?: number | null) {
  if (!Number.isFinite(seconds) || !seconds) return "—";
  const minutes = Math.round(seconds / 60);
  const hours = Math.floor(minutes / 60);
  return hours ? `${hours}小时${minutes % 60}分` : `${minutes}分钟`;
}
const SYSTEM_LABELS: Record<string, string> = { structure: "梁与板材系统", electronics: "电子与接线系统", firmware: "固件与 HIL 系统", printing: "3D 打印系统" };

function ReferenceImage({ item }: { item: Workspace["referenceImages"][number] }) {
  const [failed, setFailed] = useState(!item.imageUrl);
  return <article className="reference-card">
    {!failed && item.imageUrl ? <img src={item.imageUrl} alt={item.title} onError={() => setFailed(true)} /> : <a className="reference-fallback" href={item.sourceUrl} target="_blank" rel="noreferrer"><span>官方图片未能载入</span><strong>打开来源 ↗</strong></a>}
    <div><span>{item.sourceName}</span><h3>{item.title}</h3><p>{item.caption}</p><a href={item.sourceUrl} target="_blank" rel="noreferrer">查看官方资料 ↗</a></div>
  </article>;
}

function PrintingView({ workspace, syncMeta, refreshing, onRefresh }: { workspace: Workspace; syncMeta?: ViewerMeta; refreshing: boolean; onRefresh: () => void }) {
  const [selectedPartId, setSelectedPartId] = useState<string | null>(null);
  const viewerSection = useRef<HTMLElement>(null);
  const parts = workspace.printing.parts ?? [];
  const validation = workspace.printing.validation;
  const slice = validation?.slice_validation;
  const declaredInstances = parts.reduce((total, part) => total + Number(part.quantity || 0), 0);
  const projectInstances = slice?.objectCount ?? declaredInstances;
  const expectedInstances = slice?.expectedObjectCount ?? declaredInstances;
  const sliceSummaryDiffers = slice?.slicedObjectCount != null && slice.slicedObjectCount !== projectInstances;
  const unassignedInstances = slice?.unassignedInstances ?? [];
  const focusPart = (occurrenceId: string) => {
    setSelectedPartId((current) => current === occurrenceId ? null : occurrenceId);
    viewerSection.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return <div className="view-page printing-view" aria-label="3D 打印">
    <section className="page-intro"><div><span className="eyebrow">PRINTED PART KIT</span><h1>全部 3D 打印件</h1></div><p>打印件仅用于护罩、外壳、限位与线缆管理，不进入主承载或防坠路径。</p></section>
    <section className={`print-validation ${slice?.valid ? "pass" : "warn"}`} aria-label="打印预检摘要">
      <header><div><span className="eyebrow">MANUFACTURING PREFLIGHT</span><strong>{slice?.valid ? "软件制造预检通过" : "软件制造预检未通过"}</strong></div><div><span>{slice?.slicer ?? "真实切片器未就绪"}</span><button className="preflight-sync" type="button" disabled={refreshing} onClick={onRefresh}>{refreshing ? "正在复核证据…" : syncMeta?.checkedAt ? `证据 ${new Date(syncMeta.checkedAt).toLocaleTimeString("zh-CN", { hour12: false })} · 立即复核` : "立即复核证据"}</button><b>{validation?.release ?? "UNVERIFIED_DO_NOT_PRINT"}</b></div></header>
      <dl>
        <div><dt>工程实例</dt><dd>{projectInstances}/{expectedInstances}</dd></div>
        <div><dt>打印板</dt><dd>{slice?.plateCount ?? "—"}</dd></div>
        <div><dt>预计时间</dt><dd>{formatPrintTime(slice?.estimatedTimeSeconds)}</dd></div>
        <div><dt>预计耗材</dt><dd>{slice?.estimatedFilamentGrams != null ? `${slice.estimatedFilamentGrams.toFixed(1)} g` : "—"}</dd></div>
      </dl>
      {!!slice?.plates?.length && <div className="plate-grid">{slice.plates.map((plate) => <article className={plate.objectCount === plate.slicedObjectCount ? "pass" : "warn"} key={plate.index}><div className="plate-head"><div><span>PLATE {String(plate.index).padStart(2, "0")}</span><strong>{plate.slicedObjectCount}/{plate.objectCount} 件</strong></div><div><span>{formatPrintTime(plate.estimatedTimeSeconds)}</span><strong>{plate.estimatedFilamentGrams != null ? `${plate.estimatedFilamentGrams.toFixed(1)} g` : "—"}</strong></div></div><ul>{plate.parts.map((part) => <li key={part.id}><span>{part.id}</span><b>×{part.quantity}</b></li>)}</ul></article>)}</div>}
      {!!unassignedInstances.length && <div className="plate-unassigned"><strong>未进入打印板 · {unassignedInstances.length} 件</strong><span>{unassignedInstances.join(" · ")}</span></div>}
      <footer>{unassignedInstances.length
        ? `原生 3MF build 包含 ${projectInstances} 个实例，但只有 ${slice?.assignedObjectCount ?? slice?.slicedObjectCount ?? 0} 个进入打印板；已阻断制造放行。`
        : sliceSummaryDiffers
        ? `切片摘要列出 ${slice?.slicedObjectCount} 个对象；原生 3MF build 已独立验证 ${projectInstances}/${expectedInstances} 个实例完整。`
        : slice?.valid ? "原生 3MF build、零件数量、工件哈希与 A1 mini 排板结果一致。" : slice?.reason ?? validation?.error ?? "尚未获得有效切片结果。"}</footer>
    </section>
    <section className="print-combined" ref={viewerSection}><div><ModelViewer url={workspace.printing.status === "ready" ? artifactUrl(workspace.printing.url) : null} printUrl={null} version={workspace.generation?.revision ?? 0} printValid={slice?.valid === true} partLabels={Object.fromEntries(parts.filter((part) => part.occurrenceId).map((part) => [part.occurrenceId!, part.id]))} selectedPartId={selectedPartId} onSelectedPartIdChange={setSelectedPartId} /></div><aside><span className="eyebrow">COMPLETE KIT</span><h2>{parts.length} 种 / {declaredInstances} 件</h2><p>点击下方零件卡可在装配预览中定位；深度拓扑、测量和剖切由固定版本的 text-to-cad Viewer 完成。</p>{workspace.printing.cadViewer?.status === "ready" && <a className="cad-workbench-link" href={workspace.printing.cadViewer.url}>进入完整 CAD 工作台 →<small>text-to-cad Viewer {workspace.printing.cadViewer.version} · {workspace.printing.cadViewer.evidenceCount ?? 0} 项证据 · {workspace.printing.cadViewer.evidenceSha256?.slice(0, 10)}</small></a>}{workspace.printing.cadViewer?.status !== "ready" && <small className="cad-workbench-unavailable">完整 CAD Viewer {workspace.printing.cadViewer?.error ?? "尚未启动"}</small>}{workspace.printing.threeMf?.status === "ready" && <a className="primary-download" href={artifactUrl(workspace.printing.threeMf.url)}>下载 Bambu 工程 3MF</a>}</aside></section>
    <section className="parts-gallery">{parts.map((part) => <article className={`part-card ${part.occurrenceId === selectedPartId ? "selected" : ""}`} key={part.id}>{part.status === "ready" && part.previewUrl ? <img src={artifactUrl(part.previewUrl)} alt={`${part.id} 打印件预览`} /> : part.status === "error" ? <div className="part-error">{part.error}</div> : <div className="part-error">暂无独立预览</div>}<div><div className="part-card-meta"><span>QTY {part.quantity}</span>{part.occurrenceId && <button type="button" aria-pressed={part.occurrenceId === selectedPartId} onClick={() => focusPart(part.occurrenceId!)}>{part.occurrenceId === selectedPartId ? "取消定位" : "在模型中定位"}</button>}</div><h2>{part.id}</h2><p>{part.interface}</p><strong>{part.dimensionsMm?.map((value) => value.toFixed(1)).join(" × ")} mm</strong><div className="part-actions">{part.status === "ready" && <><a href={artifactUrl(part.stepUrl)}>STEP</a><a href={artifactUrl(part.stlUrl)}>STL</a>{part.threeMfUrl && <a href={artifactUrl(part.threeMfUrl)}>3MF</a>}</>}<small>SHA {part.files?.stl.sha256.slice(0, 10) ?? "INVALID"}</small></div></div></article>)}</section>
  </div>;
}

export default function Home() {
  const [state, setState] = useState<State | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [activeView, setActiveView] = useState<View>("summary");
  const [structureCandidateId, setStructureCandidateId] = useState<string | null>(null);
  const [structureSelection, setStructureSelection] = useState<StructureSelection | null>(null);
  const [cameraMode, setCameraMode] = useState<"technical" | "perspective">("technical");
  const [engineeringPane, setEngineeringPane] = useState<"model" | "fem">("model");
  const [selectedAssemblyStep, setSelectedAssemblyStep] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const versionRef = useRef<string | null>(null);
  const inFlightRef = useRef<Promise<void> | null>(null);
  const [structureVisible, setStructureVisible] = useState<Record<StructureCategory, boolean>>({ profiles: true, panels: true, external: true, drives: true, electronics: true, brackets: true, braces: true, printed: true, supports: true, loads: false, keepouts: false, dimensions: false });

  const refresh = useCallback((fresh = false) => {
    if (inFlightRef.current) return inFlightRef.current;
    const task = (async () => {
      setRefreshing(true);
      try {
        const params = new URLSearchParams();
        const project = new URLSearchParams(window.location.search).get("project");
        if (project) params.set("project", project);
        if (fresh) params.set("refresh", "1");
        if (versionRef.current) params.set("version", versionRef.current);
        const response = await fetch(`${API}/api/state${params.size ? `?${params}` : ""}`, { cache: "no-store" });
        if (!response.ok) throw new Error("控制服务未响应");
        const next = await response.json() as State;
        if (next.meta?.version) versionRef.current = next.meta.version;
        if (next.unchanged) setState((current) => current ? { ...current, meta: next.meta } : current);
        else setState(next);
        setLoadError(next.meta?.error ?? null);
      } catch (error) { setLoadError(error instanceof Error ? error.message : String(error)); }
    })();
    inFlightRef.current = task;
    void task.finally(() => {
      if (inFlightRef.current === task) inFlightRef.current = null;
      setRefreshing(false);
    });
    return task;
  }, []);

  useEffect(() => {
    const pop = () => { versionRef.current = null; setActiveView(initialView()); void refresh(true); };
    const visible = () => { if (!document.hidden) void refresh(); };
    window.addEventListener("popstate", pop);
    window.addEventListener("focus", visible);
    document.addEventListener("visibilitychange", visible);
    const initial = window.setTimeout(() => { setActiveView(initialView()); void refresh(); }, 0);
    const polling = window.setInterval(visible, 15_000);
    return () => { window.removeEventListener("popstate", pop); window.removeEventListener("focus", visible); document.removeEventListener("visibilitychange", visible); window.clearInterval(polling); window.clearTimeout(initial); };
  }, [refresh]);

  const navigate = (view: View) => {
    const url = new URL(window.location.href);
    if (view === "summary") url.searchParams.delete("view"); else url.searchParams.set("view", view);
    window.history.pushState({}, "", url);
    setActiveView(view);
  };
  const workspace = state?.workspace ?? null;
  const candidates = workspace?.structure.status === "ready" ? workspace.structure.candidates ?? [] : [];
  const candidate = candidates.find((item) => item.id === structureCandidateId) ?? candidates.find((item) => item.id === workspace?.structure.recommendedCandidateId) ?? candidates[0] ?? null;
  const assemblySteps = workspace?.structure.assembly?.status === "ready" ? workspace.structure.assembly.steps : [];
  const selectedStep = assemblySteps.find((step) => step.id === selectedAssemblyStep) ?? null;
  const groupedDownloads = useMemo(() => {
    const groups: Record<string, Download[]> = { "现场空间": [], "结构": [], "电子": [], "固件": [], "3D 打印": [], "FEM": [] };
    for (const item of workspace?.downloads ?? []) {
      const key = item.module.includes("space-reconstruction") ? "现场空间" : item.module.includes("structure") ? "结构" : item.module.includes("electronics") ? "电子" : item.module.includes("firmware") ? "固件" : item.module.includes("3d-printing") ? "3D 打印" : "FEM";
      groups[key].push(item);
    }
    return groups;
  }, [workspace]);

  return <main className="product-viewer" data-view={activeView}>
    <section className="product-stage">
      <Suspense fallback={<div className="full-empty"><strong>正在加载工程视图</strong><p>三维与电路组件按当前页面加载。</p></div>}>
      {loadError && <div className="floating-error">{loadError}</div>}
      {!workspace && <div className="full-empty"><strong>尚未打开产品</strong><p>运行 <code>sindri open &lt;slug&gt;</code> 后，完整设计包会在这里出现。</p></div>}

      {workspace && activeView === "summary" && <div className="view-page summary-view" aria-label="总览">
        <section className="summary-hero"><div><span className="eyebrow">GENERATED PRODUCT / R{workspace.generation?.revision ?? 1}</span><h1>{workspace.title}</h1><p>{workspace.objective}</p></div><dl><div><dt>项目工件</dt><dd>{workspace.downloads.length}</dd></div><div><dt>结构分析</dt><dd>{workspace.fem.analysisStatus ?? "NO DATA"}</dd></div><div><dt>打印零件</dt><dd>{workspace.printing.parts?.length ?? 0}</dd></div><div><dt>电子 BOM</dt><dd>{workspace.electronics.components.length}</dd></div></dl></section>
        <div className="summary-grid">
          <section className="content-card scheme-card"><span className="eyebrow">DESIGN INTENT</span><h2>设计方案</h2><p className="lead">{workspace.prompt}</p><h3>设计要点</h3><ol>{workspace.designHighlights.map((item) => <li key={item}>{item}</li>)}</ol></section>
          <section className="content-card requirements-card"><span className="eyebrow">REQUIREMENTS</span><h2>设计需求</h2>{Object.entries(workspace.constraints).map(([key, value]) => <div className="requirement-row" key={key}><span>{key}</span><strong>{formatValue(value)}</strong></div>)}<h3>验收目标</h3>{workspace.successCriteria.map((item) => <p key={item}>— {item}</p>)}</section>
        </div>
        {workspace.productGraph && <section className="system-graph"><div className="system-graph-head"><div><span className="eyebrow">LINKED PRODUCT SYSTEMS</span><h2>三系统关联</h2></div><p>{workspace.productGraph.interfaces.length} 个共享接口 · {workspace.productGraph.assetLock.length} 个锁定 Asset · R{workspace.productGraph.revision}</p></div><div className="system-node-grid">{Object.values(workspace.productGraph.systems).map((system) => <article key={system.id} className={system.update.toLowerCase().replace("_", "-")}><span>{system.update}</span><h3>{SYSTEM_LABELS[system.id] ?? system.id}</h3><p>{system.command}</p><small>{system.consumes.length ? `关联 ${system.consumes.join(" / ")}` : "无跨系统接口"}</small></article>)}</div><div className="interface-list">{workspace.productGraph.interfaces.map((item) => <article key={item.id}><div><strong>{item.id}</strong><span>{item.systems.map((system) => SYSTEM_LABELS[system] ?? system).join(" ↔ ")}</span></div><p>{Object.entries(item.resolvedValues).map(([name, value]) => `${name}=${value}`).join(" · ")}</p></article>)}</div></section>}
        <section className="reference-section"><div><span className="eyebrow">OFFICIAL REFERENCES</span><h2>参考图片</h2></div><div className="reference-grid">{workspace.referenceImages.map((item) => <ReferenceImage key={item.id} item={item} />)}</div></section>
      </div>}

      {workspace && activeView === "site" && <div className="view-page site-view" aria-label="现场空间"><SiteWorkspace site={workspace.site} project={workspace.id} apiBase={API} onRefresh={refresh} /></div>}

      {workspace && activeView === "engineering" && <div className="view-page engineering-view" aria-label="整体工程">
        <div className="mobile-segment"><button className={engineeringPane === "model" ? "active" : ""} onClick={() => setEngineeringPane("model")}>整体结构</button><button className={engineeringPane === "fem" ? "active" : ""} onClick={() => setEngineeringPane("fem")}>FEM 报告</button></div>
        <section className={`engineering-model ${engineeringPane !== "model" ? "mobile-hidden" : ""}`}>
          <div className="viewer-toolbar"><div className="candidate-switcher">{candidates.map((item, index) => <button className={candidate?.id === item.id ? "active" : ""} key={item.id} onClick={() => { setStructureCandidateId(item.id); setStructureSelection(null); }}>方案 {index + 1}</button>)}</div><div className="camera-switch"><button className={cameraMode === "technical" ? "active" : ""} onClick={() => setCameraMode("technical")}>设计图</button><button className={cameraMode === "perspective" ? "active" : ""} onClick={() => setCameraMode("perspective")}>现场透视</button></div></div>
          <div className="engineering-canvas"><StructureViewer url={candidate?.preview.status === "ready" ? artifactUrl(candidate.preview.url) : null} candidate={candidate} visible={structureVisible} onSelect={setStructureSelection} mode={cameraMode} highlightedIds={[...(selectedStep?.member_ids ?? []), ...(selectedStep?.joint_ids ?? []), ...(selectedStep?.hardware_instance_ids ?? [])]} />
            <div className="structure-layers">{(Object.keys(structureVisible) as StructureCategory[]).map((category) => <label key={category}><input type="checkbox" checked={structureVisible[category]} onChange={() => setStructureVisible((current) => ({ ...current, [category]: !current[category] }))} />{{ profiles: "型材", panels: "板材", external: "外部组件", drives: "传动", electronics: "电子", brackets: "角码", braces: "斜撑", printed: "打印件", supports: "支撑", loads: "载荷", keepouts: "禁入区", dimensions: "尺寸/轴线" }[category]}</label>)}</div>
            {candidate?.dimensions && <div className="dimension-readout"><span>FINISHED ENVELOPE / W × H × D</span><strong>{candidate.dimensions.overall.map((item) => item.value_mm.toFixed(0)).join(" × ")} mm</strong><small>{candidate.joints.length} 个角码 · {candidate.dimensions.joint_extensions.length} 根螺栓轴线</small></div>}
            {structureSelection && <div className="structure-inspector"><span>{structureSelection.kind}</span><strong>{structureSelection.id}</strong>{structureSelection.member && <><p>{structureSelection.member.profile_series} · 下料 {(structureSelection.member.cut_length_mm ?? structureSelection.member.length_mm).toFixed(1)} mm</p>{structureSelection.member.node_span_mm != null && <small>节点中心距 {structureSelection.member.node_span_mm.toFixed(1)} mm · 端部扣减 {(structureSelection.member.end_insets_mm ?? []).map((value) => value.toFixed(1)).join(" + ")} mm</small>}<small>{structureSelection.member.asset_ref ?? "NO MECHANICAL ASSET"}</small></>}{structureSelection.joint && <><p>{structureSelection.joint.member_ids?.join(" ↔ ")}</p><small>{structureSelection.joint.asset_ref ?? structureSelection.joint.hardware_id} · {structureSelection.joint.orientation?.accessible_side ?? "unknown face"} · {structureSelection.joint.accessibility ?? "UNVERIFIED"}</small><small>{structureSelection.joint.fastener_quantity ?? 0} bolts · {structureSelection.joint.bolt_asset_ref ?? "NO BOLT ASSET"}</small><small>{structureSelection.joint.t_nut_quantity ?? 0} T-nuts · {structureSelection.joint.t_nut_asset_ref ?? "NO T-NUT ASSET"}</small></>}{structureSelection.support && <><p>{structureSelection.support.role}</p><small>{structureSelection.support.asset_ref}</small></>}</div>}
          </div>
          <div className="engineering-metrics"><div><span>型材</span><strong>{candidate?.profileSeries ?? "—"}</strong></div><div><span>成本估算</span><strong>{candidate ? `¥${candidate.estimatedCostCny.toFixed(0)}` : "—"}</strong></div><div><span>型材利用率</span><strong>{workspace.structure.fabrication?.extrusionUtilization != null ? `${(workspace.structure.fabrication.extrusionUtilization * 100).toFixed(1)}%` : "—"}</strong></div><div><span>板材利用率</span><strong>{workspace.structure.fabrication?.panelUtilization != null ? `${(workspace.structure.fabrication.panelUtilization * 100).toFixed(1)}%` : "—"}</strong></div></div>
        </section>
        <aside className={`engineering-fem ${engineeringPane !== "fem" ? "mobile-hidden" : ""}`}><FemReport fem={workspace.fem} selectedCandidateId={candidate?.id} analyzedCandidateId={workspace.structure.recommendedCandidateId} /></aside>
      </div>}

      {workspace && activeView === "components" && <div className="view-page components-view" aria-label="元器件">
        <section className="page-intro"><div><span className="eyebrow">PROJECT ELECTRONICS</span><h1>电子系统与元器件</h1></div><p>电子结构、引脚网络、元器件清单与项目其他工件由同一个 Viewer 原生渲染，共享项目选择和校验状态。</p></section>
        <CircuitViewer design={workspace.electronics.viewer} apiBase={API} />
        <section className={`firmware-panel ${workspace.firmware.status}`}><header><div><span className="eyebrow">FIRMWARE / DIGITAL HIL</span><h2>固件与测试台</h2></div><strong>{workspace.firmware.status === "ready" ? workspace.firmware.hil?.status ?? "BUILT_UNFLASHED" : workspace.firmware.status.toUpperCase()}</strong></header>{workspace.firmware.status === "ready" ? <><dl><div><dt>工具链</dt><dd>Arduino CLI {workspace.firmware.report?.toolchain.version}</dd></div><div><dt>平台锁</dt><dd>{workspace.firmware.manifest?.platform}</dd></div><div><dt>板卡 Asset</dt><dd>{workspace.firmware.manifest?.boardAssetRef}</dd></div><div><dt>固件 SHA-256</dt><dd>{workspace.firmware.manifest?.firmwareSha256.slice(0, 16)}…</dd></div></dl><div className="firmware-tests">{workspace.firmware.tests.map((item) => <article key={item.id}><span>{item.op}</span><strong>{item.id}</strong><em>{item.result ? item.result.passed ? "PASS" : "FAIL" : "WAITING"}</em></article>)}</div><p>构建工件已离线校验；烧录、引脚驱动和恢复仍需与设备、fixture、固件哈希及一次性 nonce 绑定的独立物理审批。</p></> : <p>{workspace.firmware.error ?? "项目尚未注册固件构建工件。"}</p>}</section>
        <section className="bom-section"><div><span className="eyebrow">{workspace.electronics.validation?.statistics?.bom_categories ?? 10} CATEGORIES / {workspace.electronics.components.length} LINE ITEMS</span><h2>完整元器件清单</h2></div><div className="bom-table">{workspace.electronics.components.map((item, index) => <article key={item.id}><span>{String(index + 1).padStart(2, "0")}</span>{item.asset_url ? <img src={artifactUrl(item.asset_url)} alt={`${item.manufacturer} ${item.mpn}`} /> : <div className="bom-no-asset">NO ASSET</div>}<div><strong>{item.description}</strong><small>{item.id}{item.category ? ` · ${item.category}` : ""}{item.mpn ? ` · ${item.manufacturer} ${item.mpn}` : " · SPECIFICATION ONLY"}</small>{item.asset_ref && <small>{item.asset_ref}</small>}</div><b>×{item.quantity}</b><p>{item.rating}</p><em>{item.asset_status ?? item.status}{item.procurement?.[0] && <> · <a href={item.procurement[0].url} target="_blank" rel="noreferrer">来源 ↗</a></>}</em></article>)}</div></section>
      </div>}

      {workspace && activeView === "printing" && <PrintingView workspace={workspace} syncMeta={state?.meta} refreshing={refreshing} onRefresh={() => { void refresh(true); }} />}

      {workspace && activeView === "assembly" && <div className="view-page assembly-view" aria-label="装配与文件">
        <section className="assembly-steps"><div><span className="eyebrow">ASSEMBLY SEQUENCE</span><h1>装配步骤</h1><p>选择步骤可在右侧结构模型中高亮关联构件。</p>{workspace.structure.fabrication?.status === "ready" && <p>{workspace.structure.fabrication.stockBars ?? 0} 根型材原料 · {workspace.structure.fabrication.panelSheets ?? 0} 张板材 · {workspace.structure.fabrication.procurementStatus}</p>}{workspace.structure.designPolicy?.preset.status === "ready" && <p><strong>Preset</strong> · {workspace.structure.designPolicy.preset.document?.preset_ref} · {workspace.structure.designPolicy.preset.document?.status}</p>}{workspace.structure.designPolicy?.coverage.status === "ready" && <p><strong>Asset coverage</strong> · {workspace.structure.designPolicy.coverage.document?.status} · {workspace.structure.designPolicy.coverage.document?.present.length ?? 0} 个本地锁定 Asset · 离线生成</p>}</div><ol>{assemblySteps.map((step, index) => <li key={step.id}><button className={selectedStep?.id === step.id ? "active" : ""} onClick={() => setSelectedAssemblyStep(step.id)}><span>{String(index + 1).padStart(2, "0")}</span><div><strong>{step.title}</strong><small>{step.member_ids.length} 个关联构件 · 依赖 {step.depends_on.length}</small></div></button></li>)}</ol></section>
        <section className="assembly-preview"><StructureViewer url={candidate?.preview.status === "ready" ? artifactUrl(candidate.preview.url) : null} candidate={candidate} visible={structureVisible} onSelect={setStructureSelection} mode="technical" highlightedIds={[...(selectedStep?.member_ids ?? []), ...(selectedStep?.joint_ids ?? []), ...(selectedStep?.hardware_instance_ids ?? [])]} /></section>
        <section className="download-library"><div><span className="eyebrow">HASH-PROTECTED FILES</span><h1>设计文件</h1></div>{Object.entries(groupedDownloads).map(([group, items]) => <div className="download-group" key={group}><h2>{group}<span>{items.length}</span></h2>{items.map((item) => <a className={item.status} href={item.status === "ready" ? artifactUrl(item.url) : undefined} key={item.id}><div><strong>{item.type}</strong><small>{item.path.split("/").at(-1)} · {(item.bytes / 1024).toFixed(1)} KB</small></div><span>{item.status === "ready" ? "下载" : "校验失败"}</span></a>)}</div>)}</section>
      </div>}
      </Suspense>
    </section>

    <nav className="product-dock" aria-label="产品 Viewer 视图">{VIEWS.map((view) => <button key={view.id} className={activeView === view.id ? "active" : ""} aria-current={activeView === view.id ? "page" : undefined} onClick={() => navigate(view.id)}><span aria-hidden="true">{view.icon}</span><strong>{view.label}</strong></button>)}</nav>
  </main>;
}
