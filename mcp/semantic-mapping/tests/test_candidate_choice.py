
import threading
import time
from types import SimpleNamespace

import pytest

from semantic_mapping_adapter.candidate_choice import E_CHOICE_AMBIGUOUS, E_CHOICE_NONE, Pick, choose_candidate
from semantic_mapping_adapter.typed_choice import ChoiceResult


def units(count, category="Concrete"):
    return [SimpleNamespace(name=f"Work {i}", measurement="m3", category=category) for i in range(1, count + 1)]


class Jev:
    """Answers with the option whose text contains `wanted`; `none` when it was not offered."""

    def __init__(self, wanted, confidence=0.95):
        self.wanted, self.confidence, self.asked = wanted, confidence, []

    def choose(self, query, options, instructions, deadline=None):
        self.asked.append(options)
        choice = next((key for key, text in options.items() if text.split(" | ")[0] in self.wanted), "none")
        return ChoiceResult(choice, self.confidence, {choice: 1.0})


def choose(jev, candidates, per_call=24):
    return choose_candidate("Pour", "m3", ["Field"], candidates, jev, 0.85, per_call)


def test_candidates_that_fit_one_call_are_asked_once():
    jev = Jev({"Work 3"})
    pick = choose(jev, units(24))
    assert (pick.unit.name, pick.confidence, pick.reject) == ("Work 3", 0.95, None)
    assert len(jev.asked) == 1 and len(jev.asked[0]) == 25


def test_more_candidates_are_asked_in_rounds_until_one_call_decides():
    jev = Jev({"Work 2", "Work 30", "Work 49"})
    pick = choose(jev, units(50))
    assert [len(options) - 1 for options in jev.asked] == [17, 17, 16, 3]
    assert pick.unit.name == "Work 2"


def test_twenty_five_candidates_split_evenly_without_a_singleton_tail():
    jev = Jev({"Work 1", "Work 25"})
    pick = choose(jev, units(25), per_call=24)
    assert [len(options) - 1 for options in jev.asked] == [13, 12, 2]
    assert pick.unit.name == "Work 1"


def test_a_single_winner_of_a_round_needs_no_further_call():
    jev = Jev({"Work 30"})
    assert choose(jev, units(50)).unit.name == "Work 30"
    assert len(jev.asked) == 3


def test_rounds_shrink_even_with_two_options_per_call():
    jev = Jev({f"Work {i}" for i in range(1, 10)})
    assert choose(jev, units(9), per_call=2).unit.name == "Work 1"


def test_none_in_every_call_leaves_the_work_unmapped():
    pick = choose(Jev(set()), units(50))
    assert (pick.unit, pick.reject) == (None, E_CHOICE_NONE)


def test_the_deciding_call_needs_the_confidence_and_the_limit_is_inclusive():
    assert choose(Jev({"Work 1"}, 0.84), units(3)).reject == E_CHOICE_AMBIGUOUS
    assert choose(Jev({"Work 1"}, 0.85), units(3)).reject is None
    assert choose(Jev({"Work 30"}, 0.4), units(50)).reject == E_CHOICE_AMBIGUOUS


def test_an_answer_outside_the_options_is_a_failed_choice():
    class Wrong(Jev):
        def choose(self, *args, **kwargs):
            return ChoiceResult("c9", 1.0, {"c9": 1.0})

    with pytest.raises(ValueError, match="E_GRAPH_CHOICE_FAILED"):
        choose(Wrong(set()), units(2))


def test_a_reference_work_without_a_category_is_offered_by_name_and_unit():
    jev = Jev({"Work 1"})
    choose(jev, units(1, category=""))
    assert jev.asked[0]["c1"] == "Work 1 | unit: m3"


@pytest.mark.parametrize("bad", [1, 0, -2, True])
def test_per_call_below_two_is_rejected(bad):
    with pytest.raises(ValueError, match="per_call"):
        choose_candidate("Pour", "m3", ["Field"], units(3), Jev({"Work 1"}), 0.85, bad)


def test_indistinguishable_candidates_return_ambiguous_in_one_round_and_across_rounds():
    candidates = [
        SimpleNamespace(code="G007", name="Backfilling", measurement="m3", category=""),
        SimpleNamespace(code="G006", name="Foundation pouring", measurement="m3", category=""),
        SimpleNamespace(code="G047", name="Backfilling", measurement="m3", category=""),
        SimpleNamespace(code="G008", name="Pipe trenching", measurement="m3", category=""),
    ]
    single_round = choose(Jev({"Backfilling"}, confidence=0.95), candidates, per_call=10)
    assert single_round == Pick(None, 0.95, E_CHOICE_AMBIGUOUS)

    class FirstRoundOnly(Jev):
        def choose(self, query, options, instructions, deadline=None):
            if len(self.asked) == 0:
                return super().choose(query, options, instructions, deadline=deadline)
            self.asked.append(dict(options))
            return ChoiceResult("none", 0.9, {"none": 0.9})

    across_rounds = choose(FirstRoundOnly({"Backfilling"}, confidence=0.95), candidates, per_call=2)
    assert across_rounds == Pick(None, 0.95, E_CHOICE_AMBIGUOUS)

    unique = choose(Jev({"Foundation pouring"}, confidence=0.95), candidates, per_call=2)
    assert unique.unit.code == "G006" and unique.reject is None


def test_parallel_chunks_preserve_deterministic_winner_order():
    lock = threading.Lock()
    rounds = []

    class OutOfOrderJev:
        def choose(self, query, options, instructions, deadline=None):
            first = options["c1"].split(" | ")[0]
            if first == "Work 1" and len(options) > 5:
                time.sleep(0.03)
            with lock:
                rounds.append(dict(options))
            return ChoiceResult("c1", 0.95, {"c1": 1.0})

    pick = choose_candidate("Pour", "m3", ["Field"], units(25), OutOfOrderJev(), 0.85, 10, max_workers=3)
    assert pick.unit.name == "Work 1"
    final_round = rounds[-1]
    assert [final_round["c1"].split(" | ")[0], final_round["c2"].split(" | ")[0], final_round["c3"].split(" | ")[0]] == [
        "Work 1",
        "Work 10",
        "Work 18",
    ]
