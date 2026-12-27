#!/usr/bin/env node
import fsp from "node:fs/promises";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { approveJob, buildFirmware, deviceFingerprint, digest, loadJob, MockFixture, prepareRun, runDigitalHil, stableJson, validateFirmwareFile, verifyFirmwareManifest } from "./lib/core.mjs";

function args(values) { const parsed = { _: [] }; for (let i = 0; i < values.length; i += 1) { const value = values[i]; if (!value.startsWith("--")) parsed._.push(value); else { const key = value.slice(2); const next = values[i + 1]; parsed[key] = next && !next.startsWith("--") ? values[++i] : true; } } return parsed; }
function required(options, name) { if (typeof options[name] !== "string") throw new Error(`--${name} is required`); return options[name]; }
function identity(options, prefix) { return { vid: required(options, `${prefix}-vid`), pid: required(options, `${prefix}-pid`), serial: options[`${prefix}-serial`] || "", boardId: options[`${prefix}-board-id`] || "", chip: options[`${prefix}-chip`] || "" }; }
const command = process.argv[2], options = args(process.argv.slice(3));
const runtimeDir = path.resolve(options.runtime || "runtime/firmware-jobs");

async function main() {
  if (command === "validate") { const value = await validateFirmwareFile(options.input || options._[0] || required(options, "input")); console.log(stableJson({ status: "VALID", boardAssetRef: value.input.board_asset_ref, sourceFiles: value.sourceFiles.length })); return; }
  if (command === "build") { const result = await buildFirmware({ inputFile: options.input || options._[0] || required(options, "input"), outDir: required(options, "out") }); console.log(stableJson(result.manifest)); return; }
  if (command === "device-status") {
    const raw = execFileSync(options.cli || "arduino-cli", ["board", "list", "--format", "json"], { encoding: "utf8", timeout: 20_000 });
    const role = options.role === "fixture" ? "fixture" : "dut";
    const normalize = (value) => String(value || "").toLowerCase().replace(/^0x/, "");
    const devices = (JSON.parse(raw).detected_ports ?? []).map((item) => {
      const properties = item.port?.properties ?? {}; const vid = normalize(properties.vid), pid = normalize(properties.pid), serial = properties.serialNumber ?? "";
      const device = { role, address: item.port?.address, protocol: item.port?.protocol, vid, pid, serial, boards: (item.matching_boards ?? []).map((board) => ({ name: board.name, fqbn: board.fqbn })) };
      return { ...device, fingerprint: vid && pid && serial ? deviceFingerprint(device) : null };
    }).filter((item) => item.vid && item.pid && (!options.vid || item.vid === normalize(options.vid)) && (!options.pid || item.pid === normalize(options.pid)) && (!options.serial || item.serial === options.serial));
    console.log(stableJson({ status: "OBSERVED_NO_RESET", identitySource: "USB VID/PID/serial", dynamicPortsAreTransportOnly: true, devices })); return;
  }
  if (command === "run-prepare" || command === "restore-prepare") { const restoring = command.startsWith("restore"); let backup = null; if (restoring) { const backupPath = path.resolve(required(options, "backup")); const bytes = await fsp.readFile(backupPath); const sha256 = digest(bytes); if (sha256 !== required(options, "backup-sha256")) throw new Error("full-flash backup SHA-256 does not match"); backup = { path: backupPath, sha256 }; } const result = await prepareRun({ manifestFile: required(options, "manifest"), dut: identity(options, "dut"), fixture: identity(options, "fixture"), runtimeDir, mode: restoring ? "restore" : "run", backup }); console.log(stableJson({ jobId: result.job.id, state: result.job.state, expiresAt: result.job.expiresAt, nonce: result.nonce, binding: { firmwareSha256: result.job.firmwareSha256, testContractSha256: result.job.testContractSha256, deviceFingerprint: result.job.deviceFingerprint, fixtureFingerprint: result.job.fixtureFingerprint, backupSha256: result.job.backup?.sha256 ?? null } })); return; }
  if (command === "run-status") { console.log(stableJson(await loadJob(runtimeDir, required(options, "job")))); return; }
  if (command === "run-approve") {
    if (options.adapter !== "mock") throw new Error("real physical adapter remains locked until exact DUT and fixture board Assets are confirmed; use --adapter mock for software HIL");
    const job = await approveJob({ runtimeDir, jobId: required(options, "job"), nonce: required(options, "nonce"), dut: identity(options, "dut"), fixture: identity(options, "fixture"), execute: async (bound) => { const { manifest, base } = await verifyFirmwareManifest(bound.manifestFile); const contract = JSON.parse(await fsp.readFile(path.join(base, manifest.artifacts.testContract.path), "utf8")); return runDigitalHil(new MockFixture(), contract); } }); console.log(stableJson(job)); return;
  }
  if (command === "restore-approve") throw new Error("restore is locked until a real run has produced a hash-verified full-flash backup");
  throw new Error(`unknown firmware command: ${command || "(missing)"}`);
}
main().catch((error) => { console.error(`firmware: ${error.message}`); process.exitCode = 1; });
