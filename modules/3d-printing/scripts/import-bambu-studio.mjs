import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { savePrinterConfig } from "../server/bambu-mcp-client.mjs";

const [host, option] = process.argv.slice(2);
if (!host) {
  process.stderr.write("Usage: npm run print:import-studio -- <printer-ip>\n");
  process.exit(2);
}

const studioConfig = path.join(os.homedir(), "Library", "Application Support", "BambuStudio", "BambuStudio.conf");
const config = JSON.parse(await fs.readFile(studioConfig, "utf8"));
const records = Object.entries(config.user_access_code || config.access_code || {}).filter(([, code]) => String(code).trim());
if (records.length !== 1) throw new Error(`Expected exactly one Bambu Studio LAN access-code record, found ${records.length}`);
const [serial, studioAccessCode] = records[0];
let accessCode = studioAccessCode;
if (option === "--stdin-code") {
  accessCode = "";
  for await (const chunk of process.stdin) accessCode += chunk;
  accessCode = accessCode.trim();
  if (!accessCode) throw new Error("Missing access code on stdin");
}
await savePrinterConfig({ host, serial, accessCode });
process.stdout.write(`${JSON.stringify({ configured: true, source: "BambuStudio.conf", secretStoredIn: "macOS Keychain" })}\n`);
