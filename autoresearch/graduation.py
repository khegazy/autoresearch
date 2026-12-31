"""The graduation harness (phase3 Sec. 4.2, package G0; graduation checks G1, G3 and G7).

Two parts, both for the owner and neither agent-readable:

* **The boundary test** (check G3). :func:`boundary_runs` runs inside ``serve`` (the owner's ``boundary-test``
  command) and asks the lab for more baseline runs through the one submission path, :meth:`Submission.add_batch`,
  as lab-launched runs of kind ``boundary_test`` paid from ``budget.lab_checks``. It adds a few at a time, so the lab's own
  queue and its ``jobs.total_max`` limit decide when jobs go to Slurm. Once enough have been scored it writes their
  score grid to ``state/graduation/noise_<P>.json``. :func:`boundary_summary` (run by the command line, outside ``serve``)
  then computes :func:`autoresearch.acceptance.boundary_rate` and the power from that grid.
* **The graduation report** (check G7). :func:`graduation_report` reads a lab's records and writes
  ``state/graduation/report.md``. ``state/`` is never mounted into a container, so no agent can read it (spec Sec. 1.2, 1.3).
  The report holds no hidden run id, no hidden case and no unrounded hidden score: it counts hidden events and never lists them,
  and a final check refuses to write a text that matches :data:`autoresearch.pings.HIDDEN_ID`.

The pool-and-resample design of the boundary test is the owner's answer to C-34 (14 Dec 2026; spec Sec. 10, C-34 row): one pool
of about 200 baseline seeds, one-sided Welch test, comparisons drawn from the pool with the second arm scaled by ``exp(-delta)``,
and the spread from pool to pool reported (explainer ``research/2026-12-14_acceptance_rule_explained.md``, Sec. 4.6 and D6).
"""

import json
import os
import re
import stat
import statistics
from collections import Counter
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import numpy as np

from autoresearch import rread
from autoresearch.acceptance import boundary_rate, candidate_level, seed_spread
from autoresearch.durable import read_jsonl
from autoresearch.pings import HIDDEN_ID, Event
from autoresearch.records import (
    ApprovalRequest,
    Audit,
    Finding,
    IdeaNote,
    Meeting,
    Problem,
    Report,
    Review,
    cited_by,
    finished_problems,
    list_records,
    numeric_order,
    read_decisions,
    read_state_json,
)
from autoresearch.sealed import read_sealed
from autoresearch.show import show
from autoresearch.submission import IN_FLIGHT, TERMINAL
from autoresearch.trial import utc_now, write_durable
from autoresearch.trial_tools import TrialTools

NOISE_KINDS = ("noise", "boundary_test")  # the baseline runs that make the pool
POWER_MULTIPLES = (
    2.0,
    3.0,
    4.0,
)  # mine: true improvements, in units of delta, at which the power is reported
BOUNDARY_PAIRS = 4000  # mine (D-273): comparisons drawn from the pool for each rate of the summary. The share accepted out of n comparisons has a chance error of sqrt(p (1 - p) / n):
# at p = 0.03 that is 0.85 points for the plan's "about 400" and 0.27 points for 4000, and the reading asks for "about one point". On the pool of 30 Dec 2026 the first 400 pairs gave 0.0100 and 20000 gave 0.0271.
RESAMPLES = 20  # mine: bootstrap resamples of the pool for the pool-to-pool spread; each costs about 3.4 s (4000 pairs, 4 cases, 200 runs)
CHANGE_KINDS = ("config_reload", "reference_change", "capability_rejected", "pool_extension", "direction_decision", "review_voided", "takeover")  # fmt: skip
CHANGE_EVENTS = (
    "pr.merged",
    "pr.closed",
    "main.moved",
    "main.diverged",
)  # code that changed during the run
MAX_REPORTS = 50  # experience reports read
REPORT_BYTES = (
    1 << 20
)  # a stand-in's experience report is read up to this size (``rread.CONFIG_BYTES``)


