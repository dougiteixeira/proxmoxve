# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests changes to common module."""

import json
from pathlib import Path


def test_load_fixture():
    """Test load fixture."""
    fixture = Path(__file__).parent / "fixtures" / "test_data.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    assert data == {"test_key": "test_value"}
