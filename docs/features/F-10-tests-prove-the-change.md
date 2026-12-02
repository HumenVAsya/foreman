# F-10: the PR's tests must prove the change

**Problem (the oracle problem).** The implementer writes the code and its tests. A test can pass for the wrong
reason: it never exercises the change. The reviewer's `tests_prove_change` item judged this by reading only.

**Check.** After the gates pass and the commit is made, foreman copies the PR's added and changed files under
`test_paths` onto the untouched base commit (a throwaway detached worktree) and runs the configured command on the
changed test *modules* only:

| result on base | status | effect |
|---|---|---|
| at least one test fails, or the modules cannot even be imported | `proves` | none: the tests depend on the change |
| every test passes | `proves_nothing` | `+risk.dynamic.tests_pass_on_base` points (default 2), warning in the log |
| timeout, or nothing collected | `inconclusive` | reported only |
| not configured, no changed test modules, or a `skip_change_types` PR | `skipped` | none |

The result goes into the reviewer's "Automated checks" (so `tests_prove_change` is judged with the fact in hand), into
the PR report (`## Tests vs base`) and into `state.json` (`proof`).

**Configuration** (project `foreman.yaml`):

```yaml
prove:
  cmd: "uv run pytest -q -p no:cacheprovider -m 'not db' {files}"   # {files}: changed test modules, shell-quoted
  timeout: 600
  modules: ["test_*.py", "*_test.py"]                  # default
  skip_change_types: [architecture, docs, tests_only]   # default: base must stay green for refactors
risk:
  dynamic:
    tests_pass_on_base: 2
```

Not an override: a PR whose tests prove nothing is not forced to red; it costs points like `no_tests`.

**Code:** `foreman/proof.py`; called from `Pipeline.run` after the commit, before the review.
**Tests:** `tests/test_f10_proof.py` (real git repos and pytest runs: failing on base, passing on base, import error,
fixtures copied, deleted tests, skips, empty module, report and review lines).
