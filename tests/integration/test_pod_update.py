"""Pod self-update as the master sees it: the old agent starts the updater,
the updater streams its log and the new agent is initialized after it."""
from helpers import wait_until

NEW_REVISION = {'branch': 'main', 'hash': 'b' * 40, 'ts': '1800000000'}


def pod_statuses(browser):
    return [state['status'] for state in browser.received('pod_updated')]


def test_operator_starts_a_pod_update(connect_pod, manager, browser):
    operator = browser('operator', 'operator')
    pod = connect_pod('pod-a')
    response = operator.call('run_update_pod', {
        'pod_name': 'pod-a', 'revision': 'release-1'})
    assert response == {'success': True, 'data': None}
    assert pod.events('run_update_pod') == [
        {'revision': 'release-1', 'username': 'operator'}]
    assert manager.activity_model.get_logs()[0][2] == 'updating "pod-a" pod'


def test_update_of_an_offline_pod(browser):
    operator = browser('operator', 'operator')
    assert operator.call('run_update_pod', {
        'pod_name': 'pod-a', 'revision': 'main'}) == {
        'success': False, 'error': 'Pod not found'}


def test_full_pod_update(connect_pod, admin, browser):
    viewer = browser('viewer', 'readonly')
    old_agent = connect_pod('pod-a')
    old_client = old_agent.client
    admin.call('run_update_pod', {'pod_name': 'pod-a', 'revision': 'main'})
    viewer.received()

    # The old agent starts the updater and exits.
    updater = connect_pod('pod-a', updater=True)
    assert pod_statuses(viewer) == ['updating']
    old_client.disconnect('/pod')
    assert pod_statuses(viewer) == [], 'the old agent must not mark it dead'

    updater.send('update_action_log', {'name': 'pod-a', 'first': True,
                                       'final': False, 'log': [
        {'ts': 1.0, 'msg': 'Triggered by admin'},
        {'ts': 2.0, 'msg': 'Start updating "pod-a"'}]})
    log = viewer.call('fetch_action_log', {'name': 'pod-a'})['data']
    assert log['is_updating'] is True
    assert [e['msg'] for e in log['log']] == [
        'Triggered by admin', 'Start updating "pod-a"']

    # The new agent connects while the updater still runs: it waits.
    new_agent = connect_pod('pod-a', revision=NEW_REVISION)
    assert new_agent.events('init_pod') == []
    assert pod_statuses(viewer) == []

    updater.send('update_action_log', {'name': 'pod-a', 'first': False,
                                       'final': True, 'log': [
        {'ts': 3.0, 'msg': 'Done.'}]})
    updater.client.disconnect('/pod')

    # Initialized once the updater is gone.
    wait_until(lambda: new_agent.events('init_pod'), message='init_pod')
    pod_state = viewer.call('get_pod_states')['data']['pod-a']
    assert pod_state['status'] == 'alive'
    assert pod_state['revision']['hash'] == 'b' * 40

    log = viewer.call('fetch_action_log', {'name': 'pod-a'})['data']
    assert log['is_updating'] is False
    assert log['log'][-1]['msg'] == 'Done.'


def test_updater_without_a_new_agent_leaves_the_pod_dead(connect_pod, admin):
    connect_pod('pod-a')
    updater = connect_pod('pod-a', updater=True)
    admin.received()
    updater.client.disconnect('/pod')
    assert pod_statuses(admin) == ['dead']


def test_update_clears_the_previous_pod_log(connect_pod, admin):
    pod = connect_pod('pod-a')
    pod.send('update_action_log', {'name': 'pod-a', 'first': True,
                                   'final': True,
                                   'log': [{'ts': 1.0, 'msg': 'old update'}]})
    connect_pod('pod-a', updater=True)
    assert admin.call('fetch_action_log', {'name': 'pod-a'})['data'][
        'log'] == []
