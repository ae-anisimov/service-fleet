import os
import shlex
import hashlib
import threading
import contextlib
from enum import StrEnum
from subprocess import PIPE, Popen
from typing import Any, NamedTuple
from collections.abc import Callable, Generator, Iterable, Iterator

home = os.path.expanduser('~')
system_files_ext = {'.DS_Store', 'Thumbs.db'}


class CallResult(NamedTuple):
    code: int
    output: str
    stderr: str
    is_ok: bool


class ValuesStrEnum(StrEnum):
    """``StrEnum`` with helpers for validating plain strings, such as
    values received from the browser or a pod."""

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]

    @classmethod
    def has(cls, value: object) -> bool:
        return value in cls.values()


class AtomicCounter:
    def __init__(self, initial: float = 0):
        self._value = initial
        self._lock = threading.Lock()

    def add(self, num: float = 1) -> float:
        with self._lock:
            self._value += num
            return self._value

    @property
    def value(self) -> float:
        return self._value


@contextlib.contextmanager
def cd(newdir: str,
       cleanup: Callable[[], None] | None = None) -> Iterator[None]:
    try:
        prevdir = os.getcwd()
    except OSError:
        os.chdir(home)
        prevdir = home

    try:
        os.chdir(newdir)
        yield
    finally:
        os.chdir(prevdir)
        if cleanup:
            cleanup()


def ensure_dir_exists(full_path: str) -> bool:
    if not full_path:
        return False
    os.makedirs(full_path, exist_ok=True)
    return True


def ensure_dir_exists_for_file(path: str) -> bool:
    dirname, _ = os.path.split(path)
    return ensure_dir_exists(dirname)


def flatten(items: Any) -> Iterator[Any]:
    """Yield the leaves of arbitrarily nested iterables (strings, bytes and
    dicts are leaves); ``None`` yields nothing."""
    if items is None:
        return
    if isinstance(
            items, Iterable) and not isinstance(items, (str, bytes, dict)):
        for x in items:
            yield from flatten(x)
    else:
        yield items


def write_to_file_if_changed(content: str, fpath: str) -> bool:
    already_exists = os.path.isfile(fpath)
    new_content_bytes = content.encode()
    old_content_bytes = None
    if already_exists and os.path.getsize(fpath) == len(new_content_bytes):
        with open(fpath, 'rb') as f:
            old_content_bytes = f.read()

    if new_content_bytes != old_content_bytes:
        ensure_dir_exists_for_file(fpath)
        with open(fpath, 'wb') as out:
            out.write(new_content_bytes)
            return True
    return False


def exec_cmd(cmd: str | list[str], shell: bool = False,
             without_split: bool = False,
             log_output: bool = True) -> CallResult:
    from app.utils.logger import log

    if log_output:
        log.debug(f"command: {cmd}")

    if isinstance(cmd, str) and not without_split:
        cmd = shlex.split(cmd)

    p = Popen(cmd, stdout=PIPE, stderr=PIPE, shell=shell)
    output, stderr = p.communicate()
    output = output.decode(errors='replace')
    stderr = stderr.decode(errors='replace')

    if log_output:
        log.debug(f"output: {output}")

    is_ok = not p.returncode
    if not is_ok and log_output:
        log.error(f"command failed: {cmd}")
        log.error(f"output: '{output}'")
        log.error(f"stderr: '{stderr}'")

    return CallResult(
        code=p.returncode, output=output, stderr=stderr, is_ok=is_ok)


def md5_for_file(fname: str) -> str:
    """MD5 hex digest of a file, read in chunks."""
    md5 = hashlib.md5()
    with open(fname, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            md5.update(chunk)
    return md5.hexdigest()


def find_files(path: str, endswith: str | None = None
               ) -> Generator[tuple[str, str], None, None]:
    """Yield ``(file name, file path)`` for files under ``path``, skipping
    OS metadata files."""
    for root, _dirs, fnames in os.walk(path):
        for fname in fnames:
            if fname in system_files_ext:
                continue
            if endswith and not fname.endswith(endswith):
                continue
            yield fname, os.path.join(root, fname)


def merge_dicts(dict1: dict, dict2: dict) -> None:
    """Recursively merge ``dict2`` into ``dict1`` in place."""
    for key, value2 in dict2.items():
        value1 = dict1.get(key)
        if isinstance(value1, dict) and isinstance(value2, dict):
            merge_dicts(value1, value2)
            continue
        dict1[key] = value2
