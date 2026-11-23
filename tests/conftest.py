from pathlib import Path

import pytest

from tools.foreman.backlog import Backlog
from tools.foreman.config import load_policy

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def policy():
    return load_policy(REPO_ROOT)


@pytest.fixture
def backlog(policy):
    return Backlog.load(policy.roadmap_yaml)


@pytest.fixture(autouse=True)
def _no_real_agents(monkeypatch):
    """Tests never start a real agy agent (cost, time, flakiness). A test that needs the command line patches
    agents.agy_bin itself; any call that slips through fails fast as 'agent unavailable'."""
    from tools.foreman import agents

    def unavailable() -> str:
        raise agents.AgentError("agy is disabled in tests")

    monkeypatch.setattr(agents, "agy_bin", unavailable)
