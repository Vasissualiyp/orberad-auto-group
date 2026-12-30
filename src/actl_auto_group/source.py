"""Where the fleet, the registry and the records come from, and where moves are written.

The web server's backend is used when it has group methods; otherwise, and in commands, core's
own modules are."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from agentctl_core import groups
from agentctl_core.hosts import fleet
from agentctl_core.kernel import redact
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model import ids
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Actor, Card, Registry


def is_live(card: Card) -> bool:
    return card.state != "dead" and card.main and not card.sub and not card.parent


def is_candidate(card: Card, reg: Registry) -> bool:
    """A live main card that nothing places."""
    return (
        is_live(card)
        and not card.host_stale
        and card.group_id is None
        and card.ref not in reg.assign
    )


class _Records(Mapping[str, dict[str, Any]]):
    """The records of the backend, each read when it is first asked for."""

    def __init__(self, refs: list[str], load: Callable[[str], dict[str, Any] | None]) -> None:
        self._refs, self._load = dict.fromkeys(refs), load
        self._read: dict[str, dict[str, Any] | None] = {}

    def __getitem__(self, ref: str) -> dict[str, Any]:
        if ref in self._refs and ref not in self._read:
            self._read[ref] = self._load(ref)
        found = self._read.get(ref)
        if found is None:
            raise KeyError(ref)
        return found

    def __iter__(self) -> Iterator[str]:
        return iter(self._refs)

    def __len__(self) -> int:
        return len(self._refs)


class Source:
    def __init__(self, backend: Any | None) -> None:
        self.backend = backend

    def _backend_registry(self) -> Registry | None:
        if self.backend is None:
            return None
        try:
            return self.backend.groups()
        except NotImplementedError:
            return None

    def snapshot(self) -> tuple[list[Card], Registry, Mapping[str, dict[str, Any]]]:
        reg = self._backend_registry()
        if reg is not None:
            cards = [c for c in self.backend.fleet().cards if is_live(c)]
            return cards, reg, _Records([c.ref for c in cards], self._backend_record)
        reg = groups.view()
        cards = [c for c in groups.annotate(fleet.snapshot(), reg).cards if is_live(c)]
        wanted = {c.ref for c in cards}
        records = {}
        for rec in fleet.records():
            ref = ids.ref(rec.host, rec.key)
            if ref in wanted:
                records[ref] = redact.value(to_dict(rec))  # as the backend gives them
        return cards, reg, records

    def _backend_record(self, ref: str) -> dict[str, Any] | None:
        try:
            return self.backend.agent(ref).record
        except NotFound:
            return None

    def record(self, ref: str) -> dict[str, Any] | None:
        if self._backend_registry() is not None:
            return self._backend_record(ref)
        for rec in fleet.records():
            if ids.ref(rec.host, rec.key) == ref:
                return redact.value(to_dict(rec))
        return None

    def apply(self, op: str, args: Mapping[str, Any], actor: Actor) -> Registry:
        if self._backend_registry() is not None:
            return self.backend.group_op(op, dict(args), actor, None)
        return groups.apply(op, actor, None, **args)
