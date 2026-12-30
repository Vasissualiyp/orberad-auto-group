"""Where the fleet comes from: a backend, or core's own modules."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from agentctl_core import groups
from agentctl_core.agents import records
from agentctl_core.model.types import Actor, Agent, Registry
from agentctl_core.testing.agents import make_context

from actl_auto_group.source import Source, is_candidate
from fakes.fleet import card, group, record


class Backend:
    def __init__(self) -> None:
        self.reg = Registry(groups=(group("g-demo", "Demo work"),))
        self.cards = [card("a"), card("dead", state="dead"), card("sub", sub=True)]
        self.read: list[str] = []
        self.writes: list[tuple] = []
        self.asked = 0  # for the registry

    def fleet(self):
        return SimpleNamespace(cards=tuple(self.cards))

    def groups(self) -> Registry:
        self.asked += 1
        return self.reg

    def agent(self, ref: str):
        self.read.append(ref)
        return SimpleNamespace(record=record(ref.split("/")[1]))

    def group_op(self, op, args, actor, expect_rev):
        self.writes.append((op, args, actor.surface, expect_rev))
        return self.reg


def test_backend_path() -> None:
    backend = Backend()
    source = Source(backend)
    cards, reg, found = source.snapshot()
    assert [c.ref for c in cards] == ["box1/a"] and reg is backend.reg
    assert backend.read == []  # records are read when asked for
    assert found.get("box1/a")["task"] == "a" and found.get("box1/dead") is None
    assert found["box1/a"] and backend.read == ["box1/a"]
    assert backend.asked == 1  # reading records does not read the registry again
    assert source.record("box1/a")["key"] == "a"
    source.apply("set", {"ids": ["box1/a"], "group": "g-demo"}, Actor("web"))
    assert backend.writes == [("set", {"ids": ["box1/a"], "group": "g-demo"}, "web", None)]


@pytest.fixture
def context(tmp_path: Path) -> Iterator[records.Context]:
    ctx = make_context(tmp_path)
    restore = records.use(ctx)
    yield ctx
    restore()


class NoGroups:
    def groups(self):
        raise NotImplementedError("planned: groups")


@pytest.mark.parametrize("backend", [None, NoGroups()])
def test_core_path(context, backend) -> None:
    context.store.create(
        Agent(key="fake-0a1b2c3d4e5f", host="box1", kind="fake", cwd="/tmp/scratch", task="notes")
    )
    ref = "box1/fake-0a1b2c3d4e5f"
    source = Source(backend)
    cards, reg, found = source.snapshot()
    (mine,) = cards
    assert mine.ref == ref and is_candidate(mine, reg)
    assert found[ref]["cwd"] == "/tmp/scratch" and source.record(ref)["task"] == "notes"
    gid = groups.apply("new", Actor("cli", human=True), None, name="Demo work").groups[0].id
    groups.apply("set", Actor("cli", human=True), None, ids=[ref], group=gid)
    cards, reg, _ = source.snapshot()
    assert cards[0].group_id == gid and not is_candidate(cards[0], reg)


def test_the_plugin_signs_its_moves(context) -> None:
    context.store.create(Agent(key="fake-1a1b2c3d4e5f", host="box1", kind="fake", cwd="/tmp"))
    source, actor = Source(None), Actor("plugin:auto-group")
    gid = source.apply("new", {"name": "Demo work"}, actor).groups[0].id
    how = {"source": "auto", "why": "same notes"}
    reg = source.apply("set", {"ids": ["box1/fake-1a1b2c3d4e5f"], "group": gid, **how}, actor)
    stored = reg.assign["box1/fake-1a1b2c3d4e5f"]
    assert (stored.by, stored.source, stored.why) == ("plugin:auto-group", "auto", "same notes")


def test_a_move_by_hand_stands(context) -> None:
    context.store.create(Agent(key="fake-2a1b2c3d4e5f", host="box1", kind="fake", cwd="/tmp"))
    source, ref, person = Source(None), "box1/fake-2a1b2c3d4e5f", Actor("cli", human=True)
    first = source.apply("new", {"name": "Demo work"}, person).groups[0].id
    other = source.apply("new", {"name": "Other"}, person).groups[1].id
    source.apply("set", {"ids": [ref], "group": first}, person)
    args = {"ids": [ref], "group": other, "source": "auto", "why": "guess"}
    reg = source.apply("set", args, Actor("plugin:auto-group"))
    assert (reg.assign[ref].group, reg.assign[ref].source) == (first, "manual")
