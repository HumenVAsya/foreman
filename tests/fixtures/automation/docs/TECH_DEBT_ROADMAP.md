# Tech Debt Roadmap: Step-by-Step Remediation Plan

Based on [ARCHITECTURE.md](./ARCHITECTURE.md) and [TECH_DEBT.md](./TECH_DEBT.md). Issue codes (R4, M1, A1, …) refer to TECH_DEBT.md.

> [!IMPORTANT]
> **Rules for every PR**
> 1. **Atomic.** One PR closes one issue (or a tightly related group) and can be reverted with a plain `git revert`. No other PR may depend on it being half-applied.
> 2. **Do not break current behaviour.** Any change that affects processing output ships first in **shadow mode** (log only) or behind a **feature flag** whose default keeps the old behaviour. The new behaviour is switched on in a separate, small follow-up PR once it has been verified.
> 3. **Verification is mandatory.** Every PR includes automated tests and passes the **regression checklist RC** (defined in PR-00).
> 4. **Order.** Safety net (PR-00), then Quick Wins, security, reliability, and architecture last.

---

## Stage Map

```mermaid
flowchart LR
  P0["Stage 0<br/>PR-00 Safety net"] --> P1["Stage 1: Quick Wins<br/>PR-01 … PR-11"]
  P1 --> P2["Stage 2: Security & environment<br/>PR-12 … PR-16"]
  P1 --> P3["Stage 3: Processing reliability<br/>PR-17 … PR-23"]
  P2 --> P3
  P3 --> P4["Stage 4: Architecture<br/>PR-24 … PR-32"]
```

## Summary Table

| PR | Title | Closes | I/E | Change type | Depends on |
|---|---|---|---|---|---|
| **PR-00** | Tests without PostgreSQL + landing checklist | M10 (partial) | 3/1 | tests & tooling only | — |
| **PR-01** | Fix the truncated-LLM-output guard | R15 | 4/1 | shadow → enforce | PR-00 |
| **PR-02** | SFTP timeouts | R3 | 4/1 | safe | PR-00 |
| **PR-03** | LLM & `agy` timeouts | R14 | 4/1 | safe | PR-00 |
| **PR-04** | Shared subprocess helper + timeouts for `wget`/`ffmpeg`/archivers | R1 | 5/2 | safe | PR-00 |
| **PR-05** | Fix `/health` | R8 | 3/1 | safe | PR-00 |
| **PR-06** | Tracker task lifecycle | R7 | 3/1 | safe | PR-00 |
| **PR-07** | Single tracker + queue deduplication | R6 | 4/2 | flag | PR-06 |
| **PR-08** | "Board unavailable" ≠ "board empty" | R17 | 3/1 | safe | PR-00 |
| **PR-09** | Honest ticket status | R4 | 5/2 | shadow → enforce | PR-00 |
| **PR-10** | Retries instead of a permanent `failed` | R5 | 4/2 | flag | PR-09 |
| **PR-11** | Absolute `storage` path | R16 | 2/1 | safe | PR-00 |
| PR-12 | Secrets out of code + rotation | M1, M3 | 5/2 | breaking-config (fail-fast) | Stage 1 |
| PR-13 | Server registry in config + exact mode detection | M2 | 4/3 | shadow → enforce | PR-12 |
| PR-14 | Docker = Mac: tools, self-check, dependencies | M9 | 4/2 | safe | PR-04 |
| PR-15 | TLS certificate verification | R10 | 3/1 | flag | PR-00 |
| PR-16 | Full backup for the AI agent | R13 | 4/3 | safe | PR-33 |
| PR-17 | Golden tests for landing stages | M10 | 3/3 | tests only | PR-00 |
| PR-18 | PHP-safe HTML editing | R18 | 4/3 | safe (golden) | PR-17 |
| PR-19 | Atomic processing in a staging directory | R12 | 4/3 | flag | PR-17 |
| PR-20 | Remove the video compression race | R11 | 4/3 | safe | PR-17 |
| PR-21 | Stream downloads to disk | R9 | 3/2 | safe | PR-00 |
| PR-22 | Move blocking code off the event loop | R2 | 3/2 | safe | PR-04 |
| PR-23 | Unified logging with ticket ID | M6 | 2/1 | safe | PR-00 |
| PR-24 | `LandingContext` + single main-file finder | M4, M5 | 3/3 | safe (golden) | PR-17 |
| PR-25 | Business rules into a `policy` module | A2 | 4/3 | safe (golden) | PR-24 |
| PR-26 | Step pipeline instead of the god method (per landing) | A1, A7 | 5/4 | safe (golden) | PR-25 |
| PR-27 | Ticket-level steps, thin `scraper` | A1, A3, A10 | 4/3 | safe (golden) | PR-26 |
| PR-28 | Dead code, private reach-ins, stale test | A6, A9 | 3/2 | safe | PR-27 |
| PR-29 | Single `agy` wrapper; decision on legacy fixer | A8 | 3/3 | safe | PR-27 |
| PR-30 | Retention for `storage/` and Redis | M8 | 3/2 | flag | PR-11, PR-10 |
| PR-31 | Parallel ticket processing | M7 | 4/4 | flag | PR-19, PR-07, PR-22 |
| PR-32 | Update README and Makefile | M13 | 1/1 | docs | after any PR |
| PR-33 | Landing trace: donor, per-stage log and diffs | cycle 2026-11-C1 | 4/3 | safe | PR-23 |
| PR-34 | The queue never stops silently | cycle 2026-11-C1 | 3/2 | safe | PR-00 |
| PR-35 | QA fix command (run_qa.py) and the case base | owner QA loop (C2 candidate) | 5/3 | safe | PR-16, PR-33 |
| PR-36 | Reference inventory of a finished landing | landing hygiene (C2 candidate) | 3/2 | safe | PR-33 |
| PR-37 | Donor `<head>` tags and links | landing hygiene (C2 candidate) | 4/2 | flag | PR-36 |
| PR-38 | All data URIs become files | landing hygiene (C2 candidate) | 3/2 | flag | PR-36 |
| PR-39 | A readable folder layout (local files) | landing hygiene (C2 candidate) | 4/4 | flag (off by default) | PR-36, PR-38, PR-16 |
| PR-40 | Markup validation and safe repairs | landing hygiene (C2 candidate) | 3/3 | flag | PR-36 |
| PR-41 | Prettier as the last step | landing hygiene (C2 candidate) | 2/2 | flag | PR-40 |
| PR-42 | Model names from settings; off gemini-3.8-flash | urgent (decision 0013) | 4/1 | safe | PR-00 |
| PR-43 | Storage by day | owner workflow (C2 candidate) | 4/2 | safe | PR-35 |
| PR-44 | External assets become local files | landing hygiene (split from PR-39) | 3/2 | flag | PR-39 |
| PR-45 | Inline `<style>` blocks become CSS files | landing hygiene (split from PR-39) | 3/2 | flag | PR-39 |
| PR-46 | An agent places what PR-39 left in the root | landing hygiene (split from PR-39) | 3/3 | flag (off by default) | PR-39 |
| PR-47 | Video: try every stream found on the donor | urgent (2026-12-01, ticket 27513) | 5/2 | flag (kill switch, on) | PR-33 |
| PR-48 | Browser fallback for video streams | video (split from PR-47) | 4/3 | flag (off by default) | PR-49 |
| PR-49 | The VSL stage only for VSL landings, never silent | video (split from PR-47; ticket 28591) | 5/2 | safe | PR-47 |
| PR-50 | pandavideo: the right video, a protected player named as such | video (split from PR-47) | 3/1 | safe | PR-47 |
| PR-51 | Asset layout: judge only what the stage broke | landing hygiene (PR-39 follow-up, ticket 28160) | 3/1 | flag (off by default) | PR-39 |

## Status

<!-- foreman:status:prs:begin -->
**30 of 56 roadmap PRs merged.** Generated by `foreman docs` from the PR trailers in git; do not edit by hand. Release and soak timing: `foreman status`.

| PR | Title | Type | Status |
|---|---|---|---|
| PR-00 | Tests without PostgreSQL + landing regression checklist | tests_only | ✅ merged |
| PR-01 | Fix truncated-LLM-output guard (warn mode) | shadow | ✅ merged · shadow mode until PR-01b |
| PR-01b | Switch truncation guard default to enforce | enforce | ⏳ after 7 d soak of PR-01 in production · 🔒 manual only |
| PR-02 | SFTP timeouts | safe | ✅ merged |
| PR-03 | LLM and agy timeouts | safe | ✅ merged |
| PR-04 | Shared subprocess helper + timeouts for wget/ffmpeg/archivers | safe | ✅ merged |
| PR-05 | Fix /health endpoint (missing await) | safe | ✅ merged |
| PR-06 | Tracker task lifecycle | safe | ✅ merged |
| PR-07 | Single tracker + queue deduplication | flag | ✅ merged |
| PR-08 | Board unavailable is not board empty | safe | ✅ merged |
| PR-09 | Honest ticket status (shadow mode) | shadow | ✅ merged · shadow mode until PR-09b |
| PR-09b | Enable strict ticket status | enforce | ⏳ after 7 d soak of PR-09 in production · 🔒 manual only |
| PR-10 | Retries instead of permanent failed set (flag off) | flag | ✅ merged · off by default (`TICKET_RETRY_ENABLED=false`); no roadmap PR switches it on |
| PR-11 | Absolute storage path | safe | ✅ merged |
| PR-12 | Secrets out of code + rotation | breaking_config | 🟦 ready · 🔒 manual only |
| PR-13 | Server registry in config + exact mode detection (shadow) | shadow | ⬜ waits for PR-12 |
| PR-13b | Switch to exact mode detection | enforce | ⬜ waits for PR-13 · 🔒 manual only |
| PR-14 | Docker = Mac (tools, self-check, dependencies) | breaking_config | 🟦 ready · 🔒 manual only |
| PR-15 | TLS certificate verification | flag | 🟦 ready |
| PR-16 | Full backup for the AI agent | safe | ✅ merged |
| PR-17 | Golden tests for landing stages | tests_only | ✅ merged |
| PR-18 | PHP-safe HTML editing | safe | ✅ merged |
| PR-19 | Atomic processing in a staging directory | flag | 🟦 ready |
| PR-20 | Remove the video compression race | safe | ✅ merged |
| PR-21 | Stream downloads to disk | safe | 🟦 ready |
| PR-22 | Move blocking code off the event loop | safe | 🟦 ready |
| PR-23 | Unified logging with ticket ID | safe | ✅ merged |
| PR-24 | LandingContext + single main-file finder | architecture | 🟦 ready |
| PR-25 | Business rules into policy module | architecture | ⬜ waits for PR-24 |
| PR-26 | Step pipeline per landing | architecture | ⬜ waits for PR-25 · 🔒 manual only |
| PR-27 | Ticket-level steps, thin scraper | architecture | ⬜ waits for PR-26 · 🔒 manual only |
| PR-28 | Dead code, private reach-ins, stale test | safe | ⬜ waits for PR-27 |
| PR-29 | Single agy wrapper; legacy fixer decision | architecture | ⬜ waits for PR-27 |
| PR-30 | Retention for storage and Redis | flag | 🟦 ready |
| PR-31 | Parallel ticket processing | flag | ⬜ waits for PR-19, PR-22 · 🔒 manual only |
| PR-32 | Update README and Makefile | docs | 🟦 ready |
| PR-33 | Landing trace (donor, per-stage log and diffs) | safe | ✅ merged |
| PR-34 | The queue never stops silently | safe | ✅ merged |
| PR-35 | QA fix command (run_qa.py) and the case base | safe | ✅ merged |
| PR-36 | Reference inventory of a finished landing | safe | ✅ merged |
| PR-37 | Donor head tags and links | flag | ✅ merged |
| PR-38 | All data URIs become files | flag | ✅ merged |
| PR-39 | A readable folder layout (local files) | flag | ✅ merged · off by default (`ASSET_LAYOUT_ENABLED=false`); no roadmap PR switches it on |
| PR-40 | Markup validation and safe repairs | flag | 🟦 ready |
| PR-41 | Prettier as the last step | flag | ⬜ waits for PR-40 |
| PR-47 | Video: try every stream found on the donor | flag | ✅ merged |
| PR-42 | Model names from settings; off gemini-3.8-flash | safe | ✅ merged |
| PR-43 | Storage by day | safe | ✅ merged |
| PR-44 | External assets become local files | flag | 🟦 ready |
| PR-45 | Inline <style> blocks become CSS files | flag | 🟦 ready |
| PR-46 | An agent places what PR-39 left in the root | flag | 🟦 ready |
| PR-48 | Browser fallback for video streams | flag | 🟦 ready |
| PR-49 | The VSL stage only for VSL landings, never silent | safe | ✅ merged |
| PR-50 | pandavideo: the right video, a protected player named as such | safe | ✅ merged |
| PR-51 | Asset layout: judge only what the stage broke | flag | 🟦 ready |
| PR-52 | -SS landings: the editor validator expects no form, a rollback is never silent | safe | ✅ merged |
<!-- foreman:status:prs:end -->

---

# Stage 0. Safety Net

## PR-00: Tests without PostgreSQL + regression checklist
**Why.** Even pure unit tests (`tests/test_llm_pipeline.py`) currently fail with `Connect call failed 127.0.0.1:5432`. The cause is the `autouse` fixture in [conftest.py](../tests/conftest.py), which creates tables in PostgreSQL. Without working tests, no subsequent PR can be verified safely.

