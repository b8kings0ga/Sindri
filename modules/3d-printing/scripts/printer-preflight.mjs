import fs from "node:fs/promises";
import path from "node:path";
import { bambuAdapter, printerConfigurationStatus } from "../server/bambu-mcp-client.mjs";
import { rootDir } from "../server/cad-core.mjs";

const outDir = path.join(rootDir, "runtime", "printer-preflight");
await fs.mkdir(outDir, { recursive: true, mode: 0o700 });

const configured = await printerConfigurationStatus();
if (!configured.configured) throw new Error(configured.reason);

const statusPolls = [];
for (let index = 0; index < 3; index += 1) {
  const started = Date.now();
  const status = await bambuAdapter.status();
  statusPolls.push({
    connected: status.connected,
    status: status.status,
    model: status.model,
    latencyMs: Date.now() - started,
    temperatures: status.temperatures,
    progress: status.print?.progress,
    hmsCount: Array.isArray(status.raw?.hms) ? status.raw.hms.length : status.raw?.hms ? 1 : 0,
  });
}

const firstInventory = await bambuAdapter.filaments();
const secondInventory = await bambuAdapter.filaments();
const simplify = (inventory) => (inventory.trays || []).map((tray) => ({
  slot: tray.slot,
  loaded: tray.loaded,
  name: tray.display_name,
  type: tray.tray_type,
  color: tray.tray_color,
  sku: tray.tray_info_idx,
  confidence: tray.match_confidence,
}));
const firstTrays = simplify(firstInventory);
const secondTrays = simplify(secondInventory);

const snapshotPath = path.join(outDir, `camera-${Date.now()}.jpg`);
let camera = null;
const cameraAttempts = [];
for (const timeoutMs of [8_000, 15_000, 20_000]) {
  const started = Date.now();
  try {
    camera = await bambuAdapter.snapshot(snapshotPath, timeoutMs);
    cameraAttempts.push({ timeoutMs, ok: true, latencyMs: Date.now() - started });
    break;
  } catch (error) {
    cameraAttempts.push({ timeoutMs, ok: false, latencyMs: Date.now() - started, error: error.message });
  }
}
const cameraStat = await fs.stat(snapshotPath).catch(() => null);

process.stdout.write(`${JSON.stringify({
  configured,
  statusPolls,
  statusStable: statusPolls.every((poll) => poll.connected && poll.status === statusPolls[0].status),
  ams: {
    summary: firstInventory.summary,
    trays: firstTrays,
    stableAcrossTwoPolls: JSON.stringify(firstTrays) === JSON.stringify(secondTrays),
  },
  camera: camera
    ? { status: camera.status, transport: camera.transport, sizeBytes: cameraStat?.size || 0, path: snapshotPath, attempts: cameraAttempts }
    : { status: "failed", attempts: cameraAttempts },
}, null, 2)}\n`);
