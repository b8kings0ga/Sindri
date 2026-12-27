import crypto from "node:crypto";
import fsp from "node:fs/promises";
import path from "node:path";
import { spawn } from "node:child_process";
import { parse as parseYaml } from "yaml";

const ASSET_REF = /^[a-z0-9]+(?:[.-][a-z0-9]+)*@\d+\.\d+\.\d+$/;
const SHA256 = /^[a-f0-9]{64}$/;
const FORBIDDEN_KEYS = new Set(["hook", "hooks", "prebuild", "postbuild", "script", "shell", "url"]);
export const FIXTURE_PROTOCOL = "sindri-fixture/1";

export function stable(value) {
  if (Array.isArray(value)) return value.map(stable);
  if (value && typeof value === "object") return Object.fromEntries(Object.keys(value).sort().map((key) => [key, stable(value[key])]));
  return value;
}
export function stableJson(value) { return `${JSON.stringify(stable(value), null, 2)}\n`; }
export function digest(bytes) { return crypto.createHash("sha256").update(bytes).digest("hex"); }
export function safeRelative(value) {
  return typeof value === "string" && value.length > 0 && !path.isAbsolute(value) && !value.split(/[\\/]/).includes("..");
}
function assertNoForbiddenKeys(value, trail = []) {
  if (Array.isArray(value)) return value.forEach((item, index) => assertNoForbiddenKeys(item, [...trail, index]));
  if (!value || typeof value !== "object") return;
  for (const [key, child] of Object.entries(value)) {
    if (FORBIDDEN_KEYS.has(key.toLowerCase())) throw new Error(`firmware input forbids ${[...trail, key].join(".")}`);
    assertNoForbiddenKeys(child, [...trail, key]);
  }
}
async function readJson(file) { return JSON.parse(await fsp.readFile(file, "utf8")); }
async function atomicWrite(file, bytes) {
  await fsp.mkdir(path.dirname(file), { recursive: true });
  const temporary = `${file}.${process.pid}.${crypto.randomUUID()}.tmp`;
  try { await fsp.writeFile(temporary, bytes, { flag: "wx" }); await fsp.rename(temporary, file); }
  finally { await fsp.rm(temporary, { force: true }).catch(() => {}); }
}
async function filesRecursively(root) {
  const output = [];
  async function walk(directory) {
    for (const entry of (await fsp.readdir(directory, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name))) {
      const file = path.join(directory, entry.name);
      if (entry.isSymbolicLink()) throw new Error(`firmware source may not contain symlinks: ${path.relative(root, file)}`);
      if (entry.isDirectory()) await walk(file);
      else if (entry.isFile()) output.push(file);
    }
  }
  await walk(root);
  return output;
}

