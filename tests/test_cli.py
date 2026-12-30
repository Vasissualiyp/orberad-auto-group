"""`orberad auto-group` as a process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from orberad.kernel.paths import Paths
from orberad.model.types import Agent
from orberad.testing.agents import make_context
from orberad.testing.web import PERSON

from fakes.model import FakeModel

SRC = Path(__file__).resolve().parent.parent / "src"
REF = "box1/fake-0a1b2c3d4e5f"


def configure(url: str = "", hub: str = "", **settings) -> None:
    lines = ["[plugins]", 'extra = ["orberad_auto_group:contributor"]', "[plugins.auto-group]"]
    lines += [f"{key} = {json.dumps(value)}" for key, value in settings.items()]
    if url:
        lines += ["[plugins.auto-group.model]", 'kind = "http"', 'api = "openai"']
        lines += [f'url = "{url}"', 'model = "a-small-model"']
    if hub:
        lines += ["[fleet]", f'hub = "{hub}"']
        lines += ["[[hosts]]", f'name = "{hub}"', 'mode = "off"']
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text("\n".join(lines) + "\n")


def one_agent(tmp_path: Path) -> None:
    store = make_context(tmp_path).store  # the same ORBERAD_HOME as the command's
    store.create(
        Agent(key=REF.split("/")[1], host="box1", kind="fake", cwd="/tmp", task="write notes")
    )


def orberad(*argv: str, expect: int = 0, agent: bool = False) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": f"{SRC}{os.pathsep}{os.environ.get('PYTHONPATH', '')}"}
    # The tests may run inside an agent: PERSON stands in for the person.
    how = ["-m", "orberad"] if agent else ["-c", PERSON]
    if agent:
        env["ORBERAD_AGENT"] = "claude-0a1b2c3d4e5f"
    done = subprocess.run(
        [sys.executable, "-P", *how, "auto-group", *argv],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == expect, done.stdout + done.stderr
    return done


def test_listing_without_anything() -> None:
    configure()
    said = orberad().stdout
    assert "no suggestions" in said and "not enabled" in said
    assert "mode: suggest, model: none, calls today: 0/60" in said


def test_dry_run_run_accept(tmp_path: Path) -> None:
    with FakeModel() as model:
        configure(model.url)
        one_agent(tmp_path)
        said = orberad("run", "--dry-run").stdout
        assert f"{REF}  -> new group Demo work  [suggested, conf 0.90, called]" in said
        assert "no suggestions" in orberad().stdout
        rows = json.loads(orberad("run", "--json").stdout)["rows"]
        assert rows[0]["ref"] == REF and rows[0]["called"] and not rows[0]["written"]
        said = orberad().stdout
        assert f"{REF}  -> new group Demo work" in said and "calls today: 1/60" in said
        assert json.loads(orberad("--json").stdout)["suggestions"][0]["ref"] == REF
        assert "moved to Demo work" in orberad("accept", REF).stdout
        assert "nothing to place" in orberad("run").stdout
        assert len(model.requests) == 2
    orberad("accept", REF, expect=4)
    orberad("dismiss", REF, expect=4)


def test_dismiss(tmp_path: Path) -> None:
    with FakeModel() as model:
        configure(model.url)
        one_agent(tmp_path)
        orberad("run")
        assert "dismissed" in orberad("dismiss", REF).stdout
        assert "[dismissed]" in orberad("run").stdout
        assert len(model.requests) == 1


def test_off_the_hub() -> None:
    configure("http://127.0.0.1:1", hub="box9")
    assert "run it on the hub box9" in orberad("run", expect=3).stderr
    assert "made on the hub box9" in orberad().stdout


def test_without_a_model() -> None:
    configure()
    assert "no model configured" in orberad("run", expect=2).stderr


def test_not_inside_an_agent() -> None:
    with FakeModel() as model:
        configure(model.url)
        for argv in (["run"], ["accept", REF], ["dismiss", REF]):
            assert "an agent cannot run" in orberad(*argv, expect=3, agent=True).stderr
        assert model.requests == []
