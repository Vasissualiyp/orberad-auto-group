"""The route handlers, called directly."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import Actor, Assignment, Registry

from actl_auto_group import App, web
from fakes.fleet import NOW, card, group, record

PERSON = Actor("web", human=True, via="click")


class Backend:
    def __init__(self) -> None:
        self.reg = Registry(groups=(group("g-demo", "Demo work"),))
        self.cards = [card("a", name="alice", title="write notes", place="~"), card("b")]
        self.writes: list[tuple[str, Actor]] = []

    def fleet(self):
        return SimpleNamespace(cards=tuple(self.cards))

    def groups(self) -> Registry:
        return self.reg

    def agent(self, ref: str):
        return SimpleNamespace(record=record(ref.split("/")[1]))

    def group_op(self, op, args, actor, expect_rev):
        self.writes.append((op, actor))
        return self.reg


class Rig:
    def __init__(self, tmp_path: Path, hub: str = "") -> None:
        self.published: list[dict] = []
        api = SimpleNamespace(
            settings={},
            clock=SimpleNamespace(now=lambda: NOW),
            store=lambda name: JsonStore(tmp_path / f"{name}.json"),
            log=logging.getLogger("test"),
            bus=SimpleNamespace(publish=lambda e: self.published.append(e.data)),
        )
        self.app = App(api)
        self.app.config = Config({"fleet": {"hub": hub}} if hub else {})
        self.backend = Backend()
        self.routes = {r.path.rsplit("/", 1)[1]: r.handler for r in web.routes(self.app)}
        base = {"group_id": "g-demo", "new_group": None, "confidence": 0.8, "why": "same"}
        self.app.state.set_suggestions(
            {
                "box1/a": {"key": "k1", "at": NOW, **base},
                "box1/b": {"key": "k2", "at": NOW + 1, **base},
            }
        )

    def call(self, name: str, body=None):
        services = {"core.backend": self.backend}
        app = SimpleNamespace(services=services)
        return self.routes[name](SimpleNamespace(json=body, actor=PERSON, app=app))


def test_the_list(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    found = rig.call("suggestions")
    assert found["hub"] and found["hub_name"] == "box1"
    assert (found["mode"], found["enabled"], found["model"]) == ("suggest", False, False)
    assert (found["spent"], found["max_per_day"]) == (0, 60)
    assert [s["ref"] for s in found["suggestions"]] == ["box1/b", "box1/a"]
    assert found["suggestions"][1] == {
        "ref": "box1/a",
        "sid": "a",
        "name": "alice",
        "title": "write notes",
        "place": "~",
        "group_id": "g-demo",
        "group_name": "Demo work",
        "new_group": None,
        "confidence": 0.8,
        "why": "same",
        "at": NOW,
    }
    rig.backend.cards = [card("a", group_id="g-demo"), card("b")]
    assert [s["ref"] for s in rig.call("suggestions")["suggestions"]] == ["box1/b"]


def test_not_the_hub(tmp_path: Path) -> None:
    found = Rig(tmp_path, hub="box9").call("suggestions")
    assert (found["hub"], found["hub_name"], found["suggestions"]) == (False, "box9", [])


def test_accept_is_the_persons_move(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    answer = rig.call("accept", {"ref": "box1/a", "via": "click"})
    assert answer == {"ok": True, "group_id": "g-demo"}
    assert rig.backend.writes == [("set", PERSON)]
    assert rig.published == [{"count": 1}]
    with pytest.raises(NotFound):
        rig.call("accept", {"ref": "box1/a"})


def test_accept_of_a_grouped_agent_is_stale(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.backend.reg = Registry(assign={"box1/a": Assignment("g-demo")})
    with pytest.raises(Refused) as found:
        rig.call("accept", {"ref": "box1/a"})
    assert found.value.code == "stale" and rig.backend.writes == []


def test_dismiss(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert rig.call("dismiss", {"ref": "box1/a"}) == {"ok": True}
    assert rig.app.state.dismissed("box1/a", "k1") and rig.published == [{"count": 1}]
    with pytest.raises(NotFound):
        rig.call("dismiss", {"ref": "box1/a"})


@pytest.mark.parametrize("body", [{}, {"ref": 3}, {"ref": "box1/a", "group_id": "g"}, None, []])
def test_bad_bodies(tmp_path: Path, body) -> None:
    rig = Rig(tmp_path)
    for name in ("accept", "dismiss"):
        with pytest.raises(Refused) as found:
            rig.call(name, body)
        assert found.value.code == "bad_request"


def test_the_event_frame() -> None:
    event = SimpleNamespace(data={"count": 2, "other": "x"})
    assert web.project(event) == {"count": 2}


def test_a_store_edited_by_hand_does_not_break_the_list(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    broken = {"key": "k3", "group_id": None, "new_group": "x", "confidence": "high", "at": "x"}
    rig.app.state.set_suggestions({**rig.app.state.suggestions(), "box1/a": broken})
    assert [s["ref"] for s in rig.call("suggestions")["suggestions"]] == ["box1/b"]
