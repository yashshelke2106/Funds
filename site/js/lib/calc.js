// Arithmetic behind the pages. Pure functions: no DOM, no clock, no network.

// ---- how old is the data -----------------------------------------------------------------------
export const DUE_DAY = 12; // month M should be here from the 12th of M+1

const toMonth = (index) => `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, "0")}`;
const toIndex = (ym) => {
  const [y, m] = ym.split("-").map(Number);
  return y * 12 + m - 1;
};
export const nextMonth = (ym) => toMonth(toIndex(ym) + 1);

// Months newer than the release that are already due on `now`, counted in Indian time.
export function monthsOverdue(release, now) {
  const ist = new Date(now.getTime() + 330 * 60000);
  const newest = ist.getUTCFullYear() * 12 + ist.getUTCMonth() - (ist.getUTCDate() >= DUE_DAY ? 1 : 2);
  const out = [];
  for (let i = toIndex(release) + 1; i <= newest; i += 1) out.push(toMonth(i));
  return out;
}

// ---- money --------------------------------------------------------------------------------------
export const yearlyCost = (amount, rate) => amount * rate;

// "1,00,000", "₹ 2.5 lakh" and "1 crore" -> rupees; null when it is not an amount.
export function parseAmount(text) {
  const m = /^(?:₹|rs\.?|inr)?\s*([\d,]*\.?\d+)\s*(lakhs?|lacs?|l|crores?|cr|k|thousand)?\s*$/i.exec(text.trim());
  if (!m) return null;
  const unit = (m[2] || "").toLowerCase();
  const times = !unit ? 1 : unit.startsWith("l") ? 1e5 : unit.startsWith("c") ? 1e7 : 1e3;
  const value = Number(m[1].replaceAll(",", "")) * times;
  return Number.isFinite(value) && value > 0 && value <= 1e12 ? value : null;
}

// ---- how sure ------------------------------------------------------------------------------------
// Approximate 95% range around a yearly excess return: 1.96 standard errors, with tracking error / sqrt(years) as the
// standard error of a yearly average.
export function likelyRange(w) {
  if (!w || w.excess === null || !w.tracking_error || !w.years) return null;
  const half = (1.96 * w.tracking_error) / Math.sqrt(w.years);
  return [w.excess - half, w.excess + half];
}

// ---- portfolios ------------------------------------------------------------------------------------
export const stockKey = (s) => s.isin || s.name;

// Each stock of a fund split into the part the index holds too and the part it does not.
export function slices(holdings) {
  return holdings
    .map((s) => ({ stock: s, same: Math.max(0, Math.min(s.w_fund, s.w_index)), extra: Math.max(0, s.w_fund - s.w_index) }))
    .sort((a, b) => b.stock.w_fund - a.stock.w_fund);
}

// How much of two portfolios is the same: the sum of the smaller weight of every stock both hold.
export function portfolioOverlap(a, b) {
  const other = new Map(b.map((s) => [stockKey(s), s.w_fund]));
  return a.reduce((sum, s) => sum + Math.min(s.w_fund, other.get(stockKey(s)) ?? 0), 0);
}

// Stocks held by every fund given, largest common weight first.
export function sharedHoldings(funds) {
  const [first, ...rest] = funds.map((h) => new Map(h.map((s) => [stockKey(s), s])));
  return [...first]
    .filter(([k]) => rest.every((m) => m.has(k)))
    .map(([k, s]) => ({ name: s.name, w_index: s.w_index, weights: [s, ...rest.map((m) => m.get(k))].map((x) => x.w_fund) }))
    .map((r) => ({ ...r, common: Math.min(...r.weights) }))
    .filter((r) => r.common > 0)
    .sort((a, b) => b.common - a.common || a.name.localeCompare(b.name));
}

