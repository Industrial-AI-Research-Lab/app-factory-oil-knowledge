"""Service failure contracts for works-csv MCP: domain errors pass through, unexpected ones become E_INTERNAL, and
bool and non-finite values are rejected with a position. Static only."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))

import works_csv_adapter.service as svc  # noqa: E402
from works_csv_adapter.config import E_DELIMITER_INVALID, E_INTERNAL, E_VOLUME_NON_FINITE, W_FORMULA_QUOTED  # noqa: E402
from service_support import HDR, _cells, _is_internal, _row, patch_service_module  # noqa: E402

def test_normalize_domain_passthrough_identity(monkeypatch):
    err = ValueError(f"{E_VOLUME_NON_FINITE}: row 1: non-finite volume")
    monkeypatch.setattr(svc, "parse_csv_content", lambda c, delimiter="auto": (_ for _ in ()).throw(err))
    with pytest.raises(ValueError) as e:
        svc.works_csv_normalize_inline("x")
    assert e.value is err and not isinstance(e.value, RuntimeError)


def test_normalize_unexpected_to_internal(monkeypatch):
    class Sub(ValueError):
        pass

    monkeypatch.setattr(
        svc, "parse_csv_content", lambda c, delimiter="auto": (_ for _ in ()).throw(Sub("leak SECRET-1"))
    )
    with pytest.raises(RuntimeError, match=E_INTERNAL) as e:
        svc.works_csv_normalize_inline("x")
    _is_internal(e, "SECRET-1")
    monkeypatch.setattr(
        svc, "parse_csv_content", lambda c, delimiter="auto": (_ for _ in ()).throw(RuntimeError("boom SECRET-2"))
    )
    with pytest.raises(RuntimeError, match=E_INTERNAL) as e2:
        svc.works_csv_normalize_inline("x")
    _is_internal(e2, "SECRET-2")


def test_write_unexpected_to_internal(monkeypatch):
    patch_service_module(monkeypatch, "json", dumps=lambda *a, **k: (_ for _ in ()).throw(ValueError("json leak SECRET-3")))
    with pytest.raises(RuntimeError, match=E_INTERNAL) as e:
        svc.works_csv_write_normalized([_row(structure=[("S1", "n", 1, 0)])], spreadsheet_safe=True)
    _is_internal(e, "SECRET-3")
    patch_service_module(monkeypatch, "json", dumps=lambda *a, **k: (_ for _ in ()).throw(TypeError("type leak SECRET-4")))
    with pytest.raises(RuntimeError, match=E_INTERNAL) as e:
        svc.works_csv_write_normalized([_row()], spreadsheet_safe=True)
    _is_internal(e, "SECRET-4")
    patch_service_module(monkeypatch, "json", dumps=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rt leak SECRET-5")))
    with pytest.raises(RuntimeError, match=E_INTERNAL) as e:
        svc.works_csv_write_normalized([_row()], spreadsheet_safe=True)
    _is_internal(e, "SECRET-5")

    class PL(ValueError):
        pass

    monkeypatch.undo()
    monkeypatch.setattr(svc, "CsvWarning", lambda *a, **k: (_ for _ in ()).throw(PL("1 validation error SECRET-6")))
    with pytest.raises(RuntimeError, match=E_INTERNAL) as e:
        svc.works_csv_write_normalized([_row(activity_name="=evil")], spreadsheet_safe=True)
    _is_internal(e, "SECRET-6")


def test_write_result_build_to_internal(monkeypatch):
    monkeypatch.setattr(svc, "WriteResult", lambda **k: (_ for _ in ()).throw(ValueError("result leak SECRET-7")))
    with pytest.raises(RuntimeError, match=E_INTERNAL) as e:
        svc.works_csv_write_normalized([_row()])
    _is_internal(e, "SECRET-7")


def test_write_domain_preserved():
    with pytest.raises(ValueError, match=E_DELIMITER_INVALID):
        svc.works_csv_write_normalized([], delimiter="|")
    try:
        svc.works_csv_write_normalized([], delimiter="|")
    except RuntimeError:
        pytest.fail("domain E_DELIMITER_INVALID must stay ValueError")
    except ValueError as e:
        assert str(e).startswith(E_DELIMITER_INVALID)


def test_download_domain_errors_pass_through_orchestrator(monkeypatch):
    """Download CsvDomainError (a ValueError subclass) must keep its code."""
    from works_csv_adapter.config import E_URL_FORBIDDEN
    from works_csv_adapter.errors import domain_error
    from works_csv_adapter.models import DownloadRequest

    def boom(request, *, environ=None, http_client=None, s3_client=None, deadline=None):
        assert deadline is not None
        raise domain_error(E_URL_FORBIDDEN, "host not allowlisted")

    monkeypatch.setattr(svc, "download_csv", boom)
    with pytest.raises(ValueError) as e:
        svc.works_csv_download_normalize_upload(DownloadRequest(csv_url="https://x.invalid/a.csv"), http_client=object())
    assert str(e.value).split(":")[0] == E_URL_FORBIDDEN
    assert not isinstance(e.value, RuntimeError)


def test_deadline_passing_during_upload_still_returns_the_written_object(monkeypatch):
    from works_csv_adapter.models import DownloadRequest

    clock = [0.0]
    downloaded = SimpleNamespace(content=",".join(HDR) + "\nA1,Dig,1,m3,,,\n", encoding="utf-8-sig")

    def upload(content, *, environ=None, s3_client=None):
        clock[0] = 100.0
        return "s3://results/out.csv"

    monkeypatch.setattr(svc.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(svc, "download_csv", lambda request, **kwargs: downloaded)
    monkeypatch.setattr(svc, "upload_normalized_csv", upload)

    result = svc.works_csv_download_normalize_upload(
        DownloadRequest(csv_url="https://x.invalid/a.csv"), http_client=object(), deadline=10.0
    )

    assert result.csv_url == "s3://results/out.csv"


@pytest.mark.parametrize("bad", [True, False])
def test_row_volume_rejects_bool(bad):
    with pytest.raises(Exception, match="bool"):
        _row(volume=bad)


@pytest.mark.parametrize("bad", [[["c", "n", True, 0]], [["p", "FS", True]]])
def test_row_nested_rejects_bool(bad):
    field = "structure" if len(bad[0]) == 4 else "edges"
    with pytest.raises(Exception, match="bool"):
        _row(**{field: bad})


@pytest.mark.parametrize("c", ["\n=SUM(A1)", "\u00a0=cmd", "\ufeff%pct", "\n+5"])
def test_write_hidden_whitespace_end_to_end(c):
    o = svc.works_csv_write_normalized([_row(activity_name=c)], spreadsheet_safe=True)
    assert _cells(o.content)[1][1] == "'" + c
    assert len(o.warnings) == 1 and o.warnings[0].code == W_FORMULA_QUOTED


@pytest.mark.parametrize(
    "field,value",
    [
        ("structure", [(True, "N", 1, 2)]),
        ("structure", [("C", True, 1, 2)]),
        ("structure", True),
        ("edges", [("P1", True, 0)]),
        ("edges", True),
    ],
)
def test_row_nested_bool_positions_rejected(field, value):
    with pytest.raises(Exception, match="bool"):
        _row(**{field: value})
