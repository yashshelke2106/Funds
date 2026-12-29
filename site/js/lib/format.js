// Numbers and dates as a reader in India expects them. The data files hold fractions; everything is formatted here.
export const MINUS = "\u2212";
const NBSP = "\u00a0";
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

// Fixed decimals, a real minus sign, and never "−0.00".
export function fixed(x, d = 2) {
  const s = Math.abs(x).toFixed(d);
  return (x < 0 && Number(s) !== 0 ? MINUS : "") + s;
}

export function signed(x, d = 2) {
  const s = fixed(x, d);
  return s.startsWith(MINUS) || Number(s) === 0 ? s : "+" + s;
}

// The two parts of a fund as whole percentages that always add up to 100.
export function split(activeShare) {
  const same = Math.round((1 - activeShare) * 100);
  return { same, different: 100 - same };
}

export const samePct = (activeShare) => `${split(activeShare).same}%`;

export function pct(x, d = 0) {
  return `${fixed(x * 100, d)}%`;
}

// Portfolio weights: one decimal, and "under 0.1%" instead of a zero that is not one.
export function weight(x) {
  if (x > 0 && x < 0.0005) return "under 0.1%";
  if (x < 0 && x > -0.0005) return `${MINUS}0.1% or less`;
  return pct(x, 1);
}

// A difference between two percentages: "1.16 percentage points".
export const points = (x, d = 2) => fixed(x * 100, d);
export const pointsText = (x, d = 2) => `${points(Math.abs(x), d)} percentage points`;

function grouped(x, d = 0) {
  return new Intl.NumberFormat("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }).format(Math.abs(x));
}

export const number = (x) => (x < 0 ? MINUS : "") + grouped(x);
export const rupees = (x) => (x < 0 && Math.round(x) !== 0 ? MINUS : "") + "₹" + grouped(x);

// Fund sizes arrive in crore: ₹12,189 crore, ₹1.26 lakh crore.
export function crore(x) {
  return x >= 100000 ? `₹${grouped(x / 100000, 2)}${NBSP}lakh${NBSP}crore` : `₹${grouped(x)}${NBSP}crore`;
}

export function month(ym) {
  const [y, m] = ym.split("-");
  return `${MONTHS[m - 1]}${NBSP}${y}`;
}

export function monthShort(ym) {
  const [y, m] = ym.split("-");
  return `${MONTHS[m - 1].slice(0, 3)}${NBSP}${y}`;
}

export const monthName = (ym) => MONTHS[ym.split("-")[1] - 1];

export function day(iso) {
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${Number(d)}${NBSP}${MONTHS[m - 1]}${NBSP}${y}`;
}

// "NAV history starts on 2024-08-23" -> "... on 23 August 2024". For reasons and details written by the pipeline.
export const prettyDates = (text) => text.replace(/\b20\d\d-\d\d-\d\d\b/g, day);
export const prettyMonths = (text) => prettyDates(text).replace(/\b20\d\d-(0[1-9]|1[0-2])\b/g, month);

export function list(items) {
  return items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}

export const plural = (n, one, many = `${one}s`) => `${number(n)} ${n === 1 ? one : many}`;
export const house = (amc) => amc.replace(/ Mutual Fund$/, "");
export const shortName = (name) => name.replace(/ Fund$/, "");
export const lowerCategory = (c) => (c === "ELSS" ? "ELSS (tax saver)" : c.toLowerCase());
