from pathlib import Path

import pytest

from foreman.backlog import Backlog
from foreman.config import load_policy

# a realistic project: the configuration and roadmap of the first project foreman ran (automation), frozen
REPO_ROOT = Path(__file__).resolve().parent / "fixtures" / "automation"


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
    from foreman import agents

    def unavailable() -> str:
        raise agents.AgentError("agy is disabled in tests")

    monkeypatch.setattr(agents, "agy_bin", unavailable)
