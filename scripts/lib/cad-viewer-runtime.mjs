import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { spawn as nodeSpawn } from "node:child_process";

export const TEXT_TO_CAD_VIEWER_VERSION = "0.3.11";
export const TEXT_TO_CAD_UPSTREAM_COMMIT = "c7f194c22f78bb52db80fe99ce580319db4a62f8";
const DEFAULT_PORT = 4178;
const PORT_SCAN_LIMIT = 64;
const DISCOVERY_SUCCESS_CACHE_MS = 30_000;
const DISCOVERY_FAILURE_CACHE_MS = 2_000;
let discoveryCache = { checkedAt: 0, server: null };
let discoveryInFlight = null;

function registeredPorts(registry) {
  const ports = new Set();
  for (const item of Array.isArray(registry?.servers) ? registry.servers : []) {
    const port = Number(item?.port);
    if (Number.isInteger(port) && port > 0 && port <= 65535 && port !== DEFAULT_PORT) ports.add(port);
  }
  return [...ports];
}

function fallbackPorts(registered) {
  const excluded = new Set(registered);
  const ports = [];
  for (let offset = 1; offset <= PORT_SCAN_LIMIT; offset += 1) {
    const port = DEFAULT_PORT + offset;
    if (!excluded.has(port)) ports.push(port);
  }
  return ports;
}

async function readRegistry() {
  return fsp.readFile(path.join(os.tmpdir(), "cad-viewer-servers.json"), "utf8")
    .then(JSON.parse)
    .catch(() => ({ servers: [] }));
}

async function probePort(port, fetchImpl) {
  try {
    const response = await fetchImpl(`http://127.0.0.1:${port}/__cad/server`, {
      signal: AbortSignal.timeout(500),
      cache: "no-store",
    });
    if (!response.ok) return null;
    const payload = await response.json();
    if (
      payload?.app !== "cad-viewer"
      || payload?.dynamicRoot !== true
      || payload?.viewerVersion !== TEXT_TO_CAD_VIEWER_VERSION
    ) return null;
    return {
      ...payload,
      host: "127.0.0.1",
      port,
      baseUrl: `http://127.0.0.1:${port}/`,
    };
  } catch {
    return null;
  }
}

async function discoverAvailableServer(fetchImpl) {
  const defaultServer = await probePort(DEFAULT_PORT, fetchImpl);
  if (defaultServer) return defaultServer;

  const registry = await readRegistry();
  const registered = registeredPorts(registry);
  for (const port of registered) {
    const server = await probePort(port, fetchImpl);
    if (server) return server;
  }

  const results = await Promise.all(fallbackPorts(registered).map((port) => probePort(port, fetchImpl)));
  return results.find(Boolean) ?? null;
}

export async function discoverCadViewer({ fetchImpl = fetch, force = false } = {}) {
  const now = Date.now();
  const cacheDuration = discoveryCache.server ? DISCOVERY_SUCCESS_CACHE_MS : DISCOVERY_FAILURE_CACHE_MS;
  if (!force && now - discoveryCache.checkedAt < cacheDuration) return discoveryCache.server;
  if (discoveryInFlight) return discoveryInFlight;

  const discovery = discoverAvailableServer(fetchImpl).then((server) => {
    discoveryCache = { checkedAt: Date.now(), server };
    return server;
  });
  discoveryInFlight = discovery;
  try {
    return await discovery;
  } finally {
    if (discoveryInFlight === discovery) discoveryInFlight = null;
  }
}

async function runtimeVersion(directory) {
  try {
    const packageJson = JSON.parse(await fsp.readFile(path.join(directory, "package.json"), "utf8"));
    return String(packageJson.version || "");
  } catch {
    return "";
  }
}

function repositoryRuntime(root) {
  return root ? path.join(path.resolve(root), "runtime", `cad-viewer-${TEXT_TO_CAD_VIEWER_VERSION}`) : "";
}

async function externalRuntimeCandidates({ env = process.env, homeDir = os.homedir() } = {}) {
  return [
    String(env.SINDRI_CAD_VIEWER_RUNTIME || "").trim(),
    path.join(homeDir, ".codex", "skills", "cad-viewer", "scripts", "viewer"),
    path.join(homeDir, ".agents", "skills", "cad-viewer", "scripts", "viewer"),
  ].filter(Boolean);
}

export async function resolveCadViewerRuntime({ env = process.env, homeDir = os.homedir(), root = null } = {}) {
  const candidates = [
    repositoryRuntime(root),
    ...(await externalRuntimeCandidates({ env, homeDir })),
  ].filter(Boolean);
  for (const directory of candidates) {
    if (await runtimeVersion(directory) === TEXT_TO_CAD_VIEWER_VERSION) return path.resolve(directory);
  }
  return null;
}

