import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import os from "node:os";
import { PrintPipeline, assertTransition, materialAllowed, publicJob, sha256 } from "../server/print-core.mjs";

const version = {
  id: "v999_test",
  printValidation: {
    valid: true,
    artifactIntegrity: true,
    partLabelGate: true,
    layout_mm: [10, 10, 1],
    safe_area_mm: [170, 170],
    support_strategy: "none",
    slice_validation: { valid: true, material: "Generic PLA" },
  },
};

function fixtures(overrides = {}) {
  let now = Date.parse("2026-07-16T08:00:00Z");
  const filaments = { trays: [{ slot: 0, tray_type: "PLA", tray_color: "FFFFFF", loaded: true }] };
  const ams = { status: "matched", ams_slots: [0], matches: [{ slot: 0, tray_info_idx: "SINDRI_PLA" }], missing: [] };
  const calls = [];
  const adapter = {
    configurationStatus: async () => ({ configured: true }),
    status: async () => ({ connected: true, status: "IDLE", model: "A1 mini", print: { progress: 0 } }),
    filaments: async () => filaments,
    resolveAms: async () => ams,
    start: async (...args) => { calls.push(["start", ...args]); return "started"; },
    pause: async () => calls.push(["pause"]),
    resume: async () => calls.push(["resume"]),
    cancel: async () => calls.push(["cancel"]),
    snapshot: async () => ({}),
    ...overrides,
  };
  const sliceArtifact = async (_version, jobDir) => {
    const artifact = path.join(jobDir, "plate.gcode.3mf");
    const bytes = Buffer.from("immutable sliced artifact");
    await fs.writeFile(artifact, bytes);
    return { artifact, artifactSha256: sha256(bytes), estimates: { timeSeconds: 300, filamentG: 2, modelFilamentG: 1.5, supportFilamentG: 0.5 }, slicer: "test", sourceVersion: version.id };
  };
  const storageDir = path.join(os.tmpdir(), `sindri-print-test-${process.pid}-${Date.now()}-${Math.random().toString(16).slice(2)}`);
  const pipeline = new PrintPipeline({ adapter, sliceArtifact, storageDir, clock: () => now, randomBytes: (size) => Buffer.alloc(size, 7) });
  return { pipeline, calls, storageDir, advance: (ms) => { now += ms; } };
}

test("material whitelist blocks unsafe AMS Lite materials", () => {
  assert.equal(materialAllowed("Generic PLA").allowed, true);
  assert.equal(materialAllowed("PETG HF").allowed, true);
  assert.equal(materialAllowed("TPU for AMS").allowed, true);
  assert.equal(materialAllowed("Generic TPU").allowed, false);
  assert.equal(materialAllowed("TPE").allowed, false);
  assert.equal(materialAllowed("PLA-CF").allowed, false);
  assert.equal(materialAllowed("PVA").allowed, false);
});

test("state machine rejects skipped safety states", () => {
  assert.doesNotThrow(() => assertTransition("ready_for_approval", "approved"));
  assert.throws(() => assertTransition("ready_for_approval", "printing"), /非法打印状态迁移/);
});

test("approval is bound to plate-clear, nonce, hash, printer and AMS snapshot", async (t) => {
  const { pipeline, calls, storageDir } = fixtures();
  const job = await pipeline.prepare(version);
  t.after(() => fs.rm(storageDir, { recursive: true, force: true }));
  await assert.rejects(() => pipeline.approve({ artifactSha256: job.artifactSha256, nonce: job.approvalNonce, plateClear: false }), /板面已清空/);
  await assert.rejects(() => pipeline.approve({ artifactSha256: "wrong", nonce: job.approvalNonce, plateClear: true }), /哈希不匹配/);
  const approved = await pipeline.approve({ artifactSha256: job.artifactSha256, nonce: job.approvalNonce, plateClear: true });
  assert.equal(approved.state, "printing");
  assert.equal(approved.approvalUsed, true);
  assert.equal(calls.filter(([name]) => name === "start").length, 1);
  await assert.rejects(() => pipeline.approve({ artifactSha256: job.artifactSha256, nonce: job.approvalNonce, plateClear: true }), /待批准状态/);
  pipeline.stopMonitor();
});

test("expired approval never calls the printer", async (t) => {
  const { pipeline, calls, advance, storageDir } = fixtures();
  const job = await pipeline.prepare(version);
  t.after(() => fs.rm(storageDir, { recursive: true, force: true }));
  advance(10 * 60 * 1000 + 1);
  await assert.rejects(() => pipeline.approve({ artifactSha256: job.artifactSha256, nonce: job.approvalNonce, plateClear: true }), /已过期/);
  assert.equal(calls.length, 0);
});

test("read-only prepare records authentication and AMS preflight failures", async (t) => {
  const { pipeline, storageDir } = fixtures({
    status: async () => ({ connected: false, status: "error", error: "Not authorized" }),
    resolveAms: async () => ({ status: "missing", ams_slots: [], matches: [], missing: [{ reason: "no_loaded_match" }] }),
  });
  const job = await pipeline.prepare(version);
  t.after(() => fs.rm(storageDir, { recursive: true, force: true }));
  assert.equal(job.state, "ready_for_approval");
  assert.equal(job.amsMatched, false);
  assert.match(job.preflightError, /Not authorized/);
});

