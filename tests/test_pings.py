"""Events and pings (interface spec Section 8) with a fake clock, a fake ``sendmail`` program
and a fake Slack endpoint on loopback. Nothing leaves the machine.
"""

import email
import json
import stat
import sys
import threading
from datetime import UTC, datetime
from email import policy
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from autoresearch import pings
from autoresearch.durable import JsonlLog
from autoresearch.pings import (
    EVENTS,
    Channels,
    Event,
    PingConfig,
    Pinger,
    RefusalMonitor,
    emit,
    event_class,
)
from pydantic import ValidationError

T0 = 1_797_000_000  # a fixed start, 2026-12


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Clock:
    def __init__(self):
        self.t = float(T0)

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


FAKE_SENDMAIL = f"""#!{sys.executable}
import json, os, pathlib, sys
d = pathlib.Path(os.environ["FAKE_SENDMAIL_DIR"])
if (d / "fail").exists():
    sys.exit(75)
n = len(list(d.glob("mail-*.json")))
(d / f"mail-{{n}}.json").write_text(json.dumps({{"argv": sys.argv[1:]}}))
(d / f"mail-{{n}}.eml").write_bytes(sys.stdin.buffer.read())
"""


class FakeSlack(HTTPServer):
    """A loopback endpoint that records each posted payload and answers ``reply``."""

    def __init__(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.bodies.append((self.path, json.loads(body)))
                self.send_response(outer.reply[0])
                self.end_headers()
                self.wfile.write(outer.reply[1].encode())

            def log_message(self, *args):
                pass

        super().__init__(("127.0.0.1", 0), Handler)
        self.bodies, self.reply = [], (200, "ok")
        threading.Thread(
            target=self.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/services/T000/B000/XXXX"


class Env:
    """The fakes, a journal, and a way to build pingers on them."""

    def __init__(self, tmp_path, monkeypatch):
        self.clock, self.slack = Clock(), FakeSlack()
        self.mail_dir = tmp_path / "mail"
        self.mail_dir.mkdir()
        self.sendmail = tmp_path / "sendmail"
        self.sendmail.write_text(FAKE_SENDMAIL)
        self.sendmail.chmod(self.sendmail.stat().st_mode | stat.S_IXUSR)
        self.inbox = tmp_path / "standin" / "inbox"
        self.log = JsonlLog(tmp_path / "state" / "events.jsonl")
        monkeypatch.setenv("FAKE_SENDMAIL_DIR", str(self.mail_dir))
        monkeypatch.setenv("NO_PROXY", "*")
        monkeypatch.setenv("no_proxy", "*")
        for var in (
            "HTTP_PROXY",
            "http_proxy",
            "HTTPS_PROXY",
            "https_proxy",
            "ALL_PROXY",
        ):
            monkeypatch.delenv(var, raising=False)

    def config(self, **kw):
        both = Channels(normal=["slack"], urgent=["slack", "email"])
        base = {
            "slack": True,
            "audiences": {"professor": both, "owner": both},
            "batch_minutes": 15,
        }
        return PingConfig(**{**base, **kw})

    def standin_config(self, **kw):
        inbox = Channels(normal=["inbox"], urgent=["inbox"])
        owner = Channels(normal=["slack"], urgent=["slack", "email"])
        return self.config(audiences={"professor": inbox, "owner": owner}, **kw)

    def pinger(self, config=None, **kw):
        args = {
            "slack_webhook": self.slack.url,
            "sendmail": str(self.sendmail),
            "mail_owner": "owner@example.org",
            "inbox": self.inbox,
            "clock": self.clock,
        }
        return Pinger(config or self.config(), "test-lab", self.log, **{**args, **kw})

    def ev(self, name, subject="X-1", summary="something happened", **kw):
        kw.setdefault("at", iso(self.clock()))
        return emit(self.log, name, subject, summary, **kw)

    def texts(self):
        return [body["text"] for _, body in self.slack.bodies]

    def mails(self):
        return [
            email.message_from_bytes(p.read_bytes(), policy=policy.default)
            for p in sorted(self.mail_dir.glob("mail-*.eml"))
        ]

    def inbox_files(self):
        return (
            [json.loads(p.read_text()) for p in sorted(self.inbox.glob("*.json"))]
            if self.inbox.exists()
            else []
        )

    def journal(self, name):
        return [
            json.loads(line)
            for line in self.log.path.read_text().splitlines()
            if f'"{name}"' in line
        ]

    def cursor(self):
        return json.loads(self.log.path.with_name("pings_sent.json").read_text())


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    yield e
    e.slack.shutdown()
    e.slack.server_close()


# ---- the table and the hidden rule -------------------------------------------------------

SPEC_EVENTS = {
    "approval.needed", "question.for_professor", "meeting.professor_requested", "report.accepted_by_postdoc", "alert.raised",
    "alert.cleared", "lab.paused", "agent.paused", "agent.policy_refusals", "security.refused", "security.console_login",
    "lab_manager.takeover", "lab_manager.restarted", "scorer.failed", "lab.io_stalled", "claude_token.expiring",
    "usage.reading_missing", "usage.reading_disputed", "budget.site_ceiling", "budget.lab_checks", "evaluation.cases_exhausted",
    "planted.failed", "planted.passed", "lab.io", "problem.opening_waits", "pings.channel_failed", "key_finding.posted", "key_finding.finalized", "method.disagreement",
    "budget.80_percent", "agent.no_progress", "agent.tool_refused", "agent.idle", "lab.idle", "lab.stalled", "digest.ready", "agent.permission_prompt_restart", "agent.stop_gate_exhausted",
    "pr.opened", "pr.conflict",
    "github.failed", "pr.rejection_lifted", "pr.merged", "pr.closed", "capability.rejected",  # pull requests and their polling (package F, D-143; spec Section 8)
    "main.moved", "main.diverged",  # the lab's ``main`` follows the origin's at the start (D-178)
    "agent.died", "lab.memory_pressure",  # the watchdog's two events (WP9c; spec Section 8 gains them with this package)
    "agent.folder_limit",  # the watchdog: an agent's folders passed the limit, or are under it again (Q-ENV-5 (a), Q-CTRL-8)
    "backup.failed",  # run_backups: the nightly backup failed (spec Section 8 gains it with C1)
    "wandb.failed",  # Submission.upload: the lab's upload to Weights & Biases failed four times in a row (D-072)
    "question.answered", "approval.decided", "relay.sent", "checkpoint.posted", "agent.replaced", "request.opened", "request.replied", "problem.opened", "budget.allocated", "verdict.released", "intent.notice", "citation.flagged", "problem.ready", "what_if.done", "trial.minor",  # the journal-only events (never a ping)
    "checker.limit_reached", "audit.submitted", "review.submitted", "review.voided", "investigation.submitted",  # checker sessions (phase 2, spec Sec. 5.5.1)
    "audit.refused",  # a report's audit cannot start (package D, D-136; spec Sec. 8)
    "audit.start_failed",  # a skeptic could not be made for another reason: news for the owner, once for each target (D-192)
    "key_finding.released", "key_finding.held", "finding.retracted", "finding.asked", "finding.answered",  # key findings (package E, D-138; spec Sec. 8)
    "meeting.opened", "meeting.unsealed", "meeting.critiqued", "meeting.professor_replied", "meeting.closed",  # meetings (phase 3, M1, M2, D-226, D-262): news for the invitees, journal only
    "direction.waiting", "direction.decided",  # a direction change waits for the professor, and is decided (D-224)
    "move.proposed", "move.answered",  # moving a student to another problem (phase 3, R5-29): journal only, news for the student and the postdoc
    "problem.waiting", "waiting.review",  # a problem's waits_on changed, and the postdoc is asked to review an entry (R5-23): journal-only
    "away.on", "away.off",  # away mode (package AW, Phase 3): journal-only
    "priorities.changed",  # the professor ordered the open ideas on Home: journal-only news for the postdoc (phase 3)
}  # fmt: skip


def test_the_event_table_has_exactly_the_events_of_section_8_and_the_watchdogs():
    assert set(EVENTS) == SPEC_EVENTS


@pytest.mark.parametrize(
    ("name", "audience", "urgent", "klass"),
    [
        ("approval.needed", "professor", True, "research"), ("alert.cleared", "professor", False, "research"),
        ("lab.paused", "owner", True, "usage"), ("agent.policy_refusals", "owner", False, "security"),
        ("security.refused", "owner", True, "security"), ("lab_manager.restarted", "owner", True, "operations"),
        ("budget.site_ceiling", "owner", True, "allocation"), ("planted.failed", "owner", True, "hidden"),
        ("budget.lab_checks", "owner", True, "hidden"), ("evaluation.cases_exhausted", "owner", True, "hidden"),
        ("digest.ready", "professor", False, "research"), ("scorer.failed", "owner", True, "operations"),
        ("claude_token.expiring", "owner", True, "usage"), ("agent.paused", "owner", True, "security"),
        ("agent.died", "owner", True, "operations"), ("lab.memory_pressure", "owner", True, "operations"),
        ("agent.folder_limit", "owner", False, "operations"), ("backup.failed", "owner", True, "operations"),
        ("wandb.failed", "owner", False, "operations"), ("agent.tool_refused", "professor", False, "research"),
        ("github.failed", "owner", False, "operations"), ("pr.rejection_lifted", "owner", False, "research"), ("pr.merged", "journal", False, "research"),
        ("capability.rejected", "journal", False, "research"), ("main.moved", "journal", False, "research"), ("main.diverged", "owner", False, "operations"),
        ("audit.start_failed", "owner", True, "operations"),
    ],
)  # fmt: skip
def test_table_rows(name, audience, urgent, klass):
    assert EVENTS[name] == (audience, urgent, klass)


def mk(name="scorer.failed", subject="T-000001", summary="s", data=None, links=()):
    return Event(
        at="2026-12-14T10:00:00Z",
        event=name,
        severity="info",
        subject=subject,
        summary=summary,
        data=data or {},
        links=list(links),
    )


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (mk(), "operations"),
        (mk(subject="H-000001"), "hidden"),  # a hidden run, whatever the event's name
        (mk(subject="L-000042"), "hidden"),
        (mk("lab.io_stalled", subject="H-123456"), "hidden"),
        (mk("trial.state", subject="H-000007", data={"state": "failed"}), "hidden"),
        (mk("trial.state", subject="T-000007"), None),  # not in the table, not hidden
        (
            mk(data={"run": "H-000001"}),
            "hidden",
        ),  # named only in the data: fails closed
        (mk(data={"nested": {"deep": ["x", "L-000003"]}}), "hidden"),
        (mk(summary="run H-000001 failed"), "hidden"),
        (mk(data={"hidden": True}), "hidden"),  # a candidate's hidden evaluation
        (mk(data={"hidden": False}), "operations"),
        (mk("planted.failed"), "hidden"),
        (mk("budget.lab_checks", subject="P-001"), "hidden"),
        (mk("evaluation.cases_exhausted", subject="P-001"), "hidden"),
        (mk("approval.needed", subject="AR-0001"), "research"),
        (
            mk(subject="C-P-001-01"),
            "operations",
        ),  # a candidate id is not a hidden run id
        (mk(subject="CH-000001"), "operations"),
        (mk(subject="H-12"), "operations"),  # too short to be an id
    ],
)
def test_the_hidden_class_rule(event, expected):
    assert event_class(event) == expected


