#!/usr/bin/env node
import { spawn as nodeSpawn } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
import QRCode from "qrcode";
import { commandWorkingDirectory, defaultRoot, findModule, loadModules } from "./lib/modules.mjs";
import { openViewer } from "./lib/open-viewer.mjs";
import { doctorCadViewer, installCadViewerRuntime } from "./lib/cad-viewer-runtime.mjs";
import { compileProduct } from "./lib/product-compiler.mjs";
import { copyCapturePackage, createScanIngestServer } from "./lib/scan-ingest.mjs";

const usage = `Usage:
  npm run sindri -- open [project] [--no-browser]
  npm run sindri -- build <project> [--open] [--no-browser]
  npm run sindri -- plan <project>
  npm run sindri -- generate <project>
  npm run sindri -- scan pair <project>
  npm run sindri -- scan import <project> <capture.sindriscan>
  npm run sindri -- scan reconstruct <project> <capture-id>
  npm run sindri -- asset search <requirements-json-or-file>
  npm run sindri -- asset show <asset-id[@revision]>
  npm run sindri -- asset validate
  npm run sindri -- asset acquire <source-spec.json>
  npm run sindri -- asset refresh <asset-id[@revision]> <source-spec.json>
  npm run sindri -- asset calibrate <asset-id@revision> <calibration.json>
  npm run sindri -- asset compare <asset-ref> <asset-ref> [...] [--domain mechanical]
  npm run sindri -- asset coverage <assembly-or-requirements.yaml>
  npm run sindri -- asset parse-page <https-product-page> [--match filename-fragment]
  npm run sindri -- asset provider-search <query>
  npm run sindri -- asset provider-acquire <exact-step.parts-id> [--asset-id id] [--revision semver]
  npm run sindri -- asset list --domain mechanical
  npm run sindri -- asset search <requirements-json-or-file> --domain mechanical
  npm run sindri -- preset list
  npm run sindri -- preset search <requirements-json-or-file>
  npm run sindri -- preset show <preset-id[@revision]>
  npm run sindri -- preset validate
  npm run sindri -- module list [--json]
  npm run sindri -- module show <module-id>
  npm run sindri -- module validate
  npm run sindri -- doctor cad-viewer [--install]
  npm run sindri -- tool run <module-id> <command> -- [args]

Sindri exposes tools and a unified Viewer. Product planning remains the agent's
responsibility. Sindri plans declared tool recipes before execution, and
physical commands remain inside their module safety flow.`;

function printJson(io, value) {
  io.stdout.write(`${JSON.stringify(value, null, 2)}\n`);
}

function spawnCommand(argv, options, spawnImpl = nodeSpawn) {
  return new Promise((resolve, reject) => {
    const child = spawnImpl(argv[0], argv.slice(1), { ...options, shell: false });
    child.once("error", reject);
    child.once("exit", (code, signal) => resolve({ code: code ?? 1, signal }));
  });
}

export async function runToolCommand({ root, moduleId, commandName, args = [], spawnImpl = nodeSpawn, stdio = "inherit" }) {
  const module = await findModule(moduleId, { root });
  return executeToolCommand(module, commandName, args, spawnImpl, stdio);
}

async function executeToolCommand(module, commandName, args, spawnImpl = nodeSpawn, stdio = "inherit") {
  const moduleId = module.manifest.id;
  const command = module.manifest.commands[commandName];
  if (!command) throw new Error(`unknown command: ${moduleId}.${commandName}`);
  if (command.effect === "physical") {
    throw new Error(`PHYSICAL_COMMAND_REQUIRES_MODULE_STATE_MACHINE: ${moduleId}.${commandName}`);
  }
  const argv = [...command.argv, ...args];
  const result = await spawnCommand(argv, { cwd: commandWorkingDirectory(module, command), stdio }, spawnImpl);
  return { module: moduleId, command: commandName, effect: command.effect, argv, ...result };
}

