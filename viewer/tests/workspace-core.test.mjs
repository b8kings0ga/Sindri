import assert from "node:assert/strict";
import crypto from "node:crypto";
import { mkdtemp, mkdir, readFile, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { createArtifactVerifier, printedPartForRoute, readWorkspaceProject, resolveCadReviewBundle, resolveRegisteredArtifact, siteCaptureFileForRoute } from "../server/workspace-core.mjs";

function record(module, type, relativePath, bytes) {
  return {
    id: `artifact-${crypto.createHash("sha256").update(`${module}:${type}:${relativePath}`).digest("hex").slice(0, 12)}`,
    task: "structure",
    module,
    type,
    path: relativePath,
    bytes: bytes.length,
    sha256: crypto.createHash("sha256").update(bytes).digest("hex"),
  };
}

async function fixture() {
  const root = await mkdtemp(path.join(os.tmpdir(), "sindri-workspace-"));
  const projectDir = path.join(root, "projects", "stand");
  const artifactDir = path.join(root, "artifacts", "optimization");
  const candidateDir = path.join(artifactDir, "candidates", "candidate-a");
  const electronicsDir = path.join(artifactDir, "electronics");
  const siteDir = path.join(artifactDir, "site");
  await mkdir(projectDir, { recursive: true });
  await mkdir(candidateDir, { recursive: true });
  await mkdir(electronicsDir, { recursive: true });
  await mkdir(siteDir, { recursive: true });
  const instanceAssetDir = path.join(electronicsDir, "component-assets", "omron.limit", "1.0.0");
  await mkdir(instanceAssetDir, { recursive: true });
  const preview = Buffer.from("registered glb");
  const printingPreview = Buffer.from("registered project printing glb");
  await writeFile(path.join(candidateDir, "preview.glb"), preview);
  await writeFile(path.join(artifactDir, "printing-preview.glb"), printingPreview);
  const partDir = path.join(artifactDir, "parts");
  await mkdir(partDir, { recursive: true });
  const partFiles = { preview: Buffer.from("png"), step: Buffer.from("step"), stl: Buffer.from("stl") };
  for (const [format, bytes] of Object.entries(partFiles)) await writeFile(path.join(partDir, `clip.${format === "preview" ? "png" : format}`), bytes);
  const nested = (format) => ({
    path: `parts/clip.${format === "preview" ? "png" : format}`,
    bytes: partFiles[format].length,
    sha256: crypto.createHash("sha256").update(partFiles[format]).digest("hex"),
  });
  const kit = Buffer.from(JSON.stringify({ parts: [{ id: "clip", quantity: 2, interface: "cable", dimensions_mm: [1, 2, 3], files: { preview: nested("preview"), step: nested("step"), stl: nested("stl") } }] }));
  await writeFile(path.join(artifactDir, "kit.json"), kit);
  const optimization = Buffer.from(JSON.stringify({
    recommended_candidate_id: "candidate-a",
    request: { envelope: { width_mm: 1, depth_mm: 1, height_mm: 1 } },
    candidates: [{
      id: "candidate-a", status: "UNVERIFIED", profile_id: "3030-demo", profile_series: "3030",
      estimated_cost_cny: 10, estimated_mass_kg: 1, part_count: 3, members: [], joints: [],
      screening: { failures: [] }, printed_connector_requirements: [], blockers: ["unverified"],
      preview_path: "candidates/candidate-a/preview.glb",
    }],
  }));
  await writeFile(path.join(artifactDir, "optimization.json"), optimization);
  const assembly = Buffer.from(JSON.stringify({
    candidate_id: "candidate-a",
    steps: [{ id: "assemble", title: "Assemble registered parts", depends_on: [], member_ids: [] }],
  }));
  await writeFile(path.join(artifactDir, "assembly.json"), assembly);
  const extrusionNesting = Buffer.from(JSON.stringify({ bar_count: 3, utilization: 0.82 }));
  const panelLayout = Buffer.from(JSON.stringify({ sheet_count: 2, utilization: 0.67 }));
  const structureProcurement = Buffer.from(JSON.stringify({ status: "SPECIFICATION_ONLY", items: [] }));
  await writeFile(path.join(artifactDir, "extrusion-nesting.json"), extrusionNesting);
  await writeFile(path.join(artifactDir, "panel-layout.json"), panelLayout);
  await writeFile(path.join(artifactDir, "procurement.json"), structureProcurement);
  const limitAppearance = Buffer.from("real switch image");
  const limitPins = Buffer.from(JSON.stringify({ width: 1, height: 1, pins: [{ name: "COM", x: 0.1, y: 0.5 }, { name: "NC", x: 0.9, y: 0.5 }] }));
  await writeFile(path.join(instanceAssetDir, "appearance.webp"), limitAppearance);
  await writeFile(path.join(instanceAssetDir, "pins.json"), limitPins);
  const placement = { title: "Rear placement", coordinateSystem: { units: "mm", width: 100, height: 60 }, points: [{ id: "P1", x: 10, y: 20 }] };
  const electronicsConfig = Buffer.from(JSON.stringify({ schemaVersion: 1, id: "stand-circuit", diagram: "diagram.json", viewer: {
    name: "Stand circuit", placement, boards: {}, instances: { limit: { assetRef: "omron.limit@1.0.0", asset: "component-assets/omron.limit/1.0.0/appearance.webp", geometry: "component-assets/omron.limit/1.0.0/pins.json" } },
    instanceSizes: { limit: { width: 100, height: 70 } }, wiring: {},
  } }));
  const electronicsDiagram = Buffer.from(JSON.stringify({ parts: [{ id: "limit", type: "wokwi-pushbutton", left: 10, top: 20, attrs: {} }], connections: [] }));
  const electronicsBom = Buffer.from(JSON.stringify({ status: "DESIGNED_UNVERIFIED", components: [{ id: "controller" }] }));
  const electronicsValidation = Buffer.from(JSON.stringify({ status: "DESIGNED_UNVERIFIED", checks: { connected: true } }));
  await writeFile(path.join(electronicsDir, "electronics-viewer.json"), electronicsConfig);
  await writeFile(path.join(electronicsDir, "diagram.json"), electronicsDiagram);
  await writeFile(path.join(electronicsDir, "bom.json"), electronicsBom);
  await writeFile(path.join(electronicsDir, "validation.json"), electronicsValidation);
  const childRecord = (name, bytes) => ({ path: name, bytes: bytes.length, sha256: crypto.createHash("sha256").update(bytes).digest("hex") });
  const electronicsBundle = Buffer.from(JSON.stringify({ files: [
    childRecord("electronics-viewer.json", electronicsConfig), childRecord("diagram.json", electronicsDiagram),
    childRecord("component-assets/omron.limit/1.0.0/appearance.webp", limitAppearance),
    childRecord("component-assets/omron.limit/1.0.0/pins.json", limitPins),
  ] }));
  await writeFile(path.join(electronicsDir, "electronics-kit.json"), electronicsBundle);
  const captureId = "00000000-0000-0000-0000-000000000001";
  const captureDir = path.join(projectDir, "captures", `${captureId}.sindriscan`);
  await mkdir(path.join(captureDir, "frames"), { recursive: true });
  const rawVideo = Buffer.from("raw site video"), rawPreview = Buffer.from("raw preview");
  await writeFile(path.join(captureDir, "video.mov"), rawVideo); await writeFile(path.join(captureDir, "frames", "first.jpg"), rawPreview);
  const rawRecord = (name, bytes) => ({ path: name, bytes: bytes.length, sha256: crypto.createHash("sha256").update(bytes).digest("hex"), mediaType: "application/octet-stream" });
  const captureManifest = Buffer.from(JSON.stringify({ captureId, files: [rawRecord("video.mov", rawVideo), rawRecord("frames/first.jpg", rawPreview)] }));
  await writeFile(path.join(captureDir, "manifest.json"), captureManifest);
  const siteSpace = Buffer.from(`schema_version: "1.0"\ncapture_id: ${captureId}\nunits: mm\nstatus: SCANNED_UNVERIFIED\nrequired_confirmations: []\n`);
  const siteModel = Buffer.from("site glb"), siteCoverage = Buffer.from(JSON.stringify({ coverage_score: 0.8 })), siteValidation = Buffer.from(JSON.stringify({ manufacturing_status: "UNVERIFIED_DO_NOT_ORDER" }));
  const siteEvidence = Buffer.from(JSON.stringify({ capture_sha256: crypto.createHash("sha256").update(captureManifest).digest("hex"), video: "video.mov", preview: "frames/first.jpg", files: [rawRecord("video.mov", rawVideo), rawRecord("frames/first.jpg", rawPreview)] }));
  for (const [name, bytes] of [["space.sindri.yaml", siteSpace], ["site.glb", siteModel], ["coverage.json", siteCoverage], ["validation.json", siteValidation], ["evidence.json", siteEvidence]]) await writeFile(path.join(siteDir, name), bytes);
  const artifacts = [
    record("engineering.structure-planning", "optimization.structure_json", "artifacts/optimization/optimization.json", optimization),
    record("engineering.structure-planning", "preview.structure_glb", "artifacts/optimization/candidates/candidate-a/preview.glb", preview),
    record("engineering.structure-planning", "assembly.structure_json", "artifacts/optimization/assembly.json", assembly),
    record("engineering.structure-planning", "nesting.extrusion_json", "artifacts/optimization/extrusion-nesting.json", extrusionNesting),
    record("engineering.structure-planning", "layout.panel_json", "artifacts/optimization/panel-layout.json", panelLayout),
    record("engineering.structure-planning", "procurement.structure_json", "artifacts/optimization/procurement.json", structureProcurement),
    record("manufacturing.3d-printing", "preview.glb", "artifacts/optimization/printing-preview.glb", printingPreview),
    record("manufacturing.3d-printing", "manifest.printed_kit", "artifacts/optimization/kit.json", kit),
    record("engineering.electronics-planning", "bom.electronics_json", "artifacts/optimization/electronics/bom.json", electronicsBom),
    record("engineering.electronics-planning", "viewer.electronics_json", "artifacts/optimization/electronics/electronics-viewer.json", electronicsConfig),
    record("engineering.electronics-planning", "bundle.electronics", "artifacts/optimization/electronics/electronics-kit.json", electronicsBundle),
    record("engineering.electronics-planning", "validation.electronics", "artifacts/optimization/electronics/validation.json", electronicsValidation),
    record("engineering.space-reconstruction", "space.site_yaml", "artifacts/optimization/site/space.sindri.yaml", siteSpace),
    record("engineering.space-reconstruction", "model.site_glb", "artifacts/optimization/site/site.glb", siteModel),
    record("engineering.space-reconstruction", "coverage.site_json", "artifacts/optimization/site/coverage.json", siteCoverage),
    record("engineering.space-reconstruction", "validation.site_json", "artifacts/optimization/site/validation.json", siteValidation),
    record("engineering.space-reconstruction", "evidence.site_index", "artifacts/optimization/site/evidence.json", siteEvidence),
  ];
  await writeFile(path.join(projectDir, "project.json"), JSON.stringify({
    id: "stand", prompt: "Build a stand", title: "Stand", objective: "Hold equipment", status: "active",
    successCriteria: ["Holds equipment"], constraints: { loadKg: 10 }, assumptions: ["Indoor use"],
    openQuestions: ["Which finish?"], decisions: [{ id: "decision-0001", decision: "Use T-slot" }],
    updatedAt: "2026-07-18T00:00:00.000Z", site: { captureId, status: "UNVERIFIED_DO_NOT_ORDER" }, tasks: [], artifacts,
  }));
  return { root, projectsDir: path.join(root, "projects"), artifactDir, artifacts, placement };
}

test("workspace exposes only registered structure candidates with matching hashes", async () => {
  const value = await fixture();
  const workspace = await readWorkspaceProject({ workspaceRoot: value.root, projectsDir: value.projectsDir, preferred: "stand" });
  assert.equal(workspace.structure.status, "ready");
  assert.equal(workspace.structure.candidates[0].preview.status, "ready");
  assert.match(workspace.structure.candidates[0].preview.url, /candidate-a/);
  assert.match(workspace.structure.candidates[0].preview.url, /project=stand/);
  assert.match(workspace.structure.candidates[0].preview.url, /sha=[a-f0-9]{16}/);
  assert.equal(workspace.structure.assembly.status, "ready");
  assert.equal(workspace.structure.assembly.steps[0].id, "assemble");
  assert.equal(workspace.structure.fabrication.status, "ready");
  assert.equal(workspace.structure.fabrication.stockBars, 3);
  assert.equal(workspace.structure.fabrication.panelSheets, 2);
  assert.equal(workspace.structure.fabrication.procurementStatus, "SPECIFICATION_ONLY");
  assert.equal(workspace.prompt, "Build a stand");
  assert.deepEqual(workspace.successCriteria, ["Holds equipment"]);
  assert.deepEqual(workspace.constraints, { loadKg: 10 });
  assert.equal(workspace.decisions.length, 1);
  assert.equal(workspace.printing.status, "ready");
  assert.match(workspace.printing.url, /printing-preview\?project=stand/);
  assert.equal(workspace.printing.parts.length, 1);
  assert.equal(workspace.printing.parts[0].status, "ready");
  assert.equal(workspace.electronics.status, "ready");
  assert.equal(workspace.electronics.viewer.status, "ready");
  assert.equal(workspace.electronics.viewer.instances.limit.assetRef, "omron.limit@1.0.0");
  assert.deepEqual(workspace.electronics.viewer.instances.limit.geometry.pins, { COM: { x: 0.1, y: 0.5 }, NC: { x: 0.9, y: 0.5 } });
  assert.deepEqual(workspace.electronics.viewer.config.instanceSizes.limit, { width: 100, height: 70 });
  assert.deepEqual(workspace.electronics.viewer.config.placement, value.placement);
  assert.equal(workspace.electronics.components[0].id, "controller");
  assert.equal(workspace.site.status, "ready");
  assert.equal(workspace.site.manufacturingStatus, "UNVERIFIED_DO_NOT_ORDER");
  const siteVideo = await siteCaptureFileForRoute({ workspace, workspaceRoot: value.root, relativePath: "video.mov" });
  assert.equal((await readFile(siteVideo.file)).toString(), "raw site video");
  assert.equal(workspace.downloads.length, value.artifacts.length);
  const part = await printedPartForRoute({ workspace, workspaceRoot: value.root, partId: "clip", format: "stl" });
  assert.equal((await readFile(part.file)).toString(), "stl");
});

test("workspace exposes an explicit empty site when the project has no capture", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "sindri-workspace-empty-site-"));
  const projectsDir = path.join(root, "projects");
  const projectDir = path.join(projectsDir, "photo-frame");
  await mkdir(projectDir, { recursive: true });
  await writeFile(path.join(projectDir, "project.json"), JSON.stringify({
    id: "photo-frame",
    title: "Photo frame",
    prompt: "Show photos",
    objective: "Display local photos",
    status: "GENERATED_UNVERIFIED",
    artifacts: [],
  }));

  const workspace = await readWorkspaceProject({ workspaceRoot: root, projectsDir, preferred: "photo-frame" });
  assert.deepEqual(workspace.site, { status: "empty" });
});

