"""The settings of `[plugins.auto-group]`. A bad value gives its default and a text in `errors`."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any

from orberad_auto_group import oneshot


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    mode: str = "suggest"  # "suggest" | "auto"
    min_confidence: float = 0.6
    auto_min_confidence: float = 0.8
    auto_new_groups: bool = False
    max_per_day: int = 60
    max_per_pass: int = 4
    interval_s: float = 60.0
    max_groups: int = 30
    model: oneshot.Backend | None = None
    model_error: str | None = None
    errors: tuple[str, ...] = ()


def _rule(kind: str, title: str, description: str, low: float | None = None, high: float = 0):
    rule: dict[str, Any] = {"type": kind, "title": title, "description": description}
    if low is not None:
        rule.update(minimum=low, maximum=high)
    return rule


_MODES = ("suggest", "auto")
_RULES = {
    "enabled": _rule("boolean", "Suggest groups", "Ask about unplaced agents in the background."),
    "mode": {
        **_rule("string", "Mode", "suggest: a person accepts. auto: sure answers are applied."),
        "enum": list(_MODES),
    },
    "min_confidence": _rule(
        "number", "Least confidence", "Answers less sure than this are ignored.", 0, 1
    ),
    "auto_min_confidence": _rule(
        "number", "Auto confidence", "Auto mode moves an agent only from here.", 0, 1
    ),
    "auto_new_groups": _rule(
        "boolean", "Auto may make groups", "Let auto mode create the groups a model proposes."
    ),
    "max_per_day": _rule("integer", "Calls a day", "Most model calls in one UTC day.", 0, 10000),
    "max_per_pass": _rule("integer", "Calls a pass", "Most model calls in one pass.", 1, 50),
    "interval_s": _rule("number", "Pass every (s)", "Seconds between passes.", 10, 3600),
    "max_groups": _rule("integer", "Groups shown", "Most groups the model is shown.", 1, 100),
}
# a model name may end up in the arguments of a command, and the Settings page can set it
_MODEL_NAME = re.compile(r"([A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127})?")


def _schema() -> dict[str, Any]:
    """What the Settings page may edit. Where the text is sent and what runs or is read on the
    server are left to the config file."""
    defaults = {f.name: f.default for f in fields(Settings)}
    properties = {
        name: {**rule, "default": defaults[name], "x-restart": True}
        for name, rule in _RULES.items()
    }
    model = _rule("string", "Model name", "The model to ask. The rest is set in config.toml.")
    properties["model.model"] = {**model, "default": "", "maxLength": 128, "x-restart": True}
    return {"type": "object", "title": "Auto group", "properties": properties}


SCHEMA = _schema()


def _fits(value: Any, rule: Mapping[str, Any]) -> bool:
    kind = rule["type"]
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "string":
        return isinstance(value, str) and value in rule["enum"]
    wanted = int if kind == "integer" else (int, float)
    if isinstance(value, bool) or not isinstance(value, wanted):
        return False
    return rule["minimum"] <= value <= rule["maximum"]


def parse(section: Mapping[str, Any]) -> Settings:
    """Never raises."""
    values: dict[str, Any] = {}
    errors: list[str] = []
    for name, rule in _RULES.items():
        if name not in section:
            continue
        if _fits(section[name], rule):
            values[name] = section[name]
        else:
            errors.append(f"{name}: {section[name]!r} is not valid, using the default")
    lowest = values.get("min_confidence", Settings.min_confidence)
    if values.get("auto_min_confidence", Settings.auto_min_confidence) < lowest:
        errors.append("auto_min_confidence is below min_confidence, raising it")
        values["auto_min_confidence"] = max(Settings.auto_min_confidence, lowest)
    model, model_error = _model(section.get("model", {}))
    return Settings(**values, model=model, model_error=model_error, errors=tuple(errors))


def _model(table: Any) -> tuple[oneshot.Backend | None, str | None]:
    try:
        model = oneshot.backend_from(table)
    except oneshot.OneShotError as error:
        return None, error.text
    if model and not _MODEL_NAME.fullmatch(model.model):
        return None, "model.model is not a model name"
    return model, None
