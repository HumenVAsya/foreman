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
