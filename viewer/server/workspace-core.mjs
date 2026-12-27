import crypto from "node:crypto";
import fsp from "node:fs/promises";
import path from "node:path";
import { parse as parseYaml } from "yaml";
import { cadViewerReviewUrl, discoverCadViewer } from "../../scripts/lib/cad-viewer-runtime.mjs";

function safeInside(root, candidate) {
  const relative = path.relative(root, candidate);
  return relative && !relative.startsWith(`..${path.sep}`) && relative !== ".." && !path.isAbsolute(relative);
}

export async function resolveRegisteredArtifact(workspaceRoot, artifact) {
  if (!artifact || typeof artifact.path !== "string" || path.isAbsolute(artifact.path)) {
    throw new Error("Registered artifact path must be repository-relative");
  }
  const file = path.resolve(workspaceRoot, artifact.path);
  if (!safeInside(workspaceRoot, file)) throw new Error("Registered artifact path escapes repository");
  const realRoot = await fsp.realpath(workspaceRoot);
  const realFile = await fsp.realpath(file).catch(() => null);
  if (!realFile) throw new Error("Registered artifact is missing");
  if (!safeInside(realRoot, realFile)) throw new Error("Registered artifact resolves outside repository");
  const stat = await fsp.stat(file).catch(() => null);
  if (!stat?.isFile()) throw new Error("Registered artifact is missing");
  if (!Number.isSafeInteger(artifact.bytes) || artifact.bytes !== stat.size) {
    throw new Error("Registered artifact byte size changed");
  }
  const digest = crypto.createHash("sha256").update(await fsp.readFile(file)).digest("hex");
  if (!/^[a-f0-9]{64}$/.test(artifact.sha256 || "") || digest !== artifact.sha256) {
    throw new Error("Registered artifact SHA-256 changed");
  }
  return { file, stat, digest };
}

function publicArtifact(artifact) {
  return {
    id: artifact.id,
    task: artifact.task,
    module: artifact.module,
    type: artifact.type,
    path: artifact.path,
    bytes: artifact.bytes,
    sha256: artifact.sha256,
  };
}

async function resolveNestedArtifact(workspaceRoot, parentFile, entry) {
  if (!entry || typeof entry.path !== "string" || path.isAbsolute(entry.path)) throw new Error("Nested artifact path must be relative");
  const parentDir = path.dirname(parentFile);
  const file = path.resolve(parentDir, entry.path);
  if (!safeInside(parentDir, file) || !safeInside(workspaceRoot, file)) throw new Error("Nested artifact path escapes its registered package");
  const stat = await fsp.stat(file).catch(() => null);
  if (!stat?.isFile()) throw new Error("Nested artifact is missing");
  if (!Number.isSafeInteger(entry.bytes) || entry.bytes !== stat.size) throw new Error("Nested artifact byte size changed");
  const digest = crypto.createHash("sha256").update(await fsp.readFile(file)).digest("hex");
  if (!/^[a-f0-9]{64}$/.test(entry.sha256 || "") || digest !== entry.sha256) throw new Error("Nested artifact SHA-256 changed");
  return { file, stat, digest };
}

export function createArtifactVerifier(workspaceRoot, {
  resolveRegisteredImpl = resolveRegisteredArtifact,
  resolveNestedImpl = resolveNestedArtifact,
} = {}) {
  const registered = new Map();
  const nested = new Map();
  return {
    resolveRegistered(artifact) {
      const key = JSON.stringify([artifact?.path, artifact?.bytes, artifact?.sha256]);
      if (!registered.has(key)) registered.set(key, Promise.resolve().then(() => resolveRegisteredImpl(workspaceRoot, artifact)));
      return registered.get(key);
    },
    resolveNested(parentFile, entry) {
      const key = JSON.stringify([parentFile, entry?.path, entry?.bytes, entry?.sha256]);
      if (!nested.has(key)) nested.set(key, Promise.resolve().then(() => resolveNestedImpl(workspaceRoot, parentFile, entry)));
      return nested.get(key);
    },
  };
}

function assertManifestArtifact(manifest, key, artifact) {
  const record = manifest?.artifacts?.[key];
  if (!record || record.path !== artifact.path || record.bytes !== artifact.bytes || record.sha256 !== artifact.sha256) {
    throw new Error(`CAD review bundle ${key} does not match its registered artifact`);
  }
}

