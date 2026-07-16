import { execFile } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const execFileAsync = promisify(execFile);
const here = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(here, "..");
const configPath = path.join(os.homedir(), ".config", "sindri", "3d-printing", "printer.json");
const keychainService = "Sindri 3D Printing A1 mini";
const keychainAccount = "access-code";
const mcpEntry = path.join(rootDir, "node_modules", "bambu-printer-mcp", "dist", "index.js");
const bambuStudioPath = "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio";

export const BAMBU_MCP_PIN = {
  package: "bambu-printer-mcp",
  version: "1.1.5",
  sourceSha: "a7a4444b413beb9d343b9ff3544e112b3ffe67af",
};

export async function readPrinterConfig() {
  try {
    const value = JSON.parse(await fs.readFile(configPath, "utf8"));
    if (!value.host || !value.serial) throw new Error("printer.json requires host and serial");
    return { host: String(value.host), serial: String(value.serial), model: "a1mini", name: value.name || "A1 mini" };
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
}

export async function savePrinterConfig({ host, serial, accessCode, name = "A1 mini" }) {
  if (!host || !serial || !accessCode) throw new Error("host, serial and accessCode are required");
  await fs.mkdir(path.dirname(configPath), { recursive: true, mode: 0o700 });
  await fs.writeFile(configPath, `${JSON.stringify({ host, serial, model: "a1mini", name }, null, 2)}\n`, { mode: 0o600 });
  await execFileAsync("/usr/bin/security", ["add-generic-password", "-U", "-s", keychainService, "-a", keychainAccount, "-w", accessCode]);
  return { configured: true, configPath, keychainService };
}

async function readAccessCode() {
  const { stdout } = await execFileAsync("/usr/bin/security", ["find-generic-password", "-s", keychainService, "-a", keychainAccount, "-w"]);
  return stdout.trim();
}

export async function printerConfigurationStatus() {
  const config = await readPrinterConfig();
  if (!config) return { configured: false, reason: `缺少 ${configPath}` };
  try {
    await readAccessCode();
    return { configured: true, name: config.name, model: config.model, hostConfigured: true, serialConfigured: true };
  } catch {
    return { configured: false, reason: `macOS Keychain 中缺少 ${keychainService}` };
  }
}

function parseToolResult(result, name) {
  if (result.isError) {
    const message = result.structuredContent?.message || result.content?.find((item) => item.type === "text")?.text || `${name} failed`;
    throw new Error(message.replace(/^Error:\s*/, ""));
  }
  if (result.structuredContent && Object.keys(result.structuredContent).length) return result.structuredContent;
  const text = result.content?.find((item) => item.type === "text")?.text;
  if (!text) return null;
  try { return JSON.parse(text); } catch { return text; }
}

export async function callBambuTool(name, args = {}) {
  const config = await readPrinterConfig();
  if (!config) throw new Error("打印机未配置；请先运行 npm run print:setup -- <IP> <序列号>");
  const accessCode = await readAccessCode().catch(() => { throw new Error("打印机访问码未写入 macOS Keychain"); });
  const transport = new StdioClientTransport({
    command: process.execPath,
    args: [mcpEntry],
    cwd: rootDir,
    stderr: "pipe",
    env: {
      ...process.env,
      MCP_TRANSPORT: "stdio",
      BAMBU_PRINTER_HOST: config.host,
      BAMBU_PRINTER_SERIAL: config.serial,
      BAMBU_PRINTER_ACCESS_TOKEN: accessCode,
      BAMBU_MODEL: "a1mini",
      BAMBU_STUDIO_PATH: bambuStudioPath,
    },
  });
  const client = new Client({ name: "sindri-3d-printing", version: "0.1.0" }, { capabilities: {} });
  try {
    await client.connect(transport);
    const result = await client.callTool({ name, arguments: { bambu_model: "a1mini", ...args } }, undefined, { timeout: 30_000 });
    return parseToolResult(result, name);
  } finally {
    await client.close().catch(() => {});
  }
}

async function configuredPrinterStatus() {
  const [status, config] = await Promise.all([callBambuTool("get_printer_status"), readPrinterConfig()]);
  const rawModel = status.raw?.model_id || status.raw?.device?.devModel || status.raw?.device?.dev_model;
  if (rawModel || !config) return { ...status, modelSource: rawModel ? "firmware" : "mcp" };
  const configuredModel = config.model === "a1mini" ? "A1 mini" : config.model;
  return {
    ...status,
    model: configuredModel,
    modelSource: "local-config",
    modelInferenceWarning: status.model && status.model !== configuredModel
      ? `MCP inferred ${status.model} without firmware model_id; using configured ${configuredModel}`
      : null,
  };
}

export const bambuAdapter = {
  configurationStatus: printerConfigurationStatus,
  status: configuredPrinterStatus,
  filaments: () => callBambuTool("get_printer_filaments", { nozzle_diameter: "0.4" }),
  resolveAms: (artifactPath) => callBambuTool("resolve_3mf_ams_slots", { three_mf_path: artifactPath, plate_index: 0, nozzle_diameter: "0.4" }),
  start: async (artifactPath, amsSlots) => {
    // bambu-printer-mcp 1.1.5 routes a path ending in `.gcode.3mf` through
    // `gcode_file`, which A1 mini firmware rejects with HMS_0500-0500-0001-0007.
    // The bytes are already a sliced 3MF project, so give the MCP an equivalent
    // `.3mf` alias to select its FTPS + `project_file` path with AMS metadata.
    const projectAlias = artifactPath.replace(/\.gcode\.3mf$/i, ".project.3mf");
    if (projectAlias === artifactPath) throw new Error("打印工件必须是 .gcode.3mf");
    await fs.copyFile(artifactPath, projectAlias);
    const result = await callBambuTool("print_3mf", {
      three_mf_path: projectAlias,
      connection_mode: "lan_mqtt_ftps",
      plate_index: 0,
      bed_type: "textured_plate",
      use_ams: true,
      ams_slots: amsSlots,
      bed_leveling: true,
      flow_calibration: true,
      vibration_calibration: true,
      timelapse: false,
    });

    // MQTT publish acknowledgement only confirms delivery to the broker. Wait
    // until firmware accepts the job so a rejected command is never reported as
    // a successful physical start.
    const deadline = Date.now() + 25_000;
    let latest;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 2_000));
      latest = await configuredPrinterStatus();
      const state = String(latest?.status || "").toUpperCase();
      const hms = latest?.raw?.hms;
      if (Array.isArray(hms) && hms.length) {
        const code = hms[0];
        throw new Error(`打印机拒绝启动命令（HMS ${Number(code.attr).toString(16)}-${Number(code.code).toString(16)}）`);
      }
      if (["PREPARE", "RUNNING", "PRINTING", "PAUSE"].includes(state)) return result;
    }
    throw new Error(`打印机未确认任务启动（当前状态 ${latest?.status || "unknown"}）`);
  },
  pause: () => callBambuTool("pause_print"),
  resume: () => callBambuTool("resume_print"),
  cancel: () => callBambuTool("cancel_print"),
  snapshot: (savePath, timeoutMs = 8_000) => callBambuTool("camera_snapshot", { save_path: savePath, timeout_ms: timeoutMs }),
};

export { configPath as printerConfigPath, keychainService };
