"""The bundle verifier: a good bundle passes and every kind of damage is reported. The bundle is built from the excerpts of
real outputs in tests/fixtures/publish; the damage is made here, on copies in a temporary folder."""
import json
import shutil

import pytest

from src.publish import build, verify
from tests.test_publish_build import STAMP, inp  # noqa: F401  (fixture)

GATES = dict(status="pass", gates=[dict(id=f"G{i}", label="Funds covered", status="pass", detail="2 of 2", value=2, limit=2)
                                   for i in range(1, 10)])
INPUTS = dict(n_files=3, combined_sha256="0" * 64)
UTI, SBI, HSBC = "funds/uti-large-cap.json", "funds/sbi-midcap.json", "funds/hsbc-large-cap.json"


def save(folder, docs, manifest=True):
    files = {p: d if isinstance(d, str) else build.dumps(d) for p, d in docs.items()}
    for p, t in files.items():
        (folder / p).parent.mkdir(parents=True, exist_ok=True)
        (folder / p).write_text(t, encoding="utf-8", newline="\n")          # the hashes are of these bytes, on Windows too
    if manifest:
        (folder / "manifest.json").write_text(build.manifest(files, INPUTS), encoding="utf-8", newline="\n")


@pytest.fixture()
def docs(inp):  # noqa: F811
    d = {p: json.loads(t) for p, t in build.bundle(inp | dict(gates=GATES), STAMP).items()}
    d["meta.json"]["headline"].update(funds=1, index_like=1, more_active=0)      # the memo counts 17 funds, the excerpt holds 1
    return d


def test_good_bundle_passes_strictly(docs, tmp_path):
    save(tmp_path, docs)
    assert verify.check(tmp_path) == []
    assert verify.main([str(tmp_path)]) == 0


def damage(name, change):
    return pytest.param(change, name, id=name)


def set_in(path, *keys_value):
    *keys, last, value = keys_value

    def go(d):
        node = d[path]
        for k in keys:
            node = node[k]
        node[last] = value(node[last]) if callable(value) else value
    return go


@pytest.mark.parametrize("change, message", [
    damage("release 2026-07, but the bundle is", set_in(UTI, "release", "2026-07")),
    damage("is not the last day of release", set_in("meta.json", "as_of", "2026-08-30")),
    damage("due on the 12th", set_in("meta.json", "next_release", "due", "2026-10-11")),
    damage("a release check failed: Funds covered", set_in("meta.json", "checks", "checks", 0, "status", "fail")),
    damage("the release checks were not run", set_in("meta.json", "checks", dict(status="not_run", checks=[]))),
    damage("is not 1 minus the overlap", set_in(UTI, "portfolio", "active_share", lambda v: round(v + 0.01, 6))),
    damage("holdings add up to", set_in(UTI, "holdings", 0, "w_fund", lambda v: v + 0.02)),
    damage("holdings listed, positions says", set_in(UTI, "portfolio", "positions", 65)),
    damage("does not match the monthly values", set_in(UTI, "portfolio", "active_share_mean", 0.35)),
    damage("a measured month needs a value", set_in(SBI, "monthly", 11, "reason", None)),
    damage("months are repeated or out of order", set_in(SBI, "monthly", 1, "month", "2025-09")),
    damage("does not follow from a mean active share", set_in(UTI, "label", "more_active")),
    damage("the label belongs to large-cap funds", set_in(SBI, "label", "index_like")),
    damage("provenance is missing", set_in(UTI, "provenance", None)),
    damage("listed as not held is in the holdings", lambda d: d[UTI]["difference"]["not_held"].__setitem__(
        0, dict(d[UTI]["holdings"][0]))),
    damage("does not match the holdings", set_in(UTI, "difference", "overweight", 0, "w_fund", 0.5)),
    damage("do not add up to active share", set_in(UTI, "difference", "totals", "not_held", 0.4)),
    damage("the full list may not be", set_in("meta.json", "benchmarks", 0, "constituents", 50)),
    damage("the rupee figure do not agree", set_in(UTI, "fees", "regular", "gap", 0.02)),
    damage("may show only the difference", set_in(UTI, "returns", "regular", "24m", "comparator_return", -0.009)),
    damage("excess return or test result is incomplete", set_in(UTI, "returns", "regular", "24m", "q", 0.5)),
    damage("does not follow from q", lambda d: d[UTI]["returns"]["regular"]["24m"].update(q=0.5, distinguishable=True)),
    damage("a fund without a portfolio must have", set_in(HSBC, "fees", None)),
    damage("differs from its detail file in name", set_in(UTI, "name", "Renamed Fund")),
    damage("slugs and detail files differ", lambda d: d["funds.json"]["funds"].pop()),
    damage("counts/funds is 99", set_in("meta.json", "counts", "funds", 99)),
    damage("Large Cap fund counts do not match", set_in("meta.json", "categories", 0, "funds_without_portfolio", 5)),
    damage("active_share_mean does not match funds.json",
           set_in("meta.json", "categories", 0, "active_share_mean", "median", 0.2)),
    damage("headline label counts", set_in("meta.json", "headline", "index_like", 2)),
    damage("the label cut-off is 0.33, not 0.4", set_in("meta.json", "label", "cut_off", 0.33)),
    damage("the release checks listed are ['G1'], not G1 to G9", set_in("meta.json", "checks", "checks", lambda c: c[:1])),
    damage("too few or too old", set_in(SBI, "portfolio", "month", "2026-02")),
    damage("counts/fund_months_used is 24", set_in("meta.json", "counts", "fund_months_used", 24)),
    damage("path from the build machine", set_in(UTI, "provenance", "file", "/home/me/raw/uti.xlsx")),
])
def test_damage_is_reported(docs, tmp_path, change, message):
    change(docs)
    save(tmp_path, docs)
    problems = verify.check(tmp_path)
    assert any(message in p for p in problems), problems
    assert verify.main([str(tmp_path)]) == 1


