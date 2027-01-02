"""Adversarial review of the settings form's ruamel.yaml round trip (commit 708e30b, ``Console.settings``)."""

from __future__ import annotations

import pytest
import yaml
from autoresearch.console import SETTINGS_REFUSED

from test_console import lab_yaml, owner_commit, settings_rig


def _rewrite(rig, text: str) -> None:
    """Replace lab.yaml with ``text`` and commit it, as the owner would by hand."""
    (rig.lab.private / "lab.yaml").write_text(text)
    owner_commit(rig, "owner edit")


@pytest.mark.parametrize(
    ("key", "text"),
    [("acceptance.alpha", "0.00005"), ("evaluation.overfit_gap", "0.00002"), ("evaluation.overfit_gap", "1e16")],
)  # fmt: skip
def test_a_float_the_form_writes_reads_back_as_a_float_with_pyyaml(tmp_path, key, text):
    """ruamel writes ``repr(float)`` (``5e-05``, ``1e+16``); PyYAML (YAML 1.1, which every reader of lab.yaml uses) reads that as a string. safe_dump wrote ``5.0e-05``."""
    rig = settings_rig(tmp_path)
    assert rig.act("/settings", **{key: text}).status_code == 200
    section, _, name = key.partition(".")
    got = lab_yaml(rig)[section][name]
    assert isinstance(got, float) and got == float(text), repr(got)


def test_a_duplicate_key_the_lab_accepts_is_not_an_internal_error(tmp_path):
    """PyYAML (the lab's loader) takes the last of two equal keys; ruamel raises DuplicateKeyError, a YAMLError, which ``handle`` turned into a 500. The form answers its one fixed refusal and quotes no line of the file (D-286)."""
    rig = settings_rig(tmp_path)
    text = (rig.lab.private / "lab.yaml").read_text()
    _rewrite(rig, text + "packing:\n  wait_minutes: 0\n")
    assert yaml.safe_load((rig.lab.private / "lab.yaml").read_text())["packing"] == {"wait_minutes": 0}  # fmt: skip
    got = rig.act("/settings", **{"acceptance.delta": "0.2"})
    assert got.status_code == 409 and SETTINGS_REFUSED in got.text and "packing" not in got.text, got.text  # fmt: skip


def test_the_round_trip_does_not_change_ruamels_null_for_the_whole_process(tmp_path):
    """``rt.representer.add_representer`` is a classmethod: it replaces ``RoundTripRepresenter``'s null representer process-wide."""
    from ruamel.yaml.representer import RoundTripRepresenter

    rig = settings_rig(tmp_path)
    assert rig.act("/settings", **{"acceptance.delta": "0.2"}).status_code == 200
    assert (
        RoundTripRepresenter.yaml_representers[type(None)]
        is RoundTripRepresenter.represent_none
    )


# ------------------------------------------------------------------ passing: worth keeping

LIVE_SHAPE = {  # the shapes of the live lab.yaml (17 Dec 2026), on the rig's values
    "ranking:\n  keys:\n  - full_rounded\n": "ranking: {keys: [full_rounded, working_mean]}   # the stand-in may change it\n",
    "  delta: 0.05\n": "  delta: null                  # set from the baseline's spread\n",
    "evaluation:\n  overfit_gap: null\n": "evaluation:\n  scorer_timeout_minutes: 10\n  verdict_release_minutes: null\n  overfit_gap: null            # set before graduation\n",
}


def _live_shaped(rig) -> str:
    text = (rig.lab.private / "lab.yaml").read_text()
    for old, new in LIVE_SHAPE.items():
        assert old in text, old
        text = text.replace(old, new)
    text = "# Marked values:\n#   TO-BE-SET  a value only the owner can give.\n" + text.replace("jobs:\n  total_max: 4\n", "jobs: {total_max: 4}           # the build's limit\n")  # fmt: skip
    _rewrite(rig, text)
    return text


def test_a_live_shaped_lab_yaml_gets_all_five_keys_and_keeps_every_other_value_and_comment(
    tmp_path,
):
    rig = settings_rig(tmp_path)
    text = _live_shaped(rig)
    before = yaml.safe_load(text)
    got = rig.act("/settings", **{"acceptance.delta": "0.02", "acceptance.alpha": "0.1", "acceptance.seeds": "6", "evaluation.overfit_gap": "0.5", "ranking.keys": "working_mean, nominated_at"})  # fmt: skip
    assert got.status_code == 200, got.text
    after_text = (rig.lab.private / "lab.yaml").read_text()
    after = yaml.safe_load(after_text)
    assert (after["acceptance"]["delta"], after["acceptance"]["alpha"], after["acceptance"]["seeds"], after["evaluation"]["overfit_gap"], after["ranking"]) == (0.02, 0.1, 6, 0.5, {"keys": ["working_mean", "nominated_at"]})  # fmt: skip
    assert after["evaluation"]["verdict_release_minutes"] is None and after["jobs"] == {"total_max": 4}  # fmt: skip
    for key in set(before) - {"acceptance", "evaluation", "ranking"}:
        assert after[key] == before[key], key
    for comment in ("# Marked values:", "# the stand-in may change it", "# set from the baseline's spread", "# set before graduation", "# the build's limit"):  # fmt: skip
        assert comment in after_text, comment
    assert "ranking: {keys: [working_mean, nominated_at]}" in after_text


def test_a_refused_reload_puts_back_the_owners_commented_text_byte_for_byte(tmp_path):
    rig = settings_rig(tmp_path)
    text = _live_shaped(rig)
    rig.control.reload_answer = {"ok": False, "reason": "no"}
    assert rig.act("/settings", **{"acceptance.delta": "0.2", "ranking.keys": "working_mean"}).status_code == 409  # fmt: skip
    assert (rig.lab.private / "lab.yaml").read_text() == text


def test_ranking_keys_into_a_missing_section_and_an_empty_flow_mapping(tmp_path):
    rig = settings_rig(tmp_path)
    text = (rig.lab.private / "lab.yaml").read_text().replace("ranking:\n  keys:\n  - full_rounded\n", "ranking: {}\n")  # fmt: skip
    _rewrite(rig, text)
    assert rig.act("/settings", **{"ranking.keys": "working_mean"}).status_code == 200
    assert lab_yaml(rig)["ranking"] == {"keys": ["working_mean"]}
    _rewrite(rig, text.replace("ranking: {}\n", ""))
    assert rig.act("/settings", **{"ranking.keys": "nominated_at"}).status_code == 200
    assert lab_yaml(rig)["ranking"] == {"keys": ["nominated_at"]}