function isWithin(parent, child) {
  const relative = path.relative(parent, child);
  return relative === "" || (!relative.startsWith(`..${path.sep}`) && relative !== ".." && !path.isAbsolute(relative));
}

async function hashFile(file) {
  const hash = crypto.createHash("sha256");
  for await (const chunk of fs.createReadStream(file)) hash.update(chunk);
  return hash.digest("hex");
}

async function atomicWriteJson(file, value) {
  const temporary = `${file}.tmp-${process.pid}-${crypto.randomUUID()}`;
  try {
    await fsp.writeFile(temporary, `${JSON.stringify(value, null, 2)}\n`, { flag: "wx" });
    await fsp.rename(temporary, file);
  } finally {
    await fsp.rm(temporary, { force: true }).catch(() => {});
  }
}

const SITE_ARTIFACTS = [
  ["space.site_yaml", "space.sindri.yaml"], ["model.site_glb", "site.glb"],
  ["coverage.site_json", "coverage.json"], ["validation.site_json", "validation.json"],
  ["evidence.site_index", "evidence.json"],
];

export async function reconstructScan({ root, slug, captureId, runToolImpl = runToolCommand, clock = Date.now }) {
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug || "")) throw new Error("scan project must use lowercase kebab-case");
  if (!/^[0-9a-f-]{36}$/.test(captureId || "")) throw new Error("scan capture id is invalid");
  const projectDir = path.join(root, "projects", slug);
  const projectFile = path.join(projectDir, "project.json");
  const project = JSON.parse(await fsp.readFile(projectFile, "utf8").catch((error) => { throw new Error(`scan project is missing: ${error.message}`); }));
  const capture = path.join(projectDir, "captures", `${captureId}.sindriscan`);
  const confirmations = path.join(projectDir, "inputs", "site", "confirmations.json");
  const out = `artifacts/${slug}/${captureId}`;
  const args = [capture, "--out", out];
  if (await fsp.stat(confirmations).catch(() => null)) args.push("--confirmations", confirmations);
  const execution = await runToolImpl({ root, moduleId: "engineering.space-reconstruction", commandName: "reconstruct", args });
  if (execution.code !== 0) throw new Error(`space reconstruction exited ${execution.code}`);
  const moduleOutput = path.join(root, "modules", "space-reconstruction", out);
  const siteInputDir = path.join(projectDir, "inputs", "site");
  await fsp.mkdir(siteInputDir, { recursive: true });
  await fsp.copyFile(path.join(moduleOutput, "space.sindri.yaml"), path.join(siteInputDir, "space.sindri.yaml"));
  const now = new Date(clock()).toISOString();
  const artifacts = [];
  for (const [type, name] of SITE_ARTIFACTS) {
    const file = path.join(moduleOutput, name);
    const stat = await fsp.stat(file);
    artifacts.push({
      id: `artifact-${crypto.randomUUID()}`, task: "reconstruct-site", module: "engineering.space-reconstruction", type,
      path: path.relative(root, file).split(path.sep).join("/"), bytes: stat.size, sha256: await hashFile(file), recordedAt: now,
    });
  }
  project.artifacts = [...(project.artifacts ?? []).filter((item) => item.module !== "engineering.space-reconstruction"), ...artifacts];
  project.site = { captureId, source: `projects/${slug}/inputs/site/space.sindri.yaml`, status: JSON.parse(await fsp.readFile(path.join(moduleOutput, "validation.json"), "utf8")).manufacturing_status, reconstructedAt: now };
  project.updatedAt = now;
  await atomicWriteJson(projectFile, project);
  return { project: slug, captureId, status: project.site.status, execution, artifacts };
}

async function normalizeAssetFileArgument(root, value) {
  if (!value || path.isAbsolute(value)) return value;
  const repositoryFile = path.resolve(root, value);
  return await fsp.stat(repositoryFile).then((stat) => stat.isFile() ? repositoryFile : value).catch(() => value);
}

