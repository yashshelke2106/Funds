"""Check a finished bundle (site/data/v1) using only the bundle, schemas/ and the code. No raw data is needed, so CI can run
it on the committed files:  python -m src.publish.verify [folder] [--allow-unchecked]

Exit code 0 and one line when everything holds, 1 and one line per problem otherwise. It checks the JSON schemas, every
hash, that the files agree with each other, that the arithmetic can be redone from the published holdings, that the release
dates are consistent, that nothing licensed is in the files, that all nine release checks passed, and that the calculation
code is still the code that made the files.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

from src.codehash import code_sha256

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "site" / "data" / "v1"
SCHEMAS = ROOT / "schemas"
EPS = 1e-6                           # every published float is rounded to 6 decimals
# Written here a second time on purpose: the bundle may not decide by itself what it is measured against.
CUT_OFF = 0.40                       # D-057
CHECKS = [f"G{i}" for i in range(1, 10)]
MIN_MONTHS = 9                       # a published fund has at least this many measured months, the last at most one month old
# Index levels, index returns and daily series are licensed or can rebuild licensed data. The schemas already refuse unknown
# keys; this second list keeps working if somebody loosens a schema.
FORBIDDEN_KEY = re.compile(r"(^|_)(tri|navs?|levels?|daily|prices?|close|series|(index|bench|benchmark)_returns?)(_|$)")
LOCAL_PATH = re.compile(r"(/home/|/Users/|/tmp/|/root/|\b[A-Za-z]:\\)")
FULL_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
SUMMARY_FIELDS = ("month", "active_share", "active_share_mean", "active_share_min", "active_share_max", "months",
                  "out_of_index_weight", "net_assets_crore", "stocks_in_file")


def summary(d: dict) -> dict:
    """The funds.json row of a detail document. The builder writes it and the verifier recomputes it, so a list and a fund
    page cannot disagree."""
    p, fee, ret = d["portfolio"], d["fees"], d["returns"]
    regular = ret["regular"] if ret else {}
    return dict(slug=d["slug"], name=d["name"], former_names=d["former_names"], amc=d["amc"], category=d["category"],
                benchmark_id=d["benchmark_id"], label=d["label"], portfolio={k: p[k] for k in SUMMARY_FIELDS} if p else None,
                fees=dict(gap_regular=fee["regular"]["gap"], gap_direct=fee["direct"]["gap"]) if fee else None,
                returns=dict(excess_12m_regular=regular["12m"]["excess"], excess_24m_regular=regular["24m"]["excess"],
                             excess_24m_direct=ret["direct"]["24m"]["excess"],
                             distinguishable_24m_regular=regular["24m"]["distinguishable"]) if ret else None)


# ---- files -------------------------------------------------------------------------------------
def _read(folder: Path, problems: list[str]) -> tuple[dict, dict[str, dict]]:
    """(manifest, path -> parsed file) for files that exist, match their hash and parse."""
    try:
        man = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        listed = {f["path"]: f for f in man["files"]}
    except (OSError, ValueError, KeyError, TypeError) as e:
        problems.append(f"manifest.json: cannot be read ({type(e).__name__}: {e}). Rebuild with `python -m src.publish.build`")
        return {}, {}
    present = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()} - {"manifest.json"}
    problems += [f"{p}: listed in the manifest but missing" for p in sorted(set(listed) - present)]
    problems += [f"{p}: in the folder but not in the manifest" for p in sorted(present - set(listed))]
    docs = {}
    for path in sorted(set(listed) & present):
        raw = (folder / path).read_bytes()
        if hashlib.sha256(raw).hexdigest() != listed[path]["sha256"] or len(raw) != listed[path]["bytes"]:
            problems.append(f"{path}: content does not match the manifest hash")
        try:
            docs[path] = json.loads(raw)
        except ValueError as e:
            problems.append(f"{path}: not valid JSON ({e})")
    for need in ("meta.json", "funds.json"):
        if need not in docs and not any(p.startswith(need) for p in problems):
            problems.append(f"{need}: missing")
    return man, docs


def _schema_problems(man: dict, docs: dict[str, dict], schemas: Path) -> list[str]:
    from jsonschema import Draft202012Validator
    kind = lambda p: "fund" if p.startswith("funds/") else p.removesuffix(".json")
    checkers = {k: Draft202012Validator(json.loads((schemas / f"{k}.schema.json").read_text(encoding="utf-8")),
                                        format_checker=Draft202012Validator.FORMAT_CHECKER)
                for k in ("meta", "funds", "fund", "manifest")}
    out = []
    for path, doc in {"manifest.json": man, **docs}.items():
        for e in sorted(checkers[kind(path)].iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))[:5]:
            out.append(f"{path}: {'/'.join(map(str, e.absolute_path)) or 'top level'}: {e.message[:200]}")
    return out


def _walk(node, path: str = ""):
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{path}/{i}")


def forbidden(name: str, doc) -> list[str]:
    """Licensed values, anything shaped like a time series of values, and paths from the build machine."""
    out = []
    for path, node in _walk(doc):
        if isinstance(node, dict):
            out += [f"{name}: {path}/{k}: this key is not allowed in published files" for k in node if FORBIDDEN_KEY.search(k)]
        elif isinstance(node, list) and len(node) > 12:
            day = lambda x: isinstance(x, str) and FULL_DATE.match(x)
            dated = [v for v in node if day(v) or (isinstance(v, dict) and any(day(x) for x in v.values()))]
            if len(dated) > 12 or all(isinstance(v, (int, float)) for v in node):
                out.append(f"{name}: {path}: a series of {len(node)} values is not allowed in published files")
        elif isinstance(node, str) and LOCAL_PATH.search(node):
            out.append(f"{name}: {path}: contains a path from the build machine")
    return out


# ---- meaning -----------------------------------------------------------------------------------
def _month_after(month: str) -> str:
    y, m = map(int, month.split("-"))
    return f"{y + m // 12}-{m % 12 + 1:02d}"


def _month_before(month: str) -> str:
    y, m = map(int, month.split("-"))
    return f"{y - (m == 1)}-{(m - 2) % 12 + 1:02d}"


def release_problems(meta: dict, man: dict, allow_unchecked: bool) -> list[str]:
    out, rel = [], meta["release"]
    y, m = map(int, rel.split("-"))
    if meta["as_of"] != date(y, m, calendar.monthrange(y, m)[1]).isoformat():
        out.append(f"meta.json: as_of {meta['as_of']} is not the last day of release {rel}")
    nxt = meta["next_release"]
    if nxt["month"] != _month_after(rel) or nxt["due"] != f"{_month_after(nxt['month'])}-12":
        out.append(f"meta.json: next_release {nxt} should be the month after {rel}, due on the 12th of the month after that")
    if meta["windows"]["holdings"]["last"] != rel or meta["windows"]["returns"]["end"] != meta["as_of"]:
        out.append("meta.json: the holdings and returns windows do not end at the release month")
    if meta["label"]["cut_off"] != CUT_OFF:
        out.append(f"meta.json: the label cut-off is {meta['label']['cut_off']}, not {CUT_OFF} (D-057)")
    if man["code_sha256"] != code_sha256():
        out.append("manifest.json: the calculation code has changed since these files were made. "
                   "Run the full build, then publish")
    checks = meta["checks"]
    if any(c["status"] == "fail" for c in checks["checks"]) or checks["status"] == "fail":
        out.append("meta.json: a release check failed: "
                   + ", ".join(c["label"] for c in checks["checks"] if c["status"] == "fail"))
    if not allow_unchecked:
        if checks["status"] == "not_run" or not checks["checks"]:
            out.append("meta.json: the release checks were not run. Publish with `python run_pipeline.py publish`")
        elif [c["id"] for c in checks["checks"]] != CHECKS:
            out.append(f"meta.json: the release checks listed are {[c['id'] for c in checks['checks']]}, not G1 to G9")
        if man.get("inputs") is None:
            out.append("manifest.json: the hash of the raw inputs is missing. Publish with `python run_pipeline.py publish`")
    return out


def fund_problems(d: dict, cut_off: float, constituents: dict[str, int]) -> list[str]:
    """Redo one fund's arithmetic from what is published about it."""
    out, h, p = [], d["holdings"], d["portfolio"]
    near = lambda a, b, tol=2 * EPS: a is not None and b is not None and abs(a - b) <= tol
    if (d["label"] is not None) != (p is not None and d["category"] == "Large Cap"):
        out.append("the label belongs to large-cap funds with a portfolio, and to all of them")
    if p is None:
        if h or d["monthly"] or d["difference"] or d["provenance"] or not d["fees"]:
            out.append("a fund without a portfolio must have fees and returns and no holdings")
    else:
        tol = EPS * (len(h) + 2)
        same = sum(min(s["w_fund"], s["w_index"]) for s in h)
        if not near(sum(s["w_fund"] for s in h), 1, tol):
            out.append(f"holdings add up to {sum(s['w_fund'] for s in h):.6f}, not 1")
        if not near(same, p["overlap"], tol) or not near(1 - p["overlap"], p["active_share"], tol):
            out.append(f"active share {p['active_share']} is not 1 minus the overlap {same:.6f} of the published holdings")
        if not near(sum(s["w_fund"] for s in h if s["w_index"] == 0), p["out_of_index_weight"], tol):
            out.append("out_of_index_weight does not match the holdings outside the index")
        if len(h) != p["positions"]:
            out.append(f"{len(h)} holdings listed, positions says {p['positions']}")
        ok = [m for m in d["monthly"] if m["status"] == "ok"]
        vals = [m["active_share"] for m in ok]
        if None in vals or any(m["active_share"] is not None or not m["reason"] for m in d["monthly"] if m["status"] != "ok"):
            out.append("a measured month needs a value, and any other month a reason and no value")
        elif not ok or ok[-1]["month"] != p["month"] or not near(vals[-1], p["active_share"]) or len(ok) != p["months"] \
                or not near(sum(vals) / len(vals), p["active_share_mean"]) or not near(min(vals), p["active_share_min"]) \
                or not near(max(vals), p["active_share_max"]):
            out.append("latest, mean, minimum, maximum or month count does not match the monthly values")
        months = [m["month"] for m in d["monthly"]]
        if months != sorted(set(months)):
            out.append("months are repeated or out of order")
        if d["label"] and abs(p["active_share_mean"] - cut_off) > EPS \
                and d["label"] != ("index_like" if p["active_share_mean"] < cut_off else "more_active"):
            out.append(f"label {d['label']} does not follow from a mean active share of {p['active_share_mean']}")
        if d["provenance"] is None or d["provenance"]["month"] != p["month"]:
            out.append("provenance is missing or names another month")
        out += _difference_problems(d, constituents, tol)
    out += _money_problems(d, near)
    return [f"funds/{d['slug']}.json: {x}" for x in out]


