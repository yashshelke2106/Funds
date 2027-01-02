import { parseAmount, yearlyCost } from "../lib/calc.js";
import { recall, remember } from "../lib/data.js";
import { h } from "../lib/dom.js";
import { crore, day, list, lowerCategory, month, monthName, pct, plural, points, prettyMonths, rupees, shortName, weight } from "../lib/format.js";
import { compareHash, fundsHash, methodHash } from "../lib/routes.js";
import { costSentence, LABEL, labelReason, payoffSentence, PLAN, windowVerdict, yearsText } from "../lib/words.js";
import { portfolioBar } from "../ui/bar.js";
import { monthColumns, rangePlot, rangeScale, rangeText, weightPair } from "../ui/charts.js";

const ROWS = 5; // shown per list before "show more"

export const part = (title, intro, ...content) =>
  h("section", { class: "part" }, h("div", { class: "margin" }, h("h2", null, title), intro), h("div", { class: "content" }, ...content));

function planSwitch(plan, change) {
  const radio = (value, text) => h("label", null, h("input", { type: "radio", name: "plan", value, checked: value === plan, onchange: () => change(value) }), h("span", null, text));
  return h("fieldset", { class: "plans" }, h("legend", null, "Figures for the"), radio("regular", "Regular plan"), radio("direct", "Direct plan"));
}

// ---- what makes it different -------------------------------------------------------------------
function stockList(title, total, note, stocks, limit, empty) {
  if (!stocks.length) return h("div", { class: "side" }, h("h3", null, title), h("p", { class: "note" }, empty));
  const row = (s) => h("tr", null, h("th", { scope: "row" }, s.name),
    h("td", null, s.w_fund === 0 ? "none" : weight(s.w_fund)), h("td", null, s.w_index === 0 ? "none" : weight(s.w_index)),
    h("td", { class: "pic" }, weightPair(s, limit)));
  const body = h("tbody", null, stocks.slice(0, ROWS).map(row));
  const more = stocks.length > ROWS && h("button", { type: "button", class: "quiet", onclick: (e) => {
    body.append(...stocks.slice(ROWS).map(row));
    e.target.remove();
    body.children[ROWS].querySelector("th").setAttribute("tabindex", "-1");
    body.children[ROWS].querySelector("th").focus();
  } }, `Show ${stocks.length - ROWS} more`);
  return h("div", { class: "side" }, h("h3", null, title), h("p", { class: "note" }, h("b", null, `${points(total, 1)} points`), " ", note),
    h("table", { class: "stocks" }, h("caption", { class: "sr" }, `${title}: weight in the fund and in the index`),
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Stock"), h("th", { scope: "col" }, "Fund"), h("th", { scope: "col" }, "Index"),
        h("td", { class: "pic" }))), body), more);
}

function difference(fund) {
  const d = fund.difference;
  const t = d.totals;
  const limit = Math.max(...[...d.overweight, ...d.underweight, ...d.not_held].flatMap((s) => [s.w_fund, s.w_index]));
  const p = fund.portfolio;
  const spread = p.positions > p.stocks_in_file
    ? ` The file lists ${plural(p.stocks_in_file, "stock")}; its futures are counted as the stocks behind them, which makes ${p.positions}.` : "";
  return part("What makes it different",
    h("p", null, `The fund holds more of some stocks than the ${fund.benchmark} does and less, or none, of others. The two sides always add up to the same total, ${points(p.active_share, 1)} points.`),
    h("div", { class: "sides" },
      stockList("Holds more", t.more_of_index_stocks + t.outside_index, `above the index weight, ${points(t.outside_index, 1)} of it in stocks outside the index`, d.overweight, limit, "No stock is held above its index weight."),
      stockList("Holds less", t.less_of_held_stocks, "below the index weight, in stocks it does hold", d.underweight, limit, "No stock it holds is below its index weight."),
      stockList("Does not hold", t.not_held, "of the index is missing from the fund; these are the largest", d.not_held, limit, "It holds every stock in the index.")),
    h("details", null, h("summary", null, `All ${plural(fund.holdings.length, "holding")}, ${month(p.month)}`),
      h("table", { class: "holdings" }, h("caption", { class: "note" }, `Weights are shares of the fund's stock portfolio, which was ${pct(p.equity_share_of_assets, 1)} of its assets.${spread}`),
        h("thead", null, h("tr", null, ["Stock", "Fund", "Index", "Same", "Different"].map((x) => h("th", { scope: "col" }, x)))),
        h("tbody", null, fund.holdings.map((s) => h("tr", null, h("th", { scope: "row" }, s.name), [s.w_fund, s.w_index, Math.max(0, Math.min(s.w_fund, s.w_index)),
          Math.max(0, s.w_fund - s.w_index)].map((v) => h("td", null, weight(v)))))))));
}

