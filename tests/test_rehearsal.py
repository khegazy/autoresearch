# ruff: noqa: F811  (the fixture fake_tmux is imported from test_console and named as an argument)
"""The dress rehearsal's scripted agent and its scenarios (``tests/rehearsal/``; plan ``docs/notes/plans/dress_rehearsal.md``, task T1).

Unit level: no site, no container, no Slurm. The program is the one that runs in the agent container; here it runs in
process with a fake transport to the real tool handler of ``make_phase1`` (the postdoc, both students and the stand-in
as four agents that take turns), and against a real in-process ``serve_console`` over Unix sockets.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest import mock

import pytest
import yaml
from autoresearch import control, rread
from autoresearch.console import serve_console
from autoresearch.durable import read_jsonl
from autoresearch.pings import Channels, PingConfig, Pinger
from autoresearch.proxy import ROLE_SETS
from autoresearch.records import (
    Digest,
    Question,
    Report,
    append_decision,
    find_record,
    read_decisions,
    record_sha256,
    write_record,
)

from helpers import (
    PROXY_AGENTS,
    ROOMY,
    SUBMISSION_LAB,
    end_job,
    init_project,
    make_agent,
    make_phase1,
    reap_orphan_zombies,
    serve_threads,
    write_case_set,
    write_file,
)
from test_console import (  # noqa: F401 - a fixture
    PASSWORD,
    FakeControl,
    Rig,
    fake_tmux,
    settings_rig,
)

REHEARSAL = Path(__file__).parent / "rehearsal"


def load(name: str):
    """Import ``tests/rehearsal/<name>.py`` (a folder that is not a package, and is run as a script by the driver)."""
    spec = importlib.util.spec_from_file_location(
        f"rehearsal_{name}", REHEARSAL / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up
    spec.loader.exec_module(module)
    return module


agent, build_roles = load("agent"), load("build_roles")
SCENARIOS = build_roles.load_scenarios()
ACTIONS = {
    "tool",
    "git",
    "write",
    "read",
    "glob",
    "typed",
    "inbox",
    "stop",
    "console",
    "relay",
    "idle",
}
KEYS = ACTIONS | {"name", "args", "text", "prepend", "under", "post", "match", "button", "form", "all", "expect", "save", "poll_s", "deadline_s", "soft", "each", "when", "delay_s", "owed", "either"}  # fmt: skip
# What the variables of a scenario hold, as far as a step's arguments go (ids and values of the right kind).
SCOPE = {
    "typed": "A line.", "problem": "P-001", "approach": "A-001", "report": "RP-001", "close_report": "RP-003", "commit": "e" * 40,
    "proposed": ["A-001", "A-002"], "reports": ["RP-001", "RP-002"], "all_reports": ["RP-001", "RP-002", "RP-003"],
    "trial_ids": [f"T-00000{i}" for i in range(1, 5)], "s3_ids": ["T-000005"], "s7_ids": ["T-000006"], "s7b_ids": ["T-000007"],
    "note": "problems/P-001/handoff.md",
}  # fmt: skip


# ------------------------------------------------------------------------------ the scenarios


def test_every_step_is_well_formed_names_one_action_and_a_tool_of_its_role_with_arguments_the_tool_accepts(
    tmp_path,
):
    lab = make_phase1(tmp_path)
    agents = {"postdoc": PROXY_AGENTS["postdoc"], "student": PROXY_AGENTS["student"]}
    assert set(SCENARIOS) == {
        "postdoc",
        "student1-g1",
        "student2-g1",
        "student2-g2",
        "standin",
    }
    for who, scenario in SCENARIOS.items():
        for step in scenario["steps"]:
            assert set(step) <= KEYS and len(ACTIONS & set(step)) <= 1, (
                who,
                step["name"],
            )
            if "tool" not in step:
                continue
            offered = {t["name"] for t in lab.list(agents[scenario["role"]])}
            assert step["tool"] in offered, (
                who,
                step["name"],
                "the role may not call it",
            )
            for item in SCOPE[step["each"]] if "each" in step else [None]:
                lab.parse(
                    step["tool"],
                    **agent.fill(step.get("args", {}), {**SCOPE, "item": item}),
                )


# ------------------------------------------------------------------------------ the role files


def test_a_role_file_is_valid_python_for_the_image_carries_the_scenario_intact_and_uses_only_the_standard_library(
    tmp_path,
):
    files = build_roles.build_role_files(tmp_path / "roles")
    assert set(files) == {"postdoc", "student", "standin"}
    removed_in_313 = {"aifc", "audioop", "cgi", "cgitb", "chunk", "crypt", "imghdr", "lib2to3", "mailcap", "msilib", "nis", "nntplib", "ossaudiodev", "pipes", "sndhdr", "spwd", "sunau", "telnetlib", "uu", "xdrlib"}  # fmt: skip
    for role, path in files.items():
        source = path.read_text()
        tree = ast.parse(
            source, str(path)
        )  # the image's /usr/bin/python3 is Debian 13's, Python 3.13 (Containerfile)
        imported = {
            n.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for n in node.names
        }
        imported |= {
            node.module.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        }
        assert imported <= set(sys.stdlib_module_names) - removed_in_313, imported
        namespace: dict = {}
        exec("\n".join(source.split("\n")[:2]), namespace)  # noqa: S102 - the two lines the build wrote in front of the program
        want = {a: s["steps"] for a, s in SCENARIOS.items() if s["role"] == role}
        assert namespace["SCENARIO"] == want and json.loads(json.dumps(want)) == want
    steps = json.dumps(SCENARIOS["postdoc"]["steps"])
    assert (
        '"accept": true' in steps and '"ok": false' in steps
    )  # the JSON that Python would not read as a literal
    assert '"problem_text": null' in json.dumps(SCENARIOS["standin"]["steps"])
    assert (
        tuple(sorted(files)) == ("postdoc", "standin", "student")
        and "student2-g2" in files["student"].read_text()
    )


def test_the_built_file_run_as_the_container_runs_it_exits_non_zero_naming_the_step_that_does_not_match(
    tmp_path,
):
    steps = {
        "standin": [
            {"name": "00-fine", "expect": {}},
            {"name": "01-wrong", "expect": {"nothing": 1}},
        ]
    }
    role = tmp_path / "role.md"
    role.write_text(build_roles.role_source(steps))
    done = subprocess.run([sys.executable, "-I", str(role)], capture_output=True, text=True, env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]}, timeout=60, check=False)  # fmt: skip
    assert (
        done.returncode == 1 and not done.stdout and not done.stderr
    )  # the pane shows nothing
    failed = json.loads((tmp_path / ".rehearsal" / "FAILED").read_text())
    assert failed["step"]["name"] == "01-wrong" and "01-wrong" in failed["line"]
    assert "nothing is missing, expected 1" in failed["line"]


def test_lab_hook_can_be_imported_without_running_a_hook_and_still_runs_as_one(
    tmp_path,
):
    hook = Path(__file__).parent.parent / "hooks" / "lab_hook"
    loader = importlib.machinery.SourceFileLoader("lab_hook", str(hook))
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("lab_hook", loader)
    )
    loader.exec_module(module)  # would block on standard input before the guard
    assert callable(module.call) and module.TIMEOUT_S == 10
    done = subprocess.run([sys.executable, "-I", str(hook.parent / "post_tool")], input="{}", capture_output=True, text=True, env={"PATH": os.environ["PATH"], "THE_LAB_USER": "x", "THE_LAB_PASSWORD": "x", "THE_LAB_API_URL": "http://127.0.0.1:9"}, timeout=60, check=False)  # fmt: skip
    assert done.returncode == 0 and "post_tool hook" in done.stderr


# ------------------------------------------------------------------------------ restarts


class Killed(BaseException):
    """A kill of the container: not an ``Exception``, so the program does not catch it."""


def fake_context(
    folder: Path, answers: dict, hooks: dict | None = None, kill_on_sleep: bool = True
):
    """A postdoc ``Context`` whose lab answers from ``answers`` (by tool name) and records every call in ``log``; a sleep is a kill."""
    log, clock = [], [1_800_000_000.0]

    def request(method, path, body=None):
        log.append((path.split("?")[0].rsplit("/", 1)[-1], body))
        answer = answers[log[-1][0]]
        if isinstance(answer, BaseException):
            raise answer
        return answer() if callable(answer) else answer

    def sleep(seconds):
        clock[0] += seconds
        if kill_on_sleep:
            raise Killed

    def hook(name, event):
        log.append((f"hook:{name}", None))
        return (hooks or {}).get(name, "")

    ctx = agent.Context(agent="postdoc", request=request, hook=hook, roots={}, work=folder / "work", folder=folder / "home", sleep=sleep, now=lambda: clock[0])  # fmt: skip
    (folder / "work").mkdir(exist_ok=True)
    (folder / "home").mkdir(exist_ok=True)
    return ctx, log


QUIET = {"messages": {"messages": []}}


def test_a_restart_resumes_at_the_step_it_stopped_in_with_its_variables_and_repeats_no_state_changing_call(
    tmp_path,
):
    steps = [
        {
            "name": "a",
            "tool": "write_problem_statement",
            "args": {"question": "q"},
            "save": {"problem": "problem"},
        },
        {"name": "b", "tool": "ask_professor", "args": {"text": "about ${problem}"}},
        {
            "name": "c",
            "tool": "lab_state",
            "args": {"problem": "${problem}"},
            "poll_s": 5,
            "expect": {"ready": True},
        },
    ]
    ctx, log = fake_context(tmp_path, {**QUIET, "write_problem_statement": {"ok": True, "problem": "P-007"}, "ask_professor": {"ok": True}, "lab_state": {"ok": True, "ready": False}})  # fmt: skip
    with pytest.raises(Killed):
        agent.main(ctx, steps)  # killed while it waits in step c
    ctx, log2 = fake_context(
        tmp_path, {**QUIET, "lab_state": {"ok": True, "ready": True}}
    )  # a fresh program in the same home
    with pytest.raises(Killed):
        agent.main(ctx, steps)  # finishes c, parks, is killed again
    calls = [name for name, _ in log + log2 if not name.startswith("hook:")]
    assert (
        calls.count("write_problem_statement") == 1
        and calls.count("ask_professor") == 1
    )  # not repeated
    assert [body for name, body in log2 if name == "lab_state"] == [
        {"problem": "P-007"}
    ]  # the saved variable came back
    assert ("hook:session_start", None) in log2 and (
        "hook:session_start",
        None,
    ) not in log  # a restart takes the catch-up
    done = [
        json.loads(line)
        for line in (tmp_path / "home" / "steps.jsonl").read_text().splitlines()
    ]
    assert [e["step"] for e in done if e["state"] == "done"] == [
        "a",
        "b",
        "resume",
        "c",
    ]


def test_a_call_refused_for_unacknowledged_summaries_acknowledges_each_named_one_and_is_made_once_more(
    tmp_path,
):
    """The summaries owed depend on the refused call's own tags, so no scenario can list them (D-172): the program answers them itself."""
    refusal = {"ok": False, "code": "gate_summary_ack", "reason": "the completion summaries RP-009, RP-020 match your tags and you have not acknowledged them"}  # fmt: skip
    answers = iter([refusal, {"ok": True, "intent": "IN-0001"}])
    ctx, log = fake_context(tmp_path, {**QUIET, "post_intent": lambda: next(answers), "acknowledge_summary": {"ok": True}})  # fmt: skip
    with pytest.raises(Killed):
        agent.main(ctx, [{"name": "w", "tool": "post_intent", "args": {"problem": "P-001"}}])  # parks after the step  # fmt: skip
    calls = [(name, body) for name, body in log if not name.startswith("hook:") and name != "messages"]  # fmt: skip
    assert calls == [
        ("post_intent", {"problem": "P-001"}),
        ("acknowledge_summary", {"report": "RP-009", "value": "no_effect"}),
        ("acknowledge_summary", {"report": "RP-020", "value": "no_effect"}),
        ("post_intent", {"problem": "P-001"}),
    ]
    assert not (tmp_path / "home" / "FAILED").exists()


