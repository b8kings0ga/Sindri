"use client";
/* eslint-disable @next/next/no-img-element */

import { useMemo, useRef, useState } from "react";

type Part = { id: string; type: string; left: number; top: number; rotate?: number; attrs?: Record<string, string> };
type Connection = [string, string, string, unknown[]?];
type Point = { x: number; y: number };
type Board = {
  assetRef?: string;
  assetUrl: string;
  component?: { ref: string; manufacturer: string; mpn: string; category: string; status: string; package: string; appearance_sha256?: string; procurement?: { supplier: string; url: string }[] } | null;
  geometry: { width: number; height: number; pins: Record<string, Point | [number, number]>; coordinateStatus?: string; electricalStatus?: string };
};
type PlacementPoint = { id: string; label: string; x: number; y: number; kind: string; status: string };
type PlacementPlan = {
  title: string;
  status: string;
  coordinateSystem: { view: string; origin: string; units: string; width: number; height: number };
  sources: { id: string; title: string; url: string; revision: string }[];
  display: {
    outline: { x: number; y: number; width: number; height: number; radius?: number };
    activeArea?: { x: number; y: number; width: number; height: number; view?: string };
    mountPoints: { id: string; x: number; y: number; diameter: number; status: string }[];
  };
  placements: (PlacementPoint & { width: number; height: number })[];
  points: PlacementPoint[];
  routes: { id: string; kind: string; points: [number, number][] }[];
  notes: string[];
};
export type CircuitDesign = {
  status: "ready" | "empty" | "error";
  error?: string;
  config?: { name?: string; subtitle?: string; placement?: PlacementPlan; partSizes?: Record<string, { width: number; height: number }>; instanceSizes?: Record<string, { width: number; height: number }>; partLabels?: Record<string, string> };
  diagram?: { parts: Part[]; connections: Connection[] };
  boards?: Record<string, Board>;
  instances?: Record<string, Board>;
};

const COLORS: Record<string, string> = { red: "#ff806c", black: "#6f786d", green: "#79d69b", blue: "#72a8ee", yellow: "#e6bd66", orange: "#e79555", purple: "#bf88ea", cyan: "#69d4dc" };
const FALLBACK = { width: 76, height: 58 };

function SystemPlacementOverview({ plan }: { plan: PlacementPlan }) {
  const { width, height, units } = plan.coordinateSystem;
  return <section className="system-placement" aria-label="电子系统安装俯瞰图">
    <header><div><span>SYSTEM PLACEMENT / REAR VIEW</span><h2>{plan.title}</h2><p>原点：显示器外壳左上角 · X 向右 · Y 向下 · 单位 {units}</p></div><div><strong>{width.toFixed(3)} × {height.toFixed(1)} {units}</strong><em>{plan.status}</em></div></header>
    <div className="placement-layout">
      <figure>
        <svg viewBox={`${-12} ${-12} ${width + 24} ${height + 24}`} role="img" aria-label="显示器背面元器件安装坐标图">
          <defs><pattern id="placement-grid" width="10" height="10" patternUnits="userSpaceOnUse"><path d="M10 0H0V10" /></pattern></defs>
          <rect className="placement-grid" x="0" y="0" width={width} height={height} />
          <rect className="display-outline" {...plan.display.outline} rx={plan.display.outline.radius ?? 0} />
          {plan.display.activeArea && <rect className="display-active-area" {...plan.display.activeArea} />}
          <g className="placement-routes">{plan.routes.map((route) => <polyline className={route.kind} points={route.points.map((point) => point.join(",")).join(" ")} key={route.id} />)}</g>
          <g className="placement-boxes">{plan.placements.map((item) => <g key={item.id}><rect className={item.kind} x={item.x} y={item.y} width={item.width} height={item.height} rx="2"/><text x={item.x + 3} y={item.y + 6}>{item.id}</text><text className="placement-label" x={item.x + 3} y={item.y + 12}>{item.label}</text></g>)}</g>
          <g className="manufacturer-mounts">{plan.display.mountPoints.map((point) => <g key={point.id}><circle cx={point.x} cy={point.y} r={point.diameter / 2}/><text x={point.x + 2.5} y={point.y - 2}>{point.id}</text></g>)}</g>
          <g className="installation-points">{plan.points.map((point) => <g className={point.kind} key={point.id}><circle cx={point.x} cy={point.y} r="2.5"/><text x={point.x + 3.5} y={point.y + 1}>{point.id}</text></g>)}</g>
          <g className="placement-dimensions"><text x="0" y="-4">0</text><text x={width} y="-4" textAnchor="end">X {width.toFixed(3)}</text><text x="-4" y={height} textAnchor="end">Y {height.toFixed(1)}</text></g>
        </svg>
        <figcaption><span><i className="manufacturer"/>厂家 DXF 孔位</span><span><i className="project"/>项目安装点</span><span><i className="route"/>线缆路径</span></figcaption>
      </figure>
      <aside>
        <div className="placement-point-head"><span>INSTALLATION POINTS</span><strong>{plan.points.length} 个安装 / 接口点</strong></div>
        <div className="placement-point-list">{plan.points.map((point) => <article key={point.id}><b>{point.id}</b><div><strong>{point.label}</strong><small>{point.kind} · {point.status}</small></div><code>X {point.x.toFixed(1)} / Y {point.y.toFixed(1)}</code></article>)}</div>
        <div className="placement-source-list">{plan.sources.map((source) => <a href={source.url} target="_blank" rel="noreferrer" key={source.id}><span>{source.revision}</span>{source.title} ↗</a>)}</div>
      </aside>
    </div>
    <footer>{plan.notes.map((note) => <p key={note}>△ {note}</p>)}</footer>
  </section>;
}

