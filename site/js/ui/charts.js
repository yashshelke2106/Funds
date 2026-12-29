// The smaller charts: every fund on one scale, month by month, likely ranges. Hand-written SVG with real text.
import { likelyRange, step, swarm } from "../lib/calc.js";
import { explorable, h, onWidth, svg } from "../lib/dom.js";
import { month, monthShort, samePct, signed, split } from "../lib/format.js";
import { fundHash, fundsHash } from "../lib/routes.js";

// ---- home: one row per category, one dot per fund, placed by how much of it is the same as its index ----------------------
export function allFunds({ funds, categories, describe }) {
  const order = [...categories].filter((c) => c.funds).sort((a, b) => a.active_share_latest.median - b.active_share_latest.median);
  const rows = order.map((c) => funds.filter((f) => f.category === c.category && f.portfolio)
    .map((f) => ({ f, same: 1 - f.portfolio.active_share })).sort((a, b) => a.same - b.same));
  const marks = new Map();
  let chosen = null;
  let before = null; // what was chosen when a finger came down
  let matches = new Set();
  let below = false; // side of the dot the label is on: always the side the pointer came from, so it never blocks the way
  let lastY = 0;
  const tip = h("p", { class: "tip", "aria-hidden": "true", onclick: () => chosen && (location.hash = fundHash(chosen)) });

  const plots = rows.map((row, r) => {
    const root = svg("svg", { class: "row-svg", focusable: "false" });
    const track = svg("line", { class: "track" });
    const fill = [svg("rect", { class: "fill same" }), svg("rect", { class: "fill extra" }), svg("circle", { class: "fill top" })];
    const middle = svg("line", { class: "median" });
    const dots = row.map(({ f }, i) => svg("a", { href: fundHash(f.slug), tabindex: r === 0 && i === row.length - 1 ? 0 : -1,
      "aria-label": `${f.name}: ${samePct(f.portfolio.active_share)} the same as its index` }, svg("circle", { class: "hit" }), svg("circle", { class: "dot" })));
    root.append(track, middle, fill[0], fill[1], ...dots, fill[2]);
    row.forEach(({ f }, i) => marks.set(f.slug, { r, i, a: dots[i], fill }));
    const box = h("div", { class: "row-plot" }, root);
    onWidth(box, (w) => {
      const rad = w < 480 ? 4.5 : 5.5;
      const pad = rad + 1;
      const x = (v) => pad + v * (w - 2 * pad);
      const ys = swarm(row.map((d) => x(d.same)), rad);
      const half = Math.max(12, ...ys.map((y) => Math.abs(y) + rad + 2));
      const height = Math.ceil(2 * half);
      root.setAttribute("viewBox", `0 0 ${w} ${height}`);
      root.setAttribute("height", height);
      const set = (el, props) => Object.entries(props).forEach(([k, v]) => el.setAttribute(k, v));
      set(track, { x1: x(0), x2: x(1), y1: half, y2: half });
      const m = x(1 - order[r].active_share_latest.median);
      set(middle, { x1: m, x2: m, y1: 0, y2: height });
      row.forEach(({ f }, i) => {
        const at = { cx: x(row[i].same), cy: half + ys[i] };
        dots[i].childNodes.forEach((c, n) => set(c, { ...at, r: n ? rad : 12 }));
        Object.assign(marks.get(f.slug), { at, x, half });
      });
      if (chosen && marks.get(chosen).r === r) paint();
    });
    // the nearest dot answers, so nobody has to hit one exactly
    const nearest = (e) => {
      const b = root.getBoundingClientRect();
      const [px, py] = [e.clientX - b.left, e.clientY - b.top];
      const far = (d) => {
        const { cx, cy } = marks.get(d.f.slug).at;
        return Math.hypot(cx - px, cy - py);
      };
      return row.reduce((best, d) => (far(d) < far(best) ? d : best)).f;
    };
    box.addEventListener("pointermove", (e) => {
      if (e.pointerType !== "mouse") return;
      const { slug } = nearest(e);
      if (slug !== chosen) below = e.clientY < lastY;
      lastY = e.clientY;
      choose(slug);
    });
    box.addEventListener("pointerdown", () => (before = chosen));
    box.addEventListener("click", (e) => {
      const { slug } = nearest(e);
      const link = e.target.closest("a");
      if (link && e.detail === 0) return; // Enter on a focused dot: let the link work
      e.preventDefault();
      choose(slug, e.pointerType !== "mouse");
      if (before === slug || e.pointerType === "mouse") location.hash = fundHash(slug); // a first tap only selects
    });
    return h("div", { class: "row" },
      h("p", { class: "row-name" }, h("a", { href: fundsHash(order[r].category) }, order[r].category), " ", h("span", null, `${row.length} ${row.length === 1 ? "fund" : "funds"}`)), box);
  });

  // The label sits next to the chosen dot, inside the picture, and never moves anything else.
  function label(f, at, plot) {
    const [all, here] = [root.getBoundingClientRect(), plot.getBoundingClientRect()];
    tip.replaceChildren(h("b", null, f.name), describe(f), touched ? " Tap again to open." : "");
    tip.classList.add("on");
    const left = here.left - all.left + at.cx - tip.offsetWidth / 2;
    tip.style.left = `${Math.max(0, Math.min(root.clientWidth - tip.offsetWidth, left))}px`;
    tip.style.top = `${here.top - all.top + at.cy + (below ? 16 : -tip.offsetHeight - 16)}px`;
  }
  let touched = false;
  function paint() {
    root.classList.toggle("choosing", Boolean(chosen) || matches.size > 0);
    for (const [slug, m] of marks) m.a.classList.toggle("on", slug === chosen || matches.has(slug));
    for (const m of new Set([...marks.values()].map((x) => x.fill))) m.forEach((b) => b.classList.remove("on"));
    tip.classList.remove("on");
    if (!chosen) return;
    const { at, x, half, fill, a, r } = marks.get(chosen);
    if (!at) return;
    const tall = 8;
    const [left, right] = [x(0), x(1)];
    const put = (el, from, to) => {
      el.setAttribute("x", from);
      el.setAttribute("width", Math.max(0, to - from));
      el.setAttribute("y", half - tall);
      el.setAttribute("height", 2 * tall);
      el.classList.add("on");
    };
    put(fill[0], left, at.cx - 1.5);
    put(fill[1], at.cx + 1.5, right);
    // a copy on top of its neighbours: moving the link itself would lose the reader's focus and swallow the click
    fill[2].setAttribute("cx", at.cx);
    fill[2].setAttribute("cy", at.cy);
    fill[2].setAttribute("r", a.querySelector(".dot").getAttribute("r"));
    fill[2].classList.add("on");
    label(funds.find((f) => f.slug === chosen), at, plots[r].querySelector(".row-svg"));
  }
  function choose(slug, byTouch = false) {
    if (slug === chosen && byTouch === touched) return;
    [chosen, touched] = [slug, byTouch];
    paint();
  }

  const axis = h("div", { class: "row axis", "aria-hidden": "true" }, h("p", { class: "row-name" }),
    h("div", null, h("div", { class: "axis-scale" }, ...[0, 25, 50, 75, 100].map((v) => h("span", { style: { left: `${v}%` } }, `${v}%`))),
      h("div", { class: "axis-ends" }, h("span", null, "Nothing in common"), h("span", null, "Same as its index"))));
  const root = h("div", { class: "swarm", role: "group", "aria-label": "Every fund by category, placed by how much of it is the same as its index. "
    + "Arrow keys move between funds, Enter opens one. The All funds page has the same figures as a table." }, ...plots, axis, tip);
  root.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && !root.contains(document.activeElement) && choose(null));
  root.addEventListener("focusin", (e) => {
    const slug = [...marks].find(([, m]) => m.a === e.target)?.[0];
    below = false;
    if (slug) choose(slug);
  });
  // Escape takes the label away without moving the pointer or the focus (WCAG 1.4.13)
  document.addEventListener("keydown", function off(e) {
    if (!root.isConnected) document.removeEventListener("keydown", off);
    else if (e.key === "Escape") choose(null);
  });
  root.addEventListener("focusout", (e) => root.contains(e.relatedTarget) || choose(null));
  root.addEventListener("keydown", (e) => {
    const at = [...marks.values()].find((m) => m.a === e.target);
    if (!at || !/^(Arrow|Home|End)/.test(e.key)) return;
    e.preventDefault();
    const [r, i] = step(rows.map((x) => x.map((d) => d.same)), [at.r, at.i], e.key);
    const next = marks.get(rows[r][i].f.slug).a;
    at.a.setAttribute("tabindex", -1);
    next.setAttribute("tabindex", 0);
    next.focus();
  });
  return { root, highlight(list, one) {
    const drawn = list.filter((f) => marks.has(f.slug));
    matches = new Set(drawn.map((f) => f.slug));
    [chosen, touched] = [one && drawn.length ? drawn[0].slug : null, false];
    paint();
  } };
}

