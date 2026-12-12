"""Compare two alarm thresholds using the existing splits in scores.csv."""

import argparse
import csv
import json
from pathlib import Path

THRESHOLDS = (0.5, 0.8)


def evaluate(rows, threshold):
    positives = sum(label for label, _ in rows)
    tp = sum(label == 1 and score >= threshold for label, score in rows)
    fp = sum(label == 0 and score >= threshold for label, score in rows)
    return {
        "tp": tp,
        "fp": fp,
        "positives": positives,
        "negatives": len(rows) - positives,
        "recall": tp / positives,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("metrics.json"))
    args = parser.parse_args()

    splits = {"validation": [], "test": []}
    with Path("scores.csv").open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            splits[row["split"]].append((int(row["label"]), float(row["score"])))

    validation = {t: evaluate(splits["validation"], t) for t in THRESHOLDS}
    eligible = [t for t in THRESHOLDS if validation[t]["recall"] >= 0.75]
    if not eligible:
        raise ValueError("No threshold meets the validation recall requirement")
    choice = min(eligible, key=lambda t: validation[t]["fp"])
    test = {str(t): evaluate(splits["test"], t) for t in THRESHOLDS}
    metrics = {"validation_choice": choice, "test": test}

    with args.output.open("x", encoding="utf-8") as output:
        json.dump(metrics, output, indent=2)
        output.write("\n")
    print("validation", json.dumps(validation))
    print("validation_choice", choice)
    print("test", json.dumps(test))


if __name__ == "__main__":
    main()
