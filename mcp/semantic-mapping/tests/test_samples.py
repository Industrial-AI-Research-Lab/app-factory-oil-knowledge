
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from semantic_mapping_adapter.graph_models import GraphMappingRequest  # noqa: E402
import eval_typed_choice as evaluation  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[3] / "mcp" / "shared_code" / "samples" / "oil-gas"


def load(name):
    return json.loads((SAMPLES / name).read_text(encoding="utf-8"))


REFERENCE = {work["code"]: work for work in load("reference-works.json")["works"]}
LABELLED = load("labelled-mapping.json")


def test_reference_codes_are_unique_and_complete():
    assert len(REFERENCE) == len(load("reference-works.json")["works"]) <= 24
    assert all(
        work["name"].strip() and work["measurement"].strip() and work["category"].strip() for work in REFERENCE.values()
    )


def test_labelled_entries_point_at_real_references_with_consistent_units():
    ids = [entry["id"] for entry in LABELLED["entries"]]
    assert len(ids) == len(set(ids))
    for entry in LABELLED["entries"]:
        assert entry["context"] in LABELLED["contexts"] and 1 <= len(LABELLED["contexts"][entry["context"]]) <= 3
        if entry["expected"] is None:
            continue
        unit = REFERENCE[entry["expected"]]["measurement"]
        assert (entry["measurement"] != unit) == bool(entry.get("unit_mismatch")), entry["id"]


def test_entries_form_a_valid_project_graph():
    hierarchy, seen = [], set()
    for context, names in LABELLED["contexts"].items():
        for level, name in enumerate(names, 1):
            node_id = f"{context}-{level}"
            hierarchy.append(
                {
                    "id": node_id,
                    "name": name,
                    "level": level,
                    **({"parent_id": f"{context}-{level - 1}"} if level > 1 else {}),
                }
            )
            seen.add(node_id)
    works = [
        {
            "id": entry["id"],
            "name": entry["name"],
            "volume": 1,
            "measurement": entry["measurement"],
            "hierarchy_id": f"{entry['context']}-{len(LABELLED['contexts'][entry['context']])}",
        }
        for entry in LABELLED["entries"]
    ]
    assert len(GraphMappingRequest(hierarchy=hierarchy, works=works).works) == len(works)


def result(expected, predicted, confidence):
    return {"expected": expected, "predicted": predicted, "confidence": confidence}


def test_threshold_rows_count_accepts_correct_and_false_accepts():
    results = [
        result("A", "A", 0.95),
        result("B", "B", 0.6),
        result("C", "X", 0.9),
        result(None, "A", 0.55),
        result("D", None, 0.99),
    ]
    rows = {row["threshold"]: row for row in evaluation.evaluate(results, [0.5, 0.8, 0.99])}
    assert (rows[0.5]["accepted"], rows[0.5]["correct"], rows[0.5]["false_accepts"]) == (4, 2, 2)
    assert rows[0.5]["precision"] == 0.5 and rows[0.5]["recall"] == pytest.approx(2 / 4)
    assert (rows[0.8]["accepted"], rows[0.8]["correct"]) == (2, 1)
    assert rows[0.99]["accepted"] == 0 and rows[0.99]["precision"] == 1.0 and rows[0.99]["recall"] == 0.0


def test_recommendation_is_the_best_recall_that_keeps_precision():
    rows = evaluation.evaluate([result("A", "A", 0.9), result("B", "B", 0.8), result("C", "X", 0.6)], [0.5, 0.7, 0.85])
    assert evaluation.recommend(rows, 0.95)["threshold"] == 0.7
    assert evaluation.recommend(evaluation.evaluate([result("A", "X", 0.9)], [0.5]), 0.95) is None


def test_eval_reads_normative_catalog_v1_and_builds_chat_chooser():
    units = evaluation.load_reference_units(SAMPLES / "normative-catalog.json")
    assert len(units) == 12
    assert units[0].code == "OG-EXC-TRENCH" and units[0].measurement == "m3"

    chooser = evaluation.build_chooser(
        {
            "SEMANTIC_CHOICE_API": "chat",
            "CHAT_API_KEY": "sk-eval-test",
            "CHAT_BASE_URL": "https://gateway.test/v1",
            "CHAT_MODEL": "openrouter/vendor/model",
        },
        post=lambda *a, **k: None,
    )
    assert type(chooser).__name__ == "ChatChoice"
    with pytest.raises(SystemExit, match="CHAT_MODEL"):
        evaluation.build_chooser(
            {"SEMANTIC_CHOICE_API": "chat", "CHAT_API_KEY": "sk-eval-test", "CHAT_BASE_URL": "https://gateway.test/v1"}
        )
