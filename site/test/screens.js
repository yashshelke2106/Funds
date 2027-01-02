// Pictures of every page:  npm run screens -- <folder> [name filter]
import { mkdirSync, readFileSync } from "node:fs";
import puppeteer from "puppeteer-core";
import { serve } from "./server.js";

const [folder = "screens", only = ""] = process.argv.slice(2);
const FUNDS = JSON.parse(readFileSync(new URL("../data/v1/funds.json", import.meta.url), "utf8")).funds;
const held = FUNDS.filter((f) => f.portfolio).sort((a, b) => a.portfolio.active_share - b.portfolio.active_share);
const large = held.filter((f) => f.label);
const PAGES = {
  home: "", funds: "funds", method: "method", "compare-empty": "compare", "not-found": "fund-no-such-fund",
  compare: `compare-${large[3].slug}-vs-${large.at(-2).slug}`, "compare-three": `compare-${large[0].slug}-vs-${held.at(-1).slug}-vs-${large.at(-1).slug}`,
  "fund-large-cap": `fund-${large[4].slug}`, "fund-most-like-index": `fund-${held[0].slug}`, "fund-least-like-index": `fund-${held.at(-1).slug}`,
  "fund-longest-name": `fund-${[...FUNDS].sort((a, b) => b.name.length - a.name.length)[0].slug}`,
  "fund-missing-month": `fund-${held.find((f) => f.portfolio.months < 12).slug}`, "fund-without-portfolio": `fund-${FUNDS.find((f) => !f.portfolio).slug}`,
};
mkdirSync(folder, { recursive: true });
const server = await serve();
const browser = await puppeteer.launch({ executablePath: process.env.CHROME_PATH || "/usr/bin/google-chrome", args: ["--no-sandbox", "--force-color-profile=srgb"] });
const page = await browser.newPage();
for (const [name, hash] of Object.entries(PAGES).filter(([n]) => n.includes(only))) {
  for (const width of [390, 1280]) for (const scheme of ["light", "dark"]) {
    await page.setViewport({ width, height: width === 390 ? 844 : 900 });
    await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: scheme }]);
    await page.goto(server.url + (hash && `#${hash}`));
    await page.reload({ waitUntil: "networkidle0" });
    await page.screenshot({ path: `${folder}/${name}-${width}-${scheme}.png`, fullPage: true });
  }
}
await browser.close();
server.close();
console.log(`${Object.keys(PAGES).length} pages, two widths, two colour schemes -> ${folder}`);
