
import threading
import time as wall_time
from types import SimpleNamespace

import pytest

from conftest import SETTINGS, ScriptedJev
from semantic_mapping_adapter import graph_mapping


def many_works(project_graph, count):
    project_graph["works"] = [{**project_graph["works"][0], "id": f"W{i}", "edges": []} for i in range(count)]
    return project_graph


def test_chooser_sees_full_context_unit_category_and_a_none_option(project_graph, map_graph):
    jev = ScriptedJev()
    map_graph(project_graph, jev)
    call = jev.calls[1]
    assert "Колонны" in call.query and "m3" in call.query and "Месторождение > Насосная > Конструкции" in call.query
    assert list(call.options) == ["c1", "c2", "none"]
    assert "unit: m3" in call.options["c1"] and "category: Бетонные работы" in call.options["c1"]
    assert len(jev.calls) == 2  # one call per work


def test_none_answer_leaves_the_work_unmapped_and_blocks_planning(project_graph, map_graph):
    result = map_graph(project_graph, ScriptedJev("none", 0.95))
    assert result.planning_csv is None
    assert [(d.work_id, d.code) for d in result.diagnostics] == [("W1", "E_GRAPH_UNMAPPED"), ("W2", "E_GRAPH_UNMAPPED")]
    assert result.mapped_works[0].standard_code is None and result.mapped_works[0].confidence == 0.95


def test_low_confidence_is_ambiguous_and_the_threshold_is_inclusive(project_graph, map_graph):
    result = map_graph(project_graph, ScriptedJev("c1", 0.4))
    assert result.planning_csv is None and {d.code for d in result.diagnostics} == {"E_GRAPH_AMBIGUOUS"}
    assert result.mapped_works[0].confidence == 0.4
    at_threshold = map_graph(project_graph, ScriptedJev("c1", 0.85))
    assert at_threshold.planning_csv is not None and at_threshold.diagnostics == []


class Failing(ScriptedJev):
    """Fails on the listed calls (1-based)."""

    def __init__(self, calls):
        super().__init__("c1")
        self.failing = calls

    def choose(self, *args, **kwargs):
        result = super().choose(*args, **kwargs)
        if len(self.calls) in self.failing:
            raise ValueError("E_GRAPH_CHOICE_FAILED")
        return result


def test_one_failed_choice_leaves_that_work_for_review_and_not_the_whole_project(project_graph, map_graph):
    result = map_graph(many_works(project_graph, 5), Failing({3}))
    (diagnostic,) = result.diagnostics
    assert (diagnostic.code, diagnostic.work_id) == ("E_GRAPH_UNMAPPED", "W2") and "unavailable" in diagnostic.message
    assert result.planning_csv is None, "a work without a standard blocks the table, as any unmapped work does"
    assert [w.standard_code is not None for w in result.mapped_works] == [True, True, False, True, True]


def test_failures_in_a_row_are_an_outage_and_end_the_mapping(project_graph, map_graph):
    jev = Failing(set(range(1, 11)))
    with pytest.raises(RuntimeError, match="^E_GRAPH_MAPPING_FAILED$"):
        map_graph(many_works(project_graph, 10), jev)
    assert len(jev.calls) == 3, "it stops at the limit instead of asking Jev about every remaining work"


def test_an_invalid_answer_is_a_failed_choice_too(project_graph, map_graph):
    result = map_graph(many_works(project_graph, 2), ScriptedJev("c9"))
    assert [d.code for d in result.diagnostics] == ["E_GRAPH_UNMAPPED"] * 2 and result.planning_csv is None


def test_a_success_between_failures_resets_the_count(project_graph, map_graph):
    result = map_graph(many_works(project_graph, 8), Failing({1, 3, 5, 7}))
    assert len([d for d in result.diagnostics if d.code == "E_GRAPH_UNMAPPED"]) == 4


def test_works_after_the_projects_time_budget_stay_unmapped_without_a_call(project_graph, map_graph):
    jev = ScriptedJev()
    settings = SimpleNamespace(**{**vars(SETTINGS), "jev_total_seconds": 0.0})
    result = map_graph(many_works(project_graph, 4), jev, settings=settings)
    assert jev.calls == []
    assert [d.message for d in result.diagnostics] == [graph_mapping.CHOICE_OUT_OF_TIME] * 4
    assert result.planning_csv is None


@pytest.mark.parametrize("given,expected", [(None, 110.0), (105.0, 105.0)])
def test_every_choice_gets_the_callers_deadline_or_the_settings_budget(
    project_graph, map_graph, monkeypatch, given, expected
):
    monkeypatch.setattr(graph_mapping, "time", SimpleNamespace(monotonic=lambda: 100.0))
    jev = ScriptedJev()
    settings = SimpleNamespace(**{**vars(SETTINGS), "jev_total_seconds": 10})
    map_graph(project_graph, jev, settings=settings, deadline=given)
    assert [call.deadline for call in jev.calls] == [expected] * 2


def test_a_choice_cut_by_the_end_of_the_budget_is_out_of_time_not_a_jev_outage(project_graph, map_graph, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(graph_mapping, "time", SimpleNamespace(monotonic=lambda: now[0]))

    class FailsThenRunsOut(Failing):
        def choose(self, *args, deadline=None, **kwargs):
            if len(self.calls) == 3:
                now[0] = deadline
            return super().choose(*args, deadline=deadline, **kwargs)

    jev = FailsThenRunsOut({2, 3, 4})
    result = map_graph(many_works(project_graph, 6), jev, deadline=110.0)
    assert len(jev.calls) == 4
    assert result.mapped_works[0].standard_code == "T1"
    messages = [item.message for item in result.diagnostics]
    assert messages == [graph_mapping.CHOICE_UNAVAILABLE] * 2 + [graph_mapping.CHOICE_OUT_OF_TIME] * 3
    assert result.planning_csv is None


def test_deadline_with_failures_and_zero_mapped_works_is_an_outage(project_graph, map_graph, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(graph_mapping, "time", SimpleNamespace(monotonic=lambda: now[0]))

    class FailsUntilDeadline(Failing):
        def choose(self, *args, deadline=None, **kwargs):
            if len(self.calls) == 2:
                now[0] = deadline
            return super().choose(*args, deadline=deadline, **kwargs)

    with pytest.raises(RuntimeError, match="^E_GRAPH_MAPPING_FAILED$"):
        map_graph(many_works(project_graph, 5), FailsUntilDeadline({1, 2, 3}), deadline=110.0)


def test_canary_blocks_parallel_burst_on_outage_and_windows_preserve_work_order(project_graph, map_graph):
    parallel = SimpleNamespace(**{**vars(SETTINGS), "jev_concurrency": 4})
    dead = Failing(set(range(1, 11)))
    with pytest.raises(RuntimeError, match="^E_GRAPH_MAPPING_FAILED$"):
        map_graph(many_works(project_graph, 10), dead, settings=parallel)
    assert len(dead.calls) == 3

    lock = threading.Lock()
    active = peak = 0

    class ConcurrentJev(ScriptedJev):
        def choose(self, query, options, instructions, deadline=None):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                wall_time.sleep(0.02)
                return super().choose(query, options, instructions, deadline=deadline)
            finally:
                with lock:
                    active -= 1

    result = map_graph(many_works(project_graph, 6), ConcurrentJev(), settings=parallel)
    assert [entry.work_id for entry in result.mapped_works] == [f"W{i}" for i in range(6)]
    assert [entry.standard_code for entry in result.mapped_works] == ["T1"] * 6
    assert 2 <= peak <= 4
