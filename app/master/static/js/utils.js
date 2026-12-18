/**
 * Light, dark or automatic (system) theme, kept per browser in localStorage.
 *
 * The inline script in base.html applies a stored choice before the first
 * paint; this class keeps the page, the switcher icon and the other open tabs
 * in step afterwards. Pico follows the system theme only while <html> has no
 * data-theme attribute, so "auto" removes it.
 */
class ThemeManager
{
    STORAGE_KEY = 'service-fleet.theme';
    DARK = 'dark';
    LIGHT = 'light';
    AUTO = 'auto';

    constructor()
    {
        this.switcherBtn = document.getElementById('theme_switcher');
        this.systemDark = window.matchMedia('(prefers-color-scheme: dark)');
        this._apply();

        // "auto" follows the system switching between light and dark.
        this.systemDark.addEventListener('change', () => this._apply());
        // A choice made in another tab.
        window.addEventListener('storage', (event) =>
        {
            if (event.key === this.STORAGE_KEY || event.key === null)
                this._apply();
        });
    }

    /** The user's choice: dark, light or auto. */
    get theme()
    {
        const theme = this._read(this.STORAGE_KEY);
        return theme === this.DARK || theme === this.LIGHT ? theme : this.AUTO;
    }

    /** The theme on screen: dark or light. */
    get effectiveTheme()
    {
        if (this.theme !== this.AUTO)
            return this.theme;
        return this.systemDark.matches ? this.DARK : this.LIGHT;
    }

    setTheme(theme)
    {
        if (theme === this.DARK || theme === this.LIGHT)
            this._write(this.STORAGE_KEY, theme);
        else
            this._remove(this.STORAGE_KEY);
        this._apply();
    }

    switchTheme()
    {
        this.setTheme(
            this.effectiveTheme === this.DARK ? this.LIGHT : this.DARK);
    }

    _apply()
    {
        const theme = this.theme;
        if (theme === this.AUTO)
            document.documentElement.removeAttribute('data-theme');
        else
            document.documentElement.setAttribute('data-theme', theme);

        if (this.switcherBtn)
            this.switcherBtn.innerHTML = this.effectiveTheme === this.DARK
                ? '<i class="fas fa-sun"></i>'
                : '<i class="fas fa-moon"></i>';

        document.dispatchEvent(new CustomEvent('themechange', {
            detail: { theme, effectiveTheme: this.effectiveTheme }
        }));
    }

    // localStorage can be unavailable (blocked storage, some private modes):
    // the theme then works for the current page only.
    _read(key)
    {
        try { return localStorage.getItem(key); }
        catch (e) { return null; }
    }

    _write(key, value)
    {
        try { localStorage.setItem(key, value); }
        catch (e) { /* not saved */ }
    }

    _remove(key)
    {
        try { localStorage.removeItem(key); }
        catch (e) { /* nothing to remove */ }
    }
}

async function apiCall(handler, method, payload = null)
{
    const options = {
        method: method,
        headers: {
            Accept: 'application/json',
            'Content-Type': 'application/json',
        },
    };

    if (method === 'POST')
    {
        options.body = JSON.stringify(payload);
    } else if (method === 'GET' && payload)
    {
        const params = new URLSearchParams(payload).toString();
        handler += `?${params}`;
    }

    try
    {
        const response = await fetch(handler, options);
        const data = await response.json().catch(() =>
        {
            throw new Error('Invalid JSON response');
        });

        if (!response.ok)
        {
            new ModalError(data.message || 'Request error').open();
            console.error(data.message);
            return null;
        }
        return data.message || null;
    } catch (error)
    {
        new ModalError(error.message || 'Request failed').open();
        console.error(error);
    }
}

function capitalize(value)
{
    return String(value).charAt(0).toUpperCase() + String(value).slice(1);
}

function formatTimestamp(ts)
{
    const date = new Date(ts * 1000);
    return date.toLocaleString();
}

function wrapQuotes(str)
{
    str = encodeStringForHtml(str).replaceAll(/&quot;|&apos;/g, '"');
    return str.replaceAll(/"([^"]*)"/g, `<mark>$1</mark>`);
}

function highlightedText(text, escape = true)
{
    const escText = escape ? encodeStringForHtml(text) : text;
    return `<mark>${escText}</mark>`;
}

function getStyledStatus(status, space = ' ')
{
    if (!status) return '';
    return `${StyledServiceStatus[status] || ''}${space}${capitalize(status)}`;
}

function createHrefStr(url, text, tooltip, target)
{
    text = encodeStringForHtml(text);
    url = JSON.stringify(String(url));
    target = target ? ' target="_blank"' : '';
    if (tooltip)
    {
        tooltip = encodeStringForHtml(tooltip);
        return `<a href=${url} data-tooltip="${tooltip}"${target}>${text}</a>`;
    }
    return `<a href=${url}${target}>${text}</a>`;
}

function createLink({ text, disabled, tooltip, onclick, href, target })
{
    const link = document.createElement("a");
    link.innerHTML = text;

    if (tooltip)
        link.setAttribute('data-tooltip', tooltip);

    if (disabled)
    {
        link.classList.add('disabled-link');
        link.setAttribute('aria-disabled', 'true');
        link.addEventListener("click", (event) => event.preventDefault());
        return link;
    }

    link.classList.add('enabled-link');

    if (href)
    {
        link.setAttribute('href', href);
        if (target === undefined)
            target = '_blank';
        link.setAttribute('target', target);
    } else if (typeof onclick === 'function')
    {
        link.addEventListener("click", (event) =>
        {
            event.preventDefault();
            onclick(event);
        });
    }

    return link;
}

function createTd(content, className)
{
    const td = document.createElement('td');
    if (typeof content === 'string')
        td.innerHTML = content;
    else if (content instanceof Node)
        td.appendChild(content);
    if (className)
        td.classList.add(className);
    return td;
}

function encodeStringForHtml(s, ignoreSpaces = true)
{
    s = String(s);
    for (const replacement of REPLACEMENTS_FOR_HTML)
    {
        // noinspection JSCheckFunctionSignatures
        s = s.replace(replacement[0], replacement[1]);
    }
    if (!ignoreSpaces)
    {
        s = s.replace(/[ \t][\r\n]*/g, '&nbsp;');
    }
    return s;
}

function copyToClipboard(str)
{
    const el = document.createElement('textarea');
    try
    {
        el.value = str;
        el.setAttribute('readonly', '');
        el.style.position = 'absolute';
        el.style.left = '-9999px';
        document.body.appendChild(el);
        el.select();
        // noinspection JSDeprecatedSymbols
        document.execCommand('copy');
    } finally
    {
        document.body.removeChild(el);
    }
}

function validateInput(input)
{
    const isValid = input.value.length > 3;
    input.setAttribute('aria-invalid', isValid ? 'false' : 'true');
    return isValid;
}

function validatePasswordsMatch(input1, input2)
{
    const isValid = input1.value === input2.value && input2.value.length > 4;
    input2.setAttribute('aria-invalid', isValid ? 'false' : 'true');
    return isValid;
}

function updateErrorBadge(count)
{
    const badge = document.getElementById('error_badge');
    if (!badge)
        return;
    badge.textContent = count;
    badge.hidden = !count;
}
