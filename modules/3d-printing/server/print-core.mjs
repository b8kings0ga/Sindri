import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import JSZip from "jszip";
import {
  bambuFilamentProfile, bambuMachineProfile, bambuProcessProfile, bambuStudioBin,
  rootDir, runProcess,
} from "./runtime.mjs";
import { bambuAdapter, BAMBU_MCP_PIN } from "./bambu-mcp-client.mjs";

export const PRINT_STATES = [
  "designing", "optimizing", "ready_for_approval", "approved", "uploading",
  "printing", "paused", "completed", "failed", "cancelled",
];

const transitions = {
  designing: ["optimizing", "failed", "cancelled"],
  optimizing: ["ready_for_approval", "failed", "cancelled"],
  ready_for_approval: ["approved", "failed", "cancelled"],
  approved: ["uploading", "failed", "cancelled"],
  uploading: ["printing", "failed", "cancelled"],
  printing: ["paused", "completed", "failed", "cancelled"],
  paused: ["printing", "failed", "cancelled"],
  completed: [], failed: [], cancelled: [],
};

const idleStates = new Set(["IDLE", "FINISH", "COMPLETED", "UNKNOWN"]);
const runtimeDir = path.join(rootDir, "runtime", "print-jobs");
const eventsFile = path.join(runtimeDir, "events.jsonl");
const approvalTtlMs = 10 * 60 * 1000;

function nowIso(clock) { return new Date(clock()).toISOString(); }
function sha256(value) { return crypto.createHash("sha256").update(value).digest("hex"); }
function stable(value) {
  if (Array.isArray(value)) return value.map(stable);
  if (value && typeof value === "object") return Object.fromEntries(Object.keys(value).sort().map((key) => [key, stable(value[key])]));
  return value;
}
function fingerprint(value) { return sha256(JSON.stringify(stable(value))); }
function amsFingerprint(amsResolution, filaments) {
  const trays = (filaments?.trays || []).map((tray) => ({
    slot: tray.slot,
    loaded: tray.loaded,
    trayType: tray.tray_type,
    trayColor: tray.tray_color,
    trayInfoIdx: tray.tray_info_idx,
  }));
  return fingerprint({ slots: amsResolution?.ams_slots || [], matches: amsResolution?.matches || [], trays });
}

function publicJob(job) {
  if (!job) return null;
  const safe = { ...job };
  delete safe.nonceHash;
  delete safe.jobDir;
  delete safe.artifact;
  delete safe.filamentProfile;
  if (safe.printer) safe.printer = publicPrinterStatus(safe.printer);
  if (safe.telemetry) safe.telemetry = publicPrinterStatus(safe.telemetry);
  if (safe.filaments) safe.filaments = {
    summary: safe.filaments.summary,
    trays: (safe.filaments.trays || []).map((tray) => ({
      slot: tray.slot,
      loaded: tray.loaded,
      name: tray.display_name,
      type: tray.tray_type,
      color: tray.tray_color,
      sku: tray.tray_info_idx,
      remainPercent: tray.remain_percent,
      confidence: tray.match_confidence,
    })),
  };
  return safe;
}

function publicPrinterStatus(status) {
  if (!status) return null;
  return {
    connected: status.connected,
    status: status.status,
    model: status.model,
    modelSource: status.modelSource,
    modelInferenceWarning: status.modelInferenceWarning,
    temperatures: status.temperatures,
    print: status.print,
    error: status.error,
  };
}

