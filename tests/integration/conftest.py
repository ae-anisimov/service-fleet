"""Fixtures for the master: logged-in browsers and simulated pods.

A browser is a Flask test client with the user's session plus a Socket.IO
test client on the ``/app`` namespace. A pod is a Socket.IO test client on
``/pod``; what the master sends to it (``emit``/``call``) is answered by a
``PodSimulator`` instead of the real agent.
"""
from collections.abc import Callable, Iterator

import pytest

from helpers import TEST_TOKEN
from integration.fakes import PASSWORD, Browser, PodSimulator


@pytest.fixture(scope='session')
def server():
    from app.master import server as server_module
    return server_module


@pytest.fixture
def manager(server):
    return server.app_manager


@pytest.fixture(autouse=True)
def reset_master(server) -> Iterator[None]:
    """A fresh database and runtime state for every test."""
    from app.config.types import Status
    from app.master.models import Base

    manager = server.app_manager
    Base.metadata.drop_all(manager.db_engine)
    Base.metadata.create_all(manager.db_engine)
    for mapping in (manager._pod_sid_by_name, manager._pod_name_by_sid,
                    manager._updater_sid_by_name, manager._updater_name_by_sid,
                    manager._last_refresh_request,
                    manager._pending_pods, manager._action_logs_by_name):
        mapping.clear()
    for pod in manager.pods.values():
        pod.set_state(Status.DEAD)
        pod.log_names = []
    for instance in manager.instances.values():
        instance.status = (
            Status.DEAD if instance.has_healthcheck else Status.IDLE)
        instance.revision = instance.url = None
        instance.log_names = []
    yield


@pytest.fixture
def pods(server, monkeypatch) -> dict[str, PodSimulator]:
    """Simulated pods by name, receiving what the master sends to them."""
    simulators: dict[str, PodSimulator] = {}
    manager = server.app_manager
    namespace = manager.backend_namespace

    def target(sid: str) -> PodSimulator | None:
        name = (manager._pod_name_by_sid.get(sid)
                or manager._updater_name_by_sid.get(sid))
        return simulators.get(name)

    def emit(event, data=None, room=None, callback=None, **kwargs):
        simulator = target(room)
        assert simulator, f'{event} sent to an unknown client'
        response = simulator.handle(event, data)
        if callback:
            callback(response)

    def call(event, data=None, sid=None, **kwargs):
        simulator = target(sid)
        assert simulator, f'{event} sent to an unknown client'
        return simulator.handle(event, data)

    monkeypatch.setattr(namespace, 'emit', emit)
    monkeypatch.setattr(namespace, 'call', call)
    return simulators


@pytest.fixture
def connect_pod(server, pods) -> Iterator[Callable[..., PodSimulator]]:
    clients = []

    def connect(name: str = 'pod-a', token: str = TEST_TOKEN,
                updater: bool = False, revision: dict | None = None,
                simulator: PodSimulator | None = None) -> PodSimulator:
        """Connect a pod agent (or its updater). Every connection is a new
        process with its own simulator; the master's messages for the pod go
        to the latest agent."""
        simulator = simulator or PodSimulator(name)
        if not updater:
            pods[name] = simulator
        headers = {'Authorization': token}
        if updater:
            headers['Pod-Updater'] = name
        else:
            headers['Pod-Name'] = name
            revision = revision or {}
            headers.update({
                'Revision-Branch': revision.get('branch', 'main'),
                'Revision-Hash': revision.get('hash', 'a' * 40),
                'Revision-TS': revision.get('ts', '1700000000'),
            })
        simulator.client = server.app_manager.socketio.test_client(
            server.app, namespace='/pod', headers=headers)
        clients.append(simulator.client)
        return simulator

    yield connect
    for client in clients:
        if client.is_connected('/pod'):
            client.disconnect('/pod')


@pytest.fixture
def browser(server, manager) -> Iterator[Callable[..., Browser]]:
    """``browser(username, role)``: create a user, log in and open a page."""
    browsers = []

    def create(username: str, role: str = 'readonly',
               connect: bool = True) -> Browser:
        if not manager.user_model.is_user_exists(username):
            manager.user_model.add_user(username, PASSWORD)
            manager.user_model.update_user_role(username, role)
        result = Browser(server, username)
        response = result.login()
        assert response.status_code == 302, 'login failed'
        if connect:
            result.connect()
            assert result.socket.is_connected('/app')
            result.received()
        browsers.append(result)
        return result

    yield create
    for item in browsers:
        if item.socket and item.socket.is_connected('/app'):
            item.socket.disconnect('/app')


@pytest.fixture
def admin(browser) -> Browser:
    return browser('admin', 'admin')
