"""Model-based randomized test of package C's coverage rule (D-135, seventh and eighth addenda, D-134 addendum; interface spec Sec. 5.5.3, item 2). Research-grade.

``model`` is an independent, brute-force reading of the rule as the decision log states it in one paragraph; it works on an abstract commit
graph (parents and a tree label per commit) and the reviews in the order they were written. ``play`` draws a random small scenario and drives
the real tools on the rig of ``test_review.rv`` (real git repositories): the lab's ``assign`` (a request with a chosen range and
``recheck_of``) or ``review_of`` (the lab chooses the base and the rechecks), and each reviewer through its own ``submit_checker_trial`` and
``submit_review``. Every scenario lives in its own problem of the rig, with its own root commit as the baseline, so scenarios do not see each
other. The real ``Checkers.coverage`` is compared with the model on every commit: covered commits, failed commits and failed trees.

Readings the model takes where the rule's words leave a choice (the lead ruled on both, D-135 eighth addendum): a pass is sound when its
base is any covered commit, not only a covered head; a pass "builds on" every valid pass that covers its base (not only the first written),
and on the sound failures it rechecks whose head is its base. With that reading every step only grows with the sets it reads, so the greatest
fixed point exists and the iteration from "everything valid" finds it. The generator bases every review where the tools can (the baseline
commit, a passed head below the head, or a failed head for a recheck).

Q-REVIEW-1 (D-134 addendum) adds two things the model reads from the abstract graph alone: the commits a pass vouched for join its cover, and
a commit with one parent and the same code as that parent (equal text, or equal syntax tree: a comment or a bracket is no change) is covered
with the parent, so a cover grows along such edges; the baseline commit's own cover grows the same way (it judges, as a pass that is always
valid). The generator makes such cosmetic commits, asks reviewers to vouch for commits they were assigned, and has the lab ask about several
commits at once.
"""

from __future__ import annotations

import ast
import os
import random
import subprocess
from dataclasses import dataclass, field

import pytest
from autoresearch.lab_tools import Refusal
from autoresearch.records import Approach, Problem, write_record

from test_checkers import git, make_rig  # noqa: F401  (``make_rig`` is a fixture)
from test_review import rv  # noqa: F401  (``rv`` is a fixture)

START = {
    "kind": "request",
    "requested_by": "lab_manager",
    "purpose": "p",
}  # a review the lab starts (``review_of``)


# ------------------------------------------------------------------------------------------------ the model


def ancestors(parents: dict[str, tuple[str, ...]], c: str) -> set[str]:
    """``c`` and all its ancestors in ``parents`` (commit -> its parents)."""
    seen, todo = set(), [c]
    while todo:
        if (a := todo.pop()) not in seen:
            seen.add(a), todo.extend(parents[a])
    return seen


def same_code(a: str, b: str) -> bool:
    """Say whether two texts of ``m.py`` are the same code: equal, or with the same syntax tree (neither may fail to parse)."""
    try:
        return a == b or ast.dump(ast.parse(a)) == ast.dump(ast.parse(b))
    except SyntaxError:
        return False


