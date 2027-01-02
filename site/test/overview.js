// Take the picture of the website for the README, then print reports/overview.html to the PDF beside it:  npm run overview
// The last line of the PDF is a comment with the sha256 of the page it was printed from, so tests/test_report.py can tell
// when the page has changed and the PDF has not.
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import { serve } from "./server.js";

const page_ = new URL("../../reports/overview.html", import.meta.url);
const pdf = new URL("../../reports/Closet_Indexing_Project_Overview.pdf", import.meta.url);
const picture = new URL("../../docs/images/website.png", import.meta.url);
const { as_of: asOf } = JSON.parse(readFileSync(new URL("../data/v1/meta.json", import.meta.url), "utf8"));
const chrome = process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" };
const browser = await puppeteer.launch({ ...chrome, args: ["--no-sandbox", "--force-color-profile=srgb", "--allow-file-access-from-files"] });
const server = await serve();
try {
  const home = await browser.newPage();
  // As it looks in the month after the release, before the notice that newer months are due.
  await home.evaluateOnNewDocument((t) => {
    const Real = Date;
    globalThis.Date = class extends Real { constructor(...a) { if (a.length) super(...a); else super(t); } static now() { return t; } };
  }, Date.parse(asOf) + 5 * 864e5);
  await home.setViewport({ width: 1280, height: 985, deviceScaleFactor: 1.5 });
  await home.goto(server.url, { waitUntil: "networkidle0" });
  await home.screenshot({ path: fileURLToPath(picture) });

  const page = await browser.newPage();
  await page.setViewport({ width: 1280, height: 720 });
  await page.goto(page_.href, { waitUntil: "networkidle0" });
  const problems = await page.evaluate(async () => {
    await document.fonts.ready;
    const out = [...document.images].filter((i) => !i.naturalWidth).map((i) => `picture missing: ${i.src}`);
    if (![...document.fonts].some((f) => f.status === "loaded")) out.push("the typeface did not load");
    [...document.querySelectorAll("section")].forEach((s, i) => {
      const foot = s.querySelector(".foot").getBoundingClientRect();
      const low = Math.max(...[...s.children].filter((e) => !e.classList.contains("foot")).map((e) => e.getBoundingClientRect().bottom));
      if (low > foot.top || s.scrollWidth > s.clientWidth) out.push(`page ${i + 1}: the text does not fit`);
    });
    return out;
  });
  if (problems.length) throw new Error(problems.join("; "));
  const bytes = await page.pdf({ width: "1280px", height: "720px", printBackground: true, preferCSSPageSize: true, tagged: true });
  const hash = createHash("sha256").update(readFileSync(page_, "utf8").replaceAll("\r\n", "\n")).digest("hex");
  writeFileSync(pdf, Buffer.concat([bytes, Buffer.from(`\n% overview.html sha256 ${hash}\n`)]));
  console.log(`printed ${pdf.pathname}`);
} finally {
  await browser.close();
  server.close();
}
