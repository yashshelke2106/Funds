// The site in a real browser with the committed data. CHROME_PATH chooses the browser.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { after, before, test } from "node:test";
import puppeteer from "puppeteer-core";
import { serve } from "../server.js";

const DATA = new URL("../../data/v1/", import.meta.url);
const read = (path) => JSON.parse(readFileSync(new URL(path, DATA), "utf8"));
const META = read("meta.json");
const FUNDS = read("funds.json").funds;
const AXE = readFileSync(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
const NOW = Date.parse("2026-12-30T06:00:00Z");

const pick = (test) => {
  const f = FUNDS.find(test);
  assert.ok(f, "the data no longer holds an example this test needs");
  return f;
};
const byShare = FUNDS.filter((f) => f.portfolio).sort((a, b) => a.portfolio.active_share - b.portfolio.active_share);
const LARGE = pick((f) => f.label && f.returns?.excess_24m_regular !== null);
const OTHER = pick((f) => f.portfolio && !f.fees);
const BARE = pick((f) => !f.portfolio);
const SHORT = pick((f) => f.portfolio && f.portfolio.months < META.windows.holdings.months);
const LONGEST = [...FUNDS].sort((a, b) => b.name.length - a.name.length)[0];
const PAIR = `compare-${LARGE.slug}-vs-${OTHER.slug}-vs-${byShare.at(-1).slug}`;
const ROUTES = { home: "", funds: "funds", fund: `fund-${LARGE.slug}`, other: `fund-${OTHER.slug}`, bare: `fund-${BARE.slug}`, compare: PAIR, empty: "compare", method: "method", lost: "fund-no-such-fund" };

let browser;
let server;
before(async () => {
  server = await serve();
  browser = await puppeteer.launch({ executablePath: process.env.CHROME_PATH || "/usr/bin/google-chrome", args: ["--no-sandbox"] });
});
after(async () => {
  await browser?.close();
  server?.close();
});

// A page with a fixed clock that records everything that should never happen.
async function open(hash = "", { width = 1280, height = 900, scheme = "light", now = NOW, setup, url = server.url, bypass = false, touch = false } = {}) {
  const page = await browser.newPage();
  page.trouble = [];
  page.on("console", (m) => ["error", "warning"].includes(m.type()) && page.trouble.push(`console: ${m.text()}`));
  page.on("pageerror", (e) => page.trouble.push(`error: ${e.message}`));
  page.on("request", (r) => /^(data|blob):/.test(r.url()) || r.url().startsWith(new URL(url).origin) || page.trouble.push(`request to ${r.url()}`));
  await page.setViewport({ width, height, hasTouch: touch, isMobile: touch });
  await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: scheme }]);
  await page.setBypassCSP(bypass);
  await page.evaluateOnNewDocument((t) => {
    const Real = Date;
    globalThis.Date = class extends Real {
      constructor(...a) {
        super(...(a.length ? a : [t]));
      }
      static now() {
        return t;
      }
    };
  }, now);
  if (setup) await page.evaluateOnNewDocument(setup);
  await page.goto(url + (hash && `#${hash}`), { waitUntil: "networkidle0" });
  await ready(page);
  return page;
}
const ready = (page) => page.waitForFunction(() => !document.getElementById("main").hasAttribute("aria-busy"));
const text = (page, selector) => page.$eval(selector, (e) => e.textContent.replace(/\s+/g, " ").trim());
async function visit(page, hash) {
  await page.evaluate((h) => (location.hash = h), hash);
  await page.waitForFunction((h) => location.hash === `#${h}`, {}, hash);
  await new Promise((r) => setTimeout(r, 0));
  await ready(page);
}