// ---- fund page: twelve months, each a column split like the bar --------------------------------------------------------------
export function monthColumns(fund) {
  const months = fund.monthly;
  const mean = 1 - fund.portfolio.active_share_mean;
  const last = months.findLast((m) => m.status === "ok");
  const say = (m) => (m.status === "ok" ? `${month(m.month)}: ${samePct(m.active_share)} the same as the ${fund.benchmark}, ${split(m.active_share).different}% different.`
    : `${month(m.month)}: not used. ${m.reason}.`);
  const hint = say(last);
  const readout = h("p", { class: "readout", "aria-live": "polite" }, hint);
  const root = svg("svg", { focusable: "false", "aria-hidden": "true" });
  const box = h("div", { class: "columns" }, root);
  const [top, plot, bottom] = [22, 200, 26];
  let slot = 1;
  let left = 0;
  onWidth(box, (w) => {
    left = 40;
    const right = 4;
    slot = (w - left - right) / months.length;
    const wide = Math.min(44, slot - (slot > 30 ? 8 : 4));
    const y = (v) => top + (1 - v) * plot;
    root.setAttribute("viewBox", `0 0 ${w} ${top + plot + bottom}`);
    root.setAttribute("height", top + plot + bottom);
    const parts = [0, 0.5, 1].flatMap((v) => [svg("line", { class: "grid", x1: left, x2: w - right, y1: y(v), y2: y(v) }),
      svg("text", { class: "tick", x: left - 8, y: y(v) + 4, "text-anchor": "end" }, `${v * 100}%`)]);
    months.forEach((m, i) => {
      const x = left + i * slot + (slot - wide) / 2;
      const g = svg("g", { class: "column" });
      if (m.status === "ok") {
        const cut = y(1 - m.active_share);
        g.append(svg("rect", { class: "extra", x, y: y(1), width: wide, height: Math.max(0, cut - y(1) - 1) }),
          svg("rect", { class: "same", x, y: cut + 1, width: wide, height: Math.max(0, y(0) - cut - 1) }));
        if (slot > 36 && (m === last || i === 0)) g.append(svg("text", { class: "value", x: x + wide / 2, y: cut + 17, "text-anchor": "middle" }, samePct(m.active_share)));
      } else {
        g.append(svg("rect", { class: "hollow", x: x + 0.75, y: y(1) + 0.75, width: wide - 1.5, height: plot - 1.5 }));
        if (wide > 30) g.append(svg("text", { class: "tick", x: x + wide / 2, y: y(0.5) + 4, "text-anchor": "middle" }, "no data"));
      }
      parts.push(g);
      const everyOther = slot < 44 && i % (slot < 26 ? 3 : 2) !== (months.length - 1) % (slot < 26 ? 3 : 2);
      if (!everyOther) parts.push(svg("text", { class: "tick", x: x + wide / 2, y: top + plot + 18, "text-anchor": "middle" }, monthShort(m.month).slice(0, 3)));
    });
    parts.push(svg("line", { class: "average", x1: left, x2: w - right, y1: y(mean), y2: y(mean) }),
      svg("text", { class: "average-name", x: w - right, y: top - 8, "text-anchor": "end" }, `Dashed line: average, ${samePct(fund.portfolio.active_share_mean)} the same`));
    root.replaceChildren(...parts);
  });
  explorable(box, { count: () => months.length, at: (x) => Math.max(0, Math.min(months.length - 1, Math.floor((x - left) / slot))),
    label: `Share of the fund that is the same as the ${fund.benchmark}, month by month. Arrow keys move through the months.`,
    show: (i) => {
      readout.textContent = i === null ? hint : say(months[i]);
      root.classList.toggle("choosing", i !== null);
      root.querySelectorAll(".column").forEach((g, n) => g.classList.toggle("on", n === i));
    } });
  return h("figure", null, box, readout);
}