export async function resolveCadReviewBundle({ workspaceRoot, step, topology, manifest: manifestArtifact, inspection, snapshot = null, verifier = null }) {
  if (!step || !topology || !manifestArtifact || !inspection) throw new Error("CAD review bundle is incomplete");
  const resolveArtifact = verifier?.resolveRegistered ?? ((artifact) => resolveRegisteredArtifact(workspaceRoot, artifact));
  const resolved = await Promise.all([
    resolveArtifact(step),
    resolveArtifact(topology),
    resolveArtifact(manifestArtifact),
    resolveArtifact(inspection),
    snapshot ? resolveArtifact(snapshot) : null,
  ]);
  const manifest = JSON.parse(await fsp.readFile(resolved[2].file, "utf8"));
  if (manifest.schemaVersion !== 1 || manifest.generator?.cadpy !== "0.3.11") throw new Error("CAD review bundle uses an incompatible generator");
  if (manifest.geometry?.topologySchemaVersion !== 2) throw new Error("CAD review bundle uses an incompatible topology schema");
  if (manifest.validation?.sourceHashMatched !== true || manifest.validation?.partLabelsMatched !== true) {
    throw new Error("CAD review bundle did not pass source and part-label validation");
  }
  assertManifestArtifact(manifest, "step", step);
  assertManifestArtifact(manifest, "topologyGlb", topology);
  assertManifestArtifact(manifest, "inspection", inspection);
  if (snapshot) assertManifestArtifact(manifest, "snapshot", snapshot);
  const expectedTopology = path.join(path.dirname(resolved[0].file), `.${path.basename(resolved[0].file)}.glb`);
  if (resolved[1].file !== expectedTopology) throw new Error("CAD topology sidecar is not adjacent to the registered STEP");
  const evidenceSha256 = crypto.createHash("sha256").update(
    [step, topology, manifestArtifact, inspection, snapshot].filter(Boolean).map((item) => item.sha256).join(":"),
  ).digest("hex");
  return {
    stepFile: resolved[0].file,
    manifest,
    evidenceSha256,
    evidenceCount: snapshot ? 5 : 4,
  };
}

async function artifactState(workspaceRoot, artifact, url, verifier = null) {
  if (!artifact) return { status: "empty" };
  try {
    await (verifier?.resolveRegistered(artifact) ?? resolveRegisteredArtifact(workspaceRoot, artifact));
    return { status: "ready", ...publicArtifact(artifact), url };
  } catch (error) {
    return { status: "error", ...publicArtifact(artifact), error: error.message };
  }
}

