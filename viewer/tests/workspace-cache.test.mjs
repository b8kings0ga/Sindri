import assert from "node:assert/strict";
import test from "node:test";
import { createWorkspaceCache } from "../server/workspace-cache.mjs";

test("workspace cache reuses a verified snapshot inside its freshness window", async () => {
  let clock = 1_000;
  let loads = 0;
  const cache = createWorkspaceCache({
    load: async () => ({ revision: ++loads }),
    maxAgeMs: 10_000,
    now: () => clock,
  });

  const first = await cache.get("frame");
  clock += 1_000;
  const second = await cache.get("frame");

  assert.equal(loads, 1);
  assert.deepEqual(second.value, first.value);
  assert.equal(second.meta.state, "fresh");
  assert.equal(second.meta.ageMs, 1_000);
});

test("workspace cache serves stale immediately and coalesces background verification", async () => {
  let clock = 2_000;
  let loads = 0;
  let release;
  const pending = new Promise((resolve) => { release = resolve; });
  const cache = createWorkspaceCache({
    load: async () => {
      loads += 1;
      if (loads === 1) return { revision: 1 };
      await pending;
      return { revision: 2 };
    },
    maxAgeMs: 100,
    now: () => clock,
  });

  await cache.get("frame");
  clock += 101;
  const staleA = await cache.get("frame");
  const staleB = await cache.get("frame");
  assert.equal(staleA.meta.state, "stale");
  assert.equal(staleA.meta.refreshing, true);
  assert.deepEqual(staleB.value, { revision: 1 });
  assert.equal(loads, 2);

  release();
  const refreshed = await cache.get("frame", { fresh: true });
  assert.deepEqual(refreshed.value, { revision: 2 });
  assert.equal(loads, 2);
});

test("workspace cache preserves the last verified snapshot when background verification fails", async () => {
  let clock = 3_000;
  let loads = 0;
  const cache = createWorkspaceCache({
    load: async () => {
      loads += 1;
      if (loads === 1) return { revision: 1 };
      throw new Error("artifact hash mismatch");
    },
    maxAgeMs: 10,
    now: () => clock,
  });

  await cache.get("frame");
  clock += 11;
  await cache.get("frame");
  await new Promise((resolve) => setImmediate(resolve));
  const stale = await cache.get("frame");

  assert.deepEqual(stale.value, { revision: 1 });
  assert.equal(stale.meta.state, "stale");
  assert.match(stale.meta.error, /hash mismatch/);
});

test("workspace cache supports explicit verification and invalidation", async () => {
  let loads = 0;
  const cache = createWorkspaceCache({ load: async () => ({ revision: ++loads }) });

  await cache.get("frame");
  const forced = await cache.get("frame", { fresh: true });
  assert.equal(forced.value.revision, 2);
  cache.invalidate("frame");
  const rebuilt = await cache.get("frame");
  assert.equal(rebuilt.value.revision, 3);
});
