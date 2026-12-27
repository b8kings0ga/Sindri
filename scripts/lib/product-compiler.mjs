import crypto from "node:crypto";
import fsp from "node:fs/promises";
import path from "node:path";
import Ajv from "ajv";
import { parse, stringify } from "yaml";

const SYSTEMS = {
  structure: {
    module: "engineering.structure-planning",
    defaultCommand: "build",
    extension: "yaml",
  },
  electronics: {
    module: "engineering.electronics-planning",
    defaultCommand: "generate",
    extension: "json",
  },
  firmware: {
    module: "engineering.firmware",
    defaultCommand: "build",
    extension: "yaml",
  },
  printing: {
    module: "manufacturing.3d-printing",
    defaultCommand: "package",
    extension: "json",
  },
};

const CAD_ARTIFACTS = [
  ["cad.step", "model.step"],
  ["mesh.stl", "model.stl"],
  ["mesh.3mf", "model.3mf"],
  ["preview.glb", "model.glb"],
  ["topology.cad_glb", ".model.step.glb"],
  ["manifest.cad", "cad-manifest.json"],
  ["inspection.cad", "inspection.json"],
  ["snapshot.cad_png", "snapshot.png"],
];

const ARTIFACTS = {
  structure: {
    build: [
      ["optimization.structure_json", "optimization.json"], ["plan.structure_json", "plan.json"],
      ["bom.structure_json", "bom.json"], ["procurement.structure_json", "procurement.json"],
      ["lock.mechanical_assets", "mechanical-asset-lock.json"], ["lock.product_preset", "preset-lock.json"],
      ["report.asset_coverage", "asset-coverage.json"], ["cut_list.structure_csv", "cut-list.csv"],
      ["cut_list.extrusion_csv", "extrusion-cut-list.csv"], ["nesting.extrusion_json", "extrusion-nesting.json"],
      ["cut_list.panel_csv", "panel-cut-list.csv"], ["layout.panel_json", "panel-layout.json"],
      ["layout.panel_svg", "panel-layout.svg"], ["assembly.structure_json", "assembly.json"],
      ["preview.structure_glb", "candidates/default-frame-system/preview.glb"], ["cad.structure_step", "assembly.step"],
      ["cad.panel_step", "panel-parts.step"],
      ["model.fem_input", "fem-input.yaml"], ["validation.structure_screening", "screening.json"],
      ["dimensions.structure_json", "dimensions.json"],
    ],
    "optimize-assembly": [
      ["optimization.structure_json", "optimization.json"], ["plan.structure_json", "plan.json"],
      ["bom.structure_json", "bom.json"], ["cut_list.structure_csv", "cut-list.csv"],
      ["assembly.structure_json", "assembly.json"], ["preview.structure_glb", "preview.glb"],
      ["model.fem_input", "fem-input.yaml"], ["validation.structure_screening", "screening.json"],
      ["requirements.printed_connectors", "printed-requirements.json"],
    ],
  },
  electronics: {
    generate: [
      ["plan.electronics_json", "plan.json"], ["bom.electronics_json", "bom.json"],
      ["viewer.electronics_json", "electronics-viewer.json"], ["diagram.electronics_json", "diagram.json"],
      ["catalog.electronics_components", "component-catalog.json"], ["procurement.electronics_json", "procurement.json"],
      ["lock.electronics_assets", "asset-lock.json"], ["bundle.electronics", "electronics-kit.json"],
      ["validation.electronics", "validation.json"],
    ],
  },
  firmware: {
    build: [
      ["manifest.firmware", "firmware-manifest.json"], ["firmware.merged_bin", "firmware.merged.bin"],
      ["firmware.application_bin", "firmware.bin"], ["firmware.partitions_bin", "partitions.bin"],
      ["firmware.elf", "firmware.elf"], ["firmware.map", "firmware.map"],
      ["lock.firmware_source", "source-lock.json"], ["contract.firmware_test", "test-contract.json"],
      ["report.firmware_build", "build-report.json"],
    ],
  },
  printing: {
    package: [
      ["manifest.printed_kit", "kit.json"], ["preview.glb", "preview.glb"],
      ["print.3mf", "print-kit.3mf"], ["validation.geometry", "validation.json"],
    ],
  },
};

