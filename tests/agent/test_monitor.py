"""Background health checks on the pod: a service failing while nobody
opens a page still reaches the master."""
import dataclasses
import time

import pytest

from helpers import wait_until

WEB = 's.web.i.main'


@pytest.fixture
def monitor_interval(pod_const, monkeypatch):
    from app.pod import agent

    def set_interval(seconds: float) -> None:
        monkeypatch.setattr(agent, 'Const', dataclasses.replace(
            agent.Const, MONITOR_INTERVAL_SEC=seconds))
    return set_interval


def test_monitor_reports_changes(monitor_interval, pod, fake_master,
                                 state_dir):
    monitor_interval(0.05)
    pod.start_monitor()
    assert fake_master.states(WEB) == ['dead']

    (state_dir / 'web.running').touch()
    wait_until(lambda: fake_master.states(WEB)[-1:] == ['alive'],
               message='alive')
    (state_dir / 'web.running').unlink()
    wait_until(lambda: fake_master.states(WEB)[-1:] == ['dead'],
               message='dead')
    # Only changes are sent, not every check.
    assert fake_master.states(WEB) == ['dead', 'alive', 'dead']


def test_monitor_starts_with_the_pod_and_only_once(
        monitor_interval, pod_manager, master_data):
    monitor_interval(10)
    pod_manager.init_pod(**master_data)
    thread = pod_manager._monitor_thread
    assert thread.is_alive()
    # init_pod runs again on every reconnection.
    pod_manager.init_pod(**master_data)
    assert pod_manager._monitor_thread is thread
    pod_manager.monitor_stop.set()
    thread.join(1)
    assert not thread.is_alive()


def test_monitor_can_be_turned_off(pod):
    # MONITOR_INTERVAL_SEC=0 in the tests.
    assert pod._monitor_thread is None


def test_monitor_is_quiet_while_disconnected(monitor_interval, pod,
                                             fake_master, state_dir):
    monitor_interval(0.02)
    fake_master.connected = False
    fake_master.sent.clear()
    pod.start_monitor()
    (state_dir / 'web.running').touch()
    time.sleep(0.2)
    assert fake_master.sent == []
    # Reported after the connection is back.
    fake_master.connected = True
    wait_until(lambda: fake_master.states(WEB) == ['alive'], message='alive')

