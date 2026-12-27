import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { rootDir } from "./runtime.mjs";

const repositoryRoot = path.resolve(rootDir, "../..");

async function sha256File(file) {
  const bytes = await fs.readFile(file);
  return crypto.createHash("sha256").update(bytes).digest("hex");
}

function inside(root, candidate) {
  const relative = path.relative(root, candidate);
  return relative === "" || (!relative.startsWith(`..${path.sep}`) && relative !== ".." && !path.isAbsolute(relative));
}

export async function resolvePrintSource(projectSlug, expectedSha256) {
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(projectSlug || "")) throw new Error("print prepare requires a valid project slug");
  if (!/^[0-9a-f]{64}$/.test(expectedSha256 || "")) throw new Error("print prepare requires the registered 3MF SHA-256");
  const projectFile = path.join(repositoryRoot, "projects", projectSlug, "project.json");
  const project = JSON.parse(await fs.readFile(projectFile, "utf8"));
  const records = (project.artifacts || [])
    .filter((item) => item.module === "manufacturing.3d-printing" && item.type === "print.3mf")
    .sort((a, b) => String(b.recordedAt || "").localeCompare(String(a.recordedAt || "")));
  const record = records.find((item) => item.sha256 === expectedSha256);
  if (!record) throw new Error("caller SHA-256 is not registered as a current print.3mf artifact");
  const artifact = path.resolve(repositoryRoot, record.path);
  if (!inside(repositoryRoot, artifact)) throw new Error("registered print artifact escapes the repository");
  const actualHash = await sha256File(artifact);
  const stat = await fs.stat(artifact);
  if (!stat.isFile() || stat.size !== record.bytes || actualHash !== record.sha256) {
    throw new Error("registered print artifact hash or size has changed");
  }
  const outputDir = path.dirname(artifact);
  const validationFile = path.join(outputDir, "validation.json");
  const validation = JSON.parse(await fs.readFile(validationFile, "utf8"));
  if (validation.valid !== true || validation.artifactIntegrity !== true || validation.partLabelGate !== true) {
    throw new Error("print package did not pass geometry, label and artifact-integrity gates");
  }
  return {
    id: `${projectSlug}-${record.recordedAt || "registered"}`,
    artifact3mf: artifact,
    artifacts: { threeMf: { path: artifact, sha256: actualHash, bytes: stat.size } },
    printValidation: validation,
  };
}
