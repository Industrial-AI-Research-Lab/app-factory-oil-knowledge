
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))
import works_csv_adapter.parser as pm  # noqa: E402
from works_csv_adapter.config import (  # noqa: E402
    E_DELIMITER_INVALID,
    E_DUPLICATE_ID,
    E_EDGE_INVALID,
    E_EMPTY_CONTENT,
    E_GRANULAR_UNIT_INVALID,
    E_HEADER_DUPLICATE,
    E_HEADER_UNKNOWN,
    E_LIMIT_CELL,
    E_LIMIT_COLS,
    E_LIMIT_CONTENT,
    E_LIMIT_NESTED,
    E_LIMIT_ROWS,
    E_NESTED_INVALID,
    E_REQUIRED_MISSING,
    E_ROW_WIDTH,
    E_STRUCTURE_INVALID,
    E_VOLUME_INVALID,
    E_VOLUME_NON_FINITE,
    MAX_CELL_CHARS,
    MAX_COLS,
    MAX_CONTENT_CHARS,
    MAX_EDGES_PER_ROW,
    MAX_NESTED_DEPTH,
    MAX_ROWS,
    MAX_STRUCTURE_ITEMS,
)
from parser_support import (  # noqa: E402
    HEADER,
    HEADER_COMMA,
    HEADER_FULL,
    code_of,
    parse,
    quoted,
    quoted_json,
    row,
    table,
    value_error,
)

BOM = "﻿"


def test_a_leading_bom_is_dropped_and_a_second_or_inner_one_is_not():
    rows, dialect = parse(BOM + table([row()]), "auto")
    assert len(rows) == 1 and rows[0].activity_id == "A1" and dialect in (";", ",")
    code, _, error = value_error(BOM + BOM + table([row()]), "auto")
    assert code in (E_HEADER_UNKNOWN, E_REQUIRED_MISSING) and error.__cause__ is None
    assert value_error(f"activity_id;activity_{BOM}name;volume;measurement\nA1;N1;1;m", ";")[0] == E_HEADER_UNKNOWN


@pytest.mark.parametrize("content", ["", "   ", " \t\n ", "\n", BOM, BOM + "  \n "])
def test_empty_content_is_refused(content):
    code, _, error = value_error(content, "auto")
    assert code == E_EMPTY_CONTENT and error.__cause__ is None


@pytest.mark.parametrize("content", [None, 123, b"a;b", ["x"]])
def test_content_that_is_not_text_is_refused_as_empty(content):
    assert value_error(content, "auto")[0] == E_EMPTY_CONTENT  # type: ignore[arg-type]


@pytest.mark.parametrize("delimiter", ["|", "", "auto ", "AUTO", "; ", None, 123])
def test_an_unsupported_delimiter_is_refused(delimiter):
    code, _, error = value_error(table([row()]), delimiter)  # type: ignore[arg-type]
    assert code == E_DELIMITER_INVALID and error.__cause__ is None


def test_headers_may_come_in_any_order_with_padding_but_must_be_exact_and_complete():
    rows, _ = parse("measurement;volume;activity_name;activity_id\npcs;2.5;N1;A1", ";")
    assert (rows[0].activity_id, rows[0].volume, rows[0].measurement) == ("A1", 2.5, "pcs")
    assert parse(" activity_id ; activity_name ; volume ; measurement \nA1;N1;1;m", ";")[0][0].activity_id == "A1"
    assert value_error("Activity_id;activity_name;volume;measurement\nA1;N1;1;m", ";")[0] == E_HEADER_UNKNOWN
    assert value_error(HEADER + ";surprise\nA1;N1;1;m;x", ";")[0] == E_HEADER_UNKNOWN
    assert value_error("activity_id;activity_name;volume;measurement;volume\nA1;N1;1;m;2", ";")[0] == E_HEADER_DUPLICATE
    assert value_error("activity_id; activity_id ;volume;measurement\nA1;A1;1;m", ";")[0] == E_HEADER_DUPLICATE
    required = ("activity_id", "activity_name", "volume", "measurement")
    for dropped in required:
        kept = [name for name in required if name != dropped]
        assert value_error(";".join(kept) + "\n" + ";".join(["v"] * len(kept)), ";")[0] == E_REQUIRED_MISSING
    rows, _ = parse(table([row()]), ";")
    assert rows[0].structure == [] and rows[0].edges == [] and rows[0].granular_unit is None