test("changed AMS mapping invalidates approval", async (t) => {
  let changed = false;
  const { pipeline, calls, storageDir } = fixtures({
    resolveAms: async () => changed
      ? { status: "matched", ams_slots: [1], matches: [{ slot: 1, tray_info_idx: "SINDRI_PLA" }] }
      : { status: "matched", ams_slots: [0], matches: [{ slot: 0, tray_info_idx: "SINDRI_PLA" }] },
  });
  const job = await pipeline.prepare(version);
  t.after(() => fs.rm(storageDir, { recursive: true, force: true }));
  changed = true;
  await assert.rejects(() => pipeline.approve({ artifactSha256: job.artifactSha256, nonce: job.approvalNonce, plateClear: true }), /AMS 映射已变化/);
  assert.equal(calls.length, 0);
});

test("busy printer and mutated artifact both block every start command", async (t) => {
  const busy = fixtures({ status: async () => ({ connected: true, status: "RUNNING", model: "A1 mini" }) });
  const busyJob = await busy.pipeline.prepare(version);
  t.after(() => fs.rm(busy.storageDir, { recursive: true, force: true }));
  await assert.rejects(() => busy.pipeline.approve({ artifactSha256: busyJob.artifactSha256, nonce: busyJob.approvalNonce, plateClear: true }), /打印机非空闲/);
  assert.equal(busy.calls.length, 0);

  const changed = fixtures();
  const changedJob = await changed.pipeline.prepare(version);
  t.after(() => fs.rm(changed.storageDir, { recursive: true, force: true }));
  await fs.appendFile(changed.pipeline.current.artifact, "changed");
  await assert.rejects(() => changed.pipeline.approve({ artifactSha256: changedJob.artifactSha256, nonce: changedJob.approvalNonce, plateClear: true }), /工件已改变/);
  assert.equal(changed.calls.length, 0);
});

test("live printer model mismatch blocks approval", async (t) => {
  const { pipeline, calls, storageDir } = fixtures({ status: async () => ({ connected: true, status: "IDLE", model: "A1" }) });
  const job = await pipeline.prepare(version);
  t.after(() => fs.rm(storageDir, { recursive: true, force: true }));
  assert.match(job.preflightError, /型号不匹配/);
  await assert.rejects(() => pipeline.approve({ artifactSha256: job.artifactSha256, nonce: job.approvalNonce, plateClear: true }), /型号不匹配/);
  assert.equal(calls.length, 0);
});

test("upload/start failure is archived as failed", async (t) => {
  const { pipeline, storageDir } = fixtures({ start: async () => { throw new Error("FTPS upload failed"); } });
  const job = await pipeline.prepare(version);
  t.after(() => fs.rm(storageDir, { recursive: true, force: true }));
  await assert.rejects(() => pipeline.approve({ artifactSha256: job.artifactSha256, nonce: job.approvalNonce, plateClear: true }), /FTPS upload failed/);
  assert.equal(pipeline.get().state, "failed");
});

test("pause, resume and cancel use controlled state transitions", async (t) => {
  const { pipeline, calls, storageDir } = fixtures();
  const job = await pipeline.prepare(version);
  t.after(() => fs.rm(storageDir, { recursive: true, force: true }));
  await pipeline.approve({ artifactSha256: job.artifactSha256, nonce: job.approvalNonce, plateClear: true });
  await pipeline.pause();
  assert.equal(pipeline.get().state, "paused");
  await pipeline.resume();
  assert.equal(pipeline.get().state, "printing");
  await pipeline.cancel();
  assert.equal(pipeline.get().state, "cancelled");
  assert.deepEqual(calls.map(([name]) => name), ["start", "pause", "resume", "cancel"]);
});

test("two high-confidence visual failures pause a running print", async (t) => {
  const { pipeline, calls, storageDir } = fixtures();
  const job = await pipeline.prepare(version);
  t.after(() => fs.rm(storageDir, { recursive: true, force: true }));
  await pipeline.approve({ artifactSha256: job.artifactSha256, nonce: job.approvalNonce, plateClear: true });
  await pipeline.vision({ anomaly: true, confidence: 0.91 });
  assert.equal(pipeline.get().state, "printing");
  await pipeline.vision({ anomaly: true, confidence: 0.92 });
  assert.equal(pipeline.get().state, "paused");
  assert.equal(calls.filter(([name]) => name === "pause").length, 1);
  pipeline.stopMonitor();
});

test("public job receipt removes filesystem and raw printer identifiers", () => {
  const result = publicJob({
    id: "print-test",
    jobDir: "/secret/job",
    artifact: "/secret/job/plate.gcode.3mf",
    filamentProfile: "/private/profile.json",
    nonceHash: "secret-hash",
    printer: { connected: true, status: "IDLE", model: "A1 mini", serial: "secret-serial", raw: { tag_uid: "secret-rfid" } },
  });
  assert.equal(result.jobDir, undefined);
  assert.equal(result.artifact, undefined);
  assert.equal(result.filamentProfile, undefined);
  assert.equal(result.nonceHash, undefined);
  assert.equal(result.printer.serial, undefined);
  assert.equal(result.printer.raw, undefined);
});
