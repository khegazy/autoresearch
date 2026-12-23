"""Adversarial review of package Z5 (the phase 2 hidden-material sweep and the phase 2 self-check), with a fresh context.

Each test below first showed a defect the review found (it was marked ``xfail(strict=True)`` until the fix, as package Z5's
third round did); all pass now and the marks are removed. The tests that were never marked are coverage the sweep lacked.

Sweep (``tests/test_hidden_material_phase2.py``):

1. Its matching is literal: a hidden value is looked for only as ``.8g`` and ``.6g`` text, so the 4-figure form the lab itself
   prints hidden values in (``console.fmt``, the owner's hidden-detail page), a 3-figure, scientific or percentage form, and the
   log of a per-case score are not found. ``console.shown_forms`` and ``console.typed_hidden_number`` already recognise these.
2. The digest it searches is empty: the journal and decision log are stamped with the wall clock and the digest period with the
   lab's fake clock (22 Dec 2026), so no event, verdict, intent or finding of the lab falls in it, and ``candidates`` is ``[]``.
3. It never reads the ``session_start`` catch-up text (spec Sec. 3.4 names the catch-up messages) or the stand-in's inbox.
4. A third of its tool places are argument refusals (``Field required``): the read tools that take an id are never called with one.

Self-check (``autoresearch/selfcheck.py``):

5. A failing planted-methods or settings line prints file content (a pydantic error echoes its input), though the docs say it never does.
6. A token file inside a ``secrets`` folder that is a link passes: ``check_private`` uses ``lstat`` on the last component only.
7. A case set whose overrides Hydra cannot take (a list) passes as complete; the run's overrides are refused later.
8. The run guide lists ``PASS``, ``FAIL`` and ``MISSING`` but not ``NOTE``, the status an absent methods file now gets.

Every name and number is made up; no file of a real lab is read.
"""

from __future__ import annotations

import math
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from autoresearch import console, pings
from autoresearch.digest import write_digest
from autoresearch.records import Digest, list_records
from autoresearch.selfcheck import self_check
from autoresearch.trial import override_arg

from test_baseline import crafted_child  # noqa: F401  (autouse there)
from test_checkers import make_rig  # noqa: F401  (a fixture)
from test_hidden_material_phase2 import (  # noqa: F401  (world is a fixture)
    lab_digest,
    leaks,
    readable,
    release,
    world,
)
from test_selfcheck import github, lines, phase2, ready  # noqa: F401  (fixtures)

REPO = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ 1. the sweep's matching is literal


def test_the_sweep_finds_the_hidden_values_of_the_owners_hidden_detail_page_with_ids_removed(
    world,  # noqa: F811
    tmp_path,
):
    """The owner's ``/hidden/<C-id>`` page is exactly the text a leak of the hidden scores would carry. With its run ids removed
    (they are caught by the id rule), its numbers must still be found: the lab's own matcher finds one; the sweep finds none."""
    from test_console import Rig

    release(world)
    owner = Rig(tmp_path / "owner", "professor", lab=world.p)
    assert owner.login().status_code == 303
    page = owner.get("/hidden/C-P-001-01")
    assert page.status_code == 200
    text = pings._HIDDEN_ID.sub("", page.text)
    cells = re.findall(
        r"<td>(-?[0-9][0-9.e+-]*)</td>", text
    )  # every score and statistic of the page
    assert len(cells) > 15 and not [c for c in cells if len(c.strip("-0.")) > 2 and not console.typed_hidden_number(c, world.forms)]  # the sweep holds each of them  # fmt: skip
    assert leaks(world, {"a page holding the hidden-detail page's numbers": text})


@pytest.mark.parametrize(
    "form",
    [
        lambda v: f"{v:.4g}",  # the console's own format, console.fmt
        lambda v: f"{v:.3g}",
        lambda v: f"{v:.4e}",
        lambda v: f"{100 * v:.4g}%",
        lambda v: (
            f"{math.log(v):.6g}"
        ),  # the log score of one run, as the acceptance rule works in logs
    ],
    ids=["4 figures", "3 figures", "scientific", "percentage", "log"],
)
def test_the_sweep_finds_a_hidden_per_case_value_written_in_another_form(world, form):  # noqa: F811
    """A note with one planted run's score in a common form is a leak the sweep must report."""
    value = 0.912345  # PLANTED_SCORE["wrong_pde"] of the sweep's lab, a per-case score of a planted run
    assert value in world.numbers
    note = f"a note: the wrong_pde-like run scored {form(value)} on its case\n".replace("wrong_pde", "other")  # fmt: skip
    assert console.typed_hidden_number(note, console.shown_forms([value, math.log(value)]))  # fmt: skip
    assert leaks(world, {"notebook note": note})


# ------------------------------------------------------------------ 2. the digest the sweep reads is empty


def test_the_digest_the_sweep_searches_holds_the_labs_verdict_and_intent(world):  # noqa: F811
    """The sweep writes its digest as ``write_digest(sub, lambda: [], clock.now() + 1 h)``. The lab's intent and the first
    candidate's released verdict were made before that, so a digest that covers the lab names them."""
    text = lab_digest(world, datetime.now(UTC) + timedelta(seconds=1)).read_text()
    assert "IN-0001" in text and "C-P-001-01" in text
    with pytest.raises(
        AssertionError, match="IN-0001"
    ):  # the control: a digest of a period with nothing in it fails the sweep
        lab_digest(world, datetime.now(UTC) + timedelta(hours=1), "IN-0001")