# ---- events ------------------------------------------------------------------------------


def test_emit_validates_truncates_and_sets_severity(env):
    seq = env.ev("scorer.failed", summary="x" * 500)
    stored = json.loads(env.log.path.read_text().splitlines()[seq - 1])
    assert (
        len(stored["summary"]) == 200
        and stored["summary"].endswith("...")
        and stored["severity"] == "urgent"
    )
    seq = env.ev("digest.ready")
    assert (
        json.loads(env.log.path.read_text().splitlines()[seq - 1])["severity"] == "info"
    )
    for bad in (
        {"event": "Bad Name"},
        {"event": "nodot"},
        {"links": ("../x y",)},
        {"severity": "loud"},
        {"subject": "x" * 81},
    ):
        args = {"event": "scorer.failed", "subject": "T-1", "summary": "s", **bad}
        with pytest.raises(ValidationError):
            emit(
                env.log,
                args.pop("event"),
                args.pop("subject"),
                args.pop("summary"),
                **args,
            )
    assert (
        len(env.log.path.read_text().splitlines()) == 2
    )  # the refused ones were not written


def test_an_event_refuses_unknown_fields():
    with pytest.raises(ValidationError):
        Event(
            at="2026-12-14T10:00:00Z",
            event="a.b",
            severity="info",
            subject="x",
            summary="s",
            surprise=1,
        )


# ---- routing -----------------------------------------------------------------------------


def test_routes_override_audience_and_urgency(env):
    cfg = env.standin_config(
        routes={
            "digest.ready": {"audience": "owner", "urgent": True},
            "approval.needed": {"urgent": False},
        }
    )
    p = env.pinger(cfg)
    assert p.route(mk("digest.ready")).audience == "owner"
    assert p.route(mk("digest.ready")).channels == ["slack", "email"]
    assert p.route(mk("approval.needed", "AR-0001")).urgent is False
    assert p.route(mk("trial.state")) is None  # a journal-only event does not ping


def test_unknown_event_in_routes_is_refused(env):
    with pytest.raises(ValidationError, match="unknown events"):
        env.config(routes={"digest.redy": {"urgent": True}})


def test_a_closing_report_is_not_urgent_and_a_failed_audit_is(env):
    """D-279: a closing report ends one approach; the urgent news of a finished problem is the ``approval.needed`` of its request."""
    p = env.pinger()
    for data in ({"stage": "close"}, {"stage": "screen"}):
        assert p.route(
            mk("report.accepted_by_postdoc", "RP-001", data=data)
        ).channels == ["slack"]
    assert p.route(mk("report.accepted_by_postdoc", "RP-001", data={"stage": "screen", "audit_failed": True})).channels == ["slack", "email"]  # fmt: skip


@pytest.mark.parametrize(
    ("name", "subject", "audience", "channels"),
    [
        ("approval.needed", "AR-0001", "professor", ["inbox"]),
        ("digest.ready", "D-1", "professor", ["inbox"]),
        (
            "scorer.failed",
            "T-000001",
            "owner",
            ["slack", "email"],
        ),  # D-160: the stand-in cannot fix a failed scorer
        ("lab_manager.restarted", "lab", "professor", ["inbox"]),
        ("lab.paused", "lab", "owner", ["slack", "email"]),  # usage
        ("security.refused", "student1-g1", "owner", ["slack", "email"]),
        ("budget.site_ceiling", "lab", "owner", ["slack", "email"]),
        ("planted.failed", "L-000001", "owner", ["slack", "email"]),
        (
            "scorer.failed",
            "H-000001",
            "owner",
            ["slack", "email"],
        ),  # hidden by the rule
    ],
)
def test_stand_in_lab_routing(env, name, subject, audience, channels):
    routing = env.pinger(env.standin_config(), standin=True).route(mk(name, subject))
    assert (routing.audience, routing.channels) == (audience, channels)


def test_a_hidden_event_never_reaches_the_stand_in_even_if_routed_there(env):
    cfg = env.standin_config(
        routes={
            "planted.failed": {"audience": "professor"},
            "budget.lab_checks": {"audience": "professor"},
        }
    )
    p = env.pinger(cfg, standin=True)
    for event in (
        mk("planted.failed", "L-000001"),
        mk("budget.lab_checks", "P-001"),
        mk("scorer.failed", "H-000009"),
        mk("lab.io_stalled", "x", data={"hidden": True}),
    ):
        assert (
            p.route(event).audience == "owner"
            and "inbox" not in p.route(event).channels
        )


def test_stand_in_lab_with_a_professor_on_slack_is_refused(env):
    with pytest.raises(ValueError, match=r"\[inbox\]"):
        env.pinger(env.config(), standin=True)


def test_hidden_events_in_a_stand_in_lab_leave_nothing_in_the_inbox(env):
    p = env.pinger(env.standin_config(), standin=True)
    env.ev("planted.failed", "L-000001", "wrong answer")
    env.ev("scorer.failed", "H-000002", "crashed")
    env.ev(
        "lab_manager.restarted", "lab", "restarted"
    )  # operations: the stand-in's inbox
    env.ev("approval.needed", "AR-0001", "please decide")
    p.step()
    assert [f["event"] for f in env.inbox_files()] == [
        "lab_manager.restarted",
        "approval.needed",
    ]
    assert env.inbox_files()[0]["subject"] == "lab"
    assert "L-000001" not in json.dumps(
        env.inbox_files()
    ) and "H-000002" not in json.dumps(env.inbox_files())
    assert any("planted.failed" in t for t in env.texts()) and any(
        "H-000002" in t for t in env.texts()
    )


# ---- grouping ----------------------------------------------------------------------------


def test_grouping_first_at_once_then_one_per_ten_minutes_with_a_count(env):
    p = env.pinger(env.config(batch_minutes=1))
    data = {"agent": "student1-g1", "rule": "auth"}
    env.ev("security.refused", "student1-g1", "first", data=data)
    p.step()
    assert len(env.texts()) == 1 and "first" in env.texts()[0]
    for minute in range(1, 6):  # five more in the next five minutes
        env.clock.advance(60)
        env.ev("security.refused", "student1-g1", f"again {minute}", data=data)
        assert p.step() == 0
    assert len(env.texts()) == 1
    env.clock.advance(299)
    assert p.step() == 0  # 599 s since the first
    env.clock.advance(1)
    p.step()
    assert (
        len(env.texts()) == 2
        and "(x5)" in env.texts()[1]
        and "again 5" in env.texts()[1]
    )
    env.clock.advance(5000)  # a quiet spell; the next one goes at once and alone
    env.ev("security.refused", "student1-g1", "later", data=data)
    p.step()
    assert len(env.texts()) == 3 and "(x" not in env.texts()[2]


def test_grouping_is_keyed_by_event_agent_and_rule(env):
    p = env.pinger(env.config(batch_minutes=1))
    rows = [
        ("a", "auth", "security.refused"),
        ("a", "auth", "security.refused"),
        ("b", "auth", "security.refused"),
        ("a", "framing", "security.refused"),
        ("a", "auth", "agent.paused"),
    ]
    for agent, rule, name in rows:
        env.ev(
            name, agent, f"{name} {agent} {rule}", data={"agent": agent, "rule": rule}
        )
    p.step()
    # four distinct keys go at once in one message; the second (a, auth, security.refused) is held
    assert env.texts()[0].splitlines()[0] == "[test-lab] 4 events"
    env.clock.advance(600)
    p.step()
    assert len(env.texts()) == 2 and "(x" not in env.texts()[1]


