// Start-up and routing. The hash decides the page; every page function returns { title, band, body } made of elements.
import { monthsOverdue } from "./lib/calc.js";
import { LoadError, loadFund, loadFunds, loadMeta } from "./lib/data.js";
import { drawNow, h } from "./lib/dom.js";
import { fundHash, fundsHash, methodHash, parse } from "./lib/routes.js";
import { staleNotice } from "./lib/words.js";
import { comparePage } from "./pages/compare.js";
import { fundPage } from "./pages/fund.js";
import { fundsPage } from "./pages/funds.js";
import { home } from "./pages/home.js";
import { methodPage } from "./pages/method.js";
import { searchBox } from "./ui/search.js";

const SITE = "Closet Index Monitor";
const main = document.getElementById("main");
const headerSearch = document.getElementById("find");
let turn = 0;
let quiet = null; // a hash set by a control on the page itself: the address changes, the page stays

function notice(meta, shown = meta.release) {
  const n = staleNotice(shown, monthsOverdue(shown, new Date()), shown === meta.release ? "figures" : "portfolio");
  return n && h("aside", { class: "stale", "aria-label": "Age of the data" },
    h("p", null, h("b", null, n.title), ` ${n.short} `, h("a", { href: methodHash("status") }, "Data status")));
}

function notFound(ctx, what) {
  return { title: "Page not found", band: [h("h1", null, "Nothing here"), h("p", { class: "sub" }, what)],
    body: [h("p", { class: "after" }, "Search for a fund above, or ", h("a", { href: fundsHash() }, `see all ${ctx.funds.length} funds`), ".")] };
}

async function pageFor(ctx, route) {
  const known = (slug) => ctx.funds.some((f) => f.slug === slug);
  if (route.page === "home") return home(ctx);
  if (route.page === "funds") return fundsPage(ctx, route.category);
  if (route.page === "method") return methodPage(ctx);
  if (route.page === "fund") return known(route.slug) ? fundPage(ctx, await loadFund(route.slug)) : notFound(ctx, "No fund has this address. It may have been renamed or merged, or we may not cover it.");
  if (route.page === "compare") {
    const slugs = route.slugs.filter(known);
    return comparePage(ctx, await Promise.all(slugs.map(loadFund)), route.slugs.length - slugs.length);
  }
  return notFound(ctx, "This address does not lead to a page.");
}

const finder = (funds) => searchBox({ funds, label: "Find a fund or fund house", placeholder: "Find a fund or fund house", onpick: (f) => (location.hash = fundHash(f.slug)) });

// Every page but the home page has the search box: in the header where there is room, above the page on a phone. The header
// keeps its height either way, so nothing moves when the box arrives.
function place(view, ctx, withSearch) {
  headerSearch.replaceChildren(...(withSearch ? [finder(ctx.funds)] : []));
  main.replaceChildren(h("div", { class: "band" }, h("div", { class: "wrap" }, withSearch && h("div", { class: "find-narrow" }, finder(ctx.funds)), ctx && notice(ctx.meta, view.month), ...view.band)),
    h("div", { class: "wrap body" }, ...view.body));
  drawNow();
  document.title = view.title === SITE ? SITE : `${view.title} | ${SITE}`;
}

function failed(error) {
  const text = error instanceof LoadError ? "The data files could not be loaded. Check your connection, then try again." : "Something on this page went wrong.";
  place({ title: "Could not load", band: [h("h1", null, "The data did not load"), h("p", { class: "sub" }, text),
    h("p", null, h("button", { type: "button", class: "button", onclick: () => render(false) }, "Try again"))], body: [h("p", { class: "note" }, error.message)] });
}

function goQuietly(hash) {
  if (hash === location.hash) return;
  quiet = hash;
  location.hash = hash;
}

async function render(moveFocus) {
  const mine = (turn += 1);
  const route = parse(location.hash);
  main.setAttribute("aria-busy", "true");
  try {
    const [meta, funds] = await Promise.all([loadMeta(), loadFunds()]);
    const ctx = { meta, funds, goQuietly };
    const view = await pageFor(ctx, route);
    if (mine !== turn) return; // a newer page was asked for meanwhile
    place(view, ctx, route.page !== "home");
    document.querySelectorAll("nav a").forEach((a) => {
      const here = parse(a.getAttribute("href")).page === route.page;
      if (here) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    const target = route.section && document.getElementById(route.section);
    if (target) target.scrollIntoView();
    else if (moveFocus) window.scrollTo(0, 0);
    if (moveFocus) {
      const heading = target?.querySelector("h2") ?? main.querySelector("h1");
      heading?.setAttribute("tabindex", "-1");
      heading?.focus({ preventScroll: true });
    }
  } catch (error) {
    if (mine === turn) failed(error);
    if (!(error instanceof LoadError)) throw error;
  } finally {
    if (mine === turn) main.removeAttribute("aria-busy");
  }
}

document.getElementById("skip").addEventListener("click", () => main.focus());
window.addEventListener("hashchange", () => {
  const mine = location.hash === quiet;
  quiet = null;
  if (!mine) render(true);
});
render(false);
