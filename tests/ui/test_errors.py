"""A failed action: the red log line, the bell counter and the Errors
page."""
from conftest import FAILING, action, expect


def test_failed_update_reaches_every_operator(login):
    admin = login('admin')
    admin.goto('/services')
    other_tab = admin.context.new_page()
    other_tab.goto('/pods')
    operator = login('operator')
    for page in (admin, other_tab, operator):
        expect(page.locator('#error_badge')).to_be_hidden()

    action(admin, FAILING, 'Update instance').click()
    admin.locator('dialog').get_by_role('button', name='Update').click()
    log = admin.locator('#log-viewer-content-id')
    expect(log.locator('.text-red', has_text='ERROR: disk full')
           ).to_be_visible()
    expect(log.locator('.text-red', has_text='ERROR: Process')
           ).to_contain_text('failed with exit code 1')

    for page in (admin, other_tab, operator):
        expect(page.locator('#error_badge')).to_be_visible()

    operator.locator('#errors_link').click()
    event = operator.locator('#errors_id tbody tr').first
    expect(event).to_have_class('unread')
    expect(event).to_contain_text('pod linux-pod')
    operator.get_by_role('button', name='Mark all as read').click()
    expect(operator.get_by_role('button', name='Mark all as read')
           ).to_have_count(0)
    for page in (admin, other_tab, operator):
        expect(page.locator('#error_badge')).to_be_hidden()