def model(parents: dict[str, tuple[str, ...]], tree: dict[str, str], content: dict[str, str], baseline: str, reviews: list[dict]) -> tuple[set[str], dict[int, set[str]], dict[int, set[str]]]:  # fmt: skip
    """Return ``(covered, failed commits, failed trees)``, the latter two per failure (its index in ``reviews``), by the rule of D-135,
    seventh addendum, read literally and by brute force.

    ``reviews`` are the written reviews in the order written, each ``{base, head, verdict, asked, recheck_of, vouched}``: ``asked`` is how many
    reviews were written before it was requested, ``recheck_of`` the indices (in ``reviews``) of the failures it rechecks, ``vouched`` the
    commits a pass gave a verdict for. ``content`` is the text of ``m.py`` at each commit.
    """
    # "c or an ancestor of c above the baseline commit"; a review's range is git rev-list base..head
    above = {c: ancestors(parents, c) - ancestors(parents, baseline) for c in parents}
    n = range(len(reviews))
    base, head = [r["base"] for r in reviews], [r["head"] for r in reviews]
    span = [ancestors(parents, head[i]) - ancestors(parents, base[i]) for i in n]
    passes = [i for i in n if reviews[i]["verdict"] == "pass" and head[i] in span[i]]
    fails = [i for i in n if reviews[i]["verdict"] == "fail"]
    rechecks = [[f for f in reviews[i]["recheck_of"] if f in fails and f < i] for i in n]  # failures written before it  # fmt: skip
    kids: dict[
        str, set[str]
    ] = {}  # parent -> its exempt children: one parent and the same code
    for c, ps in parents.items():
        if len(ps) == 1 and same_code(content[ps[0]], content[c]):
            kids.setdefault(ps[0], set()).add(c)

    def grow(seed: set[str]) -> set[str]:
        out, todo = set(seed), list(seed)
        while todo:
            todo += (new := kids.get(todo.pop(), set()) - out)
            out |= new
        return out

    cover = {p: grow({c for c in span[p] if tree[c] == tree[head[p]]} | (set(reviews[p]["vouched"]) & span[p])) for p in passes}  # its head, a commit of its range with the head's tree, or one it vouched for, and the exempt changes above them  # fmt: skip
    cover[None] = grow({baseline}) - {
        baseline
    }  # the baseline commit's, which judges and is always valid

    def round_(valid: set[int], covered: set[str]) -> tuple[set[int], set[str], dict, dict]:  # fmt: skip
        """One round of the fixed point: the failed content judged by ``valid``, then the passes and commits that still hold."""
        fc, ft = {}, {}  # failure -> failed commits, failed trees
        for f in fails:
            done = [p for p in valid if p < reviews[f]["asked"]]  # judged before f was requested, by a valid pass  # fmt: skip
            judged = set().union(cover[None], *(span[p] if head[p] in span[f] else cover[p] for p in done))  # fmt: skip
            fc[f] = span[f] - judged
            ft[f] = {tree[c] for c in fc[f]} - {tree[head[p]] for p in done} - {tree[baseline]}  # C3: reverting to approved content, or to the baseline's, is harmless  # fmt: skip

        def sound(r: int) -> bool:
            return base[r] == baseline or base[r] in covered or any(base[r] == head[f] and sound(f) for f in rechecks[r])  # fmt: skip

        def settled(p: int) -> set[int]:
            """The failures rechecked by p or by a pass it builds on, transitively: it builds on every valid pass that covers its base, and
            on the sound failures it rechecks whose head is its base."""
            seen, todo = set(), [p]
            while todo:
                if (r := todo.pop()) not in seen and base[r] != baseline:
                    todo.extend([q for q in valid if base[r] in cover[q]] + [f for f in rechecks[r] if base[r] == head[f] and sound(f)])  # fmt: skip
                seen.add(r)
            return {f for r in seen if r in passes for f in rechecks[r]}

        def clean(c: str, p: int) -> bool:
            trees = {tree[a] for a in above[c]}
            return all(g in (settled(p) if p is not None else ()) or not (fc[g] & above[c] or ft[g] & trees) for g in fails)  # fmt: skip

        ok = {p for p in valid if sound(p) and clean(head[p], p)}
        return ok, {c for c in covered if any(c in cover[p] and clean(c, p) for p in (*ok, None))}, fc, ft  # fmt: skip

    valid, covered = set(passes), set().union(*cover.values())  # the greatest fixed point: start from everything  # fmt: skip
    while True:
        ok, found, fc, ft = round_(valid, covered)
        if (ok, found) == (valid, covered):
            return covered | {baseline}, fc, ft
        valid, covered = ok, found


# ------------------------------------------------------------------------------------------- the scenarios


