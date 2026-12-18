"""Configuration templating: file merging, ``extends``, ``from``,
``from_env`` and ``find``/``replace``."""
import logging
import os
import textwrap

import pytest

from app.config.loader import load_yaml_config
from app.config.master import (
    MasterConfig, extract_value_by_path, unfold_instance_config)
from app.config.types import ConfigError
from helpers import TESTS_DIR

REPO_DIR = os.path.dirname(TESTS_DIR)


def write_files(root, files: dict[str, str]) -> str:
    for rel_path, content in files.items():
        path = root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(content))
    return str(root)


def unfold(config: dict, path: str):
    """Resolve the value at ``path`` the way the master does."""
    return unfold_instance_config(
        extract_value_by_path(path, config), config, path)


# ---- loading and merging files ---------------------------------------------
def test_files_from_subdirectories_are_deep_merged(tmp_path):
    config_dir = write_files(tmp_path, {
        'pods.yaml': """
            env: {A: '1'}
            pods: {pod-a: {os: linux}}
        """,
        'services/web.yaml': """
            env: {B: '2'}
            services: {web: {description: Web}}
        """,
        'services/worker.yaml': """
            services: {worker: {description: Worker}}
        """,
    })
    config = load_yaml_config(config_dir)
    assert config == {
        'env': {'A': '1', 'B': '2'},
        'pods': {'pod-a': {'os': 'linux'}},
        'services': {'web': {'description': 'Web'},
                     'worker': {'description': 'Worker'}},
    }


def test_later_file_overrides_scalars_and_lists(tmp_path):
    config_dir = write_files(tmp_path, {
        '10-base.yaml': """
            pods: {pod-a: {os: linux, logs: [a.log, b.log], env: {X: '1'}}}
        """,
        '20-override.yaml': """
            pods: {pod-a: {os: mac, logs: [c.log], env: {Y: '2'}}}
        """,
    })
    pod = load_yaml_config(config_dir)['pods']['pod-a']
    # Dicts are merged, scalars and lists are replaced.
    assert pod == {'os': 'mac', 'logs': ['c.log'], 'env': {'X': '1', 'Y': '2'}}


def test_files_are_merged_in_path_order(tmp_path):
    # Created in reverse order: the result must not depend on the order the
    # file system lists them in.
    config_dir = write_files(tmp_path, {
        'b/z.yaml': 'value: from-b-z',
        'a.yaml': 'value: from-a',
        'b.yaml': 'value: from-b',
    })
    assert load_yaml_config(config_dir)['value'] == 'from-b-z'


def test_only_yaml_files_are_read_and_empty_files_are_allowed(tmp_path):
    config_dir = write_files(tmp_path, {
        'main.yaml': 'value: 1',
        'empty.yaml': '',
        'notes.txt': 'value: 2',
        'data.json': '{"value": 3}',
        'old.yaml.bak': 'value: 4',
    })
    assert load_yaml_config(config_dir) == {'value': 1}


def test_yml_and_yaml_files_are_merged_in_path_order(tmp_path):
    config_dir = write_files(tmp_path, {
        'a.yml': 'value: a\nfrom_yml: true',
        'b.yaml': 'value: b',
        'c/d.yml': 'nested: true',
    })
    assert load_yaml_config(config_dir) == {
        'value': 'b', 'from_yml': True, 'nested': True}


def test_invalid_yaml_names_the_file(tmp_path):
    config_dir = write_files(tmp_path, {'broken.yaml': 'pods: [unclosed'})
    with pytest.raises(ConfigError, match='broken.yaml'):
        load_yaml_config(config_dir)


def test_missing_directory():
    with pytest.raises(ConfigError, match='does not exist'):
        load_yaml_config('/nonexistent/config/dir')


# ---- paths ------------------------------------------------------------------
@pytest.mark.parametrize('path, expected', [
    ('a', {'b': [10, {'c': 'deep'}]}),
    ('a/b/0', 10),
    ('a/b/1/c', 'deep'),
    ('a/missing', None),
    ('a/b/5', None),
    ('a/b/not-an-index', None),
    ('a/b/0/too-deep', None),
])
def test_extract_value_by_path(path, expected):
    config = {'a': {'b': [10, {'c': 'deep'}]}}
    assert extract_value_by_path(path, config) == expected