async function loadProjectRecipe(root, slug) {
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug || "")) throw new Error("project slug must use lowercase kebab-case");
  const projectFile = path.join(root, "projects", slug, "project.json");
  const recipeFile = path.join(root, "projects", slug, "generate.json");
  const project = JSON.parse(await fsp.readFile(projectFile, "utf8").catch((error) => { throw new Error(`Viewer project is missing or invalid: ${error.message}`); }));
  const recipe = JSON.parse(await fsp.readFile(recipeFile, "utf8").catch((error) => { throw new Error(`generation recipe is missing or invalid: ${error.message}`); }));
  if (![1, 2].includes(recipe.schemaVersion) || !Array.isArray(recipe.commands) || !Array.isArray(recipe.artifacts)) throw new Error("generation recipe must declare schemaVersion, commands and artifacts");
  return { projectFile, project, recipe };
}

export async function planProject({ root, slug, recipe: recipeOverride = null, moduleRecords = null }) {
  const recipe = recipeOverride ?? (await loadProjectRecipe(root, slug)).recipe;
  const modules = new Map((moduleRecords ?? await loadModules({ root })).map((module) => [module.manifest.id, module]));
  const ids = new Set();
  const steps = recipe.commands.map((entry, index) => {
    const id = entry.id || `step-${index + 1}`;
    if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(id)) throw new Error(`invalid generation step id: ${id}`);
    if (ids.has(id)) throw new Error(`duplicate generation step id: ${id}`);
    ids.add(id);
    const module = modules.get(entry.module);
    const command = module?.manifest.commands[entry.command];
    if (!module || !command) throw new Error(`unknown recipe tool: ${entry.module}.${entry.command}`);
    if (command.effect === "physical") throw new Error(`generation recipe cannot include physical command: ${entry.module}.${entry.command}`);
    const dependsOn = entry.dependsOn || [];
    if (!Array.isArray(dependsOn)) throw new Error(`generation step ${id} dependsOn must be an array`);
    return {
      id,
      module: entry.module,
      command: entry.command,
      effect: command.effect,
      argv: [...command.argv, ...(entry.args || [])],
      args: entry.args || [],
      dependsOn,
      acceptedExitCodes: entry.acceptedExitCodes || [0],
    };
  });
  for (const step of steps) {
    for (const dependency of step.dependsOn) {
      if (!ids.has(dependency)) throw new Error(`generation step ${step.id} has missing dependency: ${dependency}`);
      if (dependency === step.id) throw new Error(`generation step ${step.id} cannot depend on itself`);
    }
  }
  const pending = new Map(steps.map((step) => [step.id, step]));
  const ordered = [];
  while (pending.size) {
    const ready = [...pending.values()].filter((step) => step.dependsOn.every((id) => ordered.some((done) => done.id === id)));
    if (!ready.length) throw new Error("generation recipe contains a dependency cycle");
    for (const step of ready) {
      ordered.push(step);
      pending.delete(step.id);
    }
  }
  const artifacts = recipe.artifacts.map((entry) => {
    const manifest = modules.get(entry.module)?.manifest;
    if (!manifest?.artifacts.includes(entry.type)) throw new Error(`${entry.module} does not declare ${entry.type}`);
    if (path.isAbsolute(entry.path)) throw new Error("generated artifact path must be repository-relative");
    return { ...entry };
  });
  return { project: slug, revision: recipe.revision || 1, status: "planned", steps: ordered, artifacts };
}

