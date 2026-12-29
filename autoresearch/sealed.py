"""Sealed entries: answers that stay hidden until all are in or a deadline passes (spec Sec. 3.4, ``state/sealed/<id>.json``).

One file per target (a key finding now, a meeting from Phase 3), written only by ``serve``. The code is written once here and Phase 3's
meetings call it for their sealed positions. An entry is readable by nobody (no tool, no hook, no page) until :func:`unseal` sets
``unsealed_at``; the caller then copies the entries to the record that shows them. Every function reads the file again and writes it
durably, so a restart of ``serve`` keeps the entries sealed and keeps the deadline.
"""

from collections.abc import Callable
from pathlib import Path

from pydantic import Field

from autoresearch.records import Agent, Strict, Time, read_state_json, write_state_json


class Entry(Strict):
    """One agent's sealed answer: its ``text``, when it was given, and a short ``value`` (a finding's response kind; ``None`` for a meeting's position)."""

    text: str
    at: Time
    value: str | None = None


class Sealed(Strict):
    """``state/sealed/<target>.json``; ``round`` counts the times the target was opened again (a retracted finding reopens responses)."""

    target: str
    round: int = Field(ge=1)
    expected: list[Agent]
    deadline: Time
    entries: dict[Agent, Entry] = Field(default_factory=dict)
    unsealed_at: Time | None = None


def read_sealed(state_dir: Path, target: str) -> Sealed | None:
    """Return the sealed file of ``target``, or ``None`` if there is none."""
    try:
        return read_state_json(state_dir / "sealed" / f"{target}.json", Sealed)
    except FileNotFoundError:
        return None


def write_sealed(state_dir: Path, sealed: Sealed) -> Sealed:
    """Write ``sealed`` over the file of its target and return it (a new target, or a round opened again)."""
    write_state_json(
        state_dir / "sealed" / f"{sealed.target}.json", sealed, overwrite=True
    )
    return sealed


def seal_entry(state_dir: Path, target: str, agent: str, entry: Entry) -> Sealed:
    """Add ``agent``'s entry to a file that is still sealed; one per agent and round.

    Raises
    ------
    ValueError
        If the file does not exist or is unsealed already, ``agent`` is not expected, or it has an entry.
    """
    sealed = read_sealed(state_dir, target)
    if sealed is None or sealed.unsealed_at is not None:
        raise ValueError(f"{target} takes no sealed entry now")
    if agent not in sealed.expected or agent in sealed.entries:
        raise ValueError(f"{agent} is not expected to answer {target}, or has answered")
    return write_sealed(
        state_dir,
        sealed.model_copy(update={"entries": {**sealed.entries, agent: entry}}),
    )


def unseal(state_dir: Path, target: str, now: str, agent_state: Callable[[str], str] = lambda agent: "running") -> Sealed | None:  # fmt: skip
    """Unseal ``target`` if every expected agent has an entry or ``now`` is at or after the deadline; return its file as it is then (``None`` if it has none).

    ``now`` and the deadline are times of spec Sec. 0, which compare as text. An expected agent whose ``agent_state`` (the resume record's
    state, as in :class:`~autoresearch.submission.Submission`; by default nobody was replaced) is ``replaced`` is not waited for: it owes nothing
    and has at most its wind-down turn left. It stays in ``expected``, so the record still counts it as one that did not answer; an answer it
    gives in that last turn is taken as any late one is (D-263).
    """
    sealed = read_sealed(state_dir, target)
    if (
        sealed is not None
        and sealed.unsealed_at is None
        and (
            now >= sealed.deadline
            or all(
                a in sealed.entries or agent_state(a) == "replaced"
                for a in sealed.expected
            )
        )
    ):
        sealed = write_sealed(state_dir, sealed.model_copy(update={"unsealed_at": now}))
    return sealed
