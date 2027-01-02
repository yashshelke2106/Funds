import { monthsOverdue } from "../lib/calc.js";
import { h, tableRoles } from "../lib/dom.js";
import { day, list, month, monthShort, number, pct, plural, points, prettyDates, prettyMonths, samePct } from "../lib/format.js";
import { fundHash, fundsHash, methodHash } from "../lib/routes.js";
import { staleNotice } from "../lib/words.js";

const SCHEMAS = "https://github.com/yashshelke2106/Funds/tree/main/schemas";
const p = (...text) => h("p", null, ...text);
const section = (id, title, ...content) => h("section", { class: "part", id }, h("div", { class: "margin" }, h("h2", null, title)), h("div", { class: "content" }, ...content));
const when = (d) => (d.length === 7 ? month(d) : day(d));

function table(caption, heads, rows, cls = "holdings stacks") {
  const cell = (c, i) => h(i ? "td" : "th", i ? { class: typeof c === "string" || Array.isArray(c) ? "words" : null, "data-title": heads[i] } : { scope: "row" }, h("span", null, typeof c === "number" ? number(c) : c));
  return tableRoles(h("table", { class: cls }, h("caption", null, caption), h("thead", null, h("tr", null, heads.map((x, i) => h("th", { scope: "col", class: typeof rows[0]?.[i] === "number" ? null : "words" }, x)))),
    h("tbody", null, rows.map((r) => h("tr", null, r.map(cell))))));
}

function checks(meta) {
  const c = meta.checks;
  if (c.status === "not_run") return section("checks", "Checks", p("The automatic release checks were not run for these files. This is a preview, not a release."));
  const word = { pass: "Passed", warn: "Passed with a note", fail: "Failed" };
  return section("checks", "Checks", p(`${c.checks.filter((x) => x.status !== "fail").length} of ${plural(c.checks.length, "check")} passed. A release is published only if none fails.`),
    table("Checks for this release", ["Check", "Result", "Detail"], c.checks.map((x) => [x.label, [h("b", { class: `state ${x.status}` }, word[x.status])], x.detail ? prettyDates(x.detail) : ""])));
}

function status(meta) {
  const late = monthsOverdue(meta.release, new Date());
  const notice = staleNotice(meta.release, late);
  const next = meta.next_release;
  const c = meta.counts;
  return section("status", "Data status",
    p(h("b", null, `This release holds portfolios up to ${month(meta.release)}.`), " ", notice ? notice.text : "No newer month is due yet."),
    p(`The next month, ${month(next.month)}, ${late.length ? "was" : "is"} due on ${day(next.due)}. Fund houses have to publish a month's portfolio within ten days of its end, and a new month is added here from the 12th.`),
    p(`It covers ${number(c.funds)} funds from ${number(c.fund_houses)} fund houses: ${number(c.with_portfolio)} with portfolios and ${number(c.with_fees_and_returns)} with fees and returns. `
      + `Returns run from ${day(meta.windows.returns.start)} to ${day(meta.windows.returns.end)}. The files were built on ${day(new Date(Date.parse(meta.built_at) + 330 * 60000).toISOString())}.`));
}

function coverage(meta) {
  const { fund_months: months, funds } = meta.exclusions;
  const c = meta.counts;
  const fund = (r) => (r.slug ? [h("a", { href: fundHash(r.slug) }, r.name)] : r.name);
  return section("coverage", "What is covered and what is left out",
    table("Funds with portfolios, by category", ["Category", "Funds", "Index", "Middle fund", "Closest", "Farthest"], meta.categories.map((x) => [x.category, x.funds, meta.benchmarks.find((b) => b.benchmark_id === x.benchmark_id).label,
      ...["median", "min", "max"].map((k) => (x.active_share_latest[k] === null ? "" : samePct(x.active_share_latest[k])))])),
    p(`Of ${number(c.fund_months_used + c.fund_months_of_funds_not_published + c.fund_months_excluded)} fund-months found in the files, ${number(c.fund_months_used)} are used here, ${number(c.fund_months_of_funds_not_published)} belong to funds that are not published, and ${number(c.fund_months_excluded)} were left out. A fund is published when at least 9 of its months can be used and the latest is at most a month older than the release.`),
    months.length ? h("details", null, h("summary", null, `Every month left out, with the reason (${number(c.fund_months_excluded)})`),
      table("Months found but not used", ["Fund", "Months", "Reason"], months.map((r) => [fund(r), list(r.months.map(monthShort)), prettyMonths(r.reason)]))) : null,
    funds.length ? h("details", null, h("summary", null, `Funds not published, with the reason (${funds.length})`),
      table("Funds found but not published", ["Fund", "Category", "Reason"], funds.map((r) => [r.name, r.category, prettyMonths(r.reason)]))) : null);
}

