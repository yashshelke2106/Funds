import { portfolioOverlap, sharedHoldings } from "../lib/calc.js";
import { h, tableRoles } from "../lib/dom.js";
import { crore, list, monthShort, pct, plural, points, samePct, shortName, signed, weight } from "../lib/format.js";
import { compareHash, fundHash, MAX_COMPARE } from "../lib/routes.js";
import { LABEL } from "../lib/words.js";
import { miniBar } from "../ui/bar.js";
import { searchBox } from "../ui/search.js";
import { part } from "./fund.js";

const TOP = 10;
const go = (slugs) => (location.hash = compareHash(slugs));

function picker(ctx, chosen) {
  const slugs = chosen.map((f) => f.slug);
  return h("div", { class: "picks" }, chosen.map((f) => h("p", { class: "pick-one" }, h("a", { href: fundHash(f.slug) }, f.name),
    h("button", { type: "button", "aria-label": `Remove ${f.name}`, onclick: () => go(slugs.filter((s) => s !== f.slug)) }, "Remove"))),
  chosen.length < MAX_COMPARE ? searchBox({ funds: ctx.funds, exclude: slugs, showLabel: true, label: chosen.length ? "Add another fund" : "Choose the first fund", placeholder: "Fund or fund house", onpick: (f) => go([...slugs, f.slug]) }) : null);
}

function starters({ funds, meta }) {
  const large = funds.filter((f) => f.category === meta.label.category && f.portfolio).sort((a, b) => a.portfolio.active_share - b.portfolio.active_share);
  const pairs = [[large[0], large.at(-1)], [large[0], large[1]]];
  const why = ["the closest to the index with the farthest from it", "the two closest to the index"];
  return h("ul", { class: "starters" }, pairs.map(([a, b], i) => h("li", null, h("a", { href: compareHash([a.slug, b.slug]) }, `${shortName(a.name)} and ${shortName(b.name)}`), `: among large-cap funds, ${why[i]}`)));
}

function bars(funds) {
  return h("div", { class: "stack" }, funds.map((f) => h("div", null, h("p", null, h("b", null, f.name), f.portfolio ? ` ${samePct(f.portfolio.active_share)} is the same as the ${f.benchmark}` : " portfolio not collected"),
    f.portfolio ? miniBar(f.portfolio.active_share, true) : null)));
}

function table(funds) {
  const missing = "not collected";
  const row = (name, value) => h("tr", null, h("th", { scope: "row" }, name), funds.map((f) => h("td", { "data-fund": shortName(f.name) }, value(f) ?? missing)));
  const p = (get) => (f) => (f.portfolio ? get(f.portfolio, f) : null);
  const money = (get) => (f) => (f.fees ? get(f.fees.regular, f) : null);
  const gain = (key) => (f) => {
    const w = f.returns?.regular[key];
    if (!f.returns) return null;
    if (!w || w.status !== "ok") return "no result";
    return [signed(w.excess * 100), h("span", { class: "under" }, w.distinguishable === null ? "not tested" : w.distinguishable ? "more than luck" : "could be luck")];
  };
  return tableRoles(h("table", { class: "versus" }, h("caption", { class: "sr" }, "The funds side by side"),
    h("thead", null, h("tr", null, h("td"), funds.map((f) => h("th", { scope: "col" }, shortName(f.name))))),
    h("tbody", null,
      row("Compared with", (f) => f.benchmark),
      row("Portfolio month", p((x) => monthShort(x.month))),
      row("Same as its index", p((x) => samePct(x.active_share))),
      row("Average of the months measured", p((x) => `${samePct(x.active_share_mean)} over ${x.months}`)),
      row("In stocks outside the index", p((x) => pct(x.out_of_index_weight))),
      row("Stocks held", p((x) => x.stocks_in_file)),
      row("Net assets", p((x) => crore(x.net_assets_crore))),
      funds.some((f) => f.label) ? row("Label", (f) => (f.label ? LABEL[f.label] : "none")) : null,
      row("Yearly fee, regular plan", money((x) => pct(x.ter, 2))),
      row("Fee above an index fund, points", money((x) => points(x.gap))),
      row("Two years against the index, points a year", gain("24m")),
      row("Five years against an index fund, points a year", gain("long")))));
}

export function comparePage(ctx, funds, unknown) {
  const held = funds.filter((f) => f.portfolio);
  const pairs = held.flatMap((a, i) => held.slice(i + 1).map((b) => ({ a, b, same: portfolioOverlap(a.holdings, b.holdings) })));
  const shared = held.length > 1 ? sharedHoldings(held.map((f) => f.holdings)) : [];
  const mixed = new Set(held.map((f) => f.benchmark_id)).size > 1;
  const names = funds.map((f) => shortName(f.name));
  const later = new Set(held.map((f) => f.portfolio.month)).size > 1;
  return {
    title: funds.length > 1 ? `${names.join(" vs ")}` : "Compare funds",
    band: [h("h1", null, "Compare funds"), h("p", { class: "sub" }, "Put two or three funds side by side and see how much of their portfolios is identical."),
      unknown ? h("p", { class: "missing small" }, `${plural(unknown, "address")} in this link did not match a fund and ${unknown === 1 ? "was" : "were"} left out.`) : null,
      picker(ctx, funds), funds.length ? bars(funds) : null,
      mixed ? h("p", { class: "note-band" }, "These funds are measured against different indexes, so a longer bar does not mean two funds are more alike.") : null],
    body: [
      funds.length < 2 ? part("Pairs to start with", null, starters(ctx)) : null,
      pairs.length ? part("What they share", h("p", null, "Overlap: for every stock both funds hold, the smaller of the two weights, added up. 100% would be the same portfolio."),
        h("div", { class: "stack light" }, pairs.map((x) => h("div", null, h("p", null, h("b", null, pct(x.same)), ` of ${shortName(x.a.name)} and ${shortName(x.b.name)} is identical`), miniBar(1 - x.same, true)))),
        later ? h("p", { class: "note" }, `The portfolios are from different months: ${list(held.map((f) => `${shortName(f.name)}, ${monthShort(f.portfolio.month)}`))}.`) : null,
        shared.length ? h("table", { class: "holdings shared" }, h("caption", null, `Largest holdings in common: ${Math.min(TOP, shared.length)} of ${shared.length}`),
          h("thead", null, h("tr", null, h("th", { scope: "col" }, "Stock"), held.map((f) => h("th", { scope: "col" }, shortName(f.name))))),
          h("tbody", null, shared.slice(0, TOP).map((s) => h("tr", null, h("th", { scope: "row" }, s.name), s.weights.map((w) => h("td", null, weight(w))))))) : h("p", null, held.length > 2 ? "No stock is held by all of them." : "These funds have no stock in common.")) : null,
      funds.length > 1 && held.length < 2 ? part("What they share", null, h("p", null, "This needs the portfolios of at least two funds, and they have not been collected for these.")) : null,
      funds.length > 1 ? part("Side by side", h("p", null, "Fees and returns are collected for large-cap funds only and are for regular plans."), table(funds)) : null],
  };
}