def test_a_key_finding_owed_is_answered_no_effect_and_the_call_made_again(tmp_path):
    refusal = {"ok": False, "code": "gate_key_finding", "reason": "F-0004, F-0005 are key findings that ask for your response: call respond_key_finding (use, test, stop, no_effect or disagree), or ask its author with ask_finding_author, then try again"}  # fmt: skip
    answers = iter([refusal, {"ok": True, "trial": "T-000001"}])
    ctx, log = fake_context(tmp_path, {**QUIET, "submit_trial": lambda: next(answers), "respond_key_finding": {"ok": True}})  # fmt: skip
    with pytest.raises(Killed):
        agent.main(
            ctx, [{"name": "s", "tool": "submit_trial", "args": {"approach": "A-001"}}]
        )
    calls = [(name, body) for name, body in log if not name.startswith("hook:") and name != "messages"]  # fmt: skip
    assert [name for name, _ in calls] == ["submit_trial", "respond_key_finding", "respond_key_finding", "submit_trial"]  # fmt: skip
    assert [body["finding"] for _, body in calls[1:3]] == ["F-0004", "F-0005"] and calls[1][1]["response"] == "no_effect"  # fmt: skip
    assert not (tmp_path / "home" / "FAILED").exists()


def test_a_preflight_answer_gets_the_missing_ids_as_unrelated_and_loses_the_ones_not_asked(
    tmp_path,
):
    """The matches of a pre-flight come from the live notebook (D-177): the scenario's own answers stay, the rest is filled in."""
    replies = iter([
        {"ok": False, "code": "invalid", "reason": "answer every match and no other: missing ['A-003', 'RP-050'], not asked ['A-999']"},
        {"ok": False, "code": "invalid", "reason": "answer every other problem and no other: missing ['P-002'], not asked none"},
        {"ok": True},
    ])  # fmt: skip
    ctx, log = fake_context(
        tmp_path, {**QUIET, "answer_preflight": lambda: next(replies)}
    )
    mine = {"answer": "use", "reason": "mine"}
    step = {"name": "a", "tool": "answer_preflight", "owed": True, "args": {"intent": "IN-0001", "answers": {"A-999": mine, "A-004": mine}, "other_problems": {}}}  # fmt: skip
    with pytest.raises(Killed):
        agent.main(ctx, [step])
    sent = [body for name, body in log if name == "answer_preflight"]
    assert len(sent) == 3 and not (tmp_path / "home" / "FAILED").exists()
    assert (
        set(sent[-1]["answers"]) == {"A-003", "A-004", "RP-050"}
        and sent[-1]["answers"]["A-004"] == mine
    )  # the scenario's answer is kept
    assert sent[-1]["answers"]["RP-050"]["answer"] == "unrelated" and set(
        sent[-1]["other_problems"]
    ) == {"P-002"}
    assert step["args"]["answers"] == {
        "A-999": mine,
        "A-004": mine,
    }  # the scenario itself is not changed