test("firmware panel verifies every nested artifact and rejects stale HIL evidence", async (context) => {
  const root = await mkdtemp(path.join(os.tmpdir(), "sindri-workspace-firmware-")); context.after(() => import("node:fs/promises").then(({ rm }) => rm(root, { recursive: true, force: true })));
  const projectsDir = path.join(root, "projects"), projectDir = path.join(projectsDir, "firmware-rig"), fwDir = path.join(root, "artifacts", "firmware");
  await mkdir(projectDir, { recursive: true }); await mkdir(fwDir, { recursive: true });
  const files = {
    "firmware.merged.bin": Buffer.from("merged"), "firmware.bin": Buffer.from("app"), "partitions.bin": Buffer.from("parts"),
    "firmware.elf": Buffer.from("elf"), "firmware.map": Buffer.from("map"), "source-lock.json": Buffer.from('{"schemaVersion":1}'),
    "test-contract.json": Buffer.from('{"schemaVersion":1,"tests":[{"id":"gpio","op":"gpio.loop"}]}'),
    "build-report.json": Buffer.from('{"schemaVersion":1,"toolchain":{"version":"1.3.1"},"offline":true}'),
  };
  for (const [name, bytes] of Object.entries(files)) await writeFile(path.join(fwDir, name), bytes);
  const nested = (name) => ({ path: name, bytes: files[name].length, sha256: crypto.createHash("sha256").update(files[name]).digest("hex") });
  const artifactsIndex = { mergedBin: nested("firmware.merged.bin"), applicationBin: nested("firmware.bin"), partitionsBin: nested("partitions.bin"), elf: nested("firmware.elf"), map: nested("firmware.map"), sourceLock: nested("source-lock.json"), testContract: nested("test-contract.json"), buildReport: nested("build-report.json") };
  const manifestBytes = Buffer.from(JSON.stringify({ schemaVersion: 1, status: "BUILT_UNFLASHED", boardAssetRef: "espressif.test@1.0.0", platform: "esp32:esp32@3.3.11", fqbn: "esp32:esp32:esp32s3", firmwareSha256: artifactsIndex.mergedBin.sha256, testContractSha256: artifactsIndex.testContract.sha256, artifacts: artifactsIndex }));
  await writeFile(path.join(fwDir, "firmware-manifest.json"), manifestBytes);
  const typeByName = { "firmware.merged.bin": "firmware.merged_bin", "firmware.bin": "firmware.application_bin", "partitions.bin": "firmware.partitions_bin", "firmware.elf": "firmware.elf", "firmware.map": "firmware.map", "source-lock.json": "lock.firmware_source", "test-contract.json": "contract.firmware_test", "build-report.json": "report.firmware_build" };
  const artifacts = [record("engineering.firmware", "manifest.firmware", "artifacts/firmware/firmware-manifest.json", manifestBytes), ...Object.entries(files).map(([name, bytes]) => record("engineering.firmware", typeByName[name], `artifacts/firmware/${name}`, bytes))];
  await writeFile(path.join(projectDir, "project.json"), JSON.stringify({ id: "firmware-rig", title: "Firmware rig", objective: "Test", artifacts }));
  let workspace = await readWorkspaceProject({ workspaceRoot: root, projectsDir, preferred: "firmware-rig" });
  assert.equal(workspace.firmware.status, "ready"); assert.equal(workspace.firmware.tests[0].id, "gpio");
  await writeFile(path.join(fwDir, "firmware.bin"), "changed");
  workspace = await readWorkspaceProject({ workspaceRoot: root, projectsDir, preferred: "firmware-rig" });
  assert.equal(workspace.firmware.status, "error"); assert.match(workspace.firmware.error, /byte size changed|SHA-256 changed|integrity|Nested artifact/);
});

