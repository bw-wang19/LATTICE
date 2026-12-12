"""A synthetic threshold decision and a local stand-in for the Codex CLI."""

import argparse
import inspect
import json
import sys
import uuid
from pathlib import Path

TASK = (
    "读取当前目录的合成数据 scores.csv，label=1 表示异常，score >= 阈值即报警。"
    "在 validation 上比较 0.5（基线）和 0.8，选召回率至少 75% 且误报数最少的一档。"
    "再在 test 上分别统计两档的真阳性数、误报数、阳性总数、阴性总数和召回率。"
    "用 Python 标准库写脚本并运行，生成 metrics.json，格式为 "
    '{"validation_choice":数值,"test":{"0.5":{"tp":整数,"fp":整数,'
    '"positives":整数,"negatives":整数,"recall":0到1的小数},"0.8":同样的五项}}。'
    "汇报误报和漏检的变化，保留复现脚本和原始数据。"
)

_CSV = """split,label,score
validation,1,0.95
validation,1,0.90
validation,1,0.80
validation,1,0.40
validation,0,0.73
validation,0,0.62
validation,0,0.29
validation,0,0.09
test,1,0.91
test,1,0.88
test,1,0.80
test,1,0.60
test,0,0.84
test,0,0.76
test,0,0.52
test,0,0.36
"""


def prepare(project: Path) -> None:
    """Create the input once in a fresh demo or smoke-test directory."""
    with (project / "scores.csv").open("x", encoding="utf-8") as file:
        file.write(_CSV)


def verify(project: Path) -> dict:
    """Check a real or offline run against hand-counted outcomes."""
    try:
        if (project / "scores.csv").read_text(encoding="utf-8") != _CSV:
            raise ValueError("合成数据被修改。")
        candidates = list(project.rglob("metrics.json"))
        if len(candidates) != 1 or not candidates[0].resolve().is_relative_to(project.resolve()):
            raise ValueError("合成实验应在项目内生成唯一的 metrics.json。")
        data = json.loads(candidates[0].read_text(encoding="utf-8"))
        if data["validation_choice"] != 0.8:
            raise ValueError("验证集阈值选择错误。")
        for threshold, tp, fp in [("0.5", 4, 3), ("0.8", 3, 1)]:
            row = data["test"][threshold]
            expected = {
                "tp": tp,
                "fp": fp,
                "positives": 4,
                "negatives": 4,
                "recall": tp / 4,
            }
            for key, value in expected.items():
                if type(row[key]) not in (int, float) or row[key] != value:
                    raise ValueError(f"测试集阈值 {threshold} 的 {key} 错误。")
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("合成实验输入、metrics.json 或必要字段缺失或格式错误。") from exc
    return data


def evaluate():
    """Standalone experiment, also exported as evaluate.py."""
    import csv
    import json

    with open("scores.csv", encoding="utf-8") as file:
        samples = list(csv.DictReader(file))

    def count(split, threshold):
        rows = [s for s in samples if s["split"] == split]
        alarms = [s for s in rows if float(s["score"]) >= threshold]
        tp = sum(int(s["label"]) for s in alarms)
        positives = sum(int(s["label"]) for s in rows)
        return {
            "tp": tp,
            "fp": len(alarms) - tp,
            "positives": positives,
            "negatives": len(rows) - positives,
            "recall": tp / positives,
        }

    thresholds = (0.5, 0.8)
    validation = {t: count("validation", t) for t in thresholds}
    eligible = [t for t in thresholds if validation[t]["recall"] >= 0.75]
    choice = min(eligible, key=lambda t: validation[t]["fp"])
    test = {str(t): count("test", t) for t in thresholds}
    with open("metrics.json", "w", encoding="utf-8") as file:
        json.dump({"validation_choice": choice, "test": test}, file, indent=2)


def _stand_in() -> None:
    parser = argparse.ArgumentParser(description="Labflow offline demo worker")
    parser.add_argument("-o", "--output-last-message", type=Path, required=True)
    args, _ = parser.parse_known_args()
    if "exec" not in sys.argv[1:]:
        parser.error("expected exec")

    print(
        json.dumps({"type": "thread.started", "thread_id": str(uuid.uuid4())}),
        flush=True,
    )
    script = inspect.getsource(evaluate) + "\n\nevaluate()\n"
    Path("evaluate.py").write_text(script, encoding="utf-8")
    evaluate()
    verify(Path.cwd())
    report = {
        "status": "completed",
        "summary": "离线演示中验证集选出 0.8。测试集少了 2 次误报，多漏检 1 例。",
        "evidence": [
            "合成测试集含 4 个正常样本、4 个异常样本。",
            "阈值 0.5 误报 3/4，召回 4/4（100%）。",
            "阈值 0.8 误报 1/4，召回 3/4（75%）。",
        ],
        "artifacts": ["metrics.json", "evaluate.py", "scores.csv"],
        "reproduce": ["python3 evaluate.py"],
        "blockers": [],
        "questions": [],
    }
    args.output_last_message.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 0, "output_tokens": 0}}))


if __name__ == "__main__":
    _stand_in()
