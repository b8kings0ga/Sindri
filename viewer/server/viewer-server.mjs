import http from "node:http";
import fs from "node:fs";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import QRCode from "qrcode";
import { createScanIngestServer } from "../../scripts/lib/scan-ingest.mjs";
import { createWorkspaceCache } from "./workspace-cache.mjs";
import {
  printedPartForRoute,
  readWorkspaceProject,
  registeredArtifactByIdForRoute,
  registeredArtifactForRoute,
  electronicsAssetForRoute,
  siteCaptureFileForRoute,
} from "./workspace-core.mjs";

const viewerRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const workspaceRoot = path.resolve(viewerRoot, "..");
const projectsDir = path.join(workspaceRoot, "projects");
const port = Number(process.env.SINDRI_VIEWER_API_PORT || 8789);
const origin = process.env.SINDRI_VIEWER_ORIGIN || "http://localhost:3000";
let activePairing = null;

function localViewerOrigin(request) {
  const requested = String(request.headers.origin || "");
  if (!requested) return origin;
  try {
    const candidate = new URL(requested);
    if (candidate.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(candidate.hostname)) return candidate.origin;
  } catch {
    // Fall back to the explicitly configured Viewer origin for malformed input.
  }
  return origin;
}

const workspaceCache = createWorkspaceCache({
  load: (project) => readWorkspaceProject({ workspaceRoot, projectsDir, preferred: project || process.env.SINDRI_PROJECT }),
  maxAgeMs: Number(process.env.SINDRI_VIEWER_VERIFY_INTERVAL_MS || 15_000),
});

function json(response, status, value) {
  response.writeHead(status, { "content-type": "application/json; charset=utf-8", "access-control-allow-origin": response.sindriViewerOrigin || origin, "cache-control": "no-store" });
  response.end(JSON.stringify(value));
}

function contentType(file) {
  return ({ ".png": "image/png", ".webp": "image/webp", ".svg": "image/svg+xml; charset=utf-8", ".json": "application/json; charset=utf-8", ".html": "text/html; charset=utf-8", ".csv": "text/csv; charset=utf-8", ".yaml": "application/yaml; charset=utf-8", ".yml": "application/yaml; charset=utf-8", ".glb": "model/gltf-binary", ".stl": "model/stl", ".step": "application/step", ".3mf": "model/3mf" })[path.extname(file).toLowerCase()] || "application/octet-stream";
}

function stream(response, resolved, attachment = false) {
  response.writeHead(200, { "content-type": contentType(resolved.file), ...(attachment ? { "content-disposition": `attachment; filename="${path.basename(resolved.file)}"` } : {}), "access-control-allow-origin": response.sindriViewerOrigin || origin, "cache-control": "no-store" });
  fs.createReadStream(resolved.file).pipe(response);
}

function run(argv) {
  return new Promise((resolve, reject) => {
    const child = spawn(argv[0], argv.slice(1), { cwd: workspaceRoot, shell: false, stdio: ["ignore", "pipe", "pipe"] });
    let stdout = ""; let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; }); child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code) => code === 0 ? resolve(stdout) : reject(new Error(stderr.trim() || stdout.trim() || `command exited ${code}`)));
  });
}

