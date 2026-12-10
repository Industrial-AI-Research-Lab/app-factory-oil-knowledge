import json

import pytest

from converter import convert
from docling_utils import element_units, flatten_body


GROUP_LABELS = [
    "unspecified", "list", "ordered_list", "chapter", "section",
    "sheet", "slide", "form_area", "key_value_area", "comment_section",
    "inline", "picture_area", "future_group_type",
]


def make_doc(label):
    return {
        "name": "test",
        "body": {"children": [{"$ref": "#/groups/0"}]},
        "groups": [{"label": label, "children": [{"$ref": "#/texts/0"}]}],
        "texts": [{"label": "text", "text": f"INSIDE {label}"}],
    }


@pytest.mark.parametrize("label", GROUP_LABELS)
def test_each_group_type_is_traversed(tmp_path, label):
    doc = make_doc(label)
    source, target = tmp_path / "source.json", tmp_path / "out.jsonl"
    source.write_text(json.dumps(doc), encoding="utf-8")
    assert convert(source, target) == 1
    records = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert records[0]["text"] == f"INSIDE {label}"


def test_nested_list_and_parent_text_are_both_preserved(tmp_path):
    doc = {
        "name": "nested",
        "body": {"children": [{"$ref": "#/groups/0"}]},
        "groups": [
            {"label": "list", "children": [{"$ref": "#/texts/0"}]},
            {"label": "ordered_list", "children": [{"$ref": "#/texts/1"}]},
        ],
        "texts": [
            {"label": "list_item", "text": "OUTER item", "children": [{"$ref": "#/groups/1"}]},
            {"label": "list_item", "text": "NESTED item"},
        ],
    }
    source, target = tmp_path / "source.json", tmp_path / "out.jsonl"
    source.write_text(json.dumps(doc), encoding="utf-8")
    assert convert(source, target) == 1
    text = json.loads(target.read_text(encoding="utf-8").strip())["text"]
    assert text == "- OUTER item\n\n- NESTED item"


def test_group_own_text_and_children_preserved_without_duplicates():
    doc = {
        "body": {"children": [{"$ref": "#/groups/0"}, {"$ref": "#/texts/0"}]},
        "groups": [{"label": "chapter", "text": "PARENT text", "children": [
            {"$ref": "#/texts/0"}, {"$ref": "#/groups/0"}
        ]}],
        "texts": [{"label": "text", "text": "CHILD text"}],
    }
    actual = [
        unit["text"]
        for el in flatten_body(doc)
        for unit in element_units(el)
    ]
    assert actual == ["PARENT text", "CHILD text"]


def test_newline_separator_is_real_newline(tmp_path):
    doc = {
        "name": "test",
        "body": {"children": [{"$ref": "#/texts/0"}, {"$ref": "#/texts/1"}]},
        "texts": [{"text": "one"}, {"text": "two"}],
    }
    source, target = tmp_path / "source.json", tmp_path / "out.jsonl"
    source.write_text(json.dumps(doc))
    convert(source, target)
    assert json.loads(target.read_text().strip())["text"] == "one\n\ntwo"
