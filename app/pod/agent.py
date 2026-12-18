import os
import re
import sys
import json
import shlex
import time
import tempfile
import threading
from typing import Any
from collections.abc import Iterable, Iterator

import socketio

BASE_PATH = os.path.dirname(os.path.abspath(__file__))
# The checkout the agent runs from: updater.py is there.
ROOT_PATH = os.path.dirname(os.path.dirname(BASE_PATH))

from app.config.pod import POD_NAME_TITLE, PodConst, cmd_escape_str, get_command
from app.config.types import (
    Commands, InstanceConfigData, Namespaces, PodConfigData, Status)
from app.pod.namespaces import ErrorReporter, PodNamespace
from app.utils.git import (
    repo_current_branch, repo_current_revision_hash, repo_current_revision_ts)
from app.utils.logger import log
from app.utils.runtime import (
    LogEntry, LogManager, Message, ProcessError, gen_error_msg, gen_msg,
    get_process, handle_errors, iter_process, run_process)
from app.utils.system import AtomicCounter, write_to_file_if_changed

COMMIT_WITH_TS_REGEX = re.compile(r'^([0-9a-f]{40})\n(\d{10})$')
Const = PodConst()

type Env = list[tuple[str, Any]]  # ordered (name, value); None means unset
type Scripts = dict[str, str | None]  # script role -> path, None if not set up


def get_log_file(script_builder: 'ShellScriptBuilder',
                 log_fpath: str) -> str | None:
    """Tail of a log file (``LOG_TAIL_KB``)."""
    if not log_fpath:
        return None
    script_fpath = script_builder.dump_get_log_script(log_fpath)
    stdout, _ = run_process(script_path=script_fpath)
    return stdout


def get_log_paths(script_builder: 'ShellScriptBuilder',
                  logs: list[str]) -> list[str]:
    """Expand log paths (globs, env variables) in the instance env."""
    if not logs:
        return []
    script_fpath = script_builder.dump_get_log_names_script(logs)
    stdout, _ = run_process(script_path=script_fpath)
    return stdout.splitlines()


def get_log_names(log_paths: Iterable[str]) -> list[str]:
    return [os.path.basename(log_path) for log_path in log_paths]


def get_expected_status_result(script_fpath: str) -> dict[str, Any]:
    with open(f'{script_fpath}.expected_result.json') as f:
        return json.load(f)


def dump_expected_status_result(script_fpath: str, data: dict[str, Any],
                                check_by_url: bool, overwrite: bool) -> bool:
    fpath = f'{script_fpath}.expected_result.json'
    if not overwrite and os.path.isfile(fpath):
        return False

    expected_result = data.get('expected_result', {})
    expected_result = {
        'codes': expected_result.get('codes', [200 if check_by_url else 0]),
        'regex': expected_result.get('regex', ''),
        'check_by_url': check_by_url
    }
    return write_to_file_if_changed(
        content=json.dumps(expected_result, indent=4), fpath=fpath)


class InstanceIsBusy(Exception):
    pass


class GetStatusError(Exception):
    pass


