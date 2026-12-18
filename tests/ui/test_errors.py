"""A failed action: the red log line, the bell counter and the Errors
page."""
from conftest import FAILING, WEB, action, expect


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


def test_refused_action_shows_the_error(login):
    """A refused action leaves its error on screen: the action log window
    does not open over it."""
    operator = login('operator')
    operator.goto('/services')
    # The master refuses an unknown command: send one instead of "update".
    operator.evaluate("""() => {
        const emit = SocketSignals.prototype.emit;
        SocketSignals.prototype.emit = function (command, args) {
            if (command === 'run_instance_action')
                args = { ...args, command: 'no-such-command' };
            return emit.call(this, command, args);
        };
    }""")
    action(operator, WEB, 'Update instance').click()
    operator.locator('dialog').get_by_role('button', name='Update').click()
    dialog = operator.locator('dialog')
    expect(dialog).to_contain_text('Error')
    expect(dialog).to_contain_text('Invalid command')
    expect(operator.locator('#log-viewer-content-id')).to_have_count(0)


def test_pod_without_update_config_cannot_be_updated(login):
    """linux-pod has no start, stop and repo: its update button is off and
    says why."""
    page = login('operator')
    page.goto('/pods')
    button = page.locator('[id="pod-linux-pod"]').locator(
        'a[data-tooltip="Pod update needs start, stop and repo in the pod '
        'config"]')
    expect(button).to_have_class('disabled-link')
