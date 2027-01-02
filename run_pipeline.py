"""One command to rebuild everything:  python run_pipeline.py

Steps run in order; pass step names to run a subset, e.g.
  python run_pipeline.py universe nav
  python run_pipeline.py --offline          # reuse cached raw files, no network
The `report` step rewrites README.md and reports/memo.md from reports/templates/ (D-059).

A release is one study month, releases/<YYYY-MM>.toml (default: the newest). The monthly routine:
  python run_pipeline.py --release 2026-11 refresh     # fetch, file the inbox, say what is missing, build, check
  python run_pipeline.py status                        # what is on disk and the next action for each gap
  python run_pipeline.py inbox --dry-run               # what would happen to the files in data/inbox/
  python run_pipeline.py gates publish                 # after a build: check it, then write the site data
"""
from __future__ import annotations

import argparse
import importlib
import os
import subprocess
import sys
from pathlib import Path

from src.ops.steps import AFTER_BUILD, COMMANDS
from src.ops.steps import BUILD_STEPS as STEPS

TESTS_RELEASE = "2026-08"                       # the release the test expectations were written for


class StepError(RuntimeError):
    """A step cannot run, and the message says why. Printed without a traceback."""


def load(module: str, step: str):
    """Import a step's module when the step runs, so one missing part does not break the others."""
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as e:
        if module == e.name or module.startswith(f"{e.name}."):
            raise StepError(f"step '{step}' needs {module.replace('.', '/')}.py, which is not in this checkout") from e
        raise StepError(f"step '{step}' needs the Python package '{e.name}': pip install -r requirements.txt") from e


def exit_code(result) -> int:
    """Steps return 0/1 or something else (paths, tables); only a whole number is an exit code."""
    return result if isinstance(result, int) and not isinstance(result, bool) else 0


def step_universe(offline: bool) -> int:
    from src import config
    from src.ingest import amfi, universe
    navall = amfi.navall_snapshot()
    hist = config.RAW_AMFI / f"NAVHistory_{config.SURVIVORSHIP_SNAPSHOT_DATE.isoformat()}.txt"
    if offline:
        if not hist.exists():
            raise FileNotFoundError(f"{hist} missing; run once without --offline")
    else:
        from src.ops import refresh
        fresh, _ = refresh.archive_navall()     # kept for the record; the build uses the pinned snapshot (D-047)
        if not hist.exists():
            hist = amfi.download_history_snapshot(config.SURVIVORSHIP_SNAPSHOT_DATE)
        if fresh != navall:
            print(f"downloaded {fresh.name}; build still uses pinned {navall.name} (D-047)")
    universe.run(navall, hist)
    return 0


def step_nav(offline: bool) -> int:
    from src.ingest import nav
    nav.run(offline=offline)  # refetches only schemes whose cached history ends before the release needs it
    return 0


def step_benchmark(offline: bool) -> int:
    from src.ingest import benchmark
    benchmark.run()
    return 0


def step_portfolios(offline: bool) -> int:
    from src.ingest import portfolios
    from src.ops import filed
    portfolios.run()
    filed.remember_build()      # so status, inbox and gates need not read the same files again
    return 0


def step_ter(offline: bool) -> int:
    from src.ingest import ter, ter_api
    if not offline:
        rc = ter_api.fetch_window()  # resumable; with every page cached it makes no network calls
        if rc:
            return rc
    ter.run()
    return 0


def step_quality(offline: bool) -> int:
    from src import config
    from src.quality import holdings_checks, nav_checks, nav_crosscheck
    rc = nav_checks.run()
    rc = max(rc, nav_crosscheck.run())
    if (config.INTERIM / "holdings.parquet").exists():
        rc = max(rc, holdings_checks.run())
    return rc


def step_warehouse(offline: bool) -> int:
    from src.warehouse import build
    try:
        build.run()
    except build.WarehouseTestError as e:
        print(e)
        return 1
    return 0


def step_metrics(offline: bool) -> int:
    import pandas as pd
    from src.metrics import compute
    res = compute.run()
    s = res["fund_summary"].sort_values("active_share_main_mean")
    cols = {"fund_id": "fund", "report_group": "group", "active_share_main_mean": "AS_main",
            "active_share_equity_only_mean": "AS_eq", "turnover_main_mean": "turnover", "tracking_error_24m": "TE_24m",
            "excess_ann_24m": "excess_24m", "info_ratio_24m": "IR_24m", "gap_pp_regular_vs_bandhan": "fee_gap_pp",
            "rs_per_lakh_regular_vs_bandhan": "rs_per_lakh_2y", "annual_cost_rs_crore_at_q4fy26_aaum": "rs_cr_per_yr"}
    with pd.option_context("display.width", 220, "display.max_columns", 20, "display.float_format", "{:.4f}".format):
        print(s[list(cols)].rename(columns=cols).to_string(index=False))
    return 0