test("changed assembly evidence is rejected without hiding the registered 3D concept", async () => {
  const value = await fixture();
  await writeFile(path.join(value.artifactDir, "assembly.json"), "changed");
  const workspace = await readWorkspaceProject({ workspaceRoot: value.root, projectsDir: value.projectsDir, preferred: "stand" });
  assert.equal(workspace.structure.status, "ready");
  assert.equal(workspace.structure.assembly.status, "error");
  assert.match(workspace.structure.assembly.error, /byte size changed|SHA-256 changed/);
});

test("changed fabrication evidence is reported without hiding structure geometry", async () => {
  const value = await fixture();
  await writeFile(path.join(value.artifactDir, "panel-layout.json"), "changed");
  const workspace = await readWorkspaceProject({ workspaceRoot: value.root, projectsDir: value.projectsDir, preferred: "stand" });
  assert.equal(workspace.structure.status, "ready");
  assert.equal(workspace.structure.fabrication.status, "error");
  assert.match(workspace.structure.fabrication.error, /byte size changed|SHA-256 changed/);
});

test("hash and byte changes produce an explicit viewer error", async () => {
  const value = await fixture();
  await writeFile(path.join(value.artifactDir, "optimization.json"), "changed");
  const workspace = await readWorkspaceProject({ workspaceRoot: value.root, projectsDir: value.projectsDir, preferred: "stand" });
  assert.equal(workspace.structure.status, "error");
  assert.match(workspace.structure.error, /byte size changed|SHA-256 changed/);
});