**Changes**
- `tests/conftest.py`: make `prepare_database` **not** autouse and apply it only to `tests/users/*`, via `pytestmark` or a dedicated `tests/users/conftest.py`.
- Register a `@pytest.mark.db` marker in `pytest.ini`. DB tests are **skipped** (`pytest.skip`) when PostgreSQL is unreachable, instead of erroring.
- New script `scripts/check_landing.py <landing_dir> [--ss] [--cloak] [--internal]` that checks the **invariants of a finished landing**:
  - `index.php` or `index.html` exists;
  - for external landings, the first line of `index.php` contains `require '/usr/share/php/ARK/index.php'`;
  - `order.php` exists (except for `-ss`), and the form has `action="order.php"`;
  - the HTML has no `<?php` blocks mangled into comments (`<!--?php`);
  - there are no references to external `*.js` other than an allowlist (`arkush.click`, `cdn.tailwindcss.com`);
  - `track.php` and `comeback.js` are present when the mode requires them;
  - for VSL landings, `id="container_video"` is present and `video.mp4` is ≥ 15 MB;
  - every local `src`/`href` points to a file that exists.
- New script `scripts/snapshot_ticket.py <ticket_dir>` stores a "fingerprint" of a ticket's output: file list, sizes, hashes of text files, and the `check_landing` result for each landing.
- New script `scripts/diff_snapshot.py old.json new.json` compares two fingerprints.

**Regression checklist RC (referenced by every later PR)**
1. `uv run pytest -m "not db"` is green **without** PostgreSQL running.
2. Pick **3 reference tickets** of different types (e.g. VSL `25447`, a Quiz/RD, and an `-ss` or white page) and store their fingerprints **before** the change (`baseline/`).
3. After the change, run `uv run python run_ticket.py <id> --no-move` for each reference ticket. PR-00 adds the `--no-move` flag to `run_ticket.py` so the Kanban board is not touched.
4. `check_landing.py` passes for every landing, and `diff_snapshot.py` shows no unexpected differences. The LLM is non-deterministic, so wording may vary. Structure, markers and invariants must match.

**Why it doesn't break anything.** Only tests change, plus new scripts and a new optional `--no-move` flag.

**Verification**
- `uv run pytest -m "not db"` without PostgreSQL: all non-DB tests run. They should be green, except the known-stale `test_extract_and_flatten_archive`, which is marked `xfail` with a reference to PR-28.
- `docker compose up -d postgres && uv run pytest`: all tests, including `users`, pass as before.
- `check_landing.py` on `storage/t2_25447/Megasteel-AR-KI-LP-VSL-Full-TT` produces a readable report.

**Rollback.** `git revert`.

---

# Stage 1. Quick Wins (high Impact, low Effort)

## PR-01: Fix the truncated-LLM-output guard (R15)
**Problem.**
- [description_parser.py](../app/services/description_parser.py) `parse_ticket_instructions` called `urllib.parse.urlparse`, but only `from urllib.parse import …` was imported.
- The resulting `NameError` is swallowed by an `except`, so the "Truncated model output" guard **never fires**.

**Changes**
- Replace `urllib.parse.urlparse(u)` with the already-imported `urlparse(u)`.
- The guard will be active for the first time ever and may produce false positives. Add a setting `PARSER_TRUNCATION_GUARD = "warn" | "enforce"`, default `warn`:
  - `warn`: only `logger.warning("Truncation guard WOULD reject…")`; processing continues as today.
  - `enforce`: the current logic applies (`ValueError` → `None` → ticket fails).
- Separate small PR-01b after 1–2 weeks: switch the default to `enforce` if the logs show no false positives.

**Why it doesn't break anything.** In `warn` mode the behaviour is identical to today, plus one log line.

**Verification**
- Unit test: a description with 2 landing URLs and 2 numbered groups, with the mocked LLM returning 1 landing. In `warn`, the result is returned and a warning is logged. In `enforce`, `None` is returned.
- Unit test: a normal response (2 URLs and 2 landings) passes in both modes with no warning.
- Unit test: `clean_candidate_urls` is no longer empty for valid URLs.
- RC.

## PR-02: SFTP timeouts (R3)
**Problem.** [internal_sftp.py](../app/services/landing_downloader/internal_sftp.py) `SFTPConnection.connect` called `paramiko.Transport((host, port))` with no timeouts. An unreachable server blocks the thread for minutes, and there are five servers.

**Changes**
- Open the socket with `socket.create_connection((host, port), timeout=SFTP_CONNECT_TIMEOUT)` and pass it to `paramiko.Transport(sock)`.
- Set `transport.banner_timeout`, `transport.auth_timeout`, and the SFTP channel timeout (`sftp.get_channel().settimeout(SFTP_IO_TIMEOUT)`).
- Defaults: connect 15 s, banner/auth 15 s, IO 120 s. They are configurable through `Settings` (new `sftp` group).
- Call `disconnect()` in `finally` so the connection is always closed, even on errors.

**Why it doesn't break anything.** Nothing changes for healthy servers. Unreachable ones simply fail over faster.

**Verification**
- Unit test: `SFTPConnection` to a non-routable address (`10.255.255.1`) raises within **≤ 20 s**. Mocking `socket.create_connection` makes the test instant.
- Unit test: `try_download` moves on to the next server when the first one fails (servers mocked).
- Manual: a ticket with a `/landers/` landing downloads from a real server, with no increase in duration.
- RC.

## PR-03: LLM & `agy` timeouts (R14)
**Problem.**
- [llm_pipeline.py](../app/services/llm_pipeline.py) `_call_agy` ran `agy -p` with no time limit.
- `_call_gemini` (L197) also has no timeout.
- A hang in either keeps the ticket stuck for up to 3600 s.

**Changes**
- `_call_agy`:
  - wrap `proc.communicate()` in `asyncio.wait_for(..., LLM_AGY_TIMEOUT)`, default 300 s;
  - on timeout, call `proc.kill()` and `await proc.wait()`, then raise `TimeoutError`.
  - The pipeline then falls back to the next model, because `"timed out"` is already in `_NETWORK_ERROR_MARKERS`.
- `_call_gemini`:
  - pass a timeout to the SDK HTTP client (`http_options` with `timeout`; `LLM_HTTP_TIMEOUT`, default 120 s);
  - **also** wrap the call in `asyncio.wait_for`.
- Move timeout values into `Settings` (new `llm` group).

**Why it doesn't break anything.** Normal calls finish well under the limit. Hangs now turn into a regular fallback.

**Verification**
- Unit test: put a fake `agy` binary (a shell script running `sleep 999`) on `PATH`. `_call_agy` with a 1 s timeout raises `TimeoutError`, and the process is **terminated** (assert `proc.returncode is not None` or that no process remains).
- Unit test: `generate_structured_output` with a hanging `agy` falls back to the next provider (Gemini mocked) and returns a result.
- Existing `test_llm_pipeline.py` tests stay green.
- RC.

## PR-04: Shared subprocess helper + timeouts for external tools (R1)
**Problem.**
- `wget` in [external_wget.py](../app/services/landing_downloader/external_wget.py) `ExternalWgetDownloader` had no timeout, and its exit code is ignored.
- `ffmpeg` in [video_compressor.py](../app/services/video_compressor.py) `VideoCompressorService` had no timeout.
- The archivers' `subprocess.run` in [downloader.py](../app/services/downloader.py) `UniversalDownloader._extract_and_flatten_archive` had no timeout either.

**Changes**
- New module `app/utils/proc.py` with `async run_cmd(cmd, timeout, cwd=None) -> CompletedProcess`. It:
  - starts the process in its own process group (`start_new_session=True`);
  - on timeout, kills the **whole group** (`os.killpg`) and raises `TimeoutError`;
  - returns the exit code, stdout and stderr.
- `wget`:
  - run it through `run_cmd` with `WGET_TIMEOUT`, default 300 s;
  - add the network flags `--timeout=30 --tries=2`;
  - **log** a non-zero exit code. Behaviour is unchanged: a partial mirror is still used, as today.
- `ffmpeg`/`ffprobe` in the compressor: `run_cmd` with `FFMPEG_TIMEOUT`, default 1800 s; ffprobe gets 60 s.
- Archivers: `subprocess.run(..., timeout=ARCHIVE_TIMEOUT)`, 600 s. Treat `TimeoutExpired` as "this tool failed, try the next one", the same way the current fallback chain behaves.

**Why it doesn't break anything.** Command arguments stay the same. Only limits and logging are added.

**Verification**
- Unit test `run_cmd`: `sleep 10` with a 1 s timeout raises `TimeoutError`, and the process **and its children** are dead (`bash -c "sleep 100 & sleep 100"` leaves no `sleep` running).
- Unit test `run_cmd`: a successful command returns exit code 0 and its stdout.
- Integration test: a local `http.server` that responds after a 60 s delay. `scrape_external` with `WGET_TIMEOUT=3` finishes in ≤ 5 s.
- Manual: compressing a real video over 100 MB still works, with the same output size and duration as before.
- RC, especially a ticket with an external landing and a video.

## PR-05: Fix `/health` (R8)
**Problem.** [routers/health.py](../app/routers/health.py) `health_check` returned a coroutine without `await`, so dependencies are never checked.

**Changes**
- `return await get_health()`.
- Do not change the `HTTPException` in the service yet. That is a separate architectural topic (A5) and affects the error envelope.

**Verification**
- API test (`@pytest.mark.db`): `GET /health/` returns 200 with `{"status_code":200,"detail":"ok","result":"working"}`.
- Unit test: with a mocked Redis that raises, `GET /health/` returns 503.
- Manual: `curl localhost:8000/health/` with docker compose running. After `docker compose stop redis`, it returns 503.

## PR-06: Tracker task lifecycle (R7)
**Problem.**
- [lifispan.py](../app/core/lifispan.py) `lifespan` called `asyncio.create_task` without keeping a reference.
- The task is never cancelled on shutdown.
- The ARQ pool and the tracker's HTTP client are never closed.

**Changes**
- Store the task in `app.state.tracker_task`.
- On shutdown, call `task.cancel()` and `await` it, ignoring `CancelledError`.
- Add `task.add_done_callback(...)` that logs an **unexpected** tracker crash at `CRITICAL`.
- In [tracker.py](../app/workers/tracker.py) `run_tracker_loop`, wrap the loop in `try/finally: await arq_pool.aclose()`.

**Why it doesn't break anything.** The polling logic is unchanged.

**Verification**
- Unit test: lifespan with a mocked `run_tracker_loop` (an infinite `sleep`). After the context exits, the task is `cancelled()`.
- Unit test: if `run_tracker_loop` raises, a `CRITICAL` log line appears.
- Manual: run `docker compose up`, then `Ctrl+C`. Shutdown is clean, with no `Task was destroyed but it is pending` warnings and no hang.

## PR-07: Single tracker + queue deduplication (R6)
**Problem.**
- The tracker can run both inside the API ([lifispan.py](../app/core/lifispan.py) `lifespan`, kept in `app.state.tracker_task` since PR-06) and as a standalone process (`run_queue.sh`).
- `enqueue_job` is called without `_job_id` ([tracker.py](../app/workers/tracker.py) `run_tracker_loop`; dedupe goes through `ticket_state.is_ticket_done_or_failed` since PR-10).

**Changes**
- Setting `RUN_TRACKER_IN_API`, default `true` (same as today). `run_queue.sh` already stops the `fastapi` container, and docker compose behaves the same as before.
- Enqueue with `enqueue_job("process_ticket_job", ticket_id, _job_id=f"ticket:{ticket_id}")`.
  - ARQ will not enqueue a job with the same ID while it is queued or its result is kept.
  - This protects against duplicates even when two trackers run.
- Extra guard: a Redis lock `SET tracker:leader <pid> NX EX 120`, refreshed on every iteration. If another tracker holds the lock, this one skips the iteration.

**Why it doesn't break anything.** The defaults keep today's behaviour. Duplicates are now simply rejected.

**Verification**
- Unit test (fakeredis or Redis in docker): two enqueues with the same `ticket_id` produce exactly 1 job in `arq:queue`.
- Unit test: two "trackers" sharing one Redis; only one becomes leader.
- Manual: run `uv run python -m app.workers.tracker` and `uvicorn` at the same time. The logs show only one "Enqueued ticket #…" per ticket.
- RC.

## PR-08: "Board unavailable" ≠ "board empty" (R17)
**Problem.** [scraper.py](../app/services/scraper.py) `KanbanScraper.get_todo_tickets` returned `[]` on error, so an expired session looks like "no new tickets".

**Changes**
- `get_todo_tickets` **raises** `BoardUnavailable` on network errors.
- If the `status_3` column is missing **and** the page looks like a login page (login form present, or a redirect to `/auth`), it raises `BoardSessionExpired`.
- The tracker catches both, logs an `ERROR` with a clear message ("Arkdesk session is invalid, update SCRAPER_SESSION_TOKEN"), and keeps looping. The loop behaviour does not change.
- Count consecutive errors; after N=5, repeat the message at `CRITICAL`.

**Why it doesn't break anything.** The tracker still never crashes. Only the diagnostics change.