function rotate(point: Point, angle: number): Point {
  if (angle === 90) return { x: 1 - point.y, y: point.x };
  if (angle === 180) return { x: 1 - point.x, y: 1 - point.y };
  if (angle === 270) return { x: point.y, y: 1 - point.x };
  return point;
}

export function CircuitViewer({ design, apiBase = "" }: { design?: CircuitDesign; apiBase?: string }) {
  const [selectedPart, setSelectedPart] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [rotations, setRotations] = useState<Record<string, number>>({});
  const [draftPins, setDraftPins] = useState<Record<string, Record<string, Point>>>({});
  const [dragging, setDragging] = useState<{ partId: string; pin: string } | null>(null);
  const [panning, setPanning] = useState<{ clientX: number; clientY: number; x: number; y: number } | null>(null);
  const [saveStatus, setSaveStatus] = useState<string>("");
  const svgRef = useRef<SVGSVGElement | null>(null);
  const model = useMemo(() => {
    if (design?.status !== "ready" || !design.diagram) return null;
    const parts = design.diagram.parts.filter((part) => part.type !== "wokwi-text");
    const size = (part: Part) => design.config?.instanceSizes?.[part.id] ?? design.config?.partSizes?.[part.type] ?? FALLBACK;
    const minX = Math.min(...parts.map((part) => part.left)) - 80;
    const minY = Math.min(...parts.map((part) => part.top)) - 80;
    const maxX = Math.max(...parts.map((part) => part.left + size(part).width)) + 80;
    const maxY = Math.max(...parts.map((part) => part.top + size(part).height)) + 80;
    const pinsByPart = new Map<string, string[]>();
    for (const connection of design.diagram.connections) for (const reference of connection.slice(0, 2) as string[]) {
      const [id, pin] = reference.split(":", 2); const values = pinsByPart.get(id) ?? [];
      if (!values.includes(pin)) values.push(pin); pinsByPart.set(id, values);
    }
    const byId = new Map(parts.map((part) => [part.id, part]));
    const endpoint = (reference: string) => {
      const [id, pin] = reference.split(":", 2); const part = byId.get(id); if (!part) return null;
      const dimensions = size(part); const geometry = (design.instances?.[part.id] ?? design.boards?.[part.type])?.geometry; const raw = draftPins[id]?.[pin] ?? geometry?.pins?.[pin];
      if (raw && geometry) {
        const value = Array.isArray(raw) ? { x: raw[0], y: raw[1] } : raw;
        const normalized = rotate({ x: value.x / geometry.width, y: value.y / geometry.height }, rotations[id] ?? part.rotate ?? 0);
        return { x: part.left + normalized.x * dimensions.width, y: part.top + normalized.y * dimensions.height };
      }
      const pins = pinsByPart.get(id) ?? [pin]; const index = Math.max(0, pins.indexOf(pin)); const left = index < Math.ceil(pins.length / 2);
      const offset = left ? index : index - Math.ceil(pins.length / 2); const count = left ? Math.ceil(pins.length / 2) : Math.floor(pins.length / 2);
      return { x: part.left + (left ? 0 : dimensions.width), y: part.top + (offset + 1) / (count + 1) * dimensions.height };
    };
    return { parts, size, minX, minY, width: maxX - minX, height: maxY - minY, endpoint };
  }, [design, rotations, draftPins]);

  if (!model) return <div className="artifact-error">{design?.error ?? "电子设计工件不可用"}</div>;
  const selected = model.parts.find((part) => part.id === selectedPart) ?? null;
  const selectedBoard = selected ? design?.instances?.[selected.id] ?? design?.boards?.[selected.type] : null;
  const width = model.width / zoom; const height = model.height / zoom;
  const viewBox = `${model.minX + (model.width - width) / 2 + pan.x} ${model.minY + (model.height - height) / 2 + pan.y} ${width} ${height}`;

  return <div className="native-circuit" aria-label="项目电子系统设计图">
    {design?.config?.placement && <SystemPlacementOverview plan={design.config.placement} />}
    <div className="native-circuit-meta"><div><span>PROJECT ELECTRONICS</span><strong>{design?.config?.name}</strong></div><p>{design?.config?.subtitle}</p><div className="circuit-tools"><button onClick={() => setZoom((value) => Math.max(.65, value / 1.2))}>−</button><button onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }); }}>自动取景</button><button onClick={() => setZoom((value) => Math.min(2.8, value * 1.2))}>＋</button></div><em>{model.parts.length} PARTS · {design?.diagram?.connections.length} NETS</em></div>
    <div className="circuit-layout">
      <div className="circuit-stage">
        <svg ref={svgRef} viewBox={viewBox} role="img" aria-label="电子连接网络" onWheel={(event) => { event.preventDefault(); setZoom((value) => Math.min(2.8, Math.max(.65, value * (event.deltaY < 0 ? 1.1 : .9)))); }} onPointerDown={(event) => { if (event.target === event.currentTarget) setPanning({ clientX: event.clientX, clientY: event.clientY, x: pan.x, y: pan.y }); }} onPointerMove={(event) => {
          if (panning && svgRef.current && !dragging) { const box = svgRef.current.getBoundingClientRect(); setPan({ x: panning.x - (event.clientX - panning.clientX) * width / box.width, y: panning.y - (event.clientY - panning.clientY) * height / box.height }); return; }
          if (!dragging || !svgRef.current) return; const part = model.parts.find((item) => item.id === dragging.partId); if (!part) return;
          const matrix = svgRef.current.getScreenCTM(); if (!matrix) return; const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse()); const dimensions = model.size(part);
          const visible = { x: Math.min(1, Math.max(0, (point.x - part.left) / dimensions.width)), y: Math.min(1, Math.max(0, (point.y - part.top) / dimensions.height)) };
          const normalized = rotate(visible, (360 - (rotations[part.id] ?? part.rotate ?? 0)) % 360);
          setDraftPins((current) => ({ ...current, [part.id]: { ...(current[part.id] ?? {}), [dragging.pin]: normalized } }));
        }} onPointerUp={() => { setDragging(null); setPanning(null); }} onPointerLeave={() => { setDragging(null); setPanning(null); }}>
          <g className="circuit-wires">{design?.diagram?.connections.map((connection, index) => {
            const start = model.endpoint(connection[0]); const end = model.endpoint(connection[1]); if (!start || !end) return null;
            const active = !selectedPart || connection[0].startsWith(`${selectedPart}:`) || connection[1].startsWith(`${selectedPart}:`);
            const lane = (start.x + end.x) / 2 + ((index % 9) - 4) * 3;
            return <path key={`${connection[0]}>${connection[1]}`} className={active ? "active" : "muted"} d={`M${start.x},${start.y} H${lane} V${end.y} H${end.x}`} stroke={COLORS[connection[2]] ?? connection[2] ?? COLORS.black} />;
          })}</g>
          <g className="circuit-parts">{model.parts.map((part) => {
            const dimensions = model.size(part); const board = design?.instances?.[part.id] ?? design?.boards?.[part.type]; const label = design?.config?.partLabels?.[part.id] ?? part.attrs?.label ?? part.id;
            const assetUrl = board?.assetUrl?.startsWith("http") ? board.assetUrl : `${apiBase}${board?.assetUrl ?? ""}`;
            return <g key={part.id} transform={`translate(${part.left} ${part.top})`} className={selectedPart === part.id ? "selected" : ""} onClick={() => setSelectedPart((value) => value === part.id ? null : part.id)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") setSelectedPart(part.id); }} role="button" aria-label={label} tabIndex={0}>
              <rect width={dimensions.width} height={dimensions.height} rx="8" />
              {board ? <image href={assetUrl} width={dimensions.width} height={dimensions.height} preserveAspectRatio="xMidYMid meet" /> : <><text x={dimensions.width / 2} y={dimensions.height / 2 - 3} textAnchor="middle">{label}</text><text className="part-kind" x={dimensions.width / 2} y={dimensions.height / 2 + 14} textAnchor="middle">{part.type.replace("wokwi-", "")}</text></>}
              {selectedPart === part.id && board && Object.entries(board.geometry.pins).map(([name]) => { const point = model.endpoint(`${part.id}:${name}`); if (!point) return null; return <g className="pin-marker" key={name} transform={`translate(${point.x - part.left} ${point.y - part.top})`} onPointerDown={(event) => { event.stopPropagation(); setDragging({ partId: part.id, pin: name }); }}><circle r="5"/><text x="7" y="-6">{name}</text></g>; })}
            </g>;
          })}</g>
        </svg>
      </div>
      {selected && <aside className="component-inspector"><span>COMPONENT INSTANCE</span><h2>{design?.config?.partLabels?.[selected.id] ?? selected.id}</h2><small>{selected.id} · {selected.type}</small>{selectedBoard?.component ? <><img src={`${apiBase}${selectedBoard.assetUrl}`} alt={selectedBoard.component.mpn}/><dl><div><dt>型号</dt><dd>{selectedBoard.component.mpn}</dd></div><div><dt>厂商</dt><dd>{selectedBoard.component.manufacturer}</dd></div><div><dt>版本</dt><dd>{selectedBoard.component.ref}</dd></div><div><dt>封装</dt><dd>{selectedBoard.component.package}</dd></div><div><dt>状态</dt><dd>{selectedBoard.component.status}</dd></div><div><dt>触点位置</dt><dd>{selectedBoard.geometry.coordinateStatus ?? "UNVERIFIED"}</dd></div><div><dt>电气定义</dt><dd>{selectedBoard.geometry.electricalStatus ?? "UNVERIFIED"}</dd></div></dl><div className="pin-rotation"><span>触点方向</span>{[0, 90, 180, 270].map((angle) => <button className={(rotations[selected.id] ?? selected.rotate ?? 0) === angle ? "active" : ""} key={angle} onClick={() => setRotations((value) => ({ ...value, [selected.id]: angle }))}>{angle}°</button>)}</div>{selectedBoard.component.procurement?.map((entry) => <a key={entry.url} href={entry.url} target="_blank" rel="noreferrer">{entry.supplier} 资料 / 购买入口 ↗</a>)}{Object.keys(draftPins[selected.id] ?? {}).length > 0 && <div className="calibration-save"><p>拖动后的坐标会创建新的不可变 Asset revision；这只证明图片对齐，不证明电气编号。</p><button onClick={async () => {
        if (!selectedBoard.component?.appearance_sha256) return; setSaveStatus("保存并重新生成…");
        const pins = Object.fromEntries(Object.entries(selectedBoard.geometry.pins).map(([name, raw]) => { const point = draftPins[selected.id]?.[name] ?? (Array.isArray(raw) ? { x: raw[0] / selectedBoard.geometry.width, y: raw[1] / selectedBoard.geometry.height } : { x: raw.x / selectedBoard.geometry.width, y: raw.y / selectedBoard.geometry.height }); return [name, point]; }));
        try { const project = new URLSearchParams(window.location.search).get("project"); const response = await fetch(`${apiBase}/api/electronics/calibrate`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ project, assetRef: selectedBoard.component.ref, appearanceSha256: selectedBoard.component.appearance_sha256, pins }) }); const result = await response.json(); if (!response.ok) throw new Error(result.error); setSaveStatus(`已生成 ${result.ref}`); setDraftPins((current) => { const next = { ...current }; delete next[selected.id]; return next; }); } catch (error) { setSaveStatus(error instanceof Error ? error.message : String(error)); }
      }}>保存触点 revision</button><small>{saveStatus}</small></div>}</> : <p>该实例是规格占位件，尚未锁定具体 Asset。</p>}</aside>}
    </div>
    <div className="circuit-legend"><span><i className="signal" />信号</span><span><i className="power" />电源</span><span><i className="ground" />地线</span><b>{selectedPart ? `已选择 ${selectedPart} · 仅突出相关网络` : "选择任一器件查看型号、触点与采购资料"}</b></div>
  </div>;
}