async function bodyJson(request) {
  const chunks = []; let bytes = 0;
  for await (const chunk of request) { bytes += chunk.length; if (bytes > 256 * 1024) throw new Error("Request body is too large"); chunks.push(chunk); }
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

async function atomicJson(file, value) {
  const temporary = `${file}.${process.pid}.tmp`;
  try { await fsp.writeFile(temporary, `${JSON.stringify(value, null, 2)}\n`, { flag: "wx" }); await fsp.rename(temporary, file); }
  finally { await fsp.rm(temporary, { force: true }).catch(() => {}); }
}

async function calibrateAsset(body) {
  const project = String(body.project || ""); const reference = String(body.assetRef || "");
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(project)) throw new Error("Invalid Viewer project slug");
  if (!/^[a-z0-9]+(?:[.-][a-z0-9]+)*@\d+\.\d+\.\d+$/.test(reference)) throw new Error("Calibration requires an exact asset revision");
  const lockFile = path.join(projectsDir, project, "inputs", "electronics", "asset-lock.json");
  const lock = JSON.parse(await fsp.readFile(lockFile, "utf8"));
  const locked = [...Object.values(lock.part_types ?? {}), ...Object.values(lock.instances ?? {}), ...Object.values(lock.bom ?? {})];
  if (!locked.includes(reference)) throw new Error("Project does not lock the requested asset revision");
  const catalog = JSON.parse(await fsp.readFile(path.join(workspaceRoot, "assets", "electronics", "catalog.json"), "utf8"));
  const [assetId, revision] = reference.split("@"); const [major, minor, patchNumber] = revision.split(".").map(Number);
  const used = new Set(catalog.components.filter((item) => item.asset_id === assetId).map((item) => item.revision));
  let patchRevision = patchNumber + 1; while (used.has(`${major}.${minor}.${patchRevision}`)) patchRevision += 1;
  const newReference = `${assetId}@${major}.${minor}.${patchRevision}`;
  const calibration = { appearance_sha256: body.appearanceSha256, pins: body.pins, revision: newReference.split("@")[1], calibrated_at: new Date().toISOString() };
  const temporary = path.join(os.tmpdir(), `sindri-calibration-${process.pid}-${Date.now()}.json`);
  const originalLock = JSON.parse(JSON.stringify(lock));
  try {
    await fsp.writeFile(temporary, `${JSON.stringify(calibration, null, 2)}\n`, { flag: "wx" });
    await run([process.execPath, path.join(workspaceRoot, "scripts", "sindri.mjs"), "asset", "calibrate", reference, temporary]);
    for (const group of ["part_types", "instances", "bom"]) for (const [key, value] of Object.entries(lock[group] ?? {})) if (value === reference) lock[group][key] = newReference;
    await atomicJson(lockFile, lock);
    try { await run([process.execPath, path.join(workspaceRoot, "scripts", "sindri.mjs"), "generate", project]); }
    catch (error) { await atomicJson(lockFile, originalLock); throw error; }
    workspaceCache.invalidate(project);
    return { status: "calibrated", from: reference, ref: newReference, regenerated: true };
  } finally { await fsp.rm(temporary, { force: true }).catch(() => {}); }
}

async function workspace(project, fresh = false) {
  const selected = project || process.env.SINDRI_PROJECT || "";
  return workspaceCache.get(selected, { fresh });
}

function safeProject(value) {
  const project = String(value || "");
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(project)) throw new Error("Invalid scan project slug");
  return project;
}

async function createPairing(body) {
  const project = safeProject(body.project);
  if (activePairing) activePairing.close();
  const pairing = await createScanIngestServer({ root: workspaceRoot, project, port: 8790 });
  activePairing = pairing;
  pairing.completion
    .then(async (result) => {
      await run([process.execPath, path.join(workspaceRoot, "scripts", "sindri.mjs"), "scan", "reconstruct", project, result.captureId]);
      workspaceCache.invalidate(project);
    })
    .catch((error) => process.stderr.write(`Sindri scan pairing: ${error.message}\n`))
    .finally(() => { if (activePairing === pairing) activePairing = null; });
  const serialized = JSON.stringify(pairing.payload);
  return { ...pairing.payload, qrDataUrl: await QRCode.toDataURL(serialized, { margin: 1, width: 320 }) };
}

async function saveSiteConfirmations(body) {
  const project = safeProject(body.project);
  const captureId = String(body.captureId || "");
  if (!/^[0-9a-f-]{36}$/.test(captureId)) throw new Error("Invalid capture id");
  const allowed = { working_corner: body.working_corner ?? undefined, measurements: body.measurements ?? {}, surfaces: body.surfaces ?? {}, obstacles: body.obstacles ?? [], openings: body.openings ?? [], installable_regions: body.installable_regions ?? [] };
  const inputDir = path.join(projectsDir, project, "inputs", "site");
  await fsp.mkdir(inputDir, { recursive: true });
  await atomicJson(path.join(inputDir, "confirmations.json"), allowed);
  await run([process.execPath, path.join(workspaceRoot, "scripts", "sindri.mjs"), "scan", "reconstruct", project, captureId]);
  workspaceCache.invalidate(project);
  return { status: "RECONSTRUCTED", project, captureId };
}