export async function validateFirmwareFile(inputFile, { repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), "../../..") } = {}) {
  const absoluteInput = path.resolve(inputFile);
  const input = parseYaml(await fsp.readFile(absoluteInput, "utf8"));
  if (!input || input.schema_version !== "1.0") throw new Error('firmware schema_version must be "1.0"');
  assertNoForbiddenKeys(input);
  if (!safeRelative(input.source_dir) || !safeRelative(input.entrypoint)) throw new Error("source_dir and entrypoint must be safe relative paths");
  const sourceRoot = path.resolve(path.dirname(absoluteInput), input.source_dir);
  const inputRoot = path.dirname(absoluteInput);
  if (!sourceRoot.startsWith(`${inputRoot}${path.sep}`)) throw new Error("source_dir escapes firmware input directory");
  const sourceStat = await fsp.stat(sourceRoot).catch(() => null);
  if (!sourceStat?.isDirectory()) throw new Error("source_dir does not exist");
  const entrypoint = path.resolve(sourceRoot, input.entrypoint);
  if (!entrypoint.startsWith(`${sourceRoot}${path.sep}`) || !(await fsp.stat(entrypoint).catch(() => null))?.isFile()) throw new Error("entrypoint is missing or escapes source_dir");
  if (!ASSET_REF.test(input.board_asset_ref || "")) throw new Error("board_asset_ref must lock assetId@revision");
  if (!ASSET_REF.test(input.fixture_asset_ref || "")) throw new Error("fixture_asset_ref must lock the exact controller assetId@revision");
  if (input.toolchain?.kind !== "arduino-cli" || !/^\d+\.\d+\.\d+$/.test(input.toolchain?.version || "")) throw new Error("Arduino CLI version must be exact");
  if (input.toolchain?.platform !== "esp32:esp32@3.3.11") throw new Error("first firmware adapter requires esp32:esp32@3.3.11");
  if (!/^esp32:esp32:[a-zA-Z0-9_-]+$/.test(input.toolchain?.fqbn || "")) throw new Error("toolchain.fqbn is invalid");
  if (input.toolchain.network !== false) throw new Error("firmware builds must set toolchain.network: false");
  if (input.flash?.size_bytes != null && (!Number.isSafeInteger(input.flash.size_bytes) || input.flash.size_bytes <= 0)) throw new Error("flash.size_bytes must be a positive integer");
  for (const library of input.libraries ?? []) {
    if (!library?.name || !/^\d+\.\d+\.\d+$/.test(library.version || "") || !SHA256.test(library.sha256 || "")) throw new Error("every library must lock name, exact version and SHA-256");
  }
  if (!Array.isArray(input.logical_nets) || !input.logical_nets.length) throw new Error("logical_nets must be non-empty");
  if (!Array.isArray(input.tests) || !input.tests.length) throw new Error("tests must be non-empty");
  const catalog = await readJson(path.join(repoRoot, "assets/electronics/catalog.json"));
  const board = (catalog.components ?? []).find((item) => item.ref === input.board_asset_ref);
  if (!board) throw new Error(`MISSING_ASSET: ${input.board_asset_ref}`);
  const fixtureBoard = (catalog.components ?? []).find((item) => item.ref === input.fixture_asset_ref);
  if (!fixtureBoard) throw new Error(`MISSING_ASSET: ${input.fixture_asset_ref}`);
  const sourceFiles = [];
  for (const file of await filesRecursively(sourceRoot)) {
    const bytes = await fsp.readFile(file);
    sourceFiles.push({ path: path.relative(sourceRoot, file).split(path.sep).join("/"), bytes: bytes.length, sha256: digest(bytes) });
  }
  return { input, inputFile: absoluteInput, sourceRoot, entrypoint, board, fixtureBoard, sourceFiles };
}

export function runProcess(argv, { cwd, env = process.env } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(argv[0], argv.slice(1), { cwd, env, stdio: ["ignore", "pipe", "pipe"] });
    let stdout = "", stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; }); child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.on("error", reject);
    child.on("close", (code) => code === 0 ? resolve({ code, stdout, stderr }) : reject(new Error(`${argv[0]} exited ${code}: ${(stderr || stdout).trim()}`)));
  });
}

const OUTPUTS = {
  merged: ["firmware.merged.bin", /\.merged\.bin$/],
  application: ["firmware.bin", /(?<!merged|bootloader|partitions)\.bin$/],
  partitions: ["partitions.bin", /partitions\.bin$/],
  elf: ["firmware.elf", /\.elf$/],
  map: ["firmware.map", /\.map$/],
};
async function locateOutputs(buildDir) {
  const files = await filesRecursively(buildDir);
  const selected = {};
  for (const [key, [, pattern]] of Object.entries(OUTPUTS)) selected[key] = files.find((file) => pattern.test(path.basename(file)));
  for (const [key, file] of Object.entries(selected)) if (!file) throw new Error(`Arduino build did not produce ${key}`);
  return selected;
}
async function recordFile(file, base) { const bytes = await fsp.readFile(file); return { path: path.relative(base, file).split(path.sep).join("/"), bytes: bytes.length, sha256: digest(bytes) }; }

