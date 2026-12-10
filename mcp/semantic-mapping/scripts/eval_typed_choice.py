"""Precision/coverage of the typed-choice step on the labelled sample set, per confidence threshold.

Offers *all* reference works, whatever their unit (stricter than the service), and calls Jev or a chat
gateway once per entry. Needs TYPESAFE_API_KEY (or SEMANTIC_CHOICE_API=chat with CHAT_API_KEY, CHAT_BASE_URL
and CHAT_MODEL) in the environment or in a file passed with --env. The sample data is synthetic: it sends no
client data, but every run spends API credit.

    python scripts/eval_typed_choice.py [--env path/to/.env] [--samples mcp/shared_code/samples/oil-gas] [--catalog path/to/catalog.json]
"""

import argparse
from collections.abc import Mapping
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared_code"))

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server" / "src"))

from semantic_mapping_adapter.candidate_choice import choose_candidate  # noqa: E402
from semantic_mapping_adapter.chat_choice import ChatChoice  # noqa: E402
from semantic_mapping_adapter.reference_catalog import load_reference_catalog  # noqa: E402
from semantic_mapping_adapter.typed_choice import JevChoice  # noqa: E402

PINNED_MODEL = "jev-1.13.0"  # same pin as RuntimeSettings.jev_model; `jev-latest` is a mutable alias
THRESHOLDS = [round(0.5 + 0.05 * step, 2) for step in range(10)] + [0.99]


def evaluate(results, thresholds=THRESHOLDS):
    """Rows of precision/recall per threshold. `results`: dicts with expected, predicted, confidence."""
    positives = sum(1 for item in results if item["expected"] is not None)
    rows = []
    for threshold in thresholds:
        accepted = [item for item in results if item["predicted"] is not None and item["confidence"] >= threshold]
        correct = [item for item in accepted if item["predicted"] == item["expected"]]
        rows.append(
            {
                "threshold": threshold,
                "accepted": len(accepted),
                "correct": len(correct),
                "precision": len(correct) / len(accepted) if accepted else 1.0,
                "recall": len(correct) / positives if positives else 0.0,
                "false_accepts": len(accepted) - len(correct),
            }
        )
    return rows


def recommend(rows, min_precision=0.95):
    """Row with the best recall among those that keep `min_precision`; `None` if none does."""
    fitting = [row for row in rows if row["precision"] >= min_precision]
    return max(fitting, key=lambda row: (row["recall"], -row["threshold"])) if fitting else None


def load_env(env_file=None) -> dict[str, str]:
    values: dict[str, str] = {}
    if env_file:
        for raw in Path(env_file).read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("\"'")
    values.update(os.environ)
    return values


def load_key(env_file):
    env = load_env(env_file)
    if env.get("TYPESAFE_API_KEY"):
        return env["TYPESAFE_API_KEY"]
    raise SystemExit("TYPESAFE_API_KEY not found in the environment or the --env file")


def build_chooser(env: Mapping[str, str], *, post=None):
    extra = {"post": post} if post is not None else {}
    choice_api = (env.get("SEMANTIC_CHOICE_API") or "jev").strip().lower()
    if choice_api == "chat":
        required = ("CHAT_API_KEY", "CHAT_BASE_URL", "CHAT_MODEL")
        missing = [name for name in required if not (env.get(name) or "").strip()]
        if missing:
            raise SystemExit(f"{', '.join(missing)} not found in the environment or the --env file")
        return ChatChoice(
            env["CHAT_API_KEY"].strip(),
            base_url=env["CHAT_BASE_URL"].strip(),
            model=env["CHAT_MODEL"].strip(),
            timeout=30,
            **extra,
        )
    if choice_api == "jev":
        key = (env.get("TYPESAFE_API_KEY") or "").strip()
        if not key:
            raise SystemExit("TYPESAFE_API_KEY not found in the environment or the --env file")
        base_url = (env.get("TYPESAFE_BASE_URL") or "https://api.typesafe.ai").strip()
        model = (env.get("JEV_MODEL") or PINNED_MODEL).strip()
        return JevChoice(key, base_url=base_url, model=model, timeout=30, **extra)
    raise SystemExit(f"Unsupported SEMANTIC_CHOICE_API: {choice_api}")


def load_reference_units(path: Path) -> list:
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema") == "normative-catalog/v1":
        return list(load_reference_catalog(str(path)).works)
    return [SimpleNamespace(**work) for work in document["works"]]


def run_entries(samples_dir, chooser, *, catalog_path=None):
    samples_dir = Path(samples_dir)
    if catalog_path is not None:
        source = Path(catalog_path)
    elif (samples_dir / "reference-works.json").is_file():
        source = samples_dir / "reference-works.json"
    else:
        source = samples_dir / "normative-catalog.json"
    units = load_reference_units(source)
    labelled = json.loads((samples_dir / "labelled-mapping.json").read_text(encoding="utf-8"))
    results = []
    for entry in labelled["entries"]:
        pick = choose_candidate(
            entry["name"], entry["measurement"], labelled["contexts"][entry["context"]], units, chooser, 0.0, 64
        )
        results.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "expected": entry["expected"],
                "predicted": pick.unit.code if pick.unit is not None else None,
                "confidence": pick.confidence,
                "tags": entry["tags"],
            }
        )
    return results


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", help="file with TYPESAFE_API_KEY=... or SEMANTIC_CHOICE_API=chat settings")
    parser.add_argument("--samples", default=str(ROOT.parents[1] / "mcp" / "shared_code" / "samples" / "oil-gas"))
    parser.add_argument("--catalog", help="optional normative-catalog/v1 or reference-works.json file")
    args = parser.parse_args(argv)
    chooser = build_chooser(load_env(args.env))
    results = run_entries(Path(args.samples), chooser, catalog_path=args.catalog)
    print(f"entries={len(results)} positives={sum(1 for r in results if r['expected'])}")
    print("threshold accepted correct precision recall false_accepts")
    rows = evaluate(results)
    for row in rows:
        print(
            f"{row['threshold']:<9} {row['accepted']:<8} {row['correct']:<7} {row['precision']:<9.2f} "
            f"{row['recall']:<6.2f} {row['false_accepts']}"
        )
    best = recommend(rows)
    print("recommended (precision >= 0.95):", best["threshold"] if best else "none reaches 0.95")
    print("mistakes at threshold 0.5:")
    for item in results:
        if item["predicted"] is not None and item["confidence"] >= 0.5 and item["predicted"] != item["expected"]:
            print(
                f"  {item['id']} {item['name']!r}: expected={item['expected']} got={item['predicted']} "
                f"conf={item['confidence']:.2f} tags={item['tags']}"
            )
    for item in results:
        if item["predicted"] is None and item["expected"] is not None:
            print(
                f"  {item['id']} {item['name']!r}: expected={item['expected']} got=none conf={item['confidence']:.2f}"
            )


if __name__ == "__main__":
    main()