**Verification**
- Unit test: mock client raises → `BoardUnavailable`.
- Unit test: login-page HTML → `BoardSessionExpired`.
- Unit test: HTML with `status_3` and two `ticketBox` → `["1","2"]` (as today).
- Unit test: HTML with an empty `status_3` → `[]`, no error.
- Manual: temporarily set a wrong token. The logs show a clear error instead of "No new tickets".

## PR-09: Honest ticket status (R4)
**Problem.**
- Any landing failure is only logged ([scraper.py](../app/services/scraper.py) `KanbanScraper.process_ticket`, per-landing `except`).
- The ticket is still added to `done_tickets` and moved on the board ([arq_worker.py](../app/workers/arq_worker.py) `process_ticket_job`).

**Changes (step 1, shadow mode)**
- `process_ticket` returns a `TicketResult` with `landings: [{name, status: ok|failed|skipped, error}]` and `overall: ok|partial|failed`.
- Write `result.json` into the ticket directory so operators can see what succeeded.
- The worker **logs** the decision strict mode would take, but behaves as before.
- Setting `STRICT_TICKET_STATUS=false`.

**Changes (step 2, PR-09b, after 1–2 weeks in shadow mode)**
- `STRICT_TICKET_STATUS=true`:
  - `overall=ok`: move the ticket on the board and add it to `done_tickets` (as today).
  - `partial` / `failed`: do **not** move the ticket; add it to `failed_tickets` (or the new structure from PR-10) and record the reason in `result.json`.
  - Board move fails: do not mark the ticket done; record `move_failed` so the next iteration retries.

**Why it doesn't break anything.** Step 1 changes no behaviour. Step 2 is behind a flag and can be turned off without a deploy.

**Verification**
- Unit test: `process_ticket` where one landing fails (mocked `download_landing` raises) returns `overall=partial` and writes `result.json` containing the error.
- Worker unit test with `STRICT=false`: `sadd done_tickets` and `move_ticket` are called (as today), and the logs contain "STRICT would mark partial".
- Worker unit test with `STRICT=true` and a `partial` result: neither `move_ticket` nor `sadd done_tickets` is called.
- RC: for the reference tickets, `result.json` shows `overall=ok` and the files match the baseline.

## PR-10: Retries instead of a permanent `failed` (R5)
**Problem.** [arq_worker.py](../app/workers/arq_worker.py) `process_ticket_job` added a ticket to `failed_tickets` forever. A transient failure (LLM quota, network) blocks the ticket with no retry.

**Changes**
- Classify errors:
  - **transient:** network errors, timeouts, and `All LLM models failed` with 429/503;
  - **permanent:** everything else.
- Transient error → `raise arq.Retry(defer=backoff)` with backoff 60 s / 5 min / 15 min. In `WorkerSettings`, set `max_tries = TICKET_MAX_TRIES`, default 3.
- Permanent error, or retries exhausted → `failed`, as today.
- New structure: keys `ticket:failed:<id>` with a TTL (`FAILED_TTL_DAYS`, default 7) and a JSON reason.
- Compatibility: the tracker **reads both** the old `failed_tickets` set and the new keys, so existing entries are not lost.
- `run_ticket.py --reset <id>` removes a ticket from `done` and `failed`.
- Flag `TICKET_RETRY_ENABLED`, default `false`. A separate PR switches it to `true`.

**Why it doesn't break anything.** With the flag off, behaviour is identical to today, and the old set is still honoured.

**Verification**
- Unit test: with the flag on, a `TimeoutError` inside the job raises `Retry`, and the ticket does **not** end up in `failed`.
- Unit test: `ValueError("bad schema")` → `failed` immediately.
- Unit test (fakeredis): `ticket:failed:<id>` has a TTL of about 7 days, and the tracker skips tickets present in either structure.
- Manual: cut the network during processing → `Retry` appears in the logs → restore the network → the ticket succeeds on the 2nd attempt.
- `run_ticket.py --reset <id>` clears the entries.

## PR-11: Absolute `storage` path (R16)
**Problem.** `Path("storage")` in [scraper.py](../app/services/scraper.py) `KanbanScraper.process_ticket` depended on the current working directory.

**Changes**
- Add `Settings.storage_dir`, defaulting to `<project root>/storage`. It is computed from the location of `app/`, so it matches today's path when run from the project root.
- Use it in `scraper` and in future modules.
- Create `t<N>` directories with `mkdir(exist_ok=False)` in an increment loop, so two workers can never claim the same number.

**Why it doesn't break anything.** When run from the project root, the path is the same as today.

**Verification**
- Unit test: `get_ticket_storage_dir` returns the existing directory for the same ticket, and a new ticket gets `t<max+1>`.
- Unit test: concurrent creation (two coroutines) never produces duplicate numbers.
- Manual: `cd /tmp && uv run --project /Users/admin/automation python /Users/admin/automation/run_ticket.py <id> --no-move`. The output lands in `/Users/admin/automation/storage/`, not `/tmp/storage`.
- RC.

> [!TIP]
> **End of Stage 1:** 11 small PRs (about 3–5 working days). After this stage, the system no longer hangs, loses tickets, or accepts truncated LLM output without anyone noticing.

---

# Stage 2. Security & Environment

## PR-12: Secrets out of code + rotation (M1, M3)
**Changes**
- Remove the default value of `session_token` in [config.py](../app/core/config.py) `ScraperSettings.session_token`.
- Move SFTP passwords out of [internal_sftp.py](../app/services/landing_downloader/internal_sftp.py) `SERVERS` (and `SERVER_ALIASES`) into `.env` or an uncommitted `config/servers.yaml`. Use a separate password or SSH key per server where possible.
- Move the wkntmo key out of [video_extractor.py](../app/services/video_extractor.py) `_generate_wkntmo_token` into `Settings`.
- Move the `os.environ` reads in `ai_landing_editor` and `llm_pipeline` into `Settings` (M3).
- **Fail-fast:** on worker startup, check that required secrets are present and exit with a clear message listing what is missing.
- Update `.env.sample` (variable names only).
- **Operational steps:**
  - rotate the passwords on all 5 servers and the Arkdesk token, because they are already in git history;
  - optionally purge the history (`git filter-repo`), as a separate decision.

**Verification**
- `grep -rnE "password|session_token.*=.*\"[A-Za-z0-9]{20,}"` over `app/` finds no values.
- Unit test: without `SCRAPER_SESSION_TOKEN`, the worker exits with a clear error.
- Manual: with the new `.env`, the tracker sees the board, SFTP downloads work against every server, and a wkntmo video downloads.
- RC.

## PR-13: Server registry in config + exact mode detection (M2)
**Changes**
- Move `SERVERS`, `SERVER_ALIASES`, `DOMAIN_TO_SERVER` and the g/f/s mode keywords into `config/servers.yaml`. Secrets stay out of it, as set up in PR-12.
- Add the missing `SPECTATORS` server or remove it explicitly.
- Switch `detect_mode` to exact list matching, with no substring checks such as `"RED"`.
- **Shadow mode:** for 1–2 weeks, compute both the old and the new mode, log any mismatch, and keep using the old one. PR-13b then switches to the new one.

**Verification**
- Parameterised unit test over all known server/domain/buyer_tag combinations. The new mode matches expectations, and differences from the old mode (e.g. `TERRORS-RED`) are documented.
- YAML loading test: an invalid file produces a clear error at startup.
- RC, plus a review of the shadow logs from real tickets.

## PR-14: Docker = Mac (M9)
**Changes**
- Dockerfile: add `chromium`, `yt-dlp`, `unar` and `p7zip-full`.
- `agy`: add it if it can be authenticated inside the container. If not, disable the AI editor in Docker **explicitly**, so it no longer drops to the legacy fixer without telling anyone.
- `app/utils/toolcheck.py`: on worker startup, log a table of each tool with found/not found, path and version. A `REQUIRED_TOOLS` setting decides which missing tools prevent startup.
- Remove hardcoded macOS paths (`/opt/homebrew/bin/ffmpeg`, `/Applications/Google Chrome.app`) in favour of `shutil.which` plus settings.
- `pyproject.toml`: declare `requests`, `cryptography`, `anyio` and `certifi` explicitly.

**Verification**
- `docker compose build && docker compose run worker uv run python -m app.utils.toolcheck`: every required tool is found.
- Run RC **in Docker** and on the Mac, then compare fingerprints. Only non-deterministic wording may differ.
- `uv lock --check` passes.

## PR-15: TLS certificate verification (R10)
**Changes**
- Remove `verify=False` in [video_extractor.py](../app/services/video_extractor.py) (8 `httpx.AsyncClient(verify=False, …)` calls, starting in `resolve_video_stream_url`), using one shared `httpx.AsyncClient`.
- Flag `VIDEO_TLS_VERIFY`, default `true`. If a specific host has a broken certificate, add it to the allowlist `VIDEO_TLS_INSECURE_HOSTS`, which logs a WARNING, instead of disabling verification globally.
- Same for `yt-dlp --no-check-certificates`: only for allowlisted hosts.

**Verification**
- Unit test: the client is created with `verify=True`, and an allowlisted host gets `verify=False` plus a warning.
- Manual: tickets with Vturb, VideoMax and YouTube videos still download the video.
- RC.

## PR-16: Full backup for the AI agent (R13)
> **Since cycle 2026-11-C1:** depends on PR-33. Take the snapshot, diff and restore helpers from `app/services/trace.py` instead of writing a second backup/diff mechanism ([decision 0007](./decisions/0007-one-snapshot-mechanism.md)).

**Changes**
- `_backup` copies the **whole** landing directory (`shutil.copytree`), not just the top-level html/php files. `_restore` replaces the directory entirely from the backup.
- Run Base64 extraction and DynamicReviews **after** the backup is taken, or include their results in it, so rollback is complete.
- Log a diff (list of changed and created files) after the agent runs.
- Separately, document why `--dangerously-skip-permissions` is needed and whether permissions can be narrowed. This is a decision, not code.

**Verification**
- Unit test: a fake `agy` modifies `css/style.css`, creates a new file and breaks the form. Validation fails, and **after rollback** the directory is byte-identical to the original (tree hash comparison).
- Unit test: a successful run removes the backup.
- RC.

---

# Stage 3. Processing Reliability

## PR-17: Golden tests for landing stages (M10)
**Why.** This is the foundation for PR-18 through PR-27. Refactoring the mutation stages without it is risky.

**Changes**
- `tests/fixtures/landings/<name>/input/`: 4–5 **raw** (pre-processing) landings of different types (VSL, Quiz, Chest, -ss, white). Capture them once by running only the download step.
- `tests/golden/test_stages.py`:
  - runs the deterministic stages (ScriptSanitizer, Base64Extractor, Finalizer, Chest, Quiz, and ImageReplacer with an MD5 pair) with **networking disabled** (`respx` or a mocked httpx);
  - compares the output to `expected/` (normalised HTML plus file list).
- `uv run pytest --update-golden` regenerates the expectations deliberately.

**Verification**
- Tests are green on the current code, so they pin **current** behaviour.
- A deliberate small change in `landing_finalizer` turns a golden test red.

## PR-18: PHP-safe HTML editing (R18)
**Changes**
- `app/utils/html_php.py`:
  - replace `<?php … ?>` blocks with unique placeholders before BeautifulSoup parsing;
  - restore them after serialisation.
- Apply it in [landing_fixer.py](../app/services/landing_fixer.py) `LandingFixerService.process_landing`, [interactive_vsl_service.py](../app/services/interactive_vsl_service.py) `_apply_interactive_vsl` and [video_extractor.py](../app/services/video_extractor.py) `process_landing` (every `write_text(str(soup))`).
- Keep `_clean_html_entities` in the sanitizer as a safety net.

**Verification**
- Unit test: HTML with `<?php require '...'; ?>` in `<head>`, inside an attribute (`value="<?php echo $x; ?>"`), and before `<!DOCTYPE>` keeps **identical** PHP blocks after a round trip.
- Golden tests: no diff, or only corrected PHP blocks (update deliberately).
- `check_landing.py`: no `<!--?php`.
- RC.

## PR-19: Atomic processing in a staging directory (R12)
**Changes**
- Each landing is processed in `storage/tN_id/.work/<target>`.
  - Only after every step succeeds is it moved atomically (`os.replace`) to `storage/tN_id/<target>`.
  - On failure, the previous final version (if any) is left untouched.
- A `.done` marker goes in the final directory. Re-runs skip landings that have `.done`, unless `--force` is passed.
- Flag `ATOMIC_LANDING_PROCESSING`, default `false`, later switched to `true`.

**Verification**
- Unit test: an exception in the "finalize" step leaves no final directory (or the old one intact), and `.work` is cleaned up or marked.
- Unit test: a re-run after success changes no files (identical tree hashes) and reprocesses nothing.
- Manual: interrupt processing with `Ctrl+C` midway, then run again. The output passes `check_landing.py`, with no duplicated scripts or PHP headers.
- RC.

## PR-20: Remove the video compression race (R11)
**Changes**
- Remove the background `create_task` calls for compression ([scraper.py](../app/services/scraper.py) `KanbanScraper.process_ticket`: `task_pre` / `task_post = asyncio.create_task(VideoCompressorService.process_landing_videos(...))`).
- Compress **synchronously** right after VideoExtractor and before the VSL step, using the timeouts from PR-04. The alternative is a file lock that VSL and the Extractor also acquire.
- Remove `_COMPRESS_LOCKS` if it is no longer needed.

