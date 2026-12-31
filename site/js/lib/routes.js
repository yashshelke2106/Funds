// Pages live in the hash, made of letters, digits and hyphens only: #funds, #funds-large-cap, #fund-uti-large-cap,
// #compare-uti-large-cap-vs-sbi-large-cap, #method, #method-checks. The publisher guarantees that no slug contains "-vs-".
const SAFE = /^[A-Za-z0-9-]*$/;
const SEPARATOR = "-vs-";
export const MAX_COMPARE = 3;

export const slugify = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
export const fundHash = (slug) => `#fund-${slug}`;
export const fundsHash = (category) => (category ? `#funds-${slugify(category)}` : "#funds");
export const compareHash = (slugs) => (slugs.length ? `#compare-${slugs.join(SEPARATOR)}` : "#compare");
export const methodHash = (section) => (section ? `#method-${section}` : "#method");

export function parse(hash) {
  const h = hash.replace(/^#/, "").replace(/\/$/, "");
  if (!SAFE.test(h)) return { page: "unknown" };
  if (h === "" || h === "home") return { page: "home" };
  if (h === "funds") return { page: "funds", category: null };
  if (h.startsWith("funds-")) return { page: "funds", category: h.slice(6) };
  if (h.startsWith("fund-")) return { page: "fund", slug: h.slice(5) };
  if (h === "compare") return { page: "compare", slugs: [] };
  if (h.startsWith("compare-")) {
    const slugs = [...new Set(h.slice(8).split(SEPARATOR).filter(Boolean))];
    return { page: "compare", slugs: slugs.slice(0, MAX_COMPARE) };
  }
  if (h === "method") return { page: "method", section: null };
  if (h.startsWith("method-")) return { page: "method", section: h.slice(7) };
  return { page: "unknown" };
}
