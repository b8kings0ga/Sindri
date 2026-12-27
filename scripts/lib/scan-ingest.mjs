import crypto from "node:crypto";
import fs from "node:fs";
import fsp from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import Ajv from "ajv";

const MAX_MANIFEST_BYTES = 2 * 1024 * 1024;
const MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024;
const MAX_PACKAGE_BYTES = 4 * 1024 * 1024 * 1024;

function safeSlug(value) {
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(value || "")) throw new Error("scan project must use lowercase kebab-case");
  return value;
}

function safeCaptureId(value) {
  if (!/^[0-9a-fA-F-]{36}$/.test(value || "")) throw new Error("scan capture id is invalid");
  return value.toLowerCase();
}

function safeRelative(value) {
  if (typeof value !== "string" || !value || path.isAbsolute(value) || value.split(/[\\/]/).includes("..")) throw new Error("scan file path is unsafe");
  return value.split(path.sep).join("/");
}

async function sha256(file) {
  const digest = crypto.createHash("sha256");
  for await (const chunk of fs.createReadStream(file)) digest.update(chunk);
  return digest.digest("hex");
}

async function packageFiles(directory, prefix = "") {
  const result = [];
  for (const entry of await fsp.readdir(directory, { withFileTypes: true })) {
    const relative = prefix ? `${prefix}/${entry.name}` : entry.name;
    if (entry.isSymbolicLink()) throw new Error(`capture package contains a symbolic link: ${relative}`);
    if (entry.isDirectory()) result.push(...await packageFiles(path.join(directory, entry.name), relative));
    else if (entry.isFile()) result.push(relative);
    else throw new Error(`capture package contains an unsupported entry: ${relative}`);
  }
  return result;
}

export async function validateCaptureDirectory({ root, source }) {
  const packageRoot = await fsp.realpath(path.resolve(source));
  const stat = await fsp.stat(packageRoot);
  if (!stat.isDirectory() || path.extname(packageRoot) !== ".sindriscan") throw new Error("scan import requires a .sindriscan directory package");
  const manifest = JSON.parse(await fsp.readFile(path.join(packageRoot, "manifest.json"), "utf8"));
  const schema = JSON.parse(await fsp.readFile(path.join(root, "schemas", "scan-package.schema.json"), "utf8"));
  const validate = new Ajv({ allErrors: true, formats: { "date-time": true } }).compile(schema);
  if (!validate(manifest)) throw new Error(`capture manifest invalid: ${validate.errors.map((item) => `${item.instancePath} ${item.message}`).join("; ")}`);
  safeCaptureId(manifest.captureId);
  if (new Set(manifest.files.map((item) => item.path)).size !== manifest.files.length) throw new Error("capture manifest repeats a file path");
  let total = 0;
  for (const record of manifest.files) {
    const relative = safeRelative(record.path), file = path.resolve(packageRoot, relative);
    if (!file.startsWith(`${packageRoot}${path.sep}`)) throw new Error("capture file escapes package");
    const fileStat = await fsp.lstat(file).catch(() => null);
    if (!fileStat?.isFile() || fileStat.isSymbolicLink() || fileStat.size !== record.bytes || fileStat.size > MAX_FILE_BYTES) throw new Error(`capture file size is invalid: ${relative}`);
    if (await sha256(file) !== record.sha256) throw new Error(`capture file hash changed: ${relative}`);
    total += fileStat.size;
  }
  if (total > MAX_PACKAGE_BYTES) throw new Error("capture package exceeds upload limits");
  const declared = new Set(manifest.files.map((item) => item.path));
  for (const required of [manifest.streams.video, manifest.streams.frames, manifest.mesh.anchors, manifest.mesh.planes]) if (!declared.has(required)) throw new Error(`capture omits indexed stream: ${required}`);
  const actual = await packageFiles(packageRoot);
  const unexpected = actual.filter((item) => item !== "manifest.json" && !declared.has(item));
  if (unexpected.length) throw new Error(`capture package contains undeclared files: ${unexpected.join(", ")}`);
  return manifest;
}