def test_a_preflight_step_not_marked_owed_fails_on_a_wrong_preflight_as_before(
    tmp_path,
):
    """A public scenario still checks the lab's pre-flight (D-177 review): nothing is filled in without ``owed``."""
    refusal = {"ok": False, "code": "invalid", "reason": "answer every match and no other: missing ['A-003'], not asked none"}  # fmt: skip
    ctx, log = fake_context(tmp_path, {**QUIET, "answer_preflight": refusal})
    with pytest.raises(SystemExit):
        agent.main(ctx, [{"name": "a", "tool": "answer_preflight", "args": {"intent": "IN-0001", "answers": {}}}])  # fmt: skip
    assert [name for name, _ in log].count("answer_preflight") == 1


def test_the_private_role_file_marks_only_its_preflight_answers_owed(tmp_path):
    folder = tmp_path / "planter"
    folder.mkdir(mode=0o700)
    steps = [{"name": "i", "tool": "post_intent", "args": {}}, {"name": "a", "tool": "answer_preflight", "args": {}}]  # fmt: skip
    (folder / "p.json").write_text(json.dumps({"agent": "student3-g1", "role": "student", "steps": steps}))  # fmt: skip
    out = tmp_path / "role.md"
    build_roles.build_private_role_file(folder, out, "student3", agent="student3-g2")
    line = next(x for x in out.read_text().splitlines() if x.startswith("SCENARIO = json.loads("))  # fmt: skip
    built = json.loads(ast.literal_eval(line[len("SCENARIO = json.loads(") : -1]))
    assert built == {"student3-g2": [steps[0], {**steps[1], "owed": True}]}


def test_a_refused_acknowledgement_fails_the_step_naming_it(tmp_path):
    refusal = {"ok": False, "code": "gate_summary_ack", "reason": "the completion summaries RP-009 match your tags"}  # fmt: skip
    ctx, log = fake_context(tmp_path, {**QUIET, "post_intent": refusal, "acknowledge_summary": {"ok": False, "code": "invalid", "reason": "no"}})  # fmt: skip
    with pytest.raises(SystemExit):
        agent.main(
            ctx, [{"name": "w", "tool": "post_intent", "args": {"problem": "P-001"}}]
        )
    assert (
        "acknowledge_summary RP-009 was refused"
        in (tmp_path / "home" / "FAILED").read_text()
    )
    assert [name for name, _ in log].count("post_intent") == 1


def test_a_state_changing_step_that_began_and_did_not_finish_is_not_repeated_and_the_agent_fails_naming_it(
    tmp_path,
):
    steps = [
        {"name": "a", "tool": "ask_professor", "args": {"text": "x"}},
        {"name": "b", "tool": "submit_report", "args": {}},
    ]
    ctx, _ = fake_context(
        tmp_path, {**QUIET, "ask_professor": {"ok": True}, "submit_report": Killed()}
    )
    with pytest.raises(Killed):
        agent.main(ctx, steps)  # killed during the call that may have been done
    ctx, log2 = fake_context(tmp_path, {**QUIET, "submit_report": {"ok": True}})
    with pytest.raises(SystemExit):
        agent.main(ctx, steps)
    assert (
        "submit_report" not in [name for name, _ in log2]
        and "FAILED postdoc step b: an earlier run began this step"
        in (tmp_path / "home" / "FAILED").read_text()
    )
    ctx, log3 = fake_context(
        tmp_path, {}
    )  # a third start only sleeps: no call, no second exit
    with pytest.raises(Killed):
        agent.main(ctx, steps)
    assert log3 == []


REFUSED = {
    "ok": False,
    "code": "review_pending",
}  # not the expected code: the step polls on
POLL = [
    {
        "name": "p",
        "tool": "open_pull_request",
        "args": {},
        "poll_s": 5,
        "expect": {"ok": False, "code": "review_failed"},
    }
]


