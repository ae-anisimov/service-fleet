"""Compatibility entry point for the master dashboard."""

from gevent import monkey

monkey.patch_all()

from app.utils.logger import get_process_log_path, setup_logger


def run() -> None:
    setup_logger(
        get_process_log_path('MASTER_CACHE_PATH', 'master'))

    from app.master.server import run as run_master
    run_master()


if __name__ == "__main__":
    run()