export function materialAllowed(material) {
  const normalized = String(material || "").trim().toUpperCase();
  if (!normalized) return { allowed: false, reason: "未识别材料" };
  if (/PVA/.test(normalized)) return { allowed: false, reason: "PVA 余料和干燥状态不可验证，AMS Lite 禁止" };
  if (/TPE/.test(normalized)) return { allowed: false, reason: "TPE 不兼容 AMS Lite" };
  if (/TPU/.test(normalized) && !/(FOR AMS|AMS COMPATIBLE|AMS-COMPATIBLE)/.test(normalized)) {
    return { allowed: false, reason: "仅允许明确标记 AMS 兼容的 TPU" };
  }
  if (/(CF|CARBON|GF|GLASS FIBER|METAL|GLOW)/.test(normalized)) return { allowed: false, reason: "高磨蚀材料不在 A1 mini 首版白名单" };
  if (/^(GENERIC )?(PLA|PETG)/.test(normalized) || /TPU.*(FOR AMS|AMS COMPATIBLE|AMS-COMPATIBLE)/.test(normalized)) {
    return { allowed: true };
  }
  return { allowed: false, reason: `材料 ${material} 不在 AMS Lite 白名单` };
}

export function assertTransition(from, to) {
  if (!PRINT_STATES.includes(to) || !transitions[from]?.includes(to)) throw new Error(`非法打印状态迁移：${from} → ${to}`);
}