def test_extract_value_by_path_requires_a_string():
    with pytest.raises(ConfigError, match='String expected'):
        extract_value_by_path(['a'], {})


# ---- extends ----------------------------------------------------------------
def test_extends_merges_base_and_own_values_win():
    config = {
        '.base': {'os': 'linux', 'env': {'A': '1', 'B': '1'},
                  'healthcheck': {'url': 'http://x/health'}},
        'item': {'extends': '.base', 'env': {'B': '2'},
                 'healthcheck': {'expected_result': {'codes': [200]}}},
    }
    assert unfold(config, 'item') == {
        'os': 'linux',
        'env': {'A': '1', 'B': '2'},
        'healthcheck': {'url': 'http://x/health',
                        'expected_result': {'codes': [200]}},
    }


def test_extends_chain():
    config = {
        '.a': {'level': 'a', 'from_a': True},
        '.b': {'extends': '.a', 'level': 'b', 'from_b': True},
        'item': {'extends': '.b', 'level': 'item'},
    }
    assert unfold(config, 'item') == {
        'level': 'item', 'from_a': True, 'from_b': True}


def test_extends_list_earlier_base_wins(caplog):
    config = {
        '.first': {'os': 'linux', 'only_first': 1},
        '.second': {'os': 'mac', 'only_second': 2},
        'item': {'extends': ['.first', '.second']},
    }
    with caplog.at_level(logging.WARNING):
        assert unfold(config, 'item') == {
            'os': 'linux', 'only_first': 1, 'only_second': 2}
    # The priority is easy to get wrong, so a conflict is reported.
    assert [r.getMessage() for r in caplog.records] == [
        'Config "item": "os" is set by both ".first" and ".second" in '
        'extends; the earlier ".first" wins']


def test_extends_conflict_in_nested_values(caplog):
    config = {
        '.a': {'start': {'cmd': 'a', 'timeout': 5}},
        '.b': {'start': {'cmd': 'b', 'timeout': 5}, 'extra': 1},
        '.c': {'start': {'cmd': 'c'}},
        'item': {'extends': ['.a', '.b', '.c']},
    }
    with caplog.at_level(logging.WARNING):
        assert unfold(config, 'item')['start'] == {'cmd': 'a', 'timeout': 5}
    # Equal values (timeout) are no conflict.
    assert [r.getMessage() for r in caplog.records] == [
        f'Config "item": "start/cmd" is set by both "{x}" and "{y}" in '
        f'extends; the earlier "{x}" wins'
        for x, y in [('.a', '.b'), ('.a', '.c'), ('.b', '.c')]]


@pytest.mark.parametrize('item', [
    # The item's own value wins over both bases: nothing to warn about.
    {'extends': ['.a', '.b'], 'os': 'win'},
    # A single base.
    {'extends': '.a'},
    # Different keys.
    {'extends': ['.a', '.c']},
])
def test_extends_without_conflicts_does_not_warn(caplog, item):
    config = {'.a': {'os': 'linux'}, '.b': {'os': 'mac'},
              '.c': {'logs': ['x']}, 'item': item}
    with caplog.at_level(logging.WARNING):
        unfold(config, 'item')
    assert caplog.records == []


def test_extends_conflict_is_reported_when_the_master_loads(tmp_path,
                                                            caplog):
    config_dir = write_files(tmp_path, {
        'templates.yml': """
            templates:
              linux: {os: linux}
              mac: {os: mac}
        """,
        'pods.yaml': """
            pods:
              pod-a: {extends: [templates/linux, templates/mac]}
        """})
    with caplog.at_level(logging.WARNING):
        config = MasterConfig(config_dir)
    assert config.pods['pod-a'].data.os == 'linux'
    assert ('Config "pods/pod-a": "os" is set by both "templates/linux" and '
            '"templates/mac" in extends; the earlier "templates/linux" wins'
            ) in caplog.text


def test_extends_nested_list_and_nested_path():
    config = {
        'templates': {'linux': {'os': 'linux'}, 'check': {'cmd': 'true'}},
        'item': {'extends': [['templates/linux'], 'templates/check']},
    }
    assert unfold(config, 'item') == {'os': 'linux', 'cmd': 'true'}


