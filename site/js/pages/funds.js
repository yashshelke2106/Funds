import { sortRows, toCsv } from "../lib/calc.js";
import { copyText, download, h } from "../lib/dom.js";
import { house, month, monthShort, pct, plural, signed, split } from "../lib/format.js";
import { fundHash, fundsHash, methodHash, slugify } from "../lib/routes.js";
import { LABEL } from "../lib/words.js";
import { miniBar } from "../ui/bar.js";

// Kept while the site is open, so a visit to a fund page and back does not lose the reader's place.
const state = { house: "", label: "", sort: "same", down: true };
const round = (x) => (x === null ? null : Number((x * 100).toFixed(2)));
const unit = () => h("span", { class: "unit" }, " points a year"); // the column heading says it on a wide screen
const none = () => h("span", { class: "none" }, h("span", { "aria-hidden": "true" }, "–"), h("span", { class: "sr" }, "not collected"));

const COLUMNS = [
  { key: "name", title: "Fund", value: (f) => f.name, csv: (f) => f.name, first: false,
    cell: (f) => [h("a", { href: fundHash(f.slug) }, f.name), h("span", { class: "under" }, house(f.amc))] },
  { key: "category", title: "Category", value: (f) => f.category, csv: (f) => f.category, first: false, cell: (f) => f.category },
  { key: "same", title: "Same as its index", value: (f) => (f.portfolio ? 1 - f.portfolio.active_share : null), csv: (f) => (f.portfolio ? round(1 - f.portfolio.active_share) : null), unit: "%", first: true,
    cell: (f, release) => (f.portfolio ? [miniBar(f.portfolio.active_share), h("span", { class: "figure" }, `${split(f.portfolio.active_share).same}%`, h("span", { class: "unit" }, " the same")),
      f.portfolio.month === release ? null : h("span", { class: "under" }, monthShort(f.portfolio.month))] : none()) },
  { key: "mean", title: "Average of 12 months", value: (f) => (f.portfolio ? 1 - f.portfolio.active_share_mean : null), csv: (f) => (f.portfolio ? round(1 - f.portfolio.active_share_mean) : null), unit: "%", first: true,
    cell: (f) => (f.portfolio ? [pct(1 - f.portfolio.active_share_mean), f.portfolio.months === 12 ? null : h("span", { class: "under" }, `${f.portfolio.months} months`)] : none()) },
  { key: "fee", title: "Fee above an index fund", value: (f) => f.fees?.gap_regular ?? null, csv: (f) => round(f.fees?.gap_regular ?? null), unit: "points a year, regular plan", first: true,
    cell: (f) => (f.fees ? [signed(f.fees.gap_regular * 100), unit()] : none()) },
  { key: "gain", title: "Two years against the index", value: (f) => f.returns?.excess_24m_regular ?? null, csv: (f) => round(f.returns?.excess_24m_regular ?? null), unit: "points a year, regular plan", first: true,
    cell: (f) => (f.returns && f.returns.excess_24m_regular !== null ? [signed(f.returns.excess_24m_regular * 100), unit(),
      h("span", { class: "under" }, { true: "more than luck", false: "could be luck", null: "not tested" }[f.returns.distinguishable_24m_regular])] : none()) },
  { key: "label", title: "Label", value: (f) => (f.label ? LABEL[f.label] : null), csv: (f) => (f.label ? LABEL[f.label] : null), first: false, cell: (f) => (f.label ? LABEL[f.label] : "") },
];
const EXTRA = [
  { title: "Fund house", csv: (f) => f.amc },
  { title: "Portfolio month", csv: (f) => f.portfolio?.month ?? null },
  { title: "Months measured", csv: (f) => f.portfolio?.months ?? null },
  { title: "Difference over two years could be luck", csv: (f) => ({ true: "no", false: "yes" })[f.returns?.distinguishable_24m_regular] ?? null },
];
export const CSV_COLUMNS = [...COLUMNS.map((c) => ({ title: c.unit ? `${c.title} (${c.unit})` : c.title, csv: c.csv })), ...EXTRA];

