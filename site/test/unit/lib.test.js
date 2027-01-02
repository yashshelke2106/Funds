// Pure functions: hand-worked examples and edge cases. Numbers here are inputs to formulas, not results shown anywhere.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import * as calc from "../../js/lib/calc.js";
import * as f from "../../js/lib/format.js";
import * as r from "../../js/lib/routes.js";
import * as w from "../../js/lib/words.js";

const close = (a, b, tol = 1e-9) => assert.ok(Math.abs(a - b) <= tol, `${a} is not ${b}`);

test("percentages of a split always add up to 100", () => {
  for (let i = 0; i <= 1000; i += 1) {
    const { same, different } = f.split(i / 1000);
    assert.equal(same + different, 100);
  }
  assert.deepEqual(f.split(0.352121), { same: 65, different: 35 });
});

test("numbers use a real minus sign, Indian grouping and no negative zero", () => {
  assert.equal(f.fixed(-1.567), "\u22121.57");
  assert.equal(f.fixed(-0.004), "0.00");
  assert.equal(f.signed(0.2204), "+0.22");
  assert.equal(f.rupees(100000), "₹1,00,000");
  assert.equal(f.rupees(12345678.4), "₹1,23,45,678");
  assert.equal(f.rupees(-0.3), "₹0");
  assert.equal(f.crore(12189.1), "₹12,189\u00a0crore");
  assert.equal(f.crore(126000), "₹1.26\u00a0lakh\u00a0crore");
  assert.equal(f.pointsText(-0.011584), "1.16 percentage points");
  assert.equal(f.weight(0.0002), "under 0.1%");
  assert.equal(f.weight(0), "0.0%");
  assert.equal(f.weight(0.0958), "9.6%");
});

test("dates are written out", () => {
  assert.equal(f.month("2026-08"), "August\u00a02026");
  assert.equal(f.day("2026-08-31"), "31\u00a0August\u00a02026");
  assert.equal(f.prettyMonths("starts on 2024-08-23; window to 2026-08"), "starts on 23\u00a0August\u00a02024; window to August\u00a02026");
  assert.equal(f.prettyDates("run --release 2026-08; reach 2026-08-31"), "run --release 2026-08; reach 31\u00a0August\u00a02026");
  assert.equal(f.list(["a", "b", "c"]), "a, b and c");
});

