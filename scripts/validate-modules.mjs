import { loadModules } from "./lib/modules.mjs";

for (const { manifest } of await loadModules()) {
  process.stdout.write(`validated ${manifest.id}@${manifest.version}\n`);
}