**Verification**
- Unit test: the call order (mocked) is Extractor → Compressor → VSL.
- Manual: a VSL ticket with a large video (> 100 MB). `video.mp4` is ≤ 95 MB and plays, `ffprobe` reports the correct duration, and VSL is applied.
- RC. Compare total processing time; +10–20 % is acceptable.

## PR-21: Stream downloads to disk (R9)
**Changes**
- `ScraperHTTPClient` gets `download_to_file(url, dest)`. It writes chunks to `dest.part` and, on success, calls `os.replace` to the final name.
- `UniversalDownloader` switches to it. `get_binary_with_progress` stays for compatibility.

**Verification**
- Unit test: a mock server serves 50 MB → the file has the correct size and hash. On a dropped connection, only `.part` remains and there is no final file.
- Manual: a ticket with an archive and a large video. Peak process memory (Activity Monitor or `/usr/bin/time -l`) is substantially lower than before.
- RC.

## PR-22: Move blocking code off the event loop (R2)
**Changes**
- Wrap these in `asyncio.to_thread`:
  - `ImageReplacerService.process_landing_page`;
  - `_extract_and_flatten_archive`;
  - `ScriptSanitizer`, which is declared async but runs synchronously;
  - `LandingDynamicReviewsService.process` in `ai_landing_editor` (L382).

**Verification**
- Event-loop responsiveness test: a "ticker" coroutine (`sleep(0.1)` in a loop) shows no gaps longer than 0.5 s while image replacement runs.
- Golden tests unchanged.
- RC.

## PR-23: Unified logging with ticket ID (M6)
**Changes**
- `contextvars`: `ticket_id` and `landing` are attached to every log record automatically, via a filter in `core/logger.py`.
- Switch `landing_fixer` and `image_replacer` to the shared logger and remove their own handlers.
- Show progress bars in `client.py` only when `sys.stdout.isatty()`.

**Verification**
- Unit test: a log record inside `ticket_context("25447")` contains `ticket_id=25447`.
- Manual: after a run, every processing line in `logs/worker.log` carries the ticket ID, with no `\r` characters and no duplicated lines.

---

# Stage 4. Architecture (incremental, no "big bang")

> [!NOTE]
> For every PR in this stage, **golden tests (PR-17) and RC must produce identical output**. These are pure refactorings with no behaviour change.

## PR-24: `LandingContext` + single main-file finder (M4, M5)
- `app/pipeline/context.py`: a `LandingContext` dataclass with:
  - `dir`, `ticket_dir`, `global_config`;
  - `instructions: LandingPageTask` (typed, no `model_dump()`);
  - `is_external`, `is_ss`, `is_cloak`, `main_file`.
- `app/utils/landing_files.py`: a **single** implementation of `find_main_file(dir, *, rename_to_php=False)` and `html_files(dir)`. Replace the 8 copies gradually, one module per commit.
- **Verification:** golden tests and RC unchanged. Unit tests for every `find_main_file` branch: index.php, index.html, largest html, order.php excluded.

## PR-25: Business rules into `app/pipeline/policy.py` (A2)
- Pure functions moved **verbatim** from [scraper.py](../app/services/scraper.py) `KanbanScraper.process_ticket` (today: nested `_is_point_fix`, `_pick_attached_source` and the inline per-landing decisions):
  - `is_point_fix`, `pick_attached_source`, `resolve_origin`;
  - `should_run_video`, `should_run_vsl`, `finalize_mode`.
- A single `is_external` field replaces the five `getattr(landing, "requires_deep_audit", True)` calls.
- **Verification:** parameterised unit tests for each rule (an input → decision table), plus golden tests and RC unchanged.

## PR-26: Step pipeline per landing (A1, A7)
- `app/pipeline/steps/`:
  - step classes: `DownloadStep`, `VideoStep`, `SanitizeStep`, `AssetsStep`, `ImageReplaceStep`, `EditStep`, `FinalizeStep`, `VslStep`, `ExtrasStep`, `TailScriptsStep`;
  - shared interface: `async run(ctx) -> StepResult`.
- `LANDING_PIPELINE = [...]`: an explicit **ordered list** with comments that document dependencies ("Sanitize must run before Finalize because…").
- Replace the per-landing loop in `scraper` with `await run_pipeline(ctx, LANDING_PIPELINE)`.
- **Verification:** golden tests and RC are **identical**. Runner unit test: ordering, stop-on-error, and `StepResult` propagated into PR-09's `TicketResult`.

## PR-27: Ticket-level steps, thin `scraper` (A1, A3, A10)
- New steps: `FetchTicketStep`, `DownloadAttachmentsStep`, `ParseInstructionsStep`, `OrderPhpStep`, `CleanupStep`.
- `KanbanScraper` becomes a thin Arkdesk adapter: `get_todo_tickets`, `move_ticket`, `fetch_ticket_html`.
- Step-to-step contracts go through a typed `TicketContext` instead of re-reading `summary.json`. The files remain as **output artefacts**.
- `pop_showcase_url` and name deduplication return new values instead of mutating objects (A10).
- **Verification:** golden tests and RC are identical. `scraper.py` shrinks from ~830 to ~150 lines.

## PR-28: Dead code, private reach-ins, stale test (A6, A9)
- Delete:
  - `ai_summary.py` and `schemas/ticket_summary.py`;
  - unused constants and classes in `script_sanitizer` (L15, L34, L562, L590);
  - `_parse_google_drive_url` and `_download_video_legacy`.
- Make `extract_archive()` and `materialize_lazy_images()` public, or move them to `utils`.
- Fix `tests/test_scraper_reconciliation.py L483` and remove the `xfail` added in PR-00.
- **Verification:** `uv run pytest` is green, `vulture app/` (or `ruff --select F401,F811`) reports nothing, and RC passes.

## PR-29: Single `agy` wrapper; decision on legacy fixer (A8)
- `app/services/agy_client.py`: one way to invoke `agy` (structured output and agent mode), with the timeouts from PR-03.
- **Decision record:** whether to delete `landing_fixer.py` (1328 lines). The criterion is N weeks with no legacy fallback in the logs. If deletion is approved, it happens in a separate PR.
- **Verification:** unit tests for the wrapper using a fake binary. RC with the agent enabled and with `LANDING_FIXER_LEGACY=1`.

## PR-30: Retention for `storage/` and Redis (M8)
- Setting `STORAGE_RETENTION_DAYS`, disabled by default. A daily ARQ `cron` job archives or deletes ticket directories older than N days that contain `.done`.
- TTL for `done`, mirroring PR-10.
- **Verification:** unit test on a temp directory with faked `mtime`s. Dry-run mode logs what would be deleted.

## PR-31: Parallel ticket processing (M7)
- Prerequisites:
  - PR-19 (atomic processing);
  - PR-07 (deduplication);
  - PR-22 (non-blocking code);
  - PR-11 (unique `tN` directories).
- Set `max_jobs = WORKER_MAX_JOBS`, default 1. The tracker no longer pauses polling while jobs run; duplicates are filtered by `_job_id`.
- Semaphores for heavy resources: `ffmpeg` (≤ 2), `agy` (≤ 1–2), SFTP (≤ 3).
- **Verification:** load test with the 3 reference tickets at once and `WORKER_MAX_JOBS=3`.
  - Every landing passes `check_landing.py`.
  - Fingerprints match a sequential run, and no two tickets write into the same directory.
  - Total time is lower than the sequential run.

## PR-32: Documentation (M13)
- README describes the real product (the ticket pipeline), how to run it, the environment variables, and links to `docs/`.
- Makefile:
  - `sh` → the `fastapi` service;
  - new targets `test`, `test-unit` and `check-landing`.
- **Verification:** a newcomer can bring the project up using only the README.

---

# Cycle 2026-11-C1 additions

Not from the 2026-11-20 audit: found while analysing production for cycle [2026-11-C1](./cycles/2026-11-C1/plan.md) (decisions [0002](./decisions/0002-landing-quality-first.md), [0007](./decisions/0007-one-snapshot-mechanism.md)).

## PR-33: Landing trace: donor, per-stage log and diffs

**Why.** A broken landing cannot be investigated today: 13 stages rewrite files in place, logs have no per-landing structure, and the end-of-ticket cleanup deletes the unpacked sources. Ticket 26329 (slot script removed by ScriptSanitizer, VSL video that does not start) took a manual investigation and part of the evidence was already gone.

**Changes**
- `app/services/trace.py`: `LandingTrace(ticket_dir, landing_name)` writing to `storage/tN_<ticket>/_trace/<landing>/`:
  - `save_donor(path)`: `source.tar.gz` of the landing as downloaded, before the first stage. Files larger than 20 MB (`TRACE_MAX_FILE_MB`) are not archived; `donor_manifest.json` lists every file with size, sha1 and, for skipped ones, the reason.
  - `stage(name)`: a context manager. Before the stage it takes a snapshot (relative path → size, sha1; text content for `.html .htm .php .js .css .json .svg .txt` up to 1 MB). After it, it appends one line to `stages.jsonl`: `stage`, `started`, `duration_ms`, `status` (`ok` | `error`), `error`, `decisions` (dict set via `st.decision(key, value)`), `changes` (`added` / `removed` / `modified` counts and up to 50 names) and writes `diffs/NN_<stage>.diff` (unified diff of changed text files; binary files as one line each with old and new size). A diff file is capped at 2 MB with a truncation note.
  - **Never breaks a ticket:** any exception inside tracing is logged as a warning and swallowed. An exception of the stage itself is recorded (`status: error`) and re-raised unchanged.
- `scraper.py` `KanbanScraper.process_ticket`: one `LandingTrace` per landing in the per-landing loop; every stage call of that loop wrapped in `trace.stage("<name>")`, names matching the stage list in ARCHITECTURE.md. Record at least these decisions: origin (`last_origin`), `requires_deep_audit`, traffic mode, presets injected and scripts removed by ScriptSanitizer (count, size, `id`/handlers when known).
- Setting `TRACE_ENABLED` (default `true`): `false` makes `LandingTrace` a no-op. The landing output is identical either way.
- The end-of-ticket cleanup of `[0-9a-f]{8}_*` folders stays: the donor archive replaces them as evidence.
- Retention is **not** part of this PR (rewrite of PR-30, decision [0006](./decisions/0006-pr-30-conflicts-with-tracing.md)). PR-16 later reuses the snapshot/diff code instead of its own backup diff.

**Verification**
- Unit tests for `trace.py`: snapshot and diff of text and binary files, size caps, donor manifest; a stage that raises is recorded as `error` and the exception propagates; an exception inside tracing (e.g. unwritable trace dir) does not change the stage result.
- Unit test: with `TRACE_ENABLED=false` nothing is written.
- Golden tests unchanged (`tests/golden`): tracing changes no landing output.
- Manual: `run_ticket.py` on a reference ticket → `_trace/<landing>/stages.jsonl` lists every stage with a duration, `source.tar.gz` opens, `diffs/` shows what ScriptSanitizer removed.
- RC.

## PR-34: The queue never stops silently

**Why.** On 2026-11-23 ticket 26595 started at 20:04. At 20:05 the Mac went to sleep: lid closed on battery ("Clamshell Sleep" in `pmset -g log`), which macOS always does on battery whatever the energy settings. It woke at 20:53 when the lid was opened. By then the queue process was gone without a single log line (output goes through a pipe and `tee`, so Python buffers it and the last lines are lost when the process dies). The scheduler noticed only at 21:03 (10-minute interval), started the queue, and `run_queue.sh` re-queued the interrupted job (`try=2`). Nothing recorded why the queue had stopped or which ticket it had interrupted.

**Changes**
- `run_queue.sh`:
  - `export PYTHONUNBUFFERED=1`, so the last log lines survive a crash or kill;
  - on macOS keep the machine from **idle** sleep while the queue runs: `caffeinate -i -w $$ &` (it cannot prevent lid-close sleep on battery; that is documented, not hidden);
  - when it re-queues interrupted jobs at start, log their ticket ids (today it prints only the Redis keys).
- `scripts/prod.sh`:
  - every start and stop goes to `logs/scheduler.log` with its origin (`scheduler`, `manual`, `deploy`) and reason; today a manual start leaves no trace there;
  - at start, if the previous run has no stop record: log `queue died unexpectedly`, the time of the last line in `logs/worker.log` and the interrupted ticket ids;
  - `status`: show the power source and, on battery, `closing the lid stops the queue`.
- `scripts/schedule.sh`: default interval 600 s → 180 s (`SCHEDULE_INTERVAL_SECONDS`), so the queue is back within about 3 minutes after a wake.
- DEPLOY.md: what stops the queue (lid closed on battery, sleep, crash) and how to read `scheduler.log`.

**Verification**
- `bash -n run_queue.sh scripts/prod.sh scripts/schedule.sh`.
- Script test (`tests/test_prod_scripts.py`, stubbed `docker`, `pgrep`, `caffeinate`, `redis-cli` on `PATH`): a start after a run without a stop record logs `died unexpectedly` with the ticket id; a manual start is logged with origin `manual`.
- Manual on the production Mac: start the queue, `kill -9` its process group, run `scripts/prod.sh reconcile` → `scheduler.log` names the stop and the interrupted ticket; `pmset sleepnow` during a ticket, wake → the queue is back within 3 minutes and the reason is logged.
- RC.

## PR-35: QA fix command (`run_qa.py`) and the case base

