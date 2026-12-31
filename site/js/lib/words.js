// Sentences built from the data. Every sentence on the site that contains a result comes from here, so it can be tested.
import { fixed, list, month, monthName, points, pointsText, rupees, samePct, plural } from "./format.js";
import { likelyRange, yearlyCost } from "./calc.js";

const YEARS = { 1: "one year", 2: "two years", 3: "three years", 4: "four years", 5: "five years" };
export const yearsText = (y) => YEARS[y] || `${fixed(y, 1)} years`;

export const PLAN = { regular: "regular plan", direct: "direct plan" };
export const LABEL = { index_like: "Index-like", more_active: "More active" };

// The large-cap funds only: they are the ones with a label, fees and returns. Levels in different categories do not compare,
// and only some funds of a category are here, so the sentence names the group it counts.
export function homeFindings(meta, funds) {
  const h = meta.headline;
  const results = funds.filter((f) => f.label === "index_like").map((f) => f.returns?.distinguishable_24m_regular ?? null);
  const sure = results.filter(Boolean).length;
  const luck = results.includes(null) ? "" : `, and over two years ${sure || "none"} of them beat or trailed the index by more than luck could explain`;
  return [`${h.index_like} of the ${h.funds} large-cap funds with portfolios here are more than ${samePct(meta.label.cut_off)} the same as the ${indexOf(meta, meta.label.category)}, averaged over the year.`,
    `Those ${h.index_like} cost ${points(h.index_like_fee_gap_min)} to ${points(h.index_like_fee_gap_max)} percentage points a year more than an index fund (regular plans)${luck}.`];
}

const indexOf = (meta, category) => {
  const id = meta.categories.find((c) => c.category === category).benchmark_id;
  return meta.benchmarks.find((b) => b.benchmark_id === id).label;
};

const COUNT = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"];

// Shown on every page while a newer month is due: one short line there, the months by name on the status page. `what` is
// "portfolio" on the page of a fund whose latest file is older than the release.
export function staleNotice(release, overdue, what = "figures") {
  if (!overdue.length) return null;
  const n = overdue.length;
  const names = overdue.map((m, i) => (i === n - 1 || m.slice(0, 4) !== overdue[i + 1].slice(0, 4) ? month(m) : monthName(m)));
  const which = n > 4 ? `The ${n} months from ${month(overdue[0])} to ${month(overdue.at(-1))}` : list(names);
  return { title: what === "figures" ? `These figures are for ${month(release)}.` : `This fund's portfolio is for ${month(release)}.`,
    short: `${COUNT[n] ?? n} newer ${n === 1 ? "month is" : "months are"} due but not here yet.`,
    text: `${which} ${n === 1 ? "is" : "are"} due but not here yet, so what a fund holds may have changed since.` };
}

export function costSentence(gap, amount, plan) {
  if (Math.abs(gap) < 0.00005) return `The same as an index fund, in the ${PLAN[plan]}.`;
  const cost = rupees(Math.abs(yearlyCost(amount, gap)));
  return gap > 0
    ? `${pointsText(gap)} a year more than an index fund. On ${rupees(amount)} that is ${cost} a year.`
    : `${pointsText(gap)} a year less than an index fund. On ${rupees(amount)} that is ${cost} a year less.`;
}

const side = (x) => (Math.abs(x) < 0.00005 ? "level with" : x > 0 ? "ahead of" : "behind");
const gapText = (x) => (Math.abs(x) < 0.00005 ? "" : `${points(Math.abs(x))} points a year `);
const against = (w) => (/index fund/i.test(w.comparator) ? "an index fund" : "the index");

// The answer to "has the difference paid off?": the two-year result, the longer one when there is one, and how sure we can be.
export function payoffSentence(returns) {
  const [two, long] = [returns["24m"], returns.long];
  const have = [two, long].filter((w) => w && w.status === "ok");
  if (!have.length) return "This fund has not existed long enough to say.";
  const parts = have.map((w, i) => `${i ? "over" : "Over the"} ${yearsText(w.years)}${i ? "" : ` to ${month(w.end.slice(0, 7))}`} it finished ${gapText(w.excess)}${side(w.excess)} ${against(w)}`);
  return `${parts.join("; ")}. ${sureness(have)}`;
}

export function sureness(windows) {
  const known = windows.filter((w) => w.distinguishable !== null);
  if (!known.length) return "How sure we can be has not been tested in this release.";
  const real = known.filter((w) => w.distinguishable);
  const one = known.length === 1;
  if (!real.length) return one ? "That gap is too small to tell apart from luck." : "Neither gap is large enough to tell apart from luck.";
  if (real.length === known.length) return one ? "Luck alone is unlikely to explain it." : "Luck alone is unlikely to explain either.";
  return `Only the ${yearsText(real[0].years).replace(/ years?$/, "-year")} gap is larger than luck alone is likely to give.`;
}

export function windowVerdict(w) {
  if (w.status !== "ok") return null;
  const gap = Math.abs(w.excess) < 0.00005 ? "Level with it" : `${points(Math.abs(w.excess))} points a year ${w.excess > 0 ? "ahead" : "behind"}`;
  if (w.distinguishable === null) return { gap, sure: "Not tested in this release" };
  const range = likelyRange(w);
  const misses = range && (range[0] > 0 || range[1] < 0);
  return { gap, sure: w.distinguishable ? "More than luck is likely to explain" : misses && w.tests ? `Could be luck: with ${w.tests} funds tested, some lines miss “level” by chance` : "Could be luck" };
}

export function labelReason(label, p, meta) {
  const cut = samePct(meta.label.cut_off);
  return `on average over ${plural(p.months, "month")} it was ${samePct(p.active_share_mean)} the same. `
    + `Large-cap funds that average ${label === "index_like" ? `more than ${cut}` : `${cut} or less`} get this label.`;
}