def step_analysis(offline: bool) -> int:
    import pandas as pd
    from src.analysis import run as analysis
    res = analysis.run()
    pref, c, sens = res["passive_reference"], res["fund_classification"], res["threshold_sensitivity"]
    print(f"analysis -> {analysis.OUT}")
    print(f"passive floors (12-month mean active share vs Nifty 100 proxy): Nifty 50 ETF {pref.nifty50_etf_as.mean():.4f} "
          f"(range {pref.nifty50_etf_as.min():.4f}-{pref.nifty50_etf_as.max():.4f}); 80% index + 20% outside "
          f"{pref.index_plus_sleeve_as.mean():.4f}")
    print(f"threshold {c.threshold_main.iloc[0]:.2f} (D-057); classification identical for any threshold in "
          f"({c.stable_band_low.iloc[0]:.4f}, {c.stable_band_high.iloc[0]:.4f}]")
    cols = {"fund_id": "fund", "active_share_main_mean": "AS", "within_part_mean": "AS_within", "out_of_index_weight_mean": "out_w",
            "tracking_error_24m": "TE", "excess_direct_24m": "xs_dir", "excess_regular_24m": "xs_reg",
            "alpha_ann_regular_24m": "alpha_reg", "beta_regular_24m": "beta_reg", "neg_share_12m_regular": "neg12",
            "gap_pp_regular_vs_bandhan": "fee_pp", "annual_cost_rs_crore_at_q4fy26_aaum": "rs_cr_yr", "class_main": "class",
            "agreement_at_main_threshold": "agree@0.40", "main_label_agreement": "agree_all"}
    with pd.option_context("display.width", 250, "display.max_columns", 30, "display.float_format", "{:.4f}".format):
        print(c.sort_values("active_share_main_mean")[list(cols)].rename(columns=cols).to_string(index=False))
        print(f"agree@0.40 = variants at the main threshold (of {c.n_variants_at_main_threshold.iloc[0]}) giving the main label; "
              f"agree_all = same across all {c.n_variants.iloc[0]} variants (thresholds 0.40/0.50/0.60)")
        m = sens[sens.active_share == "active_share_main_mean"]
        print("\nthreshold sensitivity (main active share):")
        print(m.drop(columns=["active_share"]).to_string(index=False))
    print("\nby class (main specification):")
    with pd.option_context("display.width", 250, "display.max_columns", 30, "display.float_format", "{:.4f}".format):
        print(res["class_summary"].drop(columns=["fund_ids"]).to_string(index=False))
    print("\nsurvivorship:", dict(zip(res["survivorship"].event, res["survivorship"].scheme_codes)))
    return 0


def step_inference(offline: bool) -> int:
    rcs = [exit_code(load(f"src.analysis.{m}", "inference").run()) for m in ("inference", "long_window")]
    return max(rcs)


def step_coverage(offline: bool) -> int:
    return exit_code(load("src.coverage.run", "coverage").run())


def step_export(offline: bool) -> int:
    from src.export import pbip, pbip_report, powerbi
    try:
        powerbi.run()
        written = pbip.run(force=True)          # model + generated pages (D-063); hand edits in Desktop are replaced
    except (powerbi.ExportError, pbip.PbipError, pbip_report.ReportError) as e:
        print(e)
        return 1
    print(f"Power BI project: {len(written)} files in {pbip.DASHBOARD}")
    return 0


def step_report(offline: bool) -> int:
    from src import config
    from src.report import numbers, render
    try:
        written = render.run()
    except numbers.ReportError as e:
        print(e)
        return 1
    for name, path in written.items():
        print(f"{name} -> {path.relative_to(config.ROOT)}")
    return 0


def step_checklist(offline: bool) -> int:
    from src.ingest import checklist
    checklist.run()
    return 0


def step_test(offline: bool) -> int:
    # The tests check the code against facts of 2026-08, whichever release is being built.
    return subprocess.call([sys.executable, "-m", "pytest", "-q"], env={**os.environ, "CLOSET_RELEASE": TESTS_RELEASE})


