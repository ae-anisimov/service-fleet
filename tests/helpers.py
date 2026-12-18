"""Helpers shared by the tests."""
import os
import time
from collections.abc import Callable

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TEST_TOKEN = 'test-dashboard-token'


def wait_until(condition: Callable[[], object], timeout: float = 10,
               interval: float = 0.02, message: str = 'condition') -> None:
    """Poll ``condition`` (yielding to other greenlets) until it is true."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f'Timed out waiting for {message}')
        time.sleep(interval)
