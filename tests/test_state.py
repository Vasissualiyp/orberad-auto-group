"""The state file, with a clock the test moves."""

from __future__ import annotations

import json
from pathlib import Path

from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import Registry

from actl_auto_group.store import State
from fakes.fleet import NOW, group

REG = Registry(groups=(group("g-demo", "Demo work"),))


class Clock:
    now = NOW

    def __call__(self) -> float:
        return self.now


def make(tmp_path: Path) -> tuple[State, Clock]:
    clock = Clock()
    return State(JsonStore(tmp_path / "state.json"), now=clock), clock


def accepted(gid: str | None = "g-demo") -> dict:
    new = None if gid else {"name": "Demo work"}
    result = {"group_id": gid, "new_group": new, "confidence": 0.9, "why": ""}
    return {"result": result, "why": "", "at": NOW}


def test_how_long_answers_last(tmp_path: Path) -> None:
    state, clock = make(tmp_path)
    state.remember("yes", accepted())
    state.remember("unsure", {"result": None, "why": "low", "at": NOW})
    state.remember("failed", {"result": None, "why": "timeout", "failed": True, "at": NOW})
    for key, ttl in (("failed", 900), ("unsure", 86400), ("yes", 30 * 86400)):
        clock.now = NOW + ttl - 1
        assert state.cached(key, REG) is not None
        clock.now = NOW + ttl + 1
        assert state.cached(key, REG) is None
    state.remember("new", {"result": None, "why": "", "at": clock.now})
    assert list(state._store.read()["cache"]) == ["new"]


def test_a_removed_group_is_a_miss(tmp_path: Path) -> None:
    state, _ = make(tmp_path)
    state.remember("yes", accepted("g-gone"))
    state.remember("new", accepted(None))
    assert state.cached("yes", REG) is None
    assert state.cached("new", REG) is not None


def test_the_budget_is_per_utc_day(tmp_path: Path) -> None:
    state, clock = make(tmp_path)
    assert state.spend(2) and state.spend(2) and not state.spend(2)
    assert state.spent() == 2
    clock.now += 86400
    assert state.spent() == 0 and state.spend(2)
    assert not state.spend(0)


def test_dismissed_until_the_text_changes(tmp_path: Path) -> None:
    state, _ = make(tmp_path)
    suggestion = {"key": "k1", "group_id": "g-demo", "new_group": None, "confidence": 0.9}
    assert state.set_suggestions({"box1/a": suggestion})
    assert not state.set_suggestions({"box1/a": suggestion})
    state.dismiss("box1/a")
    assert state.suggestions() == {}
    assert state.dismissed("box1/a", "k1") and not state.dismissed("box1/a", "k2")
    assert not state.set_suggestions({"box1/a": suggestion})
    assert state.set_suggestions({"box1/a": {**suggestion, "key": "k2"}})
    state.forget_dismissed({"box1/b"})
    assert not state.dismissed("box1/a", "k1")


def test_applied_keeps_the_last_fifty(tmp_path: Path) -> None:
    state, _ = make(tmp_path)
    for number in range(60):
        state.applied(f"box1/{number}", "g-demo")
    assert len(state._store.read()["applied"]) == 50
    assert state.was_applied("box1/59") and not state.was_applied("box1/0")


def test_a_corrupt_file_is_empty(tmp_path: Path) -> None:
    (tmp_path / "state.json").write_text("{ nonsense")
    state, _ = make(tmp_path)
    assert state.suggestions() == {} and state.spent() == 0
    assert state.spend(1)


def test_a_failure_is_forgotten_after_a_good_call(tmp_path: Path) -> None:
    state, _ = make(tmp_path)
    assert state.last_error() is None
    state.note_error({"code": "timeout", "text": "the model server took too long"})
    assert state.last_error() == {"code": "timeout", "text": "the model server took too long"}
    state.note_error(None)
    assert state.last_error() is None and "error" not in state._store.read()


def test_entries_edited_by_hand_are_left_out(tmp_path: Path) -> None:
    good = {"key": "k", "group_id": "g-demo", "new_group": None, "confidence": 0.9, "why": ""}
    bad = [
        {**good, "confidence": "high"},
        {**good, "confidence": True},
        {**good, "group_id": None, "new_group": "Demo"},
        {**good, "group_id": 7},
        {**good, "why": ["x"]},
        {**good, "at": "yesterday"},
        "not a table",
    ]
    suggestions = {"box1/good": good, **{f"box1/{n}": entry for n, entry in enumerate(bad)}}
    cache = {
        "good": {"result": good, "why": "", "at": NOW},
        "bad": {"result": {"group_id": "g-demo"}, "why": "", "at": NOW},
    }
    (tmp_path / "state.json").write_text(
        json.dumps({"v": 1, "rev": 1, "suggestions": suggestions, "cache": cache})
    )
    state, _ = make(tmp_path)
    assert list(state.suggestions()) == ["box1/good"]
    assert state.cached("good", REG) is not None and state.cached("bad", REG) is None