def test_a_digest_over_the_labs_real_period_with_its_candidates_shows_no_hidden_value_or_id(
    world,  # noqa: F811
):
    """Coverage the sweep lacks: the digest over the period the journal's stamps fall in, with the hidden-backed candidates, before and after release."""
    for step in ("before", "after"):
        if step == "after":
            release(world)
        write_digest(world.sub, lambda: world.candidates, datetime.now(UTC) + timedelta(hours=1 if step == "before" else 2))  # fmt: skip
        newest = max(list_records(world.p.notebook, Digest), key=lambda d: d.period.end)
        text = next(p for p in (world.p.notebook / "digests").glob("*") if newest.id in p.name).read_text()  # fmt: skip
        assert step == "after" or (
            "IN-0001" in text and "C-P-001-01" in text
        )  # the first does cover the lab
        assert not leaks(world, {f"digest {step}": text})


# ------------------------------------------------------------------ 3, 4. places the sweep does not read


def test_the_sweep_reads_the_catch_up_text_and_the_standins_inbox(world, tmp_path):  # noqa: F811
    places = readable(world, tmp_path / "places")
    assert any("session_start" in p and "compact" not in p for p in places)
    assert any("inbox" in p for p in places)


def test_the_sweep_calls_the_read_tools_with_real_arguments(world, tmp_path):  # noqa: F811
    places = readable(world, tmp_path / "places")
    refused = {
        p
        for p, t in places.items()
        if "Field required" in t or "not both and not neither" in t
    }
    assert not {p for p in refused if p.split()[1] in ("read_held_finding", "preflight", "similar_idea_notes")}  # fmt: skip


def test_the_read_tools_with_real_arguments_show_no_hidden_value_after_the_release(
    world,  # noqa: F811
):
    """Coverage the sweep lacks: after the release (a key finding exists), the postdoc reads the held findings, both roles run a
    pre-flight on the intent and search the idea notes; nothing hidden comes back."""
    from test_hidden_material_phase2 import POSTDOC, STUDENT

    release(world)
    texts = {}
    for who, agent in (("postdoc", POSTDOC), ("student", STUDENT)):
        texts[f"{who} preflight"] = str(
            world.call(agent, "preflight", intent="IN-0001")
        )
        texts[f"{who} similar"] = str(world.call(agent, "similar_idea_notes", text="a rule for the delta of the acceptance test"))  # fmt: skip
    for path in sorted((world.p.notebook / "findings").glob("*.md")):
        texts[f"postdoc read_held_finding {path.stem}"] = str(world.call(POSTDOC, "read_held_finding", finding=path.stem))  # fmt: skip
    assert not leaks(world, texts)


# ------------------------------------------------------------------ the control, for the places it does not prove


def test_a_hidden_value_in_a_visible_event_is_found_in_the_events_and_the_hooks(
    world,  # noqa: F811
    tmp_path,
):
    """The sweep's control proves four places (a note, the history, a pull request, the messages). A hidden value in a visible
    event's summary must be found in the visible events and in the post_tool news of an agent too."""
    value = world.secrets[0]
    pings.emit(world.p.events, "alert.raised", "AL-0099", f"an alert about {value}", data={"scope": "lab"})  # fmt: skip
    found = leaks(world, readable(world, tmp_path / "leaky"))
    assert ("visible events", value) in found
    assert any(
        place.endswith("hook post_tool") and what == value for place, what in found
    )


# ------------------------------------------------------------------ 5 to 8. the self-check


def test_a_failing_planted_methods_line_prints_no_content_of_the_file(phase2, capsys):  # noqa: F811
    phase2.methods.write_text(yaml.safe_dump({"m1": {"case": "c1", "overrides": {"method": "SECRET-VALUE"}, "expected": {"min": 2, "max": 1}}}))  # fmt: skip
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    out = capsys.readouterr().out
    assert "FAIL    the planted methods load on the case set" in out
    assert "SECRET-VALUE" not in out


def test_github_token_files_in_a_linked_secrets_folder_fail(github, capsys, tmp_path):  # noqa: F811
    elsewhere = (
        tmp_path / "open"
    )  # a folder anyone can list, outside the private repository
    shutil.copytree(github.private / "secrets", elsewhere)
    elsewhere.chmod(0o755)
    shutil.rmtree(github.private / "secrets")
    (github.private / "secrets").symlink_to(elsewhere)
    assert not self_check(github.private, github.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["the GitHub token files are private"] == "FAIL"


def test_a_case_set_whose_overrides_hydra_cannot_take_fails_the_self_check(
    phase2,  # noqa: F811
    capsys,
):
    (phase2.cases / "cases.yaml").write_text(yaml.safe_dump({"c1": {"problem.case": [1, 2]}, "c2": {"problem.case": "c2"}}))  # fmt: skip
    with pytest.raises(ValueError):
        override_arg("problem.case", [1, 2])  # what a run of case c1 is built with
    self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["the hidden case set is complete"] == "FAIL"


def test_the_run_guide_names_the_note_status():
    guide = (REPO / "docs" / "user" / "run.qmd").read_text()
    section = guide[guide.index("{#self-check}") :]
    assert "`NOTE`" in section[: section.index("How it works")]
