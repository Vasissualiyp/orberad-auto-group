"""Cards, records and a source over a made-up fleet and registry."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Assignment, Card, Group, Registry

NOW = 1_900_000_000.0


def card(key: str, **fields: Any) -> Card:
    values = {
        "ref": f"box1/{key}",
        "host": "box1",
        "key": key,
        "sid": key[-6:],
        "kind": "fake",
        "state": "idle",
        "word": "idle",
        "state_since": "",
        "last_event_at": "2030-01-01T00:00:00Z",
    }
    return Card(**{**values, **fields})


def record(key: str, **fields: Any) -> dict[str, Any]:
    values = {"key": key, "host": "box1", "kind": "fake", "cwd": "/tmp/scratch", "task": key}
    return {**values, **fields}


def group(gid: str, name: str, **fields: Any) -> Group:
    return Group(gid, name, 0, **fields)


class FakeSource:
    def __init__(self, cards: list[Card], reg: Registry | None = None) -> None:
        self.cards = cards
        self.reg = reg or Registry(groups=(group("g-demo", "Demo work"),))
        self.records = {c.ref: record(c.key) for c in cards}
        self.later: Registry | None = None  # what the second snapshot sees
        self.snapshots = 0
        self.writes: list[tuple[str, dict[str, Any], str]] = []

    def snapshot(self) -> tuple[list[Card], Registry, dict[str, dict[str, Any]]]:
        self.snapshots += 1
        if self.later is not None and self.snapshots > 1:
            self.reg = self.later
        return self.cards, self.reg, self.records

    def apply(self, op: str, args: dict[str, Any], actor: Any) -> Registry:
        self.writes.append((op, dict(args), actor.surface))
        if op == "new":
            taken = {g.name.lower() for g in self.reg.groups}
            if args["name"].lower() in taken:
                raise Refused("bad_request", "exists")
            made = group(f"g-{len(self.reg.groups)}", args["name"])
            self.reg = replace(self.reg, groups=(*self.reg.groups, made))
        else:
            how = args.get("source", "manual")
            added = {ref: Assignment(args["group"], how) for ref in args["ids"]}
            self.reg = replace(self.reg, assign={**self.reg.assign, **added})
        return self.reg
