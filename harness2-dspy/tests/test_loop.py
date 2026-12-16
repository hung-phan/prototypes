"""The Harness2 loop, offline: DummyLM answers every call, so no model and no spend."""

import json

import dspy
import pytest
from dspy.utils import DummyLM

from harness2_dspy import loop

# every LM call gets the same superset reply; each signature parses the fields it needs
REPLY = {
    "next_thought": "done",
    "reasoning": "r",
    "tool_calls": json.dumps(
        {"tool_calls": [{"name": "submit", "args": {"answer": 1.0}}]}
    ),
    "answer": "1.0",
    "new_instructions": "Use sum_amounts with dedupe_by_txn_id=True.",
    "tools": '["sum_amounts", "not_a_tool"]',
    "best": "A",
    "lesson": "When rows repeat, dedupe first.",
}


@pytest.fixture
def chat_adapter():
    """main() calls dspy.configure, which a dspy.context would shadow - so the adapter
    has to be global for that test, and restored after it."""
    adapter = dspy.ChatAdapter()
    dspy.configure(adapter=adapter)
    yield adapter
    dspy.configure(lm=None, adapter=None)


@pytest.fixture
def dummy():
    # pin the format DummyLM writes; newer DSPy may default to another adapter
    adapter = dspy.ChatAdapter()
    lm = DummyLM([REPLY] * 400, adapter=adapter)

    with dspy.context(lm=lm, adapter=adapter):
        yield lm


@pytest.mark.parametrize("task_id", list(loop.TASKS))
def test_the_gold_answer_is_what_the_dedupe_tool_computes(task_id):
    task = loop.TASKS[task_id]

    assert loop.sum_amounts(task_id, task["sign"], dedupe_by_txn_id=True).startswith(
        f"{task['gold']} "
    )


@pytest.mark.parametrize("task_id", list(loop.TASKS))
def test_every_ledger_has_duplicates_to_catch(task_id):
    """Without duplicates the naive sum is right and the loop has nothing to fix."""
    assert not loop.count_duplicates(task_id).startswith("0 ")
    naive = loop.sum_amounts(task_id, loop.TASKS[task_id]["sign"])

    assert not naive.startswith(f"{loop.TASKS[task_id]['gold']} ")


def test_read_ledger_returns_the_csv():
    assert loop.read_ledger("ledger-1").startswith("txn_id,amount")


def test_one_step_adopts_only_tools_from_the_menu(monkeypatch, dummy):
    # the selector always answers "A", so pin the blind shuffle: reversed, "A" is the
    # composed final harness rather than whichever entry a random shuffle put first
    monkeypatch.setattr(loop.random, "shuffle", lambda pool: pool.reverse())

    result = loop.h2_step(loop.BASE, "ledger-1", [], dummy)

    assert result["adopted"]["tools"] == ["sum_amounts"], "not_a_tool must be dropped"
    assert result["delivered"] == 1.0
    assert result["lesson"] == "When rows repeat, dedupe first."


def test_a_proposal_with_no_valid_tool_keeps_the_current_harness():
    out = dspy.Prediction(new_instructions="anything", tools=["not_a_tool"])

    assert loop._valid(out, loop.BASE) == loop.BASE
    assert loop._valid(out, loop.BASE) is not loop.BASE, "a copy, never the base itself"


def test_a_crashed_run_is_recorded_rather_than_raised(monkeypatch):
    def explode(**_):
        raise RuntimeError("provider down")

    monkeypatch.setattr(dspy.ReAct, "__call__", lambda self, **kw: explode(**kw))

    run = loop.rollout(loop.BASE, "ledger-1")

    assert run["answer"] is None
    assert "provider down" in run["trajectory"]


def test_every_rollout_failing_names_the_cause(monkeypatch, dummy):
    """The original bug: an empty pool raised IndexError and hid why every run failed."""
    monkeypatch.setattr(
        loop, "rollout", lambda h, tid: {"answer": None, "trajectory": "RUN FAILED: boom"}
    )

    with pytest.raises(RuntimeError, match="boom"):
        loop.h2_step(loop.BASE, "ledger-1", [], dummy)


