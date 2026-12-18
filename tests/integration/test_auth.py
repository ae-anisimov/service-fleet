"""Registration, login, roles and permissions over HTTP."""
import logging

import pytest

from integration.fakes import PASSWORD, Browser
from helpers import TEST_TOKEN


def register(server, username, password=PASSWORD):
    client = server.app.test_client()
    response = client.post('/login', data={
        'form_type': 'Register', 'username': username, 'password': password})
    return client, response


def test_first_registration_is_admin(server, manager):
    client, response = register(server, 'first')
    assert response.status_code == 302
    assert manager.user_model.get_user_role('first') == 'admin'
    # Logged in right away.
    assert client.get('/users').status_code == 200

    _, response = register(server, 'second')
    assert response.status_code == 302
    assert manager.user_model.get_user_role('second') == 'readonly'


def test_login_page_without_users_always_offers_registration(server, manager):
    manager.settings_model.set('allow_registration', False)
    page = server.app.test_client().get('/login').get_data(as_text=True)
    assert 'register-new-btn-id' in page
    _, response = register(server, 'first')
    assert response.status_code == 302


def test_disabled_registration(server, manager, admin):
    assert admin.api('/api/settings/update', {
        'key': 'allow_registration', 'value': False}).status_code == 200

    page = server.app.test_client().get('/login').get_data(as_text=True)
    assert 'register-new-btn-id' not in page

    # The backend refuses it too.
    _, response = register(server, 'intruder')
    assert response.status_code == 200
    assert 'Registration is disabled' in response.get_data(as_text=True)
    assert not manager.user_model.is_user_exists('intruder')

    admin.api('/api/settings/update', {
        'key': 'allow_registration', 'value': True})
    _, response = register(server, 'newcomer')
    assert response.status_code == 302
    assert manager.user_model.get_user_role('newcomer') == 'readonly'


def test_settings_change_is_logged(manager, admin):
    admin.api('/api/settings/update', {
        'key': 'allow_registration', 'value': False})
    # The newest entry (logins are logged too).
    _, username, message = manager.activity_model.get_logs()[0]
    assert username == 'admin'
    assert message == 'changed setting "allow_registration" to False'
    response = admin.api('/api/settings/update', {
        'key': 'allow_registration', 'value': False})
    assert response.json['message'] == 'Nothing changed'


@pytest.mark.parametrize('data, status', [
    ({'key': 'allow_registration', 'value': 'no'}, 400),
    ({'key': 'unknown', 'value': True}, 400),
])
def test_settings_validation(admin, data, status):
    assert admin.api('/api/settings/update', data).status_code == status


@pytest.mark.parametrize('role', ['readonly', 'operator'])
def test_only_admins_change_settings(browser, admin, role):
    user = browser('user', role, connect=False)
    response = user.api('/api/settings/update', {
        'key': 'allow_registration', 'value': False})
    assert response.status_code == 403
    assert 'Allow registration' not in user.http.get(
        '/settings').get_data(as_text=True)
    assert 'Allow registration' in admin.http.get(
        '/settings').get_data(as_text=True)


def test_wrong_password(server, admin):
    user = Browser(server, 'admin')
    response = user.login('wrong-password')
    assert response.status_code == 200
    assert 'Wrong password' in response.get_data(as_text=True)
    response = user.http.get('/services')
    assert response.status_code == 302
    assert response.location.startswith('/login')


def test_login_redirects_back(server, admin):
    client = server.app.test_client()
    response = client.get('/service/web')
    assert response.location == '/login?from=%2Fservice%2Fweb'
    response = client.post('/login?from=%2Fservice%2Fweb', data={
        'form_type': 'Login', 'username': 'admin', 'password': PASSWORD})
    assert response.location == '/service/web'


def test_logout(admin):
    admin.http.get('/logout')
    assert admin.http.get('/services').status_code == 302


def test_role_change_is_logged_and_promotion_to_admin_warns(
        manager, admin, browser, caplog):
    browser('user', 'readonly', connect=False)
    with caplog.at_level(logging.WARNING):
        response = admin.api('/api/users/role_update', {
            'username': 'user', 'role': 'operator'})
    assert response.status_code == 200
    assert manager.user_model.get_user_role('user') == 'operator'
    assert 'changed user user role' not in caplog.text

    with caplog.at_level(logging.WARNING):
        admin.api('/api/users/role_update', {
            'username': 'user', 'role': 'admin'})
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert [r.getMessage() for r in warnings] == [
        'admin changed user user role to admin']

    messages = [m for _, _, m in manager.activity_model.get_logs()
                if 'role' in m]
    assert messages == ['changed user user role to admin',
                        'changed user user role to operator']


