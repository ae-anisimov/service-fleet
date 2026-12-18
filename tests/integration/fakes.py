"""Test doubles for the master: a logged-in browser and a simulated pod."""
from collections.abc import Callable
from typing import Any

PASSWORD = 'correct-horse'


class Browser:
    """A logged-in user with an open dashboard page."""

    def __init__(self, server, username: str):
        self.server = server
        self.username = username
        self.http = server.app.test_client()
        self.socket = None

    def login(self, password: str = PASSWORD):
        return self.http.post('/login', data={
            'form_type': 'Login', 'username': self.username,
            'password': password})

    def connect(self) -> 'Browser':
        self.socket = self.server.app_manager.socketio.test_client(
            self.server.app, namespace='/app', flask_test_client=self.http)
        return self

    def call(self, event: str, data: Any = None) -> Any:
        args = () if data is None else (data,)
        return self.socket.emit(event, *args, namespace='/app', callback=True)

    def received(self, name: str | None = None) -> list[Any]:
        """Events received since the last call: the first argument of each
        (all of them without ``name``)."""
        events = self.socket.get_received('/app')
        return [event['args'][0] if event['args'] else None
                for event in events if name is None or event['name'] == name]

    def api(self, url: str, data: dict | None = None):
        return self.http.post(url, json=data or {})


class PodSimulator:
    """Answers the master's messages to a pod and records them."""

    def __init__(self, name: str):
        self.name = name
        self.received: list[tuple[str, Any]] = []
        self.responses: dict[str, Callable[[Any], Any]] = {
            'init_pod': self.on_init_pod,
            'fetch_instance_log': lambda data: {
                'success': True,
                'data': 'started\n\x1b[31mERROR: disk full\x1b[0m\nwarning: slow'},
        }
        self.client = None

    def on_init_pod(self, data: dict) -> dict:
        log_names = {data['pod_id']: ['pod.log']}
        log_names.update({instance_id: ['app.log']
                          for instance_id in data['instances']})
        return {'success': True, 'log_names': log_names}

    def handle(self, event: str, data: Any) -> Any:
        self.received.append((event, data))
        response = self.responses.get(event)
        if response is None:
            return {'success': True, 'data': None}
        return response(data)

    def events(self, name: str) -> list[Any]:
        return [data for event, data in self.received if event == name]

    def send(self, event: str, data: Any) -> Any:
        """A message from the pod to the master; returns the reply."""
        return self.client.emit(event, data, namespace='/pod', callback=True)
