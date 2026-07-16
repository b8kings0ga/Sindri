import { spawn } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
export const rootDir = path.resolve(here, "..");
export const cadDir = path.join(rootDir, "cad");
export const agentcadBin = path.join(rootDir, ".venv", "bin", "agentcad");
export const pythonBin = path.join(rootDir, ".venv", "bin", "python");
export const print3mfScript = path.join(rootDir, "scripts", "export_print_3mf.py");
export const bambuStudioBin = "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio";
export const bambuMachineProfile = "/Applications/BambuStudio.app/Contents/Resources/profiles/BBL/machine/Bambu Lab A1 mini 0.4 nozzle.json";
export const bambuProcessProfile = path.join(rootDir, "config", "bambu", "a1mini-pla-efficient-support.json");
export const bambuFilamentProfile = path.join(rootDir, "config", "bambu", "a1mini-generic-pla.json");

export function safeLabel(value = "iteration") {
  return String(value)
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9\u4e00-\u9fff]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 42) || "iteration";
}

export function runProcess(command, args, options = {}, onLine = () => {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      cwd: options.cwd ?? rootDir,
      env: { ...process.env, ...options.env },
      stdio: [options.stdin ? "pipe" : "ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    let stdoutBuffer = "";
    let stderrBuffer = "";

    const consume = (kind, chunk) => {
      const value = chunk.toString();
      if (kind === "stdout") stdout += value;
      else stderr += value;
      const previous = kind === "stdout" ? stdoutBuffer : stderrBuffer;
      const lines = (previous + value).split(/\r?\n/);
      const rest = lines.pop() ?? "";
      if (kind === "stdout") stdoutBuffer = rest;
      else stderrBuffer = rest;
      for (const line of lines) if (line.trim()) onLine(kind, line);
    };

    child.stdout.on("data", (chunk) => consume("stdout", chunk));
    child.stderr.on("data", (chunk) => consume("stderr", chunk));
    child.on("error", reject);
    child.on("close", (code) => {
      if (stdoutBuffer.trim()) onLine("stdout", stdoutBuffer);
      if (stderrBuffer.trim()) onLine("stderr", stderrBuffer);
      if (code === 0) resolve({ stdout, stderr, code });
      else reject(Object.assign(new Error(stderr.trim() || `Process exited with ${code}`), { stdout, stderr, code }));
    });
    if (options.stdin) {
      child.stdin.write(options.stdin);
      child.stdin.end();
    }
  });
}

async function buildAndValidateBambuProject(versionDir, geometry3mf, onLine) {
  const projectDir = await fs.mkdtemp(path.join(os.tmpdir(), "sindri-3d-project-"));
  const sliceDir = await fs.mkdtemp(path.join(os.tmpdir(), "sindri-3d-slice-"));
  const output3mf = path.join(versionDir, "output.3mf");
  try {
    const settings = `${bambuMachineProfile};${bambuProcessProfile}`;
    await runProcess(
      bambuStudioBin,
      [
        "--debug=2",
        "--load-settings", settings,
        "--load-filaments", bambuFilamentProfile,
        "--arrange=0",
        "--ensure-on-bed",
        "--export-3mf", "output.3mf",
        "--outputdir", projectDir,
        geometry3mf,
      ],
      { cwd: rootDir },
      onLine,
    );
    await fs.copyFile(path.join(projectDir, "output.3mf"), output3mf);

    await runProcess(
      bambuStudioBin,
      ["--debug=2", "--arrange=0", "--slice=0", "--outputdir", sliceDir, output3mf],
      { cwd: rootDir },
      onLine,
    );

    const sliceResult = JSON.parse(await fs.readFile(path.join(sliceDir, "result.json"), "utf8"));
    const plate = sliceResult.sliced_plates?.[0];
    const filament = plate?.filaments?.[0];
    const sliceValid = sliceResult.return_code === 0 && Boolean(plate) && !plate.warning_message;
    const validationPath = path.join(versionDir, "print-validation.json");
    const validation = JSON.parse(await fs.readFile(validationPath, "utf8"));
    validation.slice_validation = {
      valid: sliceValid,
      slicer: "Bambu Studio 2.7.1.62",
      machine: "Bambu Lab A1 mini 0.4 nozzle",
      material: "Generic PLA",
      layer_height_mm: sliceResult.layer_height,
      estimated_time_seconds: Math.round(plate?.total_predication ?? 0),
      estimated_filament_g: Number((filament?.total_used_g ?? 0).toFixed(2)),
      estimated_model_filament_g: Number((filament?.main_used_g ?? 0).toFixed(2)),
      support_type: "normal(auto)",
      support_style: "snug",
      support_on_build_plate_only: true,
      warning: plate?.warning_message || null,
    };
    validation.valid = Boolean(validation.valid && sliceValid);
    await fs.writeFile(validationPath, `${JSON.stringify(validation, null, 2)}\n`, "utf8");
  } finally {
    await fs.rm(projectDir, { recursive: true, force: true });
    await fs.rm(sliceDir, { recursive: true, force: true });
    await fs.rm(geometry3mf, { force: true });
  }
}