function lanAddress() {
  const addresses = Object.values(os.networkInterfaces()).flat().filter((item) => item?.family === "IPv4" && !item.internal);
  return addresses.find((item) => /^(192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.)/.test(item.address))?.address ?? addresses[0]?.address ?? "127.0.0.1";
}

async function body(request, limit = MAX_MANIFEST_BYTES) {
  const chunks = []; let bytes = 0;
  for await (const chunk of request) {
    bytes += chunk.length;
    if (bytes > limit) throw new Error("scan request body exceeds limit");
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

function responseJson(response, status, value) {
  response.writeHead(status, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  response.end(JSON.stringify(value));
}

export async function copyCapturePackage({ root, project, source }) {
  safeSlug(project);
  const sourceRoot = await fsp.realpath(path.resolve(source));
  const manifest = await validateCaptureDirectory({ root, source: sourceRoot });
  const captureId = safeCaptureId(manifest.captureId);
  const captures = path.join(root, "projects", project, "captures");
  await fsp.mkdir(captures, { recursive: true });
  const target = path.join(captures, `${captureId}.sindriscan`);
  if (await fsp.stat(target).catch(() => null)) throw new Error(`scan capture already exists: ${captureId}`);
  const staging = path.join(captures, `.import-${captureId}-${process.pid}.sindriscan`);
  try {
    await fsp.cp(sourceRoot, staging, { recursive: true, errorOnExist: true });
    await validateCaptureDirectory({ root, source: staging });
    await fsp.rename(staging, target);
  } finally {
    await fsp.rm(staging, { recursive: true, force: true }).catch(() => {});
  }
  return { captureId, target };
}

export async function createScanIngestServer({ root, project, port = 8790, ttlMs = 10 * 60 * 1000, token = crypto.randomBytes(32).toString("hex"), onComplete = null }) {
  safeSlug(project);
  const schema = JSON.parse(await fsp.readFile(path.join(root, "schemas", "scan-package.schema.json"), "utf8"));
  const validate = new Ajv({ allErrors: true, formats: { "date-time": true } }).compile(schema);
  const expiresAt = Date.now() + ttlMs;
  const stagingRoot = await fsp.mkdtemp(path.join(os.tmpdir(), "sindri-scan-ingest-"));
  let manifest = null; let captureId = null; let complete = false;
  let resolveCompletion; let rejectCompletion;
  const completion = new Promise((resolve, reject) => { resolveCompletion = resolve; rejectCompletion = reject; });
  const server = http.createServer(async (request, response) => {
    try {
      if (!manifest && Date.now() > expiresAt) throw new Error("pairing token expired");
      if (request.headers.authorization !== `Bearer ${token}`) return responseJson(response, 401, { error: "invalid pairing token" });
      const url = new URL(request.url, `http://${request.headers.host}`);
      if (request.method === "POST" && url.pathname === "/v1/captures") {
        if (manifest) throw new Error("pairing token already has a capture")
        const incoming = JSON.parse((await body(request)).toString("utf8"));
        if (!validate(incoming)) throw new Error(`capture manifest invalid: ${validate.errors.map((item) => `${item.instancePath} ${item.message}`).join("; ")}`);
        if (new Set(incoming.files.map((item) => item.path)).size !== incoming.files.length) throw new Error("capture manifest repeats a file path");
        const incomingCaptureId = safeCaptureId(incoming.captureId);
        const total = incoming.files.reduce((sum, item) => sum + item.bytes, 0);
        if (total > MAX_PACKAGE_BYTES || incoming.files.some((item) => item.bytes > MAX_FILE_BYTES)) throw new Error("capture package exceeds upload limits");
        manifest = incoming; captureId = incomingCaptureId;
        await fsp.mkdir(path.join(stagingRoot, `${captureId}.sindriscan`), { recursive: true });
        return responseJson(response, 201, { captureId, files: manifest.files.map((item) => ({ path: item.path, offset: 0 })) });
      }
      if (request.method === "PUT" && url.pathname.startsWith("/v1/captures/") && url.pathname.includes("/files/")) {
        if (!manifest || complete) throw new Error("capture session is not accepting files");
        const prefix = `/v1/captures/${captureId}/files/`;
        if (!url.pathname.startsWith(prefix)) throw new Error("capture id does not match pairing")
        const relative = safeRelative(decodeURIComponent(url.pathname.slice(prefix.length)));
        const record = manifest.files.find((item) => item.path === relative);
        if (!record) throw new Error("uploaded file is not declared by manifest");
        const range = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(String(request.headers["content-range"] || ""));
        if (!range || Number(range[3]) !== record.bytes) throw new Error("upload requires a valid Content-Range");
        const file = path.join(stagingRoot, `${captureId}.sindriscan`, relative);
        await fsp.mkdir(path.dirname(file), { recursive: true });
        const current = (await fsp.stat(file).catch(() => ({ size: 0 }))).size;
        if (Number(range[1]) !== current) return responseJson(response, 409, { error: "chunk offset mismatch", offset: current });
        const chunk = await body(request, Math.min(record.bytes, 16 * 1024 * 1024));
        if (Number(range[2]) !== current + chunk.length - 1 || current + chunk.length > record.bytes) throw new Error("chunk range does not match body");
        await fsp.appendFile(file, chunk);
        const size = current + chunk.length;
        if (size === record.bytes && await sha256(file) !== record.sha256) throw new Error("uploaded file hash does not match manifest");
        return responseJson(response, 200, { path: relative, offset: size, complete: size === record.bytes });
      }
      if (request.method === "POST" && url.pathname === `/v1/captures/${captureId}/complete`) {
        if (!manifest || complete) throw new Error("capture session cannot complete");
        const packageRoot = path.join(stagingRoot, `${captureId}.sindriscan`);
        for (const record of manifest.files) {
          const file = path.join(packageRoot, safeRelative(record.path));
          const stat = await fsp.stat(file).catch(() => null);
          if (!stat?.isFile() || stat.size !== record.bytes || await sha256(file) !== record.sha256) throw new Error(`capture is incomplete: ${record.path}`);
        }
        await fsp.writeFile(path.join(packageRoot, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`, { flag: "wx" });
        const captures = path.join(root, "projects", project, "captures");
        await fsp.mkdir(captures, { recursive: true });
        const target = path.join(captures, `${captureId}.sindriscan`);
        if (await fsp.stat(target).catch(() => null)) throw new Error("capture already exists")
        await fsp.rename(packageRoot, target);
        complete = true;
        const result = { status: "IMPORTED", project, captureId, path: target };
        if (onComplete) await onComplete(result);
        resolveCompletion(result);
        responseJson(response, 201, result);
        setTimeout(() => server.close(), 50);
        return;
      }
      return responseJson(response, 404, { error: "not found" });
    } catch (error) {
      responseJson(response, 400, { error: error.message });
    }
  });
  await new Promise((resolve, reject) => { server.once("error", reject); server.listen(port, "0.0.0.0", resolve); });
  const actualPort = server.address().port;
  const address = lanAddress();
  const payload = { schemaVersion: 1, endpoint: `http://${address}:${actualPort}`, project, token, expiresAt: new Date(expiresAt).toISOString() };
  const timer = setTimeout(() => { if (!complete && !manifest) { rejectCompletion(new Error("scan pairing expired")); server.close(); } }, ttlMs);
  timer.unref?.();
  server.once("close", async () => { clearTimeout(timer); await fsp.rm(stagingRoot, { recursive: true, force: true }).catch(() => {}); });
  return { payload, completion, close: () => server.close(), server };
}
