"""Tests for verdict-only case utility behavior."""

from __future__ import annotations

import pytest


def test_case_utils_no_longer_exports_baseline_results_reference():
    with pytest.raises(ImportError):
        exec("from testpilot.core.case_utils import baseline_results_reference", {})
