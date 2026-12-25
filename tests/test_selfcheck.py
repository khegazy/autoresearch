"""Tests of ``autoresearch self-check`` (setup checklist step A5; WP12).

It must never report success for something it did not check: with no attack tests built it
exits 1 and says MISSING. The configuration, secrets, backup and attack-test checks each fail
for their own reason. The real the_lab.api is checked in ``test_backup_real_server.py``'s
environment (marker ``the_lab_api``) at the end.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from autoresearch.agent import check_private
from autoresearch.backup import MANIFEST, backup, backup_roots
from autoresearch.lab_manager import main
from autoresearch.selfcheck import self_check

from helpers import GIT_IDENTITY, SUBMISSION_LAB, write_case_set

PYTHON = (
    Path(os.environ.get("AUTORESEARCH_SCRATCH", "/nonexistent"))
    / "venvs"
    / "the_lab"
    / "bin"
    / "python"
)


@pytest.fixture
def ready(lab, tmp_path):
    """A lab whose configuration, secrets, the_lab.api Python and backup are good; ``tests`` holds one passing attack test."""
    lab.write_config()
    python = tmp_path / "good_python"
    python.write_text("#!/bin/sh\nexit 0\n")
    python.chmod(0o755)
    config = yaml.safe_load((lab.private / "lab.yaml").read_text())
    config["paths"]["the_lab_python"] = str(python)
    (lab.private / "lab.yaml").write_text(yaml.safe_dump(config))
    (lab.scratch / "project" / ".the_lab" / "messages.json").write_text("{}\n")
    backup(
        backup_roots(lab.private, lab.scratch),
        lab.private / "backups",
        "2026-12-13",
        keep=3,
    )
    lab.attack_tests = tmp_path / "attacks"
    lab.attack_tests.mkdir()
    (lab.attack_tests / "test_attack.py").write_text(
        "import pytest\n\n@pytest.mark.selfcheck\ndef test_blocked():\n    assert True\n"
    )
    return lab


@pytest.fixture
def phase2(ready):
    """``ready`` with a phase 2 ``lab.yaml`` (the settings of ``SUBMISSION_LAB``), a complete made-up case set of two cases and a methods file of two methods, one on each case."""
    config = yaml.safe_load((ready.private / "lab.yaml").read_text())
    repo, env = (
        ready.scratch / "project",
        {**os.environ, **GIT_IDENTITY},
    )  # a clone that holds the commit the settings pin
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["commit", "-q", "-m", "base"],
    ):
        subprocess.run(["git", "-C", repo, *args], check=True, env=env)
    ready.pinned = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True, env=env).stdout.strip()  # fmt: skip
    pin = {"project": {**SUBMISSION_LAB["project"], "working_evaluator": {**SUBMISSION_LAB["project"]["working_evaluator"], "commit": ready.pinned}}}  # fmt: skip
    config |= {**SUBMISSION_LAB, **pin, "lab": {**config["lab"], "phase": 2}}
    (ready.private / "lab.yaml").write_text(yaml.safe_dump(config))
    ready.cases = ready.private / "hidden" / SUBMISSION_LAB["project"]["case_set"]
    write_case_set(ready, {"c1": {"problem.case": "c1"}, "c2": {"problem.case": "c2"}})
    ready.methods = ready.private / "methods" / "planted.yaml"
    ready.methods.parent.mkdir()
    ready.methods.write_text(yaml.safe_dump({
        "m1": {"case": "c1", "overrides": {"method": "m1"}, "expected": {"min": 0.5}},
        "m2": {"case": "c2", "overrides": {"method": "m2"}, "baseline": True, "expected": {"max": 0.1}},
    }))  # fmt: skip
    return ready


def lines(capsys) -> dict[str, str]:
    """The printed report as ``{check name: status}``."""
    out = capsys.readouterr().out.splitlines()
    return {
        line[8:].split(":")[0]: line[:7].strip()
        for line in out
        if line[:7].strip() in ("PASS", "FAIL", "MISSING", "NOTE")
    }


def test_everything_passes_when_everything_is_built_and_good(ready, capsys):
    assert self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    report = lines(capsys)
    assert set(report.values()) == {"PASS"} and len(report) == 5


def test_without_attack_tests_the_self_check_says_missing_and_fails(ready, capsys):
    (ready.attack_tests / "test_attack.py").unlink()
    assert not self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    report = lines(capsys)
    assert [n for n, s in report.items() if s == "MISSING"] == [
        "attack tests (proofs S6, S11, S18, S19)"
    ]
    assert sum(s == "PASS" for s in report.values()) == 4


def test_a_failing_attack_test_fails_the_self_check(ready, capsys):
    (ready.attack_tests / "test_attack.py").write_text(
        "import pytest\n\n@pytest.mark.selfcheck\ndef test_not_blocked():\n    assert False\n"
    )
    assert not self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["attack tests (proofs S6, S11, S18, S19)"] == "FAIL"


@pytest.mark.parametrize(
    "body", ["pytest.skip('not built')", "pytest.xfail('known hole')"]
)
def test_a_skipped_or_xfailed_attack_test_is_not_a_pass(ready, capsys, body):
    """pytest exits 0 when every selected test is skipped; that checked nothing (review R5)."""
    (ready.attack_tests / "test_attack.py").write_text(
        f"import pytest\n\n@pytest.mark.selfcheck\ndef test_x():\n    {body}\n"
    )
    assert not self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["attack tests (proofs S6, S11, S18, S19)"] == "FAIL"


def test_a_module_of_other_tests_skipped_at_import_does_not_fail_the_self_check(
    ready, capsys
):
    # The self-check of 16 Dec 2026 failed on 8 such modules (no torch, no the_lab.api in the lab's Python).
    (ready.attack_tests / "test_needs_torch.py").write_text(
        "import pytest\n\npytest.importorskip('no_such_module_anywhere')\n\ndef test_x():\n    pass\n"
    )
    assert self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["attack tests (proofs S6, S11, S18, S19)"] == "PASS"


def test_unmarked_tests_are_not_attack_tests(ready, capsys):
    (ready.attack_tests / "test_attack.py").write_text(
        "def test_other():\n    assert True\n"
    )
    assert not self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["attack tests (proofs S6, S11, S18, S19)"] == "MISSING"


def test_the_lab_path_reaches_the_attack_tests(ready, capsys):
    (ready.attack_tests / "test_attack.py").write_text(
        "import os, pytest\n\n@pytest.mark.selfcheck\ndef test_path():\n    assert os.environ['AUTORESEARCH_PRIVATE'] == "
        + repr(str(ready.private))
        + "\n"
    )
    assert self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)


@pytest.mark.parametrize("which", ["admin_login", "claude_token"])
def test_a_secret_that_others_can_read_fails(ready, capsys, which):
    path = (
        ready.private / "secrets" / "thelab_admin"
        if which == "admin_login"
        else ready.token_file
    )
    path.chmod(0o644)
    assert not self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["secret files are private"] == "FAIL"


def test_a_missing_token_file_fails(ready, capsys):
    ready.token_file.unlink()
    assert not self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["secret files are private"] == "FAIL"


def test_a_python_without_the_patched_the_lab_fails(ready, capsys):
    Path(
        yaml.safe_load((ready.private / "lab.yaml").read_text())["paths"][
            "the_lab_python"
        ]
    ).write_text("#!/bin/sh\nexit 1\n")
    assert not self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["the_lab.api is the patched copy"] == "FAIL"


def test_the_backup_check_follows_a_link_above_the_folder_but_refuses_a_parent_others_can_write(
    ready, capsys, tmp_path
):
    (tmp_path / "linked").symlink_to(
        ready.private
    )  # ``linked/backups`` is the good backup folder, reached through a link
    config = yaml.safe_load((ready.private / "lab.yaml").read_text())
    config["paths"]["backup_dir"] = str(tmp_path / "linked" / "backups")
    (ready.private / "lab.yaml").write_text(yaml.safe_dump(config))
    assert self_check(ready.private, ready.attack_tests)
    assert lines(capsys)["the newest backup is recent and verifies"] == "PASS"
    ready.private.chmod(0o770)
    try:
        assert not self_check(ready.private, ready.attack_tests)
        assert lines(capsys)["the newest backup is recent and verifies"] == "FAIL"
    finally:
        ready.private.chmod(0o700)


def test_no_backup_a_stale_backup_and_a_damaged_backup_each_fail(ready, capsys):
    folder = ready.private / "backups" / "2026-12-13"
    assert self_check(
        ready.private, ready.attack_tests
    )  # made now, so within the default limit
    assert lines(capsys)["the newest backup is recent and verifies"] == "PASS"
    manifest = json.loads((folder / MANIFEST).read_text())
    manifest["created_at"] = "2020-01-01T00:00:00Z"
    (folder / MANIFEST).write_text(json.dumps(manifest))
    assert not self_check(ready.private, ready.attack_tests)
    assert lines(capsys)["the newest backup is recent and verifies"] == "FAIL"
    manifest["created_at"] = (
        "2099-01-01T00:00:00Z"  # not stale, but a file will be damaged
    )
    (folder / MANIFEST).write_text(json.dumps(manifest))
    victim = next(p for p in folder.rglob("*") if p.is_file() and p.name != MANIFEST)
    victim.write_bytes(victim.read_bytes() + b"x")
    assert not self_check(ready.private, ready.attack_tests, max_backup_age_hours=-1e9)
    assert lines(capsys)["the newest backup is recent and verifies"] == "FAIL"
    for path in sorted(folder.rglob("*"), reverse=True):
        path.unlink() if path.is_file() or path.is_symlink() else path.rmdir()
    folder.rmdir()
    assert not self_check(ready.private, ready.attack_tests)
    assert lines(capsys)["the newest backup is recent and verifies"] == "FAIL"


def test_a_lab_that_does_not_load_fails_at_once_and_still_runs_the_attack_tests(
    ready, capsys
):
    (ready.private / "lab.yaml").write_text("lab: {instance: other}\n")
    assert not self_check(ready.private, ready.attack_tests)
    report = lines(capsys)
    assert (
        report["configuration loads"] == "FAIL"
        and "secret files are private" not in report
    )


@pytest.mark.parametrize(
    ("attack_test", "code"), [("assert True", 0), ("assert False", 1)]
)
def test_the_command_exits_one_unless_everything_passed(
    ready, capsys, monkeypatch, attack_test, code
):
    (ready.attack_tests / "test_attack.py").write_text(
        f"import pytest\n\n@pytest.mark.selfcheck\ndef test_x():\n    {attack_test}\n"
    )
    real = self_check
    monkeypatch.setattr(
        "autoresearch.selfcheck.self_check",
        lambda private: real(private, ready.attack_tests),
    )  # not the whole suite
    with pytest.raises(SystemExit) as stopped:
        main(["self-check", str(ready.private)])
    assert stopped.value.code == code
    assert (
        "self-check passed" if code == 0 else "self-check NOT passed"
    ) in capsys.readouterr().out


@pytest.mark.the_lab_api
@pytest.mark.skipif(not PYTHON.exists(), reason="needs the patched the_lab.api")
def test_the_real_patched_the_lab_passes_and_an_unpatched_python_fails(ready, capsys):
    config = yaml.safe_load((ready.private / "lab.yaml").read_text())
    config["paths"]["the_lab_python"] = str(PYTHON)
    (ready.private / "lab.yaml").write_text(yaml.safe_dump(config))
    assert self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    capsys.readouterr()
    config["paths"]["the_lab_python"] = str(
        Path(os.sys.executable)
    )  # the lab's own Python has no the_lab
    (ready.private / "lab.yaml").write_text(yaml.safe_dump(config))
    assert not self_check(ready.private, ready.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["the_lab.api is the patched copy"] == "FAIL"


# ---------------------------------------------------------------------- phase 2: the lab's own hidden inputs

PHASE2_CHECKS = ["the settings of phase 2 validate", "the scoring commits are in the lab's clone", "the hidden case set is complete", "the planted methods load on the case set"]  # fmt: skip


def test_a_phase_2_lab_with_a_good_case_set_and_methods_passes_and_a_phase_1_lab_is_not_asked(phase2, ready, capsys):  # fmt: skip
    assert self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    report = lines(capsys)
    assert set(report.values()) == {"PASS"} and set(PHASE2_CHECKS) <= set(report) and len(report) == 9  # fmt: skip
    config = yaml.safe_load((phase2.private / "lab.yaml").read_text())
    (phase2.private / "lab.yaml").write_text(yaml.safe_dump({**config, "lab": {**config["lab"], "phase": 1}}))  # fmt: skip
    assert self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    assert not set(PHASE2_CHECKS) & set(lines(capsys))


@pytest.mark.parametrize(
    "bad",
    [
        "{not: [valid",  # not YAML
        "- a\n- list\n",  # not a mapping
        "m1: {case: c1, overrides: {method: m1}}\n",  # no expected bounds
        "m1: {case: c1, overrides: {method: m1}, expected: {min: 2, max: 1}}\n",  # min above max
        "m1: {case: c1, overrides: {method: m1}, expected: {min: 1}, extra: 1}\n",  # a key no method has
        "m1: {case: c1, overrides: {problem.case: c2}, expected: {min: 1}}\n",  # sets a key of its case
        "m1: {case: c1, overrides: {method: x}, expected: {min: 1}}\nm2: {case: c1, overrides: {method: x}, expected: {min: 1}}\n",  # same overrides twice
        "m1: {case: c1, baseline: true, overrides: {method: a}, expected: {min: 1}}\nm2: {case: c1, baseline: true, overrides: {method: b}, expected: {min: 1}}\n",  # two baselines on a case
        "{}\n",  # no method at all
    ],
)
def test_an_unusable_methods_file_fails_the_self_check(phase2, capsys, bad):
    phase2.methods.write_text(bad)
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    report = lines(capsys)
    assert report["the planted methods load on the case set"] == "FAIL" and report["the hidden case set is complete"] == "PASS"  # fmt: skip


def test_an_absent_methods_file_is_a_note_that_does_not_fail_but_an_empty_one_fails(phase2, capsys):  # fmt: skip
    phase2.methods.unlink()
    assert self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    out = capsys.readouterr().out
    assert "NOTE    the planted methods load on the case set: no planted methods: the checkers are not tested by planted runs" in out  # fmt: skip
    phase2.methods.write_text("")
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["the planted methods load on the case set"] == "FAIL"


def test_a_planted_method_on_a_case_that_is_not_in_the_set_fails_and_names_no_case(phase2, capsys):  # fmt: skip
    phase2.methods.write_text(yaml.safe_dump({"m1": {"case": "c9", "overrides": {"method": "m1"}, "expected": {"min": 0.5}}}))  # fmt: skip
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    out = capsys.readouterr().out
    assert "FAIL    the planted methods load on the case set: HiddenInputError in methods/planted.yaml (a method names a case that is not in the case set)" in out  # fmt: skip
    assert "c9" not in out and "m1" not in out


def test_a_scoring_commit_missing_from_the_clone_fails_the_self_check_and_nothing_is_fetched(phase2, capsys):  # fmt: skip
    name = "the scoring commits are in the lab's clone"
    assert self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)[name] == "PASS"
    config = yaml.safe_load((phase2.private / "lab.yaml").read_text())
    config["project"]["working_evaluator"]["commit"] = "d" * 40
    (phase2.private / "lab.yaml").write_text(yaml.safe_dump(config))
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    out = capsys.readouterr().out
    assert f"FAIL    {name}: ValueError: project.working_evaluator.commit {'d' * 40} is not in the lab's clone" in out  # fmt: skip
    assert "fetch it into the clone" in out and "fetching" not in out


@pytest.mark.parametrize(
    "damage",
    ["no_cases_file", "no_refs", "no_inputs", "same_overrides", "not_a_mapping"],
)
def test_an_incomplete_case_set_fails_the_self_check_as_a_nomination_would_refuse_it(phase2, capsys, damage):  # fmt: skip
    cases = phase2.cases
    {
        "no_cases_file": lambda: (cases / "cases.yaml").unlink(),
        "no_refs": lambda: shutil.rmtree(cases / "refs"),
        "no_inputs": lambda: shutil.rmtree(cases / "inputs"),
        "same_overrides": lambda: (cases / "cases.yaml").write_text(
            yaml.safe_dump({"c1": {"a": 1}, "c2": {"a": 1}})
        ),
        "not_a_mapping": lambda: (cases / "cases.yaml").write_text("- c1\n"),
    }[damage]()
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    report = lines(capsys)
    assert report["the hidden case set is complete"] == "FAIL"
    assert (
        report["the planted methods load on the case set"] == "FAIL"
    )  # the methods are read against the same set


def test_settings_that_do_not_validate_at_phase_2_fail_and_the_hidden_checks_are_not_run(phase2, capsys):  # fmt: skip
    config = yaml.safe_load((phase2.private / "lab.yaml").read_text())
    del config["evaluation"]["noise_run"]  # required from phase 2
    (phase2.private / "lab.yaml").write_text(yaml.safe_dump(config))
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    report = lines(capsys)
    assert report["the settings of phase 2 validate"] == "FAIL" and not set(PHASE2_CHECKS[1:]) & set(report)  # fmt: skip


def test_the_self_check_prints_counts_and_never_the_content_of_the_hidden_files(phase2, capsys):  # fmt: skip
    phase2.methods.write_text(yaml.safe_dump({"SECRET-METHOD": {"case": "c1", "overrides": {"method": "SECRET-VALUE"}, "expected": {"min": 0.5}}}))  # fmt: skip
    assert self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    out = capsys.readouterr().out
    assert "1 methods, each on a case of the set" in out and "2 cases" in out
    assert "SECRET" not in out and "c1" not in out


@pytest.fixture
def github(phase2):
    """``phase2`` with a ``github`` setting that names two token files (package F), both made with mode 600."""
    config = yaml.safe_load((phase2.private / "lab.yaml").read_text())
    config["github"] = {"repo": "owner/test-lab", "token_file": "secrets/github_token", "merge_token_file": "secrets/github_merge_token"}  # fmt: skip
    (phase2.private / "lab.yaml").write_text(yaml.safe_dump(config))
    for name in ("github_token", "github_merge_token"):
        (phase2.private / "secrets" / name).write_text("made-up\n")
        (phase2.private / "secrets" / name).chmod(0o600)
    return phase2


def test_the_github_token_files_must_exist_and_be_private(github, capsys):
    assert self_check(github.private, github.attack_tests, max_backup_age_hours=1e9)
    assert "2 files, mode 600" in capsys.readouterr().out
    (github.private / "secrets" / "github_merge_token").unlink()
    assert not self_check(github.private, github.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["the GitHub token files are private"] == "FAIL"
    (github.private / "secrets" / "github_merge_token").write_text("x\n")
    (github.private / "secrets" / "github_merge_token").chmod(0o644)
    assert not self_check(github.private, github.attack_tests, max_backup_age_hours=1e9)
    assert lines(capsys)["the GitHub token files are private"] == "FAIL"


MARK = "SECRET-MARK"  # a made-up word put into each kind of bad file; the report must never print it


@pytest.mark.parametrize(
    ("file", "content", "shown"),
    [
        ("methods", "{SECRET-MARK: [valid", "line"),  # not YAML: only the line number
        (
            "methods",
            "m1: {case: c1, overrides: {method: SECRET-MARK}, expected: {min: 2, max: 1}}\n",
            "value_error",
        ),  # a pydantic error, which echoes its input
        (
            "methods",
            "m1: {case: c1, overrides: {method: m1}, expected: {min: 1}, SECRET-MARK: 1}\n",
            "<key> extra_forbidden",
        ),  # a key no method has: its place in the file is not printed
        (
            "methods",
            "m1: {case: c1, overrides: {SECRET-MARK: [1, 2]}, expected: {min: 1}}\n",
            "overrides.<key>.<key> bool_type",
        ),  # a key of a free-form mapping, with a value that is a list
        (
            "methods",
            "m1: {case: c1, overrides: {method: m1}, expected: {min: 1, SECRET-MARK: 1}}\n",
            "expected.<key>.<key> literal_error",
        ),  # a key under a declared model
        (
            "methods",
            "SECRET-MARK: {case: c9, overrides: {method: x}, expected: {min: 1}}\n",
            "names a case that is not in the case set",
        ),
        (
            "methods",
            "SECRET-MARK: {case: c1, overrides: {problem.case: x}, expected: {min: 1}}\n",
            "are keys of its case",
        ),
        (
            "cases",
            "c1: {problem.case: SECRET-MARK x}\nc2: {problem.case: c2}\n",
            "is not complete",
        ),  # a value Hydra cannot take
        ("cases", "{SECRET-MARK: [valid", "is not complete"),
        ("lab", "lab: {instance: SECRET-MARK\n", "line"),
    ],
)
def test_no_failing_line_prints_a_word_of_the_file_that_failed(phase2, capsys, file, content, shown):  # fmt: skip
    path = {"methods": phase2.methods, "cases": phase2.cases / "cases.yaml", "lab": phase2.private / "lab.yaml"}[file]  # fmt: skip
    path.write_text(content)
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    out = capsys.readouterr().out
    assert "FAIL" in out and MARK not in out and shown in out


def test_settings_that_do_not_validate_print_where_and_what_not_the_value(
    phase2, capsys
):
    config = yaml.safe_load((phase2.private / "lab.yaml").read_text())
    config["evaluation"]["noise_run"] = (
        MARK  # a model is expected: the error holds this input
    )
    (phase2.private / "lab.yaml").write_text(yaml.safe_dump(config))
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    out = capsys.readouterr().out
    assert "FAIL    the settings of phase 2 validate: ValidationError in lab.yaml (evaluation.noise_run " in out and MARK not in out  # fmt: skip


def test_a_private_root_reached_through_a_linked_home_still_passes(
    github, capsys, tmp_path
):
    """The home path of a site goes through a link: only the folders from the private repository down must be real."""
    home = tmp_path / "linked_home"
    home.symlink_to(github.private.parent.parent)
    through_link = home / github.private.relative_to(github.private.parent.parent)
    assert self_check(through_link, github.attack_tests, max_backup_age_hours=1e9)
    report = lines(capsys)
    assert (
        report["secret files are private"] == "PASS"
        and report["the GitHub token files are private"] == "PASS"
    )
    with pytest.raises(ValueError, match="not inside"):
        check_private(
            github.private / "secrets" / "github_token", root=tmp_path / "elsewhere"
        )


def test_a_key_of_a_mapping_in_the_settings_is_not_printed_either(phase2, capsys):
    config = yaml.safe_load((phase2.private / "lab.yaml").read_text())
    config["templates"][MARK] = (
        5  # a template is a mapping: the error's location names this key
    )
    (phase2.private / "lab.yaml").write_text(yaml.safe_dump(config))
    assert not self_check(phase2.private, phase2.attack_tests, max_backup_age_hours=1e9)
    out = capsys.readouterr().out
    assert "templates.<key> " in out and MARK not in out