// ---- what you pay --------------------------------------------------------------------------------
function fees(fund, plan, onamount) {
  const f = fund.fees[plan];
  const all = fund.fees.all_regular_investors;
  const money = h("div", { class: "money" });
  const draw = (amount) => {
    const [mine, theirs] = [yearlyCost(amount, f.ter), yearlyCost(amount, f.comparator_ter)];
    const base = Math.min(1, f.comparator_ter / f.ter);
    money.replaceChildren(
      h("div", { class: "fee-heads" }, h("p", null, h("b", null, rupees(theirs)), " is what an index fund charges"),
        h("p", null, h("b", null, rupees(Math.max(0, mine - theirs))), " is extra")),
      h("div", { class: "fee-bar", role: "img", "aria-label": `Of ${rupees(mine)} a year, an index fund would charge ${rupees(theirs)}` },
        h("i", { class: "same", style: { "flex-grow": String(base) } }), h("i", { class: "extra", style: { "flex-grow": String(1 - base) } })),
      h("p", { class: "note" }, `This fund takes ${rupees(mine)} a year from ${rupees(amount)}, before any growth. It is deducted from the fund's value every day; no bill arrives.`));
  };
  const error = h("p", { class: "error", id: "amount-error", role: "alert" });
  const start = Number(recall("amount")) || 100000;
  const input = h("input", { id: "amount", type: "text", inputmode: "decimal", autocomplete: "off", "aria-describedby": "amount-error", value: rupees(start).slice(1),
    oninput: () => {
      const v = parseAmount(input.value);
      error.textContent = v ? "" : "Type an amount in rupees, such as 2,50,000 or 2.5 lakh.";
      input.setAttribute("aria-invalid", String(!v));
      money.classList.toggle("unknown", !v); // a sum worked out from half an amount would look right and be wrong
      if (v) draw(v);
    }, onchange: () => { // done typing: now remember it and use it at the top of the page
      const v = parseAmount(input.value);
      if (!v) return;
      remember("amount", v);
      input.value = rupees(v).slice(1);
      onamount(v);
    } });
  draw(start);
  const row = (name, ter) => h("tr", null, h("th", { scope: "row" }, name), h("td", null, pct(ter, 2)));
  return part("What you pay", h("p", null, `Both funds are compared in the same plan, so a distributor's commission is on both sides or on neither.`),
    h("div", { class: "amount" }, h("label", { for: "amount" }, "Amount invested"), h("span", { class: "rupee" }, "₹", input), error), money,
    h("table", { class: "terms" }, h("caption", null, `Yearly expense ratio, ${PLAN[plan]}: average from ${day(fund.fees.start)} to ${day(fund.fees.end)}`),
      h("tbody", null, row(fund.name, f.ter), row(fund.fees.comparator, f.comparator_ter), h("tr", { class: "total" }, h("th", { scope: "row" }, "Difference"), h("td", null, `${points(f.gap)} points`)))),
    h("p", { class: "note" }, `Over that whole period the difference came to ${rupees(f.rs_per_lakh)} on ₹1,00,000.`,
      plan === "regular" ? ` For everyone in the regular plan together it is about ${crore(all.gap_crore_per_year)} a year on ${crore(all.assets_crore)} of assets (average of ${monthName(all.assets_first)} to ${month(all.assets_last)}). These are fees above an index fund's, not money lost.` : ""));
}