def _difference_problems(d: dict, constituents: dict[str, int], tol: float) -> list[str]:
    out, diff, h = [], d["difference"], d["holdings"]
    if diff is None:
        return ["difference is missing"]
    held = {(s["isin"], s["name"]): s for s in h}
    if any(held.get((s["isin"], s["name"])) != s for s in diff["overweight"] + diff["underweight"]):
        out.append("a stock in the difference lists does not match the holdings")
    if any((s["isin"], s["name"]) in held or s["w_fund"] != 0 for s in diff["not_held"]):
        out.append("a stock listed as not held is in the holdings")
    t, a = diff["totals"], d["portfolio"]["active_share"]
    if abs(t["more_of_index_stocks"] + t["outside_index"] - a) > tol or abs(t["less_of_held_stocks"] + t["not_held"] - a) > tol:
        out.append("the parts of the difference do not add up to active share")
    shown, size = sum(s["w_index"] > 0 for s in h) + len(diff["not_held"]), constituents.get(d["benchmark_id"])
    if size is None or shown >= size:
        out.append(f"index weights of {shown} stocks are published for an index of {size}; the full list may not be")
    return out


def _money_problems(d: dict, near) -> list[str]:
    out = []
    for plan in ("regular", "direct"):
        if d["fees"]:
            f = d["fees"][plan]
            if not near(f["ter"] - f["comparator_ter"], f["gap"]) or abs(f["gap"] * f["days"] / 365 * 1e5 - f["rs_per_lakh"]) > 1:
                out.append(f"{plan} plan fees: the gap, the two expense ratios and the rupee figure do not agree")
        if d["returns"]:
            r = d["returns"][plan]
            for w in ("12m", "24m", "long"):
                x = r[w]
                if x is None:
                    continue
                if w != "long" and (x["fund_return"] is not None or x["comparator_return"] is not None):
                    out.append(f"{plan} plan {w}: returns against the index may show only the difference, not both sides")
                if x["status"] == "ok" and (x["excess"] is None or (x["q"] is None) != (x["distinguishable"] is None)):
                    out.append(f"{plan} plan {w}: excess return or test result is incomplete")
                if x["q"] is not None and abs(x["q"] - 0.05) > EPS and x["distinguishable"] != (x["q"] < 0.05):
                    out.append(f"{plan} plan {w}: 'distinguishable' does not follow from q = {x['q']}")
                if x["fund_return"] is not None and not near(x["fund_return"] - x["comparator_return"], x["excess"]):
                    out.append(f"{plan} plan {w}: excess is not the difference of the two returns")
            if r["rolling_12m"]["behind"] > r["rolling_12m"]["windows"]:
                out.append(f"{plan} plan: more windows behind than there are windows")
    return out