class ShellScriptBuilder:
    UPDATER_PY = 'updater.py'

    def __init__(self, instance_id: str, instance_env: Env):
        self.instance_id = instance_id
        self.instance_env = instance_env

        self.scripts_dir = f'{Const.POD_CACHE_PATH}/scripts'
        os.makedirs(self.scripts_dir, exist_ok=True)

    @property
    def _header(self) -> list[str]:
        return ["#!/bin/bash", "set -e"]

    @property
    def _variables(self) -> list[str]:
        return [
            f'unset {key}' if value is None else (
                f'export {key}={cmd_escape_str(value)}')
            for key, value in self.instance_env or []
        ]

    def _make_script_fpath(self, script_name: str) -> str:
        return f'{self.scripts_dir}/{self.instance_id}.{script_name}.sh'

    def _build(self, script_name: str, script_lines: list[str],
               overwrite: bool = True) -> tuple[str, bool]:
        """Write a script with the env header; return ``(path, changed)``."""
        fpath = self._make_script_fpath(script_name)
        if not overwrite and os.path.isfile(fpath):
            return fpath, False

        script_lines = (
                self._header + [''] + self._variables + [''] + script_lines)

        return fpath, write_to_file_if_changed(
            content='\n'.join(script_lines) + '\n', fpath=fpath)

    def dump_env_script(self, overwrite: bool) -> str:
        script_fpath, _ = self._build(
            script_name='env',
            script_lines=[],
            overwrite=overwrite)
        return script_fpath

    def dump_get_status_script(self, script_name: str, data: dict[str, Any],
                               overwrite: bool) -> tuple[str | None, bool]:
        if not data:
            return None, False
        url = data.get('url')
        check_by_url = False
        if url:
            fmt = cmd_escape_str("\n%{http_code}")
            url = cmd_escape_str(url)
            max_time = cmd_escape_str(str(Const.CHECK_TIMEOUT_SEC))
            cmd = [f'curl -s --max-time {max_time} -w {fmt} {url}']
            check_by_url = True
        else:
            cmd = get_command(data)
        if not cmd:
            return None, False
        script_fpath = self._make_script_fpath(script_name)
        status_result_changed = False
        if dump_expected_status_result(
                script_fpath, data, check_by_url, overwrite):
            overwrite = True
            status_result_changed = True
        _, script_changed = self._build(
            script_name=script_name, script_lines=cmd, overwrite=overwrite)
        return script_fpath, script_changed or status_result_changed

    def dump_get_revision_script(self, repo_path: str | None,
                                 overwrite: bool) -> str | None:
        if not repo_path:
            return None
        script_fpath, _ = self._build(
            script_name='revision',
            script_lines=[
                f'git -C {cmd_escape_str(repo_path)} log -1 --format="%H%n%ct"'
            ],
            overwrite=overwrite)
        return script_fpath

    def dump_get_version_script(self, data: InstanceConfigData,
                                overwrite: bool) -> str | None:
        cmd = get_command(data.custom.get('version') or {})
        if not cmd:
            return None
        script_fpath, _ = self._build(
            script_name='version', script_lines=cmd, overwrite=overwrite)
        return script_fpath

    def dump_get_branch_script(self, repo_path: str | None,
                               overwrite: bool) -> str | None:
        if not repo_path:
            return None
        script_fpath, _ = self._build(
            script_name='branch',
            script_lines=[
                f'git -C {cmd_escape_str(repo_path)} branch --show-current'
            ],
            overwrite=overwrite)
        return script_fpath

    def dump_get_log_script(self, log_path: str) -> str:
        limit = '${LOG_TAIL_KB}k'
        esc_log_path = cmd_escape_str(log_path)
        script_lines = [
            # 64 KB when the configuration does not set it.
            'LOG_TAIL_KB="${LOG_TAIL_KB:-64}"',
            f'[ ! -f {esc_log_path} ] && echo "File not found" && exit 1',
            f'[ ! -s {esc_log_path} ] && echo "Empty file" && exit 1',
            f'FILE_SIZE=$(wc -c < {esc_log_path} | tr -d " ")',
            'if [ "$FILE_SIZE" -le $((LOG_TAIL_KB * 1024)) ]; then',
            f'    cat {esc_log_path}',
            'else',
            f'    tail -c "{limit}" {esc_log_path} | sed "1d"',
            'fi'
        ]
        script_fpath, _ = self._build(
            script_name='get_log', script_lines=script_lines, overwrite=True)
        return script_fpath

    def dump_get_log_names_script(self, logs: list[str]) -> str:
        script_fpath, _ = self._build(
            script_name='get_log_names',
            script_lines=[
                f'echo {cmd_escape_str(log_fpath)}' for log_fpath in logs
            ],
            overwrite=True)
        return script_fpath

    def dump_start_cmd_script(self,
                              data: InstanceConfigData | PodConfigData,
                              overwrite: bool) -> str | None:
        cmd = get_command(data.start)
        if not cmd:
            return None
        script_fpath, _ = self._build(
            script_name='start', script_lines=cmd, overwrite=overwrite)
        return script_fpath

    def gen_start_script(self) -> Iterator[str]:
        script_fpath = self._make_script_fpath('start')
        yield f'bash {cmd_escape_str(script_fpath)}'

    def dump_stop_cmd_script(self,
                             data: InstanceConfigData | PodConfigData,
                             overwrite: bool) -> str | None:
        cmd = get_command(data.stop)
        if not cmd:
            return None
        script_fpath, _ = self._build(
            script_name='stop', script_lines=cmd, overwrite=overwrite)
        return script_fpath

    def gen_stop_script(self) -> Iterator[str]:
        stop_script_fpath = self._make_script_fpath('stop')
        old_fpath = f'{stop_script_fpath}.old.sh'
        if not os.path.isfile(old_fpath) and os.path.isfile(stop_script_fpath):
            os.rename(stop_script_fpath, old_fpath)
        yield f'bash "{old_fpath}" || echo "stop failed"'
        yield f'rm -f "{old_fpath}"'
        # Not `[ "$X" > 0 ]`: inside [ ] that redirects to a file named "0".
        yield 'sleep "${SLEEP_AFTER_STOP_SEC:-0}"'

    @staticmethod
    def gen_fetch_repo_script(repo_path: str | None,
                              revision: str) -> Iterator[str]:
        """Fetch ``origin`` and check that the revision exists. Runs before
        the stop step: a typo or an unreachable remote fails the update
        while the service still runs."""
        if not repo_path:
            yield 'echo "No repository path in the configuration" >&2'
            yield 'exit 1'
            return
        git = f'git -C {shlex.quote(repo_path)}'
        # The revision is typed by a user: quoted, and never a git option.
        yield f'REVISION={shlex.quote(revision)}'
        yield ('case "$REVISION" in \'\'|-*) '
               'echo "Invalid revision: \'$REVISION\'" >&2; exit 1;; esac')
        yield f'{git} fetch --prune origin'
        yield (f'if ! {git} rev-parse --verify --quiet '
               f'"refs/remotes/origin/$REVISION^{{commit}}" >/dev/null '
               f'&& ! {git} rev-parse --verify --quiet '
               f'"$REVISION^{{commit}}" >/dev/null; then')
        yield '    echo "Unknown revision: \'$REVISION\'" >&2'
        yield '    exit 1'
        yield 'fi'

    @classmethod
    def gen_update_repo_script(cls,
                               data: PodConfigData | InstanceConfigData,
                               repo_path: str) -> Iterator[str]:
        before_cmd = get_command(data.repo.get('before', {}))
        if before_cmd:
            yield from before_cmd

        yield from cls.gen_checkout_script(repo_path)

        after_cmd = get_command(data.repo.get('after', {}))
        if after_cmd:
            yield from after_cmd

    @staticmethod
    def gen_checkout_script(repo_path: str) -> Iterator[str]:
        """Check out the fetched ``$REVISION``: a branch is fast-forwarded
        to the remote one (a diverged local branch fails the update), a tag
        or a commit is checked out detached."""
        git = f'git -C {shlex.quote(repo_path)}'
        yield (f'if {git} show-ref --verify --quiet '
               f'"refs/remotes/origin/$REVISION"; then')
        yield (f'    if {git} show-ref --verify --quiet '
               f'"refs/heads/$REVISION"; then')
        yield f'        {git} checkout -q "$REVISION"'
        yield '    else'
        yield (f'        {git} checkout -q -b "$REVISION" '
               f'--track "origin/$REVISION"')
        yield '    fi'
        yield f'    {git} merge -q --ff-only "origin/$REVISION"'
        yield 'else'
        yield f'    {git} checkout -q --detach "$REVISION"'
        yield 'fi'
        yield f'echo "Checked out $({git} log -1 --format="%h %s")"'

    @staticmethod
    def gen_update_custom_script(data: InstanceConfigData,
                                 revision: str) -> Iterator[str]:
        yield f'REVISION={shlex.quote(revision)}'
        update_cmd = get_command(data.custom['update'])
        yield from update_cmd

    def dump_update_cmd_script(self,
                               data: PodConfigData | InstanceConfigData,
                               repo_path: str,
                               revision: str,
                               should_start: bool = True) -> str:
        script_lines: list[str] = []
        if data.repo:
            script_lines.extend(self.gen_fetch_repo_script(repo_path, revision))

        stop_cmd = get_command(data.stop)
        if stop_cmd:
            script_lines.extend(self.gen_stop_script())

        if data.repo:
            script_lines.extend(self.gen_update_repo_script(data, repo_path))
        else:
            script_lines.extend(self.gen_update_custom_script(data, revision))

        start_cmd = get_command(data.start)
        if start_cmd and should_start:
            script_lines.extend(self.gen_start_script())

        script_fpath, _ = self._build(
            script_name='update', script_lines=script_lines, overwrite=True)
        return script_fpath

    def dump_updater_script(self,
                            data: PodConfigData,
                            repo_path: str,
                            revision: str,
                            username: str) -> str:
        update_script_fpath = self.dump_update_cmd_script(
            data=data,
            revision=revision,
            repo_path=repo_path)
        script_fpath, _ = self._build(
            script_name='updater',
            script_lines=[
                f'"$POD_PYTHON_PATH" "$POD_TOOLS_PATH/{self.UPDATER_PY}" '
                f'--script {shlex.quote(update_script_fpath)} '
                f'--username {shlex.quote(username)}'
            ],
            overwrite=True)
        return script_fpath


