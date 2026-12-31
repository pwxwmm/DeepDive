"""Shared pytest fixtures for the offline DeepDive suite."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _reset_accessibility_state():
    """Keep the process-wide accessibility flags from leaking between tests."""
    from deepdive.client import apple_style as aps

    aps.set_accessibility(reduce_motion=False, reduce_transparency=False, increase_contrast=False)
    yield
    aps.set_accessibility(reduce_motion=False, reduce_transparency=False, increase_contrast=False)