def test_rows_must_have_the_width_of_the_header_unique_ids_and_filled_required_cells():
    code, text, _ = value_error(table(["A1;N1;1"]), ";")
    assert code == E_ROW_WIDTH and "row 1" in text
    assert value_error(table(["A1;N1;1;m;EXTRA"]), ";")[0] == E_ROW_WIDTH
    code, _, error = value_error(HEADER + '\nA1;"unclosed;1;m', ";")
    assert code == E_ROW_WIDTH and error.__cause__ is None
    code, text, _ = value_error(table([row(activity_id="A1"), row(activity_id="  A1  ")]), ";")
    assert code == E_DUPLICATE_ID and "row 2" in text
    for blank in ("activity_id", "activity_name", "measurement"):
        cells = {"activity_id": "A1", "activity_name": "N1", "volume": "1", "measurement": "m", blank: "   "}
        code, text, _ = value_error(table([";".join(cells.values())]), ";")
        assert code == E_REQUIRED_MISSING and "row 1" in text


@pytest.mark.parametrize(
    "text,expected",
    [
        ("1", 1.0),
        ("-12", -12.0),
        ("+12", 12.0),
        ("0.5", 0.5),
        ("-3.25", -3.25),
        ("1e10", 1e10),
        ("1E-3", 0.001),
        ("+2.5E+4", 25000.0),
        ("007", 7.0),
    ],
)
def test_a_plain_decimal_volume_is_accepted(text, expected):
    assert parse(table([row(volume=text)]), ";")[0][0].volume == expected


@pytest.mark.parametrize(
    "text",
    ["", "   ", "12,5", "1,000", "NaN", "nan", "Inf", "inf", "-Infinity", "0x10", "1..2", "1e", "--3", "3.", ".5", "1 2", "12m"],
)
def test_anything_but_a_plain_decimal_volume_is_refused_without_echoing_it(text):
    content = HEADER + "\n" + (f'A1;N1;"{text}";m' if "," in text else row(volume=text))
    code, message, _ = value_error(content, ";")
    assert code == E_VOLUME_INVALID and "row 1" in message
    assert text.strip() not in message or text.strip() in ("", "1 2", "12m", "12,5")


def test_an_overflowing_decimal_exponent_is_rejected_as_non_finite():
    assert value_error(table([row(volume="1e999")]), ";")[0] == E_VOLUME_NON_FINITE


@pytest.mark.parametrize("text,value", [("+2", 2.0), ("-0.5", -0.5), ("1e2", 100.0), ("2.5E-1", 0.25)])
def test_signed_decimals_and_exponents_are_parsed_as_documented(text, value):
    rows, _ = parse(table([row(volume=text)]), ";")
    assert rows[0].volume == value


def test_the_delimiter_is_given_or_detected_from_the_header_not_from_a_malformed_tail():
    rows, dialect = parse(table(["A1;N1;1;m"]), ";")
    assert dialect == ";" and rows[0].activity_id == "A1"
    rows, dialect = parse("activity_id,activity_name,volume,measurement\nA1,N1,2,pcs", ",")
    assert dialect == "," and rows[0].volume == 2.0
    assert parse(table(["A1;N1;1;m", "A2;N2;2;x"]), "auto")[1] == ";"
    assert parse("activity_id,activity_name,volume,measurement\nA1,N1,1,m\nA2,N2,2,x", "auto")[1] == ","
    assert pm.detect_csv_delimiter("activity_id\nA1") == ";"  # noqa: SLF001
    assert pm.detect_csv_delimiter("activity_id;activity_name,volume;measurement\nx") == ";"  # noqa: SLF001
    assert pm.detect_csv_delimiter(HEADER) == ";" and pm.detect_csv_delimiter(HEADER_COMMA) == ","  # noqa: SLF001
    rows, dialect = parse(HEADER + '\nA1;"multi\nline;name";3;pcs', "auto")
    assert dialect == ";" and rows[0].activity_name == "multi\nline;name"
    rows, dialect = parse(HEADER_COMMA + '\nA1,"multi,line",3,pcs', "auto")
    assert dialect == "," and rows[0].activity_name == "multi,line"
    good = [row(activity_id=f"A{i}", volume=str(i)) for i in range(5)]
    broken_tail = "\n".join([HEADER, *good, *["BROKEN,TAIL,EXTRA,ROW,WITH,COMMAS"] * 10])
    clean = "\n".join([HEADER, *good])
    # Trailing malformed tails must not flip detection; detection is a pure header vote;
    # strictness lives in the reader.
    assert pm.detect_csv_delimiter(broken_tail) == ";" and pm.detect_csv_delimiter(clean) == ";"  # noqa: SLF001
    assert pm.detect_csv_delimiter(BOM + "activity_id,unknown\nA1,x") == ","  # noqa: SLF001
    assert pm.detect_csv_delimiter('"note;\nline 2",activity_id,activity_name,volume,measurement\n1,A1,N1,1,m') == ","  # noqa: SLF001
    assert pm.detect_csv_delimiter('activity_id,"activity\nname",volume,measurement\nA1,N1,1,m') == ","  # noqa: SLF001
    assert value_error(broken_tail, ";")[0] == E_ROW_WIDTH and value_error('A1;"unclosed', ";")[0] == E_ROW_WIDTH