function indexes(meta) {
  return section("indexes", "Index weights", p("The index provider's own weights are licensed and cannot be published here. An index fund has to copy them and has to publish its portfolio every month, so its portfolio stands in for the index. To see how good a stand-in it is, we compare every pair of index funds that follow the same index, in every month held. The last column is the largest gap found, in points of active share."),
    table("How each index was built", ["Index", "Stocks", "Built from", "Largest gap"], meta.benchmarks.map((b) => [b.label, b.constituents, [list(b.built_from), h("span", { class: "under" }, b.rule)],
      b.check ? `${points(b.check.largest)} points, ${monthShort(b.check.month)}` : "not measured"])));
}

function api(meta, funds) {
  const base = new URL("data/v1/", document.baseURI).href;
  const f = funds.find((x) => x.label === "index_like");
  const link = (path, text) => h("li", null, h("a", { href: `data/v1/${path}` }, path), ` ${text}`);
  return section("api", "Use the data", p("Every figure on this site comes from these files. They are plain JSON, need no key and may be fetched from any page."),
    h("ul", { class: "files" }, link("meta.json", "the release: dates, categories, index weights, sources, checks, limits"), link("funds.json", "one line per fund"),
      link(`funds/${f.slug}.json`, "everything about one fund: holdings, months, fees, returns"), link("manifest.json", "a sha256 of every file")),
    h("pre", null, h("code", null, `const fund = await (await fetch("${base}funds/${f.slug}.json")).json();\nfund.portfolio.active_share  // ${f.portfolio.active_share}`)),
    p("Shares are fractions, so 0.34 is 34%. A null means not collected or not tested. ", h("a", { href: SCHEMAS }, "The JSON schemas"), " describe every field."));
}

export function methodPage({ meta, funds }) {
  const l = meta.label;
  const cut = samePct(l.cut_off);
  const hd = meta.headline;
  const tested = hd.distinguishable_24m === null ? "" : ` Over the two years here, ${hd.distinguishable_24m === 0 ? "none" : number(hd.distinguishable_24m)} of the ${hd.funds} large-cap funds with portfolios passes it.`;
  const parts = [
    section("measure", "What is measured",
      p("Take every stock a fund holds. If the fund has 6% in it and the index 4%, then 4% is the same as the index and 2% is different. Add up the first number over all stocks and you have the share of the fund that is the same as its index. Whatever is left is different. Professionals call that part active share."),
      p("The percentages are shares of the fund's stock portfolio. Cash, bonds and options are left out. Futures count as the stock, or the index, behind them."),
      p(`Fees are the average yearly expense ratio over ${meta.windows.returns.months} months, minus that of an index fund in the same plan. Returns are after fees.`)),
    section("label", `Why ${cut} for large-cap funds`,
      p(`A large-cap fund is called index-like here when, on average over the months measured, more than ${cut} of it is the same as the Nifty 100. A fund that calls itself active and holds mostly the index is often called a closet index fund. We use the neutral word, because the figure describes a portfolio and says nothing about intent.`),
      p(`The cut-off is a judgement. SEBI makes large-cap funds keep at least 80% in the 100 largest companies. A fund that put 80% in the index and the rest in smaller companies would already be ${pct(l.rule_only_active_share)} different, without choosing a single large company. For scale, an ETF on the Nifty 50 is ${samePct(l.nifty50_etf_active_share)} the same as the Nifty 100. No fund averages between ${pct(1 - l.same_groups_to, 1)} and ${pct(1 - l.same_groups_from, 1)}, so any cut-off in that range gives the same two groups.`),
      p("Other categories have no label. Their indexes are broader and their rules differ, so the same number would mean something else.")),
    section("sure", "How sure the returns are",
      p("A few years is a short time, and a fund can be ahead or behind by chance. For each fund we test whether its average daily difference from the index could be zero, with standard errors that allow for days that are related to each other (Newey-West). Because many funds are tested at once, some would pass by luck, so the results are corrected for that (Benjamini-Hochberg, 5%)."),
      p(`Only a result that passes after the correction is described as more than luck.${tested}`),
      p("The line drawn around each result is roughly a 95% range: 1.96 times the tracking error, divided by the square root of the years. It is not corrected for the number of funds, so in a few cases the line misses zero and the words still say “could be luck”."),
      p("One- and two-year results are compared with the Nifty 100 including dividends. The five-year result is compared with an index fund that has existed for that long. That fund trails the index because of its own costs, by an amount given under Limits.")),
    section("limits", "Limits", h("ul", { class: "limits" }, meta.limitations.map((x) => h("li", null, x)))),
    status(meta), checks(meta),
    section("sources", "Sources", table("What the figures are built from", ["Source", "Used for", "Last date held"], meta.sources.map((s) => [s.url ? [h("a", { href: s.url, rel: "noopener" }, s.name)] : s.name, s.used_for, when(s.last)]))),
    indexes(meta), coverage(meta), api(meta, funds),
  ];
  return {
    title: "Method and data",
    band: [h("h1", null, "Method and data"), h("p", { class: "sub" }, `How the figures are made, how far to trust them, and how old they are. Release: ${month(meta.release)}.`),
      h("ul", { class: "contents" }, parts.map((s) => h("li", null, h("a", { href: methodHash(s.id) }, s.querySelector("h2").textContent))))],
    body: [...parts, h("p", { class: "onward" }, h("a", { href: fundsHash() }, "See all funds"))],
  };
}

