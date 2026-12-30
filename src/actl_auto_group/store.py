"""The day's model calls, cached answers and suggestions, in one JSON file.

The file is read every time: the web server and the command change it from two processes."""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import UTC, datetime
from typing import Any

from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import Registry

from actl_auto_group.prompt import live_groups

ACCEPTED_TTL_S = 30 * 86400.0
UNSURE_TTL_S = 86400.0
FAILED_TTL_S = 900.0
APPLIED_KEEP = 50


def _table(data: dict[str, Any], name: str) -> dict[str, Any]:
    found = data.get(name)
    return dict(found) if isinstance(found, dict) else {}


def _entries(data: dict[str, Any], name: str) -> dict[str, dict[str, Any]]:
    return {key: value for key, value in _table(data, name).items() if isinstance(value, dict)}


def _number(value: Any) -> float:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _answer(found: Any) -> bool:
    """An accepted answer as `prompt.parse_reply` gives it."""
    if not isinstance(found, dict):
        return False
    gid, new = found.get("group_id"), found.get("new_group")
    named = isinstance(new, dict) and isinstance(new.get("name"), str) and new["name"]
    confidence = found.get("confidence")
    return (
        ((isinstance(gid, str) and gid != "") or (gid is None and bool(named)))
        and isinstance(confidence, (int, float))
        and not isinstance(confidence, bool)
        and 0 <= confidence <= 1
        and isinstance(found.get("why", ""), str)
        and isinstance(found.get("at", 0), (int, float))
    )


class State:
    def __init__(self, store: JsonStore, *, now: Callable[[], float]) -> None:
        self._store, self._now = store, now

    def _change(self, name: str, fn: Callable[[Any], Any]) -> bool:
        """Replace one section by `fn` of the whole data; False when it stays as it is."""
        changed = False

        def change(data: dict[str, Any]) -> dict[str, Any] | None:
            nonlocal changed
            new = fn(data)
            changed = new is not None and new != data.get(name)
            return {**data, name: new} if changed else None

        self._store.update(change)
        return changed

    # -- cached answers

    def cached(self, key: str, reg: Registry) -> dict[str, Any] | None:
        entry = _entries(self._store.read(), "cache").get(key)
        if entry is None:
            return None
        result = entry.get("result")
        if result is not None and not _answer(result):
            return None  # not of the shape this plugin writes: ask again
        if isinstance(result, dict):
            ttl = ACCEPTED_TTL_S
            gid = result.get("group_id")
            if gid is not None and gid not in live_groups(reg):
                return None
        else:
            ttl = FAILED_TTL_S if entry.get("failed") else UNSURE_TTL_S
        return entry if self._now() - _number(entry.get("at")) < ttl else None

    def remember(self, key: str, entry: dict[str, Any]) -> None:
        def add(data: dict[str, Any]) -> dict[str, Any]:
            kept = {
                k: v
                for k, v in _entries(data, "cache").items()
                if self._now() - _number(v.get("at")) < ACCEPTED_TTL_S
            }
            return {**kept, key: entry}

        self._change("cache", add)

    # -- the day's calls

    def _today(self) -> str:
        return datetime.fromtimestamp(self._now(), UTC).date().isoformat()

    def _spent_in(self, data: dict[str, Any]) -> int:
        budget = _table(data, "budget")
        return int(_number(budget.get("n"))) if budget.get("day") == self._today() else 0

    def spend(self, cap: int) -> bool:
        """Book one model call, unless today's cap is reached."""

        def book(data: dict[str, Any]) -> dict[str, Any] | None:
            used = self._spent_in(data)
            return None if used >= cap else {"day": self._today(), "n": used + 1}

        return self._change("budget", book)

    def spent(self) -> int:
        return self._spent_in(self._store.read())

    # -- the last failed call

    def note_error(self, error: dict[str, str] | None) -> None:
        """Keep the last failure; None forgets it."""

        def change(data: dict[str, Any]) -> dict[str, Any] | None:
            if data.get("error") == error or (error is None and "error" not in data):
                return None
            kept = {k: v for k, v in data.items() if k != "error"}
            return kept if error is None else {**kept, "error": error}

        self._store.update(change)

    def last_error(self) -> dict[str, str] | None:
        found = _table(self._store.read(), "error")
        if not found:
            return None
        return {"code": str(found.get("code") or ""), "text": str(found.get("text") or "")}

    # -- suggestions

    def suggestions(self) -> dict[str, dict[str, Any]]:
        """Only entries of the shape this plugin writes: the file may have been edited by hand."""
        found = _entries(self._store.read(), "suggestions")
        return {ref: entry for ref, entry in found.items() if _answer(entry)}

    def set_suggestions(self, found: dict[str, dict[str, Any]]) -> bool:
        def replace(data: dict[str, Any]) -> dict[str, Any]:
            gone = _table(data, "dismissed")  # perhaps since the pass started
            return {ref: s for ref, s in found.items() if gone.get(ref) != s.get("key")}

        return self._change("suggestions", replace)

    def drop(self, ref: str) -> None:
        def without(data: dict[str, Any]) -> dict[str, Any]:
            return {k: v for k, v in _entries(data, "suggestions").items() if k != ref}

        self._change("suggestions", without)

    def dismiss(self, ref: str) -> None:
        entry = self.suggestions().get(ref)
        if entry is None:
            return
        self._change("dismissed", lambda data: {**_table(data, "dismissed"), ref: entry.get("key")})
        self.drop(ref)

    def dismissed(self, ref: str, key: str) -> bool:
        return _table(self._store.read(), "dismissed").get(ref) == key

    def forget_dismissed(self, present: Collection[str]) -> None:
        def kept(data: dict[str, Any]) -> dict[str, Any]:
            return {k: v for k, v in _table(data, "dismissed").items() if k in present}

        self._change("dismissed", kept)

    # -- what auto mode wrote

    def _applied(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        found = data.get("applied")
        return [e for e in found if isinstance(e, dict)] if isinstance(found, list) else []

    def applied(self, ref: str, group_id: str) -> None:
        entry = {"ref": ref, "group_id": group_id, "at": self._now()}
        self._change("applied", lambda data: [*self._applied(data), entry][-APPLIED_KEEP:])

    def was_applied(self, ref: str) -> bool:
        return any(e.get("ref") == ref for e in self._applied(self._store.read()))