// ---- has it paid off --------------------------------------------------------------------------------
function returns(fund, plan) {
  const r = fund.returns[plan];
  const spans = new Map([[r["12m"], 1], [r["24m"], 2], [r.long, 5]]); // the years each window is meant to cover
  const windows = [...spans.keys()].filter(Boolean);
  const limit = rangeScale(windows);
  const lastOk = windows.findLast((w) => w.status === "ok");
  const tests = windows.map((w) => w.tests).filter(Boolean);
  const line = (w) => {
    const v = windowVerdict(w);
    const span = yearsText(w.status === "ok" ? w.years : spans.get(w));
    if (!v) return h("div", { class: "window none" }, h("p", { class: "span" }, h("b", null, `${span[0].toUpperCase()}${span.slice(1)}`)), h("p", { class: "why" }, `No result. ${prettyMonths(w.reason)}.`));
    return h("div", { class: "window" }, h("p", { class: "span" }, h("b", null, `${span[0].toUpperCase()}${span.slice(1)}`), h("span", null, `against the ${w.comparator}`)),
      rangePlot(w, limit, w === lastOk), h("p", { class: "verdict" }, h("b", null, v.gap), h("span", null, v.sure)));
  };
  const rolling = r.rolling_12m;
  return part("Has the difference paid off?", h("p", null, `Returns after fees, up to ${day(fund.fees.end)}. The dot is what happened; the line shows how far the true yearly gap could plausibly lie from it. When the line crosses “level”, chance alone could explain the result. When it only just misses, chance still can, because many funds were tested.`),
    h("div", { class: "windows", role: "group", "aria-label": "Points a year ahead of or behind the comparison" }, windows.map(line)),
    h("p", null, `Of the ${rolling.windows} 12-month periods that ended at a month-end in this time, the fund was behind the index in ${rolling.behind}.`),
    tests.length ? h("p", { class: "note" }, `“Could be luck” allows for the fact that ${Math.max(...tests)} funds were tested at once: with that many, some will look good or bad by chance. `, h("a", { href: methodHash("sure") }, "How this is tested")) : null,
    h("details", null, h("summary", null, "Show the numbers"), h("table", { class: "holdings" }, h("caption", { class: "note" }, `${PLAN[plan]}, to ${day(fund.fees.end)}. Points a year.`),
      h("thead", null, h("tr", null, ["Period", "Compared with", "Gap", "Likely range", "t", "q"].map((x) => h("th", { scope: "col" }, x)))),
      h("tbody", null, windows.filter((w) => w.status === "ok").map((w) => h("tr", null, h("th", { scope: "row" }, yearsText(w.years)), h("td", { class: "words" }, w.comparator),
        h("td", null, points(w.excess)), h("td", null, rangeText(w)), h("td", null, w.t === null ? "not tested" : points(w.t / 100)), h("td", null, w.q === null ? "not tested" : points(w.q / 100))))))));
}

// ---- where it comes from --------------------------------------------------------------------------------
function origin(fund, meta) {
  const p = fund.provenance;
  const b = meta.benchmarks.find((x) => x.benchmark_id === fund.benchmark_id);
  const row = (term, ...text) => h("div", null, h("dt", null, term), h("dd", null, ...text));
  const off = p && Math.abs(p.gap_to_stated_total_lakh ?? 0);
  return part("Where this comes from", null, h("dl", { class: "origin" },
    p ? row("Holdings", `${fund.amc}, monthly portfolio for ${month(p.month)}. File “${p.file}”${p.sheet ? `, sheet “${p.sheet}”` : ""}.`)
      : row("Holdings", "Not collected for this fund."),
    p ? row("Check", off < 0.005 ? "The holdings add up exactly to the stock total printed in the file." : `The holdings differ from the stock total printed in the file by ₹${points(off / 100)} lakh.`) : null,
    p && row("Index weights", `${b.label}, from the published ${b.built_from.length > 1 ? "portfolios" : "portfolio"} of ${list(b.built_from)}. `, h("a", { href: methodHash("indexes") }, "How good a stand-in it is")),
    fund.fees ? row("Fees and returns", `Expense ratios from AMFI and daily NAVs from mfapi.in, ${day(fund.fees.start)} to ${day(fund.fees.end)}.`) : null,
    row("Raw data", h("a", { href: `data/v1/funds/${fund.slug}.json` }, "This page as JSON"), " and ", h("a", { href: methodHash("api") }, "how to use it"), ".")));
}

