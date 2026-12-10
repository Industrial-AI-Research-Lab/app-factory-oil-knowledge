"""The reference works come from the same normative catalog file that Planning reads."""

import builtins
import json
import os

import pytest

from semantic_mapping_adapter.reference_catalog import load_reference_catalog

WORK = {"work_id": "N1", "unit": "m3", "name": "Concrete pouring", "category": "Concrete", "variants": [{"any": "norm"}]}


def write(tmp_path, works, **fields):
    path = tmp_path / "catalog.json"
    document = {"schema": "normative-catalog/v1", "catalog_id": "norms", "version": "2", "works": works, **fields}
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


def test_reference_works_are_grouped_by_unit_and_keep_the_norm_code(tmp_path):
    other = {**WORK, "work_id": "N2", "unit": " m ", "category": None}
    catalog = load_reference_catalog(write(tmp_path, [WORK, other]))
    assert (catalog.catalog_id, catalog.version) == ("norms", "2")
    (found,) = catalog.in_unit(" m3 ")
    assert (found.code, found.name, found.measurement, found.category) == ("N1", "Concrete pouring", "m3", "Concrete")
    assert [work.code for work in catalog.in_unit("m")] == ["N2"] and catalog.in_unit("m")[0].category == ""
    assert catalog.in_unit("M3") == ()


@pytest.mark.parametrize(
    "works",
    [
        [], [{**WORK, "name": None}], [{**WORK, "name": " "}], [{**WORK, "work_id": ""}], [{**WORK, "work_id": " N1"}],
        [{**WORK, "work_id": "N1\n"}], [{**WORK, "unit": " "}], [WORK, WORK], "x",
    ],
    ids=["empty", "no-name", "blank-name", "no-code", "padded-code", "line-break-code", "blank-unit", "duplicate-code", "not-a-list"],
)
def test_a_catalog_that_cannot_name_its_works_is_refused_without_echoing_it(tmp_path, works):
    with pytest.raises(ValueError) as refused:
        load_reference_catalog(write(tmp_path, works))
    assert str(refused.value) == "normative catalog cannot be used"
    assert refused.value.__cause__ is None


@pytest.mark.parametrize("body", [None, "", "{", "[]", '{"schema": "other/v1", "works": []}'])
def test_a_missing_or_foreign_file_is_refused(tmp_path, body):
    path = tmp_path / "catalog.json"
    if body is not None:
        path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match="^normative catalog cannot be used$"):
        load_reference_catalog(str(path))


def test_an_oversized_file_is_refused_before_it_is_read(tmp_path, monkeypatch):
    path = write(tmp_path, [WORK])
    load_reference_catalog(path)
    monkeypatch.setattr("semantic_mapping_adapter.reference_catalog.MAX_CATALOG_BYTES", 10)
    with pytest.raises(ValueError, match="^normative catalog cannot be used$"):
        load_reference_catalog(path)


def test_unchanged_catalog_is_reused_from_stat_cache_and_reloaded_on_change(tmp_path, monkeypatch):
    path = write(tmp_path, [WORK])
    first = load_reference_catalog(path)
    real_open = builtins.open
    monkeypatch.setattr(builtins, "open", lambda *a, **k: pytest.fail("cached catalog should not reopen file"))
    assert load_reference_catalog(path) is first
    monkeypatch.setattr(builtins, "open", real_open)

    before = os.stat(path)
    write(tmp_path, [WORK], catalog_id="norms-v3")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
    updated = load_reference_catalog(path)
    assert updated.catalog_id == "norms-v3"

    os.unlink(path)
    with pytest.raises(ValueError, match="^normative catalog cannot be used$"):
        load_reference_catalog(path)


def test_duplicate_names_in_one_unit_load_cleanly(tmp_path):
    twin = {**WORK, "work_id": "N2"}
    catalog = load_reference_catalog(write(tmp_path, [WORK, twin]))
    assert [work.code for work in catalog.in_unit("m3")] == ["N1", "N2"]