// ---- fund page: excess return with the range the true value could plausibly lie in ---------------------------------------------
const nice = (v) => [0.02, 0.03, 0.05, 0.08, 0.1, 0.15, 0.2, 0.3, 0.5, 1].find((n) => v <= n) ?? Math.ceil(v);

export function rangeScale(windows) {
  return nice(Math.max(...windows.map(likelyRange).filter(Boolean).flat().map(Math.abs), 0.01));
}

export function rangePlot(w, limit, showTicks) {
  const range = likelyRange(w);
  const box = h("div", { class: "range", role: "img", "aria-label": range
    ? `${signed(w.excess * 100)} points a year; likely between ${signed(range[0] * 100, 1)} and ${signed(range[1] * 100, 1)}` : "No result" });
  const root = svg("svg", { focusable: "false", "aria-hidden": "true" });
  box.append(root);
  onWidth(box, (width) => {
    const [h1, foot] = [34, showTicks ? 22 : 0];
    const x = (v) => 8 + ((v + limit) / (2 * limit)) * (width - 16);
    root.setAttribute("viewBox", `0 0 ${width} ${h1 + foot}`);
    root.setAttribute("height", h1 + foot);
    const parts = [-limit, -limit / 2, limit / 2, limit].map((v) => svg("line", { class: "grid", x1: x(v), x2: x(v), y1: 0, y2: h1 }));
    parts.push(svg("line", { class: "zero", x1: x(0), x2: x(0), y1: 0, y2: h1 }));
    if (range) parts.push(svg("line", { class: "likely", x1: x(range[0]), x2: x(range[1]), y1: h1 / 2, y2: h1 / 2 }),
      svg("circle", { class: "point", cx: x(w.excess), cy: h1 / 2, r: 6 }));
    if (showTicks) [-limit, 0, limit].forEach((v, i) => parts.push(svg("text", { class: "tick", x: x(v), y: h1 + 16, "text-anchor": ["start", "middle", "end"][i] },
      v === 0 ? "level" : `${signed(v * 100, 0)} points`)));
    root.replaceChildren(...parts);
  });
  return box;
}

// ---- fund page: one stock's weight in the index and in the fund ------------------------------------------------------------------
export function weightPair(stock, limit) {
  const at = (v) => `${Math.max(0, Math.min(1, v / limit)) * 100}%`;
  const [lo, hi] = [Math.min(stock.w_fund, stock.w_index), Math.max(stock.w_fund, stock.w_index)];
  return h("span", { class: `pair ${stock.w_fund >= stock.w_index ? "more" : "less"}`, "aria-hidden": "true" },
    h("i", { class: "both", style: { width: at(lo) } }), h("i", { class: "gap", style: { left: at(lo), width: at(hi - lo) } }));
}

export const rangeText = (w) => {
  const r = likelyRange(w);
  return r ? `${signed(r[0] * 100, 1)} to ${signed(r[1] * 100, 1)}` : "";
};
