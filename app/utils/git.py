import os
import re

from app.utils.system import cd, exec_cmd

GIT_ORIGIN_SSH_RE = re.compile(r'git@([^:]+):(.+)')


class RepoError(Exception):
    pass


def _repo_cmd(path: str, cmd: str | list[str],
              silent: bool = False) -> str | None:
    """Run a git command in ``path``; with ``silent`` return ``None``
    instead of raising ``RepoError``."""
    def log_formatter(mess: str, out: str, err: str) -> str:
        return f"{mess}: '{cmd}' for repo '{path}'.\n" \
               f"output: {out} \n\nerror: {err}"

    if not os.path.isdir(path):
        if silent:
            return None
        msg = f"repo '{path}' not found"
        raise RepoError(msg)

    with cd(path):
        cmd = f'git {cmd}' if isinstance(cmd, str) else ['git', *cmd]
        result = exec_cmd(cmd, log_output=False)
        output = result.output
        error = result.stderr

        if not result.is_ok:
            if silent:
                return None
            if 'is not a git command' in error:
                raise RepoError(log_formatter('Unknown command', output, error))
            raise RepoError(log_formatter('Command failed', output, error))

        return f'{output}\n{error}'.strip()


def repo_current_revision_hash(path: str, silent: bool = False) -> str | None:
    return _repo_cmd(path, 'rev-parse HEAD', silent)


def repo_current_branch(path: str, silent: bool = False) -> str | None:
    return _repo_cmd(path, 'branch --show-current', silent)


def repo_current_revision_ts(path: str, silent: bool = False) -> str | None:
    return _repo_cmd(path, 'log -1 --format=%ct', silent)


def get_repo_origin_url(path: str) -> str:
    url = _repo_cmd(path, "remote get-url origin")
    match = GIT_ORIGIN_SSH_RE.match(url)
    if match:
        return f"https://{match.group(1)}/{match.group(2)}"
    return url