def test_extends_inside_a_nested_value():
    config = {
        '.http-check': {'url': 'http://x/health',
                        'expected_result': {'codes': [200]}},
        'item': {'healthcheck': {'extends': '.http-check'}},
    }
    assert unfold(config, 'item') == {'healthcheck': {
        'url': 'http://x/health', 'expected_result': {'codes': [200]}}}


def test_extends_base_values_are_resolved_too():
    config = {
        'shared': {'port': 8080},
        '.base': {'ports': [{'from': 'shared/port'}]},
        'item': {'extends': '.base'},
    }
    assert unfold(config, 'item') == {'ports': [8080]}


def test_extends_does_not_change_the_base():
    config = {
        '.base': {'env': {'A': '1'}},
        'one': {'extends': '.base', 'env': {'B': '2'}},
        'two': {'extends': '.base'},
    }
    assert unfold(config, 'one') == {'env': {'A': '1', 'B': '2'}}
    assert unfold(config, 'two') == {'env': {'A': '1'}}


@pytest.mark.parametrize('extends, error', [
    ('.missing', 'Dict expected in ".missing"'),
    ('.scalar', 'Dict expected in ".scalar"'),
    ([1], 'String expected'),
])
def test_extends_errors(extends, error):
    config = {'.scalar': 'text', 'item': {'extends': extends}}
    with pytest.raises(ConfigError, match=error):
        unfold(config, 'item')


@pytest.mark.parametrize('config', [
    {'item': {'extends': 'item'}},
    {'.a': {'extends': '.b'}, '.b': {'extends': '.a'},
     'item': {'extends': '.a'}},
], ids=['self', 'loop'])
def test_extends_circular_reference(config):
    with pytest.raises(ConfigError, match='Circular reference'):
        unfold(config, 'item')


# ---- from -------------------------------------------------------------------
def test_from_copies_values_of_any_type():
    config = {
        'shared': {'host': 'example.org', 'ports': [80, 443],
                   'check': {'cmd': 'true'}},
        'item': {
            'host': {'from': 'shared/host'},
            'port': {'from': 'shared/ports/1'},
            'ports': {'from': 'shared/ports'},
            'healthcheck': {'from': 'shared/check'},
            'missing': {'from': 'shared/nothing'},
            'in_list': ['a', {'from': 'shared/host'}],
        },
    }
    assert unfold(config, 'item') == {
        'host': 'example.org',
        'port': 443,
        'ports': [80, 443],
        'healthcheck': {'cmd': 'true'},
        'missing': None,
        'in_list': ['a', 'example.org'],
    }


def test_from_resolves_references_inside_the_copied_value():
    config = {
        '.base': {'os': 'linux'},
        'shared': {'port': 8080},
        'template': {'extends': '.base', 'port': {'from': 'shared/port'},
                     'list': [{'from': 'shared/port'}]},
        'item': {'copy': {'from': 'template'}},
    }
    assert unfold(config, 'item') == {
        'copy': {'os': 'linux', 'port': 8080, 'list': [8080]}}


def test_from_with_find_and_replace():
    config = {
        'shared': {'url': 'http://host-a:8080/a/b', 'port': 8080},
        'item': {
            'plain': {'from': 'shared/url', 'find': 'a', 'replace': 'X'},
            'literal_dot': {'from': 'shared/url', 'find': '.',
                            'replace': '!', 'is_regex': False},
            'regex': {'from': 'shared/url', 'find': r'host-(\w+):(\d+)',
                      'replace': r'\1.example.org:\2', 'is_regex': True},
            'not_a_string': {'from': 'shared/port', 'find': '80',
                             'replace': '90'},
        },
    }
    assert unfold(config, 'item') == {
        # Every occurrence is replaced.
        'plain': 'http://host-X:8080/X/b',
        'literal_dot': 'http://host-a:8080/a/b',
        'regex': 'http://a.example.org:8080/a/b',
        # find/replace applies to strings only.
        'not_a_string': 8080,
    }