function sha256(value) {
  return crypto.createHash("sha256").update(value).digest("hex");
}

function stable(value) {
  if (Array.isArray(value)) return value.map(stable);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.keys(value).sort().map((key) => [key, stable(value[key])]));
  }
  return value;
}

function stableJson(value) {
  return JSON.stringify(stable(value));
}

function isSafeRelative(value) {
  return typeof value === "string" && value.length > 0 && !path.isAbsolute(value) && !value.split(/[\\/]/).includes("..");
}

async function readDocument(file) {
  const text = await fsp.readFile(file, "utf8");
  return file.endsWith(".json") ? JSON.parse(text) : parse(text);
}

async function atomicWrite(file, content) {
  await fsp.mkdir(path.dirname(file), { recursive: true });
  const temporary = `${file}.${process.pid}.${crypto.randomUUID()}.tmp`;
  try {
    await fsp.writeFile(temporary, content, { flag: "wx" });
    await fsp.rename(temporary, file);
  } finally {
    await fsp.rm(temporary, { force: true }).catch(() => {});
  }
}

function flattenInterfaces(document) {
  const variables = { ...(document.variables ?? {}) };
  const interfaces = [];
  const seen = new Map();
  for (const [id, descriptor] of Object.entries(document.interfaces ?? {})) {
    if (!descriptor || typeof descriptor !== "object") throw new Error(`interface ${id} must be an object`);
    const systems = descriptor.systems ?? [];
    if (!Array.isArray(systems) || systems.length < 2 || systems.some((system) => !SYSTEMS[system])) {
      throw new Error(`interface ${id} must connect at least two known systems`);
    }
    const values = descriptor.values ?? {};
    for (const [name, value] of Object.entries(values)) {
      if (seen.has(name) && stableJson(variables[name]) !== stableJson(value)) {
        throw new Error(`interface variable ${name} conflicts between ${seen.get(name)} and ${id}`);
      }
      variables[name] = value;
      seen.set(name, id);
    }
    interfaces.push({ id, kind: descriptor.kind ?? "cross-system", systems: [...new Set(systems)], values: Object.keys(values).sort(), notes: descriptor.notes ?? [] });
  }
  if (!Object.values(variables).every((value) => typeof value === "number" && Number.isFinite(value))) {
    throw new Error("product variables and interface values must be finite numbers");
  }
  return { variables, interfaces };
}

function buildLinks(interfaces) {
  const links = [];
  for (const item of interfaces) {
    for (let left = 0; left < item.systems.length; left += 1) {
      for (let right = left + 1; right < item.systems.length; right += 1) {
        links.push({ id: `${item.id}:${item.systems[left]}:${item.systems[right]}`, interface: item.id, from: item.systems[left], to: item.systems[right], values: item.values });
      }
    }
  }
  return links;
}

async function loadSystemSpec(projectDir, system, descriptor) {
  if (descriptor.spec && typeof descriptor.spec === "object") return structuredClone(descriptor.spec);
  if (!isSafeRelative(descriptor.source)) throw new Error(`${system} requires a safe source path or inline spec`);
  const source = path.resolve(projectDir, descriptor.source);
  if (!source.startsWith(`${projectDir}${path.sep}`)) throw new Error(`${system} source escapes the project`);
  return readDocument(source);
}

function collectAssetRefs(value, refs = new Set()) {
  if (typeof value === "string" && /^[a-z0-9]+(?:[.-][a-z0-9]+)*@\d+\.\d+\.\d+$/.test(value)) refs.add(value);
  else if (Array.isArray(value)) value.forEach((item) => collectAssetRefs(item, refs));
  else if (value && typeof value === "object") Object.values(value).forEach((item) => collectAssetRefs(item, refs));
  return refs;
}

