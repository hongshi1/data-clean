"""Unit tests for the phone-call head association (no model loading)."""
from __future__ import annotations

from scenario5.cv_stack.phone_call_gate import _head_box, _inside


def test_head_box_is_top_third_with_margin() -> None:
    box = _head_box([100, 100, 200, 300])
    assert box == (90.0, 100, 210.0, 160.0)


def test_phone_near_head() -> None:
    head = _head_box([100, 100, 200, 300])
    assert _inside([120, 130, 140, 150], head)  # centre at (130,140)


def test_phone_at_chest_is_not_near_head() -> None:
    head = _head_box([100, 100, 200, 300])
    assert not _inside([120, 200, 140, 220], head)
