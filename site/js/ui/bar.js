// The signature element: a fund drawn as one bar of its real holdings. The left part is what the index holds too, the right
// part is what the fund does differently. A stock bigger in the fund than in the index has a slice in both parts.
import { slices } from "../lib/calc.js";
import { explorable, h, onWidth, svg } from "../lib/dom.js";
import { split, weight } from "../lib/format.js";

const GAP = 3; //          between the two parts
const THIN = 3; //         slices narrower than this are drawn together as one block
const PAD = 7;

// Slices in drawing order: [{x, w, kind, stocks}], with the small ones of each part merged at its end.
export function layout(parts, width) {
  const scale = width - GAP;
  const out = [];
  let x = 0;
  for (const kind of ["same", "extra"]) {
    const rows = parts.filter((p) => p[kind] > 0).sort((a, b) => b[kind] - a[kind]);
    const total = rows.reduce((t, p) => t + p[kind], 0);
    const end = kind === "same" ? total * scale : width;
    if (kind === "extra") x = width - total * scale;
    const big = rows.filter((p) => p[kind] * scale >= THIN);
    for (const p of big) {
      out.push({ x, w: p[kind] * scale, kind, stocks: [p.stock] });
      x += p[kind] * scale;
    }
    const small = rows.slice(big.length);
    if (small.length) out.push({ x, w: Math.max(1, end - x), kind, stocks: small.map((p) => p.stock), sum: small.reduce((t, p) => t + p[kind], 0) });
    x = end + GAP;
  }
  return out;
}

function describe(s) {
  if (s.stocks.length > 1) return `${s.stocks.length} smaller slices, ${weight(s.sum)} of the fund together.`;
  const [t] = s.stocks;
  const same = Math.max(0, Math.min(t.w_fund, t.w_index));
  const head = `${t.name}: ${weight(t.w_fund)} of the fund, `;
  if (t.w_index === 0) return `${head}not in the index. All of it is different.`;
  if (t.w_fund <= t.w_index) return `${head}${weight(t.w_index)} of the index. All of it counts as the same.`;
  return `${head}${weight(t.w_index)} of the index. ${weight(same)} counts as the same, ${weight(t.w_fund - same)} as different.`;
}

// A name fits when its longest word does; otherwise the slice stays blank and the readout and table carry the name.
function nameLabel(slice, height) {
  const text = svg("text", { class: "slice-name", y: 18, "data-stock": slice.stocks[0].name });
  const words = slice.stocks[0].name.split(" ");
  const node = (line, i) => svg("tspan", { x: slice.x + PAD, dy: i ? 15 : 0 }, line);
  return { text, fit() {
    const lines = [];
    const measure = (s) => {
      const t = node(s, 0);
      text.append(t);
      const w = t.getComputedTextLength();
      t.remove();
      return w;
    };
    const room = slice.w - PAD - 5;
    for (const w of words) {
      const joined = lines.length ? `${lines.at(-1)} ${w}` : w;
      if (lines.length && measure(joined) <= room) lines[lines.length - 1] = joined;
      else lines.push(w);
    }
    if (lines.length * 15 + 8 > height || lines.some((l) => measure(l) > room)) text.remove();
    else text.append(...lines.map(node));
  } };
}

export function portfolioBar(fund, hint) {
  const { same, different } = split(fund.portfolio.active_share);
  const parts = slices(fund.holdings);
  const readout = h("p", { class: "readout", "aria-live": "polite" }, hint);
  const root = svg("svg", { class: "bar-svg", focusable: "false", "aria-hidden": "true" });
  const box = h("div", { class: "bar" }, root);
  let drawn = [];
  let labels = [];
  const rect = (s) => {
    const thin = s.w < 5 ? 0.75 : 1; // a hairline of the ground between slices
    return svg("rect", { class: `slice ${s.kind}`, x: s.x, y: 0, width: Math.max(0.75, s.w - thin), height: "100%" });
  };
  onWidth(box, (width) => {
    drawn = layout(parts, width);
    const height = box.clientHeight;
    root.setAttribute("viewBox", `0 0 ${width} ${height}`);
    const names = drawn.filter((s) => s.stocks.length === 1 && s.w > 34).map((s) => nameLabel(s, height));
    labels = names.map((n) => n.text);
    root.replaceChildren(...drawn.map(rect), ...names.map((n) => n.text));
    names.forEach((n) => n.fit());
  });
  explorable(box, {
    count: () => drawn.length,
    at: (x) => {
      const i = drawn.findLastIndex((s) => x >= s.x);
      return i < 0 ? 0 : i;
    },
    label: `Portfolio of ${fund.name}. ${same}% is the same as the ${fund.benchmark}, ${different}% is different. Arrow keys move through the stocks.`,
    show: (i) => {
      const chosen = i === null ? null : drawn[i];
      readout.textContent = chosen ? describe(chosen) : hint;
      root.classList.toggle("choosing", Boolean(chosen));
      const names = new Set(chosen && chosen.stocks.length === 1 ? chosen.stocks : []);
      root.querySelectorAll("rect").forEach((r, n) => r.classList.toggle("on", n === i || (drawn[n].stocks.length === 1 && names.has(drawn[n].stocks[0]))));
      labels.forEach((t) => t.classList.toggle("on", [...names].some((s) => s.name === t.dataset.stock)));
    },
  });
  return h("figure", { class: "portfolio" },
    h("div", { class: "bar-heads" },
      h("p", { class: "head-same" }, h("b", null, `${same}%`), ` is the same as the ${fund.benchmark}`),
      h("p", { class: "head-diff" }, h("b", null, `${different}%`), " is different")),
    box, readout);
}

// A plain split bar for lists: one row, no slices.
export function miniBar(activeShare, wide = false) {
  const { same } = split(activeShare);
  return h("span", { class: wide ? "mini wide" : "mini", "aria-hidden": "true" }, h("i", { style: { width: `${same}%` } }), h("i", null));
}
