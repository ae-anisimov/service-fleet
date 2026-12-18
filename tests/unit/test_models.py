"""Database models: users, roles, application settings, activity, action logs
and error events."""
import pytest

from app.master.database import create_database
from app.master.models import (
    ActionLogsModel, ActivityModel, AppSettings, BadRequestError, Base,
    DatabaseError, ErrorEventsModel, InsecurePasswordError, Pagination,
    RegistrationDisabledError, SettingsModel, User, UserNotFoundError,
    UserRoles, UsersModel, WrongPasswordError, is_insecure_password)

PASSWORD = 'correct-horse'


@pytest.fixture
def session_factory(tmp_path):
    engine, factory = create_database(f'sqlite:///{tmp_path}/test.sqlite')
    Base.metadata.create_all(engine)
    yield factory
    engine.dispose()


@pytest.fixture
def settings(session_factory):
    return SettingsModel(session_factory)


@pytest.fixture
def users(session_factory, settings):
    return UsersModel(session_factory, settings)


# ---- registration -----------------------------------------------------------
def test_first_user_is_admin_and_next_ones_are_readonly(users):
    # The first account is an admin whatever role is requested.
    assert users.add_user('first', PASSWORD, UserRoles.READONLY)['role'] == (
        UserRoles.ADMIN)
    assert users.add_user('second', PASSWORD)['role'] == UserRoles.READONLY
    assert users.get_users() == {
        'first': {'role': 'admin'}, 'second': {'role': 'readonly'}}


def test_role_can_be_given_on_creation(users):
    users.add_user('first', PASSWORD)
    assert users.add_user('op', PASSWORD, UserRoles.OPERATOR)['role'] == (
        UserRoles.OPERATOR)


def test_registration_is_open_by_default(users, settings):
    assert settings.get(AppSettings.ALLOW_REGISTRATION) is True
    users.add_user('first', PASSWORD)
    assert users.registration_allowed()


def test_disabled_registration_blocks_new_users(users, settings):
    users.add_user('first', PASSWORD)
    settings.set(AppSettings.ALLOW_REGISTRATION, False, 'first')
    assert not users.registration_allowed()
    with pytest.raises(RegistrationDisabledError):
        users.add_user('second', PASSWORD)
    settings.set(AppSettings.ALLOW_REGISTRATION, True, 'first')
    users.add_user('second', PASSWORD)


def test_registration_is_always_open_without_users(users, settings):
    settings.set(AppSettings.ALLOW_REGISTRATION, False)
    assert users.registration_allowed()
    assert users.add_user('first', PASSWORD)['role'] == UserRoles.ADMIN
    assert not users.registration_allowed()


def test_registration_opens_again_when_all_users_are_deleted(users, settings):
    users.add_user('first', PASSWORD)
    settings.set(AppSettings.ALLOW_REGISTRATION, False)
    users.delete_user('first')
    assert users.registration_allowed()


@pytest.mark.parametrize('username, password, error', [
    ('', PASSWORD, BadRequestError),
    ('user', '', BadRequestError),
    ('user', 'abcd', InsecurePasswordError),
    ('user', '1234567', InsecurePasswordError),
    ('user', 'user', InsecurePasswordError),
    ('user', 'designer', InsecurePasswordError),
])
def test_add_user_validation(users, username, password, error):
    with pytest.raises(error):
        users.add_user(username, password)


def test_duplicate_user(users):
    users.add_user('first', PASSWORD)
    with pytest.raises(DatabaseError, match='already exists'):
        users.add_user('first', PASSWORD)


def test_invalid_role(users):
    with pytest.raises(DatabaseError, match='Invalid role'):
        users.add_user('first', PASSWORD, 'superuser')


@pytest.mark.parametrize('password, expected', [
    ('abcd', True), ('   abcd   ', False), ('123456', True),
    ('admin', True), ('name', True), ('s3cret-pass', False),
])
def test_is_insecure_password(password, expected):
    assert is_insecure_password('name', password) is expected


# ---- login ------------------------------------------------------------------
def test_validate_user(users):
    users.add_user('first', PASSWORD)
    assert users.validate_user('first', PASSWORD)['role'] == UserRoles.ADMIN
    with pytest.raises(WrongPasswordError):
        users.validate_user('first', 'wrong-password')
    with pytest.raises(UserNotFoundError):
        users.validate_user('nobody', PASSWORD)
    with pytest.raises(BadRequestError):
        users.validate_user('first', '')


def test_password_is_stored_hashed(users):
    stored = users.add_user('first', PASSWORD)['password']
    assert stored != PASSWORD and stored.startswith('$2')


def test_update_password(users):
    users.add_user('first', PASSWORD)
    with pytest.raises(WrongPasswordError):
        users.update_user_password('first', 'wrong-password', 'new-password')
    users.update_user_password('first', PASSWORD, 'new-password')
    users.validate_user('first', 'new-password')
    with pytest.raises(WrongPasswordError):
        users.validate_user('first', PASSWORD)


# ---- roles ------------------------------------------------------------------
def test_update_user_role(users):
    users.add_user('first', PASSWORD)
    users.add_user('second', PASSWORD)
    assert users.update_user_role('second', UserRoles.ADMIN) is True
    assert users.get_user_role('second') == UserRoles.ADMIN
    assert users.update_user_role('second', UserRoles.ADMIN) is False
    with pytest.raises(DatabaseError, match='Invalid role'):
        users.update_user_role('second', 'root')
    with pytest.raises(UserNotFoundError):
        users.update_user_role('nobody', UserRoles.OPERATOR)


def test_delete_user(users):
    users.add_user('first', PASSWORD)
    users.delete_user('first')
    assert not users.is_user_exists('first')
    with pytest.raises(UserNotFoundError):
        users.delete_user('first')