def test_a_polling_step_that_expects_a_refusal_is_repeated_after_a_restart_when_every_call_so_far_was_refused(
    tmp_path,
):
    """D-209: killed while sleeping between two refused calls, nothing can have changed: the restart polls on, and the step ends when the review fails."""
    ctx, _ = fake_context(tmp_path, {**QUIET, "open_pull_request": REFUSED})
    with pytest.raises(Killed):
        agent.main(ctx, POLL)  # refused, then killed in the sleep
    ctx, log2 = fake_context(tmp_path, {**QUIET, "open_pull_request": {"ok": False, "code": "review_failed"}}, kill_on_sleep=False)  # fmt: skip
    ctx.sleep = lambda _s: (_ for _ in ()).throw(Killed)  # parked: killed
    with pytest.raises(Killed):
        agent.main(ctx, POLL)
    assert not (tmp_path / "home" / "FAILED").exists()
    assert [n for n, _ in log2].count("open_pull_request") == 1
    states = [json.loads(line) for line in (tmp_path / "home" / "steps.jsonl").read_text().splitlines()]  # fmt: skip
    assert [e["state"] for e in states if e["step"] == "p"][-1] == "done"


def test_a_polling_step_that_expects_a_refusal_fails_after_a_restart_if_it_was_killed_inside_a_call(
    tmp_path,
):
    """D-209: the call in flight may have been accepted (a pull request opened), so a later "already open" refusal must not pass."""
    ctx, _ = fake_context(tmp_path, {**QUIET, "open_pull_request": Killed()})
    with pytest.raises(Killed):
        agent.main(ctx, POLL)
    ctx, log2 = fake_context(tmp_path, {**QUIET, "open_pull_request": REFUSED})
    with pytest.raises(SystemExit):
        agent.main(ctx, POLL)
    assert "open_pull_request" not in [n for n, _ in log2]
    assert (
        "an earlier run began this step" in (tmp_path / "home" / "FAILED").read_text()
    )


def test_a_polling_step_that_expects_a_refusal_fails_at_once_when_the_lab_accepts_instead_of_polling_on(
    tmp_path,
):
    ctx, log = fake_context(tmp_path, {**QUIET, "open_pull_request": {"ok": True}})
    with pytest.raises(SystemExit):
        agent.main(ctx, POLL)
    assert (
        "accepted a call" in (tmp_path / "home" / "FAILED").read_text()
        and [n for n, _ in log].count("open_pull_request") == 1
    )


def test_a_polling_refusal_step_survives_a_serve_restart_that_refuses_the_connection(
    tmp_path,
):
    """A deploy stops serve (and its proxy) while the agents keep running in tmux (docs/design/sessions.qmd 5): a poll that hits the
    closed port never reached the lab, so it must not end the scenario."""
    calls = iter(
        [
            ConnectionRefusedError(111, "Connection refused"),
            REFUSED,
            {"ok": False, "code": "review_failed"},
        ]
    )

    def answer():
        a = next(calls)
        if isinstance(a, BaseException):
            raise a
        return a

    ctx, _ = fake_context(
        tmp_path, {**QUIET, "open_pull_request": answer}, kill_on_sleep=False
    )
    with pytest.raises(Killed):  # parked at the end

        def stop_parking(seconds, _sleep=ctx.sleep):
            if (tmp_path / "home" / agent.STEPS).read_text().count('"done"') >= 1:
                raise Killed

        ctx.sleep = stop_parking
        agent.main(ctx, POLL)
    assert not (tmp_path / "home" / agent.FAILED).exists()


def test_a_refusal_step_restart_after_refused_then_resume_line_still_repeats(tmp_path):
    """The journal of a restart puts a ``resume`` line after ``refused``: the step's own last state must still be ``refused``."""
    ctx, _ = fake_context(tmp_path, {**QUIET, "open_pull_request": REFUSED})
    with pytest.raises(Killed):
        agent.main(ctx, POLL)
    for _ in range(3):
        ctx, _ = fake_context(tmp_path, {**QUIET, "open_pull_request": REFUSED})
        with pytest.raises(Killed):
            agent.main(ctx, POLL)
    assert not (tmp_path / "home" / agent.FAILED).exists()


def test_a_polling_refusal_step_does_not_retry_a_timeout_after_the_request_was_sent(
    tmp_path,
):
    """Only a refused or missing connection proves that the request never left."""
    ctx, log = fake_context(
        tmp_path, {**QUIET, "open_pull_request": TimeoutError("timed out")}
    )
    with pytest.raises(SystemExit):
        agent.main(ctx, POLL)
    assert [n for n, _ in log].count("open_pull_request") == 1


def test_a_restarted_polling_refusal_step_keeps_the_deadline_of_its_first_attempt(
    tmp_path,
):
    ctx, _ = fake_context(tmp_path, {**QUIET, "open_pull_request": REFUSED})
    with pytest.raises(Killed):
        agent.main(ctx, POLL)
    ctx, _ = fake_context(tmp_path, {**QUIET, "open_pull_request": REFUSED})
    ctx.now = (
        lambda: 1_800_000_000.0 + 3600
    )  # the default deadline, 1800 s, passed since the first call
    with pytest.raises(SystemExit):
        agent.main(ctx, POLL)
    assert "review_failed" in (tmp_path / "home" / "FAILED").read_text()


def test_a_read_step_that_expects_a_refusal_is_not_journaled_as_begun(tmp_path):
    ctx, _ = fake_context(tmp_path, {**QUIET, "lab_state": {"ok": False}})
    with pytest.raises(Killed):
        agent.main(
            ctx,
            [{"name": "r", "tool": "lab_state", "args": {}, "expect": {"ok": False}}],
        )
    states = [json.loads(line)["state"] for line in (tmp_path / "home" / "steps.jsonl").read_text().splitlines()]  # fmt: skip
    assert "begun" not in states and "refused" not in states


def test_a_successor_runs_its_slots_whole_scenario_from_the_first_step_with_a_journal_of_its_own(
    tmp_path,
):
    """D-190: the scenario of the slot is found for a later generation; its program starts at step one, whatever a predecessor did (it has no journal of it)."""
    steps = [
        {
            "name": "alloc",
            "tool": "lab_state",
            "save": {"problem": "problems.-1.problem"},
        },
        {
            "name": "propose",
            "tool": "write_approach_note",
            "args": {"problem": "${problem}"},
            "save": {"approach": "approach"},
        },
        {"name": "go", "tool": "submit_trial", "args": {"approach": "${approach}"}},
    ]
    scenarios = {"student5-g2": steps, "skeptic": [{"name": "s"}]}
    assert agent.scenario_of(scenarios, "student5-g2") == steps
    assert (
        agent.scenario_of(scenarios, "student5-g3") == steps
    )  # the successor of the slot
    assert agent.scenario_of(scenarios, "skeptic-F-001") == [{"name": "s"}]
    assert agent.scenario_of(scenarios, "student6-g1") == [
        {"name": "quiet", "idle": True}
    ]
    answers = {**QUIET, "lab_state": {"ok": True, "problems": [{"problem": "P-NEW"}]}, "write_approach_note": {"ok": True, "approach": "A-NEW"}, "submit_trial": {"ok": True}}  # fmt: skip
    ctx, log = fake_context(tmp_path, answers)
    with pytest.raises(Killed):
        agent.main(ctx, agent.scenario_of(scenarios, "student5-g3"))
    calls = [(name, body) for name, body in log if not name.startswith("hook:") and name != "messages"]  # fmt: skip
    assert calls == [("lab_state", {}), ("write_approach_note", {"problem": "P-NEW"}), ("submit_trial", {"approach": "A-NEW"})]  # fmt: skip
    assert ("hook:session_start", None) not in log  # a first start, not a restart