export async function buildFirmware({ inputFile, outDir, runner = runProcess, cli = "arduino-cli", repoRoot } = {}) {
  const validated = await validateFirmwareFile(inputFile, { repoRoot });
  const output = path.resolve(outDir);
  const temporary = `${output}.build-${process.pid}-${crypto.randomUUID()}`;
  await fsp.rm(temporary, { recursive: true, force: true }); await fsp.mkdir(temporary, { recursive: true });
  try {
    const version = await runner([cli, "version"], { cwd: temporary });
    if (!`${version.stdout}\n${version.stderr}`.includes(validated.input.toolchain.version)) throw new Error(`Arduino CLI version does not match ${validated.input.toolchain.version}`);
    const installed = await runner([cli, "core", "list", "--format", "json"], { cwd: temporary });
    const coreDocument = JSON.parse(installed.stdout || "[]");
    const cores = Array.isArray(coreDocument) ? coreDocument : (coreDocument.platforms ?? []);
    const platform = validated.input.toolchain.platform.split("@");
    if (!cores.some((item) => (item.ID === platform[0] && item.Installed === platform[1]) || (item.id === platform[0] && (item.installed_version === platform[1] || item.releases?.[platform[1]]?.installed === true)))) throw new Error(`required offline platform ${validated.input.toolchain.platform} is not installed`);
    const buildDir = path.join(temporary, "arduino-build");
    const properties = Object.entries(validated.input.build_options ?? {}).sort().flatMap(([name, value]) => ["--build-property", `${name}=${value}`]);
    const boardOptions = Object.entries(validated.input.board_options ?? {}).sort().flatMap(([name, value]) => ["--board-options", `${name}=${value}`]);
    await runner([cli, "compile", "--fqbn", validated.input.toolchain.fqbn, "--build-path", buildDir, ...boardOptions, ...properties, validated.sourceRoot], { cwd: temporary });
    const built = await locateOutputs(buildDir);
    await fsp.mkdir(output, { recursive: true });
    const copied = {};
    for (const [key, source] of Object.entries(built)) { const destination = path.join(output, OUTPUTS[key][0]); await fsp.copyFile(source, destination); copied[key] = destination; }
    const sourceLock = { schemaVersion: 1, entrypoint: validated.input.entrypoint, sourceFiles: validated.sourceFiles, aggregateSha256: digest(Buffer.from(stableJson(validated.sourceFiles))) };
    const testContract = { schemaVersion: 1, protocol: FIXTURE_PROTOCOL, logicalNets: validated.input.logical_nets, tests: validated.input.tests };
    const report = { schemaVersion: 1, status: "BUILT_UNFLASHED", adapter: "arduino-esp32", toolchain: validated.input.toolchain, boardAssetRef: validated.input.board_asset_ref, fixtureAssetRef: validated.input.fixture_asset_ref, fqbn: validated.input.toolchain.fqbn, offline: true };
    await atomicWrite(path.join(output, "source-lock.json"), stableJson(sourceLock));
    await atomicWrite(path.join(output, "test-contract.json"), stableJson(testContract));
    await atomicWrite(path.join(output, "build-report.json"), stableJson(report));
    const artifacts = {};
    for (const [key, filename] of [["mergedBin", "firmware.merged.bin"], ["applicationBin", "firmware.bin"], ["partitionsBin", "partitions.bin"], ["elf", "firmware.elf"], ["map", "firmware.map"], ["sourceLock", "source-lock.json"], ["testContract", "test-contract.json"], ["buildReport", "build-report.json"]]) artifacts[key] = await recordFile(path.join(output, filename), output);
    const manifest = { schemaVersion: 1, status: "BUILT_UNFLASHED", boardAssetRef: validated.input.board_asset_ref, boardAssetStatus: validated.board.status, fixtureAssetRef: validated.input.fixture_asset_ref, fixtureAssetStatus: validated.fixtureBoard.status, platform: validated.input.toolchain.platform, fqbn: validated.input.toolchain.fqbn, sourceAggregateSha256: sourceLock.aggregateSha256, firmwareSha256: artifacts.mergedBin.sha256, testContractSha256: artifacts.testContract.sha256, flashSizeBytes: validated.input.flash?.size_bytes ?? null, artifacts };
    await atomicWrite(path.join(output, "firmware-manifest.json"), stableJson(manifest));
    return { manifest, output };
  } finally { await fsp.rm(temporary, { recursive: true, force: true }); }
}