def test_the_size_bounds_are_enforced_and_have_the_documented_values():
    assert value_error("x" * (MAX_CONTENT_CHARS + 1), "auto")[0] == E_LIMIT_CONTENT
    assert value_error(table([row(activity_id=f"A{i}", volume="1") for i in range(MAX_ROWS + 1)]), ";")[0] == E_LIMIT_ROWS
    assert len(parse(table([row(activity_id=f"A{i}", volume="1") for i in range(MAX_ROWS)]), ";")[0]) == MAX_ROWS
    header = ";".join(["activity_id", "activity_name", "volume", "measurement"] + [f"c{i}" for i in range(MAX_COLS)])
    assert value_error(header + "\n" + ";".join(["v"] * (MAX_COLS + 4)), ";")[0] in (E_LIMIT_COLS, E_HEADER_UNKNOWN)
    assert (
        MAX_COLS,
        MAX_CONTENT_CHARS,
        MAX_ROWS,
        MAX_CELL_CHARS,
        MAX_STRUCTURE_ITEMS,
        MAX_EDGES_PER_ROW,
        MAX_NESTED_DEPTH,
    ) == (16, 200000, 2000, 16000, 64, 64, 3)
    code, text, _ = value_error(f"activity_id;activity_name;volume;{'x' * (MAX_CELL_CHARS + 1)}\nA1;N1;1;m", ";")
    assert code == E_LIMIT_CELL and "row" not in text
    big = "y" * (MAX_CELL_CHARS + 1)
    code, text, _ = value_error(table([f"A1;{big};1;m"]), ";")
    assert code == E_LIMIT_CELL and "row 1" in text and big[:32] not in text
    cell = quoted_json([[f"C{i}", f"N{i}", 1, i] for i in range(MAX_STRUCTURE_ITEMS + 1)])
    assert value_error(HEADER_FULL + f"\nA1;N1;1;m;{cell};;", ";")[0] == E_LIMIT_NESTED
    cell = quoted_json([[f"P{i}", "FS", 0] for i in range(MAX_EDGES_PER_ROW + 1)])
    assert value_error(HEADER_FULL + f"\nA1;N1;1;m;;{cell};", ";")[0] == E_LIMIT_NESTED


def test_nested_cells_are_json_or_python_literals_with_a_depth_limit():
    assert parse(HEADER_FULL + "\nA1;N1;1;m;\"[('C1', 'N1', 1, 2)]\";;", ";")[0][0].structure == [("C1", "N1", 1, 2)]
    assert value_error(HEADER_FULL + "\nA1;N1;1;m;not-json-nor-python;;", ";")[0] == E_NESTED_INVALID
    assert value_error(HEADER_FULL + "\nA1;N1;1;m;" + quoted("[[[[1]]]]") + ";;", ";")[0] == E_LIMIT_NESTED
    pm._check_depth([["a"], ["b"]], 1, 1)  # noqa: SLF001
    with pytest.raises(ValueError) as too_deep:
        pm._check_depth([[[["too-deep"]]]], 1, 1)  # noqa: SLF001
    assert code_of(too_deep.value) == E_LIMIT_NESTED
    assert value_error(HEADER_FULL + "\nA1;N1;1;m;" + quoted("{1, 2}") + ";;", ";")[0] == E_NESTED_INVALID