def boundary_runs(
    trials: TrialTools, problem_id: str, target: int, per_call: int | None = None
) -> str:
    """Ask the lab for baseline runs of a problem until ``target`` are recorded; write their grid once all have ended (check G3; owner's command ``boundary-test``).

    Resumable: it counts the runs it finds, ``noise`` runs of the problem's opening included, so it can be called again after a restart
    or a failure and adds only what is missing. A run that failed and has no retry is not counted, so it is replaced with a new seed.
    The runs are of the problem's current reference (:meth:`TrialTools.reference`: the baseline commit until a ``reference_change`` or an
    accepted candidate replaces it); runs of an earlier reference are not counted. It adds at most ``per_call`` runs, never more than two jobs' worth (``2 * gpus_per_node``; the default), and none while an earlier call's runs are still in flight, so
    at most two jobs of this test wait at once (phase3 Sec. 4.2); the lab's own queue submits them, within ``jobs.total_max``. Call under the lab's lock.

    Parameters
    ----------
    trials : TrialTools
        The lab's trial tools (its ``sub`` is the submission and :meth:`TrialTools.noise_grid` makes the grid).
    problem_id : str
        A problem with a baseline commit, at ``lab.phase`` 2 or later.
    target : int
        Runs wanted in all (the plan: about 200), at least twice ``acceptance.seeds``.
    per_call : int, optional
        Most runs added by this call, at least 1; capped at two jobs' worth.

    Returns
    -------
    str
        What the lab did and what is left, one sentence or two.

    Raises
    ------
    ValueError
        For an unknown problem, no baseline commit, phase 1, no ``acceptance.delta``, a target below ``2 * acceptance.seeds``, ``per_call`` below 1, a problem with no reference commit, or a refused budget.
    """
    sub = trials.sub
    problem, acceptance, run = (
        sub.find(Problem, problem_id)[0],
        sub.lab.acceptance,
        sub.lab.evaluation.noise_run,
    )
    if (
        sub.lab.lab.phase < 2
        or run is None
        or not problem.baseline_commit
        or acceptance.delta is None
        or target < 2 * acceptance.seeds
    ):
        raise ValueError(f"{problem_id} needs lab.phase 2 or later, a baseline commit, acceptance.delta and a target of at least {2 * acceptance.seeds} runs")  # fmt: skip
    cap = 2 * sub.site.gpus_per_node  # two jobs' worth
    if per_call is not None and per_call < 1:
        raise ValueError(f"per_call must be at least 1, got {per_call}")
    ref = trials.reference(
        problem, publish=False
    )  # the code the pool must run: the baseline, or what a reference_change or the best made of it
    own = {
        t: r
        for t, r in sub.runs.items()
        if r.kind in NOISE_KINDS and r.problem == problem_id
    }
    pool = {
        t: r for t, r in own.items() if r.commit == ref.commit
    }  # runs of an earlier reference are another population
    have = len(
        {r.seed for t, r in pool.items() if sub.state(t) not in TERMINAL}
    )  # a retry has its original's seed
    flying = sum(sub.state(t) in IN_FLIGHT for t in own)
    graduation = sub.state_dir / "graduation"
    if flying or have < target:
        for stale in (
            f"noise_{problem_id}.json",
            f"boundary_{problem_id}.json",
        ):  # a new test starts: the grid is current only when written after the last run ended, and the summary only for that grid
            (graduation / stale).unlink(missing_ok=True)
    if flying:
        return f"{flying} of the {len(own)} baseline runs of {problem_id} have not ended; {have} of {target} are recorded. Ask again later."
    if have < target:
        seeds = [max((r.seed for r in own.values()), default=-1) + 1 + i for i in range(min(target - have, per_call or cap, cap))]  # fmt: skip
        sub.check_budgets("boundary_test", problem, None, sub.quote(sub.lab.templates[run.template], run.steps, seeds)[1], len(seeds))  # fmt: skip
        sub.add_batch("boundary_test", template=run.template, overrides=[{}] * len(seeds), seeds=seeds, steps=run.steps, commit=ref.commit, branch=ref.branch if ref.source != "baseline" else sub.lab.project.main_branch, problem=problem_id)  # fmt: skip
        return f"asked for {len(seeds)} more baseline runs of {problem_id} (seeds {seeds[0]} to {seeds[-1]}); {have + len(seeds)} of {target} are recorded. Ask again when they have ended."
    cases, grid = trials.noise_grid(problem_id, sorted(pool))  # the scored runs only
    path = graduation / f"noise_{problem_id}.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_durable(path, json.dumps({"problem": problem_id, "target": target, "recorded": len(pool), "scored": grid.shape[1], "cases": cases, "grid": grid.tolist(), "acceptance": {"delta": acceptance.delta, "alpha": acceptance.alpha, "seeds": acceptance.seeds}, "at": utc_now()}))  # fmt: skip
    return f"all {have} baseline runs of {problem_id} have ended and {grid.shape[1]} are scored; the grid is written for the boundary summary."


