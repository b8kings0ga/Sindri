import assert from "node:assert/strict";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { approveJob, buildFirmware, MockFixture, prepareRun, runDigitalHil, validateFirmwareFile, verifyFirmwareManifest } from "../lib/core.mjs";

async function fixture() {
  const root = await fsp.mkdtemp(path.join(os.tmpdir(), "sindri-firmware-"));
  const inputDir = path.join(root, "project", ".sindri", "inputs");
  const source = path.join(inputDir, "firmware-src");
  await fsp.mkdir(source, { recursive: true });
  await fsp.mkdir(path.join(root, "assets", "electronics"), { recursive: true });
  await fsp.writeFile(path.join(source, "main.ino"), "void setup(){}\nvoid loop(){}\n");
  await fsp.writeFile(path.join(root, "assets", "electronics", "catalog.json"), JSON.stringify({ components: [{ ref: "espressif.test-board@1.0.0", status: "VERIFIED" }, { ref: "nordic.test-fixture@1.0.0", status: "VERIFIED" }] }));
  const input = path.join(inputDir, "firmware.yaml");
  await fsp.writeFile(input, `schema_version: "1.0"
source_dir: firmware-src
entrypoint: main.ino
board_asset_ref: espressif.test-board@1.0.0
fixture_asset_ref: nordic.test-fixture@1.0.0
toolchain:
  kind: arduino-cli
  version: 1.3.1
  platform: esp32:esp32@3.3.11
  fqbn: esp32:esp32:esp32s3
  network: false
build_options:
  build.flash_size: 16MB
libraries: []
logical_nets:
  - {id: FT_DIN0, dut_pin: GPIO4, fixture_signal: FT_DIN0}
tests:
  - {id: gpio-100, op: gpio.loop}
  - {id: pwm-1khz, op: pwm.measure}
  - {id: adc-functional, op: adc.sample}
  - {id: i2c-fixture, op: i2c.responder}
  - {id: spi-crc, op: spi.exchange}
  - {id: heartbeat-20s, op: heartbeat}
`);
  const runner = async (argv) => {
    if (argv[1] === "version") return { stdout: "arduino-cli Version: 1.3.1", stderr: "" };
    if (argv[1] === "core") return { stdout: JSON.stringify([{ ID: "esp32:esp32", Installed: "3.3.11" }]), stderr: "" };
    const buildDir = argv[argv.indexOf("--build-path") + 1]; await fsp.mkdir(buildDir, { recursive: true });
    for (const [name, bytes] of [["main.ino.merged.bin", "merged"], ["main.ino.bin", "app"], ["main.ino.partitions.bin", "parts"], ["main.ino.elf", "elf"], ["main.ino.map", "map"]]) await fsp.writeFile(path.join(buildDir, name), bytes);
    return { stdout: "compiled offline", stderr: "" };
  };
  return { root, input, runner, out: path.join(root, "out"), runtime: path.join(root, "runtime") };
}
const dut = { vid: "303a", pid: "1001", serial: "DUT-TEST", chip: "ESP32-S3" };
const controller = { vid: "1915", pid: "521f", serial: "FIXTURE-TEST", boardId: "promicro_nrf52840" };

test("validates locked offline input and rejects path escape or unlocked library", async (context) => {
  const value = await fixture(); context.after(() => fsp.rm(value.root, { recursive: true, force: true }));
  const valid = await validateFirmwareFile(value.input, { repoRoot: value.root }); assert.equal(valid.sourceFiles.length, 1);
  await fsp.writeFile(value.input, (await fsp.readFile(value.input, "utf8")).replace("libraries: []", "libraries:\n  - {name: Loose, version: latest}"));
  await assert.rejects(validateFirmwareFile(value.input, { repoRoot: value.root }), /exact version/);
  await fsp.writeFile(value.input, (await fsp.readFile(value.input, "utf8")).replace("libraries:\n  - {name: Loose, version: latest}", "libraries: []").replace("source_dir: firmware-src", "source_dir: ../outside"));
  await assert.rejects(validateFirmwareFile(value.input, { repoRoot: value.root }), /safe relative/);
});

