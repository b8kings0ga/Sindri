import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";

export const defaultRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");

function isWithin(parent, child) {
  const relative = path.relative(parent, child);
  return relative === "" || (!relative.startsWith(`..${path.sep}`) && relative !== ".." && !path.isAbsolute(relative));
}

function formatAjvErrors(errors = []) {
  return errors.map((error) => `${error.instancePath || "/"} ${error.message}`).join("; ");
}

export async function loadModules({ root = defaultRoot } = {}) {
  const modulesDir = path.join(root, "modules");
  const schema = JSON.parse(await fs.readFile(path.join(root, "schemas", "module.schema.json"), "utf8"));
  const ajv = new Ajv2020({ allErrors: true, strict: false });
  const validate = ajv.compile(schema);
  const entries = await fs.readdir(modulesDir, { withFileTypes: true });
  const modules = [];
  const ids = new Set();

  for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
    if (!entry.isDirectory()) continue;
    const moduleDir = path.join(modulesDir, entry.name);
    const manifestPath = path.join(moduleDir, "sindri.module.json");
    let manifest;
    try {
      manifest = JSON.parse(await fs.readFile(manifestPath, "utf8"));
    } catch (error) {
      throw new Error(`${entry.name}: invalid or missing sindri.module.json: ${error.message}`);
    }
    if (!validate(manifest)) throw new Error(`${entry.name}: manifest schema failed: ${formatAjvErrors(validate.errors)}`);
    if (ids.has(manifest.id)) throw new Error(`${entry.name}: duplicate module id ${manifest.id}`);
    ids.add(manifest.id);

    let hasPhysicalCommand = false;
    for (const [name, command] of Object.entries(manifest.commands)) {
      const commandDir = path.resolve(moduleDir, command.cwd);
      if (!isWithin(moduleDir, commandDir)) throw new Error(`${entry.name}: command ${name} cwd escapes the module`);
      const stat = await fs.stat(commandDir).catch(() => null);
      if (!stat?.isDirectory()) throw new Error(`${entry.name}: command ${name} cwd is not a directory`);
      if (command.effect === "physical") hasPhysicalCommand = true;
    }
    if (hasPhysicalCommand && (!manifest.safety.physicalSideEffect || !manifest.safety.humanApprovalRequired)) {
      throw new Error(`${entry.name}: physical commands require module physicalSideEffect and humanApprovalRequired`);
    }
    if (manifest.safety.physicalSideEffect && !hasPhysicalCommand) {
      throw new Error(`${entry.name}: physicalSideEffect requires at least one physical command`);
    }
    modules.push({ manifest, moduleDir, manifestPath });
  }

  if (!modules.length) throw new Error("no Sindri modules found");
  return modules.sort((a, b) => a.manifest.id.localeCompare(b.manifest.id));
}

export async function findModule(id, options) {
  const modules = await loadModules(options);
  const module = modules.find((candidate) => candidate.manifest.id === id);
  if (!module) throw new Error(`unknown module: ${id}`);
  return module;
}

export function commandWorkingDirectory(module, command) {
  return path.resolve(module.moduleDir, command.cwd);
}
