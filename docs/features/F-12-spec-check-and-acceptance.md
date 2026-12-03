# F-12: spec check and acceptance criteria

**Problem.** foreman checked the code thoroughly and the spec hardly at all. A gap in the spec became a guess by the
implementer, and "Verification" was prose nobody could run: `verify 0 cmd(s)` on almost every PR.

## 1. Acceptance criteria name tests

A spec gets an **Acceptance** block. One bullet per behaviour, in the form "Given … when … then …", each naming the
test that proves it (`path.py::test_name`, a class test as `path.py::TestX::test_y`):

```markdown
**Acceptance**
- Given an -SS landing whose form was replaced by a `gooffer` link, when the AI editor validates it, then nothing is
  rolled back → `tests/test_ai_landing_editor.py::test_ss_landing_without_form_is_valid`
- Given a rollback, then result.json has the warning `ai_editor_rolled_back`
  → `tests/test_scraper.py::test_rollback_is_a_warning`
```

The implementer is told to write exactly these tests. The spec refresher may not change this block (like
**Verification**).

## 2. Spec check before any work

`foreman spec check PR-XX` and, with `spec_check.enabled`, at the start of every fresh `run` (before the baseline):

- mechanical: required sections (default Why, Changes, Verification → error), recommended sections (default
  Not in this PR, Acceptance → warning), criteria without a test, acceptance tests outside `test_paths`, referenced
  files that do not exist (info: new files, or a stale path);
- critic agent (`spec_check.critic`, no tools): gaps, ambiguity, contradictions with the project context
  (`context_file`) and recorded decisions (titles from `decisions_dir`), untestable criteria. Every issue carries the
  question the owner should answer.

`mode: warn` (default) reports and goes on; `mode: block` stops `run` on an error (a missing required section or a
critic blocker) until the spec is fixed or `--force`. The result is in the PR report (`## Spec check`) and in
`state.json`.

## 3. Each criterion proven on base

After F-10 runs the PR's changed test modules on the base commit, every criterion gets a status:

| status | meaning |
|---|---|
| proven | every named test exists in the PR and fails on base (or its module cannot run on base) |
| not_proven | a named test passes on base: it exists already (file unchanged) or it does not exercise the change |
| missing | a named test does not exist in the PR |
| untested | the criterion names no test |

Any criterion that is not proven costs `risk.dynamic.acceptance_unproven` points once (default 2). The reviewer sees
the list in "Automated checks"; the report has `## Acceptance`.

## Configuration (project `foreman.yaml`)

```yaml
spec_check:
  enabled: true
  mode: warn                       # warn | block
  required_sections: [Why, Changes, Verification]
  recommended_sections: ["Not in this PR", Acceptance]   # [] switches the warnings off
  decisions_dir: docs/decisions
  critic:
    model: gemini-4-hydrogen-high
    timeout: 600
    sandbox: true
risk:
  dynamic:
    acceptance_unproven: 2
```

**Code:** `foreman/acceptance.py`, `foreman/speccheck.py`, `foreman/prompts/spec_critic.md`; `cmd_spec` in
`foreman/cli.py`; step 0 and the coverage after F-10 in `Pipeline.run`.
**Tests:** `tests/test_f12_spec_check.py`.