test("build produces deterministic hash-indexed firmware package", async (context) => {
  const value = await fixture(); context.after(() => fsp.rm(value.root, { recursive: true, force: true }));
  const first = await buildFirmware({ inputFile: value.input, outDir: value.out, runner: value.runner, repoRoot: value.root });
  const secondOut = path.join(value.root, "out-2"); const second = await buildFirmware({ inputFile: value.input, outDir: secondOut, runner: value.runner, repoRoot: value.root });
  assert.deepEqual(first.manifest, second.manifest); assert.equal(first.manifest.status, "BUILT_UNFLASHED");
  assert.equal(Object.keys(first.manifest.artifacts).length, 8); await verifyFirmwareManifest(path.join(value.out, "firmware-manifest.json"));
  await fsp.writeFile(path.join(value.out, "firmware.bin"), "tampered");
  await assert.rejects(verifyFirmwareManifest(path.join(value.out, "firmware-manifest.json")), /integrity changed/);
});

test("approval binds firmware, devices, nonce and expiration before mock HIL", async (context) => {
  const value = await fixture(); context.after(() => fsp.rm(value.root, { recursive: true, force: true }));
  await buildFirmware({ inputFile: value.input, outDir: value.out, runner: value.runner, repoRoot: value.root });
  const prepared = await prepareRun({ manifestFile: path.join(value.out, "firmware-manifest.json"), dut, fixture: controller, runtimeDir: value.runtime, now: () => 1000, ttlMs: 1000 });
  await assert.rejects(approveJob({ runtimeDir: value.runtime, jobId: prepared.job.id, nonce: "wrong", dut, fixture: controller, now: () => 1500, execute: async () => ({ passed: true }) }), /nonce/);
  await assert.rejects(approveJob({ runtimeDir: value.runtime, jobId: prepared.job.id, nonce: prepared.nonce, dut: { ...dut, serial: "OTHER" }, fixture: controller, now: () => 1500, execute: async () => ({ passed: true }) }), /identity/);
  await assert.rejects(approveJob({ runtimeDir: value.runtime, jobId: prepared.job.id, nonce: prepared.nonce, dut, fixture: controller, now: () => 2001, execute: async () => ({ passed: true }) }), /expired/);
  const valid = await prepareRun({ manifestFile: path.join(value.out, "firmware-manifest.json"), dut, fixture: controller, runtimeDir: value.runtime, now: () => 3000 });
  const contract = JSON.parse(await fsp.readFile(path.join(value.out, "test-contract.json"), "utf8"));
  const completed = await approveJob({ runtimeDir: value.runtime, jobId: valid.job.id, nonce: valid.nonce, dut, fixture: controller, now: () => 3500, execute: async () => runDigitalHil(new MockFixture(), contract) });
  assert.equal(completed.state, "PASSED"); assert.equal(completed.result.results.length, 6);
});

test("mock protocol rejects out-of-order and disconnected responses and retains partial failures", async () => {
  const contract = { tests: [{ id: "gpio", op: "gpio.loop" }] };
  await assert.rejects(runDigitalHil(new MockFixture({ fault: "out-of-order" }), contract), /binding failed/);
  await assert.rejects(runDigitalHil(new MockFixture({ fault: "disconnect" }), contract), /disconnected/);
  await assert.rejects(runDigitalHil(new MockFixture({ fault: "timeout" }), contract), /timeout/);
  await assert.rejects(runDigitalHil(new MockFixture({ fault: "duplicate" }), contract), /duplicate/);
  const partial = await runDigitalHil(new MockFixture({ fault: "partial" }), contract); assert.equal(partial.passed, false); assert.equal(partial.results[0].passed, false);
});
