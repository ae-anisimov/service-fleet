"""Socket.IO signals between pods, the master and browsers: what each user's
page receives when pods connect, statuses change, actions run and errors
happen."""
import dataclasses
import time

import pytest

from helpers import TEST_TOKEN

WEB = 's.web.i.main'


def instance_state(browser, instance_id, page=('service', 'web')):
    """The state another page shows after loading."""
    kind, name = page
    event = {'pod': 'get_instances_for_pod',
             'service': 'get_instances_for_service'}[kind]
    response = browser.call(event, name)
    assert response['success'], response
    return next(item for item in response['data']['instances_states']
                if item['id'] == instance_id)


# ---- connections ------------------------------------------------------------
def test_anonymous_browser_is_rejected(server, manager):
    client = manager.socketio.test_client(server.app, namespace='/app')
    assert not client.is_connected('/app')


@pytest.mark.parametrize('name, token', [
    ('pod-a', 'wrong-token'),
    ('unknown-pod', TEST_TOKEN),
])
def test_pod_with_bad_credentials_is_rejected(connect_pod, name, token):
    pod = connect_pod(name, token=token)
    assert not pod.client.is_connected('/pod')
    assert pod.received == []


def test_pod_connect_sends_its_config_and_updates_every_page(
        connect_pod, admin, browser):
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a', revision={'branch': 'release', 'hash': 'f' * 40})
    assert pod.client.is_connected('/pod')

    [init] = pod.events('init_pod')
    assert init['pod_id'] == 'p.pod-a'
    # Only the instances of this pod.
    assert set(init['instances']) == {'s.web.i.main', 's.worker.i.main'}
    assert init['instances'][WEB]['healthcheck'] == {'cmd': ['true']}

    for user in (admin, viewer):
        [state] = user.received('pod_updated')
        assert state['name'] == 'pod-a'
        assert state['status'] == 'alive'
        assert state['revision']['branch'] == 'release'
        assert state['log_names'] == ['pod.log']

    pod_states = viewer.call('get_pod_states')['data']
    assert pod_states['pod-a']['status'] == 'alive'
    assert pod_states['pod-b']['status'] == 'dead'
    assert instance_state(viewer, WEB)['log_names'] == ['app.log']


def test_failed_pod_init_keeps_it_dead(connect_pod, admin):
    from integration.fakes import PodSimulator
    simulator = PodSimulator('pod-a')
    simulator.responses['init_pod'] = lambda data: {
        'success': False, 'error': 'scripts failed'}
    connect_pod('pod-a', simulator=simulator)
    assert [s['status'] for s in admin.received('pod_updated')] == ['dead']
    assert admin.call('get_pod_states')['data']['pod-a']['status'] == 'dead'


def test_pod_disconnect_marks_it_dead_everywhere(connect_pod, admin, browser):
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a')
    pod.client.disconnect('/pod')
    for user in (admin, viewer):
        assert [s['status'] for s in user.received('pod_updated')] == [
            'alive', 'dead']


# ---- instance statuses ------------------------------------------------------
def test_status_change_reaches_every_user_and_page(connect_pod, admin, browser):
    """A change the pod reports (after an action or found by its background
    monitor) is shown on every open page without reloading."""
    operator = browser('operator', 'operator')
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a')

    revision = {'has_update': True, 'version': '2'}
    pod.send('update_instance_state', {
        'id': WEB, 'status': 'alive', 'revision': revision,
        'url': 'http://web.example.org/'})

    for user in (admin, operator, viewer):
        [state] = user.received('instance_updated')
        assert state['id'] == WEB
        assert state['status'] == 'alive'
        assert state['revision'] == revision
        assert state['url'] == 'http://web.example.org/'

    # The same state on the service, pod and "all services" pages.
    assert instance_state(viewer, WEB)['status'] == 'alive'
    assert instance_state(viewer, WEB, ('pod', 'pod-a'))['revision'] == (
        revision)
    all_states = viewer.call('get_instances_for_services', '')['data']
    assert {s['id']: s['status'] for s in all_states['instances_states']}[
        WEB] == 'alive'


def test_service_page_with_an_offline_pod(connect_pod, admin):
    # web runs on pod-a (online) and pod-b (offline).
    pod = connect_pod('pod-a')
    assert instance_state(admin, 's.web.i.backup')['status'] == 'dead'
    [request] = pod.events('refresh_instances')
    assert 's.web.i.backup' not in request['instance_ids']


def test_unknown_names_return_empty_states(admin):
    assert admin.call('get_instances_for_service', 'nope')['data'] == {
        'pod_states': {}, 'instances_states': []}
    assert admin.call('get_instances_for_pod', 'nope')['data'] == {
        'pod_states': {}, 'instances_states': []}


