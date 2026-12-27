import http from "node:http";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { printerConfigurationStatus } from "./bambu-mcp-client.mjs";
import { PrintPipeline } from "./print-core.mjs";
import { resolvePrintSource } from "./print-source.mjs";

const port = Number(process.env.SINDRI_3D_PORT || 8791);
const viewerOrigin = process.env.SINDRI_3D_VIEWER_ORIGIN || "http://localhost:3000";
const clients = new Set();
const activity = [];
const printPipeline = new PrintPipeline({ emit: sendEvent });
await printPipeline.init();

function sendEvent(type, payload) {
  const event = { type, at: new Date().toISOString(), ...payload };
  activity.push(event);
  if (activity.length > 120) activity.shift();
  const frame = `event: ${type}\ndata: ${JSON.stringify(event)}\n\n`;
  for (const response of clients) response.write(frame);
}

function json(response, status, value) {
  response.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "access-control-allow-origin": viewerOrigin,
    "cache-control": "no-store",
  });
  response.end(JSON.stringify(value));
}

async function body(request) {
  let raw = "";
  for await (const chunk of request) {
    raw += chunk;
    if (raw.length > 32_000) throw new Error("Request too large");
  }
  return raw ? JSON.parse(raw) : {};
}

async function printArtifact(response, pathname) {
  const match = pathname.match(/^\/print-artifacts\/(print-[a-zA-Z0-9-]+)\/(plate\.gcode\.3mf|camera-\d+\.jpg)$/);
  if (!match) return false;
  const file = path.join(process.cwd(), "runtime", "print-jobs", match[1], match[2]);
  const base = path.join(process.cwd(), "runtime", "print-jobs") + path.sep;
  if (!file.startsWith(base)) return false;
  try { await fsp.access(file); } catch {
    json(response, 404, { error: "Print artifact not found" });
    return true;
  }
  response.writeHead(200, {
    "content-type": file.endsWith(".jpg") ? "image/jpeg" : "application/octet-stream",
    "content-disposition": file.endsWith(".3mf") ? `attachment; filename="${path.basename(file)}"` : "inline",
    "access-control-allow-origin": viewerOrigin,
    "cache-control": "no-store",
  });
  fs.createReadStream(file).pipe(response);
  return true;
}

const server = http.createServer(async (request, response) => {
  const url = new URL(request.url, `http://${request.headers.host}`);
  if (request.method === "OPTIONS") {
    response.writeHead(204, { "access-control-allow-origin": viewerOrigin, "access-control-allow-methods": "GET,POST,OPTIONS", "access-control-allow-headers": "content-type" });
    return response.end();
  }
  try {
    if (request.method === "GET" && url.pathname === "/api/state") {
      return json(response, 200, { activity, printJob: printPipeline.get(), printer: await printerConfigurationStatus() });
    }
    if (request.method === "GET" && url.pathname === "/api/events") {
      response.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache", connection: "keep-alive", "access-control-allow-origin": viewerOrigin });
      response.write(`event: ready\ndata: ${JSON.stringify({ at: new Date().toISOString() })}\n\n`);
      clients.add(response);
      request.on("close", () => clients.delete(response));
      return;
    }
    if (request.method === "POST" && url.pathname === "/api/print-jobs/prepare") {
      const input = await body(request);
      const source = await resolvePrintSource(String(input.project || ""), String(input.artifactSha256 || ""));
      const job = await printPipeline.prepare(source, (kind, line) => sendEvent("log", {
        source: "bambu-studio", level: kind === "stderr" ? "error" : "info", message: line.slice(0, 800),
      }));
      return json(response, 201, { job });
    }
    const printRoute = url.pathname.match(/^\/api\/print-jobs\/([^/]+)(?:\/(approve|pause|resume|cancel|vision))?$/);
    if (printRoute && printRoute[1] !== printPipeline.get()?.id) return json(response, 404, { error: "Print job not found" });
    if (printRoute && request.method === "GET" && !printRoute[2]) return json(response, 200, { job: printPipeline.get() });
    if (printRoute && request.method === "POST") {
      const action = printRoute[2];
      const input = await body(request);
      if (action === "approve") return json(response, 200, { job: await printPipeline.approve(input) });
      if (action === "pause") return json(response, 200, { job: await printPipeline.pause("用户暂停") });
      if (action === "resume") return json(response, 200, { job: await printPipeline.resume() });
      if (action === "cancel") return json(response, 200, { job: await printPipeline.cancel() });
      if (action === "vision") return json(response, 200, { job: await printPipeline.vision(input) });
    }
    if (await printArtifact(response, url.pathname)) return;
    json(response, 404, { error: "Not found" });
  } catch (error) {
    json(response, 500, { error: error.message });
  }
});

server.listen(port, "127.0.0.1", () => {
  process.stdout.write(`Sindri 3D print control plane: http://localhost:${port}\n`);
});