export async function generateProject({
  root, slug, runToolImpl = runToolCommand, clock = Date.now,
  recipe: recipeOverride = null, recipePath = null, viewerProject = null, onStep,
}) {
  const startedAt = performance.now();
  const defaultProjectFile = path.join(root, "projects", slug, "project.json");
  const loaded = recipeOverride
    ? { projectFile: defaultProjectFile, project: viewerProject ?? JSON.parse(await fsp.readFile(defaultProjectFile, "utf8")), recipe: recipeOverride }
    : await loadProjectRecipe(root, slug);
  const { projectFile, project, recipe } = loaded;
  const moduleRecords = await loadModules({ root });
  const modules = new Map(moduleRecords.map((module) => [module.manifest.id, module]));
  const plan = await planProject({ root, slug, recipe, moduleRecords });
  const planMs = Math.round(performance.now() - startedAt);
  const executions = [];
  for (const step of plan.steps) {
    onStep?.({ id: step.id, status: "running" });
    const stepStartedAt = performance.now();
    try {
      const result = runToolImpl === runToolCommand
        ? await executeToolCommand(modules.get(step.module), step.command, step.args)
        : await runToolImpl({ root, moduleId: step.module, commandName: step.command, args: step.args });
      if (!step.acceptedExitCodes.includes(result.code)) throw new Error(`${step.module}.${step.command} exited ${result.code}`);
      const elapsedMs = Math.round(performance.now() - stepStartedAt);
      executions.push({ step: step.id, ...result, elapsedMs });
      onStep?.({ id: step.id, status: "completed", elapsedMs });
    } catch (error) {
      onStep?.({ id: step.id, status: "failed", elapsedMs: Math.round(performance.now() - stepStartedAt) });
      throw error;
    }
  }

  const evidenceStartedAt = performance.now();
  const canonicalRoot = await fsp.realpath(root);
  const generatedArtifacts = [];
  for (const entry of plan.artifacts) {
    const file = await fsp.realpath(path.resolve(canonicalRoot, entry.path)).catch(() => null);
    if (!file || !isWithin(canonicalRoot, file)) throw new Error(`generated artifact is missing or escapes repository: ${entry.path}`);
    const stat = await fsp.stat(file);
    if (!stat.isFile()) throw new Error(`generated artifact is not a file: ${entry.path}`);
    generatedArtifacts.push({
      task: entry.task || "safe-generation",
      module: entry.module,
      type: entry.type,
      path: path.relative(canonicalRoot, file).split(path.sep).join("/"),
      bytes: stat.size,
      sha256: await hashFile(file),
    });
  }
  const refreshedModules = new Set(recipe.commands.map((entry) => entry.module));
  project.artifacts = (project.artifacts || []).filter((artifact) => !refreshedModules.has(artifact.module));
  const now = new Date(clock()).toISOString();
  for (const artifact of generatedArtifacts) {
    project.artifacts.push({
      id: `artifact-${String(project.artifacts.length + 1).padStart(4, "0")}`,
      ...artifact,
      recordedAt: now,
    });
  }
  project.generation = { status: "generated", revision: recipe.revision || 1, plannedAt: now, generatedAt: now, recipe: recipePath ?? `projects/${slug}/generate.json`, steps: plan.steps.map(({ id, module, command, dependsOn }) => ({ id, module, command, dependsOn })), outputs: generatedArtifacts.length };
  project.updatedAt = now;
  await atomicWriteJson(projectFile, project);
  const timings = {
    planMs,
    evidenceMs: Math.round(performance.now() - evidenceStartedAt),
    generationMs: Math.round(performance.now() - startedAt),
  };
  return { project: slug, status: "generated", executions, artifacts: generatedArtifacts, timings };
}

