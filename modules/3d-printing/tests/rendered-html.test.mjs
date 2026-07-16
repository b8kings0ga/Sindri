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

test("server-renders only the live model viewer shell", async () => {
  const response = await render();
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type") ?? "", /^text\/html\b/i);

  const html = await response.text();
  assert.match(html, /<title>Sindri — 3D Printing<\/title>/i);
  assert.match(html, /等待模型/);
  assert.match(html, /尺寸 X/);
  assert.match(html, /几何检查/);
  assert.match(html, /A1 MINI · 180 × 180/);
  assert.match(html, /打印验证/);
  assert.doesNotMatch(html, /class="topbar"|history-panel|VERSION HISTORY|活动日志|AGENT CONTROL|\$formlab-agentcad|直接建模|生成新版本|已交给 Codex/);
});

test("keeps nested Codex execution out of the local control plane", async () => {
  const [page, server] = await Promise.all([
    readFile(new URL("../app/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../server/local-cad-server.mjs", import.meta.url), "utf8"),
  ]);

  assert.match(page, /EventSource/);
  assert.doesNotMatch(page, /topbar|history-panel|VERSION HISTORY|活动日志|AGENT CONTROL|\$formlab-agentcad|api\/generate|生成新版本|已交给 Codex/);
  assert.match(server, /api\/publish/);
  assert.match(server, /publishModel/);
  assert.doesNotMatch(server, /codex exec|describeCodexLine|api\/generate/);
});
