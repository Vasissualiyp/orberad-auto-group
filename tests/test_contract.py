"""Core accepts the tree and holds everything it contributes."""

from __future__ import annotations

from pathlib import Path

import pytest
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins

TREE = Path(__file__).resolve().parent.parent
CONFIG = "[plugins.auto-group]\nenabled = true\ninterval_s = 10\n"


def test_the_tree_passes_the_check() -> None:
    assert plugins.contract(TREE) == []


@pytest.mark.parametrize("text", ["", CONFIG])
def test_everything_is_registered(text: str, tmp_path: Path) -> None:
    home = tmp_path / "home-with-config"
    paths = Paths.from_env({"ACTL_HOME": str(home)})
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text(text)
    found = plugins.boot_with(TREE, home=home)
    assert plugins.report_of(found, "auto-group").status == "ok"
    items = found.points.items
    routes = {
        (r.method, r.path): r.policy
        for r in items("core.routes")
        if r.path.startswith("/api/x/auto-group/")
    }
    assert routes[("GET", "/api/x/auto-group/suggestions")].role == "viewer"
    for name in ("accept", "dismiss"):
        policy = routes[("POST", f"/api/x/auto-group/{name}")]
        assert (policy.role, policy.human, policy.csrf) == ("owner", True, True)
        assert policy.audit == f"auto-group.{name}"
    (worker,) = [w for w in items("core.workers") if w.id == "auto-group"]
    assert worker.every == (10 if text else 60.0)
    assert "auto-group.changed" in [e.name for e in items("core.sse_events")]
    (bundle,) = [a for a in items("core.assets") if a.owner == "auto-group"]
    assert bundle.surface == "app"
    assert all(Path(bundle.directory, entry).is_file() for entry in bundle.entries)
    assert "auto-group" in [c.name for c in items("core.cli")]
    assert "auto-group" in [s.owner for s in items("core.settings")]
    found.services.require("auto-group.app", ">=1,<2")
