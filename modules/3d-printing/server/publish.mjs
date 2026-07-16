import { publishModel } from "./cad-core.mjs";

const label = process.argv.slice(2).join(" ") || `manual-${Date.now()}`;
try {
  const result = await publishModel(label, (kind, line) => {
    if (kind === "stderr") process.stderr.write(`${line}\n`);
  });
  process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
} catch (error) {
  process.stderr.write(`${error.message}\n`);
  process.exitCode = 1;
}
