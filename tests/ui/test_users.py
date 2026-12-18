"""Accounts and roles: what each role sees, login and registration."""
from conftest import PASSWORD, WEB, action, expect


def nav_link(page, text: str):
    return page.locator('nav').get_by_role('link', name=text)


def test_admin_sees_admin_pages(login):
    page = login('admin')
    expect(nav_link(page, 'Users')).to_be_visible()
    expect(nav_link(page, 'Activity')).to_be_visible()
    expect(page.locator('#errors_link')).to_be_visible()


def test_readonly_sees_no_actions(login):
    page = login('viewer')
    expect(nav_link(page, 'Users')).to_have_count(0)
    expect(nav_link(page, 'Activity')).to_have_count(0)
    expect(page.locator('#errors_link')).to_have_count(0)
    page.goto('/services')
    start = action(page, WEB, 'Start instance')
    expect(start).to_have_attribute('aria-disabled', 'true')


def test_operator_sees_actions(login):
    page = login('operator')
    expect(nav_link(page, 'Activity')).to_be_visible()
    expect(nav_link(page, 'Users')).to_have_count(0)
    expect(page.locator('#errors_link')).to_be_visible()
    page.goto('/services')
    expect(action(page, WEB, 'Start instance')).to_have_class('enabled-link')


def test_wrong_password_stays_on_login(page, stand):
    page.goto('/login')
    page.locator('#login-details-id input[name=username]').fill('admin')
    page.locator('#login-details-id input[name=password]').fill('wrong')
    page.locator('#login-details-id input[type=submit]').click()
    expect(page.get_by_text('Wrong password')).to_be_visible()
    expect(page.locator('#login-details-id')).to_be_visible()


def test_admin_changes_a_role(login, stand):
    stand.register('newcomer')
    newcomer = login('newcomer')
    expect(nav_link(newcomer, 'Activity')).to_have_count(0)

    admin = login('admin')
    admin.goto('/users')
    row = admin.locator('tr', has_text='newcomer')
    with admin.expect_response('**/api/users/role_update') as response:
        row.get_by_label('Select role').select_option('operator')
    assert response.value.ok

    newcomer.reload()
    expect(nav_link(newcomer, 'Activity')).to_be_visible()
    stand.api('/api/users/delete', {'username': 'newcomer'})


def test_registration_can_be_turned_off(login, page, stand):
    admin = login('admin')
    admin.goto('/settings')
    switch = admin.locator('[data-setting-key="allow_registration"]')
    expect(switch).to_be_checked()
    with admin.expect_response('**/api/settings/update') as response:
        switch.uncheck()
    assert response.value.ok

    page.goto('/login')
    expect(page.locator('#login-details-id')).to_be_visible()
    expect(page.locator('#register-details-id')).to_have_count(0)


def test_registration_form(page, stand):
    page.goto('/login')
    page.locator('#register-details-id summary').click()
    register = page.locator('#register-new-btn-id')
    page.locator('#username-input-id').fill('newcomer')
    page.locator('#password-input1-id').fill(PASSWORD)
    page.locator('#password-input2-id').fill(PASSWORD + 'x')
    expect(register).to_be_disabled()
    page.locator('#password-input2-id').fill(PASSWORD)
    expect(register).to_be_enabled()
    register.click()
    # Registered accounts are readonly.
    expect(page).to_have_url(stand.url + '/')
    expect(page.locator('#errors_link')).to_have_count(0)
    stand.api('/api/users/delete', {'username': 'newcomer'})


def test_password_change(login, stand):
    stand.register('newcomer')
    page = login('newcomer')
    page.goto('/settings')
    page.locator('#old-password-input1-id').fill(PASSWORD)
    page.locator('#new-password-input1-id').fill('another-password')
    page.locator('#new-password-input2-id').fill('another-password')
    page.locator('#update-btn-id').click()
    expect(page.get_by_text('Password successfully updated')).to_be_visible()
    assert stand.api('/api/users/validate', {
        'username': 'newcomer', 'password': 'another-password'})['ok']
    stand.api('/api/users/delete', {'username': 'newcomer'})