function shareByMonth(fund) {
  const p = fund.portfolio;
  const gaps = fund.monthly.filter((m) => m.status !== "ok");
  return part("Month by month", h("p", null, `Every month-end portfolio, split the same way as the bar above. ${gaps.length ? `${plural(gaps.length, "month has", "months have")} no usable portfolio.` : ""}`),
    monthColumns(fund), h("details", null, h("summary", null, "Show the numbers"), h("table", { class: "holdings" }, h("caption", { class: "sr" }, "Share the same as the index by month"),
      h("thead", null, h("tr", null, ["Month", "Same", "Different"].map((x) => h("th", { scope: "col" }, x)))),
      h("tbody", null, fund.monthly.map((m) => h("tr", null, h("th", { scope: "row" }, month(m.month)), m.status === "ok"
        ? [h("td", null, pct(1 - m.active_share, 1)), h("td", null, pct(m.active_share, 1))] : h("td", { colspan: 2, class: "words" }, m.reason)))))),
    h("p", { class: "note" }, `Average of ${plural(p.months, "month")}: ${pct(1 - p.active_share_mean, 1)} the same, which is an active share of ${pct(p.active_share_mean, 1)}.`));
}

export function fundPage({ meta }, fund) {
  const p = fund.portfolio;
  let plan = recall("plan") === "direct" ? "direct" : "regular";
  let amount = Number(recall("amount")) || 100000;
  const cost = h("p");
  const answers = h("div", { class: "answers" });
  const below = h("div", { class: "by-plan" });
  const say = () => cost.replaceChildren(costSentence(fund.fees[plan].gap, amount, plan));
  const draw = () => {
    say();
    answers.replaceChildren(h("div", null, h("h2", null, "What you pay"), cost), h("div", null, h("h2", null, "Has the difference paid off?"), h("p", null, payoffSentence(fund.returns[plan]))));
    below.replaceChildren(fees(fund, plan, (a) => {
      amount = a;
      say();
    }), returns(fund, plan));
  };
  if (fund.fees) draw();
  const top = p
    ? [portfolioBar(fund, `The portfolio of ${month(p.month)}, one slice per stock.`),
      fund.label ? h("p", { class: "label-line" }, h("a", { href: methodHash("label") }, LABEL[fund.label]), ": ", labelReason(fund.label, p, meta)) : null]
    : h("p", { class: "missing" }, "We have not collected this fund's portfolio, so we cannot say how much of it is the same as its index.");
  const none = part("Fees and returns", null, h("p", { class: "missing" }, "Fees and returns are not collected yet for funds outside large cap, so this page cannot say what the difference costs or whether it has paid off."));
  return {
    title: fund.name, month: p?.month,
    band: [h("h1", { tabindex: -1 }, fund.name),
      h("p", { class: "sub" }, `${fund.amc}. ${fund.category} fund, compared with the ${fund.benchmark}.${fund.former_names.length ? ` Formerly ${list(fund.former_names)}.` : ""}`), top,
      fund.fees ? [planSwitch(plan, (v) => {
        plan = v;
        remember("plan", v);
        draw();
      }), answers] : h("p", { class: "missing small" }, "Fees and returns are not collected yet for funds outside large cap.")],
    body: [p && difference(fund), p && shareByMonth(fund), fund.fees ? below : none, origin(fund, meta),
      h("p", { class: "onward" }, h("a", { class: "button", href: compareHash([fund.slug]) }, `Compare ${shortName(fund.name)} with another fund`), h("a", { href: fundsHash(fund.category) }, `All ${lowerCategory(fund.category)} funds`))],
  };
}