export async function readWorkspaceProject({ workspaceRoot, projectsDir, preferred = "" }) {
  const requested = String(preferred).trim();
  if (requested && !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(requested)) {
    throw new Error("SINDRI_PROJECT must be a safe project slug");
  }
  const projectIds = requested
    ? [requested]
    : await fsp.readdir(projectsDir, { withFileTypes: true })
      .then((entries) => entries.filter((entry) => entry.isDirectory()).map((entry) => entry.name).sort())
      .catch(() => []);

  for (const id of projectIds) {
    try {
      const project = JSON.parse(await fsp.readFile(path.join(projectsDir, id, "project.json"), "utf8"));
      const verifier = createArtifactVerifier(workspaceRoot);
      const resolveArtifact = (artifact) => verifier.resolveRegistered(artifact);
      const resolveNested = (parentFile, entry) => verifier.resolveNested(parentFile, entry);
      const stateFor = (artifact, url) => artifactState(workspaceRoot, artifact, url, verifier);
      const projectArtifacts = Array.isArray(project.artifacts) ? project.artifacts : [];
      const artifacts = projectArtifacts.map(publicArtifact);
      const latest = (module, type) => [...projectArtifacts].reverse().find((artifact) => artifact.module === module && artifact.type === type);
      const femArtifact = latest("engineering.fem", "report.fem_html");
      const femJsonArtifact = latest("engineering.fem", "report.fem_json");
      const cadTopologyArtifact = latest("engineering.cad", "topology.cad_glb");
      const cadStepArtifact = latest("engineering.cad", "cad.step");
      const cadStlArtifact = latest("engineering.cad", "mesh.stl");
      const cadSnapshotArtifact = latest("engineering.cad", "snapshot.cad_png");
      const cadManifestArtifact = latest("engineering.cad", "manifest.cad");
      const cadInspectionArtifact = latest("engineering.cad", "inspection.cad");
      const printingArtifact = cadTopologyArtifact ?? latest("manufacturing.3d-printing", "preview.glb");
      const printingPackageArtifact = latest("manufacturing.3d-printing", "print.3mf");
      const printingKitArtifact = latest("manufacturing.3d-printing", "manifest.printed_kit");
      const printingValidationArtifact = latest("manufacturing.3d-printing", "validation.geometry");
      const electronicsBomArtifact = latest("engineering.electronics-planning", "bom.electronics_json");
      const electronicsConfigArtifact = latest("engineering.electronics-planning", "viewer.electronics_json");
      const electronicsBundleArtifact = latest("engineering.electronics-planning", "bundle.electronics");
      const electronicsValidationArtifact = latest("engineering.electronics-planning", "validation.electronics");
      const electronicsCatalogArtifact = latest("engineering.electronics-planning", "catalog.electronics_components");
      const electronicsProcurementArtifact = latest("engineering.electronics-planning", "procurement.electronics_json");
      const firmwareManifestArtifact = latest("engineering.firmware", "manifest.firmware");
      const firmwareHilArtifact = latest("engineering.firmware", "report.firmware_hil");
      const optimizationArtifact = latest("engineering.structure-planning", "optimization.structure_json");
      const planArtifact = latest("engineering.structure-planning", "plan.structure_json");
      const assemblyArtifact = latest("engineering.structure-planning", "assembly.structure_json");
      const extrusionNestingArtifact = latest("engineering.structure-planning", "nesting.extrusion_json");
      const panelLayoutArtifact = latest("engineering.structure-planning", "layout.panel_json");
      const structureProcurementArtifact = latest("engineering.structure-planning", "procurement.structure_json");
      const presetLockArtifact = latest("engineering.structure-planning", "lock.product_preset");
      const assetCoverageArtifact = latest("engineering.structure-planning", "report.asset_coverage");
      const siteSpaceArtifact = latest("engineering.space-reconstruction", "space.site_yaml");
      const siteModelArtifact = latest("engineering.space-reconstruction", "model.site_glb");
      const siteCoverageArtifact = latest("engineering.space-reconstruction", "coverage.site_json");
      const siteValidationArtifact = latest("engineering.space-reconstruction", "validation.site_json");
      const siteEvidenceArtifact = latest("engineering.space-reconstruction", "evidence.site_index");
      let structure = { status: "empty" };
      let electronics = { status: "empty", components: [] };
      let firmware = { status: "empty", tests: [] };
      let site = { status: "empty" };
      if (siteSpaceArtifact) {
        try {
          const { file: spaceFile } = await resolveArtifact(siteSpaceArtifact);
          const space = parseYaml(await fsp.readFile(spaceFile, "utf8"));
          const model = await stateFor(siteModelArtifact, `/workspace/site-model?project=${encodeURIComponent(project.id)}&sha=${siteModelArtifact?.sha256?.slice(0, 16) ?? "missing"}`);
          const readJson = async (artifact) => artifact ? JSON.parse(await fsp.readFile((await resolveArtifact(artifact)).file, "utf8")) : null;
          const evidence = await readJson(siteEvidenceArtifact);
          const evidenceBase = `/workspace/site-evidence?project=${encodeURIComponent(project.id)}&file=`;
          site = { status: "ready", captureId: space.capture_id, manufacturingStatus: project.site?.status ?? "UNVERIFIED_DO_NOT_ORDER", space, model, coverage: await readJson(siteCoverageArtifact), validation: await readJson(siteValidationArtifact), evidence, videoUrl: evidence?.video ? `${evidenceBase}${encodeURIComponent(evidence.video)}` : null, previewUrl: evidence?.preview ? `${evidenceBase}${encodeURIComponent(evidence.preview)}` : null };
        } catch (error) {
          site = { status: "error", error: error.message };
        }
      }
      const fem = await stateFor(femArtifact, null);
      if (fem.status === "ready" && femJsonArtifact) {
        try {
          const { file: femJsonFile } = await resolveArtifact(femJsonArtifact);
          const report = JSON.parse(await fsp.readFile(femJsonFile, "utf8"));
          fem.analysisStatus = report.status;
          fem.summary = report.summary;
          fem.report = {
            model: report.model,
            solver: report.solver,
            loadCases: report.load_cases ?? [],
            memberHotspots: report.member_hotspots ?? [],
            jointHotspots: report.joint_hotspots ?? [],
            limitations: report.limitations ?? [],
            recommendations: report.recommendations ?? [],
            proofLoadPlan: report.proof_load_plan ?? null,
          };
        } catch (error) {
          fem.status = "error";
          fem.error = error.message;
        }
      }

      if (electronicsBomArtifact) {
        try {
          const { file: bomFile } = await resolveArtifact(electronicsBomArtifact);
          const bom = JSON.parse(await fsp.readFile(bomFile, "utf8"));
          if (!Array.isArray(bom.components)) throw new Error("Registered electronics BOM has no components");
          let validation = null;
          if (electronicsValidationArtifact) {
            const { file: validationFile } = await resolveArtifact(electronicsValidationArtifact);
            validation = JSON.parse(await fsp.readFile(validationFile, "utf8"));
          }
          let componentCatalog = { components: [] };
          let viewer = { status: "empty", error: "Electronics viewer package is not registered" };
          if (electronicsConfigArtifact && electronicsBundleArtifact) {
            try {
              const { file: configFile } = await resolveArtifact(electronicsConfigArtifact);
              const { file: bundleFile } = await resolveArtifact(electronicsBundleArtifact);
              const bundle = JSON.parse(await fsp.readFile(bundleFile, "utf8"));
              if (!Array.isArray(bundle.files)) throw new Error("Registered circuit bundle has no file index");
              for (const entry of bundle.files) await resolveNested(bundleFile, entry);
              const config = JSON.parse(await fsp.readFile(configFile, "utf8"));
              if (electronicsCatalogArtifact) {
                const { file: componentCatalogFile } = await resolveArtifact(electronicsCatalogArtifact);
                componentCatalog = JSON.parse(await fsp.readFile(componentCatalogFile, "utf8"));
              }
              const diagramEntry = bundle.files.find((entry) => entry.path === String(config.diagram || "diagram.json"));
              const { file: diagramFile } = await resolveNested(bundleFile, diagramEntry);
              const diagram = JSON.parse(await fsp.readFile(diagramFile, "utf8"));
              const frontend = config.viewer ?? {};
              const loadBoards = async (source) => {
                const result = {};
                for (const [key, board] of Object.entries(source ?? {})) {
                const assetPath = String(board.asset);
                const geometryPath = String(board.geometry);
                const geometryEntry = bundle.files.find((entry) => entry.path === geometryPath);
                const { file: geometryFile } = await resolveNested(bundleFile, geometryEntry);
                const geometryDocument = JSON.parse(await fsp.readFile(geometryFile, "utf8"));
                const normalizedPins = Array.isArray(geometryDocument.pins)
                  ? Object.fromEntries(geometryDocument.pins.map((pin) => [pin.name, { x: pin.x, y: pin.y }]))
                  : geometryDocument.pins ?? {};
                result[key] = {
                  assetRef: board.assetRef,
                  component: componentCatalog.components?.find((item) => item.ref === board.assetRef) ?? null,
                  geometry: { width: geometryDocument.width ?? 1, height: geometryDocument.height ?? 1, pins: normalizedPins,
                    coordinateStatus: geometryDocument.coordinate_status, electricalStatus: geometryDocument.electrical_status },
                  assetUrl: `/workspace/electronics-asset?project=${encodeURIComponent(project.id)}&file=${encodeURIComponent(assetPath)}`,
                };
                }
                return result;
              };
              const boards = await loadBoards(frontend.boards);
              const instances = await loadBoards(frontend.instances);
              viewer = {
                status: "ready",
                config: { name: frontend.name, subtitle: frontend.subtitle, placement: frontend.placement ?? null, partSizes: frontend.partSizes ?? {}, instanceSizes: frontend.instanceSizes ?? {}, partLabels: frontend.wiring?.partLabels ?? {} },
                diagram,
                boards,
                instances,
                bundle: publicArtifact(electronicsBundleArtifact),
              };
            } catch (error) {
              viewer = { status: "error", error: error.message };
            }
          }
          electronics = {
            status: "ready",
            packageStatus: bom.status,
            components: bom.components.map((item) => {
              const component = componentCatalog.components?.find((entry) => entry.ref === item.asset_ref);
              return component?.appearance ? {
                ...item,
                asset: component,
                asset_url: `/workspace/electronics-asset?project=${encodeURIComponent(project.id)}&file=${encodeURIComponent(component.appearance)}`,
              } : item;
            }),
            validation,
            bom: publicArtifact(electronicsBomArtifact),
            viewer,
            catalog: electronicsCatalogArtifact ? publicArtifact(electronicsCatalogArtifact) : null,
            procurement: electronicsProcurementArtifact ? publicArtifact(electronicsProcurementArtifact) : null,
          };
        } catch (error) {
          electronics = { status: "error", components: [], error: error.message };
        }
      }

      if (optimizationArtifact) {
        try {
          const { file } = await resolveArtifact(optimizationArtifact);
          const optimization = JSON.parse(await fsp.readFile(file, "utf8"));
          if (!Array.isArray(optimization.candidates)) throw new Error("Registered structure optimization has no candidates");
          let assembly = { status: "empty", steps: [] };
          let fabrication = { status: "empty" };
          let designPolicy = { preset: { status: "empty" }, coverage: { status: "empty" } };
          if (assemblyArtifact) {
            try {
              const { file: assemblyFile } = await resolveArtifact(assemblyArtifact);
              const document = JSON.parse(await fsp.readFile(assemblyFile, "utf8"));
              if (!Array.isArray(document.steps)) throw new Error("Registered assembly document has no steps");
              assembly = { status: "ready", candidateId: document.candidate_id, steps: document.steps, artifact: publicArtifact(assemblyArtifact) };
            } catch (error) {
              assembly = { status: "error", steps: [], error: error.message, artifact: publicArtifact(assemblyArtifact) };
            }
          }
          if (extrusionNestingArtifact || panelLayoutArtifact || structureProcurementArtifact) {
            try {
              const extrusion = extrusionNestingArtifact ? JSON.parse(await fsp.readFile((await resolveArtifact(extrusionNestingArtifact)).file, "utf8")) : null;
              const panels = panelLayoutArtifact ? JSON.parse(await fsp.readFile((await resolveArtifact(panelLayoutArtifact)).file, "utf8")) : null;
              const procurement = structureProcurementArtifact ? JSON.parse(await fsp.readFile((await resolveArtifact(structureProcurementArtifact)).file, "utf8")) : null;
              fabrication = { status: "ready", extrusionUtilization: extrusion?.utilization, panelUtilization: panels?.utilization, stockBars: extrusion?.bar_count, panelSheets: panels?.sheet_count, procurementStatus: procurement?.status ?? "NO PROCUREMENT" };
            } catch (error) {
              fabrication = { status: "error", error: error.message };
            }
          }
          try {
            const readRegisteredJson = async (artifact) => {
              if (!artifact) return { status: "empty" };
              const { file: registeredFile } = await resolveArtifact(artifact);
              return { status: "ready", document: JSON.parse(await fsp.readFile(registeredFile, "utf8")), artifact: publicArtifact(artifact) };
            };
            designPolicy = {
              preset: await readRegisteredJson(presetLockArtifact),
              coverage: await readRegisteredJson(assetCoverageArtifact),
            };
          } catch (error) {
            designPolicy = { preset: { status: "error", error: error.message }, coverage: { status: "error", error: error.message } };
          }
          const previewArtifacts = projectArtifacts.filter((artifact) => (
            artifact.module === "engineering.structure-planning" && artifact.type === "preview.structure_glb"
          ));
          const candidates = await Promise.all(optimization.candidates.map(async (candidate) => {
            const expected = path.resolve(path.dirname(file), String(candidate.preview_path || ""));
            const preview = [...previewArtifacts].reverse().find((artifact) => path.resolve(workspaceRoot, artifact.path) === expected);
            const previewState = await stateFor(
              preview,
              `/workspace/structure-preview?project=${encodeURIComponent(project.id)}&candidate=${encodeURIComponent(candidate.id)}&sha=${preview?.sha256?.slice(0, 16) ?? "missing"}`,
            );
            return {
              id: candidate.id,
              status: candidate.status,
              profileId: candidate.profile_id,
              profileSeries: candidate.profile_series,
              estimatedCostCny: candidate.estimated_cost_cny,
              estimatedMassKg: candidate.estimated_mass_kg,
              partCount: candidate.part_count,
              members: candidate.members,
              joints: candidate.joints,
              supports: candidate.supports ?? [],
              dimensions: candidate.dimensions,
              geometryValidation: candidate.geometry_validation,
              screening: candidate.screening,
              printedConnectorRequirements: candidate.printed_connector_requirements,
              blockers: candidate.blockers,
              preview: previewState,
            };
          }));
          structure = {
            status: "ready",
            recommendedCandidateId: optimization.recommended_candidate_id,
            candidates,
            request: optimization.request,
            optimization: publicArtifact(optimizationArtifact),
            plan: await stateFor(planArtifact, null),
            assembly,
            fabrication,
            designPolicy,
          };
        } catch (error) {
          structure = { status: "error", error: error.message, optimization: publicArtifact(optimizationArtifact) };
        }
      }

      const printing = await stateFor(
        printingArtifact,
        cadTopologyArtifact
          ? `/workspace/cad-topology?project=${encodeURIComponent(project.id)}`
          : `/workspace/printing-preview?project=${encodeURIComponent(project.id)}`,
      );
      printing.cadManifest = await stateFor(cadManifestArtifact, null);
      printing.threeMf = await stateFor(printingPackageArtifact, `/workspace/printing-package?project=${encodeURIComponent(project.id)}`);
      printing.parts = [];
      printing.kit = await stateFor(printingKitArtifact, null);
      printing.validation = null;
      printing.cadViewer = { status: "unavailable", version: "0.3.11" };
      if (cadStepArtifact) {
        try {
          const reviewBundle = await resolveCadReviewBundle({
            workspaceRoot,
            step: cadStepArtifact,
            topology: cadTopologyArtifact,
            manifest: cadManifestArtifact,
            inspection: cadInspectionArtifact,
            snapshot: cadSnapshotArtifact,
            verifier,
          });
          const cadViewerServer = await discoverCadViewer();
          const reviewUrl = cadViewerReviewUrl(cadViewerServer, reviewBundle.stepFile);
          if (reviewUrl) {
            printing.cadViewer = {
              status: "ready",
              version: cadViewerServer.viewerVersion,
              url: reviewUrl,
              evidenceSha256: reviewBundle.evidenceSha256,
              evidenceCount: reviewBundle.evidenceCount,
            };
          }
        } catch (error) {
          printing.cadViewer = { status: "error", version: "0.3.11", error: error.message };
        }
      }
      if (printingValidationArtifact) {
        try {
          const { file: validationFile } = await resolveArtifact(printingValidationArtifact);
          printing.validation = JSON.parse(await fsp.readFile(validationFile, "utf8"));
        } catch (error) {
          printing.validation = { status: "ERROR", valid: false, error: error.message };
        }
      }
      if (printingKitArtifact && printing.kit.status === "ready") {
        try {
          const { file: kitFile } = await resolveArtifact(printingKitArtifact);
          const kit = JSON.parse(await fsp.readFile(kitFile, "utf8"));
          if (!Array.isArray(kit.parts)) throw new Error("Registered printed kit has no parts");
          printing.parts = await Promise.all(kit.parts.map(async (part) => {
            try {
              if (kit.schemaVersion === 2) {
                const dimensions = part.bbox?.min && part.bbox?.max
                  ? part.bbox.max.map((value, index) => Number(value) - Number(part.bbox.min[index]))
                  : undefined;
                if (part.files) {
                  for (const format of ["preview", "step", "stl", "threeMf"]) {
                    if (part.files[format]) await resolveNested(kitFile, part.files[format]);
                  }
                  const base = `/workspace/printed-part?project=${encodeURIComponent(project.id)}&part=${encodeURIComponent(part.id)}`;
                  return {
                    id: part.id,
                    quantity: part.quantity,
                    interface: part.interface,
                    dimensionsMm: dimensions,
                    occurrenceId: part.occurrenceId,
                    status: "ready",
                    previewUrl: part.files.preview ? `${base}&format=preview` : null,
                    stepUrl: `${base}&format=step`,
                    stlUrl: `${base}&format=stl`,
                    threeMfUrl: `${base}&format=threeMf`,
                    files: part.files,
                  };
                }
                const base = `/workspace/artifact?project=${encodeURIComponent(project.id)}&artifact=`;
                return {
                  id: part.id,
                  quantity: part.quantity,
                  interface: part.interface,
                  dimensionsMm: dimensions,
                  occurrenceId: part.occurrenceId,
                  status: "ready",
                  previewUrl: cadSnapshotArtifact ? `/workspace/cad-snapshot?project=${encodeURIComponent(project.id)}` : null,
                  stepUrl: cadStepArtifact ? `${base}${encodeURIComponent(cadStepArtifact.id)}` : null,
                  stlUrl: cadStlArtifact ? `${base}${encodeURIComponent(cadStlArtifact.id)}` : null,
                  files: {
                    step: cadStepArtifact ? publicArtifact(cadStepArtifact) : null,
                    stl: cadStlArtifact ? publicArtifact(cadStlArtifact) : null,
                  },
                };
              }
              for (const format of ["preview", "step", "stl"]) await resolveNested(kitFile, part.files?.[format]);
              const base = `/workspace/printed-part?project=${encodeURIComponent(project.id)}&part=${encodeURIComponent(part.id)}`;
              return {
                id: part.id, quantity: part.quantity, interface: part.interface, dimensionsMm: part.dimensions_mm,
                status: "ready", previewUrl: `${base}&format=preview`, stepUrl: `${base}&format=step`, stlUrl: `${base}&format=stl`, files: part.files,
              };
            } catch (error) {
              return { id: part.id, quantity: part.quantity, interface: part.interface, dimensionsMm: part.dimensions_mm, status: "error", error: error.message };
            }
          }));
        } catch (error) {
          printing.kit = { ...printing.kit, status: "error", error: error.message };
        }
      }
      if (firmwareManifestArtifact) {
        try {
          const { file: manifestFile } = await resolveArtifact(firmwareManifestArtifact);
          const manifest = JSON.parse(await fsp.readFile(manifestFile, "utf8"));
          if (manifest.schemaVersion !== 1 || manifest.status !== "BUILT_UNFLASHED" || !manifest.artifacts) throw new Error("Registered firmware manifest is incompatible");
          const typeByKey = {
            mergedBin: "firmware.merged_bin", applicationBin: "firmware.application_bin", partitionsBin: "firmware.partitions_bin",
            elf: "firmware.elf", map: "firmware.map", sourceLock: "lock.firmware_source",
            testContract: "contract.firmware_test", buildReport: "report.firmware_build",
          };
          for (const [key, entry] of Object.entries(manifest.artifacts)) {
            await resolveNested(manifestFile, entry);
            const registered = latest("engineering.firmware", typeByKey[key]);
            if (!registered || registered.bytes !== entry.bytes || registered.sha256 !== entry.sha256 || path.basename(registered.path) !== entry.path) throw new Error(`Firmware artifact ${key} does not match its registered evidence`);
          }
          if (manifest.firmwareSha256 !== manifest.artifacts.mergedBin.sha256 || manifest.testContractSha256 !== manifest.artifacts.testContract.sha256) throw new Error("Firmware approval binding does not match its artifacts");
          const contract = JSON.parse(await fsp.readFile((await resolveNested(manifestFile, manifest.artifacts.testContract)).file, "utf8"));
          const report = JSON.parse(await fsp.readFile((await resolveNested(manifestFile, manifest.artifacts.buildReport)).file, "utf8"));
          let hil = { status: "PHYSICAL_APPROVAL_REQUIRED", results: [] };
          if (firmwareHilArtifact) { const { file: hilFile } = await resolveArtifact(firmwareHilArtifact); hil = JSON.parse(await fsp.readFile(hilFile, "utf8")); }
          firmware = { status: "ready", manifest, report, hil, tests: (contract.tests ?? []).map((item) => ({ ...item, result: hil.results?.find((result) => result.id === item.id) ?? null })) };
        } catch (error) {
          firmware = { status: "error", tests: [], error: error.message };
        }
      }
      const downloads = (await Promise.all(projectArtifacts.map(async (artifact) => {
        try {
          await resolveArtifact(artifact);
          return { ...publicArtifact(artifact), status: "ready", url: `/workspace/artifact?project=${encodeURIComponent(project.id)}&artifact=${encodeURIComponent(artifact.id)}` };
        } catch (error) {
          return { ...publicArtifact(artifact), status: "error", error: error.message };
        }
      }))).filter((artifact) => artifact.id);
      return {
        id: project.id,
        prompt: project.prompt ?? "",
        title: project.title,
        objective: project.objective,
        status: project.status,
        successCriteria: project.successCriteria ?? [],
        constraints: project.constraints ?? {},
        assumptions: project.assumptions ?? [],
        openQuestions: project.openQuestions ?? [],
        decisions: project.decisions ?? [],
        designHighlights: project.viewer?.designHighlights ?? [],
        referenceImages: project.viewer?.referenceImages ?? [],
        updatedAt: project.updatedAt ?? project.createdAt ?? null,
        generation: project.generation ?? null,
        productGraph: project.productGraph ?? null,
        site,
        tasks: (project.tasks ?? []).map((task) => ({
          id: task.id,
          title: task.title,
          status: task.status,
          capability: task.capability,
          blockers: task.blockers,
          outputs: task.outputs,
        })),
        artifacts,
        downloads,
        fem,
        printing,
        firmware,
        electronics,
        structure,
      };
    } catch (error) {
      if (requested || error.code !== "ENOENT") throw error;
    }
  }
  return null;
}

