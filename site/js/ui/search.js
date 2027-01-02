// Type-ahead search for a fund or a fund house: an ARIA combobox with a list of links' worth of information per option.
import { formerMatch, search } from "../lib/calc.js";
import { h } from "../lib/dom.js";
import { house, plural, samePct } from "../lib/format.js";
import { fundsHash } from "../lib/routes.js";

const SHOWN = 8;
let made = 0;

export function searchBox({ funds, label, showLabel = false, placeholder, onpick, onmatch = () => {}, big = false, exclude = [] }) {
  const id = `find-${(made += 1)}`;
  let found = [];
  let at = -1;
  const list = h("ul", { id: `${id}-list`, role: "listbox", "aria-label": "Matching funds", hidden: true });
  const status = h("p", { class: "find-none", role: "status" });
  const input = h("input", { id, type: "text", role: "combobox", autocomplete: "off", autocapitalize: "off", spellcheck: "false", placeholder,
    "aria-autocomplete": "list", "aria-expanded": "false", "aria-controls": `${id}-list` });

  const close = () => {
    at = -1;
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  };
  const mark = (i) => {
    at = i;
    [...list.children].forEach((o, n) => o.setAttribute("aria-selected", String(n === i)));
    if (i >= 0) {
      input.setAttribute("aria-activedescendant", list.children[i].id);
      list.children[i].scrollIntoView({ block: "nearest" });
    } else input.removeAttribute("aria-activedescendant");
    onmatch(i >= 0 ? [found[i]] : found, i >= 0);
  };
  const pick = (f) => {
    input.value = "";
    status.textContent = "";
    close();
    onmatch([], false);
    onpick(f);
  };
  const update = () => {
    const all = search(funds.filter((f) => !exclude.includes(f.slug)), input.value);
    found = all.slice(0, SHOWN);
    list.replaceChildren(...found.map((f, i) => h("li", { id: `${id}-${i}`, role: "option", "aria-selected": "false",
      onpointerdown: (e) => e.preventDefault(), onclick: () => pick(f) },
      h("span", { class: "find-name" }, f.name),
      h("span", { class: "find-more" }, formerMatch(f, input.value) ? `Until lately ${formerMatch(f, input.value)}. ` : "",
        `${house(f.amc)}, ${f.category}${f.portfolio ? `, ${samePct(f.portfolio.active_share)} the same as its index` : ""}`))));
    const typed = input.value.trim() !== "";
    list.hidden = !found.length;
    input.setAttribute("aria-expanded", String(found.length > 0));
    input.removeAttribute("aria-activedescendant");
    at = -1;
    status.replaceChildren(...(!typed ? [] : !all.length ? [`Not here. This site covers ${funds.length} funds, not every fund or fund house. `, h("a", { href: fundsHash() }, "See which ones")]
      : all.length > SHOWN ? [`${SHOWN} of ${plural(all.length, "match", "matches")} shown. Type more to narrow them.`] : []));
    onmatch(all, false);
  };
  input.addEventListener("input", update);
  input.addEventListener("focus", () => input.value.trim() && update());
  input.addEventListener("blur", close);
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (list.hidden) update();
      if (found.length) mark((at + (e.key === "ArrowDown" ? 1 : at < 0 ? 0 : -1) + found.length) % found.length);
    } else if (e.key === "Enter" && found.length && !list.hidden) {
      e.preventDefault();
      pick(found[Math.max(0, at)]);
    } else if (e.key === "Escape") {
      if (list.hidden) input.value = "";
      close();
      status.textContent = "";
      onmatch([], false);
    }
  });
  return h("div", { class: big ? "find find-big" : "find", role: "search", "aria-label": label },
    h("label", { for: id, class: showLabel ? null : "sr" }, label), h("div", { class: "find-box" }, input, list), status);
}