**Why.** The owner is the only one who sees every problem in a finished landing; automatic checks only help. Today a complaint ("форма показується одразу", "відео не грає") is fixed by hand or with a separate chat, and nothing remembers what broke, at which stage and how it was fixed. 14 such landings on 2026-11-23..25 (inbox, "First QA cases") left no record. Owner's decision (2026-11-26): complaints are pasted in the terminal, the system fixes the landing in place without a confirmation step, and every fix leaves a case file; the cases are the input for later systemic fixes.

**Owner workflow**
```bash
uv run python run_qa.py 27220 <<'EOF2'
VSL1 — форма показується одразу, має бути після відео
Prostalove — відео не грає
EOF2
```
The ticket number is optional: without it each landing is searched by name among the most recent tickets. Runs in the production checkout, like `run_ticket.py`.

**Changes**
- `run_qa.py` (repository root, next to `run_ticket.py`): `run_qa.py [ticket] [--dry-run]`, complaint text from stdin (any language, free form, one or many landings). `--dry-run` prints the parsed items and the matched landing directories and changes nothing.
- `app/services/qa_fixer.py` (new module; does **not** change the ticket pipeline or `ai_landing_editor.py` behaviour, only reuses its helpers):
  1. **Locate.** Ticket dir = `storage_dir/t*_<ticket>` (newest if several). Landings of a ticket = the `landers/<name>` directories under it, names also taken from `summary.json` `target_name`. Without a ticket: the newest `QA_SEARCH_TICKETS` (default 30) ticket dirs.
  2. **Split.** One cheap LLM call turns the text into `[{landing_query, complaint}]` (complaint kept verbatim). `landing_query` is matched against landing names: exact, then case-insensitive substring, then token overlap (e.g. `VSL1` → `Prostalove-ID-LP-LP-VSL1`). Ambiguous or no match → printed as `not found` with the candidates and skipped; the rest continue. The parsed list is printed before any fix starts (no confirmation prompt).
  3. **Fix, per landing,** at most `QA_PARALLEL` (default 2) at a time:
     - snapshot + full backup with the PR-16 mechanism;
     - evidence for the agent: the complaint, the landing's entry from `summary.json` (buyer instructions), `_trace/<landing>/stages.jsonl`, the list of `diffs/` and the donor `source.tar.gz` unpacked into a temporary read-only directory (PR-33); when the trace is missing the agent works from the landing alone and the case says `evidence: none`;
     - the agent (`agy`, same invocation as the AI landing editor, landing dir writable, ticket dir and donor read-only) is asked to (a) find the stage and cause using the trace and diffs, comparing with the donor, (b) fix the landing in place with the smallest change, (c) end with a JSON block: `stage`, `root_cause`, `category`, `fix_summary`, `systemic` (bool: would the same input break again in the next ticket), `confidence` (low/medium/high);
     - `category` is one of `video`, `scripts_removed`, `form_reveal`, `images`, `text_prices`, `layout`, `ai_editor`, `links_offer`, `wrong_input`, `other`;
     - after the agent: `_validate_file` on changed HTML/PHP (PHP blocks intact) and `scripts/check_landing.py <landing_dir> --json`; a new error compared with the run before the fix, an agent failure/timeout or missing JSON → restore the backup, status `needs_human`;
     - the fix diff (snapshot before/after, same format as trace diffs).
  4. **Case file** per landing in `QA_CASES_DIR` (default `<storage_dir>/../qa/cases`, i.e. next to `storage/`, never inside the code checkout): `<YYYY-MM-DD>-<ticket>-<landing>.md` (suffix `-2`, `-3` for repeats) and `.diff` beside it. YAML front matter: `ticket`, `landing`, `reported` (timestamp), `detected_by: owner`, `complaint`, `status` (`fixed` | `needs_human` | `not_found`), `category`, `stage`, `root_cause`, `fix_summary`, `systemic`, `confidence`, `files_changed`, `evidence` (`trace` | `none`), `duration_s`. Body: the complaint verbatim, the agent's explanation, the check results. The same summary is appended to `_trace/<landing>/feedback.md`.
  5. **Summary** in the terminal at the end: one line per landing (status, category, what was fixed, path of the case file) and the list of `needs_human`.
- Settings (`app/core/config.py` + `.env.sample`): `QA_CASES_DIR`, `QA_PARALLEL`, `QA_SEARCH_TICKETS`, `QA_AGENT_TIMEOUT` (default 900 s).
- Docs: README (how to report a problem), ARCHITECTURE (module table: `qa_fixer.py`), DEPLOY (where cases live; they are production data, include them in the backup item from the inbox).

**Not in this PR:** delivering the landing anywhere (it stays where the pipeline put it, the owner takes it as before); `foreman cycle analyze` counting cases by category (foreman engine, done by the owner separately); Telegram or the QA panel as input; browser checks.

**Verification**
- Unit tests (`tests/test_qa_fixer.py`, no network, `agy` and the LLM stubbed): splitting from a fixed LLM response; landing matching (exact, substring, `VSL1`-style, ambiguous → not found with candidates); a stub agent that edits a file → case `fixed` with front matter that parses and a non-empty `.diff`; a stub agent that breaks a PHP block or returns no JSON → files restored byte-for-byte, case `needs_human`; missing `_trace` → `evidence: none`; `--dry-run` writes nothing; case files never land inside the repository.
- Golden tests unchanged: the ticket pipeline is not touched.
- Manual on production: one real complaint from the inbox list (e.g. 27220 `Prostalove-ID-LP-LP-VSL1`, form shown at once) → landing fixed, case file in `qa/cases/`.
- RC.

## PR-36: Reference inventory of a finished landing

**Why.** Nothing lists what a finished landing still loads from outside or which donor tags survive. ScriptSanitizer removes every donor script, but `<head>` keeps everything except `<base>`. A scan of the 17 landings in production storage on 2026-11-27 (tickets 27454…27813) found: a `<link rel="canonical">` with the donor's tracker URL including `ad_id` and `fbpx` (Glucortex VSL4), `dns-prefetch` to a donor player host (3 landings), `meta name="referrer"` (2), CSS `url(https://<donor>/…)` (4), an external `<source src>` and an external stylesheet (1 each), and a URL-encoded SVG data URI in CSS that `LandingBase64Extractor` does not recognise. Before changing any stage we need the full list per landing, in the trace and in the RC.

**Changes**
- **Scope (owner, 2026-11-29):** every landing, our own servers included: the inventory only reports, it changes nothing.
- `scripts/check_landing.py`: new function `inventory(landing_dir) -> list[Ref]`, where `Ref` = `file`, `line`, `kind`, `attr`, `url` (cut to 200 chars), `class`. PHP blocks are masked with `app.utils.html_php.mask_php` before parsing.
  - Sources: HTML/PHP attributes `src`, `href`, `srcset` (every candidate), `data-src`, `data-srcset`, `data-bg`, `data-lazy`, `data-original`, `poster`, `action`, `style="…url()…"`; `<meta>` and `<link>` by `name`/`property`/`http-equiv`/`rel`; `<iframe>`, `<object>`, `<embed>`, `<noscript>` content; SVG `href`/`xlink:href`; every `.css` file in the landing (recursive): `url()`, `@import`, `@font-face src`; `<style>` blocks the same way.
  - `class` is one of: `local` (file in the landing), `local_missing`, `external` (scheme or `//`), `data_base64`, `data_urlencoded`, `server_virtual` (the existing `_SERVER_VIRTUAL_LOCAL_REFS`), `allowed_external` (host in a new allowlist, which starts as `ALLOWED_EXTERNAL_JS_HOSTS` plus the ARK `require` paths), `suspicious_meta` (rules below).
  - `suspicious_meta`: `meta http-equiv=refresh|content-security-policy|set-cookie`, `meta name=referrer`, `meta name|property` starting with `og:`, `twitter:`, `fb:`, `meta name=facebook-domain-verification|google-site-verification|yandex-verification|msvalidate.01|generator`, `link rel=canonical|alternate|amphtml|manifest|preconnect|dns-prefetch|prefetch|prerender` and `link rel=preload` to an external host.
- New check `refs` in `check_landing`: fails on `local_missing` (already covered by `local_refs`, kept), and reports `external`, `data_*` and `suspicious_meta` counts. **Report only in this PR:** the check is `ok` unless a local file is missing, so no RC changes its verdict. `--json` includes the full inventory.
- `scraper.py`: after `tail_scripts`, a new traced stage `reference_inventory` writes `_trace/<landing>/refs.json` (the inventory) and records counts per `class` as stage decisions. It never changes files and never fails the ticket (exceptions are logged and swallowed, like the trace).
- `scripts/inventory_storage.py <storage_dir> [--last N]`: the same inventory across finished landings of the last N tickets, printed as counts per `class` and `kind` with one example each. This gives the numbers for PR-37…PR-41.

**Verification**
- Unit tests (`tests/test_reference_inventory.py`): one fixture HTML with each source above (including `srcset` with 3 candidates, `style` with `url()`, PHP inside an attribute, a URL-encoded SVG in CSS, a nested `css/a.css` with `../images/x.png`) → expected `Ref` list; PHP blocks never reported as URLs.
- Golden tests unchanged: no landing output changes.
- Manual: `scripts/inventory_storage.py` on production storage reproduces the findings in **Why**.
- RC.

## PR-37: Donor `<head>` tags and links

**Why.** The landing keeps donor tags that have nothing to do with the offer and leak or break things: a canonical link to the donor tracker with the donor's `ad_id` and pixel id, `dns-prefetch` to donor hosts, `meta referrer`, OG tags with the donor domain. A `meta refresh` would redirect the visitor without any script, so it survives the zero-trust script removal. A `<noscript><img src="…facebook.com/tr…">` pixel survives the same way.

**Changes**
- **Scope (owner, 2026-11-29):** only landings with `requires_deep_audit=true` (donor / external). Landings from our own servers (`requires_deep_audit=false`) are not changed by this PR; the stage records `skipped: internal` in the trace.
- `app/services/sanitize_policy.yaml` (new, versioned with the code): rules `{match, action}` with `action` one of `strip`, `keep`, `report`. Matches by tag and attribute as in PR-36 `suspicious_meta`, plus host patterns. Defaults:
  - `strip`: every `suspicious_meta` rule from PR-36 except `meta name=viewport/description/robots`; `<noscript>` whose content is only an `<img>`/`<iframe>` to an external host; `<iframe>` whose host is not on the video-player allowlist; `<link rel=icon|apple-touch-icon>` to an external host (the file is downloaded by PR-39 instead, so here: `report`).
  - `report` (left in place, listed in the trace): external `<a href>` outside forms; `<iframe>` of a known video player (VSL handling stays with `video_extractor`/`interactive_vsl_service`).
- `ScriptSanitizerService._clean_html_metadata`: applies the policy on the masked soup; every removal goes to `report["deleted"]` as `meta:<name>` / `link:<rel>` / `noscript_pixel` / `iframe:<host>` and to the trace decisions.
- Setting `SANITIZE_HEAD_ENABLED` (default `true`) as a kill switch.
- A rule never removes: `charset`, `viewport`, `<title>`, local stylesheets, anything inside a `<form>`, anything whose attribute contains a PHP placeholder.

**Verification**
- Unit tests: a fixture `<head>` with each rule → only the listed tags removed, kept tags byte-identical; PHP in `<head>` intact; `SANITIZE_HEAD_ENABLED=false` → output identical to today.
- Golden tests: regenerated intentionally with `--update-golden`; the diff of `expected/` shows only removed `<head>` tags (the reviewer checks this).
- PR-36 inventory on production storage after the change: 0 `suspicious_meta` other than `report` rules.
- RC.

## PR-38: All data URIs become files

