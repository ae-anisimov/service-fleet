import argparse
from collections.abc import Iterator

import socketio

from app.config.pod import PodConst
from app.config.types import Namespaces
from app.pod.namespaces import ErrorReporter, UpdaterNamespace
from app.utils.logger import log
from app.utils.runtime import LogManager, ProcessError, iter_process

Const = PodConst()


class UpdaterManager:
    """Runs the pod update script while the pod agent is stopped and
    streams its output to the master as the pod's action log."""

    def __init__(self, script: str, username: str | None):
        self.script = script
        self.username = username

        self.sio = socketio.Client(reconnection=False)
        self.namespace = UpdaterNamespace(self.sio, Namespaces.POD, self)
        self.error_reporter = ErrorReporter(self.namespace)

        self.is_updating = False

    def run(self) -> None:
        try:
            self.sio.connect(
                url=Const.DASHBOARD_URL,
                headers={
                    'Authorization': Const.DASHBOARD_TOKEN,
                    'Pod-Updater': Const.POD_NAME
                },
                namespaces=[Namespaces.POD])
            self.error_reporter.flush()
        except Exception as e:
            log.error(f'Updater connection error: {e!r}')
        finally:
            self._update()

    def _append_action_log(self, log_manager: LogManager, final: bool) -> None:
        if log_manager.has_errors:
            return
        # noinspection PyBroadException
        try:
            self.namespace.append_action_log(Const.POD_NAME, log_manager, final)
        except Exception:
            log.exception('Failed to send the updater action log')

    def _update(self) -> None:
        if self.is_updating:
            return
        cmd_log = LogManager(Const.POD_LOGS_PATH, Const.POD_NAME)
        self.is_updating = True
        # noinspection PyBroadException
        try:
            for line in self.updater():
                cmd_log.add(line)
                if cmd_log.ready_to_send():
                    self._append_action_log(cmd_log, final=False)
        except ProcessError as e:
            log.error(f'Process error: {e}')
        except Exception:
            log.exception('Pod update failed')
        finally:
            self._append_action_log(cmd_log, final=True)
            if self.namespace.is_connected:
                self.sio.disconnect()

    @staticmethod
    def connect_master() -> None:
        log.info('Connected to master')

    @staticmethod
    def disconnect_master() -> None:
        log.info('Disconnected from master')

    def updater(self) -> Iterator[str]:
        if self.username:
            yield f'Triggered by {self.username}'
        yield f'Start updating "{Const.POD_NAME}"'
        yield from iter_process(
            script_path=self.script, start_new_session=True)
        yield 'Done.'


def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True, help="Script")
    parser.add_argument("--username", help="Username")
    args = parser.parse_args()

    updater = UpdaterManager(args.script, args.username)
    updater.run()
