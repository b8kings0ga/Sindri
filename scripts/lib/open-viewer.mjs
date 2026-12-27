import fsp from "node:fs/promises";
import path from "node:path";
import { spawn as nodeSpawn } from "node:child_process";
import { ensureCadViewer } from "./cad-viewer-runtime.mjs";

const slugPattern = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

async function reachable(url) {
  try {
    const response = await fetch(url, { signal: AbortSignal.timeout(800) });
    return response.ok;
  } catch {
    return false;
  }
}

export async function discoverProductViewer(fetchImpl = fetch) {
  const results = await Promise.all(Array.from({ length: 11 }, async (_, index) => {
    const url = `http://localhost:${3000 + index}/`;
    try {
      const response = await fetchImpl(url, { signal: AbortSignal.timeout(800) });
      return response.ok && /<title>Sindri Product Viewer<\/title>/.test(await response.text()) ? url : null;
    } catch {
      return null;
    }
  }));
  return results.find(Boolean) ?? null;
}

export async function listViewerProjects({ root }) {
  const directory = path.join(root, "projects");
  const entries = await fsp.readdir(directory, { withFileTypes: true }).catch((error) => {
    if (error.code === "ENOENT") return [];
    throw error;
  });
  const projects = [];
  for (const entry of entries) {
    if (!entry.isDirectory() || !slugPattern.test(entry.name)) continue;
    try {
      const document = JSON.parse(await fsp.readFile(path.join(directory, entry.name, "project.json"), "utf8"));
      projects.push({
        id: entry.name,
        title: String(document.title || entry.name),
        updatedAt: String(document.updatedAt || document.createdAt || ""),
      });
    } catch {
      // A directory without a readable Viewer document is not an openable project.
    }
  }
  return projects.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt) || left.id.localeCompare(right.id));
}

export async function selectViewerProject({ root, requested }) {
  const projects = await listViewerProjects({ root });
  if (requested) {
    if (!slugPattern.test(requested)) throw new Error("project slug must use lowercase kebab-case");
    const match = projects.find((project) => project.id === requested);
    if (!match) throw new Error(`unknown Viewer project: ${requested}`);
    return match;
  }
  if (!projects.length) throw new Error("no Viewer projects found under projects/");
  return projects[0];
}

function browserCommand(url) {
  if (process.platform === "darwin") return ["open", url];
  if (process.platform === "win32") return ["cmd", "/c", "start", "", url];
  return ["xdg-open", url];
}

export async function openViewer({
  root,
  requested,
  noBrowser = false,
  spawnImpl = nodeSpawn,
  timeoutMs = 45_000,
}) {
  const project = await selectViewerProject({ root, requested });
  let viewerUrl = await discoverProductViewer();
  let started = false;
  const running = await reachable("http://127.0.0.1:8789/api/state") && viewerUrl;
  if (!running) {
    const child = spawnImpl("npm", ["run", "viewer:dev"], {
      cwd: root,
      env: { ...process.env, SINDRI_PROJECT: project.id },
      detached: true,
      stdio: "ignore",
      shell: false,
    });
    child.unref?.();
    started = true;
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      viewerUrl = await discoverProductViewer();
      if (await reachable("http://127.0.0.1:8789/api/state") && viewerUrl) break;
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
    if (!viewerUrl || !(await reachable("http://127.0.0.1:8789/api/state"))) {
      throw new Error("Viewer did not become ready; run npm run viewer:dev to inspect startup output");
    }
  }
  const url = `${viewerUrl}?project=${encodeURIComponent(project.id)}`;
  const cadViewer = await ensureCadViewer({ root, spawnImpl, timeoutMs });
  if (!noBrowser) {
    const [command, ...args] = browserCommand(url);
    const browser = spawnImpl(command, args, { cwd: root, detached: true, stdio: "ignore", shell: false });
    browser.unref?.();
  }
  return { project, url, started, cadViewer };
}