async function ensureSlicedArtifact(version, jobDir, onLine, options = {}) {
  const source = version.artifacts?.threeMf?.path || version.artifact3mf;
  if (!source || !path.isAbsolute(source)) throw new Error("打印准备要求已解析并校验的绝对 3MF 工件路径");
  const sourceBytes = await fs.readFile(source);
  const expectedSourceHash = version.artifacts?.threeMf?.sha256;
  if (expectedSourceHash && sha256(sourceBytes) !== expectedSourceHash) throw new Error("打印包 3MF 哈希已改变");
  const artifact = path.join(jobDir, "plate.gcode.3mf");
  const candidatesRoot = path.join(jobDir, "candidates");
  await fs.mkdir(candidatesRoot, { recursive: true });
  const baseProfile = JSON.parse(await fs.readFile(bambuProcessProfile, "utf8"));
  const candidates = [
    { id: "flat-normal", orient: false, support: "normal(auto)", style: "snug", brim: 0 },
    { id: "flat-tree", orient: false, support: "tree(auto)", style: "tree_slim", brim: 0 },
    { id: "flat-normal-brim", orient: false, support: "normal(auto)", style: "snug", brim: 3 },
    { id: "flat-tree-brim", orient: false, support: "tree(auto)", style: "tree_slim", brim: 3 },
    { id: "auto-normal", orient: true, support: "normal(auto)", style: "snug", brim: 0 },
    { id: "auto-tree", orient: true, support: "tree(auto)", style: "tree_slim", brim: 0 },
    { id: "flat-none", orient: false, support: "none", style: "none", brim: 0 },
    { id: "auto-none", orient: true, support: "none", style: "none", brim: 0 },
  ];
  const scored = [];
  for (const candidate of candidates) {
    const candidateDir = path.join(candidatesRoot, candidate.id);
    await fs.mkdir(candidateDir, { recursive: true });
    const profile = {
      ...baseProfile,
      name: `Sindri 3D candidate ${candidate.id}`,
      enable_support: candidate.support === "none" ? "0" : "1",
      support_type: candidate.support === "none" ? baseProfile.support_type : candidate.support,
      support_style: candidate.style === "none" ? baseProfile.support_style : candidate.style,
      brim_type: candidate.brim ? "outer_only" : "no_brim",
      brim_width: String(candidate.brim),
    };
    const profilePath = path.join(candidateDir, "process.json");
    await fs.writeFile(profilePath, `${JSON.stringify(profile, null, 2)}\n`);
    try {
      await runProcess(
        bambuStudioBin,
        [
          "--debug=2", "--load-settings", `${bambuMachineProfile};${profilePath}`,
          "--load-filaments", options.filamentProfile || bambuFilamentProfile,
          `--orient=${candidate.orient ? 1 : 0}`, `--arrange=${candidate.orient ? 1 : 0}`, "--ensure-on-bed",
          "--slice=0", "--export-3mf", "plate.gcode.3mf", "--outputdir", candidateDir, source,
        ],
        { cwd: rootDir },
        onLine,
      );
      const result = JSON.parse(await fs.readFile(path.join(candidateDir, "result.json"), "utf8"));
      const plate = result.sliced_plates?.[0];
      const filaments = plate?.filaments || [];
      const totalG = filaments.reduce((sum, item) => sum + Number(item.total_used_g || 0), 0);
      const modelG = filaments.reduce((sum, item) => sum + Number(item.main_used_g || 0), 0);
      const objects = plate?.objects || [];
      const minX = Math.min(...objects.map((item) => Number(item.bbox?.x || 0)));
      const minY = Math.min(...objects.map((item) => Number(item.bbox?.y || 0)));
      const maxX = Math.max(...objects.map((item) => Number(item.bbox?.x || 0) + Number(item.bbox?.width || 0)));
      const maxY = Math.max(...objects.map((item) => Number(item.bbox?.y || 0) + Number(item.bbox?.depth || 0)));
      const layout = [maxX - minX, maxY - minY];
      const withinSafe = layout.every((size) => size <= 170.001);
      const allOnBed = objects.every((item) => Math.abs(Number(item.bbox?.z || 0)) <= 0.05);
      const stabilityRatios = objects.map((item) => {
        const footprint = Math.min(Number(item.bbox?.width || 0), Number(item.bbox?.depth || 0));
        const height = Number(item.bbox?.height || 0);
        return height <= 10 ? 1 : footprint / Math.max(height, 0.001);
      });
      const supportGate = !version.printValidation.support_required || candidate.support !== "none";
      const stableGate = Boolean(allOnBed && stabilityRatios.every((ratio) => ratio >= (candidate.brim ? 0.18 : 0.25)));
      const valid = result.return_code === 0 && Boolean(plate) && !plate.warning_message && withinSafe && stableGate && supportGate;
      scored.push({
        ...candidate, valid, warning: plate?.warning_message || null, layoutMm: layout.map((value) => Number(value.toFixed(2))),
        totalG: Number(totalG.toFixed(2)), modelG: Number(modelG.toFixed(2)), supportG: Number(Math.max(0, totalG - modelG).toFixed(2)),
        timeSeconds: Math.round(plate?.total_predication || 0), withinSafe, allOnBed, stableGate,
        stabilityRatios: stabilityRatios.map((value) => Number(value.toFixed(3))), supportGate,
        surfaceOrientationScore: Math.max(...objects.map((item) => Number(item.bbox?.height || 0))) <= Number(version.printValidation.layout_mm?.[2] || 0) + 0.05 ? 1 : 0.7,
        artifact: path.join(candidateDir, "plate.gcode.3mf"),
      });
    } catch (error) {
      scored.push({ ...candidate, valid: false, error: error.message });
    }
  }
  const supportRank = { none: 0, "normal(auto)": 1, "tree(auto)": 2 };
  const eligible = scored.filter((candidate) => candidate.valid).sort((a, b) =>
    a.totalG - b.totalG
    || a.timeSeconds - b.timeSeconds
    || b.surfaceOrientationScore - a.surfaceOrientationScore
    || a.supportG - b.supportG
    || supportRank[a.support] - supportRank[b.support],
  );
  const selected = eligible[0];
  if (!selected) throw new Error("8 个打印朝向/支撑候选均未通过稳定性与板面硬门槛");
  await fs.copyFile(selected.artifact, artifact);
  let bytes = await fs.readFile(artifact);
  let zip = await JSZip.loadAsync(bytes);
  if (options.filamentBinding) {
    const { trayInfoIdx, color, type, vendor } = options.filamentBinding;
    const sliceInfoFile = zip.file("Metadata/slice_info.config");
    const projectSettingsFile = zip.file("Metadata/project_settings.config");
    const plateFile = zip.file("Metadata/plate_1.json");
    if (!sliceInfoFile || !projectSettingsFile || !plateFile) throw new Error("切片工件缺少 AMS 材料元数据");
    const sliceInfo = (await sliceInfoFile.async("string"))
      .replace(/tray_info_idx="[^"]*"/, `tray_info_idx="${trayInfoIdx}"`)
      .replace(/type="[^"]*" color="#[0-9A-Fa-f]{6,8}"/, `type="${type}" color="${color}"`);
    const projectSettings = JSON.parse(await projectSettingsFile.async("string"));
    projectSettings.filament_ids = [trayInfoIdx];
    projectSettings.filament_type = [type];
    projectSettings.filament_colour = [color];
    projectSettings.filament_vendor = [vendor];
    const plateJson = JSON.parse(await plateFile.async("string"));
    plateJson.filament_colors = [color];
    zip.file("Metadata/slice_info.config", sliceInfo);
    zip.file("Metadata/project_settings.config", JSON.stringify(projectSettings));
    zip.file("Metadata/plate_1.json", JSON.stringify(plateJson));
    bytes = await zip.generateAsync({ type: "nodebuffer", compression: "DEFLATE", compressionOptions: { level: 9 } });
    await fs.writeFile(artifact, bytes);
    zip = await JSZip.loadAsync(bytes);
  }
  if (!zip.file("Metadata/plate_1.gcode")) throw new Error("切片工件缺少 Metadata/plate_1.gcode");
  return {
    artifact,
    artifactSha256: sha256(bytes),
    slicer: "Bambu Studio 2.7.1.62",
    sourceVersion: version.id,
    estimates: {
      timeSeconds: selected.timeSeconds,
      filamentG: selected.totalG,
      modelFilamentG: selected.modelG,
      supportFilamentG: selected.supportG,
    },
    optimization: {
      candidateCount: scored.length,
      selected: selected.id,
      objective: ["total_filament_g", "time_seconds", "surface_orientation", "support_contact"],
      candidates: scored.map((entry) => { const candidate = { ...entry }; delete candidate.artifact; return candidate; }),
    },
  };
}

