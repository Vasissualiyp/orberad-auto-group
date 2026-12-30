"""The badge on an open list: the real server, an agent of the fake harness and a fake model."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from orberad.kernel.paths import Paths
from orberad.testing import browser, plugins
from orberad.testing.web import PERSON, ServerProcess
from playwright.sync_api import expect

from fakes.model import FakeModel, demo

pytestmark = pytest.mark.e2e

TREE = Path(__file__).resolve().parents[2]
CONFIG = """[plugins.auto-group]
enabled = true
interval_s = 10

[plugins.auto-group.model]
kind = "http"
url = "{url}"
model = "a-small-model"
"""


def test_the_badge_comes_and_goes_on_an_open_list(tmp_path: Path, real_tmux_bin: str) -> None:
    answer = threading.Event()

    def held(system: str):
        answer.wait(60)
        return demo(system)

    home = plugins.home_with(TREE)
    # the isolation fixture ends the tmux server of its own ORBERAD_HOME only
    env = {**os.environ, "ORBERAD_HOME": str(home), "ORBERAD_TMUX_BIN": real_tmux_bin}
    work = tmp_path / "work"
    work.mkdir()

    def orberad(*args: str) -> None:
        command = [sys.executable, "-P", "-c", PERSON, *args]
        subprocess.run(command, env=env, check=True, timeout=60)

    with FakeModel(held) as model:
        Paths.from_env(env).config_file.write_text(CONFIG.format(url=model.url))
        orberad("new", "-k", "fake", "-C", str(work), "sort the scratch notes")
        try:
            with (
                ServerProcess(env={"ORBERAD_HOME": str(home)}) as server,
                browser.browser_page(viewport=browser.DESKTOP) as page,
            ):
                watch = browser.watch_console(page)
                browser.paired_page(server, page)
                expect(page.locator(".card").first).to_be_visible()
                badge = page.locator(".card .badge", has_text="→ Demo work")
                expect(badge).to_have_count(0)
                answer.set()  # the page is open: the badge has to come to it
                # the list paints by itself only every 30 s
                expect(badge).to_be_visible(timeout=10_000)
                ref = page.locator(".card[data-ref]").first.get_attribute("data-ref")
                orberad("auto-group", "accept", ref)
                expect(badge).to_have_count(0, timeout=10_000)
                browser.assert_clean(watch)
        finally:
            answer.set()
            _end_tmux(env, real_tmux_bin)


def _end_tmux(env: dict, tmux: str) -> None:
    ident = json.loads((Paths.from_env(env).state_dir / "instance.json").read_text())["id"]
    socket = Path(f"/tmp/orberad-{os.getuid()}") / f"{ident}.sock"
    subprocess.run([tmux, "-S", str(socket), "kill-server"], capture_output=True, check=False)
