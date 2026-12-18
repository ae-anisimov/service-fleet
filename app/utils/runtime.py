import os
import json
import time
import signal
import subprocess
from typing import Any
from functools import wraps
from collections.abc import Callable, Iterator

from socketio.exceptions import TimeoutError

from app.utils.logger import log

type LogEntry = dict[str, Any]  # {'ts': float, 'msg': str}
# Socket.IO reply: {'success': True, 'data': ...}
# or {'success': False, 'error': str}
type Message = dict[str, Any]


class LogManager:
    """Action log spooled to a JSON file while its lines are sent to the
    master; the file survives a lost connection and is re-sent later."""
    LOG_EXT = '.json'

    def __init__(self, logs_path: str, log_name: str):
        os.makedirs(logs_path, exist_ok=True)
        self.log_path = self.get_log_fpath(logs_path, log_name)

        self.log_file = open(self.log_path, 'w')
        self.log_file.write('[\n')

        self.first_send = True
        self.has_errors = False

        self._first_line = True
        self._log_buffer: list[LogEntry] = []

    def add(self, line: str) -> None:
        if not line:
            return
        entry = LogManager.gen_entry_log(line)
        self._log_buffer.append(entry)
        if self._first_line:
            self._first_line = False
        else:
            self.log_file.write(',\n')
        json.dump(entry, self.log_file, ensure_ascii=False)

    def get_buffer(self) -> list[LogEntry]:
        return self._log_buffer

    def ready_to_send(self) -> bool:
        return bool(self._log_buffer)

    def drop_buffer(self) -> None:
        self.first_send = False
        self._log_buffer = []

    def close(self) -> None:
        if not self.log_file:
            return
        try:
            self.log_file.write('\n]')
            self.log_file.close()
        # On a master update, init_pod may arrive before the manager has
        # closed the file; writing to it then must not crash the pod.
        except (OSError, ValueError):
            pass
        self.log_file = None

    def remove(self) -> None:
        os.remove(self.log_path)

    @staticmethod
    def get_log_fpath(logs_path: str, name: str) -> str:
        return os.path.join(logs_path, f'{name}{LogManager.LOG_EXT}')

    @staticmethod
    def gen_entry_log(msg: str) -> LogEntry:
        return {'ts': time.time(), 'msg': msg}

    @staticmethod
    def read_log(log_fpath: str) -> list[LogEntry] | None:
        """Entries of a spool file, also of one that was never closed."""
        try:
            with open(log_fpath) as f:
                content = f.read().strip()
        except OSError:
            return None
        if not content:
            return None
        if not content.endswith(']'):
            content += ']'
        try:
            log_entries = json.loads(content)
        except json.JSONDecodeError:
            return None
        return log_entries or None

    @staticmethod
    def iter_logs(logs_path: str, expected_ids: set[str],
                  excluded_ids: set[str] | None = None
                  ) -> Iterator[tuple[str, str, list[LogEntry]]]:
        """Yield ``(path, name, entries)`` of spooled logs to re-send.

        Files of unknown targets and empty files are deleted."""
        if excluded_ids is None:
            excluded_ids = set()
        if not os.path.isdir(logs_path):
            os.makedirs(logs_path)
        for fname in os.listdir(logs_path):
            fpath = os.path.join(logs_path, fname)
            # Only touch our own JSON spool files: never delete anything else
            # that may live in a misconfigured POD_LOGS_PATH.
            if (not fname.endswith(LogManager.LOG_EXT)
                    or not os.path.isfile(fpath)):
                continue
            name = fname[:-len(LogManager.LOG_EXT)]
            if name in excluded_ids:
                continue
            if name not in expected_ids:
                os.remove(fpath)
                continue
            log_entries = LogManager.read_log(fpath)
            if not log_entries:
                os.remove(fpath)
                continue
            yield fpath, name, log_entries


class ProcessError(Exception):
    pass


def iter_process(script_path: str | None = None,
                 command: list[str] | None = None,
                 start_new_session: bool = False) -> Iterator[str]:
    """Yield each output line of a process as soon as it is printed; raise
    ``ProcessError`` on a non-zero exit code."""
    process = get_process(script_path, command, start_new_session)
    for line in process.stdout:
        yield line.rstrip()
    returncode = process.wait()
    if returncode:
        cmd = command if command else script_path
        error = f'Process "{cmd}" failed with exit code {returncode}'
        yield f'ERROR: {error}'
        raise ProcessError(error)


def get_process(script_path: str | None, command: list[str] | None = None,
                start_new_session: bool = False) -> subprocess.Popen[str]:
    if script_path is not None:
        args = ['nohup', 'bash', script_path]
    elif command is not None:
        args = command
    else:
        raise RuntimeError('Must provide either a script or command')
    return subprocess.Popen(
        args,
        # No terminal input: GNU nohup would otherwise print "ignoring
        # input" into the output when the pod is started from a terminal.
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        # Not the locale encoding, which differs between hosts and service
        # managers; a stray non-UTF-8 byte must not abort the action.
        encoding='utf-8',
        errors='replace',
        bufsize=1,
        start_new_session=start_new_session
    )


PROCESS_TIMEOUT_RETURNCODE = 124  # same code as coreutils `timeout`


def run_process(script_path: str | None = None,
                command: list[str] | None = None,
                timeout: float | None = None) -> tuple[str, int]:
    """Run to completion and return ``(output, returncode)``.

    With ``timeout`` the process runs in its own session; on expiry the whole
    process group is killed and ``PROCESS_TIMEOUT_RETURNCODE`` is returned.
    """
    process = get_process(
        script_path, command, start_new_session=timeout is not None)
    try:
        output, _ = process.communicate(timeout=timeout)
        returncode = process.returncode
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        output, _ = process.communicate()
        returncode = PROCESS_TIMEOUT_RETURNCODE
        log.warning(f'Process "{script_path or command}" timed out after '
                    f'{timeout} s and was killed')
    # Strip only the right side: a URL health check may return just the
    # status code with no body, and the check would then fail.
    return output.rstrip(), returncode


def handle_error_message(e: BaseException, name: str) -> str:
    log.error('%s: unhandled exception %r', name, e, exc_info=e)
    message = str(e)
    if not message:
        message = 'Timed out' if isinstance(e, TimeoutError) else repr(e)
    return message


def handle_errors(name: str
                  ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Log an exception of the wrapped handler and return it as an error
    message instead of raising."""
    def wrapper(func: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(func)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            try:
                return func(*args, **kwargs)
            # Not BaseException: KeyboardInterrupt, SystemExit and gevent's
            # GreenletExit must propagate.
            except Exception as e:
                return gen_error_msg(handle_error_message(e, name))

        return wrapped

    return wrapper


def gen_error_msg(error: str) -> Message:
    return {
        'success': False,
        'error': error
    }


def gen_msg(data: Any = None) -> Message:
    return {
        'success': True,
        'data': data
    }
