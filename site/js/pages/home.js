import { h } from "../lib/dom.js";
import { list, month, split } from "../lib/format.js";
import { fundHash, fundsHash, methodHash } from "../lib/routes.js";
import { homeFindings } from "../lib/words.js";
import { allFunds } from "../ui/charts.js";
import { searchBox } from "../ui/search.js";

export function home({ meta, funds }) {
  const drawn = funds.filter((f) => f.portfolio);
  const older = drawn.map((f) => f.portfolio.month).filter((m) => m !== meta.release);
  const index = Object.fromEntries(meta.benchmarks.map((b) => [b.benchmark_id, b.label]));
  const chart = allFunds({ funds: drawn, categories: meta.categories, describe: (f) => {
    const { same, different } = split(f.portfolio.active_share);
    return `${same}% the same as the ${index[f.benchmark_id]}, ${different}% different.`;
  } });
  const find = searchBox({ funds, big: true, label: "Find a fund or fund house", showLabel: true, placeholder: "For example, SBI or mid cap",
    onpick: (f) => (location.hash = fundHash(f.slug)),
    onmatch: chart.highlight });
  return {
    title: "How much of your fund is just the index?",
    band: [h("div", { class: "hero" }, h("div", null, h("h1", null, "How much of your fund is just the index?"), find),
      h("div", { class: "findings" }, homeFindings(meta, funds).map((t) => h("p", null, t)), h("p", { class: "when" }, `Portfolios of ${month(meta.release)}${older.length ? `; ${older.length} funds of ${list([...new Set(older)].map(month))}` : ""}. Fees and returns: large-cap funds only.`))),
      h("figure", { class: "picture" }, h("figcaption", null, "Each dot is one fund, placed by how much of it is the same as its index. The short line marks the middle fund of a category."), chart.root,
        h("p", { class: "keys", "aria-hidden": "true" }, "Arrow keys move between funds. Enter opens one."))],
    body: [h("section", { class: "part" }, h("div", { class: "margin" }, h("h2", null, "How to read this")),
      h("div", { class: "content prose" },
        h("p", null, "A fund and its index hold many of the same stocks. For every stock, the smaller of the two weights is money the fund invests exactly as an "
          + "index fund would. Added up, that is the part we call the same. The rest is what the manager does differently, and it is known as active share."),
        h("p", null, "Compare a fund with others in its own category. Each category has its own index, and an index with much of its money in a few large "
          + "companies is easier to resemble than one spread thinly over 250, so the same percentage means different things in two rows."),
        h("p", null, "A fund that is mostly the same as its index can still do better or worse than it. Only the part that is different can put it ahead, and the fee is charged on the whole."),
        h("p", null, h("a", { href: fundsHash() }, `See all ${funds.length} funds as a table`), " or read ", h("a", { href: methodHash() }, "how the figures are made"), ".")))],
  };
}
