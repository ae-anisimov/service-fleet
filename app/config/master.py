import difflib
import os
import re
import secrets
from typing import Any, ClassVar
from dataclasses import dataclass, fields
from collections import defaultdict
from collections.abc import Iterable

from app.config.loader import load_yaml_config
from app.config.types import (
    BaseConst, ConfigError, InstanceConfigData, PodConfigData, Status)
from app.utils.git import get_repo_origin_url
from app.utils.logger import log
from app.utils.system import flatten, merge_dicts

BASE_PATH = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

MASTER_NAME = 'Master'

SERVICE_KEYS = frozenset({'description', 'changelog_url', 'repo_url',
                          'instances'})
POD_KEYS = frozenset(f.name for f in fields(PodConfigData))
# Set from the service and instance names.
INSTANCE_KEYS = frozenset(f.name for f in fields(InstanceConfigData)) - {
    'service_name', 'instance_name'}


def extract_value_by_path(path: str, config: Any) -> Any:
    if not isinstance(path, str):
        raise ConfigError('String expected')
    path_keys = path.split('/')
    last_key_index = len(path_keys) - 1
    for i, key in enumerate(path_keys):
        if isinstance(config, list):
            try:
                key = int(key)
            except ValueError:
                return
        elif not isinstance(config, dict):
            return
        if isinstance(config, dict):
            value = config.get(key)
        else:
            try:
                # noinspection bad-index
                value = config[key]
            except IndexError:
                return
        if i == last_key_index:
            return value
        config = value


