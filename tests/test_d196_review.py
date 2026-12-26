"""Adversarial review of D-196: one ``intent.notice`` event for several receivers reaches each of them through the hook."""

from autoresearch.durable import read_jsonl

from test_board import OTHER, PEER, POSTDOC, answers, intent, lab2, news


def test_one_notice_event_for_two_receivers_is_news_for_each_and_not_for_the_author(
    tmp_path,
):
    lab = lab2(tmp_path)
    posted = intent(lab, **OTHER)
    lab.call(lab.agent, "answer_preflight", **answers(posted, problem_answer="addresses"))  # fmt: skip
    [event] = [e for e in read_jsonl(lab.events.path) if e["event"] == "intent.notice"]
    assert isinstance(event["data"]["agent"], list)
    for agent in (POSTDOC, PEER):
        assert f"intent.notice {posted['intent']}" in news(lab, agent), agent.lab_id
    assert "intent.notice" not in news(lab, lab.agent)


def test_a_match_and_an_other_problem_answer_give_the_postdoc_each_notice_once(
    tmp_path,
):
    """The postdoc gets the match summary and the problem notice; the peer only the problem notice; nothing twice."""
    lab = lab2(tmp_path)
    intent(lab, agent=PEER)  # PEER's intent: a match for the author's next one
    lab.call(PEER, "answer_preflight", **answers(intent(lab, agent=PEER, problem="P-002", **OTHER)))  # fmt: skip
    posted = intent(lab)
    got = lab.call(lab.agent, "answer_preflight", **answers(posted, answer="use", problem_answer="informs"))  # fmt: skip
    mine = [e for e in read_jsonl(lab.events.path) if e["event"] == "intent.notice" and e["subject"] == posted["intent"]]  # fmt: skip
    pairs = [(who, e["summary"]) for e in mine for who in e["data"]["agent"]]
    assert len(pairs) == len(set(pairs)), pairs  # no receiver twice for one text
    assert all(len(e["data"]["agent"]) == len(set(e["data"]["agent"])) for e in mine)
    assert set(got["notified"]) == {who for who, _ in pairs}


ORDER = """
import pathlib, sys
sys.path.insert(0, "tests")
from autoresearch.durable import read_jsonl
from test_board import OTHER, answers, intent, lab2
lab = lab2(pathlib.Path(sys.argv[1]))
posted = intent(lab, **OTHER)
lab.call(lab.agent, "answer_preflight", **answers(posted, problem_answer="addresses"))
print([e["data"]["agent"] for e in read_jsonl(lab.events.path) if e["event"] == "intent.notice"])
"""


def test_the_addressees_of_a_notice_are_in_the_same_order_whatever_the_hash_seed(
    tmp_path,
):
    """``{"postdoc", *students_on(p)} - {me}`` is a set: its order, and so ``data.agent``'s, follows ``PYTHONHASHSEED`` (seeds 0 and 1 differ)."""
    import os
    import subprocess
    import sys

    got = {
        subprocess.run(
            [sys.executable, "-c", ORDER, str(tmp_path / str(seed))],
            env={**os.environ, "PYTHONHASHSEED": str(seed)},
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        ).stdout
        for seed in (0, 1)
    }
    assert len(got) == 1, got
