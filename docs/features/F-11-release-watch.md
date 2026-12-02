# F-11: release watch (did production get better?)

**Problem.** foreman knew whether a PR reached production (drift, F-01), not whether the product got better or
worse. The project knows its own numbers; foreman did not ask.

**Check.** `foreman drift` (area `watch`) takes the release tag production runs, asks the project for metrics of that
release and of up to `lookback` earlier releases in one command, and compares it with the **newest earlier release
that has at least `min_samples`** (a release deployed for an hour is skipped as a comparison point).

| per metric | verdict |
|---|---|
| fewer than `min_samples` on either side | too few samples |
| `kind: rate` (a share 0..1) worse by ≥ `rate_pp` percentage points | worse → **warn** finding `watch:regressed:<release>:<metric>` |
| other kinds worse by ≥ `relative_pct` % | worse → **warn** |
| better by the same margins | better |
| otherwise | unchanged |

Always one info finding `watch:<release>` with the full table (`foreman drift --all`, `--json`). The current release
with too few samples gives "too early". A failing command is a warn finding, never a crash. Accept a known regression
in `drift.accepted` with a reason, like any other finding. `cycle analyze` reads drift, so regressions become input of
the next cycle.

**Contract with the project** (project `foreman.yaml`):

```yaml
drift:
  watch:
    cmd: "uv run python -m tools.reports metrics --json {releases}"   # {releases}: tags, shell-quoted
    timeout: 300
    min_samples: 10
    rate_pp: 5
    relative_pct: 25
    lookback: 5
```

The command prints (the last JSON object in its output is used):

```json
{"releases": {"rel-2026-12-02-2": {
  "landing_ok_rate": {"value": 0.95, "n": 63, "better": "up", "kind": "rate", "label": "landings ok"},
  "ticket_minutes_median": {"value": 8.1, "n": 21, "better": "down", "kind": "number", "label": "ticket minutes"}}}}
```

The command may refresh the project's own metrics store; it must not touch git or the project's code.

**Code:** `foreman/watch.py` (fetch, judge, compare), `check_watch` in `foreman/drift.py`.
**Tests:** `tests/test_f11_watch.py` (thresholds, comparison point selection, drift end to end with a fake metrics
command and a production clone on a tag).