def test_the_idle_step_makes_no_call_after_the_stop_hook_and_the_restart_reads_the_nudge_in_the_catch_up(
    tmp_path,
):
    steps = [s for s in SCENARIOS["postdoc"]["steps"] if s["name"].startswith("13b")]
    ctx, log = fake_context(
        tmp_path,
        {**QUIET, "ask_professor": {"ok": True, "question": "Q-1"}},
        hooks={"stop": ""},
    )
    with pytest.raises(Killed):
        agent.main(ctx, steps)
    kinds = [name for name, _ in log]
    assert kinds[kinds.index("hook:stop") :] == [
        "hook:stop"
    ]  # nothing after Stop: an agent that calls is not idle
    ctx, _ = fake_context(
        tmp_path,
        QUIET,
        hooks={"session_start": "News (reason: nudge): question.answered Q-1"},
    )
    with pytest.raises(Killed):
        agent.main(
            ctx, steps
        )  # 13b-nudged passes on the catch-up text, then the program parks
    assert [e["step"] for e in map(json.loads, (tmp_path / "home" / "steps.jsonl").read_text().splitlines()) if e["state"] == "done"][-3:] == ["13b-idle", "resume", "13b-nudged"]  # fmt: skip
    other = tmp_path / "other"
    other.mkdir()
    shutil.copytree(tmp_path / "home", other / "home")
    (other / "home" / "steps.jsonl").write_text("".join(line + "\n" for line in (tmp_path / "home" / "steps.jsonl").read_text().splitlines() if '"13b-nudged"' not in line and '"resume"' not in line))  # fmt: skip
    ctx, _ = fake_context(other, QUIET, hooks={"session_start": "no news"})
    with pytest.raises(SystemExit):  # a restart that brings no nudge fails the step
        agent.main(ctx, steps)
    assert "step 13b-nudged" in (other / "home" / "FAILED").read_text()


def test_the_roles_the_program_does_not_poll_for_messages_are_those_the_proxy_gives_none():
    assert set(agent.NO_MESSAGES) == {role for role, routes in ROLE_SETS.items() if not any(r.startswith("MESSAGES") for r in routes)}  # fmt: skip


@pytest.mark.parametrize("text", [control.WIND_DOWN_TEXT, control.REPLACE_TEXT])
def test_a_waiting_agent_answers_the_labs_wind_down_message_once_with_wound_down(
    tmp_path, text
):
    """The owner's ``stop`` and a student's replacement ask by message (``Control.wind_down``); the program reads it in the ``tick`` of every wait."""
    message = {"messages": [{"id": 7, "text": text.format(minutes=2)}]}
    ctx, log = fake_context(tmp_path, {"messages": message, "wound_down": {"ok": True, "acknowledged": True}}, kill_on_sleep=False)  # fmt: skip
    agent.tick(ctx)
    ctx.sleep(agent.TICK_S + 1)
    agent.tick(ctx)  # the same message again: not answered twice
    assert [name for name, _ in log if name == "wound_down"] == ["wound_down"]
    restarted, log2 = fake_context(tmp_path, {"messages": message, "wound_down": {"ok": True, "acknowledged": False}}, kill_on_sleep=False)  # fmt: skip
    agent.tick(
        restarted
    )  # a program started by the wind-down's nudge answers at its first tick (harmless if the lab no longer asks)
    assert [name for name, _ in log2 if name == "wound_down"] == ["wound_down"]


# ------------------------------------------------------------------------------ the stand-in's console


class ReloadingControl(FakeControl):
    """``FakeControl`` whose ``reload`` leaves the decision the real one leaves (``reload_config``, ``by`` the asker)."""

    def command(self, name, args):
        if name == "reload":
            append_decision(
                self.decisions,
                kind="config_reload",
                by=args["by"],
                target="lab.yaml",
                value="reloaded",
            )
        return super().command(name, args)


@contextlib.contextmanager
def standin_console(lab):
    """Serve the stand-in's console and relay with the real ``serve_console`` in a thread, on Unix sockets; yield the folder."""
    sockets = Path(
        tempfile.mkdtemp(prefix="ar-")
    )  # a Unix socket path is at most 107 bytes
    control, loop = ReloadingControl(lab), asyncio.new_event_loop()
    control.decisions = lab.decisions
    control.sessions.api = getattr(
        lab, "thread_client", control.sessions.api
    )  # the threads a test serves (``serve_threads``)
    task = loop.create_task(
        serve_console(
            lab.flow, control, asyncio.Lock(), lab.private, sockets, standin=True
        )
    )
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    async def stop():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    try:
        deadline = time.time() + 20
        while not all(
            (sockets / "standin" / name).is_socket()
            for name in ("console.sock", "postdoc.sock")
        ):
            assert time.time() < deadline and not task.done(), (
                "the console did not start"
            )
            time.sleep(0.05)
        yield sockets / "standin"
    finally:
        asyncio.run_coroutine_threadsafe(stop(), loop).result(
            30
        )  # the servers close their sockets
        loop.call_soon_threadsafe(loop.stop)
        thread.join(30)
        loop.close()
        shutil.rmtree(sockets, ignore_errors=True)


def standin_context(tmp_path, lab, folder, inbox):
    """The stand-in's ``Context`` (no lab transport) with a fake clock and no waiting."""
    home = tmp_path / "standin_home"
    home.mkdir(exist_ok=True)
    return agent.Context(agent="standin", roots={"notebook": lab.notebook, "inbox": inbox}, standin_dir=folder, password=PASSWORD, work=home, folder=home / ".rehearsal", sleep=lambda s: None, now=time.time)  # fmt: skip


