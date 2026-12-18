"""A real master and pod agent for the browser tests.

The session starts ``master.py`` and ``pod.py`` as separate processes on a
free port, with a configuration whose services are bash commands on files in
a temporary directory (start creates a file, stop removes it, the health
check tests it). Tests drive Chromium through Playwright and can change a
service behind the dashboard's back by touching those files.
"""
import json
import os
import socket
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from http.cookiejar import CookieJar
from pathlib import Path

import pytest

try:
    from playwright.sync_api import Browser, Page, expect
except ImportError:  # pragma: no cover
    pytest.exit('The UI tests need Playwright: run tests/ui/install.sh',
                returncode=4)

# Chromium is installed inside .venv (tests/ui/install.sh).
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH', '0')

REPO_DIR = Path(__file__).resolve().parents[2]
TOKEN = 'ui-test-token'
PASSWORD = 'ui-test-password'
# Statuses and live updates arrive within a few seconds.
expect.set_options(timeout=10_000)

CONFIG = """
pods:
  linux-pod: {{os: linux}}
  mac-pod: {{os: mac}}
  win-pod: {{os: win}}

services:
  web-app:
    description: Start, stop and update
    instances:
      main:
        pod: linux-pod
        env: {{STATE: '{state}'}}
        logs: $STATE/web.log
        start:
          cmd:
            - touch "$STATE/web.running"
            - echo started >> "$STATE/web.log"
        stop:
          cmd: rm -f "$STATE/web.running"
        healthcheck:
          cmd: test -f "$STATE/web.running"
        custom:
          update:
            cmd:
              - echo "updating to $REVISION"
              - sleep 2
              - echo v2 > "$STATE/web.version"
              - echo "updated"
          version:
            cmd: cat "$STATE/web.version"
            regex: 'v([0-9]+)'
      mac:
        pod: mac-pod
      win:
        pod: win-pod

  failing-update:
    description: The update always fails
    instances:
      main:
        pod: linux-pod
        custom:
          update:
            cmd:
              - echo "applying the update"
              - 'echo "ERROR: disk full" >&2'
              - exit 1
          version:
            cmd: echo v1
            regex: 'v([0-9]+)'
"""

WEB = 's.web-app.i.main'
FAILING = 's.failing-update.i.main'


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def wait_for(condition, timeout: float, message: str) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise RuntimeError(f'Timed out waiting for {message}')
        time.sleep(0.1)


@dataclass
class Stand:
    url: str
    state: Path
    logs: Path

    def api(self, path: str, data: dict | None = None) -> dict:
        """Call the master's HTTP API with the dashboard token."""
        request = urllib.request.Request(
            self.url + path, method='POST' if data is not None else 'GET',
            data=json.dumps(data).encode() if data is not None else None,
            headers={'Authorization': TOKEN,
                     'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)

    def register(self, username: str) -> None:
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar()))
        opener.open(self.url + '/login', timeout=10, data=urllib.parse
                    .urlencode({'form_type': 'Register',
                                'username': username,
                                'password': PASSWORD}).encode())

    def reset(self) -> None:
        """Every test starts with web-app stopped at version 1, registration
        open and no unread errors."""
        (self.state / 'web.running').unlink(missing_ok=True)
        (self.state / 'web.version').write_text('v1\n')
        (self.state / 'web.log').write_text('line 1\nline 2\n')
        self.api('/api/settings/update',
                 {'key': 'allow_registration', 'value': True})
        self.api('/api/errors/acknowledge', {'up_to_id': 2 ** 31})

    def process_logs(self) -> str:
        return '\n'.join(
            f'--- {path.name}\n' + path.read_text()[-3000:]
            for path in sorted(self.logs.glob('*.out')))