@dataclass
class Scenario:
    """One problem of the rig: its commits, approaches and reviews, driven by actions that name commits and reviews by their index.

    The actions (``log``) are ``("commit", parent indices, content of m.py)``, ``("request", approach index, base, head, recheck_of review
    indices, commits to vouch for)`` (the lab assigns a reviewer of that range: an explicit request; the last item is optional), ``("lab",
    approach index, head, other commits asked about)`` (``review_of`` with a start: the lab chooses the base and the rechecks, or refuses; the
    last item is optional) and ``("verdict", review index, "pass" | "fail", number of vouched commits)`` (the reviewer vouches for that many
    of the commits it was assigned, the head aside; the last item is optional). Commit 0 is the
    baseline commit; reviews are indexed in the order requested. ``run`` replays a list of actions, so a failure is shrunk by hand.
    """

    rig: object
    problem: str
    approaches: list[str]
    commits: list[str] = field(default_factory=list)
    parents: dict[str, tuple[str, ...]] = field(default_factory=dict)
    tree: dict[str, str] = field(default_factory=dict)
    content: dict[str, str] = field(default_factory=dict)  # commit -> text of m.py
    rids: list[str] = field(default_factory=list)  # RV ids in the order requested
    reviews: dict[str, dict] = field(default_factory=dict)  # RV id -> {base, head, approach, recheck_of (RV ids), asked, verdict, vouched}  # fmt: skip
    written: list[str] = field(default_factory=list)  # RV ids in the order written
    log: list[tuple] = field(default_factory=list)
    outcomes: list[tuple[str, str | None]] = field(default_factory=list)  # (status, review) of each "lab" action  # fmt: skip

    def run(self, actions: list[tuple]) -> Scenario:
        for action in actions:
            self.do(action)
        return self

    def do(self, action: tuple) -> None:
        """Run one action on the real tools (see the class docstring)."""
        what, *args = action
        self.log.append(action)
        rig, c = self.rig, self.commits
        if what == "commit":
            parents, content = tuple(c[i] for i in args[0]), args[1]
            blob = lambda text: subprocess.run(["git", "-C", rig.project, "hash-object", "-w", "--stdin"], input=text, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731  # fmt: skip
            listing = f"100644 blob {blob(content)}\tm.py\n100644 blob {blob(self.problem)}\tsalt\n"  # the salt: no tree is shared with another scenario
            tree = subprocess.run(["git", "-C", rig.project, "mktree"], input=listing, check=True, capture_output=True, text=True).stdout.strip()  # fmt: skip
            sha = git(rig.project, "commit-tree", tree, *(a for p in parents for a in ("-p", p)), "-m", f"{self.problem} c{len(c)}")  # fmt: skip
            git(rig.project, "push", "-q", rig.mirror, f"{sha}:refs/heads/{self.problem}/c{len(c)}")  # fmt: skip
            c.append(sha)
            self.parents[sha], self.tree[sha], self.content[sha] = (
                parents,
                tree,
                content,
            )
            return
        if what == "verdict":
            rid = self.rids[args[0]]
            a = rig.checkers.assignment(f"reviewer-{rid}")
            vouched = [x for x in a.detail.get("commits", []) if x != a.target.split("..")[1]][: args[2] if len(args) > 2 and args[1] == "pass" else 0]  # fmt: skip
            rig.review(args[1], f"reviewer-{rid}", vouched=vouched)
            self.reviews[rid].update(verdict=args[1], vouched=vouched)
            self.written.append(rid)
            return
        x = self.approaches[args[0]]
        if what == "request":
            base, head, recheck_of = c[args[1]], c[args[2]], [self.rids[i] for i in args[3]]  # fmt: skip
            vouch = [c[i] for i in args[4]] if len(args) > 4 else []
            rid = rig.checkers.assign(
                "reviewer", target=f"{base}..{head}", kind="request", inputs=[], problem=self.problem,
                detail={"author": rig.student.lab_id, "approach": x, "purpose": "p", "requested_by": "lab_manager", "recheck_of": recheck_of, "commits": vouch},
            ).removeprefix("reviewer-")  # fmt: skip
        else:
            try:
                _, rid, status = rig.checkers.review_of(
                    rig.sub.find(Approach, x)[0],
                    [c[i] for i in (args[1], *(args[2] if len(args) > 2 else ()))],
                    start=START,
                )
            except Refusal as refusal:
                rid, status = None, refusal.code
            self.outcomes.append((status, rid))
            if status != "started":
                return
            a = rig.checkers.assignment(f"reviewer-{rid}")
            (base, head), recheck_of = a.target.split(".."), a.detail["recheck_of"]
        self.rids.append(rid)
        self.reviews[rid] = {"base": base, "head": head, "approach": x, "recheck_of": list(recheck_of), "asked": len(self.written), "verdict": None, "vouched": []}  # fmt: skip

    def pending(self) -> list[int]:
        return [
            i for i, rid in enumerate(self.rids) if self.reviews[rid]["verdict"] is None
        ]

    def trace(self) -> str:
        """The scenario in words: commits by index, and each review's range, rechecks, verdict and when it was requested and written."""
        name = {sha: f"c{i}" for i, sha in enumerate(self.commits)}
        lines = [f"c{i}: parents {[name[p] for p in self.parents[sha]]}, tree of c{self.commits.index(next(s for s in self.commits if self.tree[s] == self.tree[sha]))}" for i, sha in enumerate(self.commits)]  # fmt: skip
        for i, rid in enumerate(self.rids):
            r = self.reviews[rid]
            order = self.written.index(rid) if rid in self.written else None
            lines.append(f"r{i} {rid} {r['approach']}: {name[r['base']]}..{name[r['head']]} recheck_of {[f'r{self.rids.index(f)}' for f in r['recheck_of']]} {r['verdict']} vouching {[name[v] for v in r['vouched']]}, requested after {r['asked']} written, written {order}")  # fmt: skip
        return "\n".join(
            [*lines, f"lab outcomes {self.outcomes}", f"actions {self.log}"]
        )

    def check(self) -> tuple[set[str], dict[str, set[str]], dict[str, set[str]]]:
        """Compare the real coverage of every approach with the model, on every commit of the scenario; return the model's answer (the
        failed commits and trees per failed review id)."""
        idx = {rid: i for i, rid in enumerate(self.written)}
        reviews = [{**self.reviews[rid], "recheck_of": [idx[f] for f in self.reviews[rid]["recheck_of"] if f in idx]} for rid in self.written]  # fmt: skip
        covered, fc, ft = model(
            self.parents, self.tree, self.content, self.commits[0], reviews
        )
        want = (covered, set().union(*fc.values()), set().union(*ft.values()))
        name = {sha: f"c{i}" for i, sha in enumerate(self.commits)} | {self.tree[sha]: f"tree of c{i}" for i, sha in reversed(list(enumerate(self.commits)))}  # fmt: skip
        show = lambda s: sorted(name[c] for c in s)  # noqa: E731
        for x in self.approaches:
            cov = self.rig.checkers.coverage(
                self.rig.sub.find(Approach, x)[0], self.commits
            )
            got = (set(cov.covered), set(cov.failed), set(cov.failed_trees))
            assert got == want, (
                f"{self.problem} ({x}): covered code {show(got[0])} model {show(want[0])}; failed code {show(got[1])} model {show(want[1])}; "
                f"failed trees code {show(got[2])} model {show(want[2])}\n{self.trace()}"
            )
        return (
            covered,
            {self.written[f]: c for f, c in fc.items()},
            {self.written[f]: t for f, t in ft.items()},
        )


def scenario(rig, k: int, approaches: int) -> Scenario:
    """Problem ``P-<k+2>`` with ``approaches`` approaches (ids ``A-<10k+10+j>``, the student of A-001) and a root commit c0 as its baseline."""
    sc = Scenario(
        rig, f"P-{k + 2:03d}", [f"A-{10 * (k + 1) + j:03d}" for j in range(approaches)]
    )
    sc.do(("commit", (), "0"))
    git(
        rig.project, "update-ref", "refs/heads/main", sc.commits[0]
    )  # the lab's ``main`` is the scenario's baseline: the owner's code is nothing above it (D-179)
    first, body = rig.sub.find(Problem, "P-001")
    write_record(
        rig.p.notebook,
        first.model_copy(update={"id": sc.problem, "baseline_commit": sc.commits[0]}),
        body,
    )
    a1 = rig.sub.find(Approach, "A-001")[0]
    for x in sc.approaches:
        write_record(
            rig.p.notebook,
            a1.model_copy(
                update={"id": x, "problem": sc.problem, "branch": f"idea/{x}"}
            ),
        )
    return sc


def play(rig, k: int, seed: int) -> Scenario:
    """Draw and run scenario ``k`` from ``seed``: 1 to 3 approaches, 3 to 10 commits (merges, reverts, empty commits, cherry-picks, cosmetic
    changes), 1 to 6 reviews (explicit requests, rechecks among them, and requests the lab bases itself; some assigned several commits, of
    which a passing reviewer vouches for some) with requests interleaved with verdicts in random order, some left unwritten, and then a
    recheck of some written failures from a commit above its head, written at once."""
    rng = random.Random(seed)  # noqa: S311  (a reproducible sequence, not a secret)
    sc = scenario(rig, k, rng.randint(1, 3))
    graph: dict[int, tuple[int, ...]] = {0: ()}
    content = ["0"]
    for _ in range(rng.randint(3, 10)):
        n, kind = len(content), rng.choice(["new", "new", "new", "empty", "merge", "pick", "cosmetic"])  # fmt: skip
        if kind == "merge" and n >= 2:
            parents = tuple(rng.sample(range(n), 2))
            text = rng.choice(
                [content[parents[0]], content[parents[1]], str(rng.randrange(4))]
            )
        else:
            parents = (rng.randrange(n),)
            # empty: the parent's tree again; pick: the tree of another commit on another parent; cosmetic: the parent's code with a comment, a
            # bracket or a newline; new: one of four contents, so reverts to an earlier tree happen by themselves
            text = {"empty": content[parents[0]], "pick": content[rng.randrange(n)], "cosmetic": rng.choice(["{}  # note", "({})", "{}\n"]).format(content[parents[0]])}.get(kind, str(rng.randrange(4)))  # fmt: skip
        graph[n] = parents
        content.append(text)
        sc.do(("commit", parents, text))
    below = lambda a, h: a != h and a in ancestors(graph, h)  # noqa: E731  # a proper ancestor
    # up to two commits of the range base..head, the head aside, for a reviewer to vouch for
    asked_of = lambda base, head: rng.sample(span := sorted(ancestors(graph, head) - ancestors(graph, base) - {head}), min(len(span), rng.randint(0, 2)))  # noqa: E731  # fmt: skip
    vouches = lambda: rng.choice([0, 0, 1, 2])  # noqa: E731
    asks = rng.randint(1, 6)
    while asks or sc.pending():
        if asks and (not sc.pending() or rng.random() < 0.5):
            asks -= 1
            fheads = [sc.commits.index(sc.reviews[rid]["head"]) for rid in sc.written if sc.reviews[rid]["verdict"] == "fail"]  # fmt: skip
            above = [c for c in range(1, len(content)) if any(below(h, c) for h in fheads)]  # where a recheck can be asked  # fmt: skip
            x, head = rng.randrange(len(sc.approaches)), rng.choice(above) if above and rng.random() < 0.5 else rng.randrange(1, len(content))  # fmt: skip
            if rng.random() < 0.3:
                sc.do(
                    (
                        "lab",
                        x,
                        head,
                        rng.sample(range(1, len(content)), rng.randint(0, 2)),
                    )
                )
                continue
            at = {i: sc.reviews[rid] for i, rid in enumerate(sc.rids)}
            index = sc.commits.index
            heads = [index(r["head"]) for r in at.values() if r["verdict"] == "pass" and below(index(r["base"]), index(r["head"])) and below(index(r["head"]), head)]  # fmt: skip
            taken = {f for r in at.values() if r["approach"] == sc.approaches[x] for f in r["recheck_of"]}  # fmt: skip
            failed = [i for i, r in at.items() if r["verdict"] == "fail" and sc.rids[i] not in taken and below(index(r["head"]), head)]  # fmt: skip
            pick = rng.random()
            if pick < 0.7 and failed:  # a recheck: the base is a failed head; sometimes it names every failure below the head (S1)  # fmt: skip
                f = rng.choice(failed)
                sc.do(("request", x, index(at[f]["head"]), head, failed if rng.random() < 0.5 else [f], asked_of(index(at[f]["head"]), head)))  # fmt: skip
            elif pick < 0.85 and heads:
                sc.do(
                    (
                        "request",
                        x,
                        base := rng.choice(heads),
                        head,
                        [],
                        asked_of(base, head),
                    )
                )
            else:
                sc.do(("request", x, 0, head, [], asked_of(0, head)))
        elif rng.random() < 0.9 or asks:
            sc.do(("verdict", rng.choice(sc.pending()), rng.choice(["pass", "pass", "fail"]), vouches()))  # fmt: skip
        else:  # leave the rest unwritten
            break
    # then a recheck of some written failures, each written at once
    for rid in [rid for rid in sc.written if sc.reviews[rid]["verdict"] == "fail"]:
        tops = [c for c in range(1, len(content)) if below(sc.commits.index(sc.reviews[rid]["head"]), c)]  # fmt: skip
        if not tops or rng.random() < 0.4:
            continue
        x, head, n = rng.randrange(len(sc.approaches)), rng.choice(tops), len(sc.rids)
        taken = {f for r in sc.reviews.values() if r["approach"] == sc.approaches[x] for f in r["recheck_of"]}  # fmt: skip
        if rng.random() < 0.5:
            sc.do(
                ("lab", x, head, rng.sample(range(1, len(content)), rng.randint(0, 2)))
            )
        elif rid not in taken:
            owed = [i for i, f in enumerate(sc.rids) if f in sc.written and sc.reviews[f]["verdict"] == "fail" and f not in taken and below(sc.commits.index(sc.reviews[f]["head"]), head)]  # fmt: skip
            sc.do(("request", x, sc.commits.index(sc.reviews[rid]["head"]), head, owed if rng.random() < 0.5 else [sc.rids.index(rid)], asked_of(sc.commits.index(sc.reviews[rid]["head"]), head)))  # fmt: skip
        if len(sc.rids) > n:
            sc.do(("verdict", n, rng.choice(["pass", "pass", "fail"]), vouches()))
    return sc


def probe(sc: Scenario) -> list[tuple[str, str, str | None, bool]]:
    """Play a correct student on every approach with no failed review of its own, after the pending reviews pass: a new commit on the head
    of its last review, offered to ``review_of`` until it is covered (each review the lab starts passes; at most three). Return
    ``(approach, status, review, expected)`` for each approach left blocked. ``expected``: some failure's failed commits or trees reach
    the new commit's ancestry elsewhere than at that failure's own failed head (D-135, seventh addendum, *Costs*, and its tree analogue
    S3), or the failed head of a failed recheck, or of a failure whose one recheck this approach has spent, lies below it."""
    for i in sc.pending():
        sc.do(("verdict", i, "pass"))
    blocked = []
    for xi, x in enumerate(sc.approaches):
        own = [r for r in sc.reviews.values() if r["approach"] == x]
        if not own or any(r["verdict"] == "fail" for r in own):
            continue
        sc.do(("commit", (sc.commits.index(own[-1]["head"]),), f"new work of {x}"))
        for _ in range(3):
            sc.do(("lab", xi, len(sc.commits) - 1))
            status, rid = sc.outcomes[-1]
            if status != "started":
                break
            sc.do(("verdict", len(sc.rids) - 1, "pass"))
        if status != "covered":
            _, failed, trees = sc.check()
            below = ancestors(sc.parents, sc.commits[-1]) - ancestors(
                sc.parents, sc.commits[0]
            )
            hits = {f: {a for a in below if a in failed[f] or sc.tree[a] in trees[f]} for f in failed}  # fmt: skip
            used = {
                f for r in own for f in r["recheck_of"]
            }  # its one recheck of each of these is spent
            expected = any(hit - {sc.reviews[f]["head"]} or (hit and (sc.reviews[f]["recheck_of"] or f in used)) for f, hit in hits.items())  # fmt: skip
            blocked.append((x, status, rid, expected))
    return blocked


# ------------------------------------------------------------------------------------------------ the tests

# 80 scenarios, seeds 0 to 79, about 3 s each with the probe (200 took 12 min); a rig per batch keeps review ids below RV-999.
# ``COVERAGE_MODEL_SEEDS=300`` runs seeds 0 to 299 (a wider check before changing ``coverage``).
PER_BATCH = 20
BATCHES = int(os.environ.get("COVERAGE_MODEL_SEEDS", 80)) // PER_BATCH


@pytest.mark.parametrize("batch", range(BATCHES))
def test_coverage_agrees_with_the_model_on_random_scenarios(rv, batch):  # noqa: F811
    """Every scenario: the model and ``coverage`` agree after the random reviews and again after the probe, ``review_of`` raises nothing but
    a refusal, and no correct student is blocked for good except by content the rule says nothing can cover (``probe``)."""
    wrong = []
    for k in range(PER_BATCH):
        seed = PER_BATCH * batch + k
        try:
            sc = play(rv, k, seed)
            sc.check()
            if unexpected := [b for b in probe(sc) if not b[3]]:
                wrong.append(
                    f"seed {seed}: blocked for good {unexpected}\n{sc.trace()}"
                )
            sc.check()
        except AssertionError as error:
            wrong.append(f"seed {seed}: {error}")
    assert not wrong, "\n\n".join(wrong)


def test_a_pass_based_on_a_covered_commit_that_is_no_reviews_head_is_sound(rv):  # noqa: F811
    """Disagreement A, ruled by the lead (D-135, eighth addendum): a pass whose base is any covered commit is sound. RV-001 passes c0..c2, where
    c2 is an empty commit on c1: it covers c2 and c1 (the head's tree), but c1 is the head of no review. RV-002 passes c1..c3: its base is a
    covered commit, so it is sound and c3 is covered. The tools never ask for such a range (``request_review`` takes only a head of
    ``Coverage.heads``, and ``review_of`` chooses one), so only a direct assignment reaches it."""
    sc = scenario(rv, 0, 1).run([("commit", (0,), "1"), ("commit", (1,), "1"), ("commit", (1,), "2"), ("request", 0, 0, 2, []), ("verdict", 0, "pass"), ("request", 0, 1, 3, []), ("verdict", 1, "pass")])  # fmt: skip
    assert (
        sc.commits[3]
        in rv.checkers.coverage(rv.sub.find(Approach, sc.approaches[0])[0]).covered
    )
    sc.check()


def test_the_baseline_commits_tree_is_never_a_failed_tree(rv):  # noqa: F811
    """D-135, eighth addendum: the baseline is the problem's accepted starting point, so exception C3 (trees approved before the request) holds
    for its tree too. RV-001 fails c0..c2, where c1 changes the file and c2 changes it back to the baseline's content: c1 and c2 are failed
    commits, but the baseline's tree is not a failed tree, so c3 (a new commit with that tree) is not failed by tree."""
    sc = scenario(rv, 0, 1).run([("commit", (0,), "1"), ("commit", (1,), "0"), ("commit", (2,), "0"), ("request", 0, 0, 2, []), ("verdict", 0, "fail")])  # fmt: skip
    cov = rv.checkers.coverage(rv.sub.find(Approach, sc.approaches[0])[0])
    assert (
        sc.tree[sc.commits[0]] == sc.tree[sc.commits[2]] and sc.commits[2] in cov.failed
    )  # the revert is a failed commit ...
    assert (
        sc.tree[sc.commits[0]] not in cov.failed_trees
        and sc.commits[3] not in cov.failed
    )  # ... its tree is not a failed tree
    sc.check()


def test_a_pass_built_on_a_head_whose_first_covering_pass_falls_is_valid_through_the_recheck_that_covers_it_too(rv):  # noqa: F811  # fmt: skip
    """Test B (bug B, fixed in D-135, eighth addendum). The rule: a pass is valid if it is sound and its own head passes test (2), where a failure is settled if "a pass or recheck it builds
    on" rechecked it. RV-001 passes c0..c2 and RV-002 fails c0..c1, both requested before either was written: c1 is failed and RV-001, the
    first pass to cover c2, is not valid. RV-003, the recheck c1..c2, passes and covers c2 again. RV-004 passes c2..c3: it builds on c2,
    which the valid RV-003 covers, so RV-002 is settled in its chain and c3 is covered. ``coverage`` starts its fixed point with each
    commit named by the first pass that covers it (RV-001), finds RV-004 unsettled in the first round, drops it from ``valid`` (which only
    shrinks) and never looks again, although its last state is not a fixed point: RV-004 is sound and clean there. A correct student is
    blocked for good: ``review_of`` starts c2..c3 again after every pass (seed 0 of the random test: three in a row)."""
    sc = scenario(rv, 0, 1).run([
        ("commit", (0,), "1"), ("commit", (1,), "2"), ("commit", (2,), "3"),
        ("request", 0, 0, 2, []), ("request", 0, 0, 1, []), ("verdict", 0, "pass"), ("verdict", 1, "fail"),
        ("request", 0, 1, 2, [1]), ("verdict", 2, "pass"), ("request", 0, 2, 3, []), ("verdict", 3, "pass"),
    ])  # fmt: skip
    assert (
        sc.commits[3]
        in rv.checkers.coverage(rv.sub.find(Approach, sc.approaches[0])[0]).covered
    )
    sc.check()


def test_a_pass_covers_the_commits_it_vouched_for_and_no_others_of_its_range(rv):  # noqa: F811
    """Q-REVIEW-1 (D-134 addendum): RV-001 passes c0..c3 and vouches for c1; c1 is covered although its tree is not the head's, c2 is not."""
    sc = scenario(rv, 0, 1).run([("commit", (0,), "1"), ("commit", (1,), "2"), ("commit", (2,), "3"), ("request", 0, 0, 3, [], [1, 2]), ("verdict", 0, "pass", 1)])  # fmt: skip
    covered = rv.checkers.coverage(rv.sub.find(Approach, sc.approaches[0])[0]).covered
    assert sc.reviews[sc.rids[0]]["vouched"] == [sc.commits[1]]
    assert {sc.commits[1], sc.commits[3]} <= set(covered) and sc.commits[2] not in covered  # fmt: skip
    sc.check()


def test_an_exempt_change_is_covered_with_its_parent_and_a_change_of_code_is_not(rv):  # noqa: F811
    """Q-REVIEW-1: c2 (a comment), c3 (brackets) and c4 (an empty commit) are covered with c1, which RV-001 passed, one parent at a time; c5
    changes the code. The baseline's own cover grows the same way: c6, a comment on c0, is covered with no review. A merge is never exempt."""
    sc = scenario(rv, 0, 1).run([("commit", (0,), "1"), ("commit", (1,), "1  # note"), ("commit", (2,), "(1)"), ("commit", (3,), "(1)"), ("commit", (4,), "2"), ("commit", (0,), "0  # note"), ("commit", (1, 6), "1"), ("request", 0, 0, 1, []), ("verdict", 0, "pass")])  # fmt: skip
    covered = rv.checkers.coverage(
        rv.sub.find(Approach, sc.approaches[0])[0], sc.commits
    ).covered
    assert [c in covered for c in sc.commits] == [True, True, True, True, True, False, True, False]  # fmt: skip
    sc.check()
