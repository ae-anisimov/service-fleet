import os
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Self

from app.utils.system import ValuesStrEnum


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class BaseConst:
    """Process settings read from the environment once, at import."""
    DASHBOARD_TOKEN: str = os.environ.pop('DASHBOARD_TOKEN')

    def serialized(self) -> dict[str, Any]:
        return asdict(self)


class Namespaces(ValuesStrEnum):
    APP = '/app'
    POD = '/pod'


class Status(ValuesStrEnum):
    ALIVE = 'alive'
    DEAD = 'dead'
    IDLE = 'idle'
    UPDATING = 'updating'


class Commands(ValuesStrEnum):
    START = 'start'
    STOP = 'stop'
    UPDATE = 'update'


@dataclass
class BaseConfigData:
    @classmethod
    def create(cls, **kwargs: Any) -> Self:
        """Build from a config mapping, ignoring unknown keys."""
        names = {f.name for f in fields(cls)}
        # noinspection PyArgumentList
        return cls(**{k: v for k, v in kwargs.items() if k in names})

    def serialized(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PodConfigData(BaseConfigData):
    os: str = ""
    env: list[tuple[str, str | None]] = field(default_factory=list)
    repo: dict[str, Any] = field(default_factory=dict)
    start: dict[str, Any] = field(default_factory=dict)
    stop: dict[str, Any] = field(default_factory=dict)
    logs: list[str] = field(default_factory=list)
    ssh: dict[str, Any] = field(default_factory=dict)


@dataclass
class InstanceConfigData(BaseConfigData):
    service_name: str = ""
    instance_name: str = ""
    description: str = ""
    repo_url: str = ""
    changelog_url: str = ""
    pod: str = ""
    ports: list[int] = field(default_factory=list)
    url: str = ""
    env: list[tuple[str, str | None]] = field(default_factory=list)
    update_only: bool = False
    repo: dict[str, Any] = field(default_factory=dict)
    custom: dict[str, Any] = field(default_factory=dict)
    start: dict[str, Any] = field(default_factory=dict)
    stop: dict[str, Any] = field(default_factory=dict)
    healthcheck: dict[str, Any] = field(default_factory=dict)
    busycheck: dict[str, Any] = field(default_factory=dict)
    logs: list[str] = field(default_factory=list)
