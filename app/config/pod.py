import json
import os
from dataclasses import dataclass
from typing import Any

from app.config.types import BaseConst, ConfigError
from app.utils.system import flatten

# The pod key in the master configuration (required).
POD_NAME: str = os.environ['POD_NAME']
POD_NAME_TITLE = f'Pod "{POD_NAME}"'


def cmd_escape_str(data: str | float | bool | None) -> str:
    """Quote a value for a shell script (JSON string syntax)."""
    if data is not None and not isinstance(data, (str, int, float, bool)):
        raise ConfigError("Unexpected command argument type")
    return json.dumps(data, ensure_ascii=False)


def get_command(data: dict[str, Any]) -> list[str] | None:
    """Shell lines for a ``{cmd, working_path}`` config block."""
    cmd = data.get('cmd')
    if cmd:
        working_path = data.get('working_path')
        result = []
        if working_path:
            result.append(f'cd {cmd_escape_str(working_path)}')
        result.extend(flatten(cmd))
        return result


@dataclass(frozen=True)
class PodConst(BaseConst):
    DASHBOARD_URL: str = os.environ['DASHBOARD_URL']
    POD_CACHE_PATH: str = os.environ['POD_CACHE_PATH']
    POD_NAME: str = POD_NAME
    POD_LOGS_PATH: str = (
        os.getenv('POD_LOGS_PATH') or f'{POD_CACHE_PATH}/action-logs')

    RECONNECT_RETRY_INTERVAL_SEC: float = float(
        os.getenv('RECONNECT_RETRY_INTERVAL_SEC') or 5)
    HEALTHCHECK_RETRY_COUNT: int = int(
        os.getenv('HEALTHCHECK_RETRY_COUNT') or 10)
    HEALTHCHECK_DELAY_SEC: float = float(
        os.getenv('HEALTHCHECK_DELAY_SEC') or 1)
    BUSYCHECK_RETRY_COUNT: int = int(
        os.getenv('BUSYCHECK_RETRY_COUNT') or 60)
    BUSYCHECK_RETRY_DELAY_SEC: float = float(
        os.getenv('BUSYCHECK_RETRY_DELAY_SEC') or 10)
    CHECK_TIMEOUT_SEC: float = float(
        os.getenv('CHECK_TIMEOUT_SEC') or 10)
    # Background health checks of all instances; 0 turns them off.
    MONITOR_INTERVAL_SEC: float = float(
        os.getenv('MONITOR_INTERVAL_SEC') or 30)
