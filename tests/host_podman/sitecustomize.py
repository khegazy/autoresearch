"""Imported by every Python process that has this folder on ``PYTHONPATH`` (the ``fake_host_podman`` fixture of ``tests/conftest.py`` puts it there).

It gives ``serve`` (``autoresearch.lab_manager``, or ``tests/serve_driver.py``) the same cleaned ``PATH``
for the lab's ``podman-hpc`` calls that the test itself has, so that the fake runs, never the host's
real one. Other processes (the fakes, which a test starts by the hundred) are left alone: importing
``autoresearch`` takes seconds on a loaded machine.
"""

import os

if "AUTORESEARCH_TEST_HOST_PATH" in os.environ:
    with open("/proc/self/cmdline", "rb") as file:
        words = file.read().split(b"\0")
    if b"autoresearch.lab_manager" in words or any(
        w.endswith(b"serve_driver.py") for w in words
    ):
        from autoresearch import scoring

        scoring.HOST_PATH = os.environ["AUTORESEARCH_TEST_HOST_PATH"]