@pytest.mark.parametrize('value, error', [
    ({'from': 's', 'find': 'a'}, 'Redundant properties with from'),
    ({'from': 's', 'replace': 'a'}, 'Redundant properties with from'),
    ({'from': 's', 'is_regex': True}, 'Redundant properties with from'),
    ({'from': 's', 'other': 1}, 'Redundant properties with from'),
    ({'from': 's', 'find': '', 'replace': 'a'}, 'Bad find/replace'),
    ({'from': 's', 'find': 'a', 'replace': 1}, 'Bad find/replace'),
    ({'from': 's', 'find': '(', 'replace': 'a', 'is_regex': True},
     'Bad regex'),
    ({'from': 1}, 'String expected'),
])
def test_from_errors(value, error):
    config = {'s': 'abc', 'item': {'value': value}}
    with pytest.raises(ConfigError, match=error):
        unfold(config, 'item')


def test_from_circular_reference():
    config = {
        'a': {'from': 'b'},
        'b': {'from': 'a'},
        'item': {'value': {'from': 'a'}},
    }
    with pytest.raises(ConfigError, match='Circular reference'):
        unfold(config, 'item')


# ---- from_env ---------------------------------------------------------------
def test_from_env(monkeypatch, caplog):
    monkeypatch.setenv('TEST_CONFIG_VALUE', 'from-environment')
    monkeypatch.delenv('TEST_CONFIG_UNSET', raising=False)
    config = {'item': {
        'set': {'from_env': 'TEST_CONFIG_VALUE'},
        'unset': {'from_env': 'TEST_CONFIG_UNSET'},
    }}
    with caplog.at_level(logging.WARNING):
        assert unfold(config, 'item') == {
            'set': 'from-environment', 'unset': None}
    assert 'Undefined environment variable "TEST_CONFIG_UNSET"' in caplog.text


def test_from_env_with_other_properties():
    config = {'item': {'value': {'from_env': 'HOME', 'find': 'a'}}}
    with pytest.raises(ConfigError, match='Redundant properties with from_env'):
        unfold(config, 'item')


def test_from_can_reference_a_from_env_value(monkeypatch):
    monkeypatch.setenv('TEST_CONFIG_HOST', 'db.internal')
    config = {
        'shared': {'host': {'from_env': 'TEST_CONFIG_HOST'}},
        'item': {'url': {'from': 'shared/host', 'find': 'internal',
                         'replace': 'example.org'}},
    }
    assert unfold(config, 'item') == {'url': 'db.example.org'}


def test_find_and_replace_on_a_chained_reference():
    config = {
        'a': {'from': 'b'},
        'b': 'http://host-a/',
        'item': {'url': {'from': 'a', 'find': 'host-a', 'replace': 'host-b'}},
    }
    assert unfold(config, 'item') == {'url': 'http://host-b/'}


# ---- the whole master configuration ----------------------------------------
MULTI_FILE_CONFIG = {
    'templates/pods.yaml': """
        .linux-pod:
          os: linux
          env: {POD_TOOLS_PATH: /opt/tools}
          ssh: {host: {from: hosts/linux}}
        .http-check:
          url: {from: shared/base_url, find: '{port}', replace: '8080'}
          expected_result: {codes: [200]}
        hosts:
          linux: linux.example.org
        shared:
          base_url: http://localhost:{port}/health
    """,
    'templates/services.yaml': """
        .web-instance:
          ports: [8080, [8081, 8082]]
          logs: [/var/log/web.log, [/var/log/web-error.log]]
          healthcheck: {extends: .http-check}
          start: {cmd: [echo start, [echo started]]}
          stop: {cmd: echo stop}
    """,
    'pods.yaml': """
        env: {SHARED: root, LOG_TAIL_KB: 64}
        pods:
          linux-1:
            extends: .linux-pod
            env: {SHARED: pod}
          mac-1:
            os: mac
    """,
    'services/web.yaml': """
        services:
          web:
            description: Web service
            repo_url: https://example.org/web
            instances:
              prod:
                extends: .web-instance
                pod: linux-1
                env: {MODE: prod}
                custom:
                  update: {cmd: [make update]}
                  version: {cmd: cat VERSION, regex: 'v(.+)'}
              stage:
                extends: .web-instance
                pod: mac-1
                ports: 9090
                description: Web service on macOS
                env: {MODE: {from_env: TEST_WEB_MODE}}
                custom: {update: {cmd: make update}}
    """,
    'services/worker.yaml': """
        services:
          worker:
            instances:
              main:
                pod: linux-1
                repo: {path: /srv/worker}
                update_only: true
                start: {cmd: start-worker}
    """,
}