@pytest.mark.parametrize('role, required, expected', [
    ('readonly', 'readonly', True),
    ('readonly', 'operator', False),
    ('operator', 'readonly', True),
    ('operator', 'operator', True),
    ('operator', 'admin', False),
    ('admin', 'operator', True),
    ('admin', 'admin', True),
    ('unknown', 'readonly', False),
])
def test_role_hierarchy(role, required, expected):
    assert User('user', role).has_permissions_of(required) is expected


def test_anonymous_user_has_no_permissions():
    user = User(None, UserRoles.READONLY)
    assert not user.is_authenticated
    assert not user.has_permissions_of(UserRoles.READONLY)


def test_user_roles_values():
    assert UserRoles.values() == ['readonly', 'operator', 'admin']
    assert UserRoles.has('operator') and not UserRoles.has('root')
    # Templates and JSON see plain strings.
    assert f'{UserRoles.ADMIN}' == 'admin'


# ---- settings ---------------------------------------------------------------
def test_settings_set_and_get(settings):
    key = AppSettings.ALLOW_REGISTRATION
    assert settings.set(key, False, 'admin') is True
    assert settings.set(key, False, 'admin') is False
    assert settings.get(key) is False
    [entry] = settings.get_all()
    assert entry['key'] == key
    assert entry['value'] is False
    assert entry['updated_by'] == 'admin'
    assert entry['type'] == 'bool'


def test_settings_defaults_without_rows(settings):
    [entry] = settings.get_all()
    assert entry['value'] is True
    assert entry['updated_at'] is None and entry['updated_by'] is None


@pytest.mark.parametrize('value', [0, 1, 'false', None])
def test_settings_reject_wrong_types(settings, value):
    with pytest.raises(BadRequestError, match='expects a value of type bool'):
        settings.set(AppSettings.ALLOW_REGISTRATION, value)


def test_settings_reject_unknown_keys(settings):
    with pytest.raises(BadRequestError, match='Unknown setting'):
        settings.set('no_such_setting', True)
    with pytest.raises(BadRequestError, match='Unknown setting'):
        settings.get('no_such_setting')


def test_invalid_stored_value_falls_back_to_default(settings, session_factory):
    from app.master.models import AppSettingRecord
    with session_factory.begin() as session:
        session.add(AppSettingRecord(
            key=AppSettings.ALLOW_REGISTRATION, value='no',
            updated_at_ms=0))
    assert settings.get(AppSettings.ALLOW_REGISTRATION) is True


# ---- activity, action logs, pagination -------------------------------------
def test_activity_log_newest_first_and_paged(session_factory, monkeypatch):
    activity = ActivityModel(session_factory)
    monkeypatch.setattr(ActivityModel, 'LOGS_PER_PAGE', 2)
    for i in range(5):
        activity.add_log('admin', f'event {i}')
    assert activity.get_page_count() == 3
    assert [m for _, _, m in activity.get_logs(1)] == ['event 4', 'event 3']
    assert [m for _, _, m in activity.get_logs(3)] == ['event 0']


def test_action_logs_are_saved_and_pruned(session_factory):
    logs = ActionLogsModel(session_factory)
    entries = [{'ts': 1.0, 'msg': 'Done.'}]
    logs.save('instance', 's.web.i.main', entries)
    logs.save('instance', 's.gone.i.main', entries)
    logs.save('pod', 'pod-a', entries)
    logs.save('pod', 'pod-a', [{'ts': 2.0, 'msg': 'again'}])
    loaded = logs.load_and_prune([('instance', 's.web.i.main'),
                                  ('pod', 'pod-a')])
    assert loaded == {'s.web.i.main': entries,
                      'pod-a': [{'ts': 2.0, 'msg': 'again'}]}
    # Logs of targets removed from the configuration are deleted.
    assert 's.gone.i.main' not in logs.load_and_prune(
        [('instance', 's.gone.i.main')])


@pytest.mark.parametrize('total, cur, prev, nxt, pages', [
    (1, 1, False, False, [1]),
    (3, 2, True, True, [1, 2, 3]),
    (10, 1, False, True, [1, 2, 3, 4, 5]),
    (10, 6, True, True, [4, 5, 6, 7, 8]),
    (10, 10, True, False, [6, 7, 8, 9, 10]),
])
def test_pagination(total, cur, prev, nxt, pages):
    pagination = Pagination(page_total=total, page_cur=cur)
    assert pagination.has_prev is prev
    assert pagination.has_next is nxt
    assert list(pagination.page_range()) == pages


# ---- error events -----------------------------------------------------------
def add_error(events, message='boom', **kwargs):
    return events.add(source='pod pod-a', level='ERROR', logger='root',
                      message=message, **kwargs)


def test_error_events_unread_and_acknowledge(session_factory):
    events = ErrorEventsModel(session_factory)
    assert events.unread_count() == 0 and events.latest_id() == 0
    first = add_error(events, 'first', details='Traceback ...')
    second = add_error(events, 'second')
    assert events.unread_count() == 2
    assert [e['message'] for e in events.get_events()] == ['second', 'first']
    assert events.get_events()[1]['details'] == 'Traceback ...'

    # Only events up to the id shown on the page are marked as read.
    assert events.acknowledge(first) == 1
    assert events.unread_count() == 1
    assert events.acknowledge(events.latest_id()) == 1
    assert events.unread_count() == 0
    assert events.latest_id() == second


def test_error_events_keep_only_the_newest(session_factory):
    events = ErrorEventsModel(session_factory, max_events=3)
    for i in range(5):
        add_error(events, f'event {i}')
    assert [e['message'] for e in events.get_events()] == [
        'event 4', 'event 3', 'event 2']
    assert events.get_page_count() == 1
