"""Display names and URL slugs for the published bundle. Cosmetic only: nothing is matched on these strings.

Fund houses print the same company as "HDFC BANK LTD", "HDFC Bank Limited" and "HDFC Bank Ltd ! ~~". The site shows
one name per ISIN: footnote marks and "Ltd"/"Limited" removed, and the spelling most portfolios use. The ISIN is
published beside every name, so a reader can always check which company is meant.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping

from src.ingest.universe import slugify

COMPARE_SEPARATOR = "-vs-"          # "#compare-<slug>-vs-<slug>": a slug may never contain it
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_MARKS = re.compile(r"[\^~!@#*$]+")
_COMPANY_SUFFIX = re.compile(r"[\s,]+(?:limited|ltd|lt)\.?$", re.I)
# Words that stay in capitals when a name exists only in capitals. Words without a vowel (NTPC, HFCL) need no entry.
_ACRONYMS = {"ABB", "ACC", "AIA", "AU", "BASF", "BEML", "BSE", "CESC", "CE", "DCM", "EID", "EIH", "EPL", "GAIL", "HEG", "ICRA",
             "ICICI", "IDBI", "IDFC", "IFCI", "IIFL", "INOX", "IRB", "IRCTC", "IREDA", "IRFC", "ITC", "ITI", "KEI", "LIC",
             "NIIT", "ONGC", "PNGS", "REC", "SAIL", "SBI", "TV", "UCO", "UPL", "UTI"}


class PublishNameError(ValueError):
    """A name that cannot be turned into a safe slug."""


def clean_company(raw: str) -> str:
    """'Reliance Industries Ltd ^ ~~' -> 'Reliance Industries'."""
    n = re.sub(r"^\s*EQ\s*-\s*", "", str(raw))
    n = re.sub(r"\s+", " ", _MARKS.sub(" ", n)).strip(" .,-")
    return _COMPANY_SUFFIX.sub("", n).strip(" .,-") or n


def title_case(name: str) -> str:
    """Capitals to title case, leaving acronyms alone: 'SJVN' stays, 'JINDAL STAINLESS' -> 'Jindal Stainless'."""
    def word(w: str) -> str:
        core = re.sub(r"[^A-Z]", "", w)
        if not core or core in _ACRONYMS or not re.search(r"[AEIOUY]", core) or "." in w.strip("."):
            return w
        if core in {"AND", "OF", "THE", "FOR"}:
            return w.lower()
        return w[0] + w[1:].lower() if w[0].isalpha() else w[:2] + w[2:].lower()
    out = " ".join(word(w) for w in name.split(" "))
    return out[:1].upper() + out[1:]


def company_names(rows: Iterable[tuple[str, str]]) -> dict[str, str]:
    """(security key, name as printed) pairs -> one display name per key. Mixed-case spellings beat all-capitals ones;
    then the most used; ties go to the shorter, then the alphabetical first, so the result never depends on row order."""
    seen: dict[str, Counter] = {}
    for key, raw in rows:
        seen.setdefault(key, Counter())[clean_company(raw)] += 1
    out = {}
    for key, names in seen.items():
        mixed = {n: c for n, c in names.items() if not n.isupper()}
        best = min((mixed or names).items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))[0]
        out[key] = best if mixed else title_case(best)
    return out


def fund_name(label: str) -> str:
    """'UTI - Flexi Cap Fund.' -> 'UTI Flexi Cap Fund'."""
    return re.sub(r"\s+", " ", re.sub(r"\s+-\s+", " ", str(label))).strip(" .")


def former_names(rows: Iterable[tuple[str, str]], now: str) -> list[str]:
    """(name in AMFI's expense-ratio files, last day it was used) pairs of one fund and its name today -> the names it had
    before, oldest first. Readers look for the name they bought. Spellings of one name count once, the latest wins."""
    key = lambda n: re.sub(r"(fund|scheme)$", "", re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)", "", n.lower())))
    last: dict[str, tuple[str, str]] = {}
    for name, day in rows:
        if key(name) != key(now):
            last[key(name)] = max(last.get(key(name), ("", "")), (str(day), fund_name(name)))
    return [name for _, name in sorted(last.values())]


def slug_for(key_or_name: str) -> str:
    """'uti_large_cap_fund' or 'UTI Large Cap Fund' -> 'uti-large-cap'. Raises if the result cannot be used in a hash."""
    s = re.sub(r"-fund$", "", slugify(str(key_or_name)).replace("_", "-"))
    if not _SLUG.fullmatch(s) or COMPARE_SEPARATOR in f"-{s}-":
        raise PublishNameError(f"{key_or_name!r} gives the slug {s!r}; slugs use a-z, 0-9 and single hyphens and never '-vs-'")
    return s


def unique_slugs(keys: Mapping[str, str]) -> dict[str, str]:
    """{fund id: key or name} -> {fund id: slug}; stops if two funds would share a page."""
    slugs = {f: slug_for(k) for f, k in keys.items()}
    twice = [s for s, n in Counter(slugs.values()).items() if n > 1]
    if twice:
        raise PublishNameError(f"two funds share the slug {twice[0]!r}: {sorted(f for f, s in slugs.items() if s == twice[0])}")
    return slugs