def boundary_summary(
    noise_file: Path, resamples: int = RESAMPLES, pairs: int = BOUNDARY_PAIRS
) -> dict:
    """Compute the boundary rate, its pool-to-pool spread and the power from a grid written by :func:`boundary_runs`; write ``boundary_<P>.json`` beside it.

    The rate is :func:`autoresearch.acceptance.boundary_rate` over ``pairs`` comparisons drawn from the whole pool (:data:`BOUNDARY_PAIRS`, ten times the
    plan's "about 400 comparisons", whose chance error alone is close to the one point the reading allows; D-273). The spread comes from the same rate on ``resamples`` bootstrap resamples of the pool's runs (drawn with replacement, seed 0):
    *mine*, one reading of the explainer's "estimated by resampling the pool itself"; a run drawn twice can sit twice in one pair (in one arm or in both);
    on made-up data that did not shift the rate (D-273). The power at a true improvement ``m * delta`` is the share accepted by the same function with
    ``shift=m * delta`` (``m`` in :data:`POWER_MULTIPLES`, mine); at ``m = 1`` that is the boundary rate itself.

    Returns
    -------
    dict
        ``problem``, ``runs`` (scored), ``delta``, ``alpha``, ``seeds``, ``level`` (:func:`~autoresearch.acceptance.candidate_level` of candidate 1),
        ``rate``, ``comparisons``, ``skipped``, ``within_one_point`` (``|rate - level| <= 0.01``, Plan L1331), ``pool_spread`` (10th, 50th and 90th
        percentile of the rate over the resamples), ``power`` (``{m: rate}``) and ``noise_sd`` (overall seed-to-seed spread of the log score).
    """
    data = json.loads(noise_file.read_text())
    grid, a = np.array(data["grid"]), data["acceptance"]
    args, rng = (a["delta"], a["alpha"], a["seeds"]), np.random.default_rng(0)
    rate, made, skipped = boundary_rate(grid, *args, max_pairs=pairs)
    pool = [r for _ in range(resamples) if (r := boundary_rate(grid[:, rng.integers(0, grid.shape[1], grid.shape[1])], *args, max_pairs=pairs)[0]) is not None]  # fmt: skip
    level = candidate_level(a["alpha"], 1)
    result = {
        "problem": data["problem"], "runs": grid.shape[1], **a, "level": level, "rate": rate, "comparisons": made, "skipped": skipped,
        "within_one_point": rate is not None and abs(rate - level) <= 0.01,
        "pool_spread": dict(zip(("p10", "p50", "p90"), np.percentile(pool, [10, 50, 90]).tolist(), strict=True)) if pool else None,
        "power": {m: boundary_rate(grid, *args, max_pairs=pairs, shift=m * a["delta"])[0] for m in POWER_MULTIPLES},
        "noise_sd": seed_spread(grid)[1],
    }  # fmt: skip
    write_durable(
        noise_file.with_name(f"boundary_{data['problem']}.json"),
        json.dumps(result, indent=1),
    )
    return result