class InstanceManager:
    def __init__(self, instance_id: str, pod_env: Env,
                 data: InstanceConfigData):
        self.id = instance_id
        self.data = data

        env_dict: dict[str, Any] = {
            'SERVICE_NAME': data.service_name,
            'INSTANCE_NAME': data.instance_name,
            'INSTANCE_ID': instance_id
        }
        env_dict.update((f'INSTANCE_PORT_{i}', port)
                        for i, port in enumerate(data.ports))
        env = pod_env.copy()
        env.extend(env_dict.items())
        env.extend((k, v) for k, v in data.env if k not in env_dict)

        if data.url:
            env.append(('INSTANCE_URL', data.url))

        self.script_builder = ShellScriptBuilder(instance_id, env)

        self.is_updating = False
        self.disconnected = False
        # Each master message is handled in its own thread: don't stack
        # health checks of one instance on top of each other.
        self.refresh_lock = threading.Lock()
        self.status: Status | None = None
        self.revision: dict[str, Any] | None = None
        self.url: str | None = None
        self._last_state: dict[str, Any] | None = None
        self.log_paths = get_log_paths(self.script_builder, data.logs)

        self.scripts = self._dump_scripts(overwrite=False)
        self._update_revision_and_url()

    @property
    def repo_path(self) -> str | None:
        return self.data.repo.get('path')

    def _dump_scripts(self, overwrite: bool) -> Scripts:
        scripts: Scripts = {
            'branch': self.script_builder.dump_get_branch_script(
                self.repo_path, overwrite),
            'revision': self.script_builder.dump_get_revision_script(
                self.repo_path, overwrite),
            'version': self.script_builder.dump_get_version_script(
                self.data, overwrite),
            'start_cmd': self.script_builder.dump_start_cmd_script(
                self.data, overwrite),
            'stop_cmd': self.script_builder.dump_stop_cmd_script(
                self.data, overwrite),
            'env': self.script_builder.dump_env_script(overwrite)
        }
        check_map = {
            'healthcheck': self.data.healthcheck,
            'busycheck': self.data.busycheck,
        }
        for script_name, data in check_map.items():
            script_fpath, _ = self.script_builder.dump_get_status_script(
                script_name=script_name, data=data, overwrite=overwrite)
            scripts[script_name] = script_fpath
        return scripts

    def _update_revision_and_url(self) -> None:
        try:
            self.revision = self._get_revision()
        except Exception:
            log.exception(f'Failed to get revision of instance {self.id}')
            self.revision = None
        try:
            self.url = self._get_url()
        except Exception:
            log.exception(f'Failed to get URL of instance {self.id}')
            self.url = None

    def _get_url(self) -> str | None:
        """``INSTANCE_URL`` with env variables expanded."""
        if not self.data.url:
            return None
        with tempfile.TemporaryDirectory() as tmp_dir:
            sh_fpath = os.path.join(tmp_dir, 'get_url.sh')
            with open(sh_fpath, 'w') as f:
                env_fpath = cmd_escape_str(self.scripts['env'])
                f.write(f'source {env_fpath}\n')
                f.write('echo "$INSTANCE_URL"')
            stdout, returncode = run_process(script_path=sh_fpath)
            return stdout.strip() if returncode == 0 else None

    @staticmethod
    def _is_instance_pass_check(script_fpath: str) -> bool:
        data = get_expected_status_result(script_fpath)
        expected_codes = data['codes']
        expected_regex = data['regex']
        check_by_url = data['check_by_url']
        # The process timeout is a backstop for command checks and for
        # scripts generated before curl got --max-time.
        stdout, code = run_process(
            script_path=script_fpath, timeout=Const.CHECK_TIMEOUT_SEC + 5)
        regex_pass = bool(
            not expected_regex or re.search(expected_regex, stdout))
        if not expected_codes:
            return regex_pass
        if check_by_url:
            code_pass = stdout.endswith(
                tuple(f'\n{code}' for code in expected_codes))
        else:
            code_pass = code in expected_codes
        return code_pass and regex_pass

    def _is_busy(self) -> bool:
        script_fpath = self.scripts.get('busycheck')
        if not script_fpath:
            return False
        return self._is_instance_pass_check(script_fpath)

    def _wait_for_instance(self) -> Iterator[str]:
        try_counter = 0
        while try_counter < Const.BUSYCHECK_RETRY_COUNT:
            if self._is_busy():
                try_counter += 1
                yield (f"Waiting for instance {self.id}... Attempt "
                       f"{try_counter}/{Const.BUSYCHECK_RETRY_COUNT}")
                time.sleep(Const.BUSYCHECK_RETRY_DELAY_SEC)
                continue
            return
        raise InstanceIsBusy('Instance is busy')

    def get_status_internal(self) -> Status:
        script_fpath = self.scripts.get('healthcheck')
        if not script_fpath:
            return Status.IDLE

        if not self._is_instance_pass_check(script_fpath):
            return Status.DEAD
        return Status.ALIVE

    def get_status(self) -> Status:
        if self.is_updating:
            return Status.UPDATING

        return self.get_status_internal()

    def _get_revision(self) -> dict[str, Any] | None:
        """Git branch/commit of a repo instance, or the version reported by
        a custom instance."""
        if self.scripts['revision']:
            branch, returncode = run_process(self.scripts['branch'])
            if returncode != 0:
                return None
            stdout, returncode = run_process(self.scripts['revision'])
            if returncode != 0:
                return None
            match = COMMIT_WITH_TS_REGEX.fullmatch(stdout)
            if match:
                return {
                    'branch': branch,
                    'hash': match.group(1),
                    'ts': int(match.group(2)),
                    'has_update': True
                }
        has_update = bool(self.data.custom.get('update', {}).get('cmd'))
        result: dict[str, Any] = dict(has_update=has_update)
        if self.scripts['version']:
            regex = self.data.custom['version'].get('regex')
            if not regex:
                return None
            stdout, returncode = run_process(self.scripts['version'])
            if returncode == 0:
                match = re.search(regex, stdout)
                if match:
                    version = match.group(1)
                    result['version'] = version
                    return result
        if has_update:
            return result
        return None

    def update_state(self, status: Status | None
                     ) -> tuple[bool, dict[str, Any]]:
        """Set the given status or run the health check; return
        ``(changed, state)``."""
        new_status = status if status else self.get_status()
        state = dict(
            id=self.id, status=new_status, revision=self.revision, url=self.url)
        # Compare the whole state: an update can change the revision while
        # the status stays the same.
        updated = state != self._last_state
        self.status = new_status
        self._last_state = state
        return updated, state

    def _iter_start_cmd(self) -> Iterator[str]:
        script_fpath = self.scripts.get('start_cmd')
        if not script_fpath:
            yield f"Can't run 'Start' command for {self.id}: invalid config"
            return

        yield f'Exec "Start" command for {self.id}'
        yield from iter_process(script_path=script_fpath)
        yield 'Done.'

    def _iter_stop_cmd(self) -> Iterator[str]:
        yield 'Checking if instance is busy'
        yield from self._wait_for_instance()

        script_fpath = self.scripts.get('stop_cmd')
        if not script_fpath:
            yield f"Can't run 'Stop' command for {self.id}: invalid config"
            return

        yield f'Exec "Stop" command for {self.id}'
        yield from iter_process(script_path=script_fpath)
        yield 'Done.'

    def _iter_update_cmd(self, revision: str,
                         restart: bool | None) -> Iterator[str]:
        yield 'Checking if instance is busy'
        yield from self._wait_for_instance()
        yield 'Checking if config has changed'
        _, changed = self.script_builder.dump_get_status_script(
            script_name='busycheck', data=self.data.busycheck, overwrite=True)
        if changed:
            yield 'Config is changed, checking if instance is busy'
            yield from self._wait_for_instance()
        else:
            yield 'Config not changed'

        yield f'Exec "Update" command for {self.id} with restart flag={restart}'
        script_fpath = self.script_builder.dump_update_cmd_script(
            data=self.data,
            revision=revision,
            repo_path=self.repo_path,
            should_start=restart)
        self.scripts = self._dump_scripts(overwrite=True)
        yield from iter_process(
            script_path=script_fpath, start_new_session=True)
        yield 'Done.'

    def iter_cmd(self, cmd: str, username: str | None,
                 restart: bool | None,
                 args: dict[str, Any] | None) -> Iterator[str]:
        """Run a command and yield its log lines."""
        if username:
            yield f'Triggered by {username}'
        if self.data.update_only and cmd != Commands.UPDATE:
            yield f"Can't run '{cmd}' command for {self.id}: forbidden command"
            return
        try:
            if cmd == Commands.START:
                yield from self._iter_start_cmd()
            elif cmd == Commands.STOP:
                yield from self._iter_stop_cmd()
            elif cmd == Commands.UPDATE:
                yield from self._iter_update_cmd(args['revision'], restart)
                self._update_revision_and_url()
        except ProcessError as e:
            log.error(f'Process error for instance {self.id}: {e}')
        except InstanceIsBusy:
            yield f"Can't run '{cmd}' command for {self.id}: instance is busy"