@pytest.mark.parametrize('data, status', [
    ({'username': 'user', 'role': 'root'}, 400),
    ({'username': 'nobody', 'role': 'operator'}, 400),
])
def test_role_change_validation(browser, admin, data, status):
    browser('user', 'readonly', connect=False)
    assert admin.api('/api/users/role_update', data).status_code == status


def test_only_admins_manage_users(browser, admin):
    user = browser('user', 'operator', connect=False)
    for url, data in [
        ('/api/users/role_update', {'username': 'user', 'role': 'admin'}),
        ('/api/users/delete', {'username': 'admin'}),
    ]:
        assert user.api(url, data).status_code == 403
    assert user.http.get('/api/users/list').status_code == 403


def test_deleted_user_loses_access(manager, browser, admin):
    user = browser('user', 'operator')
    assert admin.api('/api/users/delete', {
        'username': 'user'}).status_code == 200
    assert not manager.user_model.is_user_exists('user')
    # Even with a session that is still open.
    assert user.http.get('/services').status_code == 302
    assert user.call('get_pod_states') == {
        'success': False, 'error': 'Login required'}


def test_users_change_their_own_password(browser, admin):
    user = browser('user', 'readonly', connect=False)
    response = user.api('/api/users/password_update', {
        'username': 'user', 'password': PASSWORD,
        'password_new': 'new-password'})
    assert response.status_code == 200
    assert Browser(user.server, 'user').login('new-password').status_code == 302


@pytest.mark.parametrize('password_new, message', [
    ('1234567', 'Insecure password'),
    ('', 'Empty password'),
])
def test_new_password_is_validated(browser, admin, password_new, message):
    user = browser('user', 'readonly', connect=False)
    response = user.api('/api/users/password_update', {
        'username': 'user', 'password': PASSWORD,
        'password_new': password_new})
    assert response.status_code == 400
    assert response.json['message'] == message


def test_users_cannot_change_other_passwords(browser, admin):
    user = browser('user', 'operator', connect=False)
    response = user.api('/api/users/password_update', {
        'username': 'admin', 'password': PASSWORD,
        'password_new': 'new-password'})
    assert response.status_code == 403


@pytest.mark.parametrize('url, readonly, operator', [
    ('/services', 200, 200),
    ('/pod/pod-a', 200, 200),
    ('/settings', 200, 200),
    ('/activity', 403, 200),
    ('/errors', 403, 200),
    ('/users', 403, 403),
])
def test_page_permissions(browser, admin, url, readonly, operator):
    assert browser('viewer', 'readonly', connect=False).http.get(
        url).status_code == readonly
    assert browser('op', 'operator', connect=False).http.get(
        url).status_code == operator
    assert admin.http.get(url).status_code == 200


def test_anonymous_api_and_pages(server):
    client = server.app.test_client()
    assert client.get('/api/users/list').status_code == 401
    assert client.get('/services').status_code == 302


def test_api_token(server, admin):
    client = server.app.test_client()
    response = client.get('/api/users/list',
                          headers={'Authorization': TEST_TOKEN})
    assert response.status_code == 200
    assert response.json['users'] == {'admin': {'role': 'admin'}}
    assert client.get('/api/users/list', headers={
        'Authorization': 'wrong'}).status_code == 401


def test_api_token_manages_users(server, browser, admin, manager):
    """The token has no username: the activity log records "api"."""
    browser('user', 'readonly', connect=False)
    client = server.app.test_client()
    headers = {'Authorization': TEST_TOKEN}
    assert client.post('/api/users/role_update', headers=headers, json={
        'username': 'user', 'role': 'operator'}).status_code == 200
    assert client.post('/api/users/delete', headers=headers, json={
        'username': 'user'}).status_code == 200
    messages = [(username, message) for _, username, message
                in manager.activity_model.get_logs(1)]
    assert ('api', 'changed user user role to operator') in messages
    assert ('api', 'deleted user user') in messages