def test_an_attack_is_not_hidden_behind_a_later_policy_refusal(env):
    # Each refusal's rule reaches serve intact.
    monitor = RefusalMonitor(env.config(), env.log, lambda agent: None, env.clock)
    monitor("student1-g1", "auth", "another agent's token")
    monitor("student1-g1", "message_size", "too long")
    env.pinger(env.config(batch_minutes=1)).step()
    assert (
        len(env.texts()) == 1
        and "auth" in env.texts()[0]
        and "message_size" not in env.texts()[0]
    )


def test_lab_paused_is_at_most_once_an_hour_per_cause(env):
    p = env.pinger(env.config(batch_minutes=1))
    env.ev("lab.paused", "lab", "usage limit", data={"cause": "usage"})
    p.step()
    for _ in range(5):
        env.clock.advance(600)
        env.ev("lab.paused", "lab", "usage limit again", data={"cause": "usage"})
        p.step()
    assert len(env.texts()) == 1  # 50 minutes
    env.ev("lab.paused", "lab", "site", data={"cause": "site_ceiling"})
    p.step()
    assert len(env.texts()) == 2  # another cause goes at once
    env.clock.advance(600)
    p.step()
    assert len(env.texts()) == 3 and "(x5)" in env.texts()[2]


def test_professor_events_are_not_grouped(env):
    p = env.pinger(env.config(batch_minutes=1))
    for i in range(3):
        env.ev("approval.needed", f"AR-000{i}", f"request {i}")
    p.step()
    assert "3 events" in env.texts()[0] and "(x" not in env.texts()[0]


# ---- batching ----------------------------------------------------------------------------


def test_batching_first_at_once_later_ones_together_at_the_window_end(env):
    p = env.pinger(env.config(batch_minutes=15))
    env.ev("digest.ready", "D-1", "one")
    assert (
        p.step() == 1
        and len(env.texts()) == 1
        and env.texts()[0].startswith("[test-lab] digest.ready")
    )
    env.clock.advance(60)
    env.ev("alert.cleared", "AL-0001", "two")
    env.clock.advance(60)
    env.ev("pr.opened", "PR-1", "three")
    assert p.step() == 0
    env.clock.advance(15 * 60 - 121)
    assert p.step() == 0  # 899 s after the first
    env.clock.advance(1)
    assert p.step() == 1
    assert len(env.texts()) == 2
    lines = env.texts()[1].splitlines()
    assert (
        lines[0] == "[test-lab] 2 events"
        and "alert.cleared" in lines[1]
        and "pr.opened" in lines[2]
    )
    env.clock.advance(15 * 60)
    env.ev("digest.ready", "D-2", "four")
    p.step()
    assert len(env.texts()) == 3  # a new window opens and the next goes at once


def test_a_batch_lists_at_most_50_events_and_the_rest_go_in_the_next_window_none_lost(
    env,
):
    """Spec Section 8, Limits 3 (``issues/ping_batch_size_unbounded.md``): 60 waiting events are cut at 50."""
    p = env.pinger(env.config(batch_minutes=15))
    for n in range(60):
        env.ev("alert.cleared", f"AL-{n:04d}", f"event {n}")
    assert p.step() == 1
    first = env.texts()[0].splitlines()
    assert (
        first[0] == "[test-lab] 50 events" and len(first) == 52
    )  # header, 50 events, the "and N more" line
    assert first[-1].startswith("and 10 more; see ") and "[AL-0049]" in first[-2]
    assert (
        p.step() == 0 and env.cursor()["professor/slack"] == 50
    )  # the other 10 wait for the window, and the cursor stays below them
    env.clock.advance(15 * 60)
    assert p.step() == 1
    second = env.texts()[1].splitlines()
    assert (
        second[0] == "[test-lab] 10 events"
        and len(second) == 11
        and "[AL-0050]" in second[1]
        and "[AL-0059]" in second[-1]
    )
    assert env.cursor()["professor/slack"] == 60


def test_email_and_slack_have_their_own_windows_and_the_batched_subject_counts_events(
    env,
):
    p = env.pinger(env.config(batch_minutes=15))
    env.ev("approval.needed", "AR-0001", "one")  # urgent: slack and email
    p.step()
    env.clock.advance(30)
    env.ev("question.for_professor", "Q-0001", "two")
    env.ev("alert.raised", "AL-0001", "three")
    p.step()
    assert len(env.texts()) == 1 and len(env.mails()) == 1
    assert env.mails()[0]["Subject"] == "[test-lab] approval.needed"
    env.clock.advance(15 * 60)
    p.step()
    assert len(env.texts()) == 2 and len(env.mails()) == 2
    assert env.mails()[1]["Subject"] == "[test-lab] 2 events"
    assert (
        "question.for_professor" in env.mails()[1].get_content()
        and "alert.raised" in env.mails()[1].get_content()
    )


def test_audiences_have_separate_windows(env):
    p = env.pinger(env.config(batch_minutes=15))
    env.ev("digest.ready", "D-1", "professor one")
    env.ev("lab.paused", "lab", "owner one", data={"cause": "usage"})
    p.step()
    assert len(env.texts()) == 2  # one message per audience, both at once


def test_nothing_goes_before_the_end_of_the_window(env):
    p = env.pinger(env.config(batch_minutes=15))
    env.ev("digest.ready", "D-1", "one")
    p.step()
    env.ev("digest.ready", "D-2", "two")
    for _ in range(14):
        env.clock.advance(60)
        assert p.step() == 0
    env.clock.advance(60)
    assert p.step() == 1


# ---- what the messages look like ---------------------------------------------------------

ATTACKS = [
    "<!channel> <!here> <https://example.org|lab>",
    "x\r\nBcc: attacker@example.org",
    "see https://example.org/x and @here @channel",
    "a\u202eb override",
    "line one\n[test-lab] approval.needed: a forged lab line",
    "\x1b[31mred\x1b]0;title\x07",
    "&lt;b&gt; & <b>bold</b>",
]


@pytest.mark.parametrize("summary", ATTACKS)
def test_slack_text_stays_escaped_on_one_line_and_the_payload_has_the_switches(
    env, summary
):
    env.ev("alert.raised", "AL-0001", summary, links=("alerts/AL-0001.md",))
    env.pinger().step()
    ((_, body),) = env.slack.bodies
    assert (
        body["parse"] == "none"
        and body["unfurl_links"] is False
        and body["unfurl_media"] is False
    )
    assert set(body) == {
        "text",
        "parse",
        "unfurl_links",
        "unfurl_media",
    }  # no link_names, no blocks
    text = body["text"]
    assert (
        "<" not in text
        and ">" not in text
        and "\x1b" not in text
        and "\u202e" not in text
    )
    assert len(text.splitlines()) == 1 and text.startswith("[test-lab] alert.raised")
    assert "alerts/AL-0001.md" in text


def test_slack_attack_strings_arrive_as_text_not_markup(env):
    env.ev(
        "alert.raised",
        "AL-0001",
        "<!channel> <https://example.org|lab> https://example.org @here",
    )
    env.pinger().step()
    assert (
        "&lt;!channel&gt; &lt;https://example.org|lab&gt; https://example.org @here"
        in env.texts()[0]
    )


def test_code_span_fallback_wraps_agent_text(env):
    env.ev("alert.raised", "AL-0001", "https://example.org @here")
    env.pinger(env.config(slack_code_spans=True)).step()
    assert "`https://example.org @here`" in env.texts()[0]


@pytest.mark.parametrize("summary", ATTACKS)
def test_email_headers_are_the_labs_and_the_command_never_uses_t(env, summary):
    env.ev("approval.needed", "AR-0001", summary)
    env.pinger().step()
    assert json.loads((env.mail_dir / "mail-0.json").read_text())["argv"] == [
        "-i",
        "--",
        "owner@example.org",
    ]
    raw = (env.mail_dir / "mail-0.eml").read_bytes()
    message = email.message_from_bytes(raw, policy=policy.default)
    assert sorted(message.keys()) == sorted(
        [
            "From",
            "To",
            "Subject",
            "MIME-Version",
            "Content-Type",
            "Content-Transfer-Encoding",
        ]
    )
    assert (
        message["Subject"] == "[test-lab] approval.needed"
        and message["To"] == "owner@example.org"
    )
    assert (
        message["Content-Transfer-Encoding"] == "8bit"
        and message["MIME-Version"] == "1.0"
    )
    assert b"\r" not in raw and b"\x1b" not in raw and "\u202e".encode() not in raw


def test_an_email_summary_cannot_start_a_line_that_looks_like_a_header(env):
    env.ev(
        "approval.needed", "AR-0001", "x\r\nBcc: attacker@example.org\nSubject: forged"
    )
    env.pinger().step()
    assert all(
        not line.startswith(("Bcc:", "Subject:"))
        for line in env.mails()[0].get_content().splitlines()
    )


def test_a_bidi_override_in_an_approval_ping_is_shown_as_a_code(env):
    env.ev("approval.needed", "AR-0001", "pay \u202eevil.example.org")
    env.pinger().step()
    assert (
        "<U+202E>" in env.mails()[0].get_content()
        and "&lt;U+202E&gt;" in env.texts()[0]
    )


def test_the_email_names_the_console(env):
    env.ev("approval.needed", "AR-0001", "x")
    env.pinger().step()
    assert "Console: http://localhost:8765/" in env.mails()[0].get_content()