def test_the_standins_whole_scenario_runs_against_the_real_console_and_relay_over_unix_sockets(
    tmp_path, fake_tmux
):
    rig = settings_rig(
        tmp_path
    )  # the stand-in's rig of tests/test_console.py: a lab.yaml in a git repository
    lab, postdoc, inbox = rig.lab, PROXY_AGENTS["postdoc"], tmp_path / "inbox"
    # What the earlier steps of the rehearsal leave for the stand-in: an approval, two screen reports and a close report
    # that the postdoc accepted, a question, a digest, and the inbox files the pinger writes for them.
    lab.call(
        postdoc,
        "allocate_budget",
        problem="P-001",
        student="student1-g1",
        node_hours=9,
        trials=40,
    )
    for number, stage in ((1, "screen"), (2, "screen"), (3, "close")):
        lab.write_report(
            f"RP-00{number}", stage=stage, originator=f"student{1 + number % 2}-g1"
        )
        report, body = find_record(lab.notebook, Report, f"RP-00{number}")
        append_decision(lab.decisions, kind="mark", by="postdoc", target=report.id, value="accepted_by_postdoc", verdict="good", record_sha256=record_sha256(report, body))  # fmt: skip
    question = lab.call(postdoc, "ask_professor", text="May the students go on?")[
        "question"
    ]
    # The answer reads the question's thread to see that no follow-up is newer than the page showed (D-284); an unreadable thread would keep it open.
    serve_threads(lab, {int(find_record(lab.notebook, Question, question)[0].thread_id): {"title": "question", "members": ["api-postdoc"], "messages": [{"id": 1, "from_agent": "api-postdoc", "text": "May the students go on?", "created_at": "t1"}]}})  # fmt: skip
    write_record(lab.notebook, Digest(id="D-2026-12-14", originator="lab_manager", created_at="2026-12-14T10:00:00Z", period={"start": "2026-12-14T10:00:00Z", "end": "2026-12-14T10:00:00Z"}, facts={}), "Digest body.\n")  # fmt: skip
    inbox.mkdir()
    for seq, (name, count) in enumerate(
        (
            ("approval.needed", 1),
            ("report.accepted_by_postdoc", 3),
            ("question.for_professor", 1),
            ("digest.ready", 1),
        )
    ):
        (inbox / f"{seq:010d}-{name}.json").write_text(
            json.dumps({"seq": seq, "event": name, "count": count}) + "\n"
        )
    slept = []

    def sleep(
        seconds,
    ):  # only the answer's delay is a wait here; the parked program's sleep ends the run
        slept.append(seconds)
        if seconds == agent.TICK_S:
            raise Killed

    with standin_console(lab) as folder:
        ctx = standin_context(tmp_path, lab, folder, inbox)
        ctx.sleep = sleep
        with pytest.raises(Killed):
            agent.main(ctx, SCENARIOS["standin"]["steps"])
    assert slept == [
        60,
        agent.TICK_S,
    ]  # the 60 s before the answer, then parked: every wait found what it waited for
    raw = yaml.safe_load((lab.private / "lab.yaml").read_text())
    assert (raw["acceptance"]["delta"], raw["acceptance"]["seeds"], raw["ranking"]["keys"]) == (0.3, 2, ["full_rounded", "working_mean"])  # fmt: skip
    decisions = [d for d in read_decisions(lab.decisions.path) if d.by == "stand_in"]
    assert sorted((d.kind, d.target, d.value) for d in decisions) == sorted([
        ("config_reload", "lab.yaml", "reloaded"), ("approval", "AR-0001", "approve"), ("mark", "RP-001", "approved_by_professor"),
        ("mark", "RP-002", "approved_by_professor"), ("mark", "RP-003", "approved_by_professor"), ("digest_read", "D-2026-12-14", None),
    ])  # fmt: skip
    assert find_record(lab.notebook, Question, question)[0].status == "answered"
    sent = [call for call in fake_tmux.calls() if "send-keys" in call and "-l" in call]
    assert (
        len(sent) == 1 and "one-dimensional Poisson" in sent[0][-1]
    )  # the problem statement was relayed once: P-001 existed
    assert (tmp_path / "standin_home" / "experience_reports" / "rehearsal.md").exists()


# ------------------------------------------------------------------------------ the whole chain, in process


class Actor(threading.Thread):
    """One scripted agent in a thread; it runs only while the coordinator has handed it the baton, and ``sleep`` hands it back."""

    def __init__(self, name, ctx, steps, clock):
        super().__init__(daemon=True)
        self.name, self.ctx, self.steps, self.clock = name, ctx, steps, clock
        self.wake, self.end, self.resume, self.paused = (
            0.0,
            None,
            threading.Semaphore(0),
            threading.Semaphore(0),
        )
        self.killed = False
        ctx.sleep = self.sleep
        ctx.now = lambda: clock[0]

    def sleep(self, seconds):
        self.wake = self.clock[0] + seconds
        self.paused.release()
        self.resume.acquire()
        if self.killed:
            raise Killed

    def run(self):
        self.resume.acquire()
        try:
            agent.main(self.ctx, self.steps)
        except Killed:
            pass
        except BaseException as error:
            self.end = str(error) if isinstance(error, SystemExit) else repr(error)
        self.paused.release()

    def turn(self):
        self.resume.release()
        self.paused.acquire()


