import json
import subprocess
import sys
from uuid import UUID

import pytest

from labflow import sample


def test_stand_in_emits_report_and_reproducible_experiment(tmp_path):
    sample.prepare(tmp_path)
    report = tmp_path / "report.json"
    result = subprocess.run(
        [
            sys.executable,
            sample.__file__,
            "-a",
            "never",
            "exec",
            "--json",
            "-o",
            report,
            "-",
        ],
        cwd=tmp_path,
        input=sample.TASK,
        capture_output=True,
        text=True,
        check=True,
    )
    first, last = map(json.loads, result.stdout.splitlines())
    assert first["type"] == "thread.started"
    assert UUID(first["thread_id"])
    assert last["type"] == "turn.completed"
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["status"] == "completed"
    assert data["blockers"] == []
    assert all((tmp_path / file).is_file() for file in data["artifacts"])
    metrics = sample.verify(tmp_path)
    assert metrics["validation_choice"] == 0.8
    assert metrics["test"]["0.8"]["recall"] == 0.75
    (tmp_path / "metrics.json").unlink()
    subprocess.run([sys.executable, "evaluate.py"], check=True, cwd=tmp_path)
    assert sample.verify(tmp_path) == metrics


def test_verify_rejects_bad_results(tmp_path, monkeypatch):
    sample.prepare(tmp_path)
    with pytest.raises(ValueError):
        sample.verify(tmp_path)
    monkeypatch.chdir(tmp_path)
    sample.evaluate()
    metrics = sample.verify(tmp_path)
    metrics["test"]["0.8"]["fp"] = True
    (tmp_path / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    with pytest.raises(ValueError, match="fp"):
        sample.verify(tmp_path)
    sample.evaluate()
    (tmp_path / "scores.csv").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="被修改"):
        sample.verify(tmp_path)


def test_nested_run_is_accepted_but_ambiguous_metrics_are_rejected(tmp_path, monkeypatch):
    sample.prepare(tmp_path)
    monkeypatch.chdir(tmp_path)
    sample.evaluate()
    nested = tmp_path / "outputs" / "run42"
    nested.mkdir(parents=True)
    (tmp_path / "metrics.json").rename(nested / "metrics.json")
    assert sample.verify(tmp_path)["test"]["0.8"]["fp"] == 1
    sample.evaluate()
    with pytest.raises(ValueError, match="唯一"):
        sample.verify(tmp_path)