export async function buildProduct({
  root, slug, runToolImpl = runToolCommand, open = false, noBrowser = false,
  openViewerImpl = openViewer, clock = Date.now, onStep,
}) {
  const compileStartedAt = performance.now();
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug || "")) throw new Error("project slug must use lowercase kebab-case");
  const projectFile = path.join(root, "projects", slug, "project.json");
  const existing = await fsp.readFile(projectFile, "utf8").then(JSON.parse).catch((error) => {
    if (error.code === "ENOENT") return {};
    throw error;
  });
  const compiled = await compileProduct({ root, slug, clock, previousIr: existing.productGraph ?? null });
  const compileMs = Math.round(performance.now() - compileStartedAt);
  const now = new Date(clock()).toISOString();
  const viewerProject = {
    ...existing,
    schemaVersion: existing.schemaVersion ?? 1,
    id: slug,
    prompt: compiled.document.product.prompt ?? existing.prompt ?? "",
    title: compiled.document.product.title ?? existing.title ?? slug,
    objective: compiled.document.product.objective ?? existing.objective ?? "",
    successCriteria: compiled.document.product.successCriteria ?? existing.successCriteria ?? [],
    constraints: compiled.document.product.constraints ?? existing.constraints ?? {},
    assumptions: compiled.document.product.assumptions ?? existing.assumptions ?? [],
    openQuestions: compiled.document.product.openQuestions ?? existing.openQuestions ?? [],
    decisions: existing.decisions ?? [],
    artifacts: existing.artifacts ?? [],
    productGraph: compiled.ir,
    updatedAt: now,
    createdAt: existing.createdAt ?? now,
  };
  const generated = await generateProject({
    root, slug, runToolImpl, clock, recipe: compiled.recipe, recipePath: `projects/${slug}/.sindri/generate.json`, viewerProject, onStep,
  });
  const viewerStartedAt = performance.now();
  const viewer = open ? await openViewerImpl({ root, requested: slug, noBrowser }) : null;
  const timings = { compileMs, ...generated.timings, ...(open ? { viewerMs: Math.round(performance.now() - viewerStartedAt) } : {}) };
  return { ...generated, timings, productGraph: compiled.ir, viewer };
}

