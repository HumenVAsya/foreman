import logging

from tools.foreman import proc
from tools.foreman.progress import AgentStream, pytest_summary

# Real events captured from `agy --output-format stream-json` (trimmed).
EVENTS = [
    '{"event":"init","conversation_id":"c","init":{"model":"gemini-3.8-flash-high","cwd":"/tmp"}}',
    '{"event":"step_update","step_update":{"step_index":1,"state":"DONE","step_type":"agent_response",'
    '"usage":{"input_tokens":9074,"output_tokens":820,"total_tokens":9894}}}',
    '{"event":"step_update","step_update":{"step_index":2,"state":"ACTIVE","step_type":"tool",'
    '"tool_name":"write_file","tool_info":{"name":"write_file","parameters":{"Path":"/wt/hello.txt"}}}}',
    '{"event":"step_update","step_update":{"step_index":4,"state":"ACTIVE","step_type":"tool",'
    '"tool_name":"run_command","tool_info":{"name":"run_command","parameters":{"CommandLine":"cat hello.txt"}}}}',
    '{"event":"step_update","step_update":{"step_index":6,"state":"ACTIVE","step_type":"agent_response","text_delta":"done"}}',
    '{"event":"step_update","step_update":{"step_index":6,"state":"DONE","step_type":"agent_response","text_delta":"\\n",'
    '"usage":{"input_tokens":2296,"output_tokens":28,"total_tokens":2324}}}',
    '{"event":"result","result":{"status":"SUCCESS","response":"done"}}',
    'not json at all',
]


def test_agent_stream_parses_real_events(tmp_path, caplog):
    s = AgentStream("implementer", "PR-00", tmp_path / "wt")
    with caplog.at_level(logging.INFO, logger="foreman"):
        for line in EVENTS:
            s.on_line(line)
    assert s.model == "gemini-3.8-flash-high"
    assert s.tool_calls == 2 and s.status == "SUCCESS" and s.response == "done"
    assert s.tokens()["total_tokens"] == 9894 + 2324
    text = caplog.text
    assert "model: gemini-3.8-flash-high" in text and "cat hello.txt" in text and "💬 done" in text


def test_pytest_summary():
    out = "....\n1 failed, 64 passed, 14 deselected, 2 errors in 277.15s (0:04:37)\n"
    assert pytest_summary(out) == "1 failed, 64 passed, 14 deselected, 2 errors"
    assert pytest_summary("26 passed in 5.04s") == "26 passed"
    assert pytest_summary("no summary") == ""


def test_proc_streams_lines_and_ticks(tmp_path):
    lines, ticks = [], []
    res = proc.run("echo a; sleep 1.3; echo b", cwd=tmp_path, timeout=10,
                   on_line=lines.append, on_tick=ticks.append, tick_every=0.5)
    assert res.ok and lines == ["a", "b"] and len(ticks) >= 1
    assert proc.fmt_duration(75) == "1m15s" and proc.fmt_duration(9) == "9s"


def test_response_is_the_last_message_not_agys_concatenation(tmp_path):
    """PR-07: agy's result.response joined an interim 'tests are running' message with the summary."""
    s = AgentStream("implementer", "PR-07", tmp_path, verbose=False)
    for line in (
        '{"event":"step_update","step_update":{"step_index":3,"state":"DONE","step_type":"agent_response",'
        '"text_delta":"Tests are currently running in the background; waiting for completion."}}',
        '{"event":"step_update","step_update":{"step_index":9,"state":"DONE","step_type":"agent_response",'
        '"text_delta":"Addressed the feedback: reset clears ARQ keys."}}',
        '{"event":"result","result":{"status":"SUCCESS","response":"Tests are currently running in the background;'
        ' waiting for completion.\\nAddressed the feedback: reset clears ARQ keys."}}',
    ):
        s.on_line(line)
    assert s.response == "Addressed the feedback: reset clears ARQ keys."


def test_response_falls_back_to_result_when_no_message_was_streamed(tmp_path):
    s = AgentStream("implementer", "PR-01", tmp_path, verbose=False)
    s.on_line('{"event":"result","result":{"status":"SUCCESS","response":"only in the result"}}')
    assert s.response == "only in the result"