def _median(v: list[float]) -> float | None:
    s, n = sorted(v), len(v)
    return None if not n else s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def cross_problems(meta: dict, funds: dict, details: dict[str, dict]) -> list[str]:
    """funds.json against the detail files, and meta.json against both."""
    out, rows = [], funds["funds"]
    slugs = [r["slug"] for r in rows]
    if len(set(slugs)) != len(slugs) or set(slugs) != set(details):
        out.append(f"funds.json: slugs and detail files differ: {sorted(set(slugs) ^ set(details))[:5] or 'repeated slug'}")
    for r in rows:
        d = details.get(r["slug"])
        if d is not None and summary(d) != r:
            keys = [k for k, v in summary(d).items() if r[k] != v]
            out.append(f"funds.json: {r['slug']} differs from its detail file in {', '.join(keys)}")
    out += [f"funds/{s}.json: holds the fund {d['slug']}" for s, d in details.items() if d["slug"] != s]
    c, n = meta["counts"], lambda k: sum(r[k] is not None for r in rows)
    expect = dict(funds=len(rows), with_portfolio=n("portfolio"), with_fees_and_returns=n("fees"),
                  fund_houses=len({r["amc"] for r in rows}),
                  fund_months_used=sum(r["portfolio"]["months"] for r in rows if r["portfolio"]),
                  fund_months_excluded=sum(len(x["months"]) for x in meta["exclusions"]["fund_months"]))
    out += [f"meta.json: counts/{k} is {c[k]}, the files hold {v}" for k, v in expect.items() if c[k] != v]
    by_cat = {x["category"]: x for x in meta["categories"]}
    if set(by_cat) != {r["category"] for r in rows}:
        out.append("meta.json: the category table does not cover the categories in funds.json")
    for cat, x in by_cat.items():
        g = [r for r in rows if r["category"] == cat]
        p = [r["portfolio"] for r in g if r["portfolio"]]
        if (x["funds"], x["funds_without_portfolio"]) != (len(p), len(g) - len(p)):
            out.append(f"meta.json: {cat} fund counts do not match funds.json")
        for basis, key in (("active_share_latest", "active_share"), ("active_share_mean", "active_share_mean")):
            v = [q[key] for q in p]
            want = (min(v, default=None), _median(v), max(v, default=None))
            if any((a is None) != (b is None) or (a is not None and abs(a - b) > 2 * EPS)
                   for a, b in zip(want, (x[basis]["min"], x[basis]["median"], x[basis]["max"]))):
                out.append(f"meta.json: {cat} {basis} does not match funds.json")
    h, labels = meta["headline"], [r["label"] for r in rows if r["label"]]
    if (h["index_like"], h["more_active"], h["funds"]) != (labels.count("index_like"), labels.count("more_active"), len(labels)):
        out.append("meta.json: the headline label counts do not match funds.json")
    if any(r["slug"] and r["slug"] not in details for r in meta["exclusions"]["fund_months"]):
        out.append("meta.json: an excluded month links to a fund that is not published")
    return out