class PodManager:
    def __init__(self):
        self.instances: dict[str, InstanceManager] = {}
        self.instance_busy_counter = AtomicCounter(0)
        # Instances whose action was running when the master connection was
        # lost: their spooled log is sent by the action itself, not by
        # init_pod.
        self.updating_on_disconnect: set[str] = set()

        self.data: PodConfigData | None = None
        self.script_builder: ShellScriptBuilder | None = None
        self.scripts: Scripts = {}
        self.is_updating = False
        self.log_paths: list[str] = []

        self.sio = socketio.Client(reconnection=False)
        self.namespace = PodNamespace(self.sio, Namespaces.POD, self)
        self.error_reporter = ErrorReporter(self.namespace)
        self._monitor_thread: threading.Thread | None = None
        self.monitor_stop = threading.Event()

    def start_monitor(self) -> None:
        """Start the background health checks once (they survive
        reconnections)."""
        if Const.MONITOR_INTERVAL_SEC <= 0:
            return
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop, name='monitor', daemon=True)
        self._monitor_thread.start()

    def _monitor_loop(self) -> None:
        """Check every instance each MONITOR_INTERVAL_SEC; changes are sent
        to the master, so open pages see a failure without reloading."""
        error_logged = False
        while not self.monitor_stop.wait(Const.MONITOR_INTERVAL_SEC):
            if self.is_updating:
                break
            if not self.namespace.is_connected:
                continue
            try:
                self.refresh_instances(list(self.instances))
                error_logged = False
            except Exception:
                # Once per streak, not every interval.
                if not error_logged:
                    log.exception('Background health check failed')
                    error_logged = True

    def run(self) -> None:
        """Connect to the master and reconnect until the pod updates."""
        # Log a connection problem once, not on every retry.
        error_logged = False
        while not self.is_updating:
            try:
                headers = {
                    'Authorization': Const.DASHBOARD_TOKEN,
                    'Pod-Name': Const.POD_NAME,
                    'Revision-Branch': repo_current_branch(BASE_PATH, True),
                    'Revision-Hash': repo_current_revision_hash(
                        BASE_PATH, True),
                    'Revision-TS': repo_current_revision_ts(BASE_PATH, True)
                }
                self.sio.connect(
                    url=Const.DASHBOARD_URL,
                    headers=headers,
                    namespaces=[Namespaces.POD])
                if error_logged:
                    log.info('Connection restored')
                    error_logged = False
            except BaseException as e:
                if not error_logged:
                    log.exception(f'Pod connection error: {e!r}')
                    error_logged = True
                time.sleep(Const.RECONNECT_RETRY_INTERVAL_SEC)
                continue

            try:
                self.sio.wait()
            except KeyboardInterrupt:
                break
            except BaseException as e:
                if not error_logged:
                    log.exception(f'Pod error: {e!r}')
                    error_logged = True
            time.sleep(Const.RECONNECT_RETRY_INTERVAL_SEC)

    @staticmethod
    def _wait_for_status(instance: InstanceManager,
                         expected_statuses: Iterable[Status], retries: int,
                         delay: float) -> Status | None:
        status = None
        for _ in range(retries):
            status = instance.get_status_internal()
            if status in expected_statuses:
                return status
            time.sleep(delay)
        return status

    def _update_instance_state(self, instance: InstanceManager,
                               status: Status | None = None) -> None:
        if not self.namespace.is_connected:
            return
        updated, state = instance.update_state(status)
        if updated:
            self.namespace.emit('update_instance_state', data=state)
            log.info(f'Update instance state emitted for {instance.id}')

    def _wait_for_instance_status(self, instance: InstanceManager,
                                  expected_status: Status) -> Status | None:
        return self._wait_for_status(
            instance=instance,
            expected_statuses=(expected_status, Status.IDLE),
            retries=Const.HEALTHCHECK_RETRY_COUNT,
            delay=Const.HEALTHCHECK_DELAY_SEC)

    def _append_action_log(self, log_manager: LogManager,
                           instance: InstanceManager, final: bool) -> None:
        if instance.disconnected:
            return
        try:
            self.namespace.append_action_log(instance.id, log_manager, final)
        except Exception:
            self._on_instance_disconnected(instance)
            if not log_manager.has_errors:
                log.exception(
                    f'Failed to send action log of instance {instance.id}')

    @staticmethod
    def connect_master() -> None:
        log.info('Connected to master')

    def _on_instance_disconnected(self, instance: InstanceManager) -> None:
        instance.disconnected = True
        if instance.is_updating:
            self.updating_on_disconnect.add(instance.id)

    @handle_errors(POD_NAME_TITLE)
    def disconnect_master(self) -> None:
        for instance in self.instances.values():
            self._on_instance_disconnected(instance)
        log.info('Disconnected from master')

    def _dump_scripts(self, overwrite: bool) -> None:
        self.scripts = {
            'start_cmd': self.script_builder.dump_start_cmd_script(
                self.data, overwrite),
            'stop_cmd': self.script_builder.dump_stop_cmd_script(
                self.data, overwrite),
            'env': self.script_builder.dump_env_script(overwrite)
        }

    def init_pod(self, pod_id: str, pod_data: dict[str, Any],
                 instances: dict[str, dict[str, Any]]) -> Message:
        """Apply the configuration sent by the master on connect."""

        self.data = PodConfigData.create(**pod_data)

        pod_global_env: dict[str, Any] = {}
        pod_data_env: dict[str, Any] = {
            'INSTANCE_ID': pod_id,
        }
        pod_data_env.update(pod_global_env)
        pod_data_env.update(Const.serialized())
        pod_config_env = [
            (k, v)
            for k, v in self.data.env
            if k not in pod_data_env
        ]
        pod_global_env.update(pod_config_env)
        pod_data_env.update(pod_config_env)
        # The running agent's own checkout and Python: the updater is
        # started with them. Not overridable by the configuration.
        pod_env_after = [
            ('POD_TOOLS_PATH', ROOT_PATH),
            ('POD_PYTHON_PATH', sys.executable),
        ]
        for key, value in pod_env_after:
            pod_data_env.pop(key, None)
            pod_data_env[key] = value
            pod_global_env.pop(key, None)
            pod_global_env[key] = value

        instance_env: Env = list(pod_global_env.items())
        self.data.env = list(pod_data_env.items())

        self.script_builder = ShellScriptBuilder(
            instance_id=pod_id,
            instance_env=self.data.env)
        self._dump_scripts(overwrite=False)
        self.log_paths = get_log_paths(self.script_builder, self.data.logs)

        log_names = {pod_id: get_log_names(self.log_paths)}

        # Replaced at once: the monitor thread iterates over it.
        new_instances: dict[str, InstanceManager] = {}
        for instance_id, instance_data in instances.items():
            instance = InstanceManager(
                instance_id=instance_id,
                pod_env=instance_env,
                data=InstanceConfigData.create(**instance_data))
            new_instances[instance_id] = instance
            log_names[instance_id] = get_log_names(instance.log_paths)
        self.instances = new_instances

        logs_iterator = LogManager.iter_logs(
            logs_path=Const.POD_LOGS_PATH,
            expected_ids=set(self.instances.keys()) | {Const.POD_NAME},
            excluded_ids=self.updating_on_disconnect)
        for fpath, name, log_entries in logs_iterator:
            # Instance logs, plus a pod updater log that was not delivered
            # (the updater names its log after the pod).
            if name not in self.instances and name != Const.POD_NAME:
                continue
            if self.namespace.update_action_log(
                    name, log_entries, first=True, final=True):
                os.remove(fpath)

        for instance in self.instances.values():
            if instance.id in self.updating_on_disconnect:
                instance.is_updating = True
            self._update_instance_state(instance)

        result = gen_msg('Pod inited')
        result['log_names'] = log_names
        log.info('Pod inited')
        # Errors logged while the pod was disconnected.
        self.error_reporter.flush()
        self.start_monitor()
        return result

    def refresh_instances(self, instance_ids: list[str]) -> None:
        for instance_id in instance_ids:
            instance = self.instances.get(instance_id)
            # A running action reports the state itself; a health check
            # started before it would overwrite "updating" with a stale
            # status.
            if instance is None or instance.is_updating:
                continue
            if not instance.refresh_lock.acquire(blocking=False):
                continue
            try:
                self._update_instance_state(instance)
            finally:
                instance.refresh_lock.release()

    def fetch_instance_log(self, log_index: int,
                           instance_id: str | None) -> Message:
        """Tail of a log of an instance, or of the pod without
        ``instance_id``."""
        target: InstanceManager | PodManager | None = (
            self.instances.get(instance_id) if instance_id else self)
        if target is None:
            return gen_error_msg(f'Instance {instance_id} not found')
        if not 0 <= log_index < len(target.log_paths):
            return gen_error_msg(f'Log {log_index} not found')
        return gen_msg(get_log_file(
            target.script_builder, target.log_paths[log_index]))

    def run_instance_action(self, instance_id: str, command: str,
                            username: str,
                            args: dict[str, Any] | None = None) -> Message:
        instance = self.instances.get(instance_id)
        if instance is None:
            return gen_error_msg(f'Instance {instance_id} not found')
        elif instance.is_updating:
            return gen_error_msg(f'Instance {instance_id} already updating')
        elif not Commands.has(command):
            return gen_error_msg(f'Command "{command}" not supported')
        threading.Thread(
            target=self._run_instance_action,
            args=(instance, command, username, args)).start()
        return gen_msg()

    def _run_instance_action(self, instance: InstanceManager,
                             command: str, username: str,
                             args: dict[str, Any] | None) -> None:
        log.info(f'Trying to execute "{command.capitalize()}" '
                 f'for instance {instance.id}')
        restart = args.pop('restart', None) if args else None
        cmd_log = LogManager(Const.POD_LOGS_PATH, instance.id)
        instance.is_updating = True
        self.instance_busy_counter.add()

        status = None
        try:
            self._update_instance_state(instance)
            for line in instance.iter_cmd(command, username, restart, args):
                cmd_log.add(line)
                if cmd_log.ready_to_send():
                    self._append_action_log(cmd_log, instance, final=False)

            self._append_action_log(cmd_log, instance, final=False)
            if command == Commands.STOP or restart is False:
                expected_status = Status.DEAD
            else:
                expected_status = Status.ALIVE
            status = self._wait_for_instance_status(instance, expected_status)
        finally:
            instance.is_updating = False
            self.instance_busy_counter.add(-1)
            if instance.disconnected:
                cmd_log.close()
                self.updating_on_disconnect.remove(instance.id)
                if self.namespace.is_connected:
                    log_entries: list[LogEntry] = (
                        LogManager.read_log(cmd_log.log_path) or [])
                    try:
                        if self.namespace.update_action_log(
                                instance.id, log_entries):
                            cmd_log.remove()
                    except BaseException:
                        log.exception(f'Failed to send action log of '
                                      f'instance {instance.id}')
            else:
                self._append_action_log(cmd_log, instance, final=True)
            instance = self.instances.get(instance.id)
            if instance:
                instance.is_updating = False
                self._update_instance_state(instance, status)

    def run_update_pod(self, revision: str, username: str) -> Message:
        if self.is_updating:
            return gen_error_msg('Pod already updating')
        if not self.scripts['stop_cmd'] or not self.scripts['start_cmd']:
            return gen_error_msg('No data required to restart')
        if not self.data.repo:
            return gen_error_msg('No repository configured for the pod')
        if self.instance_busy_counter.value > 0:
            return gen_error_msg(
                'Some of instance updating now, try again later')
        log.info(f'Trying to update pod on revision {revision}')
        self.is_updating = True
        script_fpath = self.script_builder.dump_updater_script(
            data=self.data,
            repo_path=self.data.repo.get('path'),
            revision=revision,
            username=username)
        self._dump_scripts(overwrite=True)
        threading.Thread(
            target=self._run_update_pod, args=(script_fpath,)).start()
        return gen_msg()

    def _run_update_pod(self, script_fpath: str) -> None:
        get_process(script_path=script_fpath, start_new_session=True)
        if self.namespace.is_connected:
            self.sio.disconnect()
