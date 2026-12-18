import threading
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from socketio.client import Client

from app.config.pod import POD_NAME_TITLE
from app.utils.logger import install_error_handler
from app.utils.runtime import LogEntry, LogManager, Message, handle_errors

if TYPE_CHECKING:
    from app.pod.agent import PodManager
    from app.updater import UpdaterManager


class ClientNamespace:
    """Handlers of one Socket.IO namespace on a client connection."""

    def __init__(self, sio: Client, namespace: str):
        self.sio = sio
        self.namespace = namespace
        self._disconnected = False

        self.attach('connect', self.on_connect)
        self.attach('disconnect', self.on_disconnect)

    def on_connect(self) -> None:
        self._disconnected = False

    def on_disconnect(self) -> None:
        self._disconnected = True

    @property
    def is_connected(self) -> bool:
        return not self._disconnected and self.sio.connected

    def attach(self, event: str, handler: Callable[..., Any]) -> None:
        self.sio.on(event, handler, namespace=self.namespace)

    def emit(self, event: str, data: Any) -> None:
        self.sio.emit(event=event, data=data, namespace=self.namespace)

    def call(self, event: str, data: Any, timeout: float = 10) -> Any:
        return self.sio.call(
            event=event, data=data, namespace=self.namespace, timeout=timeout)

    def update_action_log(self, name: str, log_entries: list[LogEntry],
                          first: bool = False, final: bool = False,
                          timeout: float = 10) -> bool:
        if not log_entries and not final:
            return True
        response = self.call('update_action_log', data={
            'name': name,
            'log': log_entries,
            'first': first,
            'final': final
        }, timeout=timeout)
        return bool(response and response.get('success'))

    def append_action_log(self, name: str, log_manager: LogManager,
                          final: bool) -> None:
        """Send buffered lines; the spool file is removed only after the
        final chunk was accepted by the master."""
        try:
            if not self.is_connected:
                updated = False
            else:
                updated = self.update_action_log(
                    name=name,
                    log_entries=log_manager.get_buffer(),
                    first=log_manager.first_send,
                    final=final)
        except Exception as e:
            updated = False
            if not log_manager.has_errors:
                log_manager.has_errors = True
                raise e

        if final:
            log_manager.close()
            if updated:
                log_manager.remove()
        elif updated:
            log_manager.drop_buffer()


class ErrorReporter:
    """Forward ERROR+ log records to the master (``report_error``).

    Records logged while disconnected are kept in a bounded buffer and sent
    by ``flush()`` after the next successful connection.
    """
    # Connection problems of the Socket.IO client itself are reported by our
    # own reconnect loop; the library's internal errors would only be noise.
    IGNORED_LOGGERS = ('engineio', 'socketio')
    MAX_PENDING = 100

    def __init__(self, namespace: ClientNamespace):
        self.namespace = namespace
        self._pending: deque[dict[str, Any]] = deque(maxlen=self.MAX_PENDING)
        self._lock = threading.Lock()
        install_error_handler(self._on_error, self.IGNORED_LOGGERS)

    def _on_error(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._pending.append(event)
        self.flush()

    def flush(self) -> None:
        while self.namespace.is_connected:
            with self._lock:
                if not self._pending:
                    return
                event = self._pending.popleft()
            try:
                self.namespace.emit('report_error', event)
            except Exception:
                with self._lock:
                    self._pending.appendleft(event)
                return


class PodNamespace(ClientNamespace):
    def __init__(self, sio: Client, namespace: str,
                 pod_manager: 'PodManager'):
        super().__init__(sio, namespace)

        self.pod_manager = pod_manager

        self.attach('init_pod', self.on_init_pod)
        self.attach('refresh_instances', self.on_refresh_instances)
        self.attach('fetch_instance_log', self.on_fetch_instance_log)
        self.attach('run_instance_action', self.on_run_instance_action)
        self.attach('run_update_pod', self.on_run_update_pod)

    def on_connect(self) -> None:
        super().on_connect()
        self.pod_manager.connect_master()

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self.pod_manager.disconnect_master()

    @handle_errors(POD_NAME_TITLE)
    def on_init_pod(self, data: dict[str, Any]) -> Message | None:
        return self.pod_manager.init_pod(**data)

    @handle_errors(POD_NAME_TITLE)
    def on_refresh_instances(self, data: dict[str, Any]) -> Message | None:
        self.pod_manager.refresh_instances(**data)

    @handle_errors(POD_NAME_TITLE)
    def on_fetch_instance_log(self, data: dict[str, Any]) -> Message | None:
        return self.pod_manager.fetch_instance_log(**data)

    @handle_errors(POD_NAME_TITLE)
    def on_run_instance_action(self, data: dict[str, Any]) -> Message | None:
        return self.pod_manager.run_instance_action(**data)

    @handle_errors(POD_NAME_TITLE)
    def on_run_update_pod(self, data: dict[str, Any]) -> Message | None:
        return self.pod_manager.run_update_pod(**data)


class UpdaterNamespace(ClientNamespace):
    def __init__(self, sio: Client, namespace: str,
                 updater_manager: 'UpdaterManager'):
        super().__init__(sio, namespace)

        self.updater_manager = updater_manager

    def on_connect(self) -> None:
        super().on_connect()
        self.updater_manager.connect_master()

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self.updater_manager.disconnect_master()
