#!/usr/bin/env node
import { pathToFileURL } from "node:url";
import { defaultRoot, findModule, loadModules } from "./lib/modules.mjs";
import {
  addRunArtifact,
  closeRun,
  createProduct,
  createRun,
  executeRunCommand,
  listModuleSummaries,
} from "./lib/pipeline.mjs";

const usage = `Usage:
  npm run sindri -- module list [--json]
  npm run sindri -- module show <module-id> [--json]
  npm run sindri -- module validate
  npm run sindri -- product create <slug> --prompt <text>
  npm run sindri -- run create <product>
  npm run sindri -- run command <product> <run-id> <module-id> <command> -- [args]
  npm run sindri -- run artifact <product> <run-id> --type <type> --path <path> --module <module-id>
  npm run sindri -- run close <product> <run-id> --status <completed|blocked|failed>`;

function option(args, name) {
  const index = args.indexOf(name);
  if (index === -1 || !args[index + 1]) throw new Error(`${name} is required`);
  return args[index + 1];
}

function printJson(io, value) {
  io.stdout.write(`${JSON.stringify(value, null, 2)}\n`);
}

export async function main(argv = process.argv.slice(2), { root = defaultRoot, io = process } = {}) {
  const [group, action, ...args] = argv;
  if (!group || ["help", "--help", "-h"].includes(group)) {
    io.stdout.write(`${usage}\n`);
    return 0;
  }

  if (group === "module" && action === "validate") {
    const modules = await loadModules({ root });
    for (const { manifest } of modules) io.stdout.write(`validated ${manifest.id}@${manifest.version}\n`);
    return 0;
  }
  if (group === "module" && action === "list") {
    const modules = await listModuleSummaries({ root });
    if (args.includes("--json")) printJson(io, modules);
    else for (const module of modules) io.stdout.write(`${module.id}\t${module.version}\t${module.name}\n`);
    return 0;
  }
  if (group === "module" && action === "show") {
    const module = await findModule(args[0], { root });
    printJson(io, module.manifest);
    return 0;
  }
  if (group === "product" && action === "create") {
    printJson(io, await createProduct({ root, slug: args[0], prompt: option(args, "--prompt") }));
    return 0;
  }
  if (group === "run" && action === "create") {
    printJson(io, await createRun({ root, slug: args[0] }));
    return 0;
  }
  if (group === "run" && action === "command") {
    const separator = args.indexOf("--");
    const fixed = separator === -1 ? args : args.slice(0, separator);
    const extra = separator === -1 ? [] : args.slice(separator + 1);
    const result = await executeRunCommand({
      root,
      slug: fixed[0],
      runId: fixed[1],
      moduleId: fixed[2],
      commandName: fixed[3],
      args: extra,
    });
    printJson(io, result.step);
    return result.exitCode;
  }
  if (group === "run" && action === "artifact") {
    printJson(io, await addRunArtifact({
      root,
      slug: args[0],
      runId: args[1],
      type: option(args, "--type"),
      artifactPath: option(args, "--path"),
      moduleId: option(args, "--module"),
    }));
    return 0;
  }
  if (group === "run" && action === "close") {
    printJson(io, await closeRun({ root, slug: args[0], runId: args[1], status: option(args, "--status") }));
    return 0;
  }
  throw new Error(`unknown command\n${usage}`);
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    process.exitCode = await main();
  } catch (error) {
    process.stderr.write(`sindri: ${error.message}\n`);
    process.exitCode = 1;
  }
}