def test_main_runs_every_task_and_writes_the_library(
    monkeypatch, tmp_path, capsys, chat_adapter
):
    built: list[dict] = []

    def fake_lm(model, **kwargs):
        built.append({"model": model, **kwargs})

        return DummyLM([REPLY] * 400, adapter=chat_adapter)

    monkeypatch.setattr(dspy, "LM", fake_lm)
    library = tmp_path / "library" / "accounting.json"

    loop.main(["--lm", "agent-model", "--library", str(library)])

    entries = json.loads(library.read_text())["entries"]
    printed = capsys.readouterr().out

    assert [e["task"] for e in entries] == list(loop.TASKS)
    assert printed.count("delivered=") == len(loop.TASKS)
    # the agent sends no temperature: Bedrock Claude rejects anything but 1
    assert built[0] == {"model": "agent-model", "temperature": None}
    assert built[1]["model"] == "agent-model", "the improver defaults to --lm"


def test_each_task_starts_from_base_and_sees_earlier_entries_as_examples(
    monkeypatch, tmp_path
):
    """The overfit fix: task 1's adopted wording must not become task 2's base."""
    seen: list[tuple[dict, list[str]]] = []

    def fake_step(harness, task_id, lessons, improver, k=1, known=None):
        seen.append((harness, list(lessons)))

        return {
            "base_answer": 0.0,
            "delivered": 0.0,
            "adopted_label": "inv",
            "adopted": {"instructions": f"tuned for {task_id}", "tools": ["sum_amounts"]},
            "lesson": "",
        }

    monkeypatch.setattr(loop, "h2_step", fake_step)
    monkeypatch.setattr(dspy, "LM", lambda model, **kwargs: None)

    loop.main(["--lm", "m", "--library", str(tmp_path / "lib.json")])

    assert all(harness is loop.BASE for harness, _ in seen)
    assert [len(lessons) for _, lessons in seen] == [0, 1, 2]
    assert "tuned for ledger-1" in seen[1][1][0]


def test_an_existing_library_is_read_before_the_first_task(monkeypatch, tmp_path):
    path = tmp_path / "lib.json"
    path.write_text(json.dumps({"entries": [{"task": "earlier", "lesson": "x"}]}))
    first_lessons: list[list[str]] = []

    def fake_step(harness, task_id, lessons, improver, k=1, known=None):
        first_lessons.append(list(lessons))

        return {
            "base_answer": None,
            "delivered": None,
            "adopted_label": "base",
            "adopted": harness,
            "lesson": "",
        }

    monkeypatch.setattr(loop, "h2_step", fake_step)
    monkeypatch.setattr(dspy, "LM", lambda model, **kwargs: None)

    loop.main(["--lm", "m", "--library", str(path)])

    assert "earlier" in first_lessons[0][0]
    assert not loop._correct(None, 1.0), "a missing answer is never correct"


LARGE = loop.build_tasks(6, 300)


@pytest.mark.parametrize("task_id", list(LARGE))
def test_large_ledgers_still_punish_skipping_the_dedupe(monkeypatch, task_id):
    """The experiment ledgers have to keep the property the toy ones have: summing
    without deduplicating gives the wrong answer, for every question type."""
    monkeypatch.setattr(loop, "TASKS", LARGE)
    task = LARGE[task_id]

    assert task["ledger"].count("\n") - 1 == 300 + 75, "300 unique rows plus 75 repeats"
    assert loop.sum_amounts(task_id, task["sign"], dedupe_by_txn_id=True).startswith(
        f"{task['gold']} "
    )
    assert not loop.sum_amounts(task_id, task["sign"]).startswith(f"{task['gold']} ")


def test_tasks_cycle_through_the_three_questions():
    signs = [task["sign"] for task in loop.build_tasks(6).values()]

    assert signs == ["all", "negative", "positive"] * 2


