"""`actl auto-group`: the suggestions, one pass now, accept and dismiss."""

from __future__ import annotations

import argparse
import json
import unicodedata
from typing import Any, TextIO

from agentctl_core import groups
from agentctl_core.agents import rails
from agentctl_core.kernel import text as ktext
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model import ids

from actl_auto_group.source import Source
from actl_auto_group.worker import accept, group_name

NO_MODEL = "no model configured: see [plugins.auto-group.model]"


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        actions = parser.add_subparsers(dest="action", metavar="run|accept|dismiss")
        run = actions.add_parser("run", help="ask about the unplaced agents now (on the hub)")
        run.add_argument("--dry-run", action="store_true", help="ask, but store and write nothing")
        for name, text in (
            ("accept", "move the agent into the suggested group"),
            ("dismiss", "hide the suggestion until the agent's text changes"),
        ):
            actions.add_parser(name, help=text).add_argument("ref", metavar="REF", help="host/key")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        app = args.booted.services.require("auto-group.app", ">=1,<2")
        if args.action is None:
            return _list(app, args, out)
        # an agent must neither spend the owner's model calls nor move agents
        actor = rails.cli_actor()
        if actor.agent is not None:
            raise Refused("inside_agent", f"an agent cannot run `actl auto-group {args.action}`")
        if args.action == "run":
            return _run(app, args, out)
        if args.action == "accept":
            gid, name = accept(app.state, Source(app.backend), args.ref, actor)
            return _done(args, out, {"ok": True, "group_id": gid}, f"moved to {name}")
        if args.ref not in app.state.suggestions():
            raise NotFound("there is no suggestion for this agent")
        app.state.dismiss(args.ref)
        return _done(args, out, {"ok": True}, "dismissed")


def _say(out: TextIO, line: str) -> None:
    """Text that someone else wrote is made safe to print."""
    line = ktext.strip_ansi(line)
    print("".join(c for c in line if not unicodedata.category(c).startswith("C")), file=out)


def _emit(out: TextIO, data: dict[str, Any]) -> None:
    print(json.dumps(data, separators=(",", ":")), file=out)


def _done(args: argparse.Namespace, out: TextIO, data: dict[str, Any], text: str) -> int:
    if args.json:
        _emit(out, data)
    else:
        _say(out, text)
    return 0


def _target(result: dict[str, Any], name: str = "") -> str:
    if result.get("new_group") and not result.get("group_id"):
        return f"-> new group {result['new_group']['name']}"
    return f"-> {name or result.get('group_id')}"


def _line(row: dict[str, Any]) -> str:
    state, why = row["state"], row["why"]
    notes = [f"{state}: {why}" if state in ("unsure", "failed") else state]
    found = row["confidence"] is not None
    if found:
        notes.append(f"conf {row['confidence']:.2f}")
    if row["called"]:
        notes.append("called")
    parts = [row["sid"], row["ref"]]
    if found:
        parts.append(_target(row, row["group_name"]))
    parts.append(f"[{', '.join(notes)}]")
    return "  ".join(parts) + (f" {why}" if found and why else "")


def _run(app: Any, args: argparse.Namespace, out: TextIO) -> int:
    if not app.is_hub():
        raise Refused("unsupported", f"run it on the hub {app.hub_name()}")
    if app.settings.model is None:
        why = app.settings.model_error
        raise Refused("bad_request", f"{NO_MODEL} ({why})" if why else NO_MODEL)
    rows = app.make_pass().run(dry_run=args.dry_run)
    if args.json:
        _emit(out, {"rows": rows})
        return 0
    for row in rows:
        _say(out, _line(row))
    error = app.state.last_error()
    if error and any(row["state"] == "failed" for row in rows):
        _say(out, f"last error ({error['code']}): {error['text']}")
    if not rows:
        _say(out, "nothing to place")
    return 0


def _list(app: Any, args: argparse.Namespace, out: TextIO) -> int:
    settings, model = app.settings, app.settings.model
    described = None
    if model is not None:
        api = model.api if model.kind == "http" else ""
        described = {"kind": model.kind, "api": api, "model": model.model}
    error = app.state.last_error()
    stored = app.state.suggestions()
    if args.json:
        data = {
            "hub": app.is_hub(),
            "hub_name": app.hub_name(),
            "enabled": settings.enabled,
            "mode": settings.mode,
            "model": described,
            "model_error": settings.model_error,
            "error": error,
            "spent": app.state.spent(),
            "max_per_day": settings.max_per_day,
            "suggestions": [{"ref": ref, **entry} for ref, entry in sorted(stored.items())],
        }
        _emit(out, data)
        return 0
    reg = groups.view() if stored else None
    for ref, entry in sorted(stored.items()):
        host, key = ids.parse_ref(ref)
        line = f"{ids.sid(host or '', key)}  {ref}  {_target(entry, group_name(reg, entry))}"
        _say(out, f"{line}  [conf {entry.get('confidence', 0):.2f}] {entry.get('why', '')}")
    if not stored:
        _say(out, "no suggestions")
    if not app.is_hub():
        _say(out, f"suggestions are made on the hub {app.hub_name()}")
    if not settings.enabled:
        _say(out, "not enabled: set enabled = true in [plugins.auto-group]")
    for problem in (*settings.errors, settings.model_error):
        if problem:
            _say(out, f"settings: {problem}")
    if error:
        _say(out, f"last error ({error['code']}): {error['text']}")
    name = "none"
    if described is not None:
        middle = described["api"] or model.command[0]
        name = " ".join(filter(None, (described["kind"], middle, described["model"])))
    line = f"mode: {settings.mode}, model: {name}, calls today: "
    _say(out, f"{line}{app.state.spent()}/{settings.max_per_day}")
    return 0
