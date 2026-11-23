import subprocess
import time
from pathlib import Path

from tools.foreman import gitops, proc
from tools.foreman.gates import GateResult, junit_failures, normalize_test_id, regressions


def test_proc_timeout_kills_process_group(tmp_path):
    marker = tmp_path / "child_alive"
    # the child would create the marker after 3s if it survived the kill
    cmd = f"(sleep 3; touch {marker}) & sleep 30"
    t0 = time.monotonic()
    res = proc.run(cmd, cwd=tmp_path, timeout=1)
    assert res.timed_out and not res.ok
    assert time.monotonic() - t0 < 5
    time.sleep(3.5)
    assert not marker.exists()


def test_proc_success(tmp_path):
    res = proc.run(["echo", "hi"], cwd=tmp_path, timeout=5)
    assert res.ok and res.output.strip() == "hi"


def test_junit_failures(tmp_path):
    xml = tmp_path / "r.xml"
    xml.write_text(
        '<testsuites><testsuite>'
        '<testcase classname="tests.a" name="ok"/>'
        '<testcase classname="tests.a" name="bad"><failure/></testcase>'
        '<testcase classname="" name="tests.b"><error/></testcase>'
        '</testsuite></testsuites>'
    )
    assert junit_failures(xml) == ["tests.a::bad", "tests.b"]


def test_regressions_only_new_failures():
    base = {"unit": GateResult("unit", ok=False, failures=["t::old"])}
    same = {"unit": GateResult("unit", ok=False, failures=["t::old"])}
    worse = {"unit": GateResult("unit", ok=False, failures=["t::old", "t::new"])}
    fixed = {"unit": GateResult("unit", ok=True, failures=[])}
    assert regressions(same, base) == []
    assert regressions(fixed, base) == []
    regs = regressions(worse, base)
    assert len(regs) == 1 and "t::new" in regs[0].details


def test_regressions_ignore_rootdir_prefix():
    # PR-00 pilot: removing tests/pytest.ini moved pytest's rootdir, so the SAME failing test
    # was reported with a 'tests.' prefix and counted as a new failure.
    base = {"unit": GateResult("unit", ok=False,
                               failures=["test_description_parser.TestDescriptionParser::test_generate_php_config",
                                         "test_service_health"])}
    cur = {"unit": GateResult("unit", ok=False,
                              failures=["tests.test_description_parser.TestDescriptionParser::test_generate_php_config"])}
    assert regressions(cur, base) == []
    assert normalize_test_id("tests.users.test_api::test_x") == "test_api::test_x"
    assert normalize_test_id("tests.test_scraper_reconciliation") == "test_scraper_reconciliation"


def test_regressions_command_gate():
    base = {"compile": GateResult("compile", ok=True)}
    assert regressions({"compile": GateResult("compile", ok=False, tail="SyntaxError")}, base)
    assert regressions({"compile": GateResult("compile", ok=True)}, base) == []
    assert regressions({"compile": GateResult("compile", ok=False, timed_out=True)}, base)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_merged_prs_from_trailers_and_worktree(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("1")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    (repo / "a.txt").write_text("2")
    _git(repo, "commit", "-qam", "PR-05: fix\n\nDebt-PR: PR-05\nDebt-Risk: green (1)")

    merged = gitops.merged_prs(repo, "main")
    assert set(merged) == {"PR-05"}

    wt = tmp_path / "wt"
    base = gitops.rev_parse(repo, "main")
    gitops.add_worktree(repo, wt, "debt/pr-02-x", base)
    (wt / "b.txt").write_text("new\n")
    files = gitops.numstat(wt, base)
    assert "b.txt" in files
    assert gitops.commit_all(wt, "PR-02: x\n\nDebt-PR: PR-02\n")
    msg = gitops.git("log", "-1", "--format=%B", "debt/pr-02-x", cwd=repo)
    gitops.squash_merge(repo, "debt/pr-02-x", "main", msg)
    assert set(gitops.merged_prs(repo, "main")) == {"PR-05", "PR-02"}
    gitops.remove_worktree(repo, wt, "debt/pr-02-x")
    assert not wt.exists() and not gitops.branch_exists(repo, "debt/pr-02-x")