export async function installCadViewerRuntime({ root, env = process.env, homeDir = os.homedir() } = {}) {
  if (!root) throw new Error("CAD Viewer runtime installation requires the Sindri repository root");
  const destination = repositoryRuntime(root);
  if (await runtimeVersion(destination) === TEXT_TO_CAD_VIEWER_VERSION) {
    return { status: "ready", installed: false, runtime: destination };
  }
  const candidates = await externalRuntimeCandidates({ env, homeDir });
  let source = null;
  for (const candidate of candidates) {
    if (path.resolve(candidate) !== path.resolve(destination) && await runtimeVersion(candidate) === TEXT_TO_CAD_VIEWER_VERSION) {
      source = path.resolve(candidate);
      break;
    }
  }
  if (!source) {
    return {
      status: "unavailable",
      installed: false,
      reason: `text-to-cad CAD Viewer ${TEXT_TO_CAD_VIEWER_VERSION} source runtime is not installed`,
    };
  }
  const parent = path.dirname(destination);
  const temporary = path.join(parent, `.cad-viewer-${process.pid}-${Date.now()}`);
  await fsp.mkdir(parent, { recursive: true });
  try {
    await fsp.cp(source, temporary, { recursive: true, errorOnExist: true, force: false });
    if (await runtimeVersion(temporary) !== TEXT_TO_CAD_VIEWER_VERSION) throw new Error("copied CAD Viewer runtime version changed");
    await fsp.rename(temporary, destination);
  } finally {
    await fsp.rm(temporary, { recursive: true, force: true }).catch(() => {});
  }
  return { status: "ready", installed: true, runtime: destination, source };
}

export async function doctorCadViewer({ root, env = process.env, homeDir = os.homedir() } = {}) {
  const runtime = await resolveCadViewerRuntime({ root, env, homeDir });
  const running = await discoverCadViewer({ force: true });
  return {
    component: "text-to-cad Viewer",
    requiredVersion: TEXT_TO_CAD_VIEWER_VERSION,
    upstreamCommit: TEXT_TO_CAD_UPSTREAM_COMMIT,
    runtime: runtime ? { status: "ready", path: runtime, repositoryManaged: runtime === repositoryRuntime(root) } : { status: "missing" },
    server: running ? { status: "ready", url: running.baseUrl, version: running.viewerVersion } : { status: "stopped" },
  };
}

export async function ensureCadViewer({
  root,
  fetchImpl = fetch,
  spawnImpl = nodeSpawn,
  timeoutMs = 45_000,
  runtimeDirectory = null,
} = {}) {
  const running = await discoverCadViewer({ fetchImpl, force: true });
  if (running) return { status: "ready", started: false, server: running };
  let runtime = runtimeDirectory ? path.resolve(runtimeDirectory) : await resolveCadViewerRuntime({ root });
  if (!runtime && root) {
    const installed = await installCadViewerRuntime({ root });
    if (installed.status === "ready") runtime = installed.runtime;
  }
  if (!runtime) {
    return {
      status: "unavailable",
      started: false,
      reason: `text-to-cad CAD Viewer ${TEXT_TO_CAD_VIEWER_VERSION} runtime is not installed`,
    };
  }
  const child = spawnImpl(
    "npm",
    [
      "--prefix", runtime,
      "run", "serve", "--",
      "--host", "127.0.0.1",
      "--dir", path.resolve(root),
      "--shutdown-after", "12h",
      "--json",
    ],
    { cwd: root, env: { ...process.env }, detached: true, stdio: "ignore", shell: false },
  );
  child.unref?.();
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const server = await discoverCadViewer({ fetchImpl, force: true });
    if (server) return { status: "ready", started: true, server };
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  return {
    status: "unavailable",
    started: true,
    reason: "text-to-cad CAD Viewer did not become ready",
  };
}

export function cadViewerReviewUrl(server, artifactFile) {
  const directoryRoot = String(server?.directoryRoot || server?.rootPath || "").trim();
  if (!server?.baseUrl || !path.isAbsolute(artifactFile) || !path.isAbsolute(directoryRoot)) return null;
  const relativeDirectory = path.relative(path.resolve(directoryRoot), path.dirname(path.resolve(artifactFile)));
  if (relativeDirectory === ".." || relativeDirectory.startsWith(`..${path.sep}`) || path.isAbsolute(relativeDirectory)) return null;
  const url = new URL(server.baseUrl);
  url.searchParams.set("dir", (relativeDirectory || ".").split(path.sep).join("/"));
  url.searchParams.set("file", path.basename(artifactFile));
  return url.toString();
}
