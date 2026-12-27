import { spawn } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
export const rootDir = path.resolve(here, "..");
export const bambuStudioBin = "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio";
export const bambuMachineProfile = "/Applications/BambuStudio.app/Contents/Resources/profiles/BBL/machine/Bambu Lab A1 mini 0.4 nozzle.json";
export const bambuProcessProfile = path.join(rootDir, "config", "bambu", "a1mini-pla-efficient-support.json");
export const bambuFilamentProfile = path.join(rootDir, "config", "bambu", "a1mini-generic-pla.json");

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
