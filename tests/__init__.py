# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The tests. From the repo: python -m unittest

Every name, place, number and key in them is made up."""
import atexit
import os
import shutil
import tempfile

# Before the fence, which only lets a test write in the temporary folder: this
# run gets a temporary folder of its own, deleted when it ends. Under /tmp,
# since a socket file's path has to be short. A Python that a test started is
# fenced already and keeps the run's folder.
if "ASSISTANT_TEST_HITS" not in os.environ:
    _TEMP = tempfile.mkdtemp(prefix="assistant-tests-", dir="/tmp" if os.path.isdir("/tmp") else None)
    _RUN = os.getpid()
    os.environ["TMPDIR"] = tempfile.tempdir = _TEMP

    @atexit.register
    def _clean_up():
        if os.getpid() == _RUN:               # not a copy of this process
            shutil.rmtree(_TEMP, ignore_errors=True)

from tests import fence  # noqa: E402

fence.install()
