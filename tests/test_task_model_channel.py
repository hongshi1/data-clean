"""Unit tests for the per-task inference channel mapping (no model loading)."""
from __future__ import annotations

import pytest

from scenario5.cv_stack import task_model_channel as ch


def test_all_nine_tasks_mapped() -> None:
    assert set(ch.TASK_MODEL) == {
        "helmet", "mask", "fall", "smoke", "sleep", "phone",
        "count", "vest", "corridor",
    }


def test_msp_shared_by_three_tasks() -> None:
    assert ch.TASK_MODEL["smoke"] == ch.TASK_MODEL["sleep"] == ch.TASK_MODEL["phone"] == "msp"
    assert ch.CLASS_FILTER["smoke"] == {"smoking"}
    assert ch.CLASS_FILTER["sleep"] == {"sleeping"}
    assert ch.CLASS_FILTER["phone"] == {"phone"}


def test_unknown_task_rejected() -> None:
    with pytest.raises(KeyError):
        ch.weights_path("not_a_task")


def test_missing_weights_raise_file_not_found(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(ch, "TASK_DIR", tmp_path)
    with pytest.raises(FileNotFoundError):
        ch.weights_path("mask")