export function fundsPage({ meta, funds, goQuietly }, wanted) {
  const categories = meta.categories.map((c) => c.category);
  let category = categories.find((c) => slugify(c) === wanted) ?? "";
  const houses = [...new Set(funds.map((f) => f.amc))].sort((a, b) => a.localeCompare(b));
  const count = h("p", { class: "count", role: "status" });
  const body = h("tbody", { role: "rowgroup" });
  let shown = [];

  const heads = COLUMNS.map((c) => h("th", { role: "columnheader", scope: "col", "data-key": c.key }, h("button", { type: "button", onclick: () => {
    [state.down, state.sort] = [state.sort === c.key ? !state.down : c.first, c.key];
    draw();
  } }, c.title)));
  const draw = () => {
    const column = COLUMNS.find((c) => c.key === state.sort);
    shown = sortRows(funds.filter((f) => (!category || f.category === category) && (!state.house || f.amc === state.house) && (!state.label || f.label === state.label)), column.value, state.down);
    heads.forEach((th, i) => th.setAttribute("aria-sort", COLUMNS[i].key !== state.sort ? "none" : state.down ? "descending" : "ascending"));
    sorter.value = `${state.sort}-${state.down ? "down" : "up"}`;
    body.replaceChildren(...shown.map((f) => h("tr", { role: "row" }, COLUMNS.map((c, i) => h(i ? "td" : "th", { role: i ? "cell" : "rowheader", scope: i ? null : "row", class: `c-${c.key}`, "data-title": c.title }, c.cell(f, meta.release))))));
    count.textContent = shown.length ? `${plural(shown.length, "fund")}${shown.length === funds.length ? "" : ` of ${funds.length}`}` : "No fund fits these choices. Set one of them back to “All”.";
    [save, copy].forEach((b) => b.toggleAttribute("disabled", !shown.length));
  };
  const choice = (label, all, options, value, change) => h("label", null, h("span", null, label), h("select", { onchange: (e) => {
    change(e.target.value);
    draw();
  } }, h("option", { value: "" }, all), options.map(([v, t]) => h("option", { value: v, selected: v === value }, t))));
  const sorter = h("select", { onchange: () => {
    const [key, way] = sorter.value.split("-");
    [state.sort, state.down] = [key, way === "down"];
    draw();
  } }, COLUMNS.flatMap((c) => (typeof c.value(funds.find((f) => f.fees && f.portfolio)) === "string"
    ? [h("option", { value: `${c.key}-up` }, `${c.title}, A to Z`), h("option", { value: `${c.key}-down` }, `${c.title}, Z to A`)]
    : [h("option", { value: `${c.key}-down` }, `${c.title}, highest first`), h("option", { value: `${c.key}-up` }, `${c.title}, lowest first`)])));

  const said = h("p", { class: "said", role: "status" });
  const csv = () => toCsv(CSV_COLUMNS, shown);
  const save = h("button", { type: "button", class: "button", onclick: () => {
    download(`closet-index-monitor-${meta.release}.csv`, `\ufeff${csv()}`, "text/csv;charset=utf-8");
    said.textContent = `Download of ${plural(shown.length, "fund")} started. If nothing arrives, this browser or frame blocks downloads: use “Copy as CSV”.`;
  } }, "Download CSV");
  const copy = h("button", { type: "button", class: "button", onclick: async () => {
    const done = await copyText(csv());
    said.textContent = done ? `Copied ${plural(shown.length, "fund")}. Paste into a spreadsheet.` : "The browser did not allow copying. Use “Download CSV” instead.";
  } }, "Copy as CSV");
  draw();
  return {
    title: category ? `${category} funds` : "All funds",
    band: [h("h1", null, "All funds"), h("p", { class: "sub" }, `How much of each fund is the same as its index, on its latest portfolio: ${month(meta.release)} unless the row says otherwise. Compare funds within one category, because each has its own index. Less like the index does not mean better.`)],
    body: [h("div", { class: "filters" },
      choice("Category", "All categories", categories.map((c) => [c, c]), category, (v) => {
        category = v;
        goQuietly(fundsHash(v));
      }),
      choice("Fund house", "All fund houses", houses.map((x) => [x, house(x)]), state.house, (v) => (state.house = v)),
      choice("Label", "All labels", Object.entries(LABEL), state.label, (v) => (state.label = v)),
      h("label", { class: "sorter" }, h("span", null, "Sort by"), sorter)),
    h("div", { class: "table-top" }, count, h("div", { class: "exports" }, save, copy)), said,
    h("table", { class: "funds", role: "table" }, h("caption", { class: "sr" }, "All funds with how much of each is the same as its index, fees and returns. The column headings sort the table."),
      h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, heads)), body),
    h("p", { class: "note" }, "A dash means the figure has not been collected. Fees and returns exist for large-cap funds only, and are for regular plans, after fees. ",
      h("a", { href: methodHash("label") }, "What the label means"))],
  };
}