def _conflicting_keys(first: dict, second: dict,
                      prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    """Key paths set to different values in both dicts (nested dicts are
    compared key by key, as they are merged)."""
    conflicts = []
    for key in first.keys() & second.keys():
        a, b = first[key], second[key]
        if isinstance(a, dict) and isinstance(b, dict):
            conflicts.extend(_conflicting_keys(a, b, prefix + (key,)))
        elif a != b:
            conflicts.append(prefix + (key,))
    return sorted(conflicts)


def _has_key_path(data: Any, key_path: tuple[str, ...]) -> bool:
    for key in key_path:
        if not isinstance(data, dict) or key not in data:
            return False
        data = data[key]
    return True


def _warn_extends_conflicts(bases: list[tuple[str, dict]], own: dict,
                            where: str) -> None:
    """Warn when bases listed in one ``extends`` set the same key to
    different values: the earlier base wins, which may be unexpected. Keys
    the item sets itself are not reported, since its own value wins."""
    for i, (first_path, first) in enumerate(bases):
        for second_path, second in bases[i + 1:]:
            for key_path in _conflicting_keys(first, second):
                if _has_key_path(own, key_path):
                    continue
                log.warning(
                    f'Config "{where}": "{"/".join(key_path)}" is set by both '
                    f'"{first_path}" and "{second_path}" in extends; the '
                    f'earlier "{first_path}" wins')


def _add_traversed_ref(path: str,
                       traversed: dict[str, None]) -> dict[str, None]:
    if path in traversed:
        traversed_paths = " -> ".join(list(traversed.keys()) + [path])
        raise ConfigError(f'Circular reference from: {traversed_paths}')
    traversed = dict(traversed)
    traversed[path] = None
    return traversed


def _unfold_instance_config(data: Any, config: dict,
                            traversed: dict[str, None]) -> Any:
    if isinstance(data, dict):
        if 'from_env' in data:
            if len(data) != 1:
                raise ConfigError('Redundant properties with from_env')
            from_env = data['from_env']
            data = os.environ.get(from_env)
            if data is None:
                log.warning(f'Undefined environment variable "{from_env}"')
        elif 'from' in data:
            _from = data['from']
            has_find = 'find' in data
            has_replace = 'replace' in data
            prop_count = 1
            has_is_regex = 'is_regex' in data
            if has_find or has_replace:
                prop_count += 2
                if has_is_regex:
                    prop_count += 1
            if len(data) != prop_count:
                raise ConfigError('Redundant properties with from')
            unfolded_data = extract_value_by_path(_from, config)
            # Resolve the referenced value first: it may itself be a
            # reference (from, from_env, extends) that find/replace must see
            # resolved.
            if isinstance(unfolded_data, (dict, list)):
                unfolded_data = _unfold_instance_config(
                    unfolded_data, config, _add_traversed_ref(_from, traversed))
            if has_find and isinstance(unfolded_data, str):
                find = data.get('find')
                replace = data.get('replace')
                if not find or not isinstance(
                        find, str) or not isinstance(replace, str):
                    raise ConfigError('Bad find/replace')
                if data.get('is_regex'):
                    try:
                        r = re.compile(find)
                    except re.error as e:
                        raise ConfigError(f'Bad regex "{find}" ({e})') from e
                    unfolded_data = r.sub(replace, unfolded_data)
                else:
                    unfolded_data = unfolded_data.replace(find, replace)
            return unfolded_data
        else:
            extends = data.get('extends')
            data = {k: v for k, v in data.items() if k != 'extends'}
            bases = []
            for path in flatten(extends):
                if not isinstance(path, str):
                    raise ConfigError('String expected')
                value = extract_value_by_path(path, config)
                if not isinstance(value, dict):
                    raise ConfigError(f'Dict expected in "{path}"')
                traversed2 = _add_traversed_ref(path, traversed)
                bases.append(
                    (path, _unfold_instance_config(value, config, traversed2)))
            _warn_extends_conflicts(bases, data, next(iter(traversed)))
            # The own values win, then the earlier bases over the later ones.
            for _, value in bases:
                merge_dicts(value, data)
                data = value
    if isinstance(data, dict):
        return {
            key: _unfold_instance_config(value, config, traversed)
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [
            _unfold_instance_config(value, config, traversed)
            for value in data
        ]
    return data


def check_keys(data: Any, allowed: frozenset[str], where: str) -> None:
    """Fail on keys the item does not support: a typo such as
    ``helthcheck`` would otherwise silently drop the setting."""
    if not isinstance(data, dict):
        raise ConfigError(f'Dict expected in "{where}"')
    for key in sorted(data.keys() - allowed, key=str):
        message = f'Unknown key "{key}" in "{where}"'
        suggestion = difflib.get_close_matches(str(key), allowed, n=1)
        if suggestion:
            message += f', did you mean "{suggestion[0]}"?'
        raise ConfigError(message)


def check_commands(data: Any, where: str, path: str = '') -> None:
    """Fail on a ``cmd`` line that is not a string. An unquoted line with
    ``": "`` in it, such as ``- echo "Error: failed"``, is a mapping in YAML
    and would only fail on the pod, when the action runs."""
    if not isinstance(data, dict):
        return
    for key, value in data.items():
        key_path = f'{path}/{key}' if path else str(key)
        if key != 'cmd':
            check_commands(value, where, key_path)
            continue
        for line in flatten(value):
            if not isinstance(line, (str, int, float)) or isinstance(
                    line, bool):
                raise ConfigError(
                    f'Command line {line!r} in "{where}/{key_path}" is not a '
                    f'string; quote the whole line if it contains ": "')


def unfold_instance_config(data: dict, config: dict, path: str) -> Any:
    """Resolve ``extends``, ``from`` and ``from_env`` references."""
    return _unfold_instance_config(data, config, {path: None})


def extend_instance_env(data: dict, root_env: dict | None = None) -> None:
    """Turn ``data['env']`` into ``[(key, value)]``, after ``root_env``."""
    env_list = list(root_env.items()) if root_env else []
    env_list.extend((data.get('env') or {}).items())
    data['env'] = env_list


def _parse_origins(value: str | None) -> str | list[str] | None:
    """``None`` keeps Socket.IO's same-origin policy; ``*`` allows any."""
    if not value:
        return None
    value = value.strip()
    if value == '*':
        return '*'
    return [origin.strip() for origin in value.split(',') if origin.strip()]


def load_secret_key(cache_path: str) -> str:
    """Return ``SECRET_KEY`` or a random key persisted in the cache dir."""
    secret_key = os.getenv('SECRET_KEY')
    if secret_key:
        return secret_key
    fpath = os.path.join(cache_path, 'secret_key')
    if os.path.isfile(fpath):
        with open(fpath) as f:
            secret_key = f.read().strip()
        if secret_key:
            return secret_key
    os.makedirs(cache_path, exist_ok=True)
    secret_key = secrets.token_hex(32)
    fd = os.open(fpath, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(secret_key)
    log.info(f'Generated a new session secret key in {fpath}')
    return secret_key


@dataclass(frozen=True)
class MasterConst(BaseConst):
    MASTER_CACHE_PATH: str = os.environ['MASTER_CACHE_PATH']
    STATUS_UPDATE_INTERVAL_SEC: float = float(
        os.getenv('STATUS_UPDATE_INTERVAL_SEC') or 5)
    CORS_ALLOWED_ORIGINS: ClassVar[str | list[str] | None] = _parse_origins(
        os.getenv('CORS_ALLOWED_ORIGINS'))


class MasterConfig:
    def __init__(self, config_dir: str):
        self.config_dir = config_dir

        # { pod_name: pod_instance }
        self.pods: dict[str, PodConfig] = {}
        # { instance_id: instance }
        self.instances: dict[str, InstanceConfig] = {}
        # { service_name: [instance_id_0, ...] }
        self.instances_by_service_name = defaultdict(list)
        # { pod_name: [instance_id_0, ...] }
        self.instances_by_pod_name = defaultdict(list)

        self.load_config()

        self.origin = get_repo_origin_url(BASE_PATH)

    def load_config(self) -> None:
        self.pods.clear()

        self.instances.clear()
        self.instances_by_service_name.clear()
        self.instances_by_pod_name.clear()

        config = load_yaml_config(self.config_dir)

        pods_env = config.get('env') or {}
        pods = config.get('pods') or {}
        for pod_name, pod_data in sorted(pods.items()):
            pod_data = unfold_instance_config(
                pod_data, config, f'pods/{pod_name}')
            check_keys(pod_data, POD_KEYS, f'pods/{pod_name}')
            check_commands(pod_data, f'pods/{pod_name}')
            extend_instance_env(pod_data, pods_env)
            self.pods[pod_name] = PodConfig(
                name=pod_name, data=PodConfigData.create(**pod_data))

        services = config.get('services', {}) or {}
        for service_name, service_data in sorted(services.items()):
            service_data = unfold_instance_config(
                service_data, config, f'services/{service_name}')
            check_keys(service_data, SERVICE_KEYS, f'services/{service_name}')
            description = service_data.get('description') or 'No description'
            changelog_url = service_data.get('changelog_url')
            repo_url = service_data.get('repo_url')
            instances = service_data.get('instances') or {}
            repo_count = custom_count = 0
            for instance_name, instance_data in instances.items():
                where = f'services/{service_name}/instances/{instance_name}'
                check_keys(instance_data, INSTANCE_KEYS, where)
                check_commands(instance_data, where)
                extend_instance_env(instance_data)
                # An instance may override the service's values.
                instance_data.setdefault('description', description)
                instance_data.setdefault('changelog_url', changelog_url)
                instance_data.setdefault('repo_url', repo_url)
                instance_data['service_name'] = service_name
                instance_data['instance_name'] = instance_name

                instance_config_data = InstanceConfigData.create(
                    **instance_data)
                pod_name = instance_config_data.pod
                pod = self.pods.get(pod_name)
                if not pod:
                    raise ConfigError(f'Non-existent pod {pod_name}')

                new_instance = InstanceConfig(
                    instance_data=instance_config_data,
                    pod_data=pod.data)

                if new_instance.is_repo:
                    repo_count += 1
                if new_instance.is_custom:
                    custom_count += 1

                instance_id = new_instance.id
                self.instances[instance_id] = new_instance
                self.instances_by_pod_name[pod_name].append(instance_id)
                self.instances_by_service_name[service_name].append(instance_id)

            if repo_count and custom_count:
                raise ConfigError(
                    f'Mix of repo and custom instance configs for '
                    f'{service_name}')

        _check_case_collisions('pod', self.pods)
        _check_case_collisions('instance', self.instances)


def _check_case_collisions(kind: str, names: Iterable[str]) -> None:
    """Names become file names on the pods (scripts, logs); on macOS the
    file system ignores case, so "Web" and "web" would share files."""
    seen: dict[str, str] = {}
    for name in names:
        other = seen.setdefault(name.lower(), name)
        if other != name:
            raise ConfigError(
                f'The {kind} names "{other}" and "{name}" differ only in '
                f'case: they would share files on macOS')


def _flatten_cmd_at(config: dict | None) -> None:
    if not config:
        return
    items = config.get('cmd')
    if items:
        config['cmd'] = list(flatten(items))


class PodConfig:
    def __init__(self, name: str, data: PodConfigData):
        self.name = name
        data.logs = list(flatten(data.logs))
        _flatten_cmd_at(data.start)
        _flatten_cmd_at(data.stop)
        self.data = data
        self.revision: dict | None = None
        self.status: Status = Status.DEAD
        self.log_names: list[str] = []

    @property
    def id(self) -> str:
        return f'p.{self.name}'

    @property
    def can_update(self) -> bool:
        """The pod can update itself: the same check the pod agent makes
        before an update (start and stop commands and a repository)."""
        return bool(self.data.start.get('cmd') and self.data.stop.get('cmd')
                    and self.data.repo)

    def set_state(self, status: Status, revision: dict | None = None) -> None:
        self.status = status
        self.revision = revision

    def get_state_dict(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'os': self.data.os,
            'revision': self.revision,
            'status': self.status,
            'host': self.data.ssh.get('host'),
            'log_names': self.log_names,
            'can_update': self.can_update
        }

    def get_config_dict(self) -> dict[str, Any]:
        return self.data.serialized()


class InstanceConfig:
    def __init__(self, instance_data: InstanceConfigData,
                 pod_data: PodConfigData):
        instance_data.ports = list(flatten(instance_data.ports))
        instance_data.logs = list(flatten(instance_data.logs))
        _flatten_cmd_at(instance_data.custom.get('update'))
        _flatten_cmd_at(instance_data.custom.get('version'))
        _flatten_cmd_at(instance_data.start)
        _flatten_cmd_at(instance_data.stop)
        _flatten_cmd_at(instance_data.healthcheck)
        _flatten_cmd_at(instance_data.busycheck)
        self.data = instance_data
        self.pod_data = pod_data

        self.status: Status | None = (
            Status.DEAD if self.has_healthcheck else Status.IDLE)
        self.revision: dict | None = None
        self.url: str | None = None
        self.log_names: list[str] = []

    @property
    def service_name(self) -> str:
        return self.data.service_name

    @property
    def instance_name(self) -> str:
        return self.data.instance_name

    @property
    def pod_name(self) -> str:
        return self.data.pod

    @property
    def id(self) -> str:
        return f's.{self.service_name}.i.{self.instance_name}'

    @property
    def has_healthcheck(self) -> bool:
        healthcheck = self.data.healthcheck
        return bool(
            healthcheck and (healthcheck.get('url') or healthcheck.get('cmd')))

    @property
    def has_start_cmd(self) -> bool:
        start = self.data.start
        if not start or self.data.update_only:
            return False
        return bool(start.get('cmd'))

    @property
    def has_stop_cmd(self) -> bool:
        stop = self.data.stop
        if not stop or self.data.update_only:
            return False
        return bool(stop.get('cmd'))

    @property
    def is_repo(self) -> bool:
        return bool(self.data.repo)

    @property
    def is_custom(self) -> bool:
        return bool(self.data.custom)

    def get_state_dict(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'service_name': self.service_name,
            'description': self.data.description,
            'repo_url': self.data.repo_url,
            'changelog_url': self.data.changelog_url,
            'instance_name': self.instance_name,
            'pod_name': self.pod_name,
            'pod_host': self.pod_data.ssh.get('host'),
            'ports': self.data.ports,
            'url': self.url,
            'has_start_cmd': self.has_start_cmd,
            'has_stop_cmd': self.has_stop_cmd,
            'log_names': self.log_names,
            'status': self.status,
            'revision': self.revision,
            'is_repo': self.is_repo
        }

    def get_config_dict(self) -> dict[str, Any]:
        return self.data.serialized()