// ---- the picture of all funds ------------------------------------------------------------------------
// Place circles of radius r at the given x so that none overlap and each sits as close to the line as it can.
export function swarm(xs, r, gap = 1) {
  const d = 2 * r + gap;
  const placed = [];
  return xs
    .map((x, i) => ({ x, i }))
    .sort((a, b) => a.x - b.x || a.i - b.i)
    .map((p) => {
      const near = placed.filter((q) => p.x - q.x < d);
      const options = [0];
      for (const q of near) {
        const h = Math.sqrt(Math.max(0, d * d - (p.x - q.x) ** 2));
        options.push(q.y + h, q.y - h);
      }
      const free = options.filter((y) => near.every((q) => (p.x - q.x) ** 2 + (y - q.y) ** 2 >= d * d - 1e-6));
      const y = free.sort((a, b) => Math.abs(a) - Math.abs(b) || b - a)[0];
      const spot = { ...p, y };
      placed.push(spot);
      return spot;
    })
    .sort((a, b) => a.i - b.i)
    .map(({ y }) => y);
}

// Arrow keys on the picture: left and right along a row by value, up and down to the closest fund in the next row.
export function step(rows, at, key) {
  let [r, i] = at;
  if (key === "ArrowRight") i = Math.min(rows[r].length - 1, i + 1);
  else if (key === "ArrowLeft") i = Math.max(0, i - 1);
  else if (key === "Home") i = 0;
  else if (key === "End") i = rows[r].length - 1;
  else if (key === "ArrowDown" || key === "ArrowUp") {
    const to = r + (key === "ArrowDown" ? 1 : -1);
    if (!rows[to]) return at;
    const x = rows[r][i];
    const gaps = rows[to].map((v) => Math.abs(v - x));
    [r, i] = [to, gaps.indexOf(Math.min(...gaps))];
  }
  return [r, i];
}

// ---- search, sort, export ---------------------------------------------------------------------------
const plain = (s) => s.toLowerCase().replaceAll("&", " and ").replace(/[^a-z0-9 ]+/g, " ").replace(/\s+/g, " ").trim();
const initials = (s) => plain(s).split(" ").map((w) => w[0]).join("");

const has = (text, words) => words.every((w) => text.replaceAll(" ", "").includes(w));

// The former name a search refers to, when the name of today does not explain the match: "bluechip" finds Axis Large Cap.
export function formerMatch(fund, query) {
  const words = plain(query).split(" ").filter(Boolean);
  if (!words.length || has(`${plain(fund.name)} ${plain(fund.amc)} ${plain(fund.category)}`, words)) return null;
  return fund.former_names.find((n) => has(`${plain(n)} ${plain(fund.amc)}`, words)) ?? null;
}

// Every word typed must appear in the fund's name, house or category, or in a name it had before. "midcap" finds "Mid Cap",
// "absl" Aditya Birla Sun Life.
export function search(funds, query, limit = Infinity) {
  const q = plain(query);
  if (!q) return [];
  const words = q.split(" ");
  const scored = [];
  for (const f of funds) {
    const name = plain(f.name);
    const house = f.amc.replace(/ Mutual Fund$/, "");
    const all = `${name} ${plain(f.amc)} ${plain(f.category)}`;
    const squeezed = all.replaceAll(" ", "");
    const short = initials(house).length > 2 ? initials(house) : "";
    if (!words.every((w) => squeezed.includes(w) || w === short) && !formerMatch(f, query)) continue;
    const score = name.startsWith(q) ? 0 : words.every((w) => ` ${name}`.includes(` ${w}`)) ? 1 : 2;
    scored.push({ f, score });
  }
  return scored.sort((a, b) => a.score - b.score || a.f.name.localeCompare(b.f.name)).slice(0, limit).map((x) => x.f);
}

// Sort rows by a value function; rows without a value always go last, whichever way the column is sorted.
export function sortRows(rows, value, descending) {
  return [...rows].sort((a, b) => {
    const [x, y] = [value(a), value(b)];
    if (x === null || y === null) return (x === null) - (y === null) || a.name.localeCompare(b.name);
    const c = typeof x === "string" ? x.localeCompare(y) : x - y;
    return (descending ? -c : c) || a.name.localeCompare(b.name);
  });
}

function csvCell(v) {
  if (v === null || v === undefined) return "";
  let s = String(v);
  if (typeof v === "string" && /^[=+\-@\t]/.test(s)) s = `'${s}`; // a spreadsheet must not run a name as a formula
  return /[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
}

export const toCsv = (columns, rows) =>
  [columns.map((c) => csvCell(c.title)), ...rows.map((r) => columns.map((c) => csvCell(c.csv(r))))].map((r) => r.join(",")).join("\r\n") + "\r\n";