test("every page renders without errors, foreign requests or odd addresses", async () => {
  for (const [name, hash] of Object.entries(ROUTES)) {
    const page = await open(hash);
    assert.ok((await text(page, "h1")).length > 5, name);
    const hrefs = await page.$$eval("a", (as) => as.map((a) => a.getAttribute("href")).filter((x) => x.startsWith("#")));
    for (const x of hrefs) assert.match(x, /^#[A-Za-z0-9-]+$/, name);
    assert.deepEqual(page.trouble, [], name);
    await page.close();
  }
});

test("every published fund has a page that says how much is the same", async () => {
  const page = await open("funds");
  for (const f of FUNDS) {
    await visit(page, `fund-${f.slug}`);
    await page.waitForFunction((n) => document.querySelector("h1").textContent === n, { timeout: 5000 }, f.name);
    const band = await text(page, "main .band");
    assert.doesNotMatch(await text(page, "main"), /\b(null|undefined|NaN|Infinity|object Object)\b/, f.slug);
    if (f.portfolio) assert.ok(band.includes(`${Math.round((1 - f.portfolio.active_share) * 100)}% is the same as the`), f.slug);
    else assert.match(band, /not collected this fund's portfolio/, f.slug);
  }
  assert.deepEqual(page.trouble, []);
  await page.close();
});

test("the home page can be searched with the keyboard alone", async () => {
  const page = await open();
  await page.focus(".find input");
  await page.keyboard.type("sbi");
  const wanted = FUNDS.filter((f) => /^SBI/.test(f.amc));
  const options = await page.$$eval("[role=option] .find-name", (o) => o.map((x) => x.textContent));
  assert.equal(options.length, Math.min(8, wanted.length));
  assert.equal(await page.$$eval(".swarm a.on", (a) => a.length), wanted.filter((f) => f.portfolio).length);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  const active = await page.$eval(".find input", (i) => document.getElementById(i.getAttribute("aria-activedescendant")).querySelector(".find-name").textContent);
  assert.equal(active, options[1]);
  assert.equal(await page.$$eval(".swarm a.on", (a) => a.length), 1);
  await page.keyboard.press("Enter");
  await page.waitForFunction((n) => document.querySelector("h1").textContent === n, {}, options[1]);
  assert.equal(await page.evaluate(() => document.activeElement.tagName), "H1");
  await page.goBack();
  await page.waitForFunction(() => /just the index/.test(document.querySelector("h1").textContent));
  await page.focus(".find input");
  await page.keyboard.type("zzzz");
  assert.match(await text(page, ".find-none"), new RegExp(`This site covers ${FUNDS.length} funds`));
  assert.equal(await page.$eval(".find-none a", (a) => a.getAttribute("href")), "#funds");
  await page.close();
});

test("the picture answers arrow keys and Enter", async () => {
  const page = await open();
  await page.$eval(".swarm a[tabindex='0']", (a) => a.focus());
  const first = await page.evaluate(() => document.activeElement.getAttribute("href"));
  await page.keyboard.press("ArrowLeft");
  const second = await page.evaluate(() => document.activeElement.getAttribute("href"));
  assert.notEqual(first, second);
  assert.match(await text(page, ".tip"), /% the same as the .*% different\.$/);
  await page.keyboard.press("ArrowDown");
  const third = await page.evaluate(() => document.activeElement.getAttribute("href"));
  assert.equal(await page.$$eval(".swarm a[tabindex='0']", (a) => a.length), 1);
  await page.keyboard.press("Enter");
  await page.waitForFunction((h) => location.hash === h, {}, third);
  await page.close();
});

test("the label on the picture can be reached with the pointer and closed with Escape", async () => {
  const page = await open();
  const dot = await page.$eval(".swarm .row:nth-child(4) a .dot", (c) => {
    const b = c.getBoundingClientRect();
    return [b.x + b.width / 2, b.y + b.height / 2];
  });
  await page.mouse.move(dot[0], dot[1] - 60);
  await page.mouse.move(...dot, { steps: 8 });
  const chosen = await text(page, ".tip.on b");
  const tip = await page.$eval(".tip", (t) => {
    const b = t.getBoundingClientRect();
    return [b.x + b.width / 2, b.y + b.height / 2, b.y];
  });
  assert.ok(tip[1] < dot[1], "coming from above, the label stays above");
  await page.mouse.move(dot[0], tip[2] + 20);
  assert.equal(await text(page, ".tip.on b"), chosen);
  await page.keyboard.press("Escape");
  assert.equal(await page.$(".tip.on"), null);
  await page.close();
});

test("a tap selects a dot first and opens it the second time; a mouse click opens at once", async () => {
  const page = await open("", { width: 390, height: 800, touch: true });
  const spot = await page.$eval(".swarm .row-plot a:last-of-type .dot", (c) => {
    c.scrollIntoView({ block: "center" });
    const b = c.getBoundingClientRect();
    return [b.x + b.width / 2, b.y + b.height / 2];
  });
  await page.touchscreen.tap(...spot);
  await page.waitForFunction(() => /% the same as the/.test(document.querySelector(".tip.on")?.textContent));
  assert.equal(await page.evaluate(() => location.hash), "");
  await new Promise((r) => setTimeout(r, 400)); // two taps, not one double tap
  await page.touchscreen.tap(...spot);
  await page.waitForFunction(() => location.hash.startsWith("#fund-"));
  await page.close();
});

test("unknown addresses explain themselves and unknown parts of a comparison are left out", async () => {
  let page = await open("fund-no-such-fund");
  assert.equal(await text(page, "h1"), "Nothing here");
  assert.match(await text(page, ".sub"), /No fund has this address/);
  await page.close();
  page = await open(`compare-${LARGE.slug}-vs-no-such-fund`);
  assert.match(await text(page, "main .band"), /1 address in this link did not match a fund and was left out/);
  await page.close();
});

test("missing data is explained, never drawn empty", async () => {
  let page = await open(`fund-${OTHER.slug}`);
  assert.match(await text(page, "main"), /Fees and returns are not collected yet for funds outside large cap/);
  assert.equal(await page.$$eval(".windows, .fee-bar, .plans", (x) => x.length), 0);
  await page.close();
  page = await open(`fund-${BARE.slug}`);
  assert.equal(await page.$$eval(".portfolio, .columns, .stocks", (x) => x.length), 0);
  assert.equal(await page.$$eval(".window", (x) => x.length), 3);
  await page.close();
  page = await open(`fund-${SHORT.slug}`);
  const gaps = read(`funds/${SHORT.slug}.json`).monthly.filter((m) => m.status !== "ok");
  assert.equal(await page.$$eval(".hollow", (x) => x.length), gaps.length);
  assert.ok((await text(page, "main")).includes(gaps[0].reason.replace(/\b20\d\d-\d\d(-\d\d)?\b/g, "").slice(0, 20)));
  await page.close();
});

test("the fee calculator multiplies the published gap by the amount typed", async () => {
  const page = await open(`fund-${LARGE.slug}`);
  const { regular, direct } = read(`funds/${LARGE.slug}.json`).fees;
  const inr = (x) => `₹${Math.round(x).toLocaleString("en-IN")}`;
  assert.ok((await text(page, ".answers")).includes(`On ₹1,00,000 that is ${inr(1e5 * regular.gap)} a year`));
  const type = async (value) => {
    await page.click("#amount", { count: 3 });
    await page.keyboard.type(value);
  };
  await type("2.5 lakh");
  assert.ok((await text(page, ".money")).includes(`${inr(2.5e5 * (regular.ter - regular.comparator_ter))} is extra`));
  assert.ok((await text(page, ".answers")).includes("On ₹1,00,000"), "the sentence at the top waits until the reader is done");
  await page.keyboard.press("Enter");
  assert.ok((await text(page, ".answers")).includes(`On ₹2,50,000 that is ${inr(2.5e5 * regular.gap)} a year`));
  for (const wrong of ["lots", "1e9", "0", "-500", "999999999999999"]) { // several of these start with a readable number
    await type(wrong);
    await page.keyboard.press("Enter");
    assert.match(await text(page, ".error"), /Type an amount in rupees/, wrong);
    assert.equal(await page.$eval("#amount", (i) => i.getAttribute("aria-invalid")), "true");
    assert.equal(await page.$eval(".money", (m) => getComputedStyle(m).visibility), "hidden", wrong);
    assert.ok((await text(page, ".answers")).includes("On ₹2,50,000"), wrong);
  }
  await page.reload({ waitUntil: "networkidle0" });
  assert.equal(await page.$eval("#amount", (i) => i.value), "2,50,000"); // the last good amount, never a half-typed one
  await type("1,00,000");
  await page.focus("input[value=regular]");
  await page.keyboard.press("ArrowRight");
  assert.ok((await text(page, ".answers")).includes(inr(1e5 * direct.gap)));
  await page.reload({ waitUntil: "networkidle0" });
  assert.equal(await page.$eval("input[value=direct]", (i) => i.checked), true); // the choice is remembered
  await page.close();
});

test("the notice about old data follows the clock", async () => {
  const [y, m] = META.next_release.due.split("-").map(Number);
  const at = async (day, hash = "") => {
    const page = await open(hash, { now: Date.UTC(y, m - 1, day, 6) });
    const said = await page.$$eval(".stale", (x) => x.map((e) => e.textContent));
    await page.close();
    return said;
  };
  assert.deepEqual(await at(11), []);
  assert.match((await at(12))[0], /One newer month is due but not here yet/);
  for (const hash of Object.values(ROUTES)) assert.equal((await at(80, hash)).length, 1, hash);
});

test("the table filters, sorts and keeps the address in step", async () => {
  const page = await open("funds-large-cap");
  const rows = () => page.$$eval(".funds tbody tr", (r) => r.length);
  assert.equal(await rows(), FUNDS.filter((f) => f.category === "Large Cap").length);
  await page.select(".filters select", "Mid Cap");
  assert.equal(await rows(), FUNDS.filter((f) => f.category === "Mid Cap").length);
  assert.equal(await page.evaluate(() => location.hash), "#funds-mid-cap");
  await page.select(".filters select", "");
  assert.equal(await rows(), FUNDS.length);
  const names = () => page.$$eval(".funds tbody th a", (a) => a.map((x) => x.textContent));
  assert.equal((await names())[0], byShare[0].name);
  await page.click("[data-key=same] button");
  assert.equal((await names())[0], byShare.at(-1).name);
  assert.equal(await page.$eval("[data-key=same]", (t) => t.getAttribute("aria-sort")), "ascending");
  await page.close();
});

test("the CSV holds what is shown, and refusals are reported", async () => {
  const page = await open("funds-large-cap", { setup: () => {
    navigator.clipboard.writeText = async (t) => {
      globalThis.copied = t;
    };
  } });
  const [save, copy] = await page.$$(".exports button");
  await copy.click();
  await page.waitForFunction(() => /Copied/.test(document.querySelector(".said").textContent));
  const lines = (await page.evaluate(() => globalThis.copied)).trim().split("\r\n");
  assert.equal(lines.length, 1 + FUNDS.filter((f) => f.category === "Large Cap").length);
  assert.match(lines[0], /^Fund,Category,Same as its index \(%\)/);
  await page.evaluate(() => (navigator.clipboard.writeText = () => Promise.reject(new Error("no"))));
  await copy.click();
  await page.waitForFunction(() => /did not allow copying/.test(document.querySelector(".said").textContent));
  await save.click();
  assert.match(await text(page, ".said"), /Download of \d+ funds started/);
  assert.deepEqual(page.trouble, []);
  await page.close();
});

test("no page scrolls sideways at any width", async () => {
  const hashes = [...Object.values(ROUTES), `fund-${LONGEST.slug}`, `fund-${byShare[0].slug}`, `fund-${byShare.at(-1).slug}`, `fund-${SHORT.slug}`];
  for (const width of [320, 390, 768, 1280]) {
    const page = await open("", { width });
    for (const hash of hashes) {
      await visit(page, hash || "home");
      const [over, wide] = await page.evaluate(() => {
        document.querySelectorAll("details").forEach((d) => (d.open = true));
        const w = document.documentElement.clientWidth;
        const out = [...document.querySelectorAll("main *:not(.sr)")].filter((e) => e.getBoundingClientRect().right > w + 1 && !e.closest(".sr, svg"));
        return [document.documentElement.scrollWidth - w, out.slice(0, 3).map((e) => `${e.tagName}.${e.className}`)];
      });
      assert.ok(over <= 0 && !wide.length, `#${hash} at ${width}px: ${over}px too wide, ${wide}`);
    }
    await page.close();
  }
});

test("axe finds nothing serious in light or dark, wide or narrow", async () => {
  for (const scheme of ["light", "dark"]) for (const width of [1280, 390]) {
    const page = await open("", { scheme, width, bypass: true });
    await page.evaluate(AXE);
    for (const [name, hash] of Object.entries(ROUTES)) {
      await visit(page, hash || "home");
      const found = await page.evaluate(async () => {
        document.querySelectorAll("details").forEach((d) => (d.open = true));
        const r = await globalThis.axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"] });
        return r.violations.map((v) => `${v.impact} ${v.id}: ${v.nodes.slice(0, 2).map((n) => n.target.join(" ")).join(" | ")}`);
      });
      assert.deepEqual(found, [], `${name}, ${scheme}, ${width}px`);
    }
    await page.close();
  }
});

test("data-theme on the root wins over the system setting", async () => {
  for (const [scheme, theme] of [["light", "dark"], ["dark", "light"]]) {
    const page = await open("", { scheme });
    const paper = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const system = await paper();
    await page.evaluate((t) => document.documentElement.setAttribute("data-theme", t), theme);
    assert.notEqual(await paper(), system);
    await page.evaluate((t) => document.documentElement.setAttribute("data-theme", t), scheme);
    assert.equal(await paper(), system);
    await page.close();
  }
});

test("works in a sandboxed frame without storage, downloads or clipboard", async () => {
  const framed = await serve(0, { pages: { "/host": `<!doctype html><title>host</title><iframe sandbox="allow-scripts" src="/Funds/#fund-${LARGE.slug}" width="1000" height="800"></iframe>` } });
  const page = await browser.newPage();
  const trouble = [];
  page.on("pageerror", (e) => trouble.push(e.message));
  await page.goto(framed.url.replace("/Funds/", "/host"), { waitUntil: "networkidle0" });
  const frame = page.frames().find((f) => f.url().includes("/Funds/"));
  await frame.waitForSelector(".portfolio");
  assert.equal(await frame.evaluate(() => {
    try {
      return typeof localStorage;
    } catch {
      return "refused";
    }
  }), "refused");
  await frame.click("input[value=direct] + span");
  await frame.evaluate(() => (location.hash = "funds"));
  await frame.waitForSelector(".exports");
  await (await frame.$$(".exports button"))[1].click();
  await frame.waitForFunction(() => /did not allow copying|Copied/.test(document.querySelector(".said").textContent));
  assert.deepEqual(trouble, []);
  await page.close();
  framed.close();
});

test("a failed download of the data is explained and can be retried", async () => {
  let down = true;
  const flaky = await serve(0, { broken: (path) => down && path.endsWith("funds.json") });
  const page = await open("", { url: flaky.url });
  assert.equal(await text(page, "h1"), "The data did not load");
  down = false;
  await page.click("main button");
  await page.waitForFunction(() => /just the index/.test(document.querySelector("h1").textContent));
  await page.close();
  flaky.close();
});

test("nothing jumps while a page loads", async () => {
  for (const hash of [ROUTES.home, ROUTES.fund, ROUTES.funds]) {
    const page = await open(hash, { setup: () => {
      globalThis.shift = 0;
      new PerformanceObserver((l) => l.getEntries().forEach((e) => (globalThis.shift += e.hadRecentInput ? 0 : e.value))).observe({ type: "layout-shift", buffered: true });
    } });
    await new Promise((r) => setTimeout(r, 400));
    const shift = await page.evaluate(() => globalThis.shift);
    assert.ok(shift < 0.02, `#${hash} moved by ${shift}`);
    await page.close();
  }
});

test("the code never builds markup from text", () => {
  const files = ["main", "lib/calc", "lib/data", "lib/dom", "lib/format", "lib/routes", "lib/words", "ui/bar", "ui/charts", "ui/search", "pages/compare", "pages/fund", "pages/funds", "pages/home", "pages/method"];
  const all = files.map((f) => readFileSync(new URL(`../../js/${f}.js`, import.meta.url), "utf8")).join("\n");
  assert.doesNotMatch(all, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|DOMParser|\beval\(|new Function|pushState|window\.open|alert\(|confirm\(/);
});
