"""``serve``'s wiring of the Phase 1 lab tools (package 14): the tool lists, the steps, the counter and the refusal monitor.

``_lab_tools`` is the one function that joins the tool classes to the proxy's handler, so what the
proxy offers and runs is tested here through it. Security events are checked end to end: a tool's
refusal reaches the monitor under its rule name, and five attacks pause the agent.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest
from autoresearch.durable import read_jsonl
from autoresearch.flow_tools import FlowTools
from autoresearch.git_fetch import FetchRefused
from autoresearch.lab_manager import _lab_tools, _refusal_monitor
from autoresearch.pings import Channels, PingConfig, RefusalMonitor
from autoresearch.proxy import Refusal as ProxyRefusal
from autoresearch.records import Approach, find_record
from autoresearch.submission import Submission
from autoresearch.trial_tools import TrialTools

from helpers import PROXY_AGENTS, SUBMISSION_LAB, make_submission

STUDENT = PROXY_AGENTS["student"]
POSTDOC = PROXY_AGENTS["postdoc"]
STUDENT_TOOLS = {
    "submit_trial", "cancel_trial", "get_trial", "leaderboard", "read_rules", "nominate_candidate", "lab_state",
    "wound_down", "write_approach_note", "amend_approach", "write_handoff", "request_postdoc", "reply_request", "submit_report",
    "post_checkpoint", "post_idea_note",
}  # fmt: skip
POSTDOC_TOOLS = {
    "get_trial", "leaderboard", "read_rules", "lab_state", "wound_down", "agree_approach", "reply_request", "record_verdict", "ask_professor",
    "raise_alert", "clear_alert", "allocate_budget", "extend_pool", "finish_problem", "write_problem_statement", "write_digest_commentary",
    "post_idea_note", "set_idea_note_status",
}  # fmt: skip
OTHERS = {"get_trial", "leaderboard", "read_rules", "lab_state", "wound_down"}
APPROACH = {
    "problem": "P-001", "claim": "c", "first_decisive_test": "t", "kill_criterion": "k", "budget_request": {"node_hours_milli": 500, "trials": 4},
    "method_family": "m", "component_changed": "c", "data_used": "none", "builds_on": [], "template": "poisson", "trial_steps": 100, "body": "b",
}  # fmt: skip


class Sessions:
    """What ``_lab_tools`` asks of ``Sessions``: ids (an agent's and the lab manager's), the catch-up text, the event cursor, and the idle and wind-down marks."""

    def __init__(self):
        self.cursor, self.idle_since, self.winding_down, self.tools_listed = (
            {},
            {},
            {},
            set(),
        )

    def catch_up_text(self, agent_id):
        return f"hello {agent_id}"

    def read_record(self, agent_id):
        return SimpleNamespace(
            last_event_seq=self.cursor.get(agent_id, 0),
            lab_api_agent_id="api-" + agent_id,
        )

    def advance_events(self, agent_id, seq):
        self.cursor[agent_id] = max(seq, self.cursor.get(agent_id, 0))

    def lab_manager_api_id(self):
        return (
            "api-lab_manager"  # the member of every question thread (``ask_professor``)
        )


def wired(tmp_path, **kwargs):
    """A submission over the fake the_lab.api (which records what the tools post) and the parts ``serve`` builds from it."""
    lab = make_submission(tmp_path)
    lab.posts = lab.api.posts
    lab.sessions = Sessions()
    lab.parts = _lab_tools(lab.sessions, lab.sub, asyncio.Lock(), 1, **kwargs)

    def call(agent, method, path, body=None):
        return asyncio.run(lab.parts.handler(agent, method, path, body))

    lab.call = call
    return lab


@pytest.mark.parametrize(("role", "expected"), [("student", STUDENT_TOOLS), ("postdoc", POSTDOC_TOOLS), ("skeptic", OTHERS), ("reviewer", OTHERS), ("investigator", OTHERS)])  # fmt: skip
def test_each_role_is_offered_exactly_its_phase_one_tools(tmp_path, role, expected):
    lab = wired(tmp_path)
    assert lab.sessions.tools_listed == set()
    status, body = lab.call(PROXY_AGENTS[role], "GET", "/lab/v1/tools")
    assert status == 200 and {t["name"] for t in body["tools"]} == expected
    assert len(body["tools"]) == len(expected)
    assert lab.sessions.tools_listed == {
        PROXY_AGENTS[role].lab_id
    }  # its tool server started (D-112)


def test_every_hook_the_scripts_call_is_served(tmp_path):
    lab = wired(tmp_path)
    for path, method in [
        ("session_start", "GET"),
        ("session_start_compact", "GET"),
        ("post_tool", "GET"),
        ("stop", "GET"),
        ("post_tool/ack", "POST"),
    ]:
        status, body = lab.call(
            STUDENT,
            method,
            f"/lab/v1/hooks/{path}",
            {"delivery_id": 0} if method == "POST" else None,
        )
        assert status == 200 and isinstance(body, dict), path


def test_without_a_submission_only_the_resume_hook_is_served(tmp_path):
    parts = _lab_tools(Sessions(), None, asyncio.Lock(), 1)
    call = lambda method, path: asyncio.run(parts.handler(STUDENT, method, path, None))  # noqa: E731
    assert call("GET", "/lab/v1/hooks/session_start") == (
        200,
        {"text": "hello student1-g1"},
    )
    assert (
        call("GET", "/lab/v1/tools")[1]["tools"] == []
        and call("GET", "/lab/v1/hooks/stop")[0] == 404
    )
    parts.step()
    assert parts.lab_threads() == set()


def test_one_part_that_fails_does_not_stop_the_other_steps_of_the_lab(
    tmp_path, monkeypatch, caplog
):
    ran = []

    def boom(self):
        raise RuntimeError("the submission step is broken")

    monkeypatch.setattr(Submission, "step", boom)
    monkeypatch.setattr(TrialTools, "step", lambda self: ran.append("trials"))
    monkeypatch.setattr(FlowTools, "step", lambda self: ran.append("flow"))
    lab = wired(tmp_path)
    lab.parts.step()
    assert ran == ["trials", "flow"] and "the submission step is broken" in caplog.text


def test_a_resumed_sessions_catch_up_comes_from_the_view(tmp_path):
    lab = wired(tmp_path)
    assert lab.sessions.catch_up_events.__self__.__class__.__name__ == "LabView"


def test_one_step_runs_the_submissions_the_trials_and_the_flow_steps(tmp_path):
    lab = wired(tmp_path, charge=lambda agent: None)
    body = {**APPROACH}
    assert (
        lab.call(STUDENT, "POST", "/lab/v1/tools/write_approach_note", body)[1][
            "approach"
        ]
        == "A-002"
    )
    for _ in range(2):  # the objection window of the flow step ...
        lab.call(POSTDOC, "GET", "/lab/v1/hooks/stop")
    lab.call(
        STUDENT,
        "POST",
        "/lab/v1/tools/submit_trial",
        {"template": "poisson", "seeds": [0], "approach": "A-001"},
    )
    parts_states = {t: lab.sub.state(t) for t in lab.sub.runs}
    lab.parts.step()
    assert (
        find_record(lab.notebook, Approach, "A-002")[0].status
        == "student_choice_stands"
    )  # ... flow
    assert (
        lab.api.experiments and parts_states
    )  # ... and the submission step launched the trial


def test_the_lab_threads_of_the_proxy_are_the_threads_of_the_requests(tmp_path):
    lab = wired(tmp_path)
    assert lab.parts.lab_threads() == set()
    lab.call(STUDENT, "POST", "/lab/v1/tools/write_approach_note", APPROACH)
    lab.call(POSTDOC, "POST", "/lab/v1/tools/ask_professor", {"text": "q"})
    assert lab.parts.lab_threads() == {101, 102}


def test_a_message_a_tool_posts_is_counted_on_the_lent_counter(tmp_path):
    counted = []

    def charge(agent):
        counted.append(agent.lab_id)
        if len(counted) > 1:
            raise ProxyRefusal("rate_limit", "at most 30 message writes per hour")

    lab = wired(tmp_path, charge=charge)
    assert lab.call(STUDENT, "POST", "/lab/v1/tools/write_approach_note", APPROACH)[1][
        "ok"
    ]
    got = lab.call(STUDENT, "POST", "/lab/v1/tools/write_approach_note", APPROACH)[1]
    assert (
        counted == ["student1-g1", "student1-g1"]
        and got["code"] == "rate_limited"
        and len(lab.posts) == 1
    )


def test_a_message_a_tool_posts_goes_through_the_lent_text_rules(tmp_path):
    seen = []

    def rules(agent, body):
        seen.append((agent.lab_id, body["text"]))
        raise ProxyRefusal("message_size", "too long")

    lab = wired(tmp_path, rules=rules)
    got = lab.call(
        STUDENT, "POST", "/lab/v1/tools/write_approach_note", {**APPROACH, "body": "b"}
    )[1]
    assert (
        got["code"] == "too_long"
        and seen
        and seen[0][0] == "student1-g1"
        and lab.posts == []
    )


def test_the_tools_post_with_the_senders_identity_and_the_admin_login_of_the_server_client(
    tmp_path,
):
    lab = wired(tmp_path)
    lab.call(STUDENT, "POST", "/lab/v1/tools/write_approach_note", APPROACH)
    assert [(path, sender) for path, sender, _ in lab.posts] == [
        ("/api/v1/threads", "api-student1-g1")
    ]


# ------------------------------------------------------------------------- the refusal monitor


def pings():
    both = Channels(normal=["slack"], urgent=["slack"])
    return PingConfig(
        slack=True,
        audiences={"professor": both, "owner": both},
        attack_refusals_pause=5,
        policy_refusals_per_hour=20,
    )


def monitored(tmp_path, fetch):
    lab = make_submission(tmp_path, fetch=fetch)
    paused = []
    monitor = RefusalMonitor(pings(), lab.sub.events, paused.append)
    lab.sessions = Sessions()
    lab.parts = _lab_tools(lab.sessions, lab.sub, asyncio.Lock(), 1, on_refusal=monitor)
    submit = {"template": "poisson", "seeds": [0], "approach": "A-001"}
    lab.submit = lambda: asyncio.run(
        lab.parts.handler(STUDENT, "POST", "/lab/v1/tools/submit_trial", submit)
    )[1]
    lab.paused, lab.journal = (
        paused,
        lambda: [
            (e["event"], e["data"].get("rule")) for e in read_jsonl(lab.sub.events.path)
        ],
    )
    return lab


def refuse_fetch(attack):
    def fetch(agent, approach, bundle):
        raise FetchRefused(
            "a tree entry is named .the_lab" if attack else "CLAUDE.md is a fixed path",
            attack=attack,
        )

    return fetch


def test_five_fetch_attack_refusals_of_a_tool_pause_the_agent_and_each_is_a_security_event(
    tmp_path,
):
    lab = monitored(tmp_path, refuse_fetch(True))
    for n in range(1, 6):
        got = lab.submit()
        assert got["code"] == "fetch_refused"  # the agent is told the plain code
        assert lab.paused == ([] if n < 5 else ["student1-g1"])
    assert lab.journal() == [("security.refused", "fetch_attack")] * 5 + [
        ("agent.paused", None)
    ]


def test_policy_fetch_refusals_are_counted_as_policy_and_never_pause(tmp_path):
    lab = monitored(tmp_path, refuse_fetch(False))
    for _ in range(21):
        assert lab.submit()["code"] == "fetch_refused"
    assert lab.paused == [] and lab.journal() == [
        ("agent.policy_refusals", "fetch_refused")
    ]


def test_every_other_refusal_of_the_tools_is_policy(tmp_path):
    lab = monitored(tmp_path, lambda agent, approach, bundle: "e" * 40)
    for _ in range(25):
        asyncio.run(
            lab.parts.handler(
                PROXY_AGENTS["postdoc"],
                "POST",
                "/lab/v1/tools/submit_trial",
                {"template": "poisson", "seeds": [0], "approach": "A-001"},
            )
        )  # a role refusal
    assert (
        lab.paused == []
        and {rule for event, rule in lab.journal() if event == "security.refused"}
        == set()
    )


def test_the_monitor_is_built_from_the_pings_section_and_pauses_only_a_running_session(
    tmp_path,
):
    sessions = SimpleNamespace(
        read_record=lambda a: SimpleNamespace(state=states[a]),
        stop=lambda a, **kw: stopped.append((a, kw)),
    )
    states, stopped = {"student1-g1": "running", "student2-g1": "paused"}, []
    lab = make_submission(tmp_path)
    monitor = _refusal_monitor(pings(), lab.sub.events, sessions)
    assert isinstance(monitor, RefusalMonitor)
    for agent in ("student1-g1", "student2-g1"):
        for _ in range(5):
            monitor(agent, "fetch_attack", "x")
    assert stopped == [("student1-g1", {"reason": "security", "state": "paused"})]


def test_a_lab_without_a_pings_section_warns_that_nothing_counts_refusals(
    tmp_path, caplog
):
    lab = make_submission(tmp_path)
    with caplog.at_level(logging.WARNING):
        assert _refusal_monitor(None, lab.sub.events, None) is None
    assert "no pings section" in caplog.text and "nobody will be pinged" in caplog.text


@pytest.mark.parametrize("standin", [False, True])
def test_the_postdocs_professor_words_read_the_relay_events_only_in_a_stand_in_lab(
    tmp_path, standin
):
    """``serve`` gives the flow tools ``Sessions.professor_typed`` with the events file in a stand-in lab and without it otherwise."""
    lab = make_submission(tmp_path)
    asked = []
    lab.sessions = Sessions()
    lab.sessions.professor_typed = lambda events: (
        asked.append(events) or ["go and try a wider network"]
    )
    parts = _lab_tools(lab.sessions, lab.sub, asyncio.Lock(), 1, standin=standin)
    body = {
        "idea": "a note",
        "prompted_by": [],
        "belongs_to": "outside",
        "professor_words": "try a wider network",
    }
    status, got = asyncio.run(
        parts.handler(POSTDOC, "POST", "/lab/v1/tools/post_idea_note", body)
    )
    assert (
        status == 200
        and got["professor_words"].startswith("accepted")
        and asked == [lab.events.path if standin else None]
    )


@pytest.mark.parametrize("standin", [False, True])
def test_a_student_is_told_the_postdoc_is_in_session_only_in_the_owners_lab(
    tmp_path, standin
):
    """``serve`` gives the view ``Sessions.professor_attached``, and nothing in a stand-in lab (tmux clients there are the owner's, as for ``professor_typed``)."""
    lab = make_submission(
        tmp_path, lab_changes={"lab": {**SUBMISSION_LAB["lab"], "phase": 3}}
    )
    lab.sessions = Sessions()
    lab.sessions.professor_attached = lambda: True
    lab.sessions.folder_over = {}  # all that ``lab_state`` reads of a bare ``Sessions``
    parts = _lab_tools(lab.sessions, lab.sub, asyncio.Lock(), 1, standin=standin)
    status, got = asyncio.run(
        parts.handler(PROXY_AGENTS["student"], "POST", "/lab/v1/tools/lab_state", {})
    )
    assert status == 200 and ("postdoc_in_session" in got) is (not standin)
