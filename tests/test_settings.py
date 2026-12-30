"""What the Settings page may change, on the real web server."""

from __future__ import annotations

from pathlib import Path

import pytest
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins
from agentctl_core.testing.web import ServerProcess, pair

from actl_auto_group import config

TREE = Path(__file__).resolve().parent.parent
MODEL = """[plugins.auto-group.model]
kind = "http"
url = "http://127.0.0.1:1"
model = "a-small-model"
"""

WEB = {
    "enabled",
    "mode",
    "min_confidence",
    "auto_min_confidence",
    "auto_new_groups",
    "max_per_day",
    "max_per_pass",
    "interval_s",
    "max_groups",
    "model.model",
}
FILE_ONLY = [
    ("model.kind", "command"),
    ("model.url", "https://llm.example.com/v1"),
    ("model.api", "ollama"),
    ("model.allow_http", True),
    ("model.key_file", "/tmp/key"),
    ("model.key_env", "SOME_KEY"),
    ("model.command", ["true"]),
    ("model.output", "text"),
    ("model.env", {"A": "1"}),
    ("model.timeout_s", 5),
    ("model.max_output", 2048),
    ("model.max_tokens", 20),
    ("model", {"kind": "command", "command": ["true"]}),
]


def test_every_property_is_described() -> None:
    properties = config.SCHEMA["properties"]
    assert set(properties) == WEB
    for rule in properties.values():
        assert rule["title"] and rule["description"] and "default" in rule
        assert rule["x-restart"] and rule["type"] != "object"


def test_a_save_is_read_by_the_next_boot() -> None:
    home = plugins.home_with(TREE)
    Paths.from_env({"ACTL_HOME": str(home)}).config_file.write_text(MODEL)
    with ServerProcess(env={"ACTL_HOME": str(home)}) as server:
        session = pair(server.url, server.pair_link)

        def save(values: dict) -> int:
            body = {"owner": "auto-group", "values": values}
            return session.post("/api/settings", body).status

        assert save({"mode": "auto", "max_per_day": 7, "model.model": "another-model"}) == 200
        for name, value in FILE_ONLY:
            assert save({name: value}) == 400, name
    found = plugins.boot_with(TREE, home=home).services.require("auto-group.app")
    assert (found.settings.mode, found.settings.max_per_day) == ("auto", 7)
    # the name from the page, the rest of the table from config.toml
    model = found.settings.model
    assert (model.model, model.url) == ("another-model", "http://127.0.0.1:1")


@pytest.mark.parametrize("name", ["-x", "a b", "$(x)"])
def test_a_model_name_is_checked(name: str) -> None:
    table = {"kind": "http", "url": "https://llm.example.com", "model": name}
    found = config.parse({"model": table})
    assert found.model is None and found.model_error