def test_main_sizes_the_run_and_prints_a_score(monkeypatch, tmp_path, capsys):
    def fake_step(harness, task_id, lessons, improver, k=1, known=None):
        gold = loop.TASKS[task_id]["gold"]

        return {
            "base_answer": 0.0,  # wrong
            "delivered": gold,  # right
            "adopted_label": "final",
            "adopted": harness,
            "lesson": "",
        }

    monkeypatch.setattr(loop, "h2_step", fake_step)
    monkeypatch.setattr(dspy, "LM", lambda model, **kwargs: None)

    try:
        loop.main(
            [
                "--lm",
                "m",
                "--tasks",
                "4",
                "--rows",
                "40",
                "--library",
                str(tmp_path / "lib.json"),
            ]
        )
        assert len(loop.TASKS) == 4
    finally:
        loop.TASKS.clear()
        loop.TASKS.update(loop.build_tasks())

    assert "base 0/4 correct, delivered 4/4 correct" in capsys.readouterr().out


def test_menu_narrows_what_the_improvers_can_enable(monkeypatch, tmp_path):
    offered: list[set[str]] = []

    def fake_step(harness, task_id, lessons, improver, k=1, known=None):
        offered.append(set(loop.TOOL_MENU))

        return {
            "base_answer": None,
            "delivered": None,
            "adopted_label": "base",
            "adopted": harness,
            "lesson": "",
        }

    monkeypatch.setattr(loop, "h2_step", fake_step)
    monkeypatch.setattr(dspy, "LM", lambda model, **kwargs: None)

    try:
        loop.main(
            [
                "--lm",
                "m",
                "--menu",
                "read_ledger, count_duplicates",
                "--library",
                str(tmp_path / "lib.json"),
            ]
        )
    finally:
        loop.TOOL_MENU.clear()
        loop.TOOL_MENU.update(loop.ALL_TOOLS)

    assert offered == [{"read_ledger", "count_duplicates"}] * len(loop.TASKS)


@pytest.mark.parametrize("menu", ["sum_amounts", "read_ledger,not_a_tool"])
def test_menu_rejects_a_set_the_base_harness_cannot_run(menu):
    with pytest.raises(SystemExit):
        loop.main(["--lm", "m", "--menu", menu])


def test_the_reflector_is_shown_the_lessons_the_library_already_holds(
    monkeypatch, tmp_path
):
    """Without them it rewrote one lesson six ways across six tasks."""
    seen: list[list[str]] = []

    def fake_step(harness, task_id, lessons, improver, k=1, known=None):
        seen.append(list(known or []))

        return {
            "base_answer": None,
            "delivered": None,
            "adopted_label": "base",
            "adopted": harness,
            "lesson": f"When {task_id} repeats rows, dedupe first.",
        }

    monkeypatch.setattr(loop, "h2_step", fake_step)
    monkeypatch.setattr(dspy, "LM", lambda model, **kwargs: None)

    loop.main(["--lm", "m", "--library", str(tmp_path / "lib.json")])

    assert [len(known) for known in seen] == [0, 1, 2]
    assert seen[2][0].startswith("When ledger-1"), "earliest lesson first"


def test_a_lesson_repeated_verbatim_is_not_stored_again(monkeypatch, tmp_path):
    def fake_step(harness, task_id, lessons, improver, k=1, known=None):
        return {
            "base_answer": None,
            "delivered": None,
            "adopted_label": "base",
            "adopted": harness,
            # differs only in case and spacing from the first task's lesson
            "lesson": "When rows repeat, dedupe first."
            if task_id == "ledger-1"
            else "  when ROWS repeat,   dedupe first. ",
        }

    monkeypatch.setattr(loop, "h2_step", fake_step)
    monkeypatch.setattr(dspy, "LM", lambda model, **kwargs: None)
    path = tmp_path / "lib.json"

    loop.main(["--lm", "m", "--library", str(path)])

    stored = [entry["lesson"] for entry in json.loads(path.read_text())["entries"]]

    assert stored == ["When rows repeat, dedupe first.", "", ""]


def test_the_known_lessons_reach_the_reflect_call(monkeypatch, dummy):
    """The one place a paraphrase can be judged is the reflector's own prompt."""
    received: dict = {}
    real_predict = dspy.Predict

    class Spy(real_predict):
        def __call__(self, **kwargs):
            if "known" in kwargs:
                received.update(kwargs)

            return super().__call__(**kwargs)

    monkeypatch.setattr(dspy, "Predict", Spy)

    loop.h2_step(loop.BASE, "ledger-1", [], dummy, known=["When X, do Y."])

    assert received["known"] == ["When X, do Y."]
