"""The page in a real browser over the fixture server, with a fake model."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import browser, web
from playwright.sync_api import expect

from fakes.model import FakeModel

pytestmark = pytest.mark.e2e

SRC = Path(__file__).resolve().parents[2] / "src"
LOOKS = [(size, scheme) for size in ("desktop", "phone") for scheme in ("light", "dark")]

_FETCH = """async ([path, body]) => {
  const session = await (await fetch('/api/session')).json();
  const init = body === null ? {} : {
    method: 'POST',
    headers: {'content-type': 'application/json', 'x-actl-csrf': session.csrf,
              'x-actl-via': 'click'},
    body: JSON.stringify(body),
  };
  const answer = await fetch(path, init);
  return [answer.status, await answer.json()];
}"""


def fetch(page, path: str, body=None):
    status, answer = page.evaluate(_FETCH, [path, body])
    assert status == 200, answer
    return answer


def configure(url: str) -> None:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(
        '[plugins]\nextra = ["actl_auto_group:contributor"]\n'
        "[plugins.auto-group]\nenabled = true\ninterval_s = 10\n"
        '[plugins.auto-group.model]\nkind = "http"\n'
        f'url = "{url}"\nmodel = "a-small-model"\n'
    )


def suggestions(page, at_least: int) -> list[dict]:
    deadline = time.monotonic() + 30
    while True:
        found = fetch(page, "/api/x/auto-group/suggestions")["suggestions"]
        if len(found) >= at_least:
            return found
        assert time.monotonic() < deadline, f"only {len(found)} suggestions"
        time.sleep(0.5)


def test_suggest_look_accept_dismiss(tmp_path: Path) -> None:
    shots = Path(os.environ.get("SHOTS_DIR") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    env = {"PYTHONPATH": os.pathsep.join([str(SRC), os.environ.get("PYTHONPATH", "")])}
    with FakeModel() as model:
        configure(model.url)
        with web.ServerProcess("--fixture", "--seed", "0", "--clock", "manual", env=env) as server:
            cookies = None
            for number, (size, scheme) in enumerate(LOOKS):
                viewport = browser.PHONE if size == "phone" else browser.DESKTOP
                with browser.browser_page("chromium", viewport, scheme) as page:
                    watch = browser.watch_console(page)
                    if cookies is None:  # the pairing link is good once
                        browser.paired_page(server, page)
                        cookies = page.context.cookies()
                    else:
                        page.context.add_cookies(cookies)
                        page.goto(server.url)
                    if number == 0:
                        for text in ("write notes", "sort notes"):
                            started = {"kind": "fake", "cwd": "/tmp", "prompt": text}
                            fetch(page, "/api/new", started)
                    suggestions(page, 2)
                    look(page, server, shots / f"{size}-{scheme}")
                    if number == len(LOOKS) - 1:
                        act(page, server, shots)
                    browser.assert_clean(watch)


def look(page, server, name: Path) -> None:
    page.goto(server.url.rstrip("/") + "/app/agents")
    expect(page.get_by_role("heading", name="Agents").first).to_be_visible()
    # pushed by hand, so that "back" stays inside the running app
    page.evaluate("""() => {
      history.pushState({}, '', '/app/x/auto-group');
      dispatchEvent(new PopStateEvent('popstate'));
    }""")
    rows = page.get_by_test_id("ag-row")
    expect(rows.first).to_be_visible()
    expect(rows.filter(has_text=re.compile('→ new group "Demo work"')).first).to_be_visible()
    page.screenshot(path=f"{name}-page.png")
    page.go_back()  # to the list of agents, without loading the app again
    page.wait_for_url(re.compile(r"/app/agents"))
    graph = page.get_by_role("radio", name="Graph")
    if graph.count() and graph.is_checked():  # a wide window may open the graph
        page.get_by_role("radio", name="List").check()
    badge = page.locator(".card .badge").filter(has_text="→ Demo work").first
    expect(badge).to_be_visible()
    badge.scroll_into_view_if_needed()
    page.screenshot(path=f"{name}-list.png")
    page.goto(server.url.rstrip("/") + "/app/x/auto-group")


def act(page, server, shots: Path) -> None:
    rows = page.get_by_test_id("ag-row")
    expect(rows.first).to_be_visible()
    # followed by agent: the worker may add rows meanwhile
    ref = rows.first.get_attribute("data-ref")
    row = page.locator(f'[data-ref="{ref}"]')
    row.get_by_test_id("ag-accept").click()
    expect(row).to_have_count(0)
    expect(page.get_by_text("Moved to Demo work")).to_be_visible()
    page.screenshot(path=str(shots / "after-accept.png"))
    registry = fetch(page, "/api/groups")
    (made,) = [g for g in registry["groups"] if g["name"] == "Demo work"]
    assert registry["assign"][ref]["group"] == made["id"]
    other = rows.first.get_attribute("data-ref")
    row = page.locator(f'[data-ref="{other}"]')
    row.get_by_test_id("ag-dismiss").click()
    expect(row).to_have_count(0)