function printerIdle(status) {
  return Boolean(status?.connected && idleStates.has(String(status.status || "").toUpperCase()));
}

function normalizeModel(value) {
  return String(value || "").toLowerCase().replace(/bambu|lab|mini|\s+/g, (match) => match === "mini" ? "mini" : "").replace(/[^a-z0-9]/g, "");
}

function printerModelMatches(status, expected = "A1 mini") {
  return normalizeModel(status?.model) === normalizeModel(expected);
}

function hardFault(status) {
  if (!status?.connected) return "打印机遥测断线";
  const raw = status.raw || {};
  const hms = raw.hms || raw.hms_error || raw.print_error;
  if (Array.isArray(hms) ? hms.length > 0 : Boolean(hms && hms !== 0 && hms !== "0")) return "打印机 HMS/硬件故障";
  if (Number(status.temperatures?.nozzle?.actual || 0) > 310) return "喷嘴温度异常";
  if (Number(status.temperatures?.bed?.actual || 0) > 120) return "热床温度异常";
  if (raw.nozzle_filament === false || raw.filament_state === "runout") return "检测到断料";
  return null;
}

export class PrintPipeline {
  constructor({ adapter = bambuAdapter, clock = Date.now, randomBytes = crypto.randomBytes, emit = () => {}, sliceArtifact = ensureSlicedArtifact, storageDir = runtimeDir } = {}) {
    this.adapter = adapter;
    this.clock = clock;
    this.randomBytes = randomBytes;
    this.emit = emit;
    this.sliceArtifact = sliceArtifact;
    this.storageDir = storageDir;
    this.eventsFile = path.join(storageDir, "events.jsonl");
    this.current = null;
    this.monitor = null;
    this.busy = false;
  }

