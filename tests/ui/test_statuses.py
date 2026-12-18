"""Statuses, actions and logs, as two users see them at the same time."""
import pytest

from conftest import WEB, action, expect, instance_row


def revision(page, instance_id: str):
    return instance_row(page, instance_id).locator(
        '.link-container.text-monospace')


@pytest.fixture
def services(login):
    """The Services page of an operator and of a readonly user."""
    pages = []
    for username in ('operator', 'viewer'):
        page = login(username)
        page.goto('/services')
        expect(instance_row(page, WEB)).to_contain_text('Dead')
        pages.append(page)
    return pages


def test_stop_and_start_reach_another_user(services):
    operator, viewer = services
    action(operator, WEB, 'Start instance').click()
    expect(instance_row(viewer, WEB)).to_contain_text('Alive')
    expect(action(operator, WEB, 'Stop instance')).to_have_class(
        'enabled-link')

    action(operator, WEB, 'Stop instance').click()
    expect(instance_row(viewer, WEB)).to_contain_text('Dead')
    expect(action(operator, WEB, 'Start instance')).to_have_class(
        'enabled-link')


def test_update_raises_the_version_for_another_user(services):
    operator, viewer = services
    expect(revision(viewer, WEB)).to_have_text('1')
    action(operator, WEB, 'Update instance').click()
    dialog = operator.locator('dialog')
    expect(dialog).to_contain_text('Update revision for')
    dialog.get_by_role('button', name='Update').click()
    expect(revision(viewer, WEB)).to_have_text('2')


def test_change_outside_the_dashboard_is_shown(services, stand):
    """The pod's own monitoring notices a service started by someone
    else."""
    operator, viewer = services
    (stand.state / 'web.running').touch()
    for page in services:
        expect(instance_row(page, WEB)).to_contain_text('Alive')


def test_pod_page_matches_the_services_page(login, stand):
    (stand.state / 'web.running').touch()
    page = login('viewer')
    page.goto('/pod/linux-pod')
    expect(instance_row(page, WEB)).to_contain_text('Alive')
    expect(instance_row(page, 's.failing-update.i.main')).to_contain_text(
        'Idle')


def test_action_log_streams(services):
    """The update opens its action log, which fills while it runs."""
    operator, _ = services
    action(operator, WEB, 'Update instance').click()
    operator.locator('dialog').get_by_role('button', name='Update').click()
    log = operator.locator('#log-viewer-content-id')
    expect(log).to_contain_text('updating to')
    expect(log).not_to_contain_text('updated')
    expect(log).to_contain_text('updated')


def test_log_file(login, stand):
    page = login('viewer')
    page.goto('/services')
    instance_row(page, WEB).locator('a[data-tooltip$="web.log"]').click()
    log = page.locator('#log-viewer-content-id')
    expect(log).to_contain_text('line 1')
    expect(log).to_contain_text('line 2')
    with page.expect_download() as download:
        page.locator('dialog').get_by_role('button', name='Download').click()
    assert download.value.suggested_filename.endswith('web.log')
