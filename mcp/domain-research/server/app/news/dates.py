from __future__ import annotations

from ..errors import ToolFailure
from ..search_evidence import saved_search_evidence, verify_search_evidence

SEARCH_DATE_LIMITATION = (
    "Дата публикации взята из метаданных поиска, а не со страницы; надёжность ниже."
)


def publication_dates(
    sources: dict[str, dict], critique: dict, decisions: dict, signing_key: str | bytes
) -> dict[str, dict]:
    assessments = critique["date_assessments"]
    identifiers = [item["source_id"] for item in assessments]
    if not set(identifiers).issubset(sources):
        raise ToolFailure(
            "NEWS_CRITIQUE_INVALID", "Date assessment references an unknown source"
        )
    included = {
        item["source_id"]
        for item in decisions["publications"]
        if item["decision"] == "include"
    }
    accepted = {
        item["source_id"]
        for item in critique["date_assessments"]
        if item["assessment"] == "accepted"
    }
    result = {}
    for source_id, source in sources.items():
        evidence = saved_search_evidence(source)
        if evidence is not None:
            verify_search_evidence(evidence, signing_key)
        page = source["published_date"]
        search = source.get("search_published_date")
        use_search = page is None and search is not None and source_id in accepted
        conflict = page is not None and search is not None and page != search
        if source_id in included:
            if conflict:
                raise ToolFailure(
                    "NEWS_DATE_CONFLICT", "Extract and Search dates disagree"
                )
            if page is None and search is not None and not use_search:
                raise ToolFailure(
                    "NEWS_DATE_UNCONFIRMED",
                    "Search-only date requires reviewer acceptance",
                )
        if conflict:
            page = None
        result[source_id] = {
            "search_published_date": search,
            "selected_published_date": search if use_search else page,
            "date_basis": "search" if use_search else ("extract" if page else None),
            "date_limitation": SEARCH_DATE_LIMITATION if use_search else None,
        }
    return result
