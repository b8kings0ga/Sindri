import assert from "node:assert/strict";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import {
  cadViewerReviewUrl,
  discoverCadViewer,
  ensureCadViewer,
  installCadViewerRuntime,
  resolveCadViewerRuntime,
} from "../scripts/lib/cad-viewer-runtime.mjs";

function responseFor(port, readyPort) {
  if (port !== readyPort) return { ok: false, json: async () => ({}) };
  return {
    ok: true,
    json: async () => ({
      app: "cad-viewer",
      dynamicRoot: true,
      viewerVersion: "0.3.11",
      directoryRoot: "/repo",
    }),
  };
}

test("discovers only the pinned dynamic text-to-cad Viewer and builds an exact STEP review URL", async () => {
  const fetchImpl = async (value) => responseFor(Number(new URL(value).port), 4182);
  const server = await discoverCadViewer({ fetchImpl, force: true });
  assert.equal(server.port, 4182);
  assert.equal(
    cadViewerReviewUrl(server, "/repo/output folder/model.step"),
    "http://127.0.0.1:4182/?dir=output+folder&file=model.step",
  );
  assert.equal(cadViewerReviewUrl(server, "/outside/model.step"), null);
});

test("stops discovery after the default CAD Viewer port succeeds", async () => {
  const probes = [];
  const fetchImpl = async (value) => {
    const port = Number(new URL(value).port);
    probes.push(port);
    return responseFor(port, 4178);
  };
  const server = await discoverCadViewer({ fetchImpl, force: true });
  assert.equal(server.port, 4178);
  assert.deepEqual(probes, [4178]);
});

test("coalesces concurrent forced CAD Viewer discovery calls", async () => {
  let releaseProbe;
  const probeReleased = new Promise((resolve) => { releaseProbe = resolve; });
  let probes = 0;
  const fetchImpl = async (value) => {
    probes += 1;
    await probeReleased;
    return responseFor(Number(new URL(value).port), 4178);
  };

  const first = discoverCadViewer({ fetchImpl, force: true });
  const second = discoverCadViewer({ fetchImpl, force: true });
  releaseProbe();
  const [firstServer, secondServer] = await Promise.all([first, second]);

  assert.equal(probes, 1);
  assert.equal(firstServer, secondServer);
  assert.equal(firstServer.port, 4178);
});

test("resolves an explicitly configured pinned Viewer runtime", async (context) => {
  const temporary = await fsp.mkdtemp(path.join(os.tmpdir(), "sindri-cad-viewer-runtime-"));
  context.after(() => fsp.rm(temporary, { recursive: true, force: true }));
  await fsp.writeFile(path.join(temporary, "package.json"), JSON.stringify({ version: "0.3.11" }));
  assert.equal(
    await resolveCadViewerRuntime({ env: { SINDRI_CAD_VIEWER_RUNTIME: temporary }, homeDir: path.join(temporary, "home") }),
    temporary,
  );
});

test("materializes the pinned Viewer into the repository runtime cache", async (context) => {
  const temporary = await fsp.mkdtemp(path.join(os.tmpdir(), "sindri-cad-viewer-install-"));
  context.after(() => fsp.rm(temporary, { recursive: true, force: true }));
  const source = path.join(temporary, "source");
  const root = path.join(temporary, "repo");
  await fsp.mkdir(source, { recursive: true });
  await fsp.writeFile(path.join(source, "package.json"), JSON.stringify({ version: "0.3.11" }));
  await fsp.writeFile(path.join(source, "server.mjs"), "export default true;\n");
  const result = await installCadViewerRuntime({ root, env: { SINDRI_CAD_VIEWER_RUNTIME: source }, homeDir: path.join(temporary, "home") });
  assert.equal(result.status, "ready");
  assert.equal(result.installed, true);
  assert.equal(await resolveCadViewerRuntime({ root, env: {}, homeDir: path.join(temporary, "home") }), result.runtime);
  assert.equal(await fsp.readFile(path.join(result.runtime, "server.mjs"), "utf8"), "export default true;\n");
});

test("starts the pinned runtime when no reusable Viewer is available", async () => {
  let started = false;
  const calls = [];
  const fetchImpl = async (value) => responseFor(Number(new URL(value).port), started ? 4178 : -1);
  const result = await ensureCadViewer({
    root: "/repo",
    runtimeDirectory: "/runtime",
    fetchImpl,
    timeoutMs: 1_000,
    spawnImpl(command, args, options) {
      calls.push({ command, args, options });
      started = true;
      return { unref() {} };
    },
  });
  assert.equal(result.status, "ready");
  assert.equal(result.started, true);
  assert.equal(result.server.port, 4178);
  assert.deepEqual(calls[0].args.slice(0, 5), ["--prefix", "/runtime", "run", "serve", "--"]);
  assert.equal(calls[0].options.shell, false);
});
