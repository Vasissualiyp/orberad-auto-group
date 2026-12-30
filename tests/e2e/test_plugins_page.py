"""The plugin on core's Plugins page, served from this tree, with its generated settings.

The real server: the fixture server's Plugins page lists only its own made-up plugins.
Screenshots go to $SHOTS_DIR when it is set, else to the test's tmp dir.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from agentctl_core.testing import plugins
from agentctl_core.testing.web import ServerProcess

pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.e2e

TREE = Path(__file__).resolve().parents[2]


def test_the_plugins_page_shows_it_with_its_settings(tmp_path: Path) -> None:
    from agentctl_core.testing import browser
    from playwright.sync_api import expect

    shots = Path(os.environ.get("SHOTS_DIR") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    home = plugins.home_with(TREE)
    cookies = None
    with ServerProcess(env={"ACTL_HOME": str(home)}) as server:
        for size in ("DESKTOP", "PHONE"):
            viewport = getattr(browser, size)
            with browser.browser_page(viewport=viewport) as page:
                watch = browser.watch_console(page)
                if cookies is None:  # the pairing link is good once
                    browser.paired_page(server, page)
                    cookies = page.context.cookies()
                else:
                    page.context.add_cookies(cookies)
                page.goto(server.url + "app/plugins")
                row = page.locator("section[data-plugin='auto-group']")
                expect(row).to_have_attribute("data-state", "ok")
                expect(row).to_contain_text("Auto group")
                row.scroll_into_view_if_needed()
                page.screenshot(path=shots / f"plugins-{size.lower()}.png", full_page=True)
                row.get_by_role("link", name="Settings").click()
                part = page.locator('.setting-part[data-owner="auto-group"]')
                expect(part).to_be_in_viewport()
                expect(part.get_by_label("Calls a day", exact=True)).to_have_value("60")
                page.screenshot(path=shots / f"settings-{size.lower()}.png")
                browser.assert_clean(watch)
