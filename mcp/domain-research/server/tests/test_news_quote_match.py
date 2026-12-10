from app.news.quote_match import match_text, matchable_quotes


def test_rendered_quote_matches_markdown_link_text():
    source = "in the early hours of the [Artemis II](https://www.nasa.gov/a) mission."
    quote = "in the early hours of the Artemis II mission."

    assert match_text(quote) in match_text(source)


def test_quote_matches_when_extraction_dropped_the_space_after_a_link():
    source = (
        "The [Orion](https://www.nasa.gov/o)spacecraft’s SAWs "
        "([solar arrays wings](https://www.nasa.gov/w)) have fully deployed"
    )
    quote = "The Orion spacecraft's SAWs (solar arrays wings) have fully deployed"

    assert match_text(quote) in match_text(source)


def test_quote_matches_across_a_link_with_parentheses_in_its_target_and_title():
    source = (
        "200 [баз данных](/index.php/%D0%91%D0%94 \"БД\") и [цифровых двойников]"
        "(/index.php/Статья:Цифровой_двойник_(Digital_Twin,_DTO) "
        '"Цифровой двойник (Digital Twin, DTO)"). Таким образом, ИИ-помощник'
    )
    quote = "200 баз данных и цифровых двойников. Таким образом, ИИ-помощник"

    assert match_text(quote) in match_text(source)


def test_link_target_with_spaces_is_still_removed():
    source = "see [the report](https://example.com/a b) today"

    assert match_text(source) == match_text("see the report today")


def test_typographic_quotes_emphasis_and_spacing_do_not_block_a_match():
    source = "The **Orion** spacecraft’s  SAWs\nhave fully deployed"
    quote = "The Orion spacecraft's SAWs have fully deployed"

    assert match_text(quote) in match_text(source)


def test_invented_quote_still_does_not_match():
    source = "Field trial improved oil recovery."

    assert match_text("Field trial doubled oil recovery.") not in match_text(source)


def test_all_citation_quotes_are_normalized_and_keep_the_shown_text():
    decisions = {
        "publications": [{"reason": "a  b", "evidence": [{"quote": "x’ y"}]}],
        "events": [{"companies": [{"quote": "[A](u)  B"}]}],
    }

    matched, sources = matchable_quotes(
        decisions, {"s": {"text": "[A](u) B", "url": "u"}}
    )

    assert matched["publications"][0] == {
        "reason": "a  b",
        "evidence": [{"quote": "x'y", "shown_quote": "x’ y"}],
    }
    assert matched["events"][0]["companies"][0]["quote"] == "AB"
    assert sources == {"s": {"text": "AB", "url": "u", "match_title": ""}}
    assert decisions["publications"][0]["evidence"][0]["quote"] == "x’ y"


def test_saved_title_is_matchable_apart_from_text():
    _, sources = matchable_quotes(
        {"publications": [], "events": []},
        {"s": {"title": "Artemis II Podcast", "text": "Episode list."}},
    )

    assert sources["s"]["text"] == "Episodelist."
    assert sources["s"]["match_title"] == "ArtemisIIPodcast"
