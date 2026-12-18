"""Compatibility entry point for the pod agent."""

import os

from app.utils.logger import get_process_log_path, setup_logger


def run() -> None:
    pod_name = os.getenv('POD_NAME', 'unknown')
    setup_logger(
        get_process_log_path('POD_CACHE_PATH', 'pod', pod_name))

    from app.pod.agent import PodManager
    PodManager().run()


if __name__ == "__main__":
    run()