  async init() {
    await fs.mkdir(this.storageDir, { recursive: true });
    const entries = await fs.readdir(this.storageDir, { withFileTypes: true });
    const jobs = [];
    for (const entry of entries) {
      if (!entry.isDirectory()) continue;
      try { jobs.push(JSON.parse(await fs.readFile(path.join(this.storageDir, entry.name, "job.json"), "utf8"))); } catch {}
    }
    jobs.sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)));
    this.current = jobs[0] || null;
    if (["uploading", "printing", "paused"].includes(this.current?.state)) this.startMonitor();
    return publicJob(this.current);
  }

  async append(type, fields = {}) {
    const event = { at: nowIso(this.clock), type, jobId: this.current?.id || null, ...fields };
    await fs.mkdir(this.storageDir, { recursive: true });
    await fs.appendFile(this.eventsFile, `${JSON.stringify(event)}\n`, "utf8");
    this.emit("print-job", { job: publicJob(this.current), event });
  }

  async persist() {
    this.current.updatedAt = nowIso(this.clock);
    await fs.writeFile(path.join(this.current.jobDir, "job.json"), `${JSON.stringify(this.current, null, 2)}\n`, { mode: 0o600 });
  }

  async transition(to, details = {}) {
    assertTransition(this.current.state, to);
    const from = this.current.state;
    this.current = { ...this.current, ...details, state: to };
    await this.persist();
    await this.append("state", { from, to, details });
    return publicJob(this.current);
  }

  async prepare(version, onLine = () => {}) {
    if (this.busy) throw new Error("已有打印准备任务正在运行");
    if (!version?.printValidation?.valid || version.printValidation?.artifactIntegrity !== true || version.printValidation?.partLabelGate !== true) {
      throw new Error("当前打印包未通过几何、标签与工件完整性验证");
    }
    if (this.current && !["completed", "failed", "cancelled"].includes(this.current.state)) throw new Error(`已有未结束打印任务 ${this.current.id}`);
    const material = version.printValidation.slice_validation.material || "Generic PLA";
    const policy = materialAllowed(material);
    if (!policy.allowed) throw new Error(policy.reason);

    this.busy = true;
    const id = `print-${new Date(this.clock()).toISOString().replace(/[-:.TZ]/g, "").slice(0, 14)}-${this.randomBytes(3).toString("hex")}`;
    const jobDir = path.join(this.storageDir, id);
    await fs.mkdir(jobDir, { recursive: true, mode: 0o700 });
    this.current = {
      id, jobDir, state: "designing", createdAt: nowIso(this.clock), updatedAt: nowIso(this.clock),
      sourceVersion: version.id, machine: "Bambu Lab A1 mini 0.4 nozzle", plate: "Textured PEI Plate",
      material, materialPolicy: policy, support: version.printValidation.support_strategy || "none",
      layoutMm: version.printValidation.layout_mm, safeAreaMm: version.printValidation.safe_area_mm,
      spareWeightChecked: false, mcp: BAMBU_MCP_PIN,
    };
    await this.persist();
    await this.append("created");
    try {
      await this.transition("optimizing");
      const configured = await this.adapter.configurationStatus();
      let printer = null;
      let filaments = null;
      let amsResolution = null;
      let preflightError = null;
      if (configured.configured) {
        try {
          [printer, filaments] = await Promise.all([this.adapter.status(), this.adapter.filaments()]);
        } catch (error) { preflightError = error.message; }
      } else preflightError = configured.reason;
      const filamentProfile = filaments?.recommended?.load_filaments || bambuFilamentProfile;
      const recommendedSlot = filaments?.recommended?.slot;
      const selectedTray = filaments?.trays?.find((tray) => tray.slot === recommendedSlot);
      const trayColor = String(selectedTray?.tray_color || "FFFFFF").replace(/^#/, "").slice(0, 6);
      const filamentBinding = selectedTray?.tray_info_idx ? {
        trayInfoIdx: selectedTray.tray_info_idx,
        color: `#${trayColor}`,
        type: selectedTray.tray_type || material,
        vendor: selectedTray.tray_sub_brands ? "Bambu Lab" : "Generic",
      } : null;
      const sliced = await this.sliceArtifact(version, jobDir, onLine, { filamentProfile, filamentBinding });
      if (configured.configured && !preflightError) {
        try { amsResolution = await this.adapter.resolveAms(sliced.artifact); }
        catch (error) { preflightError = error.message; }
      }
      const amsMatched = amsResolution?.status === "matched" && Array.isArray(amsResolution.ams_slots) && amsResolution.ams_slots.length > 0;
      if (!preflightError && !printer?.connected) preflightError = printer?.error || "打印机连接失败";
      if (!preflightError && !printerModelMatches(printer, "A1 mini")) preflightError = `打印机型号不匹配：任务为 A1 mini，设备自报 ${printer?.model || "unknown"}`;
      if (!preflightError && !printerIdle(printer)) preflightError = `打印机非空闲：${printer?.status || "unknown"}`;
      if (!preflightError && !amsMatched) preflightError = "AMS 材料或颜色不匹配";
      const preparedAmsFingerprint = amsResolution ? amsFingerprint(amsResolution, filaments) : null;
      const nonce = this.randomBytes(16).toString("hex");
      this.current = {
        ...this.current, ...sliced, configured, printer, filaments, filamentProfile,
        filamentBinding, amsResolution, amsMatched, amsFingerprint: preparedAmsFingerprint,
        preflightError, nonceHash: sha256(nonce), approvalNonce: nonce,
        approvalExpiresAt: new Date(this.clock() + approvalTtlMs).toISOString(), approvalUsed: false,
      };
      await this.persist();
      await this.transition("ready_for_approval");
      return publicJob(this.current);
    } catch (error) {
      await this.transition("failed", { error: error.message });
      throw error;
    } finally { this.busy = false; }
  }

  async approve({ artifactSha256, nonce, plateClear }) {
    if (!this.current || this.current.state !== "ready_for_approval") throw new Error("当前任务不在待批准状态");
    if (plateClear !== true) throw new Error("必须确认板面已清空");
    if (this.current.approvalUsed) throw new Error("批准令牌已使用");
    if (this.clock() > Date.parse(this.current.approvalExpiresAt)) throw new Error("批准令牌已过期，请重新准备任务");
    if (artifactSha256 !== this.current.artifactSha256) throw new Error("工件哈希不匹配");
    if (sha256(String(nonce || "")) !== this.current.nonceHash) throw new Error("批准 nonce 不匹配");
    const bytes = await fs.readFile(this.current.artifact);
    if (sha256(bytes) !== this.current.artifactSha256) throw new Error("切片工件已改变，批准失效");
    if (!this.current.configured?.configured) throw new Error(this.current.preflightError || "打印机未配置");

    const [printer, filaments, amsResolution] = await Promise.all([
      this.adapter.status(), this.adapter.filaments(), this.adapter.resolveAms(this.current.artifact),
    ]);
    if (!printerModelMatches(printer, "A1 mini")) throw new Error(`打印机型号不匹配：任务为 A1 mini，设备自报 ${printer?.model || "unknown"}`);
    if (!printerIdle(printer)) throw new Error(`打印机非空闲：${printer?.status || "offline"}`);
    if (amsResolution?.status !== "matched" || !amsResolution.ams_slots?.length) throw new Error("AMS 材料或颜色不匹配");
    const liveFingerprint = amsFingerprint(amsResolution, filaments);
    if (liveFingerprint !== this.current.amsFingerprint) throw new Error("AMS 映射已变化，批准失效，请重新准备任务");

    this.current.approvalUsed = true;
    this.current.approvalNonce = null;
    this.current.approvedAt = nowIso(this.clock);
    this.current.printerAtApproval = printer;
    await this.transition("approved");
    await this.transition("uploading");
    try {
      const startResult = await this.adapter.start(this.current.artifact, amsResolution.ams_slots);
      await this.transition("printing", { startResult, lastTelemetryAt: nowIso(this.clock), lastVisionAt: nowIso(this.clock) });
      this.startMonitor();
      return publicJob(this.current);
    } catch (error) {
      await this.transition("failed", { error: error.message });
      throw error;
    }
  }

  async pause(reason = "用户暂停") {
    if (this.current?.state !== "printing") throw new Error("当前任务不可暂停");
    await this.adapter.pause();
    return this.transition("paused", { pauseReason: reason, pausedAt: nowIso(this.clock) });
  }

  async resume() {
    if (this.current?.state !== "paused") throw new Error("当前任务不可恢复");
    await this.adapter.resume();
    const result = await this.transition("printing", { pauseReason: null, lastVisionAt: nowIso(this.clock) });
    this.startMonitor();
    return result;
  }

  async cancel() {
    if (!this.current || ["completed", "failed", "cancelled"].includes(this.current.state)) throw new Error("当前任务不可取消");
    if (["uploading", "printing", "paused"].includes(this.current.state)) await this.adapter.cancel();
    this.stopMonitor();
    return this.transition("cancelled", { cancelledAt: nowIso(this.clock) });
  }

  async vision({ anomaly, confidence, note = "" }) {
    if (!this.current || !["printing", "paused"].includes(this.current.state)) throw new Error("当前没有可审查的打印任务");
    const high = Boolean(anomaly) && Number(confidence) >= 0.85;
    const failures = high ? (this.current.consecutiveVisionFailures || 0) + 1 : 0;
    this.current = { ...this.current, lastVisionAt: nowIso(this.clock), consecutiveVisionFailures: failures, lastVision: { anomaly: Boolean(anomaly), confidence: Number(confidence), note } };
    await this.persist();
    await this.append("vision", { verdict: this.current.lastVision, failures });
    if (this.current.state === "printing" && failures >= 2) return this.pause("连续两次高置信视觉异常");
    return publicJob(this.current);
  }

  startMonitor() {
    if (this.monitor) return;
    this.monitor = setInterval(() => void this.monitorOnce(), 5_000);
    this.monitor.unref?.();
  }

  stopMonitor() { if (this.monitor) clearInterval(this.monitor); this.monitor = null; }

  async monitorOnce() {
    if (!this.current || !["printing", "paused"].includes(this.current.state)) return this.stopMonitor();
    try {
      const status = await this.adapter.status();
      this.current.telemetry = status;
      this.current.lastTelemetryAt = nowIso(this.clock);
      await this.persist();
      await this.append("telemetry", { status: status.status, progress: status.print?.progress });
      if (this.current.state === "printing") {
        const fault = hardFault(status);
        if (fault) return void await this.pause(fault);
        if (["FINISH", "COMPLETED"].includes(String(status.status).toUpperCase()) && Number(status.print?.progress || 0) >= 99) {
          this.stopMonitor();
          return void await this.transition("completed", { completedAt: nowIso(this.clock) });
        }
        const lastSnapshot = Date.parse(this.current.lastSnapshotAt || 0);
        if (this.clock() - lastSnapshot >= 60_000) {
          const savePath = path.join(this.current.jobDir, `camera-${this.clock()}.jpg`);
          await this.adapter.snapshot(savePath);
          this.current.lastSnapshotAt = nowIso(this.clock);
          this.current.latestSnapshot = savePath;
          await this.persist();
          await this.append("snapshot", { path: path.basename(savePath) });
        }
        if (this.clock() - Date.parse(this.current.lastVisionAt || 0) > 120_000) await this.pause("视觉监控失联超过 120 秒");
      }
    } catch (error) {
      await this.append("monitor-error", { error: error.message });
      if (this.current?.state === "printing" && this.clock() - Date.parse(this.current.lastTelemetryAt || 0) > 20_000) {
        await this.pause("打印机遥测连续失联").catch(() => {});
      }
    }
  }

  get() { return publicJob(this.current); }
}

export { amsFingerprint, approvalTtlMs, eventsFile, fingerprint, hardFault, printerIdle, printerModelMatches, publicJob, runtimeDir, sha256 };
