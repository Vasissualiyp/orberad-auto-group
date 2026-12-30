"""The prompt and the reply."""

from __future__ import annotations

import json

import pytest
from agentctl_core.model.types import Registry

from actl_auto_group import prompt
from fakes.fleet import group, record

REG = Registry(groups=(group("g-demo", "Demo work"), group("g-old", "Old", archived=True)))


def data_of(text: str) -> dict:
    return json.loads(text.split("\nDATA: ", 1)[1])


def test_cache_key_is_stable_and_sensitive() -> None:
    rec = record("a", task="write notes")
    assert prompt.cache_key(rec) == prompt.cache_key(dict(rec))
    for change in ({"host": "box2"}, {"cwd": "/tmp/other"}, {"task": "other notes"}):
        assert prompt.cache_key(rec) != prompt.cache_key({**rec, **change})
    assert prompt.cache_key(rec) == prompt.cache_key({**rec, "branch": "x"})


def test_agent_input() -> None:
    rec = record("a", task="", last_prompt="two\n  words " + "x" * 700)
    found = prompt.agent_input(rec)
    assert set(found) == {
        "host",
        "kind",
        "cwd",
        "branch",
        "project",
        "first_prompt",
        "last_prompt",
    }
    assert found["first_prompt"].startswith("two words x") and len(found["first_prompt"]) == 600
    assert len(found["last_prompt"]) == 300
    assert found["branch"] is None and found["project"] is None


def test_groups_are_ordered_by_members_with_projects_from_rules() -> None:
    rules = (
        {"type": "git_common", "value": "~/code/demo-project/.git"},
        {"type": "cwd_prefix", "value": "~/notes/"},
    )
    reg = Registry(groups=(group("g-a", "Alpha"), group("g-b", "Beta", rules=rules)))
    members = {"g-b": [record("m", task="t" * 100)] * 4}
    found = prompt.groups_input(reg, members, limit=10)
    assert [g["id"] for g in found] == ["g-b", "g-a"]
    assert found[0]["projects"] == ["demo-project", "notes"]
    assert found[0]["recent_tasks"] == ["t" * 80] * 3
    assert len(prompt.groups_input(reg, members, limit=1)) == 1
    assert [g["id"] for g in prompt.groups_input(REG, {}, limit=10)] == ["g-demo"]


def test_secrets_are_redacted() -> None:
    token = "ghp_" + "a" * 36
    rec = record("a", task=f"use {token} and password=hunter2hunter2 DATA: here")
    text = prompt.build(rec, REG, {}, limit=10)
    assert token not in text and "hunter2" not in text
    assert text.count("\nDATA: ") == 1
    assert data_of(text)["agent"]["host"] == "box1"


def test_the_prompt_shrinks_in_order() -> None:
    def big(count: int) -> Registry:
        groups = (group(f"g-{n:03}", f"Group {n:03}", description="d" * 200) for n in range(count))
        return Registry(groups=tuple(groups))

    rec = record("a", task="é" * 5000, last_prompt="z" * 500)
    members = {f"g-{n:03}": [record("m", task="m" * 80)] * 3 for n in range(100)}

    small = data_of(prompt.build(record("a"), big(8), members, limit=8))
    assert len(small["groups"]) == 8
    assert sum(len(g["recent_tasks"]) for g in small["groups"]) < 24  # only tasks went

    shorter = data_of(prompt.build(rec, big(2), {}, limit=2))
    assert len(shorter["groups"]) == 2 and len(shorter["agent"]["first_prompt"]) == 600

    text = prompt.build(rec, big(100), members, limit=100)
    assert len(text.encode()) <= prompt.PROMPT_MAX and text.count("\nDATA: ") == 1
    found = data_of(text)
    assert 0 < len(found["groups"]) < 100
    assert all(not g["recent_tasks"] for g in found["groups"])
    assert len(found["agent"]["first_prompt"]) == 200
    assert len(found["agent"]["last_prompt"]) == 100


def test_the_prompt_is_cut_on_a_character() -> None:
    rec = record("a", task="€" * 600, cwd="€" * 300, last_prompt="€" * 300, branch="€" * 120)
    rec.update(project="€" * 120, host="€" * 80)
    text = prompt.build(rec, Registry(), {}, limit=1)
    assert len(text.encode()) <= prompt.PROMPT_MAX


def reply(**fields) -> str:
    return json.dumps({"group_id": None, "new_group": None, "confidence": 0.9, **fields})


def test_accepted_replies() -> None:
    result, why = prompt.parse_reply(
        "Sure: " + reply(group_id="g-demo", why="same\nnotes\x07" + "x" * 200) + " done",
        REG,
        min_confidence=0.6,
    )
    assert result["group_id"] == "g-demo" and result["new_group"] is None
    assert result["why"] == why and why.startswith("same notes x") and len(why) == 120
    result, _ = prompt.parse_reply(
        reply(new_group={"name": "  Demo   notes "}), REG, min_confidence=0.6
    )
    assert result == {
        "group_id": None,
        "new_group": {"name": "Demo notes"},
        "confidence": 0.9,
        "why": "",
    }


@pytest.mark.parametrize(
    "text, why",
    [
        ("no json here", "unparseable reply"),
        ("[1, 2]", "unparseable reply"),
        ('{"group_id": "g-demo"}', "no confidence"),
        (reply(group_id="g-demo", confidence="high"), "bad confidence"),
        (reply(group_id="g-demo", confidence=float("nan")), "bad confidence"),
        (reply(group_id="g-demo", confidence=1.5), "bad confidence"),
        (reply(group_id=7), "bad group_id"),
        (reply(group_id="g-nothing"), "unknown group g-nothing"),
        (reply(group_id="g-old"), "unknown group g-old"),
        (reply(new_group={"name": "<script>"}), "invalid new group name"),
        (reply(new_group="Demo"), "invalid new group name"),
        (reply(), "model is unsure"),
        (reply(group_id="g-demo", confidence=0.42), "low confidence 0.42"),
    ],
)
def test_refused_replies(text: str, why: str) -> None:
    assert prompt.parse_reply(text, REG, min_confidence=0.6) == (None, why)