class Chain:
    """The four scripted agents, the lab behind the real tool handler, a fake Slurm and the stand-in's console, run in turns.

    One round is 30 simulated seconds: the lab moves (``sub.step``, ``flow.step``, ``tools.step``), the fake Slurm plays
    every job, the pinger writes the stand-in's inbox, and each agent whose wake time has come takes one turn.
    """

    OUTCOME: ClassVar[dict] = {
        ("student2-g1", 2): "TIMEOUT",
        ("student2-g1", 3): "CANCELLED by 0",
    }  # the S3 and S7 batches of the scenario

    def __init__(self, tmp_path, monkeypatch, fake_tmux):
        monkeypatch.setattr(rread, "CHILD", [sys.executable, "-I", str(Path(__file__).parent / "fakes" / "crafted_child.py"), str(rread.ROOT)])  # fmt: skip
        self.tmp, self.tmux, self.clock, self.relayed, self.numbers = (
            tmp_path,
            fake_tmux,
            [1_800_000_000.0],
            0,
            {},
        )
        self.lab = lab = self.make_lab(tmp_path)
        inbox = tmp_path / "inbox"
        owner, professor = (
            Channels(normal=[], urgent=[]),
            Channels(normal=["inbox"], urgent=["inbox"]),
        )
        self.pinger = Pinger(PingConfig(slack=False, audiences={"professor": professor, "owner": owner}), "test-lab", lab.events, standin=True, inbox=inbox, clock=lambda: self.clock[0], agent_command=["x"])  # fmt: skip
        hook_loader = importlib.machinery.SourceFileLoader(
            "lab_hook", str(Path(__file__).parent.parent / "hooks" / "lab_hook")
        )
        self.hooks = importlib.util.module_from_spec(
            importlib.util.spec_from_loader("lab_hook", hook_loader)
        )
        hook_loader.exec_module(self.hooks)
        self.hooks.signal = SimpleNamespace(
            signal=lambda *a: None, setitimer=lambda *a: None, SIGALRM=0, ITIMER_REAL=0
        )  # no alarm off the main thread
        self.inbox, self.actors, self.standin_dir, self.idle_since, self.nudged = (
            inbox,
            {},
            None,
            None,
            False,
        )

    def make_lab(self, tmp_path):
        """The lab of the chain (a subclass builds another): empty, with its case set, a one-file project and the stand-in's console files."""
        step = {
            **SUBMISSION_LAB["templates"]["poisson"],
            "max_steps": 40000,
            "seconds_per_step": 0.0035,
        }
        budget = {
            **SUBMISSION_LAB["budget"],
            "problem": {**SUBMISSION_LAB["budget"]["problem"], "full_evals": 10},
        }
        lab = make_phase1(tmp_path / "lab", site_changes=ROOMY, lab_changes={"templates": {"poisson_pinn": step}, "budget": budget, "acceptance": {**SUBMISSION_LAB["acceptance"], "seeds": 2}})  # fmt: skip
        shutil.rmtree(
            lab.notebook / "problems" / "P-001"
        )  # the lab starts empty: the postdoc writes the problem and the students their approaches
        lab.decisions.path.write_text("")
        write_case_set(
            lab, {"c1": {"problem.case": "c1"}, "c2": {"problem.case": "c2"}}
        )
        init_project(
            lab,
            {
                "poisson1d/train.py": "print('train')\n",
                "evaluate.py": "print('evaluate')\n",
            },
        )
        (lab.private / "lab.yaml").write_text(yaml.safe_dump({**SUBMISSION_LAB, "ranking": {"keys": ["full_rounded"]}, "evaluation": {"overfit_gap": None}}))  # fmt: skip
        for args in (["init", "-q", "-b", "main"], ["add", "lab.yaml"], ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "-m", "base"]):  # fmt: skip
            subprocess.run(["git", "-C", lab.private, *args], check=True)
        Rig(
            tmp_path / "rig", "stand_in", lab=lab
        )  # writes the console's key and password hashes
        return lab

    def workdir(self, who):
        """The folder the agent works in (a subclass has the clones of the lab's own ``Sessions``)."""
        return self.tmp / who / "work"

    def request_for(self, who):
        proxy = {"postdoc": PROXY_AGENTS["postdoc"]}.get(who) or make_agent(who)

        def request(method, path, body=None):
            if path.startswith("/api/v1/messages"):
                return {
                    "messages": []
                }  # the wind-down request comes through the_lab.api, which is not here
            status, answer = self.lab.route(proxy, method, path, body)
            if status != 200:
                raise RuntimeError(f"the lab answered {status}")
            return answer

        return request

    def run_hook(self, request, name, event):
        """Run the real hook script (``hooks/lab_hook``) in process with this agent's transport; return what it prints."""
        self.hooks.call = request
        out = io.StringIO()
        with (
            mock.patch("sys.stdin", io.StringIO(json.dumps(event))),
            contextlib.redirect_stdout(out),
        ):
            self.hooks.main(name)
        return out.getvalue()

    def add(self, who, steps, role):
        """Start agent ``who`` (a student gets a clone of a one-file project) with ``steps``; it waits for its first turn."""
        home = self.tmp / who
        work = self.workdir(who)
        (work / "poisson1d").mkdir(parents=True, exist_ok=True)
        if role == "student" and not (work / ".git").exists():
            (work / "poisson1d" / "train.py").write_text("print('train')\n")
            for args in (
                ["init", "-q", "-b", "main"],
                ["add", "-A"],
                [
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t.invalid",
                    "commit",
                    "-q",
                    "-m",
                    "base",
                ],
            ):
                subprocess.run(["git", "-C", work, *args], check=True)
        request = self.request_for(who)

        def hook(name, event):
            # The catch-up text of a restart is built by ``Sessions`` (not in this lab): here it is the news with the nudge's reason.
            if name == "session_start":
                return "(reason: nudge) " + self.run_hook(request, "post_tool", event)
            return self.run_hook(request, name, event)

        ctx = agent.Context(agent=who, request=None if who == "standin" else request, hook=hook, roots={"notebook": self.lab.notebook, "inbox": self.inbox}, standin_dir=self.standin_dir, password=PASSWORD, work=work, folder=home / ".rehearsal")  # fmt: skip
        self.actors[who] = Actor(who, ctx, steps, self.clock)
        self.actors[who].start()

    def slurm(self):
        """Play Slurm for every batch whose jobs wait: it runs, then ends as the scenario needs (the S3 and S7 batches of ``student2-g1`` fail)."""
        sub = self.lab.sub
        for batch, trials in sub.batches().items():
            experiment = sub.experiment.get(batch)
            waiting = [t for t in trials if sub.state(t) in ("approved", "queued")]
            if not waiting or experiment is None or experiment["ended"]:
                continue
            student, label, hidden = (
                sub.runs[trials[0]].student,
                experiment["label"],
                trials[0].startswith("H-"),
            )
            api = self.lab.hidden_api if hidden else self.lab.api
            if not hidden and batch not in self.numbers:
                self.numbers[batch] = 1 + sum(
                    1
                    for b in self.numbers
                    if sub.runs[sub.batches()[b][0]].student == student
                )
            number = self.numbers.get(batch)
            outcome = self.OUTCOME.get((student, number), "ok") if not hidden else "ok"
            api.set(
                label, "running", slurm_job_id=f"7{batch[1:]}", slurm_state="RUNNING"
            )
            sub.step()
            if outcome != "ok":
                api.set(label, "failed", slurm_state=outcome)
                continue
            for t in waiting:
                write_file(self.lab, t, "started")
                write_file(self.lab, t, "exit", exit_code=0)
                run = sub.runs[t]
                challenger = (
                    run.commit == "e" * 40
                )  # the commit the fake fetch gives every branch
                (self.lab.root / "trials" / t / "fake_score.json").write_text(json.dumps({"status": "ok", "cases": {c: {"rel_l2": (0.05 if challenger else 0.5) * (1 + 0.01 * run.seed)} for c in ("c1", "c2")}}))  # fmt: skip
            end_job(self.lab, label) if not hidden else api.set(label, "completed", slurm_job_id=f"7{batch[1:]}", slurm_state="COMPLETED", slurm_elapsed_s=60, slurm_nodes=1)  # fmt: skip

    def play(self):
        """The lab's own moves and everything outside the agents for one round."""
        lab = self.lab
        for _ in range(3):
            lab.sub.step()
            lab.flow.step()
            lab.tools.step()
            self.slurm()
        self.pinger.step()
        calls = [c for c in self.tmux.calls() if "send-keys" in c and "-l" in c]
        for call in calls[
            self.relayed :
        ]:  # what the stand-in typed through the relay reaches the postdoc's terminal
            self.actors["postdoc"].ctx.stdin.put(call[-1])
        self.relayed = len(calls)

    def restart(self, who, steps, role):
        """End the container of ``who`` and start a fresh program in the same home (what a nudge does)."""
        old = self.actors[who]
        old.killed = True
        old.resume.release()
        old.paused.acquire()
        self.add(who, steps, role)

    def lab_moves_on(self, scenario):
        """What ``Control`` does around the agents: nudge an idle postdoc that has news; replace a student who wrote the handoff."""
        idle = "13b-idle" in journal_of(self, "postdoc")
        self.idle_since = (
            self.idle_since
            if self.idle_since is not None or not idle
            else self.clock[0]
        )
        answered = [
            e
            for e in read_jsonl(self.lab.events.path)
            if e["event"] == "question.answered"
        ]
        if (
            self.idle_since is not None
            and answered
            and self.clock[0] - self.idle_since >= 300
            and not self.nudged
        ):  # sessions.IDLE_SECONDS
            self.nudged = True
            self.restart("postdoc", scenario["postdoc"], "postdoc")
        if any(d.kind == "acceptance" for d in read_decisions(self.lab.decisions.path)):
            folder = (
                self.tmp / "student2-g1" / agent.FOLDER
            )  # the driver's `site` stage opens student2's gate, after the recovery cases
            folder.mkdir(exist_ok=True)
            (folder / agent.GO).write_text("go\n")
        if (
            "17b-handoff" in journal_of(self, "student2-g1")
            and "student2-g2" not in self.actors
        ):
            self.add("student2-g2", scenario["student2-g2"], "student")

    def run(self, until, scenario, rounds=600):
        """Take rounds until ``until()`` or an agent ends; return the number of rounds."""
        for number in range(rounds):
            self.clock[0] += 30
            if (
                number % 10 == 0
            ):  # a chain is one test of minutes: reaped only after it, its fakes' orphans (a ``git-upload-pack`` a second) stood as zombies by the dozen and more on a shared login node (29 Dec 2026)
                reap_orphan_zombies()
            self.play()
            self.lab_moves_on(scenario)
            for actor in list(self.actors.values()):
                if (
                    actor.is_alive()
                    and actor.end is None
                    and actor.wake <= self.clock[0]
                    and not actor.killed
                ):
                    actor.turn()
            if until() or any(a.end for a in self.actors.values()):
                return number
        raise AssertionError(
            f"not finished after {rounds} rounds: { ({w: list(journal_of(self, w))[-1:] for w in self.actors}) }"
        )

    def stop(self):
        for actor in self.actors.values():
            actor.killed = True
            if actor.is_alive():
                actor.resume.release()
                actor.join(30)