def test_master_config_from_multiple_files(tmp_path, monkeypatch):
    monkeypatch.setenv('TEST_WEB_MODE', 'staging')
    config = MasterConfig(write_files(tmp_path, MULTI_FILE_CONFIG))

    assert list(config.pods) == ['linux-1', 'mac-1']
    linux = config.pods['linux-1'].data
    assert linux.os == 'linux'
    assert linux.ssh == {'host': 'linux.example.org'}
    # Shared env first, then the pod's own values (the later one wins when
    # the scripts export them).
    # Values from extends come before the pod's own ones.
    assert linux.env == [('SHARED', 'root'), ('LOG_TAIL_KB', 64),
                         ('POD_TOOLS_PATH', '/opt/tools'), ('SHARED', 'pod')]
    assert config.pods['mac-1'].data.env == [
        ('SHARED', 'root'), ('LOG_TAIL_KB', 64)]

    assert set(config.instances) == {
        's.web.i.prod', 's.web.i.stage', 's.worker.i.main'}
    assert config.instances_by_service_name == {
        'web': ['s.web.i.prod', 's.web.i.stage'],
        'worker': ['s.worker.i.main']}
    assert config.instances_by_pod_name == {
        'linux-1': ['s.web.i.prod', 's.worker.i.main'],
        'mac-1': ['s.web.i.stage']}

    prod = config.instances['s.web.i.prod']
    assert prod.data.description == 'Web service'
    # An instance overrides the service's description.
    assert config.instances['s.web.i.stage'].data.description == (
        'Web service on macOS')
    assert prod.data.repo_url == 'https://example.org/web'
    assert prod.data.ports == [8080, 8081, 8082]
    assert prod.data.logs == ['/var/log/web.log', '/var/log/web-error.log']
    assert prod.data.start == {'cmd': ['echo start', 'echo started']}
    assert prod.data.stop == {'cmd': ['echo stop']}
    assert prod.data.healthcheck == {
        'url': 'http://localhost:8080/health',
        'expected_result': {'codes': [200]}}
    assert prod.data.custom['update'] == {'cmd': ['make update']}
    assert prod.data.env == [('MODE', 'prod')]
    assert prod.has_healthcheck and prod.has_start_cmd and prod.has_stop_cmd
    assert prod.is_custom and not prod.is_repo
    assert prod.pod_data is linux

    stage = config.instances['s.web.i.stage']
    assert stage.data.ports == [9090]
    assert stage.data.env == [('MODE', 'staging')]

    worker = config.instances['s.worker.i.main']
    assert worker.data.description == 'No description'
    assert worker.is_repo
    # update_only hides start/stop.
    assert not worker.has_start_cmd and not worker.has_stop_cmd


@pytest.mark.parametrize('config, error', [
    ("""
        pods: {pod-a: {os: linux}}
        services:
          web: {instances: {main: {pod: pod-a, helthcheck: {cmd: 'true'}}}}
     """, 'Unknown key "helthcheck" in "services/web/instances/main", '
          'did you mean "healthcheck"?'),
    ("""
        pods: {pod-a: {os: linux, strat: {cmd: x}}}
     """, 'Unknown key "strat" in "pods/pod-a", did you mean "start"?'),
    ("""
        pods: {pod-a: {os: linux}}
        services:
          web: {descriptoin: x, instances: {main: {pod: pod-a}}}
     """, 'Unknown key "descriptoin" in "services/web", '
          'did you mean "description"?'),
    # A key that resembles nothing.
    ("""
        pods: {pod-a: {os: linux, colour: red}}
     """, 'Unknown key "colour" in "pods/pod-a"$'),
    # A typo in a template fails where the template is used.
    ("""
        templates: {check: {busychek: {cmd: 'true'}}}
        pods: {pod-a: {os: linux}}
        services:
          web:
            instances: {main: {pod: pod-a, extends: templates/check}}
     """, 'Unknown key "busychek" in "services/web/instances/main", '
          'did you mean "busycheck"?'),
    ("""
        pods: {pod-a: [linux]}
     """, 'Dict expected in "pods/pod-a"'),
])
def test_unknown_keys_fail(tmp_path, config, error):
    with pytest.raises(ConfigError, match=error):
        MasterConfig(write_files(tmp_path, {'main.yaml': config}))