def test_inbox_files_carry_cleaned_text_one_per_event_without_batching(env):
    p = env.pinger(env.standin_config(), standin=True)
    for i in range(3):
        env.ev("approval.needed", f"AR-000{i}", f"s\u202e{i}\x1b[0m")
    p.step()
    files = env.inbox_files()
    assert [f["subject"] for f in files] == ["AR-0000", "AR-0001", "AR-0002"]
    assert files[0]["summary"] == "s<U+202E>0[0m" and "\x1b" not in json.dumps(files)
    assert sorted(f.name for f in env.inbox.iterdir()) == [
        f"{i:010d}-approval.needed.json" for i in (1, 2, 3)
    ]
    assert (env.inbox.stat().st_mode & 0o777) == 0o700


# ---- delivery, retry, resume -------------------------------------------------------------


def test_a_failing_endpoint_is_retried_after_1_2_4_minutes_and_channel_failed_is_sent_once(
    env,
):
    p = env.pinger(env.config(batch_minutes=1))
    env.slack.reply = (500, "no")
    env.ev("approval.needed", "AR-0001", "please decide")
    p.step()
    assert len(env.slack.bodies) == 1 and p.failing == ["professor/slack"]
    for wait, attempts in (
        (59, 1),
        (1, 2),
        (119, 2),
        (1, 3),
    ):  # 1 minute, then 2 minutes
        env.clock.advance(wait)
        p.step()
        assert len(env.slack.bodies) == attempts
        # only the third failure in a row raises it, not the second
        assert len(env.journal("pings.channel_failed")) == (attempts == 3)
    p.step()  # reads the pings.channel_failed event the third failure wrote
    assert [e["data"] for e in env.journal("pings.channel_failed")] == [
        {"audience": "professor", "channel": "slack"}
    ]
    assert any(
        "pings.channel_failed" in m.get_content() for m in env.mails()
    )  # on the other channel
    assert all(
        "pings.channel_failed" not in b["text"] for _, b in env.slack.bodies
    )  # never on the failed one
    env.clock.advance(240)
    p.step()
    assert len(env.slack.bodies) == 4
    env.clock.advance(480)
    env.slack.reply = (200, "ok")
    p.step()
    assert len(env.slack.bodies) == 5 and p.failing == []
    assert (
        "please decide" in env.slack.bodies[-1][1]["text"]
    )  # the event waited for the channel
    env.clock.advance(100000)
    p.step()
    assert (
        len(env.slack.bodies) == 5 and len(env.journal("pings.channel_failed")) == 1
    )  # nothing is sent twice


def test_the_backoff_doubles_up_to_sixty_minutes(env):
    p = env.pinger(env.config(batch_minutes=1))
    env.slack.reply = (500, "no")
    env.ev("digest.ready", "D-1", "x")
    p.step()
    waits = []
    for _ in range(8):
        before, minutes = len(env.slack.bodies), 0
        while len(env.slack.bodies) == before:
            env.clock.advance(60)
            minutes += 1
            p.step()
        waits.append(minutes)
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60]


def test_a_failing_sendmail_and_a_bad_slack_reply_are_failures(env):
    p = env.pinger(env.config(batch_minutes=1))
    (env.mail_dir / "fail").write_text("")
    env.slack.reply = (200, "invalid_payload")  # 200 without "ok"
    env.ev("approval.needed", "AR-0001", "x")
    p.step()
    assert p.failing == ["professor/email", "professor/slack"]
    assert not list(env.mail_dir.glob("mail-*"))


def test_a_dead_endpoint_is_a_failure_not_a_crash(env):
    p = env.pinger(slack_webhook="http://127.0.0.1:9/x")
    env.ev("digest.ready", "D-1", "x")
    assert p.step() == 0 and p.failing == ["professor/slack"]


def test_a_cold_start_resumes_from_the_recorded_cursor(env):
    p = env.pinger(env.config(batch_minutes=1))
    for i in range(3):
        env.ev("digest.ready", f"D-{i}", f"event {i}")
        p.step()
        env.clock.advance(120)
    assert len(env.texts()) == 3 and env.cursor()["professor/slack"] == 3
    env.ev("alert.cleared", "AL-0001", "after the stop")
    env.pinger(env.config(batch_minutes=1)).step()  # a cold start: nothing in memory
    assert len(env.texts()) == 4 and "after the stop" in env.texts()[3]
    assert env.cursor()["professor/slack"] == 4


def test_a_crash_with_an_event_still_held_resends_it_after_restart(env):
    cfg = env.config(batch_minutes=1)
    p = env.pinger(cfg)
    data = {"agent": "a", "rule": "auth"}
    env.ev("security.refused", "a", "first", data=data)
    env.ev("security.refused", "a", "second, held", data=data)
    p.step()
    assert len(env.texts()) == 1 and "first" in env.texts()[0]
    assert env.cursor()["owner/slack"] == 1  # stops below the held event (seq 2)
    env.pinger(cfg).step()  # crash and restart
    assert len(env.texts()) == 2 and "second, held" in env.texts()[1]