def journal_of(chain, who):
    """The steps ``who`` finished, with what each saved, from its ``steps.jsonl``."""
    path = chain.tmp / who / ".rehearsal" / "steps.jsonl"
    return {e["step"]: e.get("saved", {}) for e in map(json.loads, path.read_text().splitlines()) if e["state"] == "done"} if path.exists() else {}  # fmt: skip


def test_the_chain_runs_in_order_through_the_real_tools_to_a_close_report_a_handoff_and_a_successor(
    tmp_path, monkeypatch, fake_tmux
):
    chain = Chain(tmp_path, monkeypatch, fake_tmux)
    swap = lambda steps, old, new: json.loads(json.dumps(steps).replace(old, new))  # noqa: E731 - the test lab's site is not Perlmutter
    scenario = {
        who: swap(s["steps"], '"perlmutter"', '"test"') for who, s in SCENARIOS.items()
    }
    with standin_console(chain.lab) as folder:
        chain.standin_dir = folder
        for who, role in (
            ("standin", "standin"),
            ("postdoc", "postdoc"),
            ("student1-g1", "student"),
            ("student2-g1", "student"),
        ):
            chain.add(who, scenario[who], role)
        try:
            chain.run(lambda: "17b-state" in journal_of(chain, "student2-g2"), scenario)
        finally:
            chain.stop()
    ended = {who: actor.end for who, actor in chain.actors.items() if actor.end}
    assert not ended, ended
    postdoc, student1, student2, successor = (journal_of(chain, who) for who in ("postdoc", "student1-g1", "student2-g1", "student2-g2"))  # fmt: skip
    assert (
        len(postdoc["08-wait-approaches"]["proposed"]) == 2
        and student1["15-verdict"]["verdict"] == "accepted"
    )
    assert {"resume", "13b-nudged", "17b-verdict"} <= set(
        postdoc
    )  # the nudge brought the postdoc back, and it went on to the close report
    assert student2["17-s3-wait"]["s3_failures"] == ["walltime"] * 4 and student2["17-s7-wait"]["s7_failures"] == ["job_lost"] * 4  # fmt: skip
    assert (
        "17-s7-wait-again" not in student2
        and student2["17b-handoff"] == {}
        and "17b-read-note" in successor
    )
    decisions = read_decisions(chain.lab.decisions.path)
    assert [d.value["verdict"] for d in decisions if d.kind == "acceptance"] == [
        "accepted"
    ]
    marks = [(d.target, d.value, d.by) for d in decisions if d.kind == "mark"]
    assert sorted(m for m in marks if m[2] == "stand_in") == [(r, "approved_by_professor", "stand_in") for r in ("RP-001", "RP-002", "RP-003")]  # fmt: skip
    assert ("RP-003", "accepted_by_postdoc", "postdoc") in marks
