"""The pod agent running real commands: statuses, actions, action logs,
service logs and errors."""
import os

import pytest

from agent.fakes import spool_files
from helpers import wait_until

WEB = 's.web.i.main'
BROKEN = 's.broken.i.main'
LOCKED = 's.locked.i.main'


def run_action(pod, master, instance_id, command, args=None,
               username='operator'):
    response = pod.run_instance_action(instance_id, command, username, args)
    assert response == {'success': True, 'data': None}, response
    wait_until(lambda: master.finished(instance_id)
               and not pod.instances[instance_id].is_updating,
               message=f'{command} of {instance_id}')


def last_state(master, instance_id):
    return [s for s in master.events('update_instance_state')
            if s['id'] == instance_id][-1]


# ---- initialization ---------------------------------------------------------
def test_init_reports_log_names_and_initial_states(pod_manager, master_data,
                                                   fake_master, pod_const):
    response = pod_manager.init_pod(**master_data)
    assert response['success']
    assert response['log_names'] == {
        'p.test-pod': ['pod.log'],
        WEB: ['web.log', 'missing.log'],
        BROKEN: [],
        LOCKED: [],
    }
    assert last_state(fake_master, WEB) == {
        'id': WEB, 'status': 'dead', 'url': None,
        'revision': {'has_update': True, 'version': '1'}}
    # No health check: idle.
    assert last_state(fake_master, BROKEN)['status'] == 'idle'
    scripts = os.listdir(os.path.join(pod_const.POD_CACHE_PATH, 'scripts'))
    assert f'{WEB}.start.sh' in scripts
    assert f'{WEB}.healthcheck.sh' in scripts


def test_init_resends_undelivered_action_logs(pod_manager, master_data,
                                              fake_master, pod_const):
    from app.utils.runtime import LogManager
    # Logs of an action and of a pod update that were never delivered.
    for name in (WEB, pod_const.POD_NAME, 's.removed.i.main'):
        log = LogManager(pod_const.POD_LOGS_PATH, name)
        log.add(f'{name} result')
        log.close()

    pod_manager.init_pod(**master_data)
    resent = {data['name']: [e['msg'] for e in data['log']]
              for data in fake_master.events('update_action_log')}
    assert resent == {WEB: [f'{WEB} result'],
                      pod_const.POD_NAME: [f'{pod_const.POD_NAME} result']}
    assert spool_files(pod_const) == []


def test_init_reports_pending_errors(pod_manager, master_data, fake_master):
    import logging
    fake_master.connected = False
    logging.getLogger('test').error('happened while offline')
    assert fake_master.events('report_error') == []
    fake_master.connected = True
    pod_manager.init_pod(**master_data)
    assert [e['message'] for e in fake_master.events('report_error')] == [
        'happened while offline']


# ---- actions ----------------------------------------------------------------
def test_start_and_stop(pod, fake_master, state_dir, pod_const):
    run_action(pod, fake_master, WEB, 'start')
    assert (state_dir / 'web.running').exists()
    assert fake_master.states(WEB)[-2:] == ['updating', 'alive']
    assert fake_master.action_log(WEB) == [
        'Triggered by operator', f'Exec "Start" command for {WEB}', 'Done.']
    # Delivered, so the spooled copy is removed.
    assert spool_files(pod_const) == []

    fake_master.sent.clear()
    run_action(pod, fake_master, WEB, 'stop')
    assert not (state_dir / 'web.running').exists()
    assert fake_master.states(WEB) == ['updating', 'dead']
    assert fake_master.action_log(WEB)[:2] == [
        'Triggered by operator', 'Checking if instance is busy']


def test_update_reports_the_new_version(pod, fake_master):
    run_action(pod, fake_master, WEB, 'update',
               {'revision': 'rel-2', 'restart': True})
    assert 'updating to rel-2' in fake_master.action_log(WEB)
    final = last_state(fake_master, WEB)
    assert final['revision'] == {'has_update': True, 'version': '2'}
    # restart: the instance is started after the update.
    assert final['status'] == 'alive'


def test_update_without_restart(pod, fake_master, state_dir):
    run_action(pod, fake_master, WEB, 'update',
               {'revision': 'rel-2', 'restart': False})
    assert not (state_dir / 'web.running').exists()
    assert last_state(fake_master, WEB)['status'] == 'dead'


def test_update_creates_no_stray_files(pod, fake_master, tmp_path,
                                          monkeypatch):
    workdir = tmp_path / 'workdir'
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    pod.run_instance_action(WEB, 'update', 'operator',
                            {'revision': 'x', 'restart': False})
    wait_until(lambda: fake_master.finished(WEB), message='update')
    assert list(workdir.iterdir()) == []
    # `[ "$X" > 0 ]` in the stop step used to create a file named "0".