test("artifact resolver rejects path traversal even when the external file exists", async () => {
  const value = await fixture();
  const bytes = await readFile(path.join(value.artifactDir, "optimization.json"));
  await assert.rejects(
    resolveRegisteredArtifact(value.root, record("engineering.structure-planning", "optimization.structure_json", "../outside.json", bytes)),
    /escapes repository/,
  );
});

test("request-scoped artifact verifier coalesces duplicate top-level and nested hash checks", async () => {
  let registeredCalls = 0;
  let nestedCalls = 0;
  const artifact = { path: "artifacts/model.step", bytes: 4, sha256: "a".repeat(64) };
  const child = { path: "parts/clip.stl", bytes: 3, sha256: "b".repeat(64) };
  const verifier = createArtifactVerifier("/workspace", {
    resolveRegisteredImpl: async (_root, value) => { registeredCalls += 1; return { file: value.path }; },
    resolveNestedImpl: async (_root, parent, value) => { nestedCalls += 1; return { file: `${parent}/${value.path}` }; },
  });

  const [registeredA, registeredB, nestedA, nestedB] = await Promise.all([
    verifier.resolveRegistered(artifact),
    verifier.resolveRegistered({ ...artifact }),
    verifier.resolveNested("/workspace/kit.json", child),
    verifier.resolveNested("/workspace/kit.json", { ...child }),
  ]);

  assert.equal(registeredCalls, 1);
  assert.equal(nestedCalls, 1);
  assert.deepEqual(registeredA, registeredB);
  assert.deepEqual(nestedA, nestedB);
});