const server = http.createServer(async (request, response) => {
  response.sindriViewerOrigin = localViewerOrigin(request);
  const url = new URL(request.url, `http://${request.headers.host}`);
  if (request.method === "OPTIONS") {
    response.writeHead(204, { "access-control-allow-origin": response.sindriViewerOrigin, "access-control-allow-methods": "GET,POST,OPTIONS", "access-control-allow-headers": "content-type" });
    return response.end();
  }
  try {
    const project = String(url.searchParams.get("project") || "");
    if (request.method === "GET" && url.pathname === "/api/state") {
      const snapshot = await workspace(project, url.searchParams.get("refresh") === "1");
      if (url.searchParams.get("version") === snapshot.meta.version) return json(response, 200, { unchanged: true, meta: snapshot.meta });
      return json(response, 200, { workspace: snapshot.value, meta: snapshot.meta });
    }
    if (request.method === "POST" && url.pathname === "/api/electronics/calibrate") return json(response, 200, await calibrateAsset(await bodyJson(request)));
    if (request.method === "POST" && url.pathname === "/api/scan/pair") return json(response, 200, await createPairing(await bodyJson(request)));
    if (request.method === "POST" && url.pathname === "/api/site/confirm") return json(response, 200, await saveSiteConfirmations(await bodyJson(request)));
    const current = (await workspace(project)).value;
    if (request.method === "GET" && url.pathname === "/workspace/structure-preview") {
      const resolved = await registeredArtifactForRoute({ workspace: current, workspaceRoot, module: "engineering.structure-planning", type: "preview.structure_glb", candidateId: String(url.searchParams.get("candidate") || "") });
      return resolved ? stream(response, resolved) : json(response, 404, { error: "No registered structure preview" });
    }
    if (request.method === "GET" && url.pathname === "/workspace/site-model") {
      const resolved = await registeredArtifactForRoute({ workspace: current, workspaceRoot, module: "engineering.space-reconstruction", type: "model.site_glb" });
      return resolved ? stream(response, resolved) : json(response, 404, { error: "No registered site model" });
    }
    if (request.method === "GET" && url.pathname === "/workspace/site-evidence") {
      const resolved = await siteCaptureFileForRoute({ workspace: current, workspaceRoot, relativePath: String(url.searchParams.get("file") || "") });
      return resolved ? stream(response, resolved) : json(response, 404, { error: "No registered site evidence" });
    }
    if (request.method === "GET" && url.pathname === "/workspace/printing-preview") {
      const resolved = await registeredArtifactForRoute({ workspace: current, workspaceRoot, module: "manufacturing.3d-printing", type: "preview.glb" });
      return resolved ? stream(response, resolved) : json(response, 404, { error: "No registered printing preview" });
    }
    if (request.method === "GET" && url.pathname === "/workspace/cad-topology") {
      const resolved = await registeredArtifactForRoute({ workspace: current, workspaceRoot, module: "engineering.cad", type: "topology.cad_glb" });
      return resolved ? stream(response, resolved) : json(response, 404, { error: "No registered CAD topology" });
    }
    if (request.method === "GET" && url.pathname === "/workspace/cad-snapshot") {
      const resolved = await registeredArtifactForRoute({ workspace: current, workspaceRoot, module: "engineering.cad", type: "snapshot.cad_png" });
      return resolved ? stream(response, resolved) : json(response, 404, { error: "No registered CAD snapshot" });
    }
    if (request.method === "GET" && url.pathname === "/workspace/printing-package") {
      const resolved = await registeredArtifactForRoute({ workspace: current, workspaceRoot, module: "manufacturing.3d-printing", type: "print.3mf" });
      return resolved ? stream(response, resolved, true) : json(response, 404, { error: "No registered printing package" });
    }
    if (request.method === "GET" && url.pathname === "/workspace/printed-part") {
      const resolved = await printedPartForRoute({ workspace: current, workspaceRoot, partId: String(url.searchParams.get("part") || ""), format: String(url.searchParams.get("format") || "") });
      return resolved ? stream(response, resolved, url.searchParams.get("format") !== "preview") : json(response, 404, { error: "No registered printed part" });
    }
    if (request.method === "GET" && url.pathname === "/workspace/electronics-asset") {
      const resolved = await electronicsAssetForRoute({ workspace: current, workspaceRoot, relativePath: String(url.searchParams.get("file") || "") });
      return resolved ? stream(response, resolved) : json(response, 404, { error: "No registered electronics asset" });
    }
    if (request.method === "GET" && url.pathname === "/workspace/artifact") {
      const resolved = await registeredArtifactByIdForRoute({ workspace: current, workspaceRoot, id: String(url.searchParams.get("artifact") || "") });
      return resolved ? stream(response, resolved, true) : json(response, 404, { error: "No registered artifact" });
    }
    return json(response, 404, { error: "Not found" });
  } catch (error) {
    return json(response, 500, { error: error.message });
  }
});

server.listen(port, "127.0.0.1", () => process.stdout.write(`Sindri Viewer API: http://localhost:${port}\n`));
