"""Compatibility entry point for the pod updater."""

import os

from app.utils.logger import get_process_log_path, setup_logger


def run() -> None:
    pod_name = os.environ.get('POD_NAME', 'unknown')
    setup_logger(
        get_process_log_path('POD_CACHE_PATH', 'updater', pod_name))

    from app.updater import run as run_updater
    run_updater()


if __name__ == "__main__":
    run()