def check(folder: Path = BUNDLE, allow_unchecked: bool = False, schemas: Path = SCHEMAS) -> list[str]:
    """Every problem found in the bundle, as readable lines. An empty list means it can be published."""
    problems: list[str] = []
    man, docs = _read(Path(folder), problems)
    if "meta.json" not in docs or "funds.json" not in docs:
        return problems
    problems += [x for name, doc in {"manifest.json": man, **docs}.items() for x in forbidden(name, doc)]
    shape = _schema_problems(man, docs, schemas)
    if shape:
        return problems + shape            # the checks below rely on the shapes the schemas guarantee
    meta, funds = docs["meta.json"], docs["funds.json"]
    details = {p[len("funds/"):-len(".json")]: d for p, d in docs.items() if p.startswith("funds/")}
    problems += [f"{p}: release {d['release']}, but the bundle is {meta['release']}"
                 for p, d in {"manifest.json": man, **docs}.items() if d["release"] != meta["release"]]
    problems += release_problems(meta, man, allow_unchecked)
    size = {b["benchmark_id"]: b["constituents"] for b in meta["benchmarks"]}
    earliest = _month_before(meta["release"])
    for d in details.values():
        problems += fund_problems(d, meta["label"]["cut_off"], size)
        p = d["portfolio"]
        if p and (p["month"] < earliest or p["months"] < MIN_MONTHS):
            problems.append(f"funds/{d['slug']}.json: {p['months']} months up to {p['month']} are too few or too old for "
                            f"release {meta['release']}")
    return problems + cross_problems(meta, funds, details)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check the website's data files without the raw data.")
    ap.add_argument("folder", nargs="?", type=Path, default=BUNDLE)
    ap.add_argument("--allow-unchecked", action="store_true", help="accept a preview built without the release checks")
    a = ap.parse_args(argv)
    problems = check(a.folder, a.allow_unchecked)
    if problems:
        print(f"{a.folder}: {len(problems)} problem(s)")
        print("\n".join(f"  - {p}" for p in problems))
        return 1
    meta = json.loads((a.folder / "meta.json").read_text(encoding="utf-8"))
    print(f"{a.folder}: OK. Release {meta['release']}, {meta['counts']['funds']} funds, checks: {meta['checks']['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
