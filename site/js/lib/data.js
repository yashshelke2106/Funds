// The published files, fetched once each, and the reader's two small preferences.
const BASE = "data/v1/";
const cache = new Map();

export class LoadError extends Error {}

function get(path) {
  if (!cache.has(path)) {
    const wanted = fetch(BASE + path)
      .then((r) => {
        if (!r.ok) throw new LoadError(`${path}: the server answered ${r.status}`);
        return r.json();
      })
      .catch((e) => {
        cache.delete(path); // so that "Try again" really tries again
        throw e instanceof LoadError ? e : new LoadError(`${path}: ${e.message}`);
      });
    cache.set(path, wanted);
  }
  return cache.get(path);
}

export const loadMeta = () => get("meta.json");
export const loadFunds = () => get("funds.json").then((d) => d.funds);
export const loadFund = (slug) => get(`funds/${slug}.json`);

// localStorage can be missing or forbidden (private windows, sandboxed frames). The page works without it.
export function recall(key) {
  try {
    return localStorage.getItem(`cim-${key}`);
  } catch {
    return null;
  }
}

export function remember(key, value) {
  try {
    localStorage.setItem(`cim-${key}`, value);
  } catch {
    /* nothing to do: the choice lasts until the page is closed */
  }
}
