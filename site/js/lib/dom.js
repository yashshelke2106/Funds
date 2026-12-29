// The only place that creates elements. Data reaches the page as text nodes and checked attributes, never as markup.
const SVG = "http://www.w3.org/2000/svg";

function build(node, props, children) {
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) {
      if (typeof v !== "function") throw new TypeError(`${k} needs a function`);
      node.addEventListener(k.slice(2), v);
    } else if (k === "style") {
      for (const [p, value] of Object.entries(v)) node.style.setProperty(p, value);
    } else {
      if (k === "href" && !/^(#|https:\/\/|data\/)/.test(v)) throw new TypeError(`refused link ${v}`);
      node.setAttribute(k, v === true ? "" : v);
    }
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export const h = (tag, props, ...children) => build(document.createElement(tag), props, children);
export const svg = (tag, props, ...children) => build(document.createElementNS(SVG, tag), props, children);

// On a phone some tables are laid out as lists. Changing `display` makes browsers forget that they are tables, so say it again.
export function tableRoles(table) {
  const roles = { THEAD: "rowgroup", TBODY: "rowgroup", TR: "row", TD: "cell" };
  table.setAttribute("role", "table");
  table.querySelectorAll("thead, tbody, tr, td, th").forEach((el) => el.setAttribute("role", roles[el.tagName] ?? (el.getAttribute("scope") === "row" ? "rowheader" : "columnheader")));
  return table;
}

const waiting = new Set();

// Draw every new chart as soon as its page is in the document, so that the first frame a reader sees is already right.
export function drawNow() {
  waiting.forEach((run) => run(true));
  waiting.clear();
}

// Redraw a chart whenever its box changes width, and once more when the typeface has arrived.
export function onWidth(box, draw) {
  let last = 0;
  const run = (force) => {
    const w = Math.floor(box.clientWidth);
    if (w > 0 && (force || w !== last)) {
      last = w;
      draw(w);
    }
  };
  waiting.add(run);
  new ResizeObserver(() => run(false)).observe(box);
  document.fonts?.ready.then(() => run(true));
}

// Pointer and keyboard access to the parts of a chart. `at(x, y)` turns a position into an index, `show(index)` displays it,
// null means "nothing selected". Everything shown this way is also in a table on the same page.
export function explorable(el, { count, at, show, label }) {
  let current = null;
  const go = (i) => {
    current = i;
    show(i);
  };
  const point = (e) => {
    const box = el.getBoundingClientRect();
    go(at(e.clientX - box.left, e.clientY - box.top));
  };
  build(el, { tabindex: 0, role: "application", "aria-roledescription": "chart", "aria-label": label,
    onpointermove: point, onpointerdown: point, onfocus: () => el.matches(":focus-visible") && current === null && go(0),
    onpointerleave: (e) => e.pointerType === "mouse" && go(null), onblur: () => go(null),
    onkeydown: (e) => {
      const n = count();
      const to = { ArrowRight: (current ?? -1) + 1, ArrowLeft: (current ?? n) - 1, Home: 0, End: n - 1 }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      go(Math.max(0, Math.min(n - 1, to)));
    } }, []);
  return el;
}

// Copying can be refused by the browser or the frame around the page; say which it was.
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function download(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
