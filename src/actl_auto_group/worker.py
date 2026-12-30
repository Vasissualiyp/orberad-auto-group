"""One pass over the agents that nothing places, and what Accept does."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from logging import Logger
from typing import Any

from agentctl_core.kernel import clock, redact
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Card, Registry

from actl_auto_group import prompt
from actl_auto_group.config import Settings
from actl_auto_group.oneshot import OneShotError
from actl_auto_group.source import Source, is_candidate
from actl_auto_group.store import State

LOG_EVERY_S = 600.0
MEMBER_TASKS = 3  # as many as `prompt.groups_input` shows


def group_name(reg: Registry, result: Mapping[str, Any]) -> str:
    """The name to show for an answer: of its group, or of the group it proposes."""
    group = prompt.live_groups(reg).get(result.get("group_id") or "")
    if group is not None:
        return group.name
    return str((result.get("new_group") or {}).get("name") or "")


def _named(reg: Registry, name: str) -> str | None:
    found = (g.id for g in prompt.live_groups(reg).values() if g.name.lower() == name.lower())
    return next(found, None)


def place(
    source: Source,
    ref: str,
    result: Mapping[str, Any],
    actor: Actor,
    reg: Registry,
    *,
    extra: Mapping[str, str] | None = None,
) -> tuple[str, Registry]:
    """Move the agent into the suggested group, making it first when needed: (the group's id,
    the registry afterwards). `extra` says how the move is stored."""
    gid = result.get("group_id")
    if gid is None:
        name = result["new_group"]["name"]
        gid = _named(reg, name)
        if gid is None:
            try:
                gid = _named(source.apply("new", {"name": name}, actor), name)
            except Refused as error:
                if error.code != "bad_request":
                    raise
                gid = _named(source.snapshot()[1], name)  # somebody else made it meanwhile
                if gid is None:
                    raise
    return gid, source.apply("set", {"ids": [ref], "group": gid, **(extra or {})}, actor)


def accept(state: State, source: Source, ref: str, actor: Actor) -> tuple[str, str]:
    """A person takes a suggestion: (group id, group name)."""
    suggestion = state.suggestions().get(ref)
    if suggestion is None:
        raise NotFound("there is no suggestion for this agent")
    cards, reg, _records = source.snapshot()
    placed = any(c.ref == ref and c.group_id is not None for c in cards)  # by a rule, too
    if ref in reg.assign or placed:
        state.drop(ref)
        raise Refused("stale", "the agent is already in a group")
    gid = suggestion.get("group_id")
    if gid is not None and gid not in prompt.live_groups(reg):
        state.drop(ref)
        raise NotFound("the suggested group is gone")
    gid, after = place(source, ref, suggestion, actor, reg)
    state.drop(ref)
    return gid, group_name(after, {"group_id": gid})


class Pass:
    def __init__(
        self,
        settings: Settings,
        state: State,
        source: Source,
        *,
        ask: Callable[..., str],
        actor: Actor,
        publish: Callable[[dict[str, Any]], None],
        now: Callable[[], float],
        log: Logger,
    ) -> None:
        self.settings, self.state, self.source = settings, state, source
        self.ask, self.actor, self.publish = ask, actor, publish
        self.now, self.log = now, log
        self._logged: dict[str, float] = {}  # error code -> when it was last logged

    def run(self, *, dry_run: bool = False) -> list[dict[str, Any]]:
        """One row per candidate."""
        cards, reg, records = self.source.snapshot()
        candidates = sorted(
            (c for c in cards if is_candidate(c, reg)),
            key=lambda c: clock.parse(c.last_event_at),
            reverse=True,
        )
        previous = self.state.suggestions()
        found: dict[str, dict[str, Any]] = {}
        rows: list[dict[str, Any]] = []
        members: dict[str, list[dict[str, Any]]] | None = None
        calls = 0
        for card in candidates:
            record = records.get(card.ref)
            if record is None:
                continue
            key = prompt.cache_key(record)
            row = self._row(card)
            rows.append(row)
            if self.state.dismissed(card.ref, key):
                row["state"] = "dismissed"
                continue
            entry = self.state.cached(key, reg)
            row["cached"] = entry is not None
            if entry is None:
                may_call = self.settings.model is not None and calls < self.settings.max_per_pass
                if not may_call or not (dry_run or self.state.spend(self.settings.max_per_day)):
                    row["state"] = "deferred"
                    old = previous.get(card.ref)
                    gid = old.get("group_id") if old else None
                    if (
                        old
                        and old.get("key") == key
                        and (not gid or gid in prompt.live_groups(reg))
                    ):
                        found[card.ref] = old
                    continue
                calls += 1
                row["called"] = True
                if members is None:
                    members = self._members(cards, records)
                entry = self._ask(record, reg, members, dry_run=dry_run)
                if not dry_run:
                    self.state.remember(key, entry)
            suggestion = self._read(row, entry, reg)
            if suggestion is None:
                continue
            if not dry_run and self._write(row, suggestion):
                continue
            if row["state"] != "grouped":
                found[card.ref] = {"key": key, **suggestion}
        if not dry_run:
            self.state.forget_dismissed({c.ref for c in cards})
            if self.state.set_suggestions(found):
                self.publish({"count": len(self.state.suggestions())})
        return rows

    @staticmethod
    def _row(card: Card) -> dict[str, Any]:
        return {
            "ref": card.ref,
            "sid": card.sid or ids.sid(card.host, card.key),
            "state": "unsure",
            "group_id": None,
            "group_name": "",
            "new_group": None,
            "confidence": None,
            "why": "",
            "cached": False,
            "called": False,
            "written": False,
        }

    @staticmethod
    def _members(
        cards: list[Card], records: Mapping[str, dict[str, Any]]
    ) -> dict[str, list[dict[str, Any]]]:
        members: dict[str, list[dict[str, Any]]] = {}
        newest = sorted(cards, key=lambda c: clock.parse(c.last_event_at), reverse=True)
        for card in newest:
            if card.group_id is None or len(members.get(card.group_id, ())) >= MEMBER_TASKS:
                continue  # only a few tasks of a group are shown: read no more records
            if (record := records.get(card.ref)) is not None:
                members.setdefault(card.group_id, []).append(record)
        return members

    def _ask(
        self,
        record: Mapping[str, Any],
        reg: Registry,
        members: Mapping[str, list[dict[str, Any]]],
        *,
        dry_run: bool,
    ) -> dict[str, Any]:
        """A new cache entry from one model call."""
        text = prompt.build(record, reg, members, limit=self.settings.max_groups)
        try:
            reply = self.ask(self.settings.model, prompt.SYSTEM, text)
        except OneShotError as error:
            self._complain(error)
            if not dry_run:
                # the first line a program wrote to stderr may hold a secret
                self.state.note_error({"code": error.code, "text": redact.text(error.text)[:200]})
            return {"result": None, "why": error.code, "failed": True, "at": self.now()}
        if not dry_run:
            self.state.note_error(None)
        result, why = prompt.parse_reply(reply, reg, min_confidence=self.settings.min_confidence)
        return {"result": result, "why": why, "at": self.now()}

    def _complain(self, error: OneShotError) -> None:
        last = self._logged.get(error.code)
        if last is not None and self.now() - last < LOG_EVERY_S:
            return
        self._logged[error.code] = self.now()
        self.log.warning("model call failed (%s): %s", error.code, redact.text(error.text))

    def _read(
        self, row: dict[str, Any], entry: Mapping[str, Any], reg: Registry
    ) -> dict[str, Any] | None:
        """Fill the row from a cache entry; the suggestion, when it is an accepted answer."""
        result = entry.get("result")
        row["why"] = str(entry.get("why") or "")
        if not isinstance(result, dict) or result["confidence"] < self.settings.min_confidence:
            row["state"] = "failed" if entry.get("failed") else "unsure"
            return None
        row.update(result, state="suggested", group_name=group_name(reg, result))
        return {**result, "at": entry.get("at", 0)}

    def _write(self, row: dict[str, Any], suggestion: Mapping[str, Any]) -> bool:
        """Auto mode's own move; True when it was made."""
        settings, ref = self.settings, row["ref"]
        if settings.mode != "auto" or suggestion["confidence"] < settings.auto_min_confidence:
            return False
        if suggestion["group_id"] is None and not settings.auto_new_groups:
            return False
        # an agent placed once and ungrouped since was taken out by somebody: only suggest
        if self.state.was_applied(ref):
            return False
        reg = self.source.snapshot()[1]  # read again: a stored assignment is never replaced
        if ref in reg.assign:
            row["state"] = "grouped"
            return False
        try:
            # stored as a guess: rules rank above it, and a move by hand is never replaced
            extra = {"source": "auto", "why": suggestion["why"]}
            gid, after = place(self.source, ref, suggestion, self.actor, reg, extra=extra)
        except ActlError as error:
            self.log.warning("cannot move %s: %s", ref, error)
            return False
        stored = after.assign.get(ref)
        if stored is not None and stored.source == "manual":  # moved by hand meanwhile
            row["state"] = "grouped"
            return False
        self.state.applied(ref, gid)
        row.update(state="written", written=True, group_id=gid)
        return True
