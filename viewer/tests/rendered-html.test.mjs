import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

async function render() {
  const workerUrl = new URL("../dist/server/index.js", import.meta.url);
  workerUrl.searchParams.set("test", `${process.pid}-${Date.now()}`);
  const { default: server } = await import(workerUrl.href);
  const request = new Request("http://localhost/", {
    headers: { accept: "text/html" },
  });

  if (typeof server === "function") {
    return server(request);
  }

  return server.fetch(
    request,
    { ASSETS: { fetch: async () => new Response("Not found", { status: 404 }) } },
    { waitUntil() {}, passThroughOnException() {} },
  );
}

test("server-renders the six-tab full-screen product viewer", async () => {
  const response = await render();
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type") ?? "", /^text\/html\b/i);

  const html = await response.text();
  assert.match(html, /<title>Sindri Product Viewer<\/title>/i);
  assert.match(html, /总览/);
  assert.match(html, /现场空间/);
  assert.match(html, /整体工程/);
  assert.match(html, /元器件/);
  assert.match(html, /3D 打印/);
  assert.match(html, /装配与文件/);
  assert.match(html, /class="product-dock"/);
  assert.doesNotMatch(html, /<header|workspace-header|brand-block|project-status|class="topbar"|history-panel|VERSION HISTORY|活动日志|AGENT CONTROL|\$formlab-agentcad/);
});

test("keeps nested Codex execution out of the local control plane", async () => {
  const [page, femReport, siteWorkspace, server, workspaceCore] = await Promise.all([
    readFile(new URL("../app/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/components/FemReport.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/components/SiteWorkspace.tsx", import.meta.url), "utf8"),
    readFile(new URL("../server/viewer-server.mjs", import.meta.url), "utf8"),
    readFile(new URL("../server/workspace-core.mjs", import.meta.url), "utf8"),
  ]);

  assert.match(page, /workspace\.fem/);
  assert.match(page, /workspace\.structure/);
  assert.match(page, /workspace\.site/);
  assert.match(page, /CircuitViewer/);
  assert.match(page, /FemReport/);
  assert.match(page, /plate-grid/);
  assert.match(page, /visibilitychange/);
  assert.match(page, /15_000/);
  assert.doesNotMatch(page, /target="sindri-cad-viewer"/);
  assert.match(femReport, /fem-candidate-warning/);
  assert.match(femReport, /当前 FEM 不属于所选候选/);
  assert.match(siteWorkspace, /props\.site \?\? EMPTY_SITE/);
  assert.doesNotMatch(page, /<iframe|iframe/);
  assert.match(server, /readWorkspaceProject/);
  assert.match(server, /createWorkspaceCache/);
  assert.doesNotMatch(server, /workspace\/fem-report|api\/events/);
  assert.match(server, /workspace\/structure-preview/);
  assert.match(server, /workspace\/site-model/);
  assert.match(server, /api\/scan\/pair/);
  assert.match(server, /api\/site\/confirm/);
  assert.match(server, /workspace\/printed-part/);
  assert.match(server, /workspace\/artifact/);
  assert.match(server, /api\/electronics\/calibrate/);
  assert.match(server, /"asset", "calibrate"/);
  assert.match(workspaceCore, /createHash\("sha256"\)/);
  assert.match(workspaceCore, /createArtifactVerifier/);
  assert.doesNotMatch(workspaceCore, /project-assets/);
  assert.doesNotMatch(page, /workspace-header|brand-block|project-status|topbar|history-panel|VERSION HISTORY|活动日志|AGENT CONTROL|\$formlab-agentcad|api\/generate|生成新版本|已交给 Codex/);
  assert.doesNotMatch(server, /api\/publish|publishModel|printPipeline|codex exec|describeCodexLine|api\/generate/);
});
