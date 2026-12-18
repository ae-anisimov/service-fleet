"""Fixtures for the pod agent.

The agent runs for real: it generates bash scripts and runs the configured
start/stop/update/health-check commands, which only touch files in the test's
temporary directory. Only the connection to the master is replaced: a
``FakeMaster`` namespace records what the agent sends.
"""
import dataclasses
import json
import textwrap

import pytest

from agent.fakes import POD_CONFIG, FakeMaster

@pytest.fixture
def state_dir(tmp_path):
    path = tmp_path / 'state'
    path.mkdir()
    (path / 'web.version').write_text('v1\n')
    (path / 'web.log').write_text('line 1\nline 2\n')
    (path / 'pod.log').write_text('pod log\n')
    return path


@pytest.fixture
def pod_const(tmp_path, monkeypatch):
    """Scripts and spooled logs of this test in its own directory."""
    from app.pod import agent
    const = dataclasses.replace(
        agent.Const, POD_CACHE_PATH=str(tmp_path / 'cache'),
        POD_LOGS_PATH=str(tmp_path / 'cache' / 'action-logs'))
    monkeypatch.setattr(agent, 'Const', const)
    return const


@pytest.fixture
def master_data(tmp_path, state_dir):
    """What the master sends in ``init_pod``, built by the master's own
    configuration code."""
    from app.config.master import MasterConfig
    config_dir = tmp_path / 'config'
    config_dir.mkdir()
    (config_dir / 'test.yaml').write_text(
        textwrap.dedent(POD_CONFIG).format(state=state_dir))
    config = MasterConfig(str(config_dir))
    pod = config.pods['test-pod']
    data = {
        'pod_id': pod.id,
        'pod_data': pod.get_config_dict(),
        'instances': {instance_id: config.instances[instance_id]
                      .get_config_dict()
                      for instance_id in config.instances_by_pod_name[
                          'test-pod']},
    }
    # As received over Socket.IO.
    return json.loads(json.dumps(data))


@pytest.fixture
def fake_master():
    return FakeMaster()


@pytest.fixture
def pod_manager(pod_const, fake_master):
    from app.pod.agent import PodManager
    manager = PodManager()
    manager.namespace = fake_master
    manager.error_reporter.namespace = fake_master
    return manager


@pytest.fixture
def pod(pod_manager, master_data, fake_master):
    """An initialized pod agent."""
    response = pod_manager.init_pod(**master_data)
    assert response['success'], response
    yield pod_manager
    pod_manager.monitor_stop.set()

