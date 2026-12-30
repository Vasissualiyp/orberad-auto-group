"""The routes of the page and the data of the stream event."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import Policy, Route
from agentctl_core.kernel.errors import NotFound, Refused

from actl_auto_group.source import Source, is_candidate
from actl_auto_group.worker import accept, group_name

ROUTE_MAX = 200
BASE = "/api/x/auto-group/"


def _source(request: Any) -> Source:
    return Source(request.app.services.get("core.backend"))


def _ref(request: Any) -> str:
    body = request.json
    if not isinstance(body, dict) or set(body) - {"ref", "via"}:
        raise Refused("bad_request", "the body takes ref only")
    ref = body.get("ref")
    if not isinstance(ref, str) or not 0 < len(ref) <= 200:
        raise Refused("bad_request", "ref must name an agent as host/key")
    return ref


def shown(app: Any, source: Source) -> list[dict[str, Any]]:
    """The stored suggestions of agents that are still unplaced, with what their cards say now."""
    stored = app.state.suggestions()
    if not stored:
        return []
    cards, reg, _records = source.snapshot()
    found = []
    for card in cards:
        entry = stored.get(card.ref)
        if entry is None or not is_candidate(card, reg):
            continue
        name = group_name(reg, entry)
        if not name:  # its group is gone
            continue
        found.append(
            {
                "ref": card.ref,
                "sid": card.sid,
                "name": card.name,
                "title": card.title,
                "place": card.place,
                "group_id": entry.get("group_id"),
                "group_name": name,
                "new_group": entry.get("new_group"),
                "confidence": entry.get("confidence"),
                "why": entry.get("why", ""),
                "at": entry.get("at", 0),
            }
        )
    found.sort(key=lambda row: row["at"], reverse=True)
    return found[:ROUTE_MAX]


def routes(app: Any) -> list[Route]:
    def suggestions(request: Any) -> dict[str, Any]:
        hub = app.is_hub()
        return {
            "hub": hub,
            "hub_name": app.hub_name(),
            "mode": app.settings.mode,
            "enabled": app.settings.enabled,
            "model": app.settings.model is not None,
            "spent": app.state.spent(),
            "max_per_day": app.settings.max_per_day,
            "error": app.state.last_error(),
            "suggestions": shown(app, _source(request)) if hub else [],
        }

    def publish() -> None:
        app.publish({"count": len(app.state.suggestions())})

    def take(request: Any) -> dict[str, Any]:
        gid, _name = accept(app.state, _source(request), _ref(request), request.actor)
        publish()
        return {"ok": True, "group_id": gid}

    def dismiss(request: Any) -> dict[str, Any]:
        ref = _ref(request)
        if ref not in app.state.suggestions():
            raise NotFound("there is no suggestion for this agent")
        app.state.dismiss(ref)
        publish()
        return {"ok": True}

    def person(name: str) -> Policy:
        return Policy(role="owner", human=True, audit=f"auto-group.{name}")

    return [
        Route("GET", BASE + "suggestions", suggestions, Policy(role="viewer")),
        Route("POST", BASE + "accept", take, person("accept")),
        Route("POST", BASE + "dismiss", dismiss, person("dismiss")),
    ]


def project(event: Any) -> dict[str, int]:
    """The frame of `auto-group.changed`: the count and nothing else."""
    return {"count": int(event.data.get("count") or 0)}