**Why.** `LandingBase64Extractor` recognises only `data:image/…;base64,`. It misses URL-encoded SVG (`data:image/svg+xml,%3Csvg…`, seen in production CSS and in the owner's report), `data:font/*` and `data:application/font-*`, and data URIs in nested CSS: it uses `glob` (top-level files only), so `css/style.css` is never processed. For a CSS file it writes `images/x.png`, which is wrong relative to `css/`.

**Changes**
- **Scope (owner, 2026-11-29):** only landings with `requires_deep_audit=true` (donor / external). Landings from our own servers (`requires_deep_audit=false`) are not changed by this PR; the stage records `skipped: internal` in the trace.
- `landing_base64_extractor.py`:
  - recursive scan (`rglob`) of `.html .htm .php .css`, `order.php` still excluded; PHP blocks masked;
  - URL-encoded and plain-text `data:image/svg+xml,…` decoded with `urllib.parse.unquote` (also `;charset=…,` and `;utf8,` variants); fonts (`data:font/…`, `data:application/(x-)?font-…`) → `fonts/`, mime → extension map extended;
  - the replacement path is relative to the file being edited (`os.path.relpath`), so `css/a.css` gets `../images/<file>`;
  - quotes: a URL-encoded SVG inside `url("…")` or `src='…'` is replaced together with its quotes so the result is valid;
  - file names: `<stem>_<hash8>.<ext>`, where `stem` comes from the element (`alt`, `class`, `id` slug, e.g. `author-avatar`) when available, otherwise `inline`; dedup by content hash stays.
- Setting `DATA_URI_MIN_BYTES` (default `0`): data URIs smaller than this stay inline (owner's rule: everything becomes a file, so 0).
- Stats per kind (`base64`, `urlencoded`, `font`) as trace decisions.

**Verification**
- Unit tests: the owner's example (`<img src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='48'…">`) → `images/author-avatar_<hash>.svg` with the decoded SVG and `src` pointing at it; the same SVG in `css/style.css` → `url("../images/…")`; base64 font in `@font-face` → `fonts/…`; malformed data URI left unchanged and reported; PHP intact.
- Golden tests: regenerate; only data URIs change.
- PR-36 inventory on production storage: 0 `data_*`.
- RC.

## PR-39: A readable folder layout (local files)

> Split on 2026-11-29 (cycle 2026-11-C2 planning): downloading external assets moved to **PR-44**, so each PR stays reviewable in full. This PR only moves and re-references files that are already in the landing.
>
> **Re-specified on 2026-11-30.** The first implementation wrote its own HTML/CSS/JS tokenizer (`asset_layout.py`, 1479 lines); the review found 10 major problems, all of the kind "the tokenizer does not know syntax X" (JS regex literals, `@import"x.css"`, PHP in a query, quotes in rewritten values). Rejected. The work is now split: **PR-39** moves everything that can be moved provably safely, **PR-45** turns `<style>` blocks into CSS files, **PR-46** lets an agent place what PR-39 left in the root.

**Why.** wget runs with `-H -nd`, so every file from every host lands in one directory; 6 of 17 production landings have more than 15 files in the root. References are written in different styles. The owner wants every style, image, font and video in its own folder, created by the system, with nothing broken.

**Principle.** A file is moved only when every reference to it is known. Anything else stays where it is and is reported with a reason. A file left in place never breaks a landing; a file moved with a missed reference does. What stays is PR-46's input.

**Changes**
- **Scope (owner, 2026-11-29):** only landings with `requires_deep_audit=true` (donor / external). Landings from our own servers (`requires_deep_audit=false`) are not changed by this PR; the stage records `skipped: internal` in the trace.
- New service `app/services/asset_layout.py`, traced stage `asset_layout` right after `tail_scripts` (all content stages have finished, so no stage looks for a file at its old place):
  1. **References.** The PR-36 collector (`scripts/check_landing.py`: `inventory()`, `_scan_html_soup`, `_scan_css_text`) is the **only** reference collector. Move its shared part into an `app/` module (for example `app/services/landing_refs.py`) and keep `check_landing` using it. Where rewriting needs the raw reference string and the file it occurs in, extend the collector there, with tests. **No new HTML, CSS or JS tokenizer or parser in this PR. JS is never parsed.**
  2. **Layout:** `css/`, `js/`, `images/`, `fonts/`, `video/` (the names the pipeline already uses: `images/` by the Base64 extractor, `js/comeback.js` by the finalizer), each created only when a file goes there. **Pinned** files are never moved: `index.php`, `index.html`, `order.php`, and the files placed by the finalizer (`jquery-3.7.1.min.js`, `loader.svg`, `search.svg`, `asw.js`, `js/comeback.js`, `track.php`); the list lives in config (`ASSET_LAYOUT_PINNED`) because ARK server scripts may load them by fixed path. **Confirmed by the owner on 2026-11-29** (no confirmation needed at merge).
  3. **When a file moves.** All of these hold, otherwise the file stays and `layout.json` records the reason:
     - it is not pinned (`pinned`);
     - its basename does not occur as a substring in any JS text: `.js` files, inline `<script>` bodies, `on*` event attributes (`js_referenced`);
     - every reference the collector found for it is a local relative reference without a PHP placeholder (`php_in_reference`);
     - **completeness:** the number of occurrences of its reference string(s) in all text files of the landing (`.html`, `.htm`, `.php`, `.css`, `.js`) equals the number of references the collector found; an occurrence the collector did not understand keeps the file in place (`unrecognised_occurrence`).
  4. **Names.** Target names always match `[A-Za-z0-9._-]+`; the source name may be anything. A wget name such as `style.css?ver=1.2`, or a name with spaces, `%`, `#` or quotes, becomes `css/style.css`; on a clash `<stem>_<hash8>.<ext>`.
  5. **Rewrite** by text replacement of exactly the collected raw reference strings in the files they were found in; the HTML is never re-serialised. The original quote character is kept; an unquoted attribute value becomes double-quoted. CSS references are rewritten relative to the CSS file's place after the move, also in CSS files that did not move.
  6. **Orphans:** a file whose basename occurs nowhere in any text file of the landing goes to `_trace/<landing>/orphans/` (not deleted). Pinned files are never orphans.
  7. **Manifest** `_trace/<landing>/layout.json`: `moved` (old → new), `stayed` (file + reason), `orphans`, and the counts `files_in_root_before`, `files_in_root_after`, `moved`, `stayed` (these decide whether PR-46 is needed).
- After the stage: `check_landing` `local_refs` must pass **and** the PR-36 inventory before and after must resolve to the same set of files (only their paths differ). Otherwise the stage restores the pre-stage snapshot (PR-16 backup) and records `status: rolled_back`. The ticket continues with the landing as it was.
- Setting `ASSET_LAYOUT_ENABLED` (default `false`): the owner turns it on after looking at a few tickets.
- Size: `asset_layout.py` well under 600 lines; the whole PR under 1000 weighted changed lines.

**Verification**
- Unit tests: a flat fixture landing with CSS, images and fonts → layout as above, every reference rewritten, CSS paths relative to `css/`; external URLs untouched; pinned files untouched; wget names `style.css?ver=1.2` and `my image (1).png` → safe names, references rewritten; an image named in `app.js` (as a literal and as `'slide' + i + '.png'`) stays with `js_referenced`; a reference `hero.png?v=<?= $v ?>` stays with `php_in_reference`; `@import"a.css";` without a space is either rewritten or the file stays (never a broken reference); an unquoted `src=bg.png` before `/>`; a minified JS file with regex literals changes nothing; an orphan goes to `_trace`; a forced `local_refs` failure restores the landing byte-for-byte.
- Golden tests: unchanged with the flag off; a new golden case with the flag on, its expected files written explicitly (not with `--update-golden`).
- Manual: one production ticket with the flag on, landing opened in a browser and compared with the flag off; `layout.json` counts of 3 production tickets reported to the owner.
- RC.

## PR-45: Inline `<style>` blocks become CSS files

**Why.** Owner, 2026-11-30: every style lives in `css/`. Donor HTML often carries large `<style>` blocks (page builders); after PR-39 the files are in folders but the styles are still in the HTML.

**Changes**
- **Scope:** only `requires_deep_audit=true` landings; part of the `asset_layout` stage (PR-39), after the moves; runs only when `ASSET_LAYOUT_ENABLED` is on, plus its own `ASSET_INLINE_CSS_ENABLED` (default `true`).
- Every `<style>` element of the landing's HTML/PHP files becomes `css/inline-<n>.css` (`n` in document order; identical content → one file) and is replaced **at the same position** by `<link rel="stylesheet" href="css/inline-<n>.css">`, keeping its `media` attribute. The cascade order does not change because the link stands where the block stood.
- `url(...)` and `@import` inside are rewritten relative to `css/`.
- Stays inline (reported in `layout.json` with the reason): a block with a PHP placeholder; a block inside `<noscript>`, `<template>` or `<svg>`; a block with an `id` or other attributes besides `media`/`type` (scripts may look it up); a block whose text occurs in JS.
- **`style="..."` attributes are not moved** (owner, 2026-11-30): an inline style has the highest specificity; moving it into a file changes how the landing looks.
- Text replacement only, the HTML is not re-serialised. Same safety net as PR-39: `local_refs` + inventory check, rollback on failure.

**Verification**
- Unit tests: two `<style>` blocks (head and body) → two files linked at the same positions; `media` kept; `url(img.png)` → `url(../images/img.png)`; a block with PHP stays; a block in `<svg>` stays; `style="..."` attributes byte-identical; a forced failure restores the landing.
- Golden: the flag-on golden case of PR-39 updated, expected files written explicitly.
- Manual: 3 production landings in a browser with the flag off and on: no visible difference.
- RC.

## PR-46: An agent places what PR-39 left in the root

**Why.** PR-39 keeps every file whose references it cannot prove complete (paths built by JS, references it does not understand). The owner's experience: an agent that looks at one concrete landing places such files well. Built only if PR-39's `layout.json` on production tickets shows a meaningful share of files left in the root (owner decides).

**Changes**
- **Scope:** only `requires_deep_audit=true` landings; last step of the `asset_layout` stage; `ASSET_LAYOUT_AGENT_ENABLED` (default `false`).
- Input to the agent: the files PR-39 kept (with reasons) and the text of the files that mention them, size-limited. Model from settings (decision 0013), no tools.
- Output: a JSON plan only, never edits: `moves` (`from`, `to`, `rewrites`: `file`, `old`, `new`, `count`) and `keep` (`file`, `reason`).
- A deterministic executor validates the plan before applying it: no pinned file; targets inside the five folders with safe names; each `old` string occurs exactly `count` times in the named file. An invalid plan, a timeout or a model error changes nothing.
- Same safety net as PR-39 (`local_refs` + inventory, rollback). Plan, validation result and outcome go to the trace and `layout.json`.
- Limits: files per landing, characters sent, timeout (settings).

**Verification**
- Unit tests with a stubbed agent: a valid plan is applied; a plan touching a pinned file is rejected; a plan with a wrong `count` is rejected; a failing `local_refs` restores the landing byte-for-byte; a timeout leaves the landing unchanged.
- Manual: 3 production tickets with the flag on, landings opened in a browser.
- RC.

## PR-51: Asset layout: judge only what the stage broke

> PR-39 follow-up, from the first production test (ticket 28160, 2026-12-01; `docs/inbox.md`).

**Why.** With `ASSET_LAYOUT_ENABLED=true` on ticket 28160:
- `VSL1`: root 10 → 5 files, only pinned files left, no rollback. Good.
- `newsBLOG1`, `newsBLOG2`: **rolled back**. `_validate_post_layout` requires `check_landing` `local_refs` to pass completely, and these landings already had broken references **before** the stage (responsive `srcset` images that wget did not fetch). The stage is blamed for, and undone because of, damage it did not cause.
- `favicon.ico` went to `_trace/<landing>/orphans/`: nothing references it, but browsers request `/favicon.ico` by fixed path. The landing lost its icon.
- `_validate_post_layout` parses the main file with BeautifulSoup **without** `mask_php`, unlike the reference collector (`landing_refs.py`). PHP inside an attribute (`src="<?= $img ?>"`) can be read as a broken reference.

**Changes** (all in `app/services/asset_layout.py` and `app/core/config.py`; behaviour changes only with `ASSET_LAYOUT_ENABLED=true`)
- **Post-check = "no new broken references".** Run `_check_local_refs` on the landing **before** the stage too (same main file, same parsing) and keep its `details` set. After the stage, the check fails only if `after.details - before.details` is not empty; the message lists the new entries. References that were broken before stay in `layout.json` as `broken_before` (count + first 20), so the owner still sees them. The inventory comparison (same resolved set, no more `local_missing`) is unchanged.
- **PHP masked in the post-check:** both the before and the after run parse the main file after `mask_php` (from `app/utils/html_php.py`, as the collector does); placeholders are never reported as broken references.
- **`favicon.ico` pinned:** add it to `ASSET_LAYOUT_PINNED`; a pinned file is never moved and never an orphan (already the rule for pinned files; add a test that proves it for an unreferenced pinned file).
- Size: under ~80 changed lines of production code.

**Not in this PR:** turning the flag on (the owner does that in production `.env` after this PR), fetching missing `srcset` images (inbox item), PR-44/45/46.

**Verification**
- Unit tests in `tests/test_asset_layout.py`:
  - a landing whose `index.html` already has a broken `<img src="missing.png">` and a movable `style.css` → the stage succeeds, `style.css` moves to `css/`, `layout.json` has `broken_before` with `missing.png`, no rollback;
  - a landing where the move itself would break a reference (force it, e.g. by monkeypatching the rewrite to skip one file) → rollback, the message names the new broken reference only;
  - `src="<?= $img ?>"` in `index.php` → not a broken reference, no rollback;
  - an unreferenced `favicon.ico` in the root stays in the root and is not in `orphans`.
- Golden tests unchanged (flag off).
- Manual: ticket 28160 again with the flag on: `newsBLOG1/2` not rolled back, their `layout.json` lists `broken_before`, the landings look the same in a browser as with the flag off; `favicon.ico` stays in the root.
- RC.

## PR-47: Video: try every stream found on the donor (urgent)

> Re-specified on 2026-12-01. The first PR-47 bundled seven behaviour changes and did not converge (2072 → 2865 weighted lines in one revise, new major concerns each round; see `docs/inbox.md`, 2026-12-01). Rejected and split into **PR-47** (this: candidates and ordered attempts), **PR-49** (VSL stage only for VSL landings, never silent) and **PR-50** (pandavideo). Browser fallback: PR-48.

**Why.** `VideoExtractorService.process_landing` (2A–2D) and `inspect_local_landing_for_video` stop at the **first** player they recognise and accept any file `_is_valid` accepts. Ticket 27513, 2026-11-27 worker log: `Glucortex-CZ-LP-LP-VSL3` has a YouTube player (`EyCi5_JuAh4`) and a converteai player; YouTube is tried first, `yt-dlp` HTTP 403 ×3, the extractor gives up. The converteai stream was found only by the later VSL stage, from a `<link rel=preload>` that PR-37 now (correctly) removes before that stage, so since 2026-12-01 the landing has no video.

**Changes**
- New module `app/services/video_discovery.py` (keep `video_extractor.py` changes small):
  - `discover_candidates(landing_dir, source_url, edit_instructions) -> list[Candidate]` on the landing files as they are when the `video_extractor` stage runs (right after download, before any cleanup). `Candidate`: `player`, `url`, `source` (which file/element it came from). **All** candidates, duplicates merged, in this order: ticket video instruction; dedicated stream players (the converteai/vturb, videomax and flexplay patterns that `inspect_local_landing_for_video` already knows); direct `.m3u8`/`.mp4` URLs in HTML, preload links and the landing's own JS; local video files already on disk; YouTube last.
  - Reuse the existing detection code; move it, do not rewrite it.
- `VideoExtractorService.process_landing`: replace the 2A–2D chain by a loop over the candidates with the existing `download_video`. A candidate succeeds only if the file passes `_is_valid` **and** lasts at least `VIDEO_MIN_DURATION_S` (default 20 s, ffprobe); otherwise the file is removed and the next candidate is tried. An exception in one candidate is caught and recorded; the loop continues.
- Writes `_trace/<landing>/video.json`: candidates, every attempt (`player`, `url`, `result`: `ok` / `download_failed` / `too_short` / `error`, one-line reason, duration) and the chosen candidate; the same summary goes into the stage decisions.
- Setting `VIDEO_DISCOVERY_ENABLED` (default `true`): `false` → the old 2A–2D chain unchanged.
- Size: under ~500 changed lines of production code.

**Not in this PR** (each has its own PR): how the video is put into the HTML (unchanged step 3), `interactive_vsl_service`, "is a video expected" and warnings (PR-49), pandavideo and Referer headers (PR-50), browser (PR-48), the ticket result format.

**Verification**
- Unit tests on the real donors in `tests/fixtures/video/` (see its README; do not modify them; downloads, `yt-dlp`, ffmpeg/ffprobe stubbed):
  - `27513-vsl3`: candidates contain converteai before YouTube; with converteai succeeding it is chosen; with converteai stubbed to fail and YouTube to 403 both attempts are recorded and no file is left.
  - `27513-vsl7`: YouTube `unavailable` recorded, no file.
  - a candidate whose download lasts 3 s → `too_short`, next candidate tried.
  - an exception in one candidate → recorded, next candidate tried.
  - `VIDEO_DISCOVERY_ENABLED=false` → the old chain is called.
- Manual: ticket 27513 with `SANITIZE_HEAD_ENABLED=true`: `VSL3` gets its converteai video again; `VSL2`, `VSL4`, `VSL6` keep theirs.
- RC.

## PR-49: The VSL stage only for VSL landings, never silent

**Why.**
- 2026-12-01, ticket 28591 `Altensia-ID-ND-LP-prodaj`: a sales page, the ticket asked only for texts, product photo and an empty phone field. `interactive_vsl_service` treated it as a VSL because its `video.mp4` is larger than 15 MB: the order form in `offer-section__card` got `d-none` (shown only after the video) and the donor's click-to-play `video-card` was replaced by an autoplay/muted/loop VSL player. The landing loses orders.
- 2026-11-27, ticket 27513 `Glucortex-CZ-LP-LP-VSL`: an 83 KB file was on disk, so `is_vsl_landing` declared the landing "an animation, not a VSL" although its name says VSL, and no stream was searched.
- 4 of 7 VSL landings of 27513 finished `ok` without a video; nobody was told.

**Changes**
- `is_vsl_landing`: a landing is a VSL **only** if its target name contains `VSL` as a word part (as the existing name regex). The size of local videos, the donor URL and the ticket instructions no longer decide it in either direction.
  > **Owner decision 2026-12-02:** the first draft also made a landing a VSL when "a ticket instruction asks for VSL behaviour". The implementation of that rule (regexes over the instruction text) hid the order form on ordinary landings for instructions such as "Поставити форму після відео", "Прибрати VSL", "як у Glucortex-CZ-LP-LP-VSL" or a file `vsl_banner.png`, i.e. the very bug this PR fixes. The rule was dropped in the revision: the landing name, set by the buyer, is the only signal. A landing that should behave as a VSL is named with `VSL`.
- Not a VSL but a video was found (PR-47): the VSL template is not applied; the donor's player markup and behaviour stay, only its external source becomes the local `video.mp4` (as `video_extractor` already does for a plain `<video>`). The order form is never hidden on a non-VSL landing.
- `interactive_vsl_service` uses `video.json` (PR-47) and does not search the markup again.
- **Video expected:** a VSL landing, or PR-47 found any player candidate, or the ticket has a video instruction. Expected and no valid video → the landing entry in `result.json` gets `warnings: [{"code": "video_missing", "attempts": [...]}]`, and the run output prints it. The status stays `ok`; no new status.
- Setting: none (behaviour fix); the VSL template itself is unchanged.
- Size: under ~400 changed lines of production code.

**Not in this PR:** how candidates are found or downloaded (PR-47, PR-50, PR-48); notifications.

**Verification**
- Unit tests: a non-VSL landing with a 95 MB `video.mp4` and a donor `video-card` (the real donor, already in `tests/fixtures/video/28591-prodaj/`) → no `d-none` on the form, the donor player kept with `src=video.mp4`; a VSL-named landing with only an 83 KB file → treated as VSL; VSL landing without a valid video → `video_missing` warning in `result.json`; a landing without player markup and without VSL in the name → no warning.
- Manual: ticket 28591 (Altensia) and 27513 again; the Altensia form visible at once, its video starts on click.
- RC.

## PR-50: pandavideo: the right video, and a protected player named as such

**Why.** Investigated on 2026-12-02 in a browser (27513 `Glucortex-CZ-LP-LP-VSL`, donor `wall-trixbr.info`):
- The landing's video is `1af2a3bb-49c5-4683-8582-21dcad9b7275` (14:55), the id in the player iframe `player-vz-fdfb02cb-7a8.tv.pandavideo.com/embed/?v=…`. PR-47 took `e82bae72-…` from a `<link rel=preload>` in `<head>`, a different video.
- A plain `b-vz-<lib>.tv.pandavideo.com.br/<id>/playlist.m3u8` (both ids) always returns the same 6.04 s clip, 2 fragments, whose frames read **"Playback not allowed on this domain or subdomain."** Tested with no headers, with `Referer`/`Origin` of the player domain and of the donor domain: no difference.
- The real player requests `playlist.m3u8?token=…` (a token computed by the player, not present in the public config JSON) and the segments are AES-128 encrypted with an `enc.key` behind a CloudFront signature valid for seconds. So no static request can fetch it; the owner downloads such videos by hand with a browser extension (FetchV). That path is PR-48.

**Changes**
- `video_discovery`: pandavideo candidates take the video id from the player iframe first (`player-vz-<lib>.tv.pandavideo.com(.br)/embed/?v=<id>`, also a wget-saved embed file such as `index.html?v=<id>&…html`), ids from preload links and config URLs after it; duplicates merged.
- After a pandavideo download, the "playback not allowed" stub (about 6 s, 2 fragments; the real file is in `tests/fixtures/video/pandavideo-playback-not-allowed.mp4`) is recorded as `result: "domain_protected"` with the reason "pandavideo playback needs the player's token", not `too_short`. The `video_missing` warning then shows that reason, and `video.json` marks the landing `needs_browser: true` (input for PR-48).
- No `Referer`/`Origin` tricks: they do not help (see above).
- Size: under ~150 changed lines of production code.

**Not in this PR:** downloading protected pandavideo streams (PR-48), other players.

**Verification**
- Unit tests on `tests/fixtures/video/27513-vsl` (do not modify the fixtures): the first pandavideo candidate is `1af2a3bb-…` from the iframe, `e82bae72-…` comes later; a stubbed download returning `pandavideo-playback-not-allowed.mp4` gives `domain_protected` and `needs_browser`.
- Manual: 27513 again: `Glucortex-CZ-LP-LP-VSL` shows `video_missing` with reason `domain_protected`.
- RC.

## PR-48: Browser fallback for video streams

**Why.**
- Some players hide the stream URL in obfuscated code (2026-12-01: `Glucortex-CZ-LP-LP-VSL5`, Hls.js inside `player-6e353a66e649.js`, every string behind `_0x…` lookups). No static pattern finds it; the page itself requests the stream as soon as it plays.
- Some players protect the stream (2026-12-02, pandavideo on 27513 `Glucortex-CZ-LP-LP-VSL`, see PR-50): the playlist works only with a token the player computes (`playlist.m3u8?token=…`), segments are AES-128 with a short-lived signed key. In a browser it plays (14:55). **Owner decision 2026-12-02:** such videos are downloaded the way the owner already does by hand (FetchV browser extension): capture the stream the player requests and download it at once.

**Changes**
- Runs only when PR-49 says a video is expected and none of PR-47's candidates produced a valid video, or PR-50 marked the landing `needs_browser` (so landings without a video never open a browser).
- Opens the original donor URL (`source_url`) in headless Chromium (Playwright, as used by the downloader), desktop and mobile viewport, clicks the first visible play control (`#play`, `[class*=play]`, `video`, a player iframe's play button), and records network requests **of the whole browser context, cross-origin iframes included** (the pandavideo player runs in an iframe on another domain), for `.m3u8`, `.mpd`, `.mp4` and `video/*` responses, for up to `VIDEO_BROWSER_TIMEOUT_S` (default 25 s).
- Captured URLs become PR-47 candidates with the exact request headers the browser sent (`Referer`, `Origin`, cookies of that context). A captured playlist with a token is downloaded **immediately**, while the token and the signed key are valid (`yt-dlp`/ffmpeg handle AES-128 HLS when the key URL is reachable); the result goes through the same validation (duration ≥ `VIDEO_MIN_DURATION_S`).
- Records the browser attempt in `video.json` (`source: browser`, what was clicked, what was captured, timing).
- Setting `VIDEO_BROWSER_FALLBACK_ENABLED` (default `false`): the owner turns it on after a few tickets.
- Never blocks the ticket: any browser error or timeout ends the attempt; the `video_missing` warning remains with the browser attempt listed.

**Verification**
- Unit tests with Playwright stubbed: captured `.m3u8` (with a token query) becomes a candidate with the captured headers and is downloaded; nothing captured → `video_missing` unchanged; a browser error is recorded and the ticket continues; not run when no video is expected or when PR-47 already found a video; runs when PR-50 set `needs_browser`.
- Manual: ticket 27513 with the flag on: `Glucortex-CZ-LP-LP-VSL` (pandavideo, 14:55) and `Glucortex-CZ-LP-LP-VSL5` (obfuscated Hls.js) get their videos.
- RC.

## PR-44: External assets become local files

**Why.** Split from PR-39 (2026-11-29). External assets survive in finished landings: CSS `url(https://<donor>/…)` in 4 of 17 production landings, an external `<source src>` and an external stylesheet; lazy images (`data-src`) are not downloaded at all (comment in `external_wget.py`). If the donor host goes down or blocks hotlinking, the landing breaks; the donor also sees our traffic.

**Changes**
- **Scope (owner, 2026-11-29):** only landings with `requires_deep_audit=true` (donor / external). Landings from our own servers (`requires_deep_audit=false`) are not changed by this PR; the stage records `skipped: internal` in the trace.
- `app/services/asset_layout.py` (PR-39), step 2 before the layout: download every `external` reference from the PR-36 inventory that is an asset (image, font, CSS, video poster, icon; by extension or by `Content-Type`) with the existing download helper and its timeouts, into the folder PR-39 uses for its kind. CSS downloaded this way is scanned again for its own `url()` (depth 2). `data-src`/`data-srcset`/`data-bg` images are downloaded too.
- Not downloaded: `allowed_external`, `<a href>`, video-player iframes, anything with a PHP placeholder. A failed download stays external and is reported in `layout.json` and the trace.
- Limits: `ASSET_DOWNLOAD_MAX_MB` per file (default 20), `ASSET_DOWNLOAD_MAX_FILES` per landing (default 200); beyond them → reported, not downloaded.
- Runs only when `ASSET_LAYOUT_ENABLED` is on (PR-39), plus its own `ASSET_DOWNLOAD_ENABLED` (default `true`).

**Verification**
- Unit tests (network stubbed): a remote `url()` in CSS, a remote `<img src>`, a `data-src` image and a remote stylesheet with its own `url()` → all local, references rewritten; a download failure leaves the URL and reports it; size and count limits respected; PHP placeholders untouched.
- PR-36 inventory on production storage after the change: 0 `external` assets other than `allowed_external` and reported failures.
- RC.

## PR-40: Markup validation and safe repairs

**Why.** Missing or broken markup is found only by eye. Basic tags were present in all 17 production landings, so the risk is in what nobody checks: unclosed tags after AI edits, duplicate `id`s (the form logic relies on `#order_form`), `lang` that does not match the GEO, `<img>` without `alt`, broken in-page anchors.

**Changes**
- **Scope (owner, 2026-11-29):** the check and `markup.json` run for every landing; the deterministic repairs only for `requires_deep_audit=true`. Landings from our own servers are reported, never changed.
- `package.json` + `package-lock.json` at the repository root with pinned `html-validate` and `prettier` (PR-41); install with `npm ci`; DEPLOY.md documents it for the production Mac.
- `.htmlvalidate.json`: `html-validate:recommended` minus rules that donor landings break harmlessly (inline styles, deprecated presentational attributes), plus the rules above as errors.
- `app/services/markup_check.py`, traced stage `markup_check` after `asset_layout`:
  - runs `html-validate --formatter json` on the masked main page (PHP placeholders kept as text) with a timeout;
  - own checks: `<html lang>` equals the ticket GEO language (map from GEO code), exactly one `#order_form` per form-landing, `href="#x"` targets exist, `<meta charset>` is in the first 1024 bytes;
  - **deterministic repairs** only for: missing `<!doctype html>`, `charset`, `viewport`, `lang` (set from GEO), `alt=""` on `<img>`; each repair recorded;
  - everything else goes to `_trace/<landing>/markup.json` and to the RC; the landing is **not** re-serialised by a parser (that moves nodes and breaks PHP).
- `check_landing`: new check `markup` reading the same rules (fails on errors, warns on warnings).
- Agent repair of the remaining errors is **not** in this PR: the QA command (PR-35) can take `markup.json` as a complaint later.
- If `node`/`html-validate` is missing the stage logs a warning and skips (fail-open); `check_landing` reports `markup: skipped`.

**Verification**
- Unit tests: fixtures with each defect → the expected finding; each deterministic repair applied once and idempotent; PHP intact; missing `node` → skipped, ticket fine.
- Golden tests: regenerate; only the listed repairs differ.
- Manual: PR-36 inventory script extended with markup counts on production storage.
- RC.

## PR-41: Prettier as the last step

**Why.** The owner wants the delivered landing formatted the way an editor formats on save: readable HTML, CSS and JS with consistent indentation.

**Changes**
- **Scope (owner, 2026-11-29):** only landings with `requires_deep_audit=true` (donor / external). Landings from our own servers (`requires_deep_audit=false`) are not changed by this PR; the stage records `skipped: internal` in the trace.
- `.prettierrc` (pinned options: `printWidth 120`, `htmlWhitespaceSensitivity: "css"`) and `.prettierignore` (`*.min.*`, `jquery*`, vendor folders, `video/`).
- `app/services/formatter.py`, traced stage `format` after `markup_check`, the last stage that changes files:
  - HTML/PHP: mask PHP blocks, run Prettier on the masked text, restore; if restoring does not give back every block byte-for-byte, keep the unformatted file and report;
  - CSS and own JS (`js/comeback.js` excluded: it is a pinned template): Prettier directly;
  - a file Prettier rejects (syntax error) stays as it was and is reported in the trace.
- After formatting: PR-36 inventory and `check_landing` run again; any new failure restores the pre-stage snapshot.
- Setting `FORMAT_ENABLED` (default `true`); missing `node` → skip with a warning.
- Golden tests compare formatted output; `--update-golden` regenerates once in this PR.

**Verification**
- Unit tests: PHP inside attributes, `<script>` with PHP, inline `style` survive; formatting twice gives the same bytes; a broken JS file is left unchanged and reported.
- Golden tests: one intentional regeneration; the reviewer checks the `expected/` diff is whitespace only (`git diff -w --stat` empty).
- Manual: a production ticket, landing opened in a browser before and after: no visual difference.
- RC.

## PR-42: Model names from settings; off `gemini-3.8-flash` (urgent)

**Why.** `gemini-3.8-flash` is "Leaving Soon" in agy ([decision 0013](./decisions/0013-gemini-4-models.md)). It is hard-coded as the first choice of `llm_pipeline` (ticket parsing, complaint splitting for `run_qa.py`) and as the default of the AI landing editor / QA agent. When it disappears, every ticket falls back to slower models or fails, and changing it needs a code change. `urgent: true`: production breaks when the model is removed.

**Changes**
- `app/core/config.py`: `AgySettings` (`env_prefix="AGY_"`) with `model: str = "gemini-4-hydrogen-high"`; exposed as `settings.agy`.
- `app/services/llm_pipeline.py` `get_default_pipeline`: the agy entry uses `settings.agy.model` instead of the literal `"gemini-3.8-flash"`; remove `"gemini-3.8-flash"` from the Gemini API fallback list (the rest of the order unchanged).
- `app/services/ai_landing_editor.py`: default of `LANDING_AI_EDITOR_MODEL` becomes `"gemini-4-neon-medium"` (an env value still wins). The QA agent (`app/services/qa/agent.py`) keeps using the same constant.
- `.env.sample`: `AGY_MODEL`, `LANDING_AI_EDITOR_MODEL`, `LANDING_AI_EDITOR_EFFORT`, `LANDING_AI_EDITOR_TIMEOUT`, `LANDING_AI_EDITOR_RETRIES` with their defaults and a one-line comment each (they are read today but not documented).
- No other behaviour change.

**Verification**
- Unit test: `get_default_pipeline()` with agy available starts with `{"provider": "agy", "model": settings.agy.model}`; with `AGY_MODEL=gemini-4-neon-low` in the environment it uses that; `"gemini-3.8-flash"` appears nowhere in the pipeline.
- Unit test: `ai_landing_editor.AGENT_MODEL` defaults to `gemini-4-neon-medium` when the env var is unset (reload the module).
- `grep -rn "3\.8-flash" app run_qa.py` finds nothing.
- Golden tests unchanged.
- Manual on production: one `run_qa.py --dry-run` → the log shows `agy:gemini-4-hydrogen-high` and the split takes seconds, not ~1.5 min.

## PR-43: Storage by day (`storage/<YYYY-MM-DD>/t<N>_<ticket>`)

**Why.** All tickets share one flat `storage/` with one running number, and a ticket processed again reuses its old folder and works on top of the old files. To get a clean re-run and numbers that start at `t1` every day, the owner moves earlier days out by hand (`~/Desktop/data-for-analiz/day1`, `day2`, 6.2 GB on 2026-11-29) or deletes them. Moved-out tickets are invisible to `run_qa.py` and to the cycle analysis; deleted ones lose their trace and donor. Owner's decisions (2026-11-29): a folder per day, numbering per day; a ticket re-run on the same day replaces its folder; the earlier days come back into storage.

**Changes**
- `app/services/scraper.py` `get_ticket_storage_dir(base_dir, ticket_id, today=None)` (`today`: local date in `settings.timezone`, default `Europe/Kiev`; a parameter so tests can set it). Rules, in this order:
  1. **Unfinished run of this ticket** (a `t<N>_<ticket>` folder without `result.json`) in today's or yesterday's day folder, or in the legacy flat layout: **reuse it unchanged** (interrupted job retried by `run_queue.sh`, possibly after midnight). Same as today's behaviour.
  2. **Finished run of this ticket today** (`<today>/t<N>_<ticket>` with `result.json`): **empty the folder and reuse it** (same number). The previous files are removed, not merged.
  3. Otherwise **claim the next `t<N>` inside `<base>/<today>/`** (numbering per day, starting at 1), with the same atomic `mkdir` claim loop as now.
  - A finished run on an earlier day is never touched.
- `app/services/qa/locate.py`: ticket dirs are searched in `storage/<date>/` folders (newest date first) and in the legacy flat layout; "newest" for a ticket = the newest date folder, then the highest `t<N>`. `QA_SEARCH_TICKETS` counts across days.
- `scripts/migrate_storage_layout.py <storage_dir> [--from <dir> ...] [--dry-run]`: moves legacy flat `t<N>_<ticket>` folders (from `storage_dir` and each `--from` dir, recursively one level, e.g. `day1/`) into `<storage_dir>/<date>/`, date = local date of `result.json` mtime (folder mtime when missing). Keeps the folder name; on a name clash in the target day appends `-2`. Idempotent; prints every move; `--dry-run` moves nothing. Run once on production after deploy (DEPLOY.md).
- Settings: `TIMEZONE` (default `Europe/Kiev`) in `config.py` and `.env.sample`.
- Docs: ARCHITECTURE (storage layout), DEPLOY (migration step; retention becomes "delete day folders older than N days", input for PR-30), README.

**Not in this PR:** retention (PR-30), changing anything inside a ticket folder.

**Verification**
- Unit tests for `get_ticket_storage_dir` with a fixed `today`: first ticket of a day → `<today>/t1_<id>`; second ticket → `t2`; same ticket again today after `result.json` → same path, folder emptied; unfinished today → same path, files kept; unfinished yesterday → yesterday's path reused; finished yesterday → new `<today>/t1_<id>`, yesterday untouched; legacy flat unfinished folder → reused; two concurrent claims never get the same number.
- Unit tests for `locate.py`: a ticket found in a date folder and in the legacy layout; the newest run wins.
- `migrate_storage_layout.py`: dry run prints and moves nothing; real run moves by date, keeps names, second run is a no-op, clash → `-2`.
- Golden tests unchanged.
- Manual on production: `scripts/migrate_storage_layout.py ~/automation-data/storage --dry-run`, then for real; one ticket → `storage/<today>/t1_<id>`; `run_qa.py <id> --dry-run` finds a landing from a migrated day.

## Progress Tracking

| Stage | PRs | Estimate | Outcome |
|---|---|---|---|
| 0 | PR-00 | 0.5–1 day | Tests run without a DB; a landing quality checklist exists |
| 1 | PR-01 … PR-11 | 3–5 days | No hangs, lost tickets or false "done" that go unnoticed |
| 2 | PR-12 … PR-16 | 4–6 days | Secrets out of code; Docker and Mac behave the same |
| 3 | PR-17 … PR-23 | 2–3 weeks | Safe re-runs, intact PHP blocks, bounded memory |
| 4 | PR-24 … PR-32 | 4–6 weeks | Clear architecture, ready for parallel processing |

> [!CAUTION]
> PRs marked **shadow → enforce** (PR-01, PR-09, PR-13) are **two-step**. Never combine introducing a behaviour with enabling it: collect logs from real tickets first.

## PR-52: -SS landings: the editor validator expects no form, a rollback is never silent

**Why.**
- 2026-12-02, ticket 29033 `GlycoIQ-USA-GO-prelend-SS`: the AI editor applied all 11 instructions (translation, header, removed blocks and buttons, the form replaced by one `gooffer` CTA to `/?lp=1`, exactly what the editor's own SS prompt and its mandatory `gooffer` instruction demand). `AiLandingEditorService._validate_file` then reported `order form removed` / `form action order.php removed` and restored the backup. Fixed by hand afterwards.
- 2026-12-02, ticket 29019 `Viscerex-Blood-SE-GO-prelend-SS`: the same two problems, the same rollback.
- Both tickets finished `ok`: `process_landing` returns `ok=False`, `scraper.py` ignores the result, `stages.jsonl` records `ai_landing_editor` as `ok` with 0 changes, `result.json` says `ok`. Nothing of the ticket was done and nobody was told.
- The rule contradicts the SS mode itself (`LandingFinalizerService.is_ss_landing`: no `order.php`, CTAs get `gooffer`). So **every `-SS` landing whose instructions remove the form is rolled back**, and `run_qa.py` (`qa/checks.py::validate_changed_html_php`) uses the same validator, so a QA fix of such a landing is rolled back too.

**Changes**
- `_validate_file(original, updated, *, ss: bool = False)`. With `ss=True` a missing `<form>` / `order.php` is not a problem. Instead the updated file must keep at least one conversion link: an element with class `gooffer` or `href="/?lp=1"`; none → problem `ss: no gooffer/?lp=1 link`. With `ss=False` the behaviour is unchanged.
- Callers pass the mode from the landing name via `is_ss_landing`: `AiLandingEditorService` (`landing_dir.name`) and `qa/checks.py::validate_changed_html_php` (needs the landing name or directory).
- A rollback is never silent:
  - the `ai_landing_editor` stage gets `status="failed"` and `decisions.rolled_back = [problems]` (`trace` handle);
  - the landing entry in `result.json` gets `warnings: [{"code": "ai_editor_rolled_back", "problems": [...]}]` through the existing `warnings` list (PR-49), and the run output prints it. The landing status stays `ok`, no new status (same convention as `video_missing`);
  - the agent's rejected version of every changed HTML/PHP file is copied to `_trace/<landing>/rejected_edit/` before the restore, so a false positive can be accepted by hand instead of redoing the work.
- An agent error that triggers a rollback (the existing `last_error` path) gets the same stage status, warning code and `rejected_edit/` copy.
- Setting: none (behaviour fix).
- Size: under ~200 changed lines of production code.

**Not in this PR:** other validator false positives (`VSL marker removed`, 28591 / 28491); the ticket buyer instruction "do not touch our scripts" (sanitizer); `image_replacer` replacing files that the page loads from absolute donor URLs (inbox 2026-12-02); notifications.

**Verification**
- Unit tests on synthetic HTML (no real landing content):
  - SS name `X-US-GO-prelend-SS`, original with `<form action="order.php">`, updated without a form but with `<a class="btn gooffer" href="/?lp=1">` → no problems;
  - the same pair with a non-SS name → `order form removed`, `form action order.php removed` (unchanged behaviour);
  - SS, updated without a form and without any `gooffer` / `/?lp=1` → `ss: no gooffer/?lp=1 link`;
  - `qa/checks.py::validate_changed_html_php` with an SS landing directory → no problems for the first pair;
  - a forced rollback → `stages.jsonl` stage `failed` with `rolled_back`, `result.json` warning `ai_editor_rolled_back`, `_trace/<landing>/rejected_edit/index.html` present.
- Manual (dev run, not production): re-run ticket 29033; the editor's changes stay, no rollback, `check_landing.py --ss` passes.
- RC.