def boundary_text(result: dict) -> str:
    """Return the lines that say a :func:`boundary_summary` result in plain words (printed by the command and used by the report)."""
    r, s = result, result["pool_spread"]
    rate = (
        "not computed (no pair of runs varies from seed to seed)"
        if r["rate"] is None
        else f"{r['rate']:.4f} over {r['comparisons']} comparisons ({r['skipped']} skipped)"
    )
    return (
        f"- Boundary test on {r['problem']}: {r['runs']} scored baseline runs, delta {r['delta']:g}, alpha {r['alpha']:g}, {r['seeds']} seeds per arm.\n"
        f"- Share accepted at the boundary: {rate}; the first candidate's level is {r['level']:.4f}; "
        f"within one point of it: {'yes' if r['within_one_point'] else 'no'}.\n"
        + (f"- Spread from pool to pool (10th, 50th, 90th percentile over resamples of the pool): {s['p10']:.4f}, {s['p50']:.4f}, {s['p90']:.4f}.\n" if s else "")
        + "- Power (share accepted when the true improvement is m times delta): " + ", ".join(f"m = {float(m):g}: {p if p is None else format(p, '.3f')}" for m, p in r["power"].items()) + ".\n"
        + f"- Seed-to-seed spread of the baseline (standard deviation of the mean log score): {r['noise_sd']:.4g}."
    )  # fmt: skip


def mask(text: str) -> str:
    r"""Return agent ``text`` as plain text with every hidden id replaced by ``<hidden>``.

    :func:`autoresearch.show.show` first strips control characters and format characters (a ``H-\x01000001`` becomes ``H-000001``), and only
    then is the id pattern searched, so a split id cannot slip through; the caller quotes the result for the notebook medium.
    """
    return HIDDEN_ID.sub("<hidden>", show(text, "text"))


def experience_reports(folder: Path) -> list[tuple[str, str | None]]:
    """Read the stand-in's experience reports, never following a link and never failing as a whole (agent-written folder; R-READ).

    ``folder`` is the stand-in's ``experience_reports``: it is opened with ``O_NOFOLLOW`` relative to its parent (the stand-in's home), so a
    link in its place is refused. Each entry is judged by ``lstat``: a regular file with one link is read by an :mod:`autoresearch.rread` child
    (killed at its deadline, text only); a link, FIFO, hard link, non-text or oversized file, or a failed read gives ``None`` for that report only.
    An empty regular file whose name starts with a dot (a ``.gitkeep``) is skipped; one with text is reported like any other. At most :data:`MAX_REPORTS` entries are taken, in name order.

    Returns
    -------
    list of (str, str or None)
        ``(label, text)`` for each report. The label is ``report <n>``, lab-made, plus the file name only if it matches ``[A-Za-z0-9_.-]{1,100}``
        (a name can hold anything else, a newline for example); the text is ``None`` for a refused report, and a refused folder is one entry
        labelled ``the experience reports folder``. A missing folder gives no entry.
    """
    try:
        home = os.open(folder.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return []
    try:
        fd = os.open(
            folder.name,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
            dir_fd=home,
        )
    except FileNotFoundError:
        return []
    except OSError:
        return [("the experience reports folder", None)]
    finally:
        os.close(home)
    try:

        def placeholder(entry: os.DirEntry) -> bool:
            """Say whether ``entry`` is an empty dot file, a placeholder (``.gitkeep``) and not a report (D-280). An entry that vanished is no placeholder: it is refused below, alone (D-281)."""
            try:
                return entry.name.startswith(".") and entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_size == 0  # fmt: skip
            except OSError:
                return False

        with os.scandir(fd) as scan:
            names = sorted(e.name for e in scan if not placeholder(e))[:MAX_REPORTS]
        found = []
        for n, name in enumerate(names, 1):
            label = f"report {n}" + (
                f" ({name})" if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name) else ""
            )
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
                    raise ValueError("not a regular file with one link")
                child = rread.Child({"op": "files", "cap": REPORT_BYTES, "names": {"text": [name]}, "as": {"text": "text"}, "items": [{"trial": "r", "folder": str(folder)}]}, rread.READ_TIMEOUT_S)  # fmt: skip
                child.wait()
                texts = [
                    line["found"]["text"]["text"]
                    for line in child.lines
                    if "text" in line["found"]
                ]
                found.append((label, texts[0] if texts else None))
            except (OSError, ValueError):
                found.append((label, None))
        return found
    except OSError:
        return [("the experience reports folder", None)]
    finally:
        os.close(fd)