def test_structure_and_edge_cells_have_a_fixed_shape():
    assert parse(HEADER_FULL + "\nA1;N1;1;m;;;", ";")[0][0].structure == []
    one_item = quoted_json([["C1", "N1", 2, 3]])
    assert parse(HEADER_FULL + f"\nA1;N1;1;m;{one_item};;", ";")[0][0].structure == [("C1", "N1", 2, 3)]
    for bad in (
        '{"not": "a-list"}',
        '[["only", "three", 1]]',
        '[["", "N", 1, 2]]',
        '[["C", "", 1, 2]]',
        '[["C", "N", true, 2]]',
        '[["C", "N", 1.5, 2]]',
    ):
        assert value_error(HEADER_FULL + f"\nA1;N1;1;m;{quoted(bad)};;", ";")[0] == E_STRUCTURE_INVALID
    assert parse(HEADER_FULL + "\nA1;N1;1;m;;;", ";")[0][0].edges == []
    every_type = quoted_json([["P1", "FS", 0], ["P2", "SS", 1], ["P3", "FF", -1]])
    rows, _ = parse(HEADER_FULL + f"\nA1;N1;1;m;;{every_type};", ";")
    assert ("P3", "FF", -1) in rows[0].edges
    sf_edge = quoted_json([["P4", "SF", 2]])
    with pytest.raises(ValueError, match="SF dependency is not supported by planning"):
        parse(HEADER_FULL + f"\nA1;N1;1;m;;{sf_edge};", ";")
    for bad in (
        '{"not": "a-list"}',
        '[["P1", "FS"]]',
        '[["", "FS", 0]]',
        '[["P1", "XX", 0]]',
        '[["P1", "FS", "0"]]',
        '[["P1", "FS", true]]',
        '[["P1", "fs", 0]]',
    ):
        assert value_error(HEADER_FULL + f"\nA1;N1;1;m;;{quoted(bad)};", ";")[0] == E_EDGE_INVALID


def test_the_granular_unit_cell_is_an_object_or_a_list_of_four():
    assert parse(HEADER_FULL + "\nA1;N1;1;m;;;   ", ";")[0][0].granular_unit is None
    for payload, category in (
        (json.dumps({"code": "c", "name": "n", "measurement": "m"}), ""),
        (json.dumps({"code": "c", "name": "n", "measurement": "m", "category": None}), ""),
        (json.dumps({"code": "c", "name": "n", "measurement": "m", "category": "k"}), "k"),
        (json.dumps(["c", "n", "m", "k"]), "k"),
        (json.dumps(["c", "n", "m", None]), ""),
    ):
        assert parse(HEADER_FULL + f"\nA1;N1;1;m;;;{quoted(payload)}", ";")[0][0].granular_unit.category == category
    for bad in (
        '{"code": "c", "name": "n", "measurement": "m", "extra": 1}',
        '{"code": "", "name": "n", "measurement": "m"}',
        '{"code": "c", "name": "n"}',
        '["c", "n", "m"]',
        '"just-a-string"',
        "123",
    ):
        assert value_error(HEADER_FULL + f"\nA1;N1;1;m;;;{quoted(bad)}", ";")[0] == E_GRANULAR_UNIT_INVALID


def test_all_seven_columns_with_an_edge_and_a_multiline_name():
    structure = [["C1", "S1", 1, 1]]
    edges = [["A0", "FS", 0]]
    granular = {"code": "g", "name": "n", "measurement": "m"}
    cells = ";".join(quoted_json(value) for value in (structure, edges, granular))
    rows, dialect = parse(HEADER_FULL + f"\nA1;N1;2.5;pcs;{cells}", ";")
    assert dialect == ";" and rows[0].volume == 2.5
    assert rows[0].structure == [("C1", "S1", 1, 1)] and rows[0].edges == [("A0", "FS", 0)]
    assert rows[0].granular_unit.code == "g"
    rows, _ = parse(HEADER + '\nA1;"line1\nline2";1;m', ";")
    assert len(rows) == 1 and rows[0].activity_name == "line1\nline2"