# ---- actions ----------------------------------------------------------------
@pytest.mark.parametrize('command, args', [
    ('start', None),
    ('stop', None),
    ('update', {'revision': '', 'restart': True}),
])
def test_operator_runs_an_action(connect_pod, manager, browser, command, args):
    operator = browser('operator', 'operator')
    pod = connect_pod('pod-a')
    response = operator.call('run_instance_action', {
        'instance_id': WEB, 'command': command, 'args': args})
    assert response == {'success': True, 'data': None}
    assert pod.events('run_instance_action') == [{
        'instance_id': WEB, 'command': command, 'username': 'operator',
        'args': args}]
    _, username, message = manager.activity_model.get_logs()[0]
    assert username == 'operator'
    assert message == (f'executing "{command}" command for instance "{WEB}" '
                       f'on "pod-a" pod')


@pytest.mark.parametrize('data, error', [
    ({'instance_id': WEB, 'command': 'explode'}, 'Invalid command'),
    ({'instance_id': 's.nope.i.main', 'command': 'start'},
     'Instance not found'),
    ({'instance_id': 's.web.i.backup', 'command': 'start'}, 'Pod not found'),
])
def test_invalid_actions(connect_pod, browser, data, error):
    operator = browser('operator', 'operator')
    pod = connect_pod('pod-a')
    assert operator.call('run_instance_action', data) == {
        'success': False, 'error': error}
    assert pod.events('run_instance_action') == []


def test_readonly_cannot_run_actions(connect_pod, browser):
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a')
    for event, data in [
        ('run_instance_action', {'instance_id': WEB, 'command': 'stop'}),
        ('run_update_pod', {'pod_name': 'pod-a', 'revision': 'main'}),
    ]:
        assert viewer.call(event, data) == {
            'success': False, 'error': 'Forbidden'}
    assert pod.received == [('init_pod', pod.received[0][1])]


def test_action_log_is_streamed_and_kept(connect_pod, manager, browser):
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a')
    pod.send('update_instance_state', {'id': WEB, 'status': 'updating'})
    first = [{'ts': 1.0, 'msg': 'Triggered by operator'},
             {'ts': 2.0, 'msg': 'Exec "Update" command'}]
    assert pod.send('update_action_log', {
        'name': WEB, 'log': first, 'first': True, 'final': False})['success']

    log = viewer.call('fetch_action_log', {'name': WEB})['data']
    assert [e['msg'] for e in log['log']] == [e['msg'] for e in first]
    assert log['is_updating'] is True

    pod.send('update_action_log', {
        'name': WEB, 'log': [{'ts': 3.0, 'msg': 'ERROR: update failed'}],
        'first': False, 'final': True})
    pod.send('update_instance_state', {'id': WEB, 'status': 'alive'})

    log = viewer.call('fetch_action_log', {
        'name': WEB, 'start_line': 2, 'output_html': True})['data']
    assert log['is_updating'] is False
    [entry] = log['log']
    assert entry['msg'] == (
        '<span class="text-red"><b>ERROR: update failed</b></span>')
    # The finished log is stored and survives a master restart.
    assert manager.action_logs_model.load_and_prune([('instance', WEB)])[
        WEB][-1]['msg'] == 'ERROR: update failed'


def test_new_action_clears_the_previous_log(connect_pod, browser):
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a')
    pod.send('update_action_log', {
        'name': WEB, 'log': [{'ts': 1.0, 'msg': 'old'}], 'first': True,
        'final': True})
    pod.send('update_instance_state', {'id': WEB, 'status': 'updating'})
    assert viewer.call('fetch_action_log', {'name': WEB})['data']['log'] == []


def test_action_log_of_an_unknown_target(connect_pod):
    pod = connect_pod('pod-a')
    response = pod.send('update_action_log', {
        'name': 's.nope.i.main', 'log': [], 'first': True, 'final': True})
    assert response == {'success': False,
                        'error': 'Unknown action log target "s.nope.i.main"'}


def test_reading_instance_logs(connect_pod, browser):
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a')
    response = viewer.call('fetch_instance_log', {
        'log_index': 0, 'instance_id': WEB})
    assert pod.events('fetch_instance_log') == [
        {'log_index': 0, 'instance_id': WEB}]
    assert response['success']
    lines = response['data']
    assert lines[0] == 'started'
    # ANSI colors become HTML; errors and warnings are highlighted.
    assert lines[1] == ('<span class="text-red"><b><span style="color: '
                        '#c23621">ERROR: disk full</span></b></span>')
    assert lines[2].startswith('<span class="text-warning">')


def test_reading_pod_logs(connect_pod, browser):
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a')
    viewer.call('fetch_instance_log', {'log_index': 0, 'pod_name': 'pod-a'})
    assert pod.events('fetch_instance_log') == [
        {'log_index': 0, 'instance_id': None}]


def test_reading_logs_of_an_offline_pod(browser):
    viewer = browser('viewer', 'readonly')
    assert viewer.call('fetch_instance_log', {
        'log_index': 0, 'instance_id': WEB}) == {
        'success': False, 'error': 'Pod not found'}


# ---- errors -----------------------------------------------------------------
def report(pod, message, details=None):
    pod.send('report_error', {
        'ts': 1700000000.5, 'level': 'ERROR', 'logger': 'root',
        'message': message, 'details': details})


