"""Shared test setup.

The application reads its configuration from the environment when its modules
are imported, so the environment is prepared here, before any ``app`` module
is imported by a test. gevent is patched first, as in the master process.
"""
from gevent import monkey

monkey.patch_all()

import logging
import os
import shutil
import tempfile
from collections.abc import Iterator

import pytest

from helpers import TEST_TOKEN, TESTS_DIR

TMP_ROOT = tempfile.mkdtemp(prefix='service-fleet-tests-')

os.environ.update({
    'DASHBOARD_TOKEN': TEST_TOKEN,
    'SECRET_KEY': 'test-secret-key',
    'MASTER_CACHE_PATH': os.path.join(TMP_ROOT, 'master'),
    'MASTER_CONFIG_DIR': os.path.join(TESTS_DIR, 'config'),
    # Refresh instance statuses on every request.
    'STATUS_UPDATE_INTERVAL_SEC': '0',
    'POD_NAME': 'test-pod',
    'POD_CACHE_PATH': os.path.join(TMP_ROOT, 'pod'),
    'DASHBOARD_URL': 'http://127.0.0.1:9',
    # Short delays: pod tests run real bash scripts.
    'CHECK_TIMEOUT_SEC': '5',
    'HEALTHCHECK_RETRY_COUNT': '40',
    'HEALTHCHECK_DELAY_SEC': '0.05',
    'BUSYCHECK_RETRY_COUNT': '3',
    'BUSYCHECK_RETRY_DELAY_SEC': '0.05',
    # Background health checks only in the tests that turn them on.
    'MONITOR_INTERVAL_SEC': '0',
})
for _name in ('DATABASE_URL', 'POD_LOGS_PATH', 'CORS_ALLOWED_ORIGINS'):
    os.environ.pop(_name, None)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    shutil.rmtree(TMP_ROOT, ignore_errors=True)


@pytest.fixture(autouse=True)
def isolate_error_handlers() -> Iterator[None]:
    """Detach error-collecting log handlers installed by other tests or at
    import (the master's handler stores errors in its database) and remove
    the ones a test installs."""
    from app.utils.logger import ErrorCollectHandler

    root = logging.getLogger()
    saved = list(root.handlers)
    for handler in saved:
        if isinstance(handler, ErrorCollectHandler):
            root.removeHandler(handler)
    yield
    root.handlers[:] = saved

