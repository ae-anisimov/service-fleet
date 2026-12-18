from functools import wraps
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from flask import request
from flask_socketio import Namespace, disconnect

from app.config.master import MASTER_NAME
from app.utils.runtime import Message, gen_error_msg, gen_msg, handle_errors

if TYPE_CHECKING:
    from app.master.server import AppManager


def login_required(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Re-check the session on every event: the user may have been deleted
    after the socket was opened."""
    @wraps(handler)
    def wrapped(self: 'FrontendNamespace', *args: Any, **kwargs: Any) -> Any:
        if not self.app_manager.is_user_authenticated():
            disconnect()
            return gen_error_msg('Login required')
        return handler(self, *args, **kwargs)

    return wrapped


class FrontendNamespace(Namespace):
    def __init__(self, namespace: str, app_manager: 'AppManager'):
        super().__init__(namespace)
        self.app_manager = app_manager

    def on_connect(self) -> bool:
        return self.app_manager.connect_user()

    def on_disconnect(self) -> None:
        self.app_manager.disconnect_user()

    @handle_errors(MASTER_NAME)
    @login_required
    def on_get_pod_states(self) -> Message:
        return gen_msg(self.app_manager.pods_serialized)

    @handle_errors(MASTER_NAME)
    @login_required
    def on_get_instances_for_pod(self, pod_name: str) -> Message:
        return gen_msg(self.app_manager.get_instances_for_pod(pod_name))

    @handle_errors(MASTER_NAME)
    @login_required
    def on_get_instances_for_service(self, service_name: str) -> Message:
        return gen_msg(self.app_manager.get_instances_for_service(service_name))

    @handle_errors(MASTER_NAME)
    @login_required
    def on_get_instances_for_services(self, _: Any = None) -> Message:
        return gen_msg(self.app_manager.get_instances_for_services())

    @handle_errors(MASTER_NAME)
    @login_required
    def on_get_unread_errors(self, _: Any = None) -> Message:
        return self.app_manager.get_unread_errors()

    @handle_errors(MASTER_NAME)
    @login_required
    def on_fetch_instance_log(self, data: dict[str, Any]) -> Message | None:
        return self.app_manager.fetch_instance_log(**data)

    @handle_errors(MASTER_NAME)
    @login_required
    def on_fetch_action_log(self, data: dict[str, Any]) -> Message | None:
        return gen_msg(self.app_manager.fetch_action_log(**data))

    @handle_errors(MASTER_NAME)
    @login_required
    def on_run_instance_action(self, data: dict[str, Any]) -> Message | None:
        return self.app_manager.run_instance_action(**data)

    @handle_errors(MASTER_NAME)
    @login_required
    def on_run_update_pod(self, data: dict[str, Any]) -> Message | None:
        return self.app_manager.run_update_pod(**data)


class BackendNamespace(Namespace):
    def __init__(self, namespace: str, app_manager: 'AppManager'):
        super().__init__(namespace)
        self.app_manager = app_manager

    def on_connect(self) -> bool:
        result = self.app_manager.connect_client(request.headers, request.sid)
        if isinstance(result, dict):
            return bool(result.get('success'))
        return result

    def on_disconnect(self) -> None:
        self.app_manager.disconnect_client(request.sid)

    @handle_errors(MASTER_NAME)
    def on_update_instance_state(self, data: dict[str, Any]) -> Message | None:
        self.app_manager.update_instance_state(**data)

    @handle_errors(MASTER_NAME)
    def on_report_error(self, data: dict[str, Any]) -> Message | None:
        self.app_manager.report_client_error(request.sid, data)

    @handle_errors(MASTER_NAME)
    def on_update_action_log(self, data: dict[str, Any]) -> Message | None:
        data['log_lines'] = data.pop('log', None)
        return self.app_manager.update_action_log(**data)
