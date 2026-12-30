"""Auto group: a model suggests the group of agents that no rule places."""

from __future__ import annotations

from pathlib import Path
from typing import Any

__version__ = "0.1.0"

STATIC = Path(__file__).resolve().parent / "static"


class App:
    """What the worker, the routes and the command share; the service "auto-group.app"."""

    def __init__(self, api: Any) -> None:
        from actl_auto_group import config, oneshot
        from actl_auto_group.store import State

        self.api = api
        self.settings = config.parse(api.settings)
        self.now = api.clock.now
        self.state = State(api.store("state"), now=self.now)
        self.ask = oneshot.ask
        self.backend: Any = None  # only where there is a `core.backend`
        self.config: Any = None  # the whole configuration, once booted
        self._pass: Any = None

    def ready(self, booted: Any) -> None:
        self.backend = booted.services.get("core.backend")
        self.config = booted.config

    def hub_name(self) -> str:
        from agentctl_core.model import ids

        return str(self.config.get("fleet.hub", "") or ids.own_host(self.config))

    def is_hub(self) -> bool:
        from agentctl_core.model import ids

        return self.hub_name() == ids.own_host(self.config)

    def publish(self, data: dict[str, Any]) -> None:
        from agentctl_core.model.types import Event

        self.api.bus.publish(Event("auto-group.changed", data))

    def make_pass(self) -> Any:
        from actl_auto_group.source import Source
        from actl_auto_group.worker import Pass

        return Pass(
            self.settings,
            self.state,
            Source(self.backend),
            ask=self.ask,
            actor=self.api.actor,
            publish=self.publish,
            now=self.now,
            log=self.api.log,
        )

    def work(self, _stop: Any) -> None:
        """One pass of the background worker."""
        if not self.settings.enabled or self.settings.model is None or not self.is_hub():
            return
        if self._pass is None:
            for problem in self.settings.errors:
                self.api.log.warning("settings: %s", problem)
            self._pass = self.make_pass()
        self._pass.run()


class Contributor:
    id = "auto-group"
    owner = "auto-group"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        from agentctl_core.kernel.contrib import (
            AssetBundle,
            CliCommand,
            SettingsSchema,
            SseEvent,
            Worker,
        )

        from actl_auto_group import config, web

        app = App(api)
        api.on_ready(app.ready)
        api.services.provide("auto-group.app", app, version="1.0")
        contribute = api.points.contribute
        contribute("core.settings", SettingsSchema(self.owner, "server", config.SCHEMA))
        for route in web.routes(app):
            contribute("core.routes", route)
        contribute("core.workers", Worker(self.id, app.work, every=app.settings.interval_s))
        contribute("core.sse_events", SseEvent("auto-group.changed", project=web.project))
        bundle = AssetBundle(self.owner, str(STATIC), entries=("suggest.js",), surface="app")
        contribute("core.assets", bundle)
        command = CliCommand(
            "auto-group",
            "model suggestions for agents no rule places",
            "actl_auto_group.cli:Command",
            inside_agent="allow",
        )
        contribute("core.cli", command)


contributor = Contributor()