def test_data_made_by_older_code_is_refused(docs, tmp_path, monkeypatch):
    save(tmp_path, docs)
    monkeypatch.setattr(verify, "code_sha256", lambda: "f" * 64)                 # as after an edit in src/metrics
    assert verify.check(tmp_path) == ["manifest.json: the calculation code has changed since these files were made. "
                                      "Run the full build, then publish"]


@pytest.mark.parametrize("path, key, value", [
    (UTI, "tri_level", 35005.47), (UTI, "daily", [1, 2]), (UTI, "nav", 10.2), ("meta.json", "index_return", 0.1),
    (UTI, "benchmark_return_ann", -0.009),
])
def test_licensed_keys_are_refused_by_two_separate_checks(docs, tmp_path, path, key, value):
    docs[path][key] = value
    save(tmp_path, docs)
    problems = verify.check(tmp_path)
    assert any("not allowed in published files" in p for p in problems)          # the key list
    assert any("Additional properties are not allowed" in p for p in problems)   # the schema


def test_time_series_are_refused():
    daily = [dict(day=f"2026-08-{i:02d}", x=0.1) for i in range(1, 29)]
    assert "a series of 28 values" in verify.forbidden("f", {"rows": daily})[0]
    assert "a series of 40 values" in verify.forbidden("f", {"rows": list(range(40))})[0]
    assert verify.forbidden("f", {"rows": daily[:12]}) == []


def test_files_must_match_the_manifest(docs, tmp_path):
    save(tmp_path, docs)
    good = tmp_path / "good"
    shutil.copytree(tmp_path, tmp_path.parent / "good_copy", dirs_exist_ok=True)
    good = tmp_path.parent / "good_copy"
    (good / UTI).write_text((good / UTI).read_text().replace("UTI Large", "UTI Largo"))
    assert any("does not match the manifest hash" in p for p in verify.check(good))
    (good / SBI).unlink()
    (good / "funds" / "extra.json").write_text("{}")
    problems = verify.check(good)
    assert any("listed in the manifest but missing" in p for p in problems) and any("not in the manifest" in p for p in problems)
    (good / HSBC).write_text("{broken")
    assert any("not valid JSON" in p for p in verify.check(good))
    (good / "manifest.json").unlink()
    assert "cannot be read" in verify.check(good)[0] and verify.main([str(good)]) == 1


def test_wrong_types_are_reported_by_the_schema(docs, tmp_path):
    docs[UTI]["portfolio"]["active_share"] = "34%"
    docs[UTI]["slug"] = "a-vs-b"
    save(tmp_path, docs)
    problems = "\n".join(verify.check(tmp_path))
    assert "portfolio" in problems and "slug" in problems