export async function registeredArtifactForRoute({ workspace, workspaceRoot, module, type, candidateId = null }) {
  const matching = workspace?.artifacts.filter((artifact) => artifact.module === module && artifact.type === type) ?? [];
  let artifact = matching.at(-1);
  if (candidateId) {
    const candidate = workspace?.structure?.status === "ready"
      ? workspace.structure.candidates.find((item) => item.id === candidateId)
      : null;
    const expectedPath = candidate?.preview?.status === "ready" ? candidate.preview.path : null;
    artifact = expectedPath ? matching.find((item) => item.path === expectedPath) : null;
  }
  if (!artifact) return null;
  return { artifact, ...(await resolveRegisteredArtifact(workspaceRoot, artifact)) };
}

export async function registeredArtifactByIdForRoute({ workspace, workspaceRoot, id }) {
  const artifact = workspace?.artifacts.find((item) => item.id === id);
  if (!artifact) return null;
  return { artifact, ...(await resolveRegisteredArtifact(workspaceRoot, artifact)) };
}

export async function printedPartForRoute({ workspace, workspaceRoot, partId, format }) {
  const kitArtifact = workspace?.artifacts.filter((artifact) => artifact.module === "manufacturing.3d-printing" && artifact.type === "manifest.printed_kit").at(-1);
  if (!kitArtifact || !["preview", "step", "stl", "threeMf"].includes(format)) return null;
  const { file: kitFile } = await resolveRegisteredArtifact(workspaceRoot, kitArtifact);
  const kit = JSON.parse(await fsp.readFile(kitFile, "utf8"));
  const part = Array.isArray(kit.parts) ? kit.parts.find((item) => item.id === partId) : null;
  if (!part?.files?.[format]) return null;
  return { part, format, ...(await resolveNestedArtifact(workspaceRoot, kitFile, part.files[format])) };
}

