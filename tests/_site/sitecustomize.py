# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loaded by every Python a test starts, so the rules in fence.py hold there too."""
import importlib.util
import os

_spec = importlib.util.spec_from_file_location(
    "_fence", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fence.py"))
_fence = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fence)
_fence.install(child=True)
