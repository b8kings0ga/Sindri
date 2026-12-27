const API = process.env.SINDRI_3D_API || "http://127.0.0.1:8789";
const [command, jobId, ...rest] = process.argv.slice(2);

async function request(path, method = "GET", payload) {
  const response = await fetch(`${API}${path}`, {
    method,
    headers: payload ? { "content-type": "application/json" } : undefined,
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || `${response.status}`);
  return value;
}

let result;
if (command === "prepare") {
  const [artifactSha256] = rest;
  if (!jobId || !artifactSha256) throw new Error("prepare requires <project-slug> <registered-3mf-sha256>");
  result = await request("/api/print-jobs/prepare", "POST", { project: jobId, artifactSha256 });
}
else if (command === "status") result = jobId ? await request(`/api/print-jobs/${jobId}`) : await request("/api/state").then(({ printJob, printer }) => ({ job: printJob, printer }));
else if (["pause", "resume", "cancel"].includes(command)) result = await request(`/api/print-jobs/${jobId}/${command}`, "POST", {});
else if (command === "approve") {
  const [artifactSha256, nonce] = rest;
  if (!jobId || !artifactSha256 || !nonce) throw new Error("approve requires <job-id> <artifact-sha256> <nonce>");
  result = await request(`/api/print-jobs/${jobId}/approve`, "POST", { artifactSha256, nonce, plateClear: true });
} else if (command === "vision") {
  const [anomaly, confidence, ...note] = rest;
  result = await request(`/api/print-jobs/${jobId}/vision`, "POST", { anomaly: anomaly === "true", confidence: Number(confidence), note: note.join(" ") });
} else {
  process.stderr.write("Usage: sindri-3d-print prepare <project> <sha256> | <status|approve|pause|resume|cancel|vision> [args]\n");
  process.exit(2);
}
process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