test("routes use letters, digits and hyphens only", () => {
  const made = [r.fundHash("uti-large-cap"), r.fundsHash("Large & Mid Cap"), r.compareHash(["a-b", "c-d", "e"]), r.methodHash("checks"), r.compareHash([])];
  for (const h of made) assert.match(h, /^#[A-Za-z0-9-]*$/);
  assert.deepEqual(r.parse(made[0]), { page: "fund", slug: "uti-large-cap" });
  assert.deepEqual(r.parse(made[1]), { page: "funds", category: "large-mid-cap" });
  assert.deepEqual(r.parse(made[2]), { page: "compare", slugs: ["a-b", "c-d", "e"] });
  assert.deepEqual(r.parse(made[3]), { page: "method", section: "checks" });
  assert.deepEqual(r.parse(""), { page: "home" });
  assert.deepEqual(r.parse("#compare-a-vs-a-vs-b"), { page: "compare", slugs: ["a", "b"] });
  assert.equal(r.parse("#compare-a-vs-b-vs-c-vs-d").slugs.length, 3);
  for (const bad of ["#/fund/x", "#fund=x", "#fund?x", "#<script>", "#nothing"]) assert.equal(r.parse(bad).page, "unknown");
});

test("a month is overdue from the 12th of the next month, Indian time", () => {
  const at = (iso) => calc.monthsOverdue("2026-08", new Date(iso));
  assert.deepEqual(at("2026-09-24T00:00:00Z"), []);
  assert.deepEqual(at("2026-10-11T18:29:00Z"), []); //            11 October, 23:59 in India
  assert.deepEqual(at("2026-10-11T18:30:00Z"), ["2026-09"]); //   12 October, 00:00 in India
  assert.deepEqual(at("2026-12-30T06:00:00Z"), ["2026-09", "2026-10", "2026-11"]);
  assert.deepEqual(at("2027-01-12T06:00:00Z").at(-1), "2026-12"); // across the year end
  assert.equal(calc.nextMonth("2026-12"), "2027-01");
});

test("stale notice names the months", () => {
  assert.equal(w.staleNotice("2026-08", ["2026-09"]).short, "One newer month is due but not here yet.");
  assert.equal(w.staleNotice("2026-08", ["2026-09", "2026-10", "2026-11"]).short, "Three newer months are due but not here yet.");
  assert.equal(w.staleNotice("2026-08", []), null);
  assert.equal(w.staleNotice("2026-08", ["2026-09"]).title, "These figures are for August\u00a02026.");
  assert.equal(w.staleNotice("2026-07", ["2026-08"], "portfolio").title, "This fund's portfolio is for July\u00a02026.");
  assert.equal(w.staleNotice("2026-08", ["2026-09"]).text, "September\u00a02026 is due but not here yet, so what a fund holds may have changed since.");
  assert.match(w.staleNotice("2026-08", ["2026-09", "2026-10", "2026-11"]).text, /^September, October and November\u00a02026 are due/);
  assert.match(w.staleNotice("2026-11", ["2026-12", "2027-01"]).text, /^December\u00a02026 and January\u00a02027 are due/);
  assert.match(w.staleNotice("2026-08", ["2026-09", "2026-10", "2026-11", "2026-12", "2027-01"]).text, /^The 5 months from September\u00a02026 to January\u00a02027 are due/);
});

test("fee arithmetic and amounts", () => {
  close(calc.yearlyCost(100000, 0.011584), 1158.4);
  assert.equal(w.costSentence(0.011584, 100000, "regular"), "1.16 percentage points a year more than an index fund. On ₹1,00,000 that is ₹1,158 a year.");
  assert.match(w.costSentence(-0.002, 100000, "direct"), /^0\.20 percentage points a year less than an index fund\. On ₹1,00,000 that is ₹200 a year less\.$/);
  for (const [text, value] of [["1,00,000", 1e5], ["₹ 2.5 lakh", 2.5e5], ["1 crore", 1e7], ["Rs. 50k", 5e4], [" 750 ", 750], ["0", null], ["abc", null], ["", null], ["-5", null], ["1e9", null]])
    assert.equal(calc.parseAmount(text), value, text);
});

test("the likely range is excess plus or minus 1.96 standard errors", () => {
  const [lo, hi] = calc.likelyRange({ excess: -0.0157, tracking_error: 0.02, years: 4 });
  close(lo, -0.0157 - 0.0196);
  close(hi, -0.0157 + 0.0196);
  assert.equal(calc.likelyRange({ excess: null, tracking_error: 0.02, years: 1 }), null);
});

test("the label is explained by the average, whichever label it is", () => {
  const meta = { label: { cut_off: 0.4 } };
  assert.equal(w.labelReason("index_like", { months: 12, active_share_mean: 0.342721 }, meta), "on average over 12 months it was 66% the same. Large-cap funds that average more than 60% get this label.");
  assert.match(w.labelReason("more_active", { months: 11, active_share_mean: 0.5 }, meta), /average 60% or less get this label/);
});

test("payoff sentences say when luck is enough", () => {
  const win = (years, excess, distinguishable, comparator = "Nifty 100 with dividends") => ({ status: "ok", years, excess, distinguishable, comparator, end: "2026-08-31" });
  const say = (a, b) => w.payoffSentence({ "24m": a, long: b });
  assert.equal(say(win(2, -0.0157, false), null), "Over the two years to August\u00a02026 it finished 1.57 points a year behind the index. That gap is too small to tell apart from luck.");
  assert.equal(say(win(2, 0.0112, false), win(5, 0.0539, true, "Axis Nifty 100 Index Fund")),
    "Over the two years to August\u00a02026 it finished 1.12 points a year ahead of the index; over five years it finished 5.39 points a year ahead of an index fund. "
    + "Only the five-year gap is larger than luck alone is likely to give.");
  assert.match(say(win(2, 0.01, false), win(5, 0.01, false)), /Neither gap is large enough/);
  assert.match(say(win(2, 0.01, null), null), /not been tested/);
  assert.match(say(win(2, 0, false), null), /it finished level with the index/);
  assert.match(say({ status: "not_available" }, null), /not existed long enough/);
});

const stock = (name, w_fund, w_index, isin = null) => ({ isin, name, w_fund, w_index });

test("slices split each stock into the part shared with the index and the rest", () => {
  const s = calc.slices([stock("A", 0.4, 0.3), stock("B", 0.35, 0.5), stock("C", 0.25, 0)]);
  assert.deepEqual(s.map((x) => x.stock.name), ["A", "B", "C"]);
  close(s.reduce((t, x) => t + x.same, 0), 0.65);
  close(s.reduce((t, x) => t + x.extra, 0), 0.35);
});

test("overlap of two portfolios and their shared holdings", () => {
  const a = [stock("A", 0.5, 0.1, "X1"), stock("B", 0.3, 0, "X2"), stock("C", 0.2, 0)];
  const b = [stock("A ltd", 0.2, 0.1, "X1"), stock("C", 0.3, 0), stock("D", 0.5, 0, "X4")];
  close(calc.portfolioOverlap(a, b), 0.4); // 0.2 of A (matched on ISIN) + 0.2 of C (matched on name)
  close(calc.portfolioOverlap(b, a), 0.4);
  close(calc.portfolioOverlap(a, a), 1);
  assert.deepEqual(calc.sharedHoldings([a, b]).map((s) => [s.name, s.common]), [["A", 0.2], ["C", 0.2]]);
});

test("no two circles of the picture overlap and lone ones sit on the line", () => {
  const xs = [10, 11, 11.5, 12, 40, 12.2, 13, 90, 12.1, 41];
  const ys = calc.swarm(xs, 5);
  for (let i = 0; i < xs.length; i += 1) for (let j = 0; j < i; j += 1) assert.ok(Math.hypot(xs[i] - xs[j], ys[i] - ys[j]) >= 10.99);
  assert.equal(ys[7], 0);
  assert.deepEqual(calc.swarm(xs, 5), ys);
});

test("arrow keys move through the picture", () => {
  const rows = [[0.2, 0.4, 0.6], [0.1, 0.45]];
  assert.deepEqual(calc.step(rows, [0, 1], "ArrowRight"), [0, 2]);
  assert.deepEqual(calc.step(rows, [0, 2], "ArrowRight"), [0, 2]);
  assert.deepEqual(calc.step(rows, [0, 2], "ArrowDown"), [1, 1]);
  assert.deepEqual(calc.step(rows, [1, 0], "ArrowUp"), [0, 0]);
  assert.deepEqual(calc.step(rows, [1, 0], "ArrowDown"), [1, 0]);
  assert.deepEqual(calc.step(rows, [0, 1], "End"), [0, 2]);
});

const FUNDS = [["UTI Mid Cap Fund", "UTI Mutual Fund", "Mid Cap"], ["SBI Midcap Fund", "SBI Mutual Fund", "Mid Cap"], ["Aditya Birla Sun Life Large & Mid Cap Fund", "Aditya Birla Sun Life Mutual Fund", "Large & Mid Cap"], ["SBI Large Cap Fund", "SBI Mutual Fund", "Large Cap"]]
  .map(([name, amc, category]) => ({ name, amc, category, former_names: [] }));

test("search matches names, houses, joined words and initials", () => {
  const names = (q) => calc.search(FUNDS, q).map((x) => x.name);
  assert.deepEqual(names("sbi"), ["SBI Large Cap Fund", "SBI Midcap Fund"]);
  assert.deepEqual(names("midcap uti"), ["UTI Mid Cap Fund"]);
  assert.deepEqual(names("mid cap").sort(), ["Aditya Birla Sun Life Large & Mid Cap Fund", "SBI Midcap Fund", "UTI Mid Cap Fund"]);
  assert.deepEqual(names("absl"), ["Aditya Birla Sun Life Large & Mid Cap Fund"]);
  assert.deepEqual(names("large and mid"), ["Aditya Birla Sun Life Large & Mid Cap Fund"]);
  assert.deepEqual(names("  "), []);
  assert.deepEqual(names("zzz"), []);
});

test("sorting keeps empty values last in both directions", () => {
  const rows = [{ former_names: [], name: "a", v: null }, { former_names: [], name: "b", v: 2 }, { former_names: [], name: "c", v: 1 }];
  assert.deepEqual(calc.sortRows(rows, (x) => x.v, false).map((x) => x.name), ["c", "b", "a"]);
  assert.deepEqual(calc.sortRows(rows, (x) => x.v, true).map((x) => x.name), ["b", "c", "a"]);
});

test("CSV quotes commas and defuses formulas", () => {
  const cols = [{ title: "Name", csv: (x) => x.name }, { title: "Gap, points", csv: (x) => x.v }];
  assert.equal(calc.toCsv(cols, [{ name: 'A "B", Ltd', v: -1.5 }, { name: "=SUM(A1)", v: null }]),
    'Name,"Gap, points"\r\n"A ""B"", Ltd",-1.5\r\n\'=SUM(A1),\r\n');
});

test("index.html preloads every module, so the page needs one round trip and not four", () => {
  const root = new URL("../../", import.meta.url);
  const files = readdirSync(new URL("js/", root), { recursive: true }).filter((p) => p.endsWith(".js") && p !== "main.js").map((p) => `js/${p.replaceAll("\\", "/")}`);
  const listed = [...readFileSync(new URL("index.html", root), "utf8").matchAll(/rel="modulepreload" href="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(listed.sort(), files.sort());
});

test("a fund is found by the name it had before, and says so", () => {
  const funds = [{ name: "HDFC Large Cap Fund", amc: "HDFC Mutual Fund", category: "Large Cap", former_names: ["HDFC Top 100 Fund"] },
    { name: "Axis Large Cap Fund", amc: "Axis Mutual Fund", category: "Large Cap", former_names: ["Axis Bluechip Fund"] },
    { name: "Axis Small Cap Fund", amc: "Axis Mutual Fund", category: "Small Cap", former_names: [] }];
  const names = (q) => calc.search(funds, q).map((f) => f.name);
  assert.deepEqual(names("hdfc top 100"), ["HDFC Large Cap Fund"]);
  assert.deepEqual(names("bluechip"), ["Axis Large Cap Fund"]);
  assert.deepEqual(names("axis blue chip"), ["Axis Large Cap Fund"]);
  assert.deepEqual(names("axis"), ["Axis Large Cap Fund", "Axis Small Cap Fund"]);
  assert.deepEqual(names("parag parikh"), []);
  assert.equal(calc.formerMatch(funds[0], "top 100"), "HDFC Top 100 Fund");
  assert.equal(calc.formerMatch(funds[0], "hdfc large"), null); // today's name explains the match, so nothing to say
  assert.equal(calc.formerMatch(funds[0], " "), null);
});

test("a line that misses level is still called luck when many funds were tested, with the reason", () => {
  const at = (excess, distinguishable, tests = 32) => w.windowVerdict({ status: "ok", excess, tracking_error: 0.04, years: 4, distinguishable, tests }).sure;
  assert.equal(at(0.01, false), "Could be luck"); //                          range: 1 point, plus or minus 3.92
  assert.match(at(0.05, false), /^Could be luck: with 32 funds tested, some lines miss “level” by chance$/);
  assert.equal(at(0.05, true), "More than luck is likely to explain");
  assert.equal(at(0.05, false, null), "Could be luck");
});

test("the home page counts the funds it has and compares no category with another", () => {
  const read = (n) => JSON.parse(readFileSync(new URL(`../../data/v1/${n}.json`, import.meta.url), "utf8"));
  const [meta, { funds }] = [read("meta"), read("funds")];
  const [first, second] = w.homeFindings(meta, funds);
  const large = funds.filter((x) => x.label);
  const like = large.filter((x) => x.label === "index_like");
  const cut = Math.round((1 - meta.label.cut_off) * 100);
  assert.equal(first, `${like.length} of the ${large.length} large-cap funds with portfolios here are more than ${cut}% the same as the Nifty 100, averaged over the year.`);
  assert.ok(like.every((x) => 1 - x.portfolio.active_share_mean > cut / 100));
  assert.match(second, new RegExp(`^Those ${like.length} cost [0-9.]+ to [0-9.]+ percentage points a year more than an index fund \\(regular plans\\)`));
  assert.ok(!/small|mid cap/i.test(first + second));
});
