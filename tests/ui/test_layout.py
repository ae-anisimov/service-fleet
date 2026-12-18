"""Header dropdowns, a narrow window and the theme."""
import pytest

from conftest import expect

DROPDOWNS = ['All', 'Select Pod', 'Select Service', 'admin']


@pytest.mark.parametrize('name', DROPDOWNS)
def test_dropdown_opens_under_its_button(login, name):
    page = login('admin')
    page.goto('/services')
    dropdown = page.locator('nav details.dropdown', has_text=name)
    dropdown.locator('summary').click()
    menu = dropdown.locator('ul')
    expect(menu).to_be_visible()
    button = dropdown.locator('summary').bounding_box()
    box = menu.bounding_box()
    assert button['y'] + button['height'] - 2 <= box['y'] < (
        button['y'] + button['height'] + 20)
    if name == 'admin':  # the user menu keeps to the right edge
        assert abs((box['x'] + box['width'])
                   - (button['x'] + button['width'])) < 2
    else:
        assert abs(box['x'] - button['x']) < 2


@pytest.mark.parametrize('url', ['/services', '/pods'])
def test_narrow_window_scrolls_instead_of_wrapping(login, url):
    page = login('admin', viewport={'width': 1280, 'height': 800})
    page.goto(url)
    page.wait_for_selector('table tbody tr')

    def heights() -> dict[str, float]:
        return page.evaluate("""() => ({
            nav: document.querySelector('nav').offsetHeight,
            rows: [...document.querySelectorAll('table tbody tr')]
                      .map(tr => tr.offsetHeight),
        })""")

    wide = heights()
    page.set_viewport_size({'width': 800, 'height': 800})
    assert heights() == wide
    assert page.evaluate(
        'document.documentElement.scrollWidth > window.innerWidth')


# The data-theme attribute each stylesheet saw when it was added: a stored
# theme must already be set before the first one, or the page flashes.
RECORD_THEME_AT_STYLESHEETS = """
window.__themeAtStylesheets = [];
new MutationObserver(records => {
    for (const record of records)
        for (const node of record.addedNodes)
            if (node.tagName === 'LINK' && node.rel === 'stylesheet')
                window.__themeAtStylesheets.push(
                    document.documentElement.getAttribute('data-theme'));
}).observe(document, { childList: true, subtree: true });
"""


@pytest.mark.parametrize('theme', ['dark', 'light'])
def test_chosen_theme_applies_before_the_first_paint(login, theme):
    page = login('admin', color_scheme='light' if theme == 'dark'
                 else 'dark')
    page.add_init_script(RECORD_THEME_AT_STYLESHEETS)
    page.evaluate(f"themeManager.setTheme('{theme}')")
    page.reload()
    seen = page.evaluate('window.__themeAtStylesheets')
    assert seen and set(seen) == {theme}


def test_theme_is_shared_by_tabs(login):
    page = login('admin', color_scheme='light')
    other = page.context.new_page()
    other.goto('/services')
    html = other.locator('html')
    expect(html).not_to_have_attribute('data-theme', 'dark')

    page.locator('#theme_switcher').click()
    expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
    expect(html).to_have_attribute('data-theme', 'dark')
    expect(other.locator('#theme_switcher i')).to_have_class('fas fa-sun')


def test_settings_buttons_show_the_choice(login):
    page = login('admin', color_scheme='light')
    page.goto('/settings')
    buttons = {theme: page.locator(f'#{theme}-theme-btn-id')
               for theme in ('dark', 'light', 'auto')}
    for chosen in ('dark', 'light', 'auto'):
        buttons[chosen].click()
        for theme, button in buttons.items():
            expect(button).to_have_class(
                'contrast' if theme == chosen else 'secondary')


def test_auto_theme_follows_the_system(login):
    page = login('admin', color_scheme='light')
    page.goto('/settings')
    page.locator('#auto-theme-btn-id').click()
    html, icon = page.locator('html'), page.locator('#theme_switcher i')
    expect(html).not_to_have_attribute('data-theme', 'light')

    def color() -> str:
        return page.evaluate("getComputedStyle(document.documentElement)"
                             ".getPropertyValue('--pico-background-color')")

    light = color()
    assert light
    expect(icon).to_have_class('fas fa-moon')
    page.emulate_media(color_scheme='dark')
    expect(icon).to_have_class('fas fa-sun')
    assert color() != light
    page.emulate_media(color_scheme='light')
    expect(icon).to_have_class('fas fa-moon')
    assert color() == light