export async function publishModel(label, onLine = () => {}) {
  const parseResult = (stdout = "") => stdout.trim().split(/\r?\n/).reverse().map((line) => {
    try { return JSON.parse(line); } catch { return null; }
  }).find(Boolean);

  let result;
  try {
    result = await runProcess(
      agentcadBin,
      ["run", "model.py", "--output", safeLabel(label), "--export", "stl,glb", "--render", "iso", "--no-daemon"],
      { cwd: cadDir },
      onLine,
    );
  } catch (error) {
    const parsedError = parseResult(error.stdout);
    throw new Error(parsedError?.error || error.message);
  }

  const parsed = parseResult(result.stdout);
  if (!parsed || parsed.status !== "success") throw new Error(parsed?.error || "CAD generation failed");
  const versionDir = path.join(cadDir, `v${parsed.version}_${safeLabel(label)}`);
  const geometry3mf = path.join(versionDir, "geometry.3mf");
  await runProcess(
    pythonBin,
    [print3mfScript, path.join(versionDir, "output.step"), geometry3mf, safeLabel(label)],
    { cwd: rootDir },
    onLine,
  );
  await buildAndValidateBambuProject(versionDir, geometry3mf, onLine);
  return parsed;
}

export async function readState() {
  const manifest = JSON.parse(await fs.readFile(path.join(cadDir, "agentcad.json"), "utf8"));
  const versions = [];
  for (const entry of await fs.readdir(cadDir, { withFileTypes: true })) {
    if (!entry.isDirectory() || !/^v\d+_/.test(entry.name)) continue;
    try {
      const meta = JSON.parse(await fs.readFile(path.join(cadDir, entry.name, "meta.json"), "utf8"));
      const printValidation = await fs.readFile(path.join(cadDir, entry.name, "print-validation.json"), "utf8")
        .then((value) => JSON.parse(value))
        .catch(() => null);
      versions.push({
        id: entry.name,
        version: meta.version ?? Number(entry.name.match(/^v(\d+)/)?.[1]),
        label: meta.label ?? entry.name.replace(/^v\d+_/, ""),
        status: meta.status ?? "success",
        createdAt: meta.timestamp ?? meta.created_at ?? meta.created ?? null,
        metrics: meta.metrics ?? {},
        printValidation,
        artifacts: {
          step: `/artifacts/${entry.name}/output.step`,
          stl: `/artifacts/${entry.name}/output.stl`,
          threeMf: `/artifacts/${entry.name}/output.3mf`,
          glb: `/artifacts/${entry.name}/output.glb`,
          preview: `/artifacts/${entry.name}/preview.png`,
          diff: `/artifacts/${entry.name}/diff_side.png`,
        },
      });
    } catch {
      // Failed versions may not have complete metadata.
    }
  }
  versions.sort((a, b) => b.version - a.version);
  return { project: manifest.name, runtime: manifest.runtime, versions, current: versions.find((item) => item.status === "success") ?? null };
}

export async function restoreVersion(versionId, onLine = () => {}) {
  if (!/^v\d+_[a-zA-Z0-9_\-\u4e00-\u9fff]+$/.test(versionId)) throw new Error("Invalid version id");
  const source = path.join(cadDir, versionId, "script.py");
  await fs.access(source);
  await fs.copyFile(source, path.join(cadDir, "model.py"));
  return publishModel(`restore-${versionId.match(/^v(\d+)/)?.[1]}`, onLine);
}