def test_pod_errors_reach_operators_only(connect_pod, manager, admin, browser):
    operator = browser('operator', 'operator')
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a')

    report(pod, 'Process error for instance s.web.i.main', 'Traceback ...')

    for user in (admin, operator):
        assert user.received('error_events_updated') == [{'unread': 1}]
        assert user.call('get_unread_errors') == {'success': True, 'data': 1}
    assert viewer.received('error_events_updated') == []
    assert viewer.call('get_unread_errors') == {
        'success': False, 'error': 'Forbidden'}

    [event] = manager.error_events_model.get_events()
    assert event['source'] == 'pod pod-a'
    assert event['details'] == 'Traceback ...'
    assert event['ts'] == 1700000000
    page = operator.http.get('/errors').get_data(as_text=True)
    assert 'Process error for instance s.web.i.main' in page


def test_acknowledging_errors_updates_every_operator(connect_pod, manager,
                                                    admin, browser):
    operator = browser('operator', 'operator')
    pod = connect_pod('pod-a')
    report(pod, 'first')
    report(pod, 'second')
    latest = manager.error_events_model.latest_id()
    admin.received(), operator.received()

    response = operator.api('/api/errors/acknowledge', {'up_to_id': latest})
    assert response.json['message'] == '2 error(s) marked as read'
    for user in (admin, operator):
        assert user.received('error_events_updated') == [{'unread': 0}]
    assert operator.api('/api/errors/acknowledge', {
        'up_to_id': 'all'}).status_code == 400


def test_updater_errors_are_attributed(connect_pod, manager, admin):
    updater = connect_pod('pod-a', updater=True)
    report(updater, 'checkout failed')
    assert manager.error_events_model.get_events()[0]['source'] == (
        'updater pod-a')


def test_malformed_error_reports_are_dropped(connect_pod, manager):
    pod = connect_pod('pod-a')
    pod.send('report_error', 'not a dict')
    assert manager.error_events_model.unread_count() == 0


def test_failing_update_scenario(connect_pod, manager, admin, browser):
    """An update fails on the pod: every user sees the status cycle, the
    error in the action log and the error notification."""
    viewer = browser('viewer', 'readonly')
    pod = connect_pod('pod-a')
    pod.send('update_instance_state', {'id': WEB, 'status': 'alive'})
    admin.call('run_instance_action', {
        'instance_id': WEB, 'command': 'update',
        'args': {'revision': '', 'restart': True}})
    admin.received(), viewer.received()

    pod.send('update_instance_state', {'id': WEB, 'status': 'updating'})
    pod.send('update_action_log', {'name': WEB, 'first': True, 'final': True,
                                   'log': [{'ts': 1.0, 'msg': 'ERROR: exit 1'}]})
    report(pod, 'Process error for instance s.web.i.main: exit code 1')
    pod.send('update_instance_state', {'id': WEB, 'status': 'alive'})

    for user in (admin, viewer):
        events = user.socket.get_received('/app')
        statuses = [e['args'][0]['status'] for e in events
                    if e['name'] == 'instance_updated']
        assert statuses == ['updating', 'alive']
        notified = any(e['name'] == 'error_events_updated' for e in events)
        assert notified is (user is admin)
    assert instance_state(viewer, WEB)['status'] == 'alive'
    log = viewer.call('fetch_action_log', {'name': WEB})['data']['log']
    assert log[-1]['msg'] == 'ERROR: exit 1'
    assert admin.call('get_unread_errors')['data'] == 1


# ---- refresh throttling -----------------------------------------------------
@pytest.fixture
def refresh_interval(monkeypatch):
    from app.master import server

    def set_interval(seconds: float) -> None:
        monkeypatch.setattr(server, 'Const', dataclasses.replace(
            server.Const, STATUS_UPDATE_INTERVAL_SEC=seconds))
    return set_interval


def test_pages_opened_together_check_once(refresh_interval, connect_pod,
                                          admin, browser):
    """Opening a page asks the pod to check its instances, once per
    interval however many pages are opened."""
    refresh_interval(60)
    pod = connect_pod('pod-a')
    viewer = browser('viewer', 'readonly')
    # The statuses do not change: this used to re-run the checks each time.
    admin.call('get_instances_for_services')
    viewer.call('get_instances_for_service', 'web')
    admin.call('get_instances_for_pod', 'pod-a')
    [request] = pod.events('refresh_instances')
    assert sorted(request['instance_ids']) == ['s.web.i.main',
                                               's.worker.i.main']


def test_page_checks_again_after_the_interval(refresh_interval, connect_pod,
                                              admin):
    refresh_interval(0.2)
    pod = connect_pod('pod-a')
    admin.call('get_instances_for_pod', 'pod-a')
    admin.call('get_instances_for_pod', 'pod-a')
    assert len(pod.events('refresh_instances')) == 1
    time.sleep(0.25)
    admin.call('get_instances_for_pod', 'pod-a')
    assert len(pod.events('refresh_instances')) == 2