def test_failing_update(pod, fake_master):
    run_action(pod, fake_master, BROKEN, 'update',
               {'revision': '', 'restart': True})
    log = fake_master.action_log(BROKEN)
    assert 'applying the update' in log
    assert 'Simulated error' in log
    assert log[-1].startswith('ERROR: Process') and log[-1].endswith(
        'failed with exit code 1')
    # The error is reported to the master's error list.
    [error] = fake_master.events('report_error')
    assert error['message'].startswith(f'Process error for instance {BROKEN}')
    assert fake_master.states(BROKEN)[-2:] == ['updating', 'idle']
    assert last_state(fake_master, BROKEN)['revision']['version'] == '1'


def test_busy_instance_is_not_stopped(pod, fake_master, state_dir):
    run_action(pod, fake_master, WEB, 'start')
    (state_dir / 'web.busy').touch()
    fake_master.sent.clear()
    run_action(pod, fake_master, WEB, 'stop')
    log = fake_master.action_log(WEB)
    assert 'Waiting for instance s.web.i.main... Attempt 3/3' in log
    assert log[-1] == f"Can't run 'stop' command for {WEB}: instance is busy"
    assert (state_dir / 'web.running').exists()


def test_update_only_instance_refuses_start(pod, fake_master):
    run_action(pod, fake_master, LOCKED, 'start')
    assert fake_master.action_log(LOCKED)[-1] == (
        f"Can't run 'start' command for {LOCKED}: forbidden command")


@pytest.mark.parametrize('instance_id, command, error', [
    ('s.nope.i.main', 'start', 'Instance s.nope.i.main not found'),
    (WEB, 'explode', 'Command "explode" not supported'),
])
def test_invalid_actions(pod, instance_id, command, error):
    assert pod.run_instance_action(instance_id, command, 'operator') == {
        'success': False, 'error': error}


def test_one_action_at_a_time(pod, fake_master):
    pod.instances[WEB].is_updating = True
    assert pod.run_instance_action(WEB, 'start', 'operator') == {
        'success': False, 'error': f'Instance {WEB} already updating'}


def test_action_log_is_kept_while_the_master_is_unreachable(
        pod, fake_master, pod_const):
    fake_master.connected = False
    pod.run_instance_action(WEB, 'start', 'operator')
    wait_until(lambda: not pod.instances[WEB].is_updating, message='start')
    assert fake_master.events('update_action_log') == []
    # Spooled for init_pod after the reconnection.
    assert spool_files(pod_const) == [f'{WEB}.json']


# ---- statuses ---------------------------------------------------------------
def test_refresh_reports_only_changes(pod, fake_master, state_dir):
    fake_master.sent.clear()
    pod.refresh_instances([WEB])
    assert fake_master.states(WEB) == []

    (state_dir / 'web.running').touch()
    pod.refresh_instances([WEB, 's.unknown.i.main'])
    assert fake_master.states(WEB) == ['alive']


def test_refresh_skips_an_instance_running_an_action(pod, fake_master,
                                                     state_dir):
    # Both the master's request and the background monitor use this.
    fake_master.sent.clear()
    (state_dir / 'web.running').touch()
    pod.instances[WEB].is_updating = True
    pod.refresh_instances([WEB])
    assert fake_master.states(WEB) == []


# ---- service logs -----------------------------------------------------------
def test_reading_logs(pod, state_dir):
    assert pod.fetch_instance_log(0, WEB) == {
        'success': True, 'data': 'line 1\nline 2'}
    assert pod.fetch_instance_log(1, WEB) == {
        'success': True, 'data': 'File not found'}
    assert pod.fetch_instance_log(0, None) == {
        'success': True, 'data': 'pod log'}
    (state_dir / 'web.log').write_text('')
    assert pod.fetch_instance_log(0, WEB)['data'] == 'Empty file'


def test_reading_logs_errors(pod):
    assert pod.fetch_instance_log(5, WEB) == {
        'success': False, 'error': 'Log 5 not found'}
    assert pod.fetch_instance_log(0, 's.nope.i.main') == {
        'success': False, 'error': 'Instance s.nope.i.main not found'}


@pytest.mark.parametrize('tail_kb, expected_kb', [(None, 64), (1, 1)])
def test_large_log_is_tailed(pod, state_dir, tail_kb, expected_kb):
    instance = pod.instances[WEB]
    if tail_kb:
        instance.script_builder.instance_env.append(('LOG_TAIL_KB', tail_kb))
    lines = [f'line {i:06d}' for i in range(20000)]
    (state_dir / 'web.log').write_text('\n'.join(lines) + '\n')
    data = pod.fetch_instance_log(0, WEB)['data']
    assert len(data) <= expected_kb * 1024
    assert len(data) > expected_kb * 1024 - 100
    # Starts at a whole line.
    assert data.splitlines()[0] in lines
    assert data.splitlines()[-1] == 'line 019999'