def start(name: str, args: list[str], env: dict[str, str],
          logs: Path) -> subprocess.Popen:
    out = open(logs / f'{name}.out', 'w')
    return subprocess.Popen(
        [sys.executable, *args], cwd=REPO_DIR, stdout=out,
        stderr=subprocess.STDOUT,
        env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', **env})


@pytest.fixture(scope='session')
def stand(tmp_path_factory) -> Stand:
    root = tmp_path_factory.mktemp('stand')
    state, logs, config = root / 'state', root / 'logs', root / 'config'
    for path in (state, logs, config):
        path.mkdir()
    (config / 'ui.yaml').write_text(
        textwrap.dedent(CONFIG).format(state=state))

    port = free_port()
    url = f'http://127.0.0.1:{port}'
    master = start('master', ['master.py', '--host', '127.0.0.1',
                              '--port', str(port)], {
        'DASHBOARD_TOKEN': TOKEN,
        'MASTER_CACHE_PATH': str(root / 'master'),
        'MASTER_CONFIG_DIR': str(config),
        'STATUS_UPDATE_INTERVAL_SEC': '0',
    }, logs)
    processes = [master]
    try:
        def master_up() -> bool:
            try:
                return urllib.request.urlopen(
                    url + '/login', timeout=1).status == 200
            except (urllib.error.URLError, ConnectionError):
                return False
        wait_for(master_up, 30, 'the master')

        stand = Stand(url=url, state=state, logs=logs)
        stand.reset()
        processes.append(start('pod', ['pod.py'], {
            'DASHBOARD_TOKEN': TOKEN,
            'DASHBOARD_URL': url,
            'POD_NAME': 'linux-pod',
            'POD_CACHE_PATH': str(root / 'pod'),
            'MONITOR_INTERVAL_SEC': '0.5',
            'RECONNECT_RETRY_INTERVAL_SEC': '0.5',
            'HEALTHCHECK_RETRY_COUNT': '30',
            'HEALTHCHECK_DELAY_SEC': '0.1',
            'BUSYCHECK_RETRY_COUNT': '3',
            'BUSYCHECK_RETRY_DELAY_SEC': '0.1',
            'SLEEP_AFTER_STOP_SEC': '0',
        }, logs))
        wait_for(lambda: 'Pod inited' in (logs / 'pod.out').read_text(), 30,
                 'the pod')

        # The first account is the admin; the others are promoted by it.
        for username in ('admin', 'operator', 'viewer'):
            stand.register(username)
        stand.api('/api/users/role_update',
                  {'username': 'operator', 'role': 'operator'})
        yield stand
    except Exception:
        print(stand.process_logs() if 'stand' in locals() else '')
        raise
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()


@pytest.fixture(scope='session')
def base_url(stand: Stand) -> str:
    """Playwright's own ``page`` fixture opens relative URLs on the stand."""
    return stand.url


@pytest.fixture(autouse=True)
def clean_stand(stand: Stand):
    stand.reset()
    yield
    stand.reset()


@pytest.fixture
def login(browser: Browser, stand: Stand):
    """``login(username)`` opens a new browser session (its own cookies and
    storage) and logs in."""
    contexts = []

    def open_session(username: str, **context_args) -> Page:
        context = browser.new_context(
            base_url=stand.url,
            viewport=context_args.pop('viewport',
                                      {'width': 1280, 'height': 800}),
            **context_args)
        contexts.append(context)
        page = context.new_page()
        page.goto('/login')
        page.locator('#login-details-id input[name=username]').fill(
            username)
        page.locator('#login-details-id input[name=password]').fill(PASSWORD)
        page.locator('#login-details-id input[type=submit]').click()
        expect(page).not_to_have_url(f'{stand.url}/login')
        return page

    yield open_session
    for context in contexts:
        context.close()


def instance_row(page: Page, instance_id: str):
    # Ids contain dots, so not "#instance-...".
    return page.locator(f'[id="instance-{instance_id}"]')


def action(page: Page, instance_id: str, tooltip: str):
    return instance_row(page, instance_id).locator(
        f'a[data-tooltip="{tooltip}"]')