@pytest.mark.parametrize('config, error', [
    # An unquoted ": " turns the line into a mapping.
    ("""
        pods: {pod-a: {os: linux}}
        services:
          web:
            instances:
              main:
                pod: pod-a
                custom:
                  update:
                    cmd:
                      - echo start
                      - echo "Error: disk full"
     """, 'Command line .*Error.* in "services/web/instances/main/custom/'
          'update/cmd" is not a string; quote the whole line'),
    ("""
        pods:
          pod-a:
            os: linux
            start: {cmd: [[echo a, {echo b: c}]]}
     """, 'in "pods/pod-a/start/cmd" is not a string'),
])
def test_command_lines_must_be_strings(tmp_path, config, error):
    with pytest.raises(ConfigError, match=error):
        MasterConfig(write_files(tmp_path, {'main.yaml': config}))


def test_quoted_command_lines_load(tmp_path):
    config = MasterConfig(write_files(tmp_path, {'main.yaml': """
        pods: {pod-a: {os: linux, start: {cmd: ['echo "Error: x"', 1]}}}
    """}))
    assert config.pods['pod-a'].data.start['cmd'] == ['echo "Error: x"', 1]


@pytest.mark.parametrize('config, error', [
    ('pods: {Pod-A: {os: linux}, pod-a: {os: linux}}',
     'The pod names "Pod-A" and "pod-a" differ only in case'),
    ("""
        pods: {pod-a: {os: linux}}
        services:
          web: {instances: {main: {pod: pod-a}}}
          Web: {instances: {main: {pod: pod-a}}}
     """, 'The instance names "s.Web.i.main" and "s.web.i.main" differ '
          'only in case'),
])
def test_names_differing_only_in_case_fail(tmp_path, config, error):
    # They would share script and log files on macOS.
    with pytest.raises(ConfigError, match=error):
        MasterConfig(write_files(tmp_path, {'main.yaml': config}))


def test_top_level_keys_are_free_for_templates(tmp_path):
    config = MasterConfig(write_files(tmp_path, {'main.yaml': """
        my_templates: {linux: {os: linux}}
        anything: 1
        pods: {pod-a: {extends: my_templates/linux}}
    """}))
    assert config.pods['pod-a'].data.os == 'linux'


@pytest.mark.parametrize('services, error', [
    ({'web': {'instances': {'main': {'pod': 'missing'}}}},
     'Non-existent pod missing'),
    ({'web': {'instances': {
        'a': {'pod': 'pod-a', 'repo': {'path': '/srv'}},
        'b': {'pod': 'pod-a', 'custom': {'update': {'cmd': 'x'}}}}}},
     'Mix of repo and custom instance configs for web'),
])
def test_master_config_errors(tmp_path, services, error):
    import yaml
    config_dir = write_files(tmp_path, {'main.yaml': yaml.safe_dump(
        {'pods': {'pod-a': {'os': 'linux'}}, 'services': services})})
    with pytest.raises(ConfigError, match=error):
        MasterConfig(config_dir)


# ---- configurations shipped in the repository -------------------------------
def test_dev_stand_configuration_is_valid():
    config = MasterConfig(os.path.join(REPO_DIR, 'dev', 'config'))
    assert set(config.pods) == {'dev-online', 'mac-offline', 'win-offline'}
    assert 's.managed-app.i.dev-online' in config.instances
    assert 's.failing-update.i.dev-online' in config.instances
    env = dict(config.pods['dev-online'].data.env)
    # Root env is merged from pods.yaml and services.yaml.
    assert env['LOG_TAIL_KB'] == 64
    assert env['SERVICE_LOG_DIR'] == '/data/pod/service-logs'
    assert env['POD_TOOLS_PATH'] == '/workspace'


def test_default_configuration_is_valid():
    config = MasterConfig(os.path.join(REPO_DIR, 'config'))
    assert config.pods == {}
    assert config.instances == {}
