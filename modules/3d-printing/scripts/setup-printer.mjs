import { savePrinterConfig } from "../server/bambu-mcp-client.mjs";

const [host, serial] = process.argv.slice(2);
if (!host || !serial) {
  process.stderr.write("Usage: npm run print:setup -- <printer-ip> <serial>\nAccess code is read from stdin and stored only in macOS Keychain.\n");
  process.exit(2);
}

let accessCode = "";
for await (const chunk of process.stdin) accessCode += chunk;
accessCode = accessCode.trim();
if (!accessCode) {
  process.stderr.write("Missing access code on stdin. Example: printf '%s' '<code>' | npm run print:setup -- <ip> <serial>\n");
  process.exit(2);
}

const result = await savePrinterConfig({ host, serial, accessCode });
process.stdout.write(`${JSON.stringify(result)}\n`);
