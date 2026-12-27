import assert from "node:assert/strict";
import crypto from "node:crypto";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { copyCapturePackage, createScanIngestServer } from "../scripts/lib/scan-ingest.mjs";

const digest = (value) => crypto.createHash("sha256").update(value).digest("hex");

async function fixture() {
  const root = await fsp.mkdtemp(path.join(os.tmpdir(), "sindri-ingest-test-"));
  await fsp.mkdir(path.join(root, "schemas"));
  await fsp.mkdir(path.join(root, "projects", "corner", "captures"), { recursive: true });
  await fsp.copyFile(new URL("../schemas/scan-package.schema.json", import.meta.url), path.join(root, "schemas", "scan-package.schema.json"));
  return root;
}

function manifest(files) {
  return {
    schemaVersion: 1, captureId: "00000000-0000-4000-8000-000000000001", createdAt: "2026-07-21T00:00:00Z",
    device: { model: "iPad", systemName: "iPadOS", systemVersion: "17", lidar: true, sceneDepth: true, meshWithClassification: true },
    coordinateSystem: "arkit-right-handed-y-up-meters",
    streams: { video: "video.mov", frames: "frames.jsonl" }, mesh: { anchors: "scene.ply", planes: "planes.json" },
    referenceMeasurements: [],
    files: Object.entries(files).map(([name, value]) => ({ path: name, bytes: value.length, sha256: digest(value), mediaType: "application/octet-stream" })),
  };
}

test("one-time scan ingest validates resumable chunks and atomically imports", async (context) => {
  const root = await fixture();
  context.after(() => fsp.rm(root, { recursive: true, force: true }));
  const files = { "video.mov": Buffer.from("video"), "frames.jsonl": Buffer.from("frame"), "scene.ply": Buffer.from("mesh"), "planes.json": Buffer.from("planes") };
  const pairing = await createScanIngestServer({ root, project: "corner", port: 0, token: "secret", ttlMs: 30_000 });
  context.after(() => pairing.close());
  const endpoint = pairing.payload.endpoint.replace(/\/\/[^:]+:/, "//127.0.0.1:");
  const headers = { authorization: "Bearer secret" };
  let response = await fetch(`${endpoint}/v1/captures`, { method: "POST", headers, body: JSON.stringify(manifest(files)) });
  assert.equal(response.status, 201);
  for (const [name, value] of Object.entries(files)) {
    response = await fetch(`${endpoint}/v1/captures/00000000-0000-4000-8000-000000000001/files/${encodeURIComponent(name)}`, { method: "PUT", headers: { ...headers, "content-range": `bytes 0-${value.length - 1}/${value.length}` }, body: value });
    assert.equal(response.status, 200);
  }
  response = await fetch(`${endpoint}/v1/captures/00000000-0000-4000-8000-000000000001/complete`, { method: "POST", headers });
  assert.equal(response.status, 201);
  const imported = await pairing.completion;
  assert.equal(imported.captureId, "00000000-0000-4000-8000-000000000001");
  assert.equal((await fsp.stat(path.join(root, "projects/corner/captures/00000000-0000-4000-8000-000000000001.sindriscan/manifest.json"))).isFile(), true);
});

test("scan ingest rejects a bad bearer token", async (context) => {
  const root = await fixture();
  context.after(() => fsp.rm(root, { recursive: true, force: true }));
  const pairing = await createScanIngestServer({ root, project: "corner", port: 0, token: "secret", ttlMs: 30_000 });
  context.after(() => pairing.close());
  pairing.completion.catch(() => {});
  const endpoint = pairing.payload.endpoint.replace(/\/\/[^:]+:/, "//127.0.0.1:");
  const response = await fetch(`${endpoint}/v1/captures`, { method: "POST", headers: { authorization: "Bearer wrong" }, body: "{}" });
  assert.equal(response.status, 401);
});

test("scan ingest rejects duplicate paths, bad chunk offsets and incomplete completion", async (context) => {
  const root = await fixture();
  context.after(() => fsp.rm(root, { recursive: true, force: true }));
  const pairing = await createScanIngestServer({ root, project: "corner", port: 0, token: "secret", ttlMs: 30_000 });
  context.after(() => pairing.close()); pairing.completion.catch(() => {});
  const endpoint = pairing.payload.endpoint.replace(/\/\/[^:]+:/, "//127.0.0.1:");
  const headers = { authorization: "Bearer secret" }, files = { "video.mov": Buffer.from("video"), "frames.jsonl": Buffer.from("frame"), "scene.ply": Buffer.from("mesh"), "planes.json": Buffer.from("planes") };
  const duplicate = manifest(files); duplicate.files.push(duplicate.files[0]);
  let response = await fetch(`${endpoint}/v1/captures`, { method: "POST", headers, body: JSON.stringify(duplicate) });
  assert.equal(response.status, 400);
  response = await fetch(`${endpoint}/v1/captures`, { method: "POST", headers, body: JSON.stringify(manifest(files)) });
  assert.equal(response.status, 201);
  response = await fetch(`${endpoint}/v1/captures/00000000-0000-4000-8000-000000000001/files/video.mov`, { method: "PUT", headers: { ...headers, "content-range": "bytes 1-4/5" }, body: files["video.mov"] });
  assert.equal(response.status, 409);
  response = await fetch(`${endpoint}/v1/captures/00000000-0000-4000-8000-000000000001/complete`, { method: "POST", headers });
  assert.equal(response.status, 400);
  assert.equal(await fsp.stat(path.join(root, "projects/corner/captures/00000000-0000-4000-8000-000000000001.sindriscan")).catch(() => null), null);
});

test("offline import validates before atomically creating a capture", async (context) => {
  const root = await fixture(); context.after(() => fsp.rm(root, { recursive: true, force: true }));
  const source = path.join(root, "bad.sindriscan"); await fsp.mkdir(source);
  const files = { "video.mov": Buffer.from("video"), "frames.jsonl": Buffer.from("frame"), "scene.ply": Buffer.from("mesh"), "planes.json": Buffer.from("planes") };
  for (const [name, bytes] of Object.entries(files)) await fsp.writeFile(path.join(source, name), bytes);
  await fsp.writeFile(path.join(source, "manifest.json"), JSON.stringify(manifest(files)));
  await fsp.writeFile(path.join(source, "scene.ply"), "tampered");
  await assert.rejects(copyCapturePackage({ root, project: "corner", source }), /size is invalid|hash changed/);
  assert.equal((await fsp.readdir(path.join(root, "projects", "corner", "captures"))).length, 0);
});
