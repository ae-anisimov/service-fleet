"""Repository updates run for real against local git repositories: an
instance with ``repo`` and the pod's own self-update through updater.py.

``origin`` is a bare repository; the working copy (the instance's or the
pod's ``repo.path``) is a clone that is one commit behind on ``main``.
"""
import dataclasses
import os
import subprocess

import pytest

from agent.test_agent import WEB, last_state, run_action
from helpers import wait_until

GIT_ENV = {
    'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.com',
    'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.com',
    'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1',
}


def git(path, *args) -> str:
    return subprocess.run(
        ['git', '-C', str(path), *args], check=True, capture_output=True,
        text=True, env={**os.environ, **GIT_ENV}).stdout.strip()


def commit(path, message: str) -> str:
    (path / 'version.txt').write_text(message + '\n')
    git(path, 'add', 'version.txt')
    git(path, 'commit', '-q', '-m', message)
    return git(path, 'rev-parse', 'HEAD')


class Repos:
    """``origin`` with main (v1, v2), a ``feature`` branch and a ``v1`` tag;
    ``work`` is a clone on main at v1."""

    def __init__(self, root):
        self.origin = root / 'origin.git'
        self.work = root / 'work'
        author = root / 'author'
        git(root, 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        git(root, 'clone', '-q', str(self.origin), str(author))
        git(author, 'checkout', '-q', '-b', 'main')
        self.v1 = commit(author, 'v1')
        git(author, 'tag', 'v1')
        git(author, 'push', '-q', 'origin', 'main', 'v1')
        git(root, 'clone', '-q', '-b', 'main', str(self.origin),
            str(self.work))
        self.v2 = commit(author, 'v2')
        git(author, 'checkout', '-q', '-b', 'feature')
        self.feature = commit(author, 'feature')
        git(author, 'push', '-q', 'origin', 'main', 'feature')

    @property
    def head(self) -> str:
        return git(self.work, 'rev-parse', 'HEAD')

    @property
    def branch(self) -> str:
        return git(self.work, 'branch', '--show-current')


@pytest.fixture
def repos(tmp_path) -> Repos:
    return Repos(tmp_path)


@pytest.fixture
def repo_pod(pod_manager, master_data, repos, state_dir, fake_master,
             pod_const, monkeypatch):
    """The pod agent with ``web`` updated from ``repos.work``: before and
    after write to steps.log, around the stop and start of the instance."""
    from app.pod import agent
    # A failed update waits for the instance to come up: not for long.
    monkeypatch.setattr(agent, 'Const', dataclasses.replace(
        pod_const, HEALTHCHECK_RETRY_COUNT=10))
    web = master_data['instances'][WEB]
    web['custom'] = {}
    web['repo'] = {
        'path': str(repos.work),
        'before': {'cmd': f'echo before >> "{state_dir}/steps.log"'},
        'after': {'cmd': f'echo after >> "{state_dir}/steps.log"'}}
    web['stop']['cmd'] = [f'echo stop >> "{state_dir}/steps.log"',
                          *web['stop']['cmd']]
    web['start']['cmd'] = [f'echo start >> "{state_dir}/steps.log"',
                           *web['start']['cmd']]
    assert pod_manager.init_pod(**master_data)['success']
    yield pod_manager
    pod_manager.monitor_stop.set()


def update(pod, master, revision):
    run_action(pod, master, WEB, 'update',
               {'revision': revision, 'restart': True})
    return master.action_log(WEB)


def steps(state_dir) -> list[str]:
    path = state_dir / 'steps.log'
    return path.read_text().split() if path.exists() else []


# ---- an instance with a repository ------------------------------------------
def test_branch_is_fast_forwarded(repo_pod, fake_master, repos, state_dir):
    log = update(repo_pod, fake_master, 'main')
    assert repos.head == repos.v2 and repos.branch == 'main'
    assert f'Checked out {repos.v2[:7]} v2' in ' '.join(log)
    assert steps(state_dir) == ['stop', 'before', 'after', 'start']
    final = last_state(fake_master, WEB)
    assert final['status'] == 'alive'
    assert final['revision']['hash'] == repos.v2


def test_new_branch_is_checked_out_tracking_origin(repo_pod, fake_master,
                                                   repos):
    update(repo_pod, fake_master, 'feature')
    assert repos.head == repos.feature and repos.branch == 'feature'
    assert git(repos.work, 'rev-parse', '--abbrev-ref',
               'feature@{upstream}') == 'origin/feature'


@pytest.mark.parametrize('revision', ['v1', 'hash'])
def test_tag_or_commit_is_checked_out_detached(repo_pod, fake_master, repos,
                                               revision):
    update(repo_pod, fake_master, 'main')
    update(repo_pod, fake_master, repos.v1 if revision == 'hash' else 'v1')
    assert repos.head == repos.v1 and repos.branch == ''


def test_unknown_revision_keeps_the_instance_running(
        repo_pod, fake_master, repos, state_dir):
    run_action(repo_pod, fake_master, WEB, 'start')
    log = update(repo_pod, fake_master, 'no-such-branch')
    assert "Unknown revision: 'no-such-branch'" in ' '.join(log)
    # Checked before the stop step: the instance was not touched.
    assert (state_dir / 'web.running').exists()
    assert steps(state_dir) == ['start']
    assert repos.head == repos.v1


def test_diverged_branch_fails_the_update(repo_pod, fake_master, repos):
    local = commit(repos.work, 'local change')
    log = update(repo_pod, fake_master, 'main')
    assert 'failed with exit code' in log[-1]
    assert repos.head == local


@pytest.mark.parametrize('revision', [
    '$(touch "$STATE/injected")', '`touch "$STATE/injected"`',
    '--orphan=x', ''])
def test_revision_is_never_run_or_passed_as_an_option(
        repo_pod, fake_master, repos, state_dir, revision):
    log = update(repo_pod, fake_master, revision)
    assert 'failed with exit code' in log[-1]
    assert not (state_dir / 'injected').exists()
    assert steps(state_dir) == []
    assert repos.head == repos.v1 and repos.branch == 'main'


# ---- the pod's self-update --------------------------------------------------
def test_pod_self_update_runs_the_updater(pod_manager, master_data, repos,
                                          state_dir, pod_const, monkeypatch):
    """The updater script the agent starts runs for real: updater.py from
    the agent's checkout with the agent's Python, then the update script.
    The master is unreachable, so the update log is spooled for the new
    agent."""
    from app.pod import agent
    started = []
    monkeypatch.setattr(agent, 'get_process',
                        lambda **kwargs: started.append(kwargs))
    master_data['pod_data'].update({
        'repo': {'path': str(repos.work)},
        'stop': {'cmd': f'echo pod-stop >> "{state_dir}/steps.log"'},
        'start': {'cmd': f'echo pod-start >> "{state_dir}/steps.log"'}})
    assert pod_manager.init_pod(**master_data)['success']
    assert pod_manager.run_update_pod('main', "o'neil")['success']
    wait_until(lambda: started, message='updater start')

    result = subprocess.run(['bash', started[0]['script_path']],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert repos.head == repos.v2 and repos.branch == 'main'
    assert steps(state_dir) == ['pod-stop', 'pod-start']
    spooled = os.listdir(pod_const.POD_LOGS_PATH)
    assert spooled == [f'{pod_const.POD_NAME}.json']
    log = open(os.path.join(pod_const.POD_LOGS_PATH, spooled[0])).read()
    assert "Triggered by o'neil" in log
    assert 'Checked out' in log and 'Done.' in log
