type Hotspot = { member?: string; joint?: string; case?: string; utilization?: number; safety_factor?: number; deflection_mm?: number };
export type FemData = {
  status: "ready" | "empty" | "error"; error?: string; analysisStatus?: string;
  summary?: { minimum_safety_factor?: number; failures?: string[]; max_deflection?: { magnitude_mm?: number; case?: string }; critical_member?: { member?: string; utilization?: number } };
  report?: { model?: { name?: string; description?: string }; solver?: { name?: string; version?: string; runtime_seconds?: number }; loadCases?: { id?: string; name?: string; status?: string }[]; memberHotspots?: Hotspot[]; jointHotspots?: Hotspot[]; limitations?: string[]; recommendations?: string[]; proofLoadPlan?: { required?: boolean; factor?: number; method?: string; stages_percent?: number[]; acceptance?: string[] } | null };
};

export function FemReport({ fem, selectedCandidateId, analyzedCandidateId }: { fem: FemData; selectedCandidateId?: string | null; analyzedCandidateId?: string | null }) {
  if (fem.status !== "ready") return <div className="artifact-error">{fem.error ?? "尚无 FEM 数据"}</div>;
  const members = fem.report?.memberHotspots?.slice(0, 8) ?? [];
  const mismatchedCandidate = Boolean(selectedCandidateId && analyzedCandidateId && selectedCandidateId !== analyzedCandidateId);
  return <div className="native-fem">
    {mismatchedCandidate && <div className="fem-candidate-warning"><strong>当前 FEM 不属于所选候选</strong><span>报告对应推荐候选；切换结构候选不会复用或伪装 FEM 证据。</span></div>}
    <section className="fem-native-head"><div><span>STRUCTURAL ANALYSIS</span><h2>{fem.report?.model?.name ?? "FEM 报告"}</h2><p>{fem.report?.model?.description}</p></div><strong className={fem.analysisStatus === "PASS" ? "pass" : "warn"}>{fem.analysisStatus ?? "NO DATA"}</strong></section>
    <section className="fem-native-metrics"><article><span>最大位移</span><b>{fem.summary?.max_deflection?.magnitude_mm?.toFixed(3) ?? "—"} mm</b><small>{fem.summary?.max_deflection?.case}</small></article><article><span>最小安全系数</span><b>{fem.summary?.minimum_safety_factor?.toFixed(2) ?? "—"}</b></article><article><span>关键构件</span><b>{fem.summary?.critical_member?.member ?? "—"}</b><small>利用率 {fem.summary?.critical_member?.utilization?.toFixed(3) ?? "—"}</small></article></section>
    <section className="fem-native-table"><h3>关键构件</h3>{members.map((item, index) => <div key={`${item.member}-${index}`}><span>{item.member ?? "—"}</span><b>{item.case ?? "—"}</b><em>{item.utilization?.toFixed(3) ?? item.safety_factor?.toFixed(2) ?? "—"}</em></div>)}</section>
    <section className="fem-native-notes"><div><h3>局限</h3>{fem.report?.limitations?.map((item) => <p key={item}>— {item}</p>)}</div><div><h3>建议</h3>{fem.report?.recommendations?.map((item) => <p key={item}>— {item}</p>)}</div></section>
  </div>;
}