export async function verifyFirmwareManifest(manifestFile) {
  const file = path.resolve(manifestFile), base = path.dirname(file), manifest = await readJson(file);
  if (manifest.schemaVersion !== 1 || !SHA256.test(manifest.firmwareSha256 || "")) throw new Error("firmware manifest is incompatible");
  for (const [name, record] of Object.entries(manifest.artifacts ?? {})) {
    if (!safeRelative(record.path)) throw new Error(`artifact ${name} path is unsafe`);
    const child = path.resolve(base, record.path); if (!child.startsWith(`${base}${path.sep}`)) throw new Error(`artifact ${name} escapes package`);
    const bytes = await fsp.readFile(child).catch(() => null); if (!bytes) throw new Error(`artifact ${name} is missing`);
    if (bytes.length !== record.bytes || digest(bytes) !== record.sha256) throw new Error(`artifact ${name} integrity changed`);
  }
  if (manifest.artifacts.mergedBin.sha256 !== manifest.firmwareSha256 || manifest.artifacts.testContract.sha256 !== manifest.testContractSha256) throw new Error("firmware manifest binding changed");
  return { manifest, file, base };
}

export function deviceFingerprint(device) {
  const stableIdentity = { role: device.role, vid: String(device.vid || "").toLowerCase(), pid: String(device.pid || "").toLowerCase(), serial: device.serial || "", boardId: device.boardId || "", chip: device.chip || "" };
  if (!stableIdentity.vid || !stableIdentity.pid || !(stableIdentity.serial || stableIdentity.boardId)) throw new Error("device identity requires VID/PID and serial or UF2 Board-ID");
  return digest(Buffer.from(stableJson(stableIdentity)));
}

export async function prepareRun({ manifestFile, dut, fixture, runtimeDir, now = Date.now, ttlMs = 10 * 60_000, mode = "run", backup = null }) {
  const { manifest } = await verifyFirmwareManifest(manifestFile);
  if (mode === "restore" && (!backup?.path || !SHA256.test(backup.sha256 || ""))) throw new Error("restore preparation requires a hash-verified full-flash backup");
  const nonce = crypto.randomBytes(24).toString("base64url"); const jobId = crypto.randomUUID();
  const job = { schemaVersion: 1, id: jobId, mode, state: mode === "restore" ? "RESTORE_AWAITING_PHYSICAL_APPROVAL" : "AWAITING_PHYSICAL_APPROVAL", createdAt: new Date(now()).toISOString(), expiresAt: new Date(now() + ttlMs).toISOString(), manifestFile: path.resolve(manifestFile), firmwareSha256: manifest.firmwareSha256, testContractSha256: manifest.testContractSha256, deviceFingerprint: deviceFingerprint({ ...dut, role: "dut" }), fixtureFingerprint: deviceFingerprint({ ...fixture, role: "fixture" }), nonceSha256: digest(Buffer.from(nonce)), ...(backup ? { backup: { path: path.resolve(backup.path), sha256: backup.sha256 } } : {}), history: [] };
  const directory = path.resolve(runtimeDir); await atomicWrite(path.join(directory, `${jobId}.json`), stableJson(job));
  return { job, nonce };
}
export async function loadJob(runtimeDir, jobId) { if (!/^[a-f0-9-]{36}$/.test(jobId || "")) throw new Error("invalid job id"); return readJson(path.join(path.resolve(runtimeDir), `${jobId}.json`)); }
export async function approveJob({ runtimeDir, jobId, nonce, dut, fixture, now = Date.now, execute }) {
  const file = path.join(path.resolve(runtimeDir), `${jobId}.json`), job = await loadJob(runtimeDir, jobId);
  if (!job.state.endsWith("AWAITING_PHYSICAL_APPROVAL")) throw new Error("job is not awaiting approval");
  if (Date.parse(job.expiresAt) <= now()) throw new Error("approval nonce expired");
  if (digest(Buffer.from(nonce || "")) !== job.nonceSha256) throw new Error("approval nonce does not match");
  if (deviceFingerprint({ ...dut, role: "dut" }) !== job.deviceFingerprint || deviceFingerprint({ ...fixture, role: "fixture" }) !== job.fixtureFingerprint) throw new Error("connected device identity does not match approval");
  await verifyFirmwareManifest(job.manifestFile);
  job.state = "PHYSICAL_RUNNING"; job.approvedAt = new Date(now()).toISOString(); await atomicWrite(file, stableJson(job));
  try { const result = await execute(job); job.state = result?.passed ? "PASSED" : "FAILED"; job.result = result ?? null; }
  catch (error) { job.state = "FAILED"; job.error = error.message; }
  job.finishedAt = new Date(now()).toISOString(); await atomicWrite(file, stableJson(job)); return job;
}

