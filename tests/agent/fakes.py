"""Test doubles for the pod agent."""
import os
from typing import Any

from app.pod.namespaces import ClientNamespace

POD_CONFIG = """
pods:
  test-pod:
    os: linux
    logs: $STATE/pod.log
    env: {{STATE: '{state}'}}
    start: {{cmd: 'echo pod start'}}
    stop: {{cmd: 'echo pod stop'}}

services:
  web:
    instances:
      main:
        pod: test-pod
        env: {{STATE: '{state}'}}
        logs: [$STATE/web.log, $STATE/missing.log]
        start:
          cmd:
            - touch "$STATE/web.running"
            - echo started >> "$STATE/web.log"
        stop:
          cmd: rm -f "$STATE/web.running"
        healthcheck:
          cmd: test -f "$STATE/web.running"
        busycheck:
          cmd: test -f "$STATE/web.busy"
        custom:
          update:
            cmd:
              - echo "updating to $REVISION"
              - echo v2 > "$STATE/web.version"
          version:
            cmd: cat "$STATE/web.version"
            regex: 'v([0-9]+)'

  broken:
    instances:
      main:
        pod: test-pod
        custom:
          update:
            cmd:
              - echo "applying the update"
              - echo "Simulated error" >&2
              - exit 1
          version:
            cmd: echo v1
            regex: 'v([0-9]+)'

  locked:
    instances:
      main:
        pod: test-pod
        update_only: true
        start: {{cmd: 'true'}}
        custom:
          update: {{cmd: 'true'}}
"""


class FakeMaster(ClientNamespace):
    """The agent's namespace without a connection: records what is sent."""

    def __init__(self):
        self.namespace = '/pod'
        self.sio = None
        self._disconnected = False
        self.connected = True
        self.sent: list[tuple[str, Any]] = []

    @property
    def is_connected(self) -> bool:
        return self.connected

    def emit(self, event: str, data: Any) -> None:
        self.sent.append((event, data))

    def call(self, event: str, data: Any, timeout: float = 10) -> Any:
        self.sent.append((event, data))
        return {'success': True}

    def events(self, name: str) -> list[Any]:
        return [data for event, data in self.sent if event == name]

    def states(self, instance_id: str) -> list[str]:
        return [state['status'] for state in self.events(
            'update_instance_state') if state['id'] == instance_id]

    def action_log(self, name: str) -> list[str]:
        return [entry['msg'] for data in self.events('update_action_log')
                if data['name'] == name for entry in data['log']]

    def finished(self, name: str) -> bool:
        return any(data['name'] == name and data['final']
                   for data in self.events('update_action_log'))


def spool_files(const) -> list[str]:
    if not os.path.isdir(const.POD_LOGS_PATH):
        return []
    return sorted(os.listdir(const.POD_LOGS_PATH))
