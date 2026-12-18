import logging
import os
import re
import sys
import threading
from types import TracebackType
from typing import Any
from collections.abc import Callable, Iterable
from logging.handlers import RotatingFileHandler

log = logging.getLogger()

_HANDLER_MARKER = '_service_fleet_handler'

# Third-party loggers that are too chatty at INFO: geventwebsocket writes an
# access-log line for every HTTP request (including Docker health checks).
NOISY_LOGGERS = ('geventwebsocket.handler',)


LOG_DIR_NAME = 'logs'


def get_process_log_path(cache_env_var: str, process_name: str,
                         instance_name: str | None = None) -> str:
    """Return ``$<cache_env_var>/logs/<process>[-<instance>].log``."""
    cache_path = os.environ.get(cache_env_var)
    if not cache_path:
        sys.exit(f'Environment variable {cache_env_var} is required')
    parts = [process_name]
    if instance_name:
        parts.append(instance_name)
    filename = '-'.join(parts)
    filename = re.sub(r'[^A-Za-z0-9_.-]+', '_', filename)
    return os.path.join(cache_path, LOG_DIR_NAME, f'{filename}.log')


def log_except_hook(exc_type: type[BaseException], exc_value: BaseException,
                    exc_tb: TracebackType | None) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_tb)
        return
    log.error('Unhandled exception',
              exc_info=(exc_type, exc_value, exc_tb))


def log_thread_except_hook(args: threading.ExceptHookArgs) -> None:
    if issubclass(args.exc_type, SystemExit):
        return
    thread_name = args.thread.name if args.thread else 'unknown'
    log.error('Unhandled exception in thread %s', thread_name,
              exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


def get_formatter() -> logging.Formatter:
    return logging.Formatter(
        '%(asctime)s %(levelname)-8s %(name)s: %(message)s')


def _mark_handler[H: logging.Handler](handler: H) -> H:
    setattr(handler, _HANDLER_MARKER, True)
    return handler


def setup_logger(log_path: str, log_level: int = logging.INFO) -> None:
    """Configure console and rotating file output once per process."""
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)

    for handler in root_logger.handlers[:]:
        if getattr(handler, _HANDLER_MARKER, False):
            root_logger.removeHandler(handler)
            handler.close()

    formatter = get_formatter()
    stream_handler = _mark_handler(logging.StreamHandler())
    stream_handler.setFormatter(formatter)

    file_handler = _mark_handler(RotatingFileHandler(
        log_path, maxBytes=2 * 1024 * 1024, backupCount=2,
        encoding='utf-8'))
    file_handler.setFormatter(formatter)

    root_logger.addHandler(stream_handler)
    root_logger.addHandler(file_handler)
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    sys.excepthook = log_except_hook
    threading.excepthook = log_thread_except_hook
    log.info('Logging to %s', log_path)



type ErrorCallback = Callable[[dict[str, Any]], None]


class ErrorCollectHandler(logging.Handler):
    """Pass every ERROR+ record as a plain dict to ``callback``.

    Used to surface errors in the dashboard UI. A thread-local guard drops
    records logged while the callback itself runs (avoids recursion when
    reporting an error fails and is logged).
    """

    MAX_MESSAGE_LEN = 4000
    MAX_DETAILS_LEN = 50000

    def __init__(self, callback: ErrorCallback,
                 ignore_loggers: Iterable[str] = ()):
        super().__init__(logging.ERROR)
        self._callback = callback
        self._ignore_loggers = tuple(ignore_loggers)
        self._local = threading.local()

    def _is_ignored(self, name: str) -> bool:
        return any(name == prefix or name.startswith(prefix + '.')
                   for prefix in self._ignore_loggers)

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(self._local, 'busy', False) or self._is_ignored(
                record.name):
            return
        self._local.busy = True
        try:
            details = None
            if record.exc_info:
                details = logging.Formatter().formatException(
                    record.exc_info)
            elif record.exc_text:
                details = record.exc_text
            self._callback({
                'ts': record.created,
                'level': record.levelname,
                'logger': record.name,
                'message': record.getMessage()[:self.MAX_MESSAGE_LEN],
                'details': details[:self.MAX_DETAILS_LEN] if details else None
            })
        except Exception:
            self.handleError(record)
        finally:
            self._local.busy = False


def install_error_handler(callback: ErrorCallback,
                          ignore_loggers: Iterable[str] = ()
                          ) -> ErrorCollectHandler:
    handler = _mark_handler(ErrorCollectHandler(callback, ignore_loggers))
    logging.getLogger().addHandler(handler)
    return handler