async function validateAssets(root, specs) {
  const electronics = JSON.parse(await fsp.readFile(path.join(root, "assets/electronics/catalog.json"), "utf8"));
  const mechanical = JSON.parse(await fsp.readFile(path.join(root, "assets/mechanical/catalog.json"), "utf8"));
  const known = new Map([
    ...(electronics.components ?? []).map((item) => [item.ref, { domain: "electronics", status: item.status }]),
    ...(mechanical.assets ?? []).map((item) => [item.ref, { domain: "mechanical", status: item.status }]),
  ]);
  const refs = new Set();
  Object.values(specs).forEach((spec) => collectAssetRefs(spec, refs));
  return [...refs].sort().map((ref) => {
    const record = known.get(ref);
    if (!record) throw new Error(`MISSING_ASSET: ${ref}`);
    return { ref, ...record };
  });
}

function relativeFromModule(slug, file) {
  return `../../projects/${slug}/.sindri/${file}`;
}

function systemOutput(slug, revision) {
  return `artifacts/${slug}/linked-v${revision}`;
}

function moduleDirectory(moduleId) {
  if (moduleId === "engineering.structure-planning") return "structure-planning";
  if (moduleId === "engineering.electronics-planning") return "electronics-planning";
  if (moduleId === "engineering.cad") return "cad";
  if (moduleId === "manufacturing.3d-printing") return "3d-printing";
  if (moduleId === "engineering.firmware") return "firmware";
  throw new Error(`unsupported artifact module: ${moduleId}`);
}

function artifactRecords(slug, revision, system, command) {
  const definition = SYSTEMS[system];
  const records = ARTIFACTS[system]?.[command];
  if (!records) throw new Error(`unsupported ${system} command: ${command}`);
  return records.map(([type, name]) => ({
    task: `build-${system}`,
    module: definition.module,
    type,
    path: `modules/${moduleDirectory(definition.module)}/artifacts/${slug}/linked-v${revision}/${name}`,
  }));
}

function cadArtifactRecords(slug, revision) {
  return CAD_ARTIFACTS.map(([type, name]) => ({
    task: "build-printing-cad",
    module: "engineering.cad",
    type,
    path: `modules/cad/artifacts/${slug}/linked-v${revision}/${name}`,
  }));
}

