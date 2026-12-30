"""One pass over a made-up fleet, with a fake model."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import Actor, Assignment, Registry

from actl_auto_group import App, config
from actl_auto_group.oneshot import OneShotError
from actl_auto_group.store import State
from actl_auto_group.worker import Pass, accept
from fakes.fleet import NOW, FakeSource, card, group, record

MODEL = {"kind": "http", "url": "http://127.0.0.1:1", "model": "a-small-model"}


def answer(group_id: str | None = "g-demo", confidence: float = 0.9, name: str = "") -> str:
    new = {"name": name} if name else None
    data = {"group_id": group_id, "new_group": new, "confidence": confidence, "why": "same notes"}
    return json.dumps(data)


class Rig:
    def __init__(self, tmp_path: Path, source: FakeSource, reply: str = "", **settings) -> None:
        self.source, self.reply = source, reply or answer()
        self.asked: list[str] = []
        self.published: list[dict] = []
        self.state = State(JsonStore(tmp_path / "state.json"), now=lambda: NOW)
        self.settings = config.parse({"model": MODEL, **settings})
        self.run = Pass(
            self.settings,
            self.state,
            source,
            ask=self.ask,
            actor=Actor("plugin:auto-group"),
            publish=self.published.append,
            now=lambda: NOW,
            log=logging.getLogger("test"),
        ).run

    def ask(self, _backend, _system: str, text: str) -> str:
        self.asked.append(json.loads(text.split("\nDATA: ", 1)[1])["agent"]["first_prompt"])
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_only_unplaced_agents_are_asked(tmp_path: Path) -> None:
    cards = [
        card("free", last_event_at="2030-01-01T00:00:00Z"),
        card("newer", last_event_at="2030-01-02T00:00:00Z"),
        card("assigned"),
        card("ruled", group_id="g-demo"),
        card("sub", sub=True),
        card("child", parent="box1/free"),
        card("dead", state="dead"),
        card("stale", host_stale=True),
    ]
    reg = Registry(
        groups=(group("g-demo", "Demo work"),), assign={"box1/assigned": Assignment("g-demo")}
    )
    rig = Rig(tmp_path, FakeSource(cards, reg))
    rows = rig.run()
    assert rig.asked == ["newer", "free"]
    assert [r["state"] for r in rows] == ["suggested", "suggested"]
    assert sorted(rig.state.suggestions()) == ["box1/free", "box1/newer"]
    assert rig.source.writes == []


def test_cache_pass_limit_and_cap(tmp_path: Path) -> None:
    source = FakeSource([card(f"a{n}") for n in range(4)])
    rig = Rig(tmp_path, source, max_per_pass=2, max_per_day=3)
    assert [r["state"] for r in rig.run()].count("deferred") == 2
    assert len(rig.asked) == 2
    rows = rig.run()
    assert len(rig.asked) == 3 and rig.state.spent() == 3
    assert [r["state"] for r in rows].count("deferred") == 1
    rows = rig.run()
    assert len(rig.asked) == 3
    assert [r["cached"] for r in rows].count(True) == 3
    assert len(rig.state.suggestions()) == 3


def test_publish_only_on_change(tmp_path: Path) -> None:
    rig = Rig(tmp_path, FakeSource([card("a")]))
    rig.run()
    rig.run()
    assert rig.published == [{"count": 1}]
    rig.source.cards = [card("a", group_id="g-demo")]
    rig.run()
    assert rig.published == [{"count": 1}, {"count": 0}]


@pytest.mark.parametrize(
    "reply, state, why",
    [
        (answer(confidence=0.3), "unsure", "low confidence 0.30"),
        ("rubbish", "unsure", "unparseable reply"),
        (OneShotError("missing", "x is not installed"), "failed", "missing"),
    ],
)
def test_no_suggestion(tmp_path: Path, reply, state, why) -> None:
    rig = Rig(tmp_path, FakeSource([card("a")]))
    rig.reply = reply
    (row,) = rig.run()
    assert (row["state"], row["why"]) == (state, why)
    assert rig.state.suggestions() == {}
    (row,) = rig.run()
    assert row["cached"] and len(rig.asked) == 1
    assert (rig.state.last_error() is not None) == (state == "failed")


def test_a_failure_is_shown_redacted_and_forgotten_after_a_good_call(tmp_path: Path) -> None:
    token = "ghp_" + "a" * 36
    rig = Rig(tmp_path, FakeSource([card("a")]))
    rig.reply = OneShotError("failed", f"prog ended with 1: bad key {token}")
    rig.run()
    error = rig.state.last_error()
    assert error["code"] == "failed" and "bad key" in error["text"] and token not in error["text"]
    rig.source.cards = [card("b")]
    rig.source.records = {"box1/b": record("b")}
    rig.reply = answer()
    rig.run()
    assert rig.state.last_error() is None


def test_only_a_few_members_are_read(tmp_path: Path) -> None:
    class Counting(dict):
        def __init__(self, items) -> None:
            super().__init__(items)
            self.read: list[str] = []

        def get(self, ref, default=None):
            self.read.append(ref)
            return super().get(ref, default)

    cards = [card("a")] + [card(f"m{n}", group_id="g-demo") for n in range(10)]
    source = FakeSource(cards)
    source.records = Counting(source.records)
    Rig(tmp_path, source).run()
    assert sorted(source.records.read) == ["box1/a", "box1/m0", "box1/m1", "box1/m2"]


def test_auto_writes_only_when_sure(tmp_path: Path) -> None:
    rig = Rig(tmp_path, FakeSource([card("a")]), answer(confidence=0.7), mode="auto")
    (row,) = rig.run()
    assert row["state"] == "suggested" and rig.source.writes == []

    sure = Rig(tmp_path / "sure", FakeSource([card("b")]), mode="auto")
    (row,) = sure.run()
    assert row["state"] == "written" and row["written"]
    wrote = {"ids": ["box1/b"], "group": "g-demo", "source": "auto", "why": "same notes"}
    assert sure.source.writes == [("set", wrote, "plugin:auto-group")]
    assert sure.state.suggestions() == {} and sure.state.was_applied("box1/b")


def test_auto_never_replaces_an_assignment(tmp_path: Path) -> None:
    source = FakeSource([card("a")])
    source.later = Registry(groups=source.reg.groups, assign={"box1/a": Assignment("g-demo")})
    rig = Rig(tmp_path, source, mode="auto")
    (row,) = rig.run()
    assert row["state"] == "grouped" and source.writes == []
    assert rig.state.suggestions() == {}


def test_auto_leaves_an_ungrouped_agent_it_placed_before(tmp_path: Path) -> None:
    rig = Rig(tmp_path, FakeSource([card("a")]), mode="auto")
    rig.run()
    rig.source.reg = Registry(groups=rig.source.reg.groups)  # somebody took it out again
    (row,) = rig.run()
    assert row["state"] == "suggested" and len(rig.source.writes) == 1


def test_new_groups_need_the_setting(tmp_path: Path) -> None:
    reply = answer(None, name="Fresh notes")
    rig = Rig(tmp_path, FakeSource([card("a")]), reply, mode="auto")
    (row,) = rig.run()
    assert row["state"] == "suggested" and rig.source.writes == []
    assert row["new_group"] == {"name": "Fresh notes"}

    rig = Rig(tmp_path / "two", FakeSource([card("b")]), reply, mode="auto", auto_new_groups=True)
    (row,) = rig.run()
    assert [w[0] for w in rig.source.writes] == ["new", "set"]
    assert row["written"]


def test_a_taken_name_uses_that_group(tmp_path: Path) -> None:
    rig = Rig(
        tmp_path,
        FakeSource([card("a")]),
        answer(None, name="demo WORK"),
        mode="auto",
        auto_new_groups=True,
    )
    (row,) = rig.run()
    assert row["group_id"] == "g-demo"
    assert [w[0] for w in rig.source.writes] == ["set"]


def test_dry_run_stores_and_writes_nothing(tmp_path: Path) -> None:
    rig = Rig(tmp_path, FakeSource([card("a")]), mode="auto")
    (row,) = rig.run(dry_run=True)
    assert row["state"] == "suggested" and row["called"]
    assert rig.source.writes == [] and rig.published == []
    assert not (tmp_path / "state.json").exists()


def test_accept(tmp_path: Path) -> None:
    person = Actor("web", human=True)
    rig = Rig(tmp_path, FakeSource([card("a")]), answer(None, name="Fresh notes"))
    rig.run()
    rig.source.reg = Registry(groups=(group("g-x", "fresh notes"),))  # made meanwhile
    assert accept(rig.state, rig.source, "box1/a", person) == ("g-x", "fresh notes")
    assert rig.source.writes == [("set", {"ids": ["box1/a"], "group": "g-x"}, "web")]
    with pytest.raises(NotFound):
        accept(rig.state, rig.source, "box1/a", person)


def test_accept_refuses_an_agent_a_rule_placed_meanwhile(tmp_path: Path) -> None:
    rig = Rig(tmp_path, FakeSource([card("a")]))
    rig.run()
    rig.source.cards = [card("a", group_id="g-demo")]
    with pytest.raises(Refused) as found:
        accept(rig.state, rig.source, "box1/a", Actor("web", human=True))
    assert found.value.code == "stale"
    assert rig.source.writes == [] and rig.state.suggestions() == {}


def test_accept_refuses_a_grouped_agent_and_a_gone_group(tmp_path: Path) -> None:
    person = Actor("web", human=True)
    rig = Rig(tmp_path, FakeSource([card("a"), card("b")]))
    rig.run()
    rig.source.reg = Registry(assign={"box1/a": Assignment("g-demo")})
    with pytest.raises(Refused) as found:
        accept(rig.state, rig.source, "box1/a", person)
    assert found.value.code == "stale"
    with pytest.raises(NotFound):
        accept(rig.state, rig.source, "box1/b", person)
    assert rig.source.writes == [] and rig.state.suggestions() == {}


@pytest.mark.parametrize(
    "settings, hub, runs",
    [
        ({"enabled": True, "model": MODEL}, "box1", True),
        ({"enabled": True, "model": MODEL}, "box9", False),
        ({"model": MODEL}, "box1", False),
        ({"enabled": True}, "box1", False),
    ],
)
def test_when_the_worker_works(tmp_path: Path, settings, hub, runs) -> None:
    api = SimpleNamespace(
        settings=settings,
        clock=SimpleNamespace(now=lambda: NOW),
        store=lambda name: JsonStore(tmp_path / f"{name}.json"),
        log=logging.getLogger("test"),
    )
    app = App(api)
    app.config = Config({"fleet": {"hub": hub}})
    ran = []
    app.make_pass = lambda: SimpleNamespace(run=lambda: ran.append(1))
    app.work(None)
    assert bool(ran) == runs


def test_bad_settings_give_defaults() -> None:
    found = config.parse(
        {"mode": "x", "max_per_day": -1, "enabled": 1, "min_confidence": 0.9, "model": {"kind": 3}}
    )
    assert (found.mode, found.max_per_day, found.enabled) == ("suggest", 60, False)
    assert found.auto_min_confidence == 0.9
    assert len(found.errors) == 4 and found.model is None and found.model_error
