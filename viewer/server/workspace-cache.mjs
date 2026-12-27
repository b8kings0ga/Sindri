import { createHash } from "node:crypto";

function defaultVersion(value) {
  return createHash("sha256").update(JSON.stringify(value)).digest("hex").slice(0, 16);
}

/**
 * Keep one verified workspace snapshot per project. Expired snapshots are
 * returned immediately while exactly one verification runs in the background;
 * callers may request a blocking verification with `fresh: true`.
 */
export function createWorkspaceCache({ load, maxAgeMs = 15_000, now = Date.now, version = defaultVersion }) {
  if (typeof load !== "function") throw new TypeError("workspace cache requires a load function");
  const entries = new Map();

  function publicSnapshot(entry, stale = false) {
    return {
      value: entry.value,
      meta: {
        checkedAt: new Date(entry.checkedAt).toISOString(),
        ageMs: Math.max(0, now() - entry.checkedAt),
        state: stale ? "stale" : "fresh",
        refreshing: Boolean(entry.refreshing),
        version: entry.version,
        ...(entry.error ? { error: entry.error } : {}),
      },
    };
  }

  function begin(key, existing = {}) {
    if (existing.refreshing) return existing.refreshing;
    const loading = Promise.resolve()
      .then(() => load(key))
      .then((value) => {
        const next = { value, checkedAt: now(), version: version(value), refreshing: null, error: null };
        entries.set(key, next);
        return next;
      })
      .catch((error) => {
        const current = entries.get(key);
        if (current && Object.hasOwn(current, "value")) {
          current.refreshing = null;
          current.error = error instanceof Error ? error.message : String(error);
        } else {
          entries.delete(key);
        }
        throw error;
      });
    existing.refreshing = loading;
    entries.set(key, existing);
    return loading;
  }

  async function get(key, { fresh = false } = {}) {
    const cacheKey = String(key || "");
    let entry = entries.get(cacheKey);
    if (!entry || !Object.hasOwn(entry, "value")) {
      entry = await begin(cacheKey, entry);
      return publicSnapshot(entry);
    }

    const expired = now() - entry.checkedAt >= maxAgeMs;
    if (fresh) {
      entry = await begin(cacheKey, entry);
      return publicSnapshot(entry);
    }
    if (!expired) return publicSnapshot(entry);

    if (!entry.refreshing) void begin(cacheKey, entry).catch(() => {});
    return publicSnapshot(entry, true);
  }

  return {
    get,
    invalidate(key) { entries.delete(String(key || "")); },
    clear() { entries.clear(); },
  };
}