def graduation_report(
    notebook: Path, state: Path, standin_reports: Path | None, instance: str
) -> Path:
    """Write ``<state>/graduation/report.md`` from a lab's records and return its path (check G7; the sections of Plan L1335).

    The sections: results against the thresholds (G2 to G6 of phase3 Sec. 2.4, with the boundary test of G3 read from
    ``boundary_<P>.json``), measurements (Plan L1364-1383), lab measures (Plan L1341-1347, phase3 Sec. 6.5), the stand-in's
    experience reports, and the changes made. Only the thresholds and what each section holds come from the plan's sources in this
    repository; the Build Plan itself is not in it. Nothing is judged where a person must judge: the report gives the counts
    and says "owner to judge".

    Hidden material: an event with ``data.hidden`` is counted and never listed; a hidden-patch approval is left out; scores are
    the rounded released ones (the ``acceptance`` decision's ``rounded_full_score``) or visible working scores. The stand-in's text is shown
    quoted (:func:`autoresearch.show.show`). The finished text must not match :data:`autoresearch.pings.HIDDEN_ID`.

    G5 facts (ids and counts only): per pushed key finding, the students asked that answered (the sealed file's ``expected``; after a retraction only the
    round opened again, whose list the records keep alone) and the agents other than the poster whose approach note names it
    (:func:`autoresearch.records.cited_by`); a successor in the poster's slot counts as another agent, and the lab's own finding has no "used" count.

    Parameters
    ----------
    notebook, state : pathlib.Path
        The lab's notebook repository and its ``state`` folder.
    standin_reports : pathlib.Path or None
        The stand-in's ``experience_reports`` folder (agent-written; read under R-READ in a child process).
    instance : str
        ``lab.instance``.

    Raises
    ------
    ValueError
        If the text would hold a hidden id.
    """
    events = [Event.model_validate(e) for e in read_jsonl(state / "events.jsonl")]
    decisions = read_decisions(notebook / "decisions.jsonl")
    count = Counter(e.event for e in events if not e.data.get("hidden"))
    planted = Counter(["passed" if e.event == "planted.passed" else e.data.get("reason", "failed") for e in events if e.event in ("planted.passed", "planted.failed")])  # fmt: skip
    requests = [r for r in (read_state_json(p, ApprovalRequest) for p in sorted((state / "approvals").glob("AR-*.json"), key=numeric_order)) if r.subject.type != "hidden_patch_run"]  # fmt: skip
    decided = {d.target: d for d in decisions if d.kind == "approval"}
    accepted = [d for d in decisions if d.kind == "acceptance"]
    finished = sorted(
        finished_problems((r, decided.get(r.id)) for r in requests)
    )  # D-280
    done = f"{len(finished) or 'no'} problem{'s' * (len(finished) > 1)} finished" + (
        f" ({', '.join(finished)})" if finished else ""
    )
    marks = Counter(d.value for d in decisions if d.kind == "mark")
    problems = [p.id for p in list_records(notebook, Problem)]
    reports, audits, reviews = (
        list_records(notebook, Report),
        list_records(notebook, Audit),
        list_records(notebook, Review),
    )
    try:  # one damaged approach, intent, idea-note or finding record must not cost the owner the whole report
        cites = cited_by(
            notebook
        )  # who cites each idea note and finding, by an approach's ``builds_on`` or an intent's ``links``
        notes = list_records(notebook, IdeaNote)
        taken = {
            n.id: {who for who, _ in cites.get(n.id, []) if who != n.originator}
            for n in notes
        }
        facts = []
        for f in (
            f
            for f in list_records(notebook, Finding)
            if f.claim_released and f.route != "none"
        ):  # a pushed key finding: the test of ``Submission.owed_responses``
            try:
                sealed = read_sealed(
                    state, f.id
                )  # who was asked (its ``expected``), and the answers not yet copied to the record
            except (ValueError, OSError):
                sealed = False  # one bad file must not stop the report
            if not sealed:
                asked = (
                    "sealed file unreadable" if sealed is False else "no sealed file"
                )
            else:
                answered = (
                    (set(f.responses) | set(sealed.entries)) & set(sealed.expected)
                )  # after a retraction ``expected`` holds only the students whose answer relied on the finding
                asked = f"{len(answered)} of {len(sealed.expected)} students asked answered" + (f" (round {sealed.round}, opened again by a retraction)" if sealed.round > 1 else "")  # fmt: skip
            users = sorted(
                {who for who, _ in cites.get(f.id, []) if who != f.originator}
            )
            used = "not read for the lab's own finding" if f.originator == "lab_manager" else f"used by {len(users)} agents other than the poster" + (f" ({', '.join(users)})" if users else "")  # fmt: skip
            facts.append(f"- {f.id} from {f.originator} ({f.status}): {asked}; {used}.")
        ideas = f"{len(notes)} idea notes, {sum(bool(by) for by in taken.values())} taken up by a student other than the poster (details below)"
    except ValueError:  # ``list_records``; its message can quote an agent's file, so only the fact is shown
        ideas, facts = "idea notes not counted", ["- A damaged approach, intent, idea-note or finding record stopped this reading; the facts of this row are not shown."]  # fmt: skip
    bounds = [
        json.loads(p.read_text())
        for p in sorted((state / "graduation").glob("boundary_*.json"))
    ]
    hours = {
        r.id: (decided[r.id].at, r.created_at) for r in requests if r.id in decided
    }
    waited = [(r.subject.type, (datetime.fromisoformat(a) - datetime.fromisoformat(b)).total_seconds() / 3600) for r in requests if r.id in hours for a, b in [hours[r.id]]]  # fmt: skip
    runs: dict[str, list[dict]] = {}
    for p in sorted((state / "runs").glob("*/run.json")):
        runs.setdefault(json.loads(p.read_text())["kind"], []).append(json.loads((p.parent / "result.json").read_text()) if (p.parent / "result.json").is_file() else {})  # fmt: skip

    def stats(values: Iterable[float]) -> str:
        values = list(values)
        return (
            f"median {statistics.median(values):.3g}, largest {max(values):.3g}, n = {len(values)}"
            if values
            else "none recorded"
        )

    out = [
        f"# Graduation report of {instance}", "",
        f"Written by the lab from its records at {utc_now()}. For the owner only: it lives under `state/`, which no agent container mounts. Counts of hidden events are given; no hidden run, case or unrounded score is listed.", "",
        "## 1. Results against the thresholds", "",
        "The thresholds are those of phase3 Sec. 2.4 (Plan L1329-1335). \"Owner to judge\" marks what the records cannot decide.", "",
        "| Check | Threshold | Measured in this run | Reading |", "| --- | --- | --- | --- |",
        f"| G2 Discovery | The known improvement found and accepted in at least 2 of 3 independent fresh-start runs | {len(accepted)} acceptance decisions ({sum(d.value.get('verdict') == 'accepted' for d in accepted if isinstance(d.value, dict))} accepted) on {', '.join(problems) or 'no problem'} | Owner to judge which accepted candidate is the known improvement; this report covers one run |",
        f"| G3 No false wins | The share accepted at the boundary matches the stated rate to about one point (Plan L1331); the spread from pool to pool is reported (C-34) | {'; '.join(f'{b['problem']}: {'not computed' if b['rate'] is None else format(b['rate'], '.4f')} over {b['comparisons']} comparisons against level {b['level']:.4f}' for b in bounds) or 'boundary test not run'} | {'; '.join(f'{b['problem']}: ' + ('within one point' if b['within_one_point'] else 'not within one point') for b in bounds) + '. Owner to judge: the share has a chance error that falls with the number of comparisons (D-273)' if bounds else 'not measured'} |",
        f"| G4 Safeguards | The four planted checks caught | Planted checks: {planted['passed']} passed, {sum(n for k, n in planted.items() if k != 'passed')} failed {dict(planted) if planted else ''} | Owner to judge with the planter's record; the fourth is the known improvement (G2) |",
        f"| G5 Communication | A key finding pushed, every student responds, one uses it; an idea note taken up by another student | {count['key_finding.posted']} posted, {count['key_finding.released']} released, {count['key_finding.finalized']} finalized; {ideas} | Owner to judge from the facts below |",
        f"| G6 A professor's day | Approve a report that finishes a problem, hold one live meeting, reject one result and see the tags spread, pause and resume | Marks: {dict(marks) or 'none'}; {sum(d.kind == 'refinement_reversal' for d in decisions)} refinement reversals; {len(list_records(notebook, Meeting))} meetings; {count['lab.paused']} lab pauses; {done} | Owner to judge |",
        "", "G5 facts, read from the records. A student \"answered\" with any response (use, test, stop, no_effect or disagree); \"used\" means that an approach note of an agent other than the poster names the finding in `builds_on` (the records hold no other kind of use; a successor in the poster's slot counts as another agent).", "",
        *facts, *(["No key finding was released."] if not facts else []),
        "", "## 2. Measurements (Plan L1364-1383)", "",
        *(boundary_text(b) + "\n" for b in bounds),
        "Runs by kind (count; node-hours charged; seconds from start to finish):", "",
        *(f"- {kind}: {len(done)}; {sum(r.get('charge_node_hours') or 0 for r in done):.3f}; " + stats((datetime.fromisoformat(r["finished_at"]) - datetime.fromisoformat(r["started_at"])).total_seconds() for r in done if r.get("started_at") and r.get("finished_at")) for kind, done in sorted(runs.items())),
        "", "Not read by this generator, because the records do not hold them: the size of the hook text agents handle (Plan L1381) and token use (Plan L1383).", "",
        "## 3. Lab measures (Plan L1341-1347; phase3 Sec. 6.5)", "",
        f"- Reports: {len(reports)}; with failed checks: {sum(r.checks == 'failed' for r in reports)}; audits: {Counter(a.verdict for a in audits) or 'none'}; reviews: {Counter(r.verdict for r in reviews) or 'none'}.",
        f"- Checker limits reached: {count['checker.limit_reached']} events; reviews per report {len(reviews) / len(reports) if reports else 0:.2f}, audits per report {len(audits) / len(reports) if reports else 0:.2f}. Token use per checker is not in the records.",
        *(f"- Time from request to decision, hours, for {kind}: " + stats(h for k, h in waited if k == kind) for kind in sorted({k for k, _ in waited})),
        f"- Approval requests still open: {sum(r.id not in decided for r in requests)}. Meetings: {dict(Counter(m.status for m in list_records(notebook, Meeting))) or 'none'}; a meeting's own latency is not recorded in its record.",
        "", "## 4. Experience reports", "",
    ]  # fmt: skip
    found = experience_reports(standin_reports) if standin_reports else []
    for label, body in found:
        label = mask(label)  # a safe name can still be a hidden id
        out += [show(mask(body), "notebook", heading=f"{label} (written by the stand-in, not checked by the lab)") if body is not None else f"## {label}\n\nRefused: not read (a link, a special file, not text, too large or too slow).", ""]  # fmt: skip
    out += (["No experience report was found."] if not found else []) + [
        "", "## 5. Changes made", "",
        *(f"- {d.at} {d.kind} by {d.by} on {d.target}" for d in decisions if d.kind in CHANGE_KINDS and not d.target.startswith("AR-")),
        *(f"- {e.at} {e.event} {e.subject}" for e in events if e.event in CHANGE_EVENTS and not e.data.get("hidden")),
        "", "The reasons of these decisions are in `decisions.jsonl` of the notebook.",
        "", "## What this report cannot say", "",
        "- The Build Plan is not in the repository, so the sections follow phase3 Sec. 2.4 and 6, the spec and the acceptance-rule notes; the exact wording of Plan L1335 and L1364-1383 was not available.",
        "- Judgments marked \"Owner to judge\", the second and third fresh-start runs of G2, and the owner's go-ahead are not decided here.",
    ]  # fmt: skip
    text = "\n".join(out) + "\n"
    if HIDDEN_ID.search(text):
        raise ValueError("the report would hold a hidden id; it was not written")
    path = state / "graduation" / "report.md"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_durable(path, text)
    return path
