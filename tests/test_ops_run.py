"""The runner: step order, the run log, missing modules and the inputs manifest."""
import hashlib
import json
import subprocess
import sys

import pytest

import run_pipeline
from src import config
from src.ops import inputs, runlog


@pytest.fixture
def ops(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OPS", tmp_path)
    monkeypatch.setattr(runlog, "git", lambda *a: "abc123" if a[0] == "rev-parse" else "")
    return tmp_path


def _run(monkeypatch, results: dict, todo=None):
    """run_steps with every named step replaced by one that returns (or raises) what the test says."""
    for name, r in results.items():
        def step(offline, r=r):
            if isinstance(r, BaseException):
                raise r
            return r
        monkeypatch.setattr(run_pipeline, f"step_{name}", step)
    return run_pipeline.run_steps(todo or list(results), offline=True)


def _log(ops):
    return json.loads((ops / "run.json").read_text(encoding="utf-8"))


def test_log_has_the_agreed_fields(ops, monkeypatch):
    assert _run(monkeypatch, {"report": 0, "checklist": 0}) == 0
    r = _log(ops)
    assert set(r) == {"run_id", "release", "started_at", "finished_at", "git_sha", "git_dirty", "python", "packages", "steps"}
    assert r["release"] == config.RELEASE and r["git_sha"] == "abc123" and r["git_dirty"] is False and r["finished_at"]
    assert r["packages"]["pandas"] and [set(s) for s in r["steps"]] == [{"step", "status", "seconds"}] * 2


def test_a_failed_step_is_recorded_and_later_steps_do_not_run(ops, monkeypatch, capsys):
    assert _run(monkeypatch, {"universe": 0, "nav": 3, "benchmark": 0}) == 3
    assert [(s["step"], s["status"]) for s in _log(ops)["steps"]] == [("universe", "pass"), ("nav", "fail")]
    assert "step 'nav' failed (exit 3); stopping." in capsys.readouterr().out


@pytest.mark.parametrize("error", [ValueError("bad file"), KeyboardInterrupt()])
def test_an_exception_is_recorded_and_still_raised(ops, monkeypatch, error):
    with pytest.raises(type(error)):
        _run(monkeypatch, {"universe": error})
    r = _log(ops)
    assert r["steps"][0]["status"] == "fail" and r["finished_at"]


def test_steps_run_in_pipeline_order_whatever_the_order_named(ops, monkeypatch):
    _run(monkeypatch, {"checklist": 0, "report": 0}, todo=["checklist", "report"])
    assert [s["step"] for s in _log(ops)["steps"]] == ["report", "checklist"]


def test_default_order_is_v1_plus_inference_and_coverage_after_analysis():
    v1 = "universe nav benchmark portfolios ter quality warehouse metrics analysis export report checklist test".split()
    assert [s for s in run_pipeline.STEPS if s not in ("inference", "coverage")] == v1
    i = run_pipeline.STEPS.index("analysis")
    assert run_pipeline.STEPS[i + 1:i + 3] == ["inference", "coverage"]


def test_gates_and_publish_never_overwrite_the_build_log(ops, monkeypatch):
    _run(monkeypatch, {"report": 0})
    before = _log(ops)
    _run(monkeypatch, {"gates": 0})
    assert _log(ops) == before


def test_publish_is_refused_when_a_gate_fails(ops, monkeypatch, capsys):
    """Both ways to publish judge the files again, whatever an older gates.json says."""
    from src.ops import gates
    from src.publish import build
    (ops / "gates.json").write_text(json.dumps({"release": config.RELEASE, "status": "pass", "gates": []}))
    monkeypatch.setattr(gates, "run", lambda: 1)
    monkeypatch.setattr(build, "load_inputs", lambda *a: pytest.fail("publish must not be reached"))
    assert run_pipeline.run_steps(["publish"], offline=True) == 1
    assert build.main([]) == 1 and "nothing was published" in capsys.readouterr().out


@pytest.fixture
def whole_build(tmp_path, monkeypatch):
    """A complete build of steps that do nothing, over one raw file and one output table."""
    monkeypatch.setattr(runlog, "git", lambda *a: "")
    for name, path in dict(ROOT=tmp_path, DATA=tmp_path / "data", OPS=tmp_path / "data" / "ops", RAW=tmp_path / "data" / "raw",
                           RAW_ARCHIVE=tmp_path / "data" / "raw" / "_archive").items():
        monkeypatch.setattr(config, name, path)
    raw, out = tmp_path / "data" / "raw" / "nav" / "1.json", tmp_path / "data" / "metrics" / "m.csv"
    for p in (raw, out):
        p.parent.mkdir(parents=True)
        p.write_text("1")
    monkeypatch.setattr(inputs, "input_files", lambda: [("nav", raw)])

    def go(during=lambda: None, offline=True):
        for name in run_pipeline.STEPS:
            monkeypatch.setattr(run_pipeline, f"step_{name}", lambda offline, n=name: during() if n == "metrics" else 0)
        return run_pipeline.run_steps(list(run_pipeline.STEPS), offline=offline)
    go.raw, go.root = raw, tmp_path
    return go


def test_a_whole_build_records_inputs_outputs_and_code(whole_build):
    assert whole_build() == 0
    m = json.loads((config.OPS / "inputs_manifest.json").read_text(encoding="utf-8"))
    one = hashlib.sha256(b"1").hexdigest()
    assert m["outputs"] == {"data/metrics/m.csv": one} and m["files"][0]["sha256"] == one and len(m["code_sha256"]) == 64
    assert inputs.changes_since_build() == []


def test_a_raw_file_replaced_while_the_build_runs_fails_the_build(whole_build, capsys):
    def swap():
        whole_build.raw.write_text("2")
        return 0
    assert whole_build(swap) == 1
    assert "changed while the build was running: data/raw/nav/1.json" in capsys.readouterr().out
    assert _log(config.OPS)["steps"][-1] == {**_log(config.OPS)["steps"][-1], "step": "nothing changed while it ran", "status": "fail"}
    assert whole_build() == 0                                     # the next build reads the new file from start to end
    assert whole_build(swap, offline=False) == 0                  # an online build downloads NAVs itself


def test_the_code_hash_ignores_line_endings_and_nothing_else(tmp_path):
    from src.codehash import code_sha256
    f = tmp_path / "sql" / "a.sql"
    f.parent.mkdir()
    f.write_bytes(b"SELECT 1\n-- note\n")
    first = code_sha256(tmp_path)
    f.write_bytes(b"SELECT 1\r\n-- note\r\n")
    assert code_sha256(tmp_path) == first
    f.write_bytes(b"SELECT 2\n-- note\n")
    assert code_sha256(tmp_path) != first
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.py").write_text("not calculation code")
    f.write_bytes(b"SELECT 1\n-- note\n")
    assert code_sha256(tmp_path) == first


def test_missing_module_and_missing_package_say_which_is_which(tmp_path, monkeypatch):
    with pytest.raises(run_pipeline.StepError, match=r"src/analysis/not_there.py, which is not in this checkout"):
        run_pipeline.load("src.analysis.not_there", "inference")
    (tmp_path / "ops_needs_pkg.py").write_text("import a_package_nobody_has\n")
    monkeypatch.syspath_prepend(tmp_path)
    with pytest.raises(run_pipeline.StepError, match="Python package 'a_package_nobody_has'"):
        run_pipeline.load("ops_needs_pkg", "inference")


def test_unknown_release_ends_with_a_sentence_not_a_traceback():
    r = subprocess.run([sys.executable, "run_pipeline.py", "--release", "2099-01", "status"], cwd=config.ROOT, check=False,
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 2 and "release 2099-01 has no file" in r.stdout and "Traceback" not in r.stderr


def test_inputs_manifest_hashes_real_bytes_and_its_total_changes_with_any_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    monkeypatch.setattr(config, "OPS", tmp_path / "ops")
    (tmp_path / "raw").mkdir()
    b, a = tmp_path / "raw" / "b.csv", tmp_path / "raw" / "a.csv"
    b.write_bytes(b"1\r\n"); a.write_bytes(b"2\n")
    monkeypatch.setattr(inputs, "input_files", lambda: [("nav", b), ("nav", a)])
    m = json.loads(inputs.write().read_text(encoding="utf-8"))
    assert m["files"] == [
        {"path": "raw/a.csv", "sha256": hashlib.sha256(b"2\n").hexdigest(), "bytes": 2, "kind": "nav"},
        {"path": "raw/b.csv", "sha256": hashlib.sha256(b"1\r\n").hexdigest(), "bytes": 3, "kind": "nav"}]
    lines = "".join(f"{f['sha256']}  {f['path']}\n" for f in m["files"])
    assert m["combined_sha256"] == hashlib.sha256(lines.encode()).hexdigest() and m["n_files"] == 2
    b.write_bytes(b"1\n")
    assert inputs.build()["combined_sha256"] != m["combined_sha256"]