test("CAD workbench handoff requires an atomic STEP topology and inspection bundle", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "sindri-cad-review-"));
  const output = path.join(root, "cad");
  await mkdir(output, { recursive: true });
  const stepBytes = Buffer.from("step");
  const topologyBytes = Buffer.from("topology");
  const inspectionBytes = Buffer.from("inspection");
  await writeFile(path.join(output, "model.step"), stepBytes);
  await writeFile(path.join(output, ".model.step.glb"), topologyBytes);
  await writeFile(path.join(output, "inspection.json"), inspectionBytes);
  const step = record("engineering.cad", "cad.step", "cad/model.step", stepBytes);
  const topology = record("engineering.cad", "topology.cad_glb", "cad/.model.step.glb", topologyBytes);
  const inspection = record("engineering.cad", "inspection.cad", "cad/inspection.json", inspectionBytes);
  const manifestBytes = Buffer.from(JSON.stringify({
    schemaVersion: 1,
    generator: { cadpy: "0.3.11" },
    geometry: { topologySchemaVersion: 2 },
    validation: { sourceHashMatched: true, partLabelsMatched: true },
    artifacts: {
      step: { path: step.path, bytes: step.bytes, sha256: step.sha256 },
      topologyGlb: { path: topology.path, bytes: topology.bytes, sha256: topology.sha256 },
      inspection: { path: inspection.path, bytes: inspection.bytes, sha256: inspection.sha256 },
    },
  }));
  await writeFile(path.join(output, "cad-manifest.json"), manifestBytes);
  const manifest = record("engineering.cad", "manifest.cad", "cad/cad-manifest.json", manifestBytes);
  const bundle = await resolveCadReviewBundle({ workspaceRoot: root, step, topology, manifest, inspection });
  assert.equal(bundle.evidenceCount, 4);
  assert.match(bundle.evidenceSha256, /^[a-f0-9]{64}$/);
  await writeFile(path.join(output, ".model.step.glb"), "changed");
  await assert.rejects(resolveCadReviewBundle({ workspaceRoot: root, step, topology, manifest, inspection }), /byte size changed|SHA-256 changed/);
});

test("printed kit child hash changes produce a per-part error", async () => {
  const value = await fixture();
  await writeFile(path.join(value.artifactDir, "parts", "clip.stl"), "changed");
  const workspace = await readWorkspaceProject({ workspaceRoot: value.root, projectsDir: value.projectsDir, preferred: "stand" });
  assert.equal(workspace.printing.parts[0].status, "error");
  assert.match(workspace.printing.parts[0].error, /byte size changed|SHA-256 changed/);
});

test("native electronics viewer rejects a changed nested circuit file", async () => {
  const value = await fixture();
  await writeFile(path.join(value.artifactDir, "electronics", "diagram.json"), "changed");
  const workspace = await readWorkspaceProject({ workspaceRoot: value.root, projectsDir: value.projectsDir, preferred: "stand" });
  assert.equal(workspace.electronics.status, "ready");
  assert.equal(workspace.electronics.viewer.status, "error");
  assert.match(workspace.electronics.viewer.error, /byte size changed|SHA-256 changed/);
});
