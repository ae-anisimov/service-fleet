"""Pod self-update on the pod side: the generated update scripts and the
updater process that streams the update log."""
import logging
import shlex

import pytest

from helpers import wait_until


@pytest.fixture
def started(monkeypatch):
    """Processes the agent starts in the background, not run."""
    from app.pod import agent
    calls = []
    monkeypatch.setattr(agent, 'get_process',
                        lambda **kwargs: calls.append(kwargs))
    return calls


def with_repo(master_data, state_dir):
    master_data['pod_data']['repo'] = {
        'path': str(state_dir / 'repo'),
        'before': {'cmd': ['echo before checkout']},
        'after': {'cmd': ['echo after checkout']}}
    return master_data


def test_update_generates_the_scripts(pod_manager, master_data, state_dir,
                                      started, fake_master):
    pod_manager.init_pod(**with_repo(master_data, state_dir))
    assert pod_manager.run_update_pod('release-2', 'admin') == {
        'success': True, 'data': None}
    assert pod_manager.is_updating

    wait_until(lambda: started, message='updater start')
    [call] = started
    assert call['start_new_session'] is True
    updater_line = open(call['script_path']).read().splitlines()[-1]
    args = shlex.split(updater_line)
    assert args[:2] == ['$POD_PYTHON_PATH', '$POD_TOOLS_PATH/updater.py']
    assert args[-2:] == ['--username', 'admin']
    update_script_path = args[args.index('--script') + 1]

    update_script = open(update_script_path).read().splitlines()
    body = update_script[update_script.index('') + 1:]
    body = [line for line in body if line and not line.startswith('export')]
    # The fetch and the revision check come before the stop step (run for
    # real in test_repo_update.py).
    assert body[0] == "REVISION=release-2"
    fetch = next(i for i, line in enumerate(body) if 'fetch' in line)
    stop = next(i for i, line in enumerate(body)
                if line.endswith('.stop.sh.old.sh" || echo "stop failed"'))
    assert fetch < stop
    assert 'sleep "${SLEEP_AFTER_STOP_SEC:-0}"' in body
    checkout = next(i for i, line in enumerate(body) if 'checkout' in line
                    and 'git' in line)
    assert stop < body.index('echo before checkout') < checkout < (
        body.index('echo after checkout'))
    assert body[-1].startswith('bash "') and body[-1].endswith('.start.sh"')


def test_one_pod_update_at_a_time(pod_manager, master_data, state_dir,
                                  started):
    pod_manager.init_pod(**with_repo(master_data, state_dir))
    pod_manager.run_update_pod('main', 'admin')
    assert pod_manager.run_update_pod('main', 'admin') == {
        'success': False, 'error': 'Pod already updating'}


def test_no_pod_update_while_an_action_runs(pod_manager, master_data,
                                            state_dir, started):
    pod_manager.init_pod(**with_repo(master_data, state_dir))
    pod_manager.instance_busy_counter.add()
    assert pod_manager.run_update_pod('main', 'admin') == {
        'success': False,
        'error': 'Some of instance updating now, try again later'}
    assert started == []


def test_pod_update_needs_a_repository(pod, started):
    assert pod.run_update_pod('main', 'admin') == {
        'success': False, 'error': 'No repository configured for the pod'}


def test_pod_update_needs_start_and_stop(pod_manager, master_data, state_dir,
                                         started):
    data = with_repo(master_data, state_dir)
    data['pod_data']['start'] = {}
    pod_manager.init_pod(**data)
    assert pod_manager.run_update_pod('main', 'admin') == {
        'success': False, 'error': 'No data required to restart'}


# ---- the updater process ----------------------------------------------------
@pytest.fixture
def updater(pod_const, fake_master, monkeypatch, tmp_path):
    from app import updater as updater_module

    monkeypatch.setattr(updater_module, 'Const', pod_const)

    def create(script_body: str, username: str | None = 'admin'):
        script = tmp_path / 'update.sh'
        script.write_text(script_body)
        manager = updater_module.UpdaterManager(str(script), username)
        manager.namespace = fake_master
        manager.error_reporter.namespace = fake_master
        manager.sio.disconnect = lambda: None
        return manager

    return create


def test_updater_streams_the_update_log(updater, fake_master, pod_const):
    updater('echo pulling\necho installing\n')._update()
    assert fake_master.action_log(pod_const.POD_NAME) == [
        'Triggered by admin', 'Start updating "test-pod"', 'pulling',
        'installing', 'Done.']
    assert fake_master.finished(pod_const.POD_NAME)


def test_failed_update_is_reported(updater, fake_master, pod_const, caplog):
    with caplog.at_level(logging.ERROR):
        updater('echo pulling\nexit 2\n', username=None)._update()
    log = fake_master.action_log(pod_const.POD_NAME)
    assert log[0] == 'Start updating "test-pod"'
    assert log[-1].endswith('failed with exit code 2')
    [error] = fake_master.events('report_error')
    assert error['message'].startswith('Process error')


def test_update_log_is_kept_when_the_master_is_unreachable(
        updater, fake_master, pod_const):
    from agent.fakes import spool_files
    fake_master.connected = False
    updater('echo pulling\n')._update()
    assert fake_master.events('update_action_log') == []
    # The new agent sends it in init_pod.
    assert spool_files(pod_const) == [f'{pod_const.POD_NAME}.json']