export async function main(argv = process.argv.slice(2), {
  root = defaultRoot,
  io = process,
  openViewerImpl = openViewer,
  runToolImpl = runToolCommand,
  buildProductImpl = buildProduct,
} = {}) {
  const [group, action, ...args] = argv;
  const onStep = ({ id, status, elapsedMs }) => {
    const elapsed = elapsedMs === undefined ? "" : ` (${(elapsedMs / 1000).toFixed(2)}s)`;
    io.stderr.write(`[sindri] ${id} ${status}${elapsed}\n`);
  };
  if (!group || ["help", "--help", "-h"].includes(group)) {
    io.stdout.write(`${usage}\n`);
    return 0;
  }

  if (group === "open") {
    const requested = action && !action.startsWith("--") ? action : undefined;
    const flags = [action, ...args].filter(Boolean);
    const result = await openViewerImpl({ root, requested, noBrowser: flags.includes("--no-browser") });
    printJson(io, result);
    return 0;
  }
  if (group === "build") {
    if (!action) throw new Error(`build requires a project slug\n${usage}`);
    const flags = args.filter(Boolean);
    printJson(io, await buildProductImpl({ root, slug: action, runToolImpl, open: flags.includes("--open"), noBrowser: flags.includes("--no-browser"), openViewerImpl, onStep }));
    return 0;
  }
  if (group === "generate") {
    const result = await generateProject({ root, slug: action, runToolImpl, onStep });
    printJson(io, result);
    return 0;
  }
  if (group === "plan") {
    printJson(io, await planProject({ root, slug: action }));
    return 0;
  }
  if (group === "scan") {
    const slug = args[0];
    if (!slug) throw new Error(`scan ${action || "command"} requires a project slug\n${usage}`);
    if (action === "reconstruct") {
      if (!args[1]) throw new Error("scan reconstruct requires a capture id");
      printJson(io, await reconstructScan({ root, slug, captureId: args[1], runToolImpl }));
      return 0;
    }
    if (action === "import") {
      if (!args[1]) throw new Error("scan import requires a .sindriscan package");
      const imported = await copyCapturePackage({ root, project: slug, source: args[1] });
      const validation = await runToolImpl({ root, moduleId: "engineering.space-reconstruction", commandName: "validate-capture", args: [imported.target] });
      if (validation.code !== 0) throw new Error(`capture validation exited ${validation.code}`);
      printJson(io, await reconstructScan({ root, slug, captureId: imported.captureId, runToolImpl }));
      return 0;
    }
    if (action === "pair") {
      const pairing = await createScanIngestServer({ root, project: slug });
      printJson(io, { status: "WAITING_FOR_IPAD", ...pairing.payload });
      io.stdout.write(`${await QRCode.toString(JSON.stringify(pairing.payload), { type: "terminal", small: true })}\n`);
      const imported = await pairing.completion;
      printJson(io, await reconstructScan({ root, slug, captureId: imported.captureId, runToolImpl }));
      return 0;
    }
    throw new Error(`invalid scan command\n${usage}`);
  }
  if (group === "asset") {
    const command = action === "list" ? "search" : action;
    const commandArgs = action === "list" ? ["{}"] : [...args];
    const required = { search: 1, show: 1, validate: 0, acquire: 1, refresh: 2, calibrate: 2, compare: 2, coverage: 1, "parse-page": 1, "provider-search": 1, "provider-acquire": 1 };
    if (!(command in required) || commandArgs.length < required[command]) throw new Error(`invalid asset command\n${usage}`);
    const fileIndex = { acquire: 0, refresh: 1, calibrate: 1, coverage: 0 }[command];
    if (fileIndex !== undefined) commandArgs[fileIndex] = await normalizeAssetFileArgument(root, commandArgs[fileIndex]);
    const result = await runToolImpl({ root, moduleId: "engineering.component-assets", commandName: command, args: commandArgs });
    return result.code;
  }
  if (group === "preset") {
    const command = action === "list" ? "preset-search" : `preset-${action}`;
    const commandArgs = action === "list" ? ["{}"] : [...args];
    const required = { "preset-search": 1, "preset-show": 1, "preset-validate": 0 };
    if (!(command in required) || commandArgs.length < required[command]) throw new Error(`invalid preset command\n${usage}`);
    const result = await runToolImpl({ root, moduleId: "engineering.component-assets", commandName: command, args: commandArgs });
    return result.code;
  }
  if (group === "module" && action === "validate") {
    const modules = await loadModules({ root });
    for (const { manifest } of modules) io.stdout.write(`validated ${manifest.id}@${manifest.version}\n`);
    return 0;
  }
  if (group === "module" && action === "list") {
    const modules = (await loadModules({ root })).map(({ manifest }) => ({
      id: manifest.id,
      name: manifest.name,
      version: manifest.version,
      description: manifest.description,
      commands: Object.fromEntries(Object.entries(manifest.commands).map(([name, command]) => [name, command.effect])),
    }));
    if (args.includes("--json")) printJson(io, modules);
    else for (const module of modules) io.stdout.write(`${module.id}\t${module.name}\n`);
    return 0;
  }
  if (group === "module" && action === "show") {
    printJson(io, (await findModule(args[0], { root })).manifest);
    return 0;
  }
  if (group === "doctor" && action === "cad-viewer") {
    if (args.includes("--install")) await installCadViewerRuntime({ root });
    printJson(io, await doctorCadViewer({ root }));
    return 0;
  }
  if (group === "tool" && action === "run") {
    const separator = args.indexOf("--");
    const fixed = separator === -1 ? args : args.slice(0, separator);
    const extra = separator === -1 ? [] : args.slice(separator + 1);
    if (!fixed[0] || !fixed[1]) throw new Error("tool run requires <module-id> <command>");
    const result = await runToolImpl({ root, moduleId: fixed[0], commandName: fixed[1], args: extra });
    printJson(io, result);
    return result.code;
  }
  throw new Error(`unknown command\n${usage}`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    process.exitCode = await main();
  } catch (error) {
    process.stderr.write(`sindri: ${error.message}\n`);
    process.exitCode = 1;
  }
}