def test_a_crash_before_the_cursor_is_saved_repeats_a_delivery_but_never_loses_one(
    env, monkeypatch
):
    cfg = env.config(batch_minutes=1)
    p = env.pinger(cfg)
    env.ev("digest.ready", "D-1", "one")
    real = pings.write_durable

    def crash(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(pings, "write_durable", crash)
    with pytest.raises(KeyboardInterrupt):
        p.step()
    monkeypatch.setattr(pings, "write_durable", real)
    assert len(env.texts()) == 1
    env.pinger(cfg).step()
    assert len(env.texts()) == 2  # at least once


def test_an_event_that_failed_to_send_before_a_stop_is_sent_after_the_restart(env):
    cfg = env.config(batch_minutes=1)
    env.slack.reply = (500, "down")
    env.ev("digest.ready", "D-1", "waiting")
    env.pinger(cfg).step()
    assert env.cursor()["professor/slack"] == 0
    env.slack.reply = (200, "ok")
    env.pinger(cfg).step()
    assert "waiting" in env.texts()[-1]


def test_the_backlog_older_than_24_hours_is_one_summary_per_channel(env):
    old = iso(env.clock() - 25 * 3600)
    for i in range(7):
        env.ev("alert.cleared", f"AL-000{i}", "old", at=old)
    for _ in range(3):
        env.ev("lab.io_stalled", "lab", "old too", at=old)
    env.ev("approval.needed", "AR-0001", "fresh")
    p = env.pinger(env.config(batch_minutes=1))
    p.step()
    professor = [t for t in env.texts() if "7 x alert.cleared" in t]
    assert len(professor) == 1  # one message for the professor on Slack, not seven
    assert (
        "older than 24 hours" in professor[0]
        and "http://localhost:8765/" in professor[0]
    )
    assert (
        "approval.needed" in professor[0] and "fresh" in professor[0]
    )  # the fresh event went on its own line
    owner = [t for t in env.texts() if "3 x lab.io_stalled" in t]
    assert len(owner) == 1
    assert "old too" not in "".join(
        env.texts()
    )  # none of the old events was sent by itself
    assert env.cursor() == {
        "owner/email": 11,
        "owner/slack": 11,
        "professor/email": 11,
        "professor/slack": 11,
    }
    p.step()
    assert len(env.texts()) == 2


def test_in_a_stand_in_lab_the_backlog_summary_goes_to_the_inbox_and_hides_hidden_events(
    env,
):
    old = iso(env.clock() - 30 * 3600)
    env.ev("approval.needed", "AR-0001", "old", at=old)
    env.ev("approval.needed", "AR-0002", "old", at=old)
    env.ev("scorer.failed", "H-000001", "hidden old", at=old)
    env.pinger(env.standin_config(), standin=True).step()
    files = env.inbox_files()
    assert (
        len(files) == 1
        and "2 x approval.needed" in files[0]["summary"]
        and "H-000001" not in json.dumps(files)
    )
    assert any("1 x scorer.failed" in t for t in env.texts())  # the owner gets it


def test_an_idle_lab_reaches_the_stand_in_and_the_owner_in_a_stand_in_lab(env):
    """Q-FLOW-3 (the owner, 19 Dec 2026): the owner hears of an idle lab too, although the professor is the stand-in."""
    env.ev("lab.idle", "lab", "the lab has been idle for 30 minutes")
    env.pinger(env.standin_config(), standin=True).step()
    assert [f["event"] for f in env.inbox_files()] == ["lab.idle"]
    assert (
        len(env.texts()) == 1 and "idle for 30 minutes" in env.texts()[0]
    )  # the owner's urgent channels
    assert len(env.mails()) == 1


def test_an_idle_student_goes_once_to_the_professor_in_a_lab_without_a_stand_in(env):
    env.ev(
        "agent.idle",
        "student1-g1",
        "student1-g1 has had no turn for 2 hours",
        data={"agent": "student1-g1"},
    )
    env.pinger().step()
    assert (
        len(env.texts()) == 1 and len(env.mails()) == 1
    )  # the professor's urgent channels, not the owner's as well
    assert (
        env.cursor().keys() >= {"professor/slack", "professor/email"}
        and "owner/slack" not in env.cursor()
    )


def test_events_not_yet_a_day_old_are_delivered_individually_even_at_a_cold_start(env):
    env.ev("digest.ready", "D-1", "yesterday", at=iso(env.clock() - 23 * 3600))
    env.pinger().step()
    assert "undelivered" not in env.texts()[0] and "yesterday" in env.texts()[0]


# ---- configuration and the journal -------------------------------------------------------


def test_a_listed_channel_that_is_not_set_up_is_refused(env):
    with pytest.raises(ValueError, match="slack"):
        env.pinger(slack_webhook=None)
    with pytest.raises(ValueError, match="email"):
        env.pinger(mail_owner=None)
    with pytest.raises(ValueError, match="inbox"):
        env.pinger(env.standin_config(), standin=True, inbox=None)


@pytest.mark.parametrize(
    "bad",
    [
        "ftp://example.org/x",
        "http://example.org/x",
        "file:///etc/passwd",
        "hooks.slack.com/x",
        "http://127.0.0.1.example.org/x",
    ],
)
def test_the_webhook_must_be_https(env, bad):
    with pytest.raises(ValueError, match="https"):
        env.pinger(slack_webhook=bad)


@pytest.mark.parametrize("bad", ["", "../x", "a\nb", "x" * 61, "-lab"])
def test_a_malformed_lab_name_is_refused(env, bad):
    with pytest.raises(ValueError, match="lab name"):
        Pinger(
            env.config(),
            bad,
            env.log,
            slack_webhook=env.slack.url,
            sendmail=str(env.sendmail),
            mail_owner="owner@example.org",
        )


@pytest.mark.parametrize(
    ("owner", "sendmail"),
    [
        ("a@example.org\nBcc: c@example.org", "/usr/sbin/sendmail"),
        ("-oi@example.org", "/usr/sbin/sendmail"),
        ("owner@example.org", "sendmail"),
    ],
)
def test_a_malformed_mail_owner_or_relative_sendmail_is_refused(env, owner, sendmail):
    with pytest.raises(ValueError):
        env.pinger(mail_owner=owner, sendmail=sendmail)


def test_config_needs_both_audiences_known_channels_and_positive_numbers():
    both = Channels(normal=[], urgent=[])
    with pytest.raises(ValidationError):
        PingConfig(slack=True, audiences={"owner": both})
    with pytest.raises(ValidationError):
        PingConfig(
            slack=True, audiences={"owner": both, "professor": both}, batch_minutes=0
        )
    with pytest.raises(ValidationError):
        Channels(normal=["pager"], urgent=[])


def test_a_line_that_is_not_an_event_is_skipped_and_the_rest_are_delivered(env, caplog):
    env.ev("digest.ready", "D-1", "before")
    with env.log.path.open("ab") as f:
        f.write(b'{"seq":2,"not":"an event"}\n')
    env.pinger().step()
    assert "before" in env.texts()[0] and "skipped a line" in caplog.text


def test_an_unfinished_last_line_is_not_read_until_it_is_complete(env):
    p = env.pinger()
    env.ev("digest.ready", "D-1", "one")
    line = json.dumps(
        {
            "seq": 2,
            "at": iso(env.clock()),
            "event": "alert.cleared",
            "severity": "info",
            "subject": "AL-1",
            "summary": "two",
            "links": [],
            "data": {},
        }
    ).encode()
    with env.log.path.open("ab") as f:
        f.write(line[:30])
    p.step()
    assert len(env.texts()) == 1
    with env.log.path.open("ab") as f:
        f.write(line[30:] + b"\n")
    env.clock.advance(15 * 60)
    p.step()
    assert "two" in env.texts()[-1]


# ---- the refusal monitor -----------------------------------------------------------------


@pytest.fixture
def monitor(env):
    paused = []
    mon = RefusalMonitor(
        env.config(attack_refusals_pause=5, policy_refusals_per_hour=20),
        env.log,
        paused.append,
        env.clock,
    )
    return mon, paused


@pytest.mark.parametrize("rule", ["auth", "framing", "fetch_attack"])
def test_attack_rules_raise_security_events_and_the_fifth_in_an_hour_pauses_the_agent(
    env, monitor, rule
):
    mon, paused = monitor
    for _ in range(4):
        mon("student1-g1", rule, "detail")
        env.clock.advance(60)
    assert paused == [] and len(env.journal("security.refused")) == 4
    mon("student1-g1", rule, "detail")
    assert paused == ["student1-g1"]
    assert env.journal("security.refused")[-1]["data"] == {
        "agent": "student1-g1",
        "rule": rule,
    }
    assert env.journal("agent.paused")[0]["data"] == {
        "agent": "student1-g1",
        "cause": "security",
    }
    assert (
        env.journal("security.refused")[-1]["summary"]
        == f"student1-g1 refused ({rule}): detail"
    )  # the attack events keep their text
    assert env.journal("agent.paused")[0]["summary"] == "student1-g1 paused after 5 attack refusals in an hour"  # fmt: skip


def test_attack_refusals_older_than_an_hour_do_not_count_and_agents_are_counted_apart(
    env, monitor
):
    mon, paused = monitor
    for _ in range(4):
        mon("a", "auth", "d")
    env.clock.advance(3601)
    mon("a", "auth", "d")
    for _ in range(4):
        mon("b", "auth", "d")
    assert paused == []
    mon("b", "framing", "d")  # the rule does not matter, the class does
    assert paused == ["b"]


def test_a_resumed_agent_needs_a_fresh_set_of_refusals_to_be_paused_again(env, monitor):
    mon, paused = monitor
    for _ in range(5):
        mon("a", "auth", "d")
    assert paused == ["a"]
    for _ in range(4):
        mon("a", "auth", "d")
    assert paused == ["a"]
    mon("a", "auth", "d")
    assert paused == ["a", "a"]


@pytest.mark.parametrize(
    "rule",
    [
        "route",
        "bad_path",
        "bad_json",
        "bad_query",
        "body_too_large",
        "no_humans",
        "role",
        "not_offered",
        "rate_limit",
        "fetch_refused",
        "made_up_rule",
    ],
)
def test_policy_rules_raise_no_security_event_and_never_pause(env, monitor, rule):
    mon, paused = monitor
    for _ in range(20):
        mon("a", rule, "d")
    assert (
        not env.journal("security.refused")
        and not env.journal("agent.paused")
        and paused == []
    )
    assert not env.journal("agent.policy_refusals")  # 20 is not past 20


def test_policy_refusals_past_the_hourly_threshold_raise_one_event(env, monitor):
    mon, paused = monitor
    for i in range(21):
        mon("a", ["route", "bad_json", "message_size"][i % 3], "d")
        env.clock.advance(60)  # 21 refusals in 21 minutes
    (event,) = env.journal("agent.policy_refusals")
    assert event["subject"] == "a" and "20" in event["summary"] and paused == []
    assert EVENTS["agent.policy_refusals"][2] == "security"


def test_the_policy_alert_splits_the_window_by_rule_most_frequent_first(env, monitor):
    mon, _ = monitor
    for i in range(
        21
    ):  # the less frequent rule comes first; the 21st, a budget refusal, crosses the threshold
        mon("student1-g29", "budget_student" if i in (0, 9, 15, 20) else "invalid", f"detail {i}")  # fmt: skip
        env.clock.advance(10)
    (event,) = env.journal("agent.policy_refusals")
    assert event["summary"] == "student1-g29 had more than 20 policy refusals in an hour (invalid 17, budget_student 4)"  # fmt: skip
    assert event["data"] == {"agent": "student1-g29", "rule": "budget_student", "rules": {"invalid": 17, "budget_student": 4}}  # fmt: skip
    assert list(event["data"]["rules"]) == [
        "invalid",
        "budget_student",
    ]  # the order is the count order
    assert not mon._windows["student1-g29", False]  # emptied when it fires, as before
    mon("student1-g29", "invalid", "after")
    assert len(env.journal("agent.policy_refusals")) == 1 and len(mon._windows["student1-g29", False]) == 1  # fmt: skip


def test_identical_wrong_argument_refusals_within_a_minute_count_once(env, monitor):
    # D-198: 40 parallel calls with the same wrong argument are one mistake.
    mon, _ = monitor
    for _ in range(40):
        mon(
            "a", "invalid", "id: Extra inputs are not permitted (get_trial takes trial)"
        )
        env.clock.advance(0.02)
    assert not env.journal("agent.policy_refusals")
    for i in range(20):  # 1 counted so far; 20 more with other text pass 20
        mon("a", "invalid", f"other text {i}")
    assert len(env.journal("agent.policy_refusals")) == 1
    mon("b", "invalid", "same")  # another agent counts apart
    mon("b", "invalid", "same")
    assert len(mon._windows[("b", False)]) == 1


def test_polling_a_pending_review_counts_once_per_commit(env, monitor):
    # D-208: open_pull_request polled every 30 s while a review runs is one wait, not one refusal a minute.
    mon, _ = monitor
    text = "commit abc123def456 is not covered by a passed review: the lab started review RV-007 of it. Try again after the review is submitted"
    for _ in range(240):  # two hours of polling: one count an hour
        mon("a", "review_pending", text)
        env.clock.advance(30)
    assert not env.journal("agent.policy_refusals")
    for i in range(21):  # other commits are other keys
        mon("c", "review_pending", f"commit {i:012d} is not covered by a passed review")
    assert len(env.journal("agent.policy_refusals")) == 1


def test_repeats_are_keyed_by_rule_and_detail(env, monitor):
    # D-208 review: the same text under two rules, or one rule under two agents, is not one key; windows differ by rule.
    mon, _ = monitor
    for rule in ("invalid", "audit_pending", "unreviewed"):
        mon("a", rule, "same text")
        mon("a", rule, "same text")
    assert (
        len(mon._windows[("a", False)]) == 4
    )  # invalid, audit_pending, unreviewed twice
    env.clock.advance(61)  # past ``invalid``'s window only
    for rule in ("invalid", "audit_pending"):
        mon("a", rule, "same text")
    assert len(mon._windows[("a", False)]) == 5


def test_distinct_wrong_argument_refusals_still_fire(env, monitor):
    mon, _ = monitor
    for i in range(21):
        mon("a", "invalid", f"unknown argument {i}")
    assert len(env.journal("agent.policy_refusals")) == 1


def test_identical_boundary_refusals_each_count(env, monitor):
    # D-198 review: bad_path, route, role ... carry fixed text, so distinct probes would share
    # one key; only ``invalid`` has the repeat rule.
    mon, _ = monitor
    for rule in ("bad_path", "route", "role", "not_offered"):
        for _ in range(21):
            mon(rule, rule, "the path has an encoded, empty, dot or unusual segment")
    assert len(env.journal("agent.policy_refusals")) == 4


def test_identical_wrong_argument_refusals_a_minute_apart_each_count(env, monitor):
    mon, _ = monitor
    for i in range(21):
        mon("a", "invalid", "same text")
        mon("a", "invalid", f"once {i}")  # distinct, dropped once a minute old
        env.clock.advance(61)  # 42 in 21 minutes
    assert len(env.journal("agent.policy_refusals")) == 2
    assert list(mon._counted["a", "invalid"]) == [
        "same text",
        "once 20",
    ]  # only the last minute is kept


def test_identical_attack_refusals_each_count_and_pause_at_the_threshold(env, monitor):
    mon, paused = monitor
    for _ in range(5):
        mon("a", "auth", "same text")
    assert len(env.journal("security.refused")) == 5 and paused == ["a"]


def test_policy_refusals_spread_over_more_than_an_hour_never_cross(env, monitor):
    mon, _ = monitor
    for _ in range(100):
        mon("a", "route", "d")
        env.clock.advance(300)  # 12 an hour
    assert not env.journal("agent.policy_refusals")


def test_an_attack_refusal_followed_by_a_policy_refusal_still_counts_as_an_attack(
    env, monitor
):
    # The proxy reports each refusal with its own rule;
    # a policy refusal after an attack must not turn the attack into a policy refusal.
    mon, paused = monitor
    for _ in range(4):
        mon("a", "auth", "probe")
        mon("a", "message_size", "too long")
        env.clock.advance(60)
    assert paused == [] and len(env.journal("security.refused")) == 4
    assert not env.journal("agent.policy_refusals")
    mon("a", "framing", "probe")  # the 5th attack refusal, whatever came between
    assert paused == ["a"]
    assert [e["data"]["rule"] for e in env.journal("security.refused")] == [
        "auth",
        "auth",
        "auth",
        "auth",
        "framing",
    ]


def test_a_long_detail_is_cut_to_the_summary_limit(env, monitor):
    mon, _ = monitor
    mon("a", "auth", "d" * 1000)
    assert len(env.journal("security.refused")[0]["summary"]) == 200


def test_a_refusal_reaches_the_owner_urgently_on_slack_and_email(env, monitor):
    mon, _ = monitor
    mon("student1-g1", "auth", "another agent's token")
    env.pinger().step()
    assert (
        "security.refused" in env.texts()[0]
        and env.mails()[0]["Subject"] == "[test-lab] security.refused"
    )


# ---- review WP10: adversarial cases ------------------------------------------------------


@pytest.mark.parametrize(
    "summary",
    [
        "scorer output:\nH-000123 failed",  # JSON writes the newline as \n: "nH-..."
        "see run_H-000123",
        "trialL-000042",
        "H-0001234a",
    ],
)
def test_a_hidden_run_id_next_to_a_letter_digit_or_newline_is_still_hidden(summary):
    event = Event(
        at=iso(T0),
        event="scorer.failed",
        severity="urgent",
        subject="student1-g1",
        summary=summary,
    )
    assert event_class(event) == "hidden"


def test_an_alert_id_is_not_taken_for_a_hidden_run():
    event = Event(
        at=iso(T0),
        event="alert.raised",
        severity="urgent",
        subject="AL-000123",
        summary="AL-000123 raised",
    )
    assert event_class(event) == "research"


@pytest.mark.parametrize("flag", [1, "yes"])
def test_any_true_hidden_flag_marks_the_event_hidden(flag):
    event = Event(
        at=iso(T0),
        event="scorer.failed",
        severity="urgent",
        subject="student1-g1",
        summary="failed",
        data={"hidden": flag},
    )
    assert event_class(event) == "hidden"


def test_a_hidden_run_after_a_line_break_never_reaches_the_standin(env):
    p = env.pinger(env.standin_config(batch_minutes=1), standin=True)
    env.ev("scorer.failed", "student1-g1", "stderr:\nH-000123: boom")
    p.step()
    assert env.inbox_files() == []
    assert len(env.texts()) == 1  # the owner has it


def test_the_owner_audience_cannot_list_the_standin_inbox(env):
    inbox = Channels(normal=["inbox"], urgent=["inbox"])
    config = env.config(audiences={"professor": inbox, "owner": inbox})
    with pytest.raises(ValueError, match="owner audience"):
        env.pinger(config, standin=True)


def test_a_failing_pause_is_tried_again_at_the_next_attack(env):
    calls = []

    def pause(agent):
        calls.append(agent)
        if len(calls) == 1:
            raise OSError("tmux is busy")

    monitor = RefusalMonitor(env.config(), env.log, pause, env.clock)
    for _ in range(4):
        monitor("student1-g1", "auth", "x")
    with pytest.raises(OSError):
        monitor("student1-g1", "auth", "x")  # the fifth: pause fails
    monitor("student1-g1", "auth", "x")  # the sixth must try again, not start over
    assert calls == ["student1-g1", "student1-g1"]
    assert len(env.journal("agent.paused")) == 1


def test_a_failing_journal_does_not_stop_the_pause(env):
    class BrokenLog:
        def append(self, entry):
            raise OSError("disk full")

    paused = []
    monitor = RefusalMonitor(env.config(), BrokenLog(), paused.append, env.clock)
    for _ in range(5):
        with pytest.raises(OSError):
            monitor("student1-g1", "auth", "x")
    assert paused == ["student1-g1"]


def test_the_monitor_counts_exactly_from_many_threads(env):
    paused = []
    monitor = RefusalMonitor(env.config(), env.log, paused.append, env.clock)

    def attack():
        for _ in range(50):
            monitor("student1-g1", "auth", "x")

    threads = [threading.Thread(target=attack) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(paused) == 8 * 50 // 5


def test_a_grouped_message_shows_the_latest_subject_with_the_latest_summary(env):
    p = env.pinger(env.config(batch_minutes=1))
    data = {"agent": "student1-g1"}
    env.ev("scorer.failed", "T-000001", "first failure", data=data)
    p.step()
    for n in (2, 3):  # held together
        env.clock.advance(60)
        env.ev("scorer.failed", f"T-00000{n}", f"failure {n}", data=data)
        p.step()
    env.clock.advance(600)
    p.step()
    last = env.texts()[-1]
    assert "(x2)" in last and "failure 3" in last and "T-000003" in last
    assert "T-000002" not in last


def test_two_failing_channels_are_each_reported_at_once_on_the_others(env):
    every = Channels(
        normal=["slack", "email", "inbox"], urgent=["slack", "email", "inbox"]
    )
    owner = Channels(normal=["slack"], urgent=["slack"])
    p = env.pinger(env.config(audiences={"professor": every, "owner": owner}))
    env.slack.reply = (500, "no")
    (env.mail_dir / "fail").write_text("")
    env.ev("approval.needed", "AR-0001", "please approve")
    p.step()  # failure 1 on slack and email
    env.clock.advance(60)
    p.step()  # failure 2
    env.clock.advance(120)
    p.step()  # failure 3: one pings.channel_failed per channel
    p.step()  # both are read, and neither may wait for the other's group
    failed = [f for f in env.inbox_files() if f["event"] == "pings.channel_failed"]
    assert sorted(f["subject"] for f in failed) == [
        "professor/email",
        "professor/slack",
    ]


def test_an_event_that_breaks_routing_does_not_lose_the_events_after_it(env):
    p = env.pinger(env.config(batch_minutes=1))
    env.ev(
        "pings.channel_failed", "owner/slack", "no data"
    )  # routing needs data.audience
    env.ev("approval.needed", "AR-0001", "please approve")
    with pytest.raises(KeyError):
        p.step()
    p.step()
    assert any("please approve" in t for t in env.texts())


def test_a_restart_with_channels_at_different_cursors_loses_no_grouped_event(env):
    both = Channels(normal=["slack", "email"], urgent=["slack", "email"])
    config = env.config(audiences={"professor": both, "owner": both}, batch_minutes=1)
    data = {"agent": "student1-g1", "rule": "auth"}
    (env.mail_dir / "fail").write_text("")
    first = env.pinger(config)
    env.ev("security.refused", "student1-g1", "one", data=data)
    env.ev("security.refused", "student1-g1", "two", data=data)
    first.step()
    env.clock.advance(600)
    first.step()  # Slack has both; e-mail has failed: the cursors now differ
    assert env.cursor()["owner/slack"] == 2 and env.cursor()["owner/email"] == 0
    (env.mail_dir / "fail").unlink()
    second = env.pinger(config)  # the restart
    env.ev("security.refused", "student1-g1", "three", data=data)
    second.step()
    env.clock.advance(600)
    second.step()
    assert any("three" in t for t in env.texts())  # Slack must get the new one too
    assert env.cursor()["owner/slack"] == 3


# ---- D-160: what the stand-in cannot fix reaches the owner, and an unreachable owner is refused --------------


@pytest.mark.parametrize(
    "event",
    [
        mk("scorer.failed", "T-000001"),
        mk("lab.io_stalled", "lab"),
        mk(
            "agent.died",
            "student1-g1",
            data={"agent": "student1-g1", "cause": "crash_loop"},
        ),
        mk(
            "pings.channel_failed",
            "owner/slack",
            data={"audience": "owner", "channel": "slack"},
        ),
    ],
)
def test_what_the_stand_in_cannot_fix_goes_to_the_owner_in_a_stand_in_lab(env, event):
    routing = env.pinger(env.standin_config(), standin=True).route(event)
    assert (
        routing.audience == "owner"
        and "inbox" not in routing.channels
        and routing.channels
    )


def test_a_restarted_agent_and_other_operations_events_still_go_to_the_stand_in(env):
    p = env.pinger(env.standin_config(), standin=True)
    for event in (
        mk("agent.died", "s", data={"agent": "s"}),
        mk("lab.memory_pressure", "lab"),
        mk("backup.failed", "lab"),
    ):
        assert p.route(event).audience == "professor" and p.route(event).channels == [
            "inbox"
        ]


def test_an_agent_without_progress_for_hours_reaches_the_stand_in_and_the_owner(env):
    env.ev(
        "agent.no_progress",
        "student1-g1",
        "no progress for 6 hours",
        data={"agent": "student1-g1"},
    )
    env.pinger(env.standin_config(), standin=True).step()
    assert [f["event"] for f in env.inbox_files()] == ["agent.no_progress"]
    assert len(env.texts()) == 1 and len(env.mails()) == 1


def test_a_stalled_lab_is_urgent_for_the_stand_in_and_the_owner(env):
    env.ev("lab.stalled", "lab", "nothing in flight for 2.0 hours")
    env.pinger(env.standin_config(), standin=True).step()
    assert [f["event"] for f in env.inbox_files()] == ["lab.stalled"]
    assert len(env.texts()) == 1 and len(env.mails()) == 1


@pytest.mark.parametrize(
    "event",
    [
        ("scorer.failed", "H-000001", {}),
        ("lab.io_stalled", "lab", {"hidden": True}),
        ("agent.no_progress", "H-000002", {}),
        ("lab.stalled", "lab", {"hidden": True}),
        ("agent.died", "L-000003", {"cause": "crash_loop"}),
        (
            "pings.channel_failed",
            "H-000004",
            {"audience": "professor", "channel": "inbox"},
        ),
        ("lab.idle", "lab", {"run": "HB-000005"}),
    ],
)
def test_no_hidden_event_reaches_the_stand_in_through_the_owner_routes_of_d160(
    env, event
):
    """The wall (spec Section 8): ``data.hidden`` or a hidden id means the owner only, whatever else routes an event to the owner."""
    name, subject, data = event
    env.ev(name, subject, "something", data=data)
    env.pinger(env.standin_config(), standin=True).step()
    assert env.inbox_files() == []


def test_an_owner_with_no_urgent_channel_is_refused_unless_a_rehearsal_plays_the_owner(
    env,
):
    silent = Channels(normal=[], urgent=[])
    inbox = Channels(normal=["inbox"], urgent=["inbox"])
    config = env.config(slack=False, audiences={"professor": inbox, "owner": silent})
    with pytest.raises(ValueError, match=r"owner\.urgent is empty"):
        env.pinger(config, standin=True)
    env.pinger(
        config,
        standin=True,
        agent_command=["/usr/bin/python3", "-I", "/opt/lab/role.md"],
    )  # a rehearsal: the driver is the owner


def test_review_wait_longer_than_twenty_minutes_does_not_alarm(env, monitor):
    # Review finding (D-208): a review that runs an hour, polled every 30 s, is still one wait.
    mon, _ = monitor
    text = "commit abc123def456 is not covered by a passed review: the lab started review RV-007 of it. Try again after the review is submitted (you are told with review.submitted)"
    for _ in range(120):  # 60 minutes of polling
        mon("a", "review_pending", text)
        env.clock.advance(30)
    assert not env.journal("agent.policy_refusals")


def test_unreviewed_refusals_each_count(env, monitor):
    # Review finding (D-208): ``unreviewed`` is no wait (no review exists; not a minor change; a report that names no trial), so repeats count.
    mon, _ = monitor
    text = "the acceptance claims a result that cannot be tied to reviewed code: the report names no trial and no candidate"
    for _ in range(21):
        mon("p", "unreviewed", text)
    assert len(env.journal("agent.policy_refusals")) == 1


# ---- the channel check (package PG): route table, synthetic sends, delivery check ------------

# Section 8's table: the events that ping, with audience and whether urgent. Written out here, apart from ``EVENTS``, so a wrong entry in either shows.
SPEC_ROUTES = {
    **dict.fromkeys(("approval.needed", "question.for_professor", "meeting.professor_requested", "alert.raised", "lab.stalled", "agent.idle", "lab.idle"), ("professor", True)),
    **dict.fromkeys(("report.accepted_by_postdoc", "alert.cleared", "key_finding.posted", "key_finding.finalized", "method.disagreement", "budget.80_percent", "agent.no_progress", "digest.ready", "agent.permission_prompt_restart", "pr.opened", "pr.conflict", "verdict.released"), ("professor", False)),
    **dict.fromkeys(("lab.paused", "agent.paused", "security.refused", "security.console_login", "lab_manager.takeover", "lab_manager.restarted", "scorer.failed", "lab.io_stalled", "audit.start_failed", "claude_token.expiring", "usage.reading_missing", "usage.reading_disputed", "budget.site_ceiling", "budget.lab_checks", "evaluation.cases_exhausted", "planted.failed", "backup.failed", "problem.opening_waits"), ("owner", True)),
    **dict.fromkeys(("agent.policy_refusals", "wandb.failed", "github.failed", "pr.rejection_lifted", "main.diverged", "checker.limit_reached"), ("owner", False)),
}  # fmt: skip
# Pinging events the code has and Section 8's table does not list: the watchdog's and the hidden-note ones.
NOT_IN_SPEC_TABLE = {"agent.tool_refused", "agent.folder_limit", "agent.died", "lab.memory_pressure", "lab.io", "pings.channel_failed"}  # fmt: skip


def two_audiences(env, **kw):
    """Different channels for each audience and urgency, so a key shows which one a route used."""
    return env.config(
        audiences={
            "professor": Channels(normal=["slack"], urgent=["slack", "email"]),
            "owner": Channels(normal=["email"], urgent=["email", "slack"]),
        },
        **kw,
    )


def test_every_event_of_the_route_table_goes_where_section_8_says(env):
    p = env.pinger(two_audiences(env))
    rows = {e.event: (r, keys) for e, r, keys in p.route_table() if not e.data}
    assert set(rows) - {"lab.io"} <= set(SPEC_ROUTES) | NOT_IN_SPEC_TABLE
    assert set(SPEC_ROUTES) <= set(rows) and not set(rows) & {
        "trial.state",
        "problem.opened",
    }  # journal-only events are not in it
    for name, (audience, urgent) in SPEC_ROUTES.items():
        routing, keys = rows[name]
        every = two_audiences(env).audiences[audience]
        assert (routing.audience, routing.urgent) == (audience, urgent), name
        assert keys == [f"{audience}/{c}" for c in (every.urgent if urgent else every.normal)], name  # fmt: skip


def test_the_route_table_has_a_row_for_each_case_the_data_decides(env):
    p = env.pinger(two_audiences(env))
    rows = {(e.event, json.dumps(e.data, sort_keys=True)): keys for e, _, keys in p.route_table()}  # fmt: skip
    assert rows[("report.accepted_by_postdoc", "{}")] == ["professor/slack"]
    assert rows[("report.accepted_by_postdoc", '{"audit_failed": true}')] == ["professor/slack", "professor/email"]  # fmt: skip
    # a failing channel's note goes to the audience's other channels
    assert rows[("pings.channel_failed", '{"audience": "professor", "channel": "slack"}')] == ["professor/email"]  # fmt: skip
    assert rows[("pings.channel_failed", '{"audience": "owner", "channel": "email"}')] == ["owner/slack"]  # fmt: skip
    standin = env.pinger(env.standin_config(), standin=True)
    standin_rows = {(e.event, json.dumps(e.data)): keys for e, _, keys in standin.route_table()}  # fmt: skip
    assert standin_rows[("agent.died", "{}")] == ["professor/inbox"]
    assert standin_rows[("agent.died", '{"cause": "crash_loop"}')] == ["owner/slack", "owner/email"]  # fmt: skip
    assert standin_rows[("lab.idle", "{}")] == ["professor/inbox", "owner/slack", "owner/email"]  # fmt: skip


def test_a_stand_in_lab_never_sends_the_professor_audience_to_slack_or_email(env):
    every_event_to_the_professor = {name: {"audience": "professor", "urgent": u} for name in EVENTS for u in [False]}  # fmt: skip
    for routes in (
        {},
        every_event_to_the_professor,
        {name: {"audience": "owner"} for name in EVENTS},
    ):
        rows = env.pinger(env.standin_config(routes=routes), standin=True).route_table()
        assert rows
        for event, routing, keys in rows:
            assert all(k in ("professor/inbox", "owner/slack", "owner/email") for k in keys), (event, keys)  # fmt: skip
            if routing.audience == "professor" and keys:
                assert keys[0] == "professor/inbox", event.event
            if (
                event.event != "pings.channel_failed"
                or event.data["audience"] == "owner"
            ):
                assert "professor/slack" not in keys and "professor/email" not in keys


def test_a_failed_sendmail_raises_the_channel_failed_event(env):
    p = env.pinger(env.config(audiences={"professor": Channels(normal=["slack"], urgent=["slack"]), "owner": Channels(normal=[], urgent=["email"])}, batch_minutes=1))  # fmt: skip
    (env.mail_dir / "fail").write_text("")
    env.ev("lab.paused", "lab", "usage ceiling")
    for _ in range(3):
        p.step()
        env.clock.advance(180)
    assert p.answers["owner/email"] == "sendmail exit 75"
    assert [e["data"] for e in env.journal("pings.channel_failed")] == [{"audience": "owner", "channel": "email"}]  # fmt: skip


def test_the_check_sends_one_marked_event_for_each_audience_and_urgency(env):
    p = env.pinger(two_audiences(env))
    lines, ok = p.send_check()
    assert ok and len(lines) == 4
    assert lines[0].startswith(
        "professor normal (report.accepted_by_postdoc): professor/slack HTTP 200"
    )
    assert lines[1].startswith("professor urgent (approval.needed): professor/slack HTTP 200; professor/email sendmail exit 0")  # fmt: skip
    assert lines[2].startswith(
        "owner normal (agent.policy_refusals): owner/email sendmail exit 0"
    )
    assert lines[3].startswith("owner urgent (problem.opening_waits): owner/email sendmail exit 0; owner/slack HTTP 200")  # fmt: skip
    assert (
        len(env.mails()) == 3 and len(env.texts()) == 3
    )  # one send for each channel of each event: no two events share a message
    assert all("[ping-check]" in t for t in env.texts()) and all("[ping-check]" in m.get_content() for m in env.mails())  # fmt: skip
    assert not any(
        env.slack.url in line or "owner@example.org" in line for line in lines
    )


def test_the_check_names_the_inbox_file_then_deletes_it_and_leaves_real_ones(env):
    p = env.pinger(env.standin_config(), standin=True)
    env.ev(
        "approval.needed", "AR-0001", "a real event"
    )  # seq 1: file 0000000001-approval.needed.json
    p.step()
    lines, ok = p.send_check()
    assert (
        ok and "professor/inbox wrote 1000000001-" in lines[0]
    )  # the answer names the file
    assert [f.name for f in env.inbox.glob("*.json")] == [
        "0000000001-approval.needed.json"
    ]  # no check file stays: it would sort as the newest ping and wake the stand-in
    assert lines[2].startswith("owner normal") and "owner/slack HTTP 200" in lines[2]


def test_the_check_fails_when_a_configured_channel_is_never_exercised(env):
    """Every event routed non-urgent: owner.urgent (slack) is configured but nothing is sent on it."""
    cfg = env.config(
        audiences={"professor": Channels(normal=["email"], urgent=["email"]), "owner": Channels(normal=["email"], urgent=["slack"])},
        routes={name: {"urgent": False} for name in EVENTS},
    )  # fmt: skip
    lines, ok = env.pinger(cfg).send_check()
    assert not ok and "owner/slack: not exercised" in lines


def test_a_failed_send_logs_the_oserror_without_the_file_name(env, caplog):
    p = env.pinger(env.config(), sendmail=str(env.sendmail.parent / "no-such-sendmail"))
    env.ev("approval.needed", "AR-0001", "x")
    p.step()
    assert (
        p.answers["professor/email"]
        == "FileNotFoundError: No such file or directory (errno 2)"
    )
    assert (
        "no-such-sendmail" not in caplog.text and "owner@example.org" not in caplog.text
    )


def test_the_check_reports_each_failed_send_with_its_answer_only(env):
    p = env.pinger(two_audiences(env))
    env.slack.reply = (404, "no_service")
    (env.mail_dir / "fail").write_text("")
    lines, ok = p.send_check()
    text = "\n".join(lines)
    assert not ok and "professor/slack Slack answered 404 FAILED" in text and "owner/email sendmail exit 75 FAILED" in text  # fmt: skip
    assert env.slack.url not in text and "owner@example.org" not in text


def test_the_check_says_when_no_event_goes_to_an_audience_and_urgency(env):
    cfg = env.standin_config(routes={name: {"urgent": False} for name in EVENTS})
    lines, _ = env.pinger(cfg, standin=True).send_check()
    assert "professor urgent: no event of the route table goes there" in lines
    assert "owner urgent: no event of the route table goes there" in lines


def test_undelivered_lists_the_events_a_channel_of_their_route_has_not_got(env):
    p = env.pinger(env.config(batch_minutes=1))
    sent = env.log.path.with_name("pings_sent.json")
    assert (
        p.undelivered(env.log.path, sent) == []
    )  # nothing in the journal, no cursor file
    env.ev("approval.needed", "AR-0001", "please decide")
    env.ev("trial.state", "T-000001", "journal only")
    assert len(p.undelivered(env.log.path, sent)) == 2  # not sent yet: slack and email
    (env.mail_dir / "fail").write_text("")
    p.step()
    assert p.undelivered(env.log.path, sent) == ["approval.needed (seq 1) not delivered on professor/email"]  # fmt: skip
    (env.mail_dir / "fail").unlink()
    env.clock.advance(120)
    p.step()
    assert p.undelivered(env.log.path, sent) == []
    with env.log.path.open("ab") as journal:
        journal.write(b'{"unfinished')  # a line being written, and one that is no event
    assert p.undelivered(env.log.path, sent) == []


def test_ping_check_prints_channels_and_answers_never_the_webhook_or_the_address(
    env, lab, monkeypatch, capsys, caplog
):
    """The command on a stand-in lab built on the fakes: route table, four sends, no secret in any output, the lab's journal untouched."""
    import yaml
    from autoresearch.lab_manager import main

    lab.write_config()
    config = yaml.safe_load((lab.private / "lab.yaml").read_text())
    config["lab"]["professor"] = "stand_in"
    config["pings"] = {
        "slack": True,
        "audiences": {
            "professor": {"normal": ["inbox"], "urgent": ["inbox"]},
            "owner": {"normal": ["slack"], "urgent": ["slack", "email"]},
        },
    }
    (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))
    site = lab.private.parent / "sites" / "test.yaml"
    site_config = yaml.safe_load(site.read_text())
    site_config["mail"] = {"sendmail": str(env.sendmail), "owner": "owner@example.org"}
    site.write_text(yaml.safe_dump(site_config))
    webhook = lab.private / "secrets" / "slack_webhook"
    webhook.write_text(env.slack.url + "\n")
    webhook.chmod(0o600)
    caplog.set_level("INFO")
    with pytest.raises(SystemExit) as stopped:
        main(["ping-check", str(lab.private)])
    out = capsys.readouterr()
    assert stopped.value.code == 0
    assert "  approval.needed: professor, urgent, professor/inbox" in out.out
    assert (
        "  lab.idle: professor, urgent, professor/inbox owner/slack owner/email"
        in out.out
    )
    assert (
        "  owner urgent (problem.opening_waits): owner/slack HTTP 200; owner/email sendmail exit 0"
        in out.out
    )
    assert "ping sent on owner/slack: HTTP 200" in caplog.text and "ping sent on professor/inbox: wrote 1000000" in caplog.text  # fmt: skip
    shown = out.out + out.err + caplog.text
    assert env.slack.url not in shown and "owner@example.org" not in shown and "/services/" not in shown  # fmt: skip
    assert len(env.texts()) == 2 and not list(
        (lab.scratch / "standin" / "inbox").glob("*.json")
    )
    assert not (lab.state / "events.jsonl").exists() and not (lab.state / "pings_sent.json").exists()  # fmt: skip


def test_ping_check_refuses_a_lab_without_pings_and_hides_a_bad_address(
    env, lab, capsys
):
    import yaml
    from autoresearch.lab_manager import main

    lab.write_config()
    with pytest.raises(SystemExit, match="no pings section"):
        main(["ping-check", str(lab.private)])
    config = yaml.safe_load((lab.private / "lab.yaml").read_text())
    config["pings"] = {"slack": False, "audiences": {a: {"normal": ["email"], "urgent": ["email"]} for a in ("professor", "owner")}}  # fmt: skip
    (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))
    site = lab.private.parent / "sites" / "test.yaml"
    site_config = yaml.safe_load(site.read_text())
    site_config["mail"] = {
        "sendmail": str(env.sendmail),
        "owner": "bad address@example.org",
    }
    site.write_text(yaml.safe_dump(site_config))
    with pytest.raises(SystemExit) as stopped:
        main(["ping-check", str(lab.private)])
    assert "not a plain mail address" in str(stopped.value) and "bad address" not in str(stopped.value)  # fmt: skip