export async function electronicsAssetForRoute({ workspace, workspaceRoot, relativePath }) {
  if (!relativePath || path.isAbsolute(relativePath) || relativePath.includes("..")) return null;
  const bundleArtifact = workspace?.artifacts.filter((artifact) => artifact.module === "engineering.electronics-planning" && artifact.type === "bundle.electronics").at(-1);
  if (!bundleArtifact) return null;
  const { file: bundleFile } = await resolveRegisteredArtifact(workspaceRoot, bundleArtifact);
  const bundle = JSON.parse(await fsp.readFile(bundleFile, "utf8"));
  const entry = Array.isArray(bundle.files) ? bundle.files.find((candidate) => candidate.path === relativePath) : null;
  if (!entry) return null;
  return resolveNestedArtifact(workspaceRoot, bundleFile, entry);
}

export async function siteCaptureFileForRoute({ workspace, workspaceRoot, relativePath }) {
  if (workspace?.site?.status !== "ready" || !workspace.site.evidence) return null;
  if (typeof relativePath !== "string" || path.isAbsolute(relativePath)) throw new Error("Site evidence path must be relative");
  const record = workspace.site.evidence.files?.find((item) => item.path === relativePath);
  if (!record) throw new Error("Site evidence file is not indexed");
  const captureRoot = path.join(workspaceRoot, "projects", workspace.id, "captures", `${workspace.site.captureId}.sindriscan`);
  const manifestFile = path.join(captureRoot, "manifest.json");
  const manifestHash = crypto.createHash("sha256").update(await fsp.readFile(manifestFile)).digest("hex");
  if (manifestHash !== workspace.site.evidence.capture_sha256) throw new Error("Site capture manifest changed");
  const file = path.resolve(captureRoot, relativePath);
  if (!safeInside(captureRoot, file)) throw new Error("Site evidence path escapes capture");
  const stat = await fsp.stat(file).catch(() => null);
  if (!stat?.isFile() || stat.size !== record.bytes) throw new Error("Site evidence file size changed");
  const digest = crypto.createHash("sha256").update(await fsp.readFile(file)).digest("hex");
  if (digest !== record.sha256) throw new Error("Site evidence file hash changed");
  return { file, stat, digest };
}