export class MockFixture {
  constructor({ fault = null } = {}) { this.fault = fault; this.sequence = 0; }
  async request(message) {
    this.sequence += 1;
    if (this.fault === "disconnect") throw new Error("fixture disconnected");
    if (this.fault === "timeout") throw new Error("fixture response timeout");
    const response = { protocol: FIXTURE_PROTOCOL, id: message.id, seq: this.fault === "out-of-order" ? this.sequence + 1 : this.sequence, ok: true };
    if (this.fault === "duplicate") response.duplicate = true;
    if (message.op === "hello") return { ...response, fixture: "mock", version: "1.0.0" };
    if (message.op === "capabilities") return { ...response, capabilities: ["gpio.read", "gpio.write", "pwm.measure", "adc.sample", "i2c.responder", "spi.exchange", "heartbeat"] };
    if (message.op === "gpio.loop") return { ...response, cycles: 100, errors: this.fault === "partial" ? 1 : 0 };
    if (message.op === "pwm.measure") return { ...response, frequencyHz: 1000, dutyPercent: 50 };
    if (message.op === "adc.sample") return { ...response, relativeErrorPercent: 4.2, calibration: false };
    if (message.op === "i2c.responder") return { ...response, fixtureId: "SINDRI-FT-01", speedsKHz: [100, 400] };
    if (message.op === "spi.exchange") return { ...response, blocks: 100, crcErrors: 0, mode: 0, clockHz: 1_000_000 };
    if (message.op === "heartbeat") return { ...response, seconds: 20, resets: 0, heapTrend: "stable" };
    throw new Error(`unsupported fixture operation ${message.op}`);
  }
}

export async function runDigitalHil(fixture, contract) {
  let id = 0; const call = async (op, args = {}) => { const request = { protocol: FIXTURE_PROTOCOL, id: `req-${++id}`, op, ...args }; const response = await fixture.request(request); if (response.duplicate === true) throw new Error(`fixture duplicate response for ${op}`); if (response.protocol !== FIXTURE_PROTOCOL || response.id !== request.id || response.seq !== id || response.ok !== true) throw new Error(`fixture response binding failed for ${op}`); return response; };
  await call("hello"); await call("capabilities");
  const results = [];
  for (const test of contract.tests) {
    const response = await call(test.op, test.parameters ?? {}); let passed = true;
    if (test.op === "gpio.loop") passed = response.cycles >= 100 && response.errors === 0;
    if (test.op === "pwm.measure") passed = Math.abs(response.frequencyHz - 1000) <= 20 && Math.abs(response.dutyPercent - 50) <= 1;
    if (test.op === "adc.sample") passed = response.relativeErrorPercent <= 10 && response.calibration === false;
    if (test.op === "i2c.responder") passed = [100, 400].every((speed) => response.speedsKHz.includes(speed)) && response.fixtureId === "SINDRI-FT-01";
    if (test.op === "spi.exchange") passed = response.blocks >= 100 && response.crcErrors === 0 && response.mode === 0 && response.clockHz === 1_000_000;
    if (test.op === "heartbeat") passed = response.seconds >= 20 && response.resets === 0 && response.heapTrend === "stable";
    results.push({ id: test.id, op: test.op, passed, evidence: response });
  }
  return { passed: results.every((item) => item.passed), protocol: FIXTURE_PROTOCOL, results };
}