export async function compileProduct({ root, slug, clock = Date.now, previousIr }) {
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug || "")) throw new Error("project slug must use lowercase kebab-case");
  const projectDir = path.join(root, "projects", slug);
  const sourceFile = path.join(projectDir, "product.sindri.yaml");
  const document = parse(await fsp.readFile(sourceFile, "utf8").catch((error) => { throw new Error(`product DSL is missing or invalid: ${error.message}`); }));
  const schema = JSON.parse(await fsp.readFile(new URL("../../schemas/product.schema.json", import.meta.url), "utf8"));
  const validate = new Ajv({ allErrors: true }).compile(schema);
  if (!validate(document)) {
    const details = validate.errors.map((error) => `${error.instancePath || "/"} ${error.message}`).join("; ");
    throw new Error(`product DSL validation failed: ${details}`);
  }
  if (![2, 3].includes(document?.schemaVersion) || document?.product?.id !== slug) throw new Error("product DSL must use schemaVersion 2 or 3 and match the project slug");
  const declaredSystems = Object.keys(document.systems ?? {});
  if (!declaredSystems.length || declaredSystems.some((system) => !SYSTEMS[system])) throw new Error("product DSL declares an unknown or empty system set");
  if (document.schemaVersion === 2 && (declaredSystems.includes("firmware") || Object.values(document.interfaces ?? {}).some((item) => item.systems?.includes("firmware")))) throw new Error("firmware systems and interfaces require product schemaVersion 3");
  const { variables, interfaces } = flattenInterfaces(document);
  const defaultSiteSource = "inputs/site/space.sindri.yaml";
  const siteSource = document.site?.source ?? (await fsp.stat(path.join(projectDir, defaultSiteSource)).then((stat) => stat.isFile() ? defaultSiteSource : null).catch(() => null));
  let site = null;
  if (siteSource) {
    if (!isSafeRelative(siteSource)) throw new Error("site source must be a safe project-relative path");
    const siteFile = path.resolve(projectDir, siteSource);
    if (!siteFile.startsWith(`${projectDir}${path.sep}`)) throw new Error("site source escapes the project");
    const siteDocument = await readDocument(siteFile);
    if (siteDocument?.schema_version !== "1.0" || siteDocument?.units !== "mm") throw new Error("site source must be Sindri space schema 1.0 in millimeters");
    site = { source: siteSource.split(path.sep).join("/"), fingerprint: sha256(stableJson(siteDocument)), status: siteDocument.status, captureId: siteDocument.capture_id };
  }
  const specs = {};
  for (const system of declaredSystems) specs[system] = await loadSystemSpec(projectDir, system, document.systems[system]);
  const sourceExtras = {};
  if (site && declaredSystems.includes("structure")) sourceExtras.structure = `site:${site.fingerprint}`;
  let cadSource = null;
  if (specs.printing) {
    const modelName = document.systems.printing.cadSource;
    if (!isSafeRelative(modelName)) throw new Error("printing cadSource must be a safe project-relative Python file");
    const modelFile = path.resolve(projectDir, modelName);
    if (!modelFile.startsWith(`${projectDir}${path.sep}`) || path.extname(modelFile) !== ".py") throw new Error("printing cadSource must stay inside the project and use .py");
    const modelSource = await fsp.readFile(modelFile, "utf8").catch(() => { throw new Error("printing cadSource is missing"); });
    cadSource = { file: modelFile, sha256: sha256(modelSource) };
    sourceExtras.printing = cadSource.sha256;
  }
  let firmwareSource = null;
  if (specs.firmware) {
    const descriptor = document.systems.firmware;
    if (!descriptor.source) throw new Error("firmware requires a source-backed firmware.sindri.yaml");
    if (!isSafeRelative(specs.firmware.source_dir)) throw new Error("firmware source_dir must be a safe relative path");
    const originalSpec = path.resolve(projectDir, descriptor.source);
    const sourceRoot = path.resolve(path.dirname(originalSpec), specs.firmware.source_dir);
    if (!sourceRoot.startsWith(`${projectDir}${path.sep}`)) throw new Error("firmware source_dir escapes the project");
    const files = [];
    async function walk(directory) {
      for (const entry of (await fsp.readdir(directory, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name))) {
        const file = path.join(directory, entry.name);
        if (entry.isSymbolicLink()) throw new Error("firmware source may not contain symlinks");
        if (entry.isDirectory()) await walk(file);
        else if (entry.isFile()) { const bytes = await fsp.readFile(file); files.push({ file, relative: path.relative(sourceRoot, file), sha256: sha256(bytes) }); }
      }
    }
    await walk(sourceRoot).catch((error) => { throw new Error(`firmware source is invalid: ${error.message}`); });
    if (!files.length) throw new Error("firmware source_dir is empty");
    firmwareSource = { sourceRoot, files };
    sourceExtras.firmware = sha256(stableJson(files.map((item) => ({ path: item.relative.split(path.sep).join("/"), sha256: item.sha256 }))));
    specs.firmware.source_dir = "firmware-src";
  }
  let electronicsLock = null;
  if (specs.electronics?.asset_lock) {
    const descriptor = document.systems.electronics;
    if (!descriptor.source) throw new Error("inline electronics specs must include assetLock as an object");
    const originalSpec = path.resolve(projectDir, descriptor.source);
    const originalLock = path.resolve(path.dirname(originalSpec), specs.electronics.asset_lock);
    if (!originalLock.startsWith(`${projectDir}${path.sep}`)) throw new Error("electronics asset lock escapes the project");
    electronicsLock = JSON.parse(await fsp.readFile(originalLock, "utf8"));
  } else if (specs.electronics && document.systems.electronics.assetLock) {
    electronicsLock = structuredClone(document.systems.electronics.assetLock);
  }
  const assets = await validateAssets(root, { ...specs, ...(electronicsLock ? { electronicsLock } : {}) });

  const generatedDir = path.join(projectDir, ".sindri");
  const inputsDir = path.join(generatedDir, "inputs");
  await fsp.mkdir(inputsDir, { recursive: true });
  await atomicWrite(path.join(inputsDir, "interfaces.json"), `${JSON.stringify(variables, null, 2)}\n`);

  if (firmwareSource) {
    const destination = path.join(inputsDir, "firmware-src");
    await fsp.rm(destination, { recursive: true, force: true });
    for (const item of firmwareSource.files) await atomicWrite(path.join(destination, item.relative), await fsp.readFile(item.file));
  }

  if (site && specs.structure) {
    const siteFile = path.resolve(projectDir, site.source);
    const siteName = "site.sindri.yaml";
    await atomicWrite(path.join(inputsDir, siteName), await fsp.readFile(siteFile, "utf8"));
    specs.structure.site_file = siteName;
  }

  if (specs.electronics?.asset_lock && electronicsLock) {
    await atomicWrite(path.join(inputsDir, "electronics-asset-lock.json"), `${JSON.stringify(electronicsLock, null, 2)}\n`);
    specs.electronics.asset_lock = "electronics-asset-lock.json";
  } else if (specs.electronics && electronicsLock) {
    await atomicWrite(path.join(inputsDir, "electronics-asset-lock.json"), `${JSON.stringify(electronicsLock, null, 2)}\n`);
    specs.electronics.asset_lock = "electronics-asset-lock.json";
  }

  if (specs.structure?.fem_input) {
    const descriptor = document.systems.structure;
    if (!descriptor.source || !isSafeRelative(specs.structure.fem_input)) throw new Error("structure fem_input requires a safe source-relative file");
    const originalSpec = path.resolve(projectDir, descriptor.source);
    const originalFem = path.resolve(path.dirname(originalSpec), specs.structure.fem_input);
    if (!originalFem.startsWith(`${projectDir}${path.sep}`)) throw new Error("structure FEM input escapes the project");
    const femName = `structure-fem${path.extname(originalFem) || ".yaml"}`;
    await atomicWrite(path.join(inputsDir, femName), await fsp.readFile(originalFem, "utf8"));
    specs.structure.fem_input = femName;
  }

  for (const [system, spec] of Object.entries(specs)) {
    spec.variables_file = "interfaces.json";
    const extension = SYSTEMS[system].extension;
    const content = extension === "json" ? `${JSON.stringify(spec, null, 2)}\n` : stringify(spec, { lineWidth: 0 });
    await atomicWrite(path.join(inputsDir, `${system}.${extension}`), content);
  }

  if (specs.printing && cadSource) {
    const printingParts = specs.printing.parts;
    if (!Array.isArray(printingParts) || !printingParts.length) throw new Error("printing spec must declare at least one part");
    const cadInput = {
      schemaVersion: 1,
      source: path.relative(inputsDir, cadSource.file).split(path.sep).join("/"),
      sourceSha256: cadSource.sha256,
      parametersFile: "interfaces.json",
      parts: printingParts.map((part) => ({
        id: part.id,
        quantity: part.quantity,
        interface: part.interface ?? "",
        notes: part.notes ?? [],
      })),
      lockedAssets: assets.filter((asset) => asset.domain === "mechanical"),
      mesh: { linearDeflection: 0.02, angularDeflection: 0.05 },
    };
    await atomicWrite(path.join(inputsDir, "cad.json"), `${JSON.stringify(cadInput, null, 2)}\n`);
  }

  const previous = previousIr === undefined
    ? await fsp.readFile(path.join(generatedDir, "product-ir.json"), "utf8").then(JSON.parse).catch(() => null)
    : previousIr;
  const systemRecords = {};
  for (const system of declaredSystems) {
    const descriptor = document.systems[system];
    const consumedInterfaces = interfaces.filter((item) => item.systems.includes(system));
    const sourceFingerprint = sha256(`${stableJson(specs[system])}:${sourceExtras[system] ?? ""}`);
    const interfaceFingerprint = sha256(stableJson(consumedInterfaces.map((item) => ({ id: item.id, values: Object.fromEntries(item.values.map((name) => [name, variables[name]])) }))));
    systemRecords[system] = {
      id: system,
      module: SYSTEMS[system].module,
      command: descriptor.command ?? SYSTEMS[system].defaultCommand,
      sourceFingerprint,
      interfaceFingerprint,
      fingerprint: sha256(`${sourceFingerprint}:${interfaceFingerprint}`),
      consumes: consumedInterfaces.map((item) => item.id),
    };
  }
  const directlyChanged = declaredSystems.filter((system) => previous?.systems?.[system]?.fingerprint !== systemRecords[system].fingerprint);
  const impacted = new Set(directlyChanged);
  let expanded = true;
  while (expanded) {
    expanded = false;
    for (const link of buildLinks(interfaces)) {
      if ((impacted.has(link.from) || impacted.has(link.to)) && (!impacted.has(link.from) || !impacted.has(link.to))) {
        impacted.add(link.from);
        impacted.add(link.to);
        expanded = true;
      }
    }
  }
  for (const system of declaredSystems) systemRecords[system].update = directlyChanged.includes(system) ? "CHANGED" : impacted.has(system) ? "LINKED_UPDATE" : "CURRENT";

  const revision = Number(document.revision ?? 1);
  const links = buildLinks(interfaces);
  const recipe = { schemaVersion: 2, revision, commands: [], artifacts: [] };
  for (const system of declaredSystems.filter((item) => item !== "printing")) {
    const record = systemRecords[system];
    const extension = SYSTEMS[system].extension;
    recipe.commands.push({
      id: system,
      module: record.module,
      command: record.command,
      dependsOn: system === "firmware" && declaredSystems.includes("electronics") ? ["electronics"] : [],
      args: [relativeFromModule(slug, `inputs/${system}.${extension}`), "--out", systemOutput(slug, revision)],
    });
    recipe.artifacts.push(...artifactRecords(slug, revision, system, record.command));
  }
  if (declaredSystems.includes("printing")) {
    const upstreamSystems = declaredSystems.filter((system) => system !== "printing");
    recipe.commands.push({
      id: "printing-cad",
      module: "engineering.cad",
      command: "generate",
      dependsOn: upstreamSystems,
      args: [
        relativeFromModule(slug, "inputs/cad.json"),
        "--out",
        systemOutput(slug, revision),
      ],
    });
    recipe.commands.push({
      id: "printing",
      module: "manufacturing.3d-printing",
      command: "package",
      dependsOn: ["printing-cad"],
      args: [
        relativeFromModule(slug, "inputs/printing.json"),
        "--cad-manifest",
        `../cad/${systemOutput(slug, revision)}/cad-manifest.json`,
        "--out",
        systemOutput(slug, revision),
      ],
    });
    recipe.artifacts.push(...cadArtifactRecords(slug, revision));
    recipe.artifacts.push(...artifactRecords(slug, revision, "printing", "package"));
  }

  const now = new Date(clock()).toISOString();
  const ir = {
    schemaVersion: 1,
    product: { ...document.product },
    site,
    revision,
    compiledAt: now,
    systems: systemRecords,
    interfaces: interfaces.map((item) => ({ ...item, resolvedValues: Object.fromEntries(item.values.map((name) => [name, variables[name]])) })),
    links,
    assetLock: assets,
    changedSystems: directlyChanged,
    impactedSystems: [...impacted],
    status: "COMPILED",
  };
  await atomicWrite(path.join(generatedDir, "product-ir.json"), `${JSON.stringify(ir, null, 2)}\n`);
  await atomicWrite(path.join(generatedDir, "generate.json"), `${JSON.stringify(recipe, null, 2)}\n`);
  await atomicWrite(path.join(projectDir, "generate.json"), `${JSON.stringify(recipe, null, 2)}\n`);
  return { sourceFile, projectDir, generatedDir, document, ir, recipe };
}