def step_gates(offline: bool) -> int:
    return exit_code(load("src.ops.gates", "gates").run())


def step_publish(offline: bool) -> int:
    """The publish step runs the gates itself: nothing is published unless they pass on the files as they are now."""
    return exit_code(load("src.publish.build", "publish").main([]))


def run_one(step: str, offline: bool) -> int:
    print(f"\n=== {step} ===")
    try:
        rc = globals()[f"step_{step}"](offline)
    except StepError as e:
        print(e)
        rc = 1
    if rc:
        print(f"step '{step}' failed (exit {rc}); stopping.")
    return rc


def run_steps(todo: list[str], offline: bool) -> int:
    """Run the named steps in pipeline order and stop at the first failure. Build steps are logged."""
    from src import config
    from src.codehash import code_sha256
    from src.ops import inputs, runlog
    build = [s for s in STEPS if s in todo]
    if build:
        whole = set(STEPS) <= set(build)            # only a whole build leaves outputs that can be published
        before, code = (inputs.raw_hashes(), code_sha256(config.ROOT)) if whole else ({}, "")
        log = runlog.RunLog(config.RELEASE)
        try:
            for s in build:
                rc = log.run(s, lambda: run_one(s, offline))
                if rc:
                    return rc
            if whole and log.run("nothing changed while it ran", lambda: inputs.finish(before, code, offline)):
                return 1
        finally:
            log.finish()
    for s in AFTER_BUILD:
        if s in todo and run_one(s, offline):
            return 1
    print("\nOK")
    return 0


def start_release(name: str) -> int:
    """Create releases/<name>.toml if it is missing. Creating it needs AMFI's files, and the code that downloads them
    needs a release to be chosen, so a child process does it while running on the newest existing release."""
    root = Path(__file__).resolve().parent
    if (root / "releases" / f"{name}.toml").exists():
        return 0
    env = {k: v for k, v in os.environ.items() if k != "CLOSET_RELEASE"}
    return subprocess.call([sys.executable, "-m", "src.ops.refresh", name], cwd=root, env=env)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):     # a redirected Windows console cannot print every file name
        stream.reconfigure(errors="backslashreplace")
    ap = argparse.ArgumentParser(description="Build, check and publish one study release.")
    ap.add_argument("steps", nargs="*", default=[],
                    help=f"build steps: {' '.join(STEPS)}; after a build: {' '.join(AFTER_BUILD)}; "
                         f"or one command: {' '.join(COMMANDS)}")
    ap.add_argument("--offline", action="store_true", help="use cached raw files only")
    ap.add_argument("--release", metavar="YYYY-MM", help="study month (default: the newest file in releases/)")
    ap.add_argument("--dry-run", action="store_true", help="inbox: show what would happen, change nothing")
    ap.add_argument("--replace", metavar="FILE", help="inbox: file this one in place of the file it conflicts with")
    a = ap.parse_args(argv)
    bad = [s for s in a.steps if s not in STEPS + AFTER_BUILD + COMMANDS]
    if bad:
        ap.error(f"unknown step(s) {bad}; choose from {STEPS + AFTER_BUILD + COMMANDS}")
    command = next((s for s in a.steps if s in COMMANDS), None)
    if command and len(a.steps) > 1:
        ap.error(f"'{command}' runs on its own, without other steps")
    if (a.dry_run or a.replace) and command != "inbox":
        ap.error("--dry-run and --replace belong to the inbox command")
    if a.offline and command == "refresh":
        ap.error("refresh downloads what is missing; use status and inbox to work offline")

    from src.ops import release
    if a.release:
        if command == "refresh" and start_release(a.release):
            return 1
        os.environ[release.ENV] = a.release     # before src.config is imported: it reads the release once
    try:
        from src import config
    except release.ReleaseError as e:
        print(e)
        return 2
    config.ensure_dirs()
    if command == "inbox":
        return load("src.ops.inbox", command).run(dry_run=a.dry_run, replace=a.replace)
    if command == "refresh":
        return load("src.ops.refresh", command).run(build=lambda: run_steps(STEPS + ["gates"], offline=True))
    if command == "status":
        return load("src.ops.status", command).run()
    return run_steps(a.steps or STEPS, a.offline)


if __name__ == "__main__":
    sys.exit(main())
