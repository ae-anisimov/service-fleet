# :)
from gevent import monkey

monkey.patch_all()

import os
import re
import time
from typing import Any
from functools import wraps
from dataclasses import dataclass
from urllib.parse import urlparse
from urllib.parse import quote as code_uri
from urllib.parse import unquote as decode_uri
from argparse import ArgumentParser, Namespace
from collections.abc import Callable, Iterable, Iterator

import gevent
from ansi2html import Ansi2HTMLConverter
from werkzeug.exceptions import HTTPException
from flask.typing import ResponseReturnValue
from flask_socketio import SocketIO, join_room
from flask import (
    Flask, abort, jsonify, redirect, render_template, request, session)

BASE_PATH = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
MASTER_DIR = os.path.dirname(os.path.abspath(__file__))

from app.config.master import (
    MASTER_NAME, InstanceConfig, MasterConfig, MasterConst, PodConfig,
    load_secret_key)
from app.config.types import Commands, Namespaces, Status
from app.master.database import create_database
from app.master.models import (
    ActionLogsModel, ActivityModel, BadRequestError, Base, DatabaseError,
    ErrorEventsModel, Pagination, SettingsModel, User, UserNotFoundError,
    UserRoles, UsersModel, WrongPasswordError)
from app.master.namespaces import BackendNamespace, FrontendNamespace
from app.utils.logger import install_error_handler, log
from app.utils.runtime import (
    LogEntry, Message, gen_error_msg, gen_msg, handle_errors)
from app.utils.system import find_files, md5_for_file

# ============================================================================ #
Const = MasterConst()

app = Flask(__name__)
app.secret_key = load_secret_key(Const.MASTER_CACHE_PATH)
app.config['WTF_CSRF_ENABLED'] = False
app.config['TEMPLATES_AUTO_RELOAD'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
STATIC_FILES_HASH_MAP = {
    fpath: md5_for_file(fpath)
    for _, fpath in find_files(os.path.join(MASTER_DIR, 'static'))
}
ANSI_TO_HTML = Ansi2HTMLConverter(inline=True, scheme='osx')
# Socket.IO room of operators/admins that receive error notifications.
ERROR_WATCHERS_ROOM = 'error_watchers'
ERROR_REGEX = re.compile(r'\b(errors?|fatal|fail(ed)?)\b', re.IGNORECASE)
WARNING_REGEX = re.compile(r'\bwarn(ings?)?\b', re.IGNORECASE)
ANSI_ESCAPE_REGEX = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')


# ============================================================================ #
def _convert_ansi_log_to_html(lines: Iterable[str] | None) -> Iterator[str]:
    if lines is None:
        return
    for line in lines:
        # Match the text without color codes: "\x1b[31mERROR" has no word
        # boundary before "ERROR".
        text = ANSI_ESCAPE_REGEX.sub('', line)
        match_error = ERROR_REGEX.search(text)
        match_warning = WARNING_REGEX.search(text)
        line = ANSI_TO_HTML.convert(line, full=False)
        if match_error:
            line = f'<span class="text-red"><b>{line}</b></span>'
        elif match_warning:
            line = f'<span class="text-warning"><b>{line}</b></span>'
        yield line


def convert_ansi_text_to_html(text: str) -> list[str]:
    return list(_convert_ansi_log_to_html(text.splitlines()))


def convert_ansi_log_to_html(cmd_log: list[LogEntry]) -> list[LogEntry]:
    gen_lines = _convert_ansi_log_to_html(str(line['msg']) for line in cmd_log)
    return [
        {**cmd_log[i], 'msg': line}
        for i, line in enumerate(gen_lines)
    ]


@dataclass(frozen=True)
class PendingPod:
    """A pod that connected while its updater is still running; it is
    initialized once the updater disconnects."""
    sid: str
    revision: dict[str, str | None]
    data: dict[str, Any]


class AppManager:
    def __init__(self):
        config_dir = os.getenv('MASTER_CONFIG_DIR') or os.path.join(
            BASE_PATH, 'config')
        self.config = MasterConfig(config_dir)

        self._pod_sid_by_name: dict[str, str] = {}
        self._pod_name_by_sid: dict[str, str] = {}
        self._updater_sid_by_name: dict[str, str] = {}
        self._updater_name_by_sid: dict[str, str] = {}
        # When the pods were last asked to check an instance: a page opened
        # again within STATUS_UPDATE_INTERVAL_SEC does not repeat the checks.
        self._last_refresh_request: dict[str, float] = {}
        self._pending_pods: dict[str, PendingPod] = {}

        self.db_engine, session_factory = create_database()
        Base.metadata.create_all(self.db_engine)

        self.settings_model = SettingsModel(session_factory)
        self.user_model = UsersModel(session_factory, self.settings_model)
        self.activity_model = ActivityModel(session_factory)
        self.action_logs_model = ActionLogsModel(session_factory)
        self.error_events_model = ErrorEventsModel(session_factory)
        expected_targets = {
            *(('pod', name) for name in self.pods),
            *(('instance', instance_id) for instance_id in self.instances)
        }
        self._action_logs_by_name: dict[str, list[LogEntry]] = (
            self.action_logs_model.load_and_prune(expected_targets))

        self.frontend_namespace = FrontendNamespace(Namespaces.APP, self)
        self.backend_namespace = BackendNamespace(Namespaces.POD, self)

        self.socketio = SocketIO(
            app,
            cors_allowed_origins=Const.CORS_ALLOWED_ORIGINS,
            async_mode='gevent')
        self.socketio.on_namespace(self.frontend_namespace)
        self.socketio.on_namespace(self.backend_namespace)

        install_error_handler(
            lambda event: self.record_error_event(MASTER_NAME.lower(), event))

    @property
    def pods(self) -> dict[str, PodConfig]:
        return self.config.pods

    @property
    def pods_serialized(self) -> dict[str, dict[str, Any]]:
        return {pod.name: pod.get_state_dict() for pod in self.pods.values()}

    @property
    def instances(self) -> dict[str, InstanceConfig]:
        return self.config.instances

    @property
    def instances_by_service_name(self) -> dict[str, list[str]]:
        return self.config.instances_by_service_name

    @property
    def instances_by_pod_name(self) -> dict[str, list[str]]:
        return self.config.instances_by_pod_name

    def get_pod_sid_by_instance_id(self, instance_id: str) -> str | None:
        instance = self.instances.get(instance_id)
        if instance:
            return self._pod_sid_by_name.get(instance.pod_name)

    def run(self, host: str, port: int) -> None:
        self.socketio.run(app, host=host, port=port)

    @handle_errors(MASTER_NAME)
    def connect_client(self, headers: dict[str, str], sid: str) -> bool:
        token = headers.get('Authorization')
        if token != Const.DASHBOARD_TOKEN:
            log.error('Invalid token')
            return False

        is_pod = True
        name = headers.get('Pod-Name')
        if not name:
            is_pod = False
            name = headers.get('Pod-Updater')
        if not name:
            log.error('Pod or updater name is required')
            return False
        if name not in self.pods:
            log.error(f'Unexpected client name "{name}"')
            return False
        self._pod_name_by_sid.pop(
            self._pod_sid_by_name.pop(name, None), None)
        if is_pod:
            return self._connect_pod(name, sid, {
                'branch': headers.get('Revision-Branch'),
                'hash': headers.get('Revision-Hash'),
                'ts': headers.get('Revision-TS')
            })
        self._updater_name_by_sid.pop(
            self._updater_sid_by_name.pop(name, None), None)
        return self._connect_updater(name, sid)

    def _init_pod(self, sid: str, name: str, revision: dict[str, str | None],
                  data: dict[str, Any]) -> None:
        @handle_errors(MASTER_NAME)
        def callback(response: Message | None) -> None:
            if response:
                if response.get('success'):
                    log_names = response.get('log_names')
                    if log_names:
                        pod = self.pods[name]
                        pod.log_names = log_names.pop(pod.id)
                        for instance_id, names in log_names.items():
                            instance = self.instances.get(instance_id)
                            if not instance:
                                continue
                            instance.log_names = names
                    self.update_pod_state(name, Status.ALIVE, revision)
                    log.info(f'Pod "{name}" connected')
                    return
                error = response.get('error') or 'Unknown error'
            else:
                error = 'no response'
            self.update_pod_state(name, Status.DEAD)
            log.error(f'Failed to initialize pod "{name}": {error}')

        self.backend_namespace.emit(
            'init_pod', room=sid, data=data, callback=callback)

    def _connect_pod(self, name: str, sid: str,
                     revision: dict[str, str | None]) -> bool:
        self._pod_sid_by_name[name] = sid
        self._pod_name_by_sid[sid] = name
        pod = self.pods[name]

        data = {
            'pod_id': pod.id,
            'pod_data': pod.get_config_dict(),
            'instances': {
                instance_id: self.instances[instance_id].get_config_dict()
                for instance_id
                in self.instances_by_pod_name.get(name, [])
            }
        }
        # in case if updater is running
        if self._updater_sid_by_name.get(name):
            self._pending_pods[name] = PendingPod(
                sid=sid, revision=revision, data=data)
            log.info(f'Pod "{name}" pending')
        else:
            self._init_pod(sid, name, revision, data)
        return True

    def _connect_updater(self, name: str, sid: str) -> bool:
        self._updater_sid_by_name[name] = sid
        self._updater_name_by_sid[sid] = name

        self.update_pod_state(name, Status.UPDATING)
        log.info(f'Pod updater "{name}" connected')
        return True

    @handle_errors(MASTER_NAME)
    def disconnect_client(self, sid: str) -> None:
        pod_name = self._pod_name_by_sid.get(sid)
        if pod_name:
            del self._pod_sid_by_name[pod_name]
            del self._pod_name_by_sid[sid]
            self._pending_pods.pop(pod_name, None)
            self.update_pod_state(pod_name, Status.DEAD)
            log.info(f'Pod "{pod_name}" disconnected')
            return
        updater_name = self._updater_name_by_sid.get(sid)
        if updater_name:
            del self._updater_sid_by_name[updater_name]
            del self._updater_name_by_sid[sid]
            pod = self._pending_pods.pop(updater_name, None)
            if pod:
                def init_pod() -> None:
                    with app.app_context():
                        self._init_pod(
                            pod.sid, updater_name, pod.revision, pod.data)

                gevent.spawn(init_pod)
            else:
                self.update_pod_state(updater_name, Status.DEAD)
            log.info(f'Pod updater "{updater_name}" disconnected')

    def update_pod_state(self, pod_name: str, status: Status = Status.ALIVE,
                         revision: dict | None = None) -> None:
        pod = self.pods.get(pod_name)
        if pod:
            pod.set_state(status, revision)
            if status == Status.UPDATING:
                self._action_logs_by_name.pop(pod_name, None)
            log.info(f'Pod "{pod_name}" state updated')
            self.frontend_namespace.emit('pod_updated', pod.get_state_dict())

    # noinspection PyShadowingBuiltins
    def update_instance_state(self,
                              id: str,
                              status: str | None = None,
                              revision: dict | None = None,
                              url: str | None = None) -> None:
        instance = self.instances.get(id)
        if instance:
            instance.status = status
            instance.revision = revision
            instance.url = url
            if status == Status.UPDATING:
                self._action_logs_by_name.pop(id, None)
            log.info(f'Instance "{id}" updated')
            self.frontend_namespace.emit(
                'instance_updated', instance.get_state_dict())

    # noinspection PyShadowingNames
    def update_action_log(self, name: str,
                          log_lines: list[LogEntry] | None = None,
                          first: bool = False, final: bool = False) -> Message:
        if log_lines is None:
            log_lines = []
        log.debug(f'Action log "{name}": First {first}, Final {final}')
        if first:
            self._action_logs_by_name[name] = log_lines
        else:
            self._action_logs_by_name.setdefault(name, []).extend(log_lines)

        if final:
            try:
                logs = self._action_logs_by_name[name]
                if name in self.pods:
                    target_type = 'pod'
                elif name in self.instances:
                    target_type = 'instance'
                else:
                    return gen_error_msg(f'Unknown action log target "{name}"')
                self.action_logs_model.save(target_type, name, logs)
            except Exception as e:
                log.exception(f'Failed to save action log "{name}"')
                return gen_error_msg(repr(e))

        return gen_msg(dict(updated=True))

    @staticmethod
    def is_user_authenticated() -> bool:
        username = get_current_username()
        return bool(username) and app_manager.user_model.is_user_exists(
            username)

    def connect_user(self) -> bool:
        if not self.is_user_authenticated():
            log.warning(f'Rejected unauthenticated connection to '
                        f'{Namespaces.APP} namespace from '
                        f'{request.remote_addr}')
            return False
        if User(get_current_username(), get_current_user_role()
                ).has_permissions_of(UserRoles.OPERATOR):
            join_room(ERROR_WATCHERS_ROOM)
        log.info(f'User "{get_current_username()}" connected to '
                 f'{Namespaces.APP} namespace')
        return True

    @staticmethod
    def disconnect_user() -> None:
        log.info(f'User disconnected from {Namespaces.APP} namespace')

    # ---- error notifications ----------------------------------------------
    def record_error_event(self, source: str, event: dict[str, Any]) -> None:
        """Store an error and notify operators. Called from a logging
        handler, so the work is done in a separate greenlet."""
        gevent.spawn(self._store_error_event, source, dict(event))

    def _store_error_event(self, source: str, event: dict[str, Any]) -> None:
        try:
            ts = float(event.get('ts') or time.time())
            self.error_events_model.add(
                source=source[:255],
                level=str(event.get('level') or 'ERROR')[:16],
                logger=str(event.get('logger') or '')[:255],
                message=str(event.get('message') or '')[:4000],
                details=(str(event['details'])[:50000]
                         if event.get('details') else None),
                occurred_at_ms=int(ts * 1000))
            self.notify_error_watchers()
        except Exception:
            # Not logged at ERROR: that would be recorded again.
            log.warning('Failed to store error event', exc_info=True)

    @staticmethod
    def get_unread_errors() -> Message:
        if not User(get_current_username(), get_current_user_role()
                    ).has_permissions_of(UserRoles.OPERATOR):
            return gen_error_msg('Forbidden')
        return gen_msg(app_manager.error_events_model.unread_count())

    def notify_error_watchers(self) -> None:
        self.frontend_namespace.emit(
            'error_events_updated',
            {'unread': self.error_events_model.unread_count()},
            room=ERROR_WATCHERS_ROOM)

    def report_client_error(self, sid: str, event: Any) -> None:
        """Error reported by a pod agent or a pod updater."""
        if not isinstance(event, dict):
            return
        name = self._pod_name_by_sid.get(sid)
        if name:
            source = f'pod {name}'
        else:
            name = self._updater_name_by_sid.get(sid)
            if not name:
                return
            source = f'updater {name}'
        self._store_error_event(source, event)

    def _refresh_instances_for_pod(self, pod_name: str) -> None:
        cur_time = time.time()
        sid = self._pod_sid_by_name.get(pod_name)
        if not sid:
            return
        to_update = []
        for instance_id in self.instances_by_pod_name.get(pod_name, []):
            last_request = self._last_refresh_request.get(instance_id, 0)
            if cur_time - last_request >= Const.STATUS_UPDATE_INTERVAL_SEC:
                to_update.append(instance_id)
        if to_update:
            for instance_id in to_update:
                self._last_refresh_request[instance_id] = cur_time
            self.backend_namespace.emit('refresh_instances', room=sid, data={
                'instance_ids': to_update
            })

    def _refresh_instances_for_pods(self, pods_name: Iterable[str]) -> None:
        for pod_name in pods_name:
            self._refresh_instances_for_pod(pod_name)

    def _get_states_by_instance_ids(self, instance_ids: Iterable[str]
                                    ) -> dict[str, Any]:
        pod_states = {}
        instances_states = []

        for instance_id in instance_ids:
            instance = self.instances[instance_id]
            pod_name = instance.pod_name

            if pod_name not in pod_states and pod_name in self.pods:
                pod_states[pod_name] = self.pods[pod_name].get_state_dict()

            instances_states.append(instance.get_state_dict())

        self._refresh_instances_for_pods(pod_states)
        return {
            'pod_states': pod_states,
            'instances_states': instances_states
        }

    def get_instances_for_pod(self, pod_name: str) -> dict[str, Any]:
        instance_ids = self.instances_by_pod_name.get(pod_name, [])
        if not instance_ids:
            pod = self.pods.get(pod_name)
            if pod is None:
                pod_states = {}
            else:
                pod_states = {pod_name: pod.get_state_dict()}
            return {'pod_states': pod_states, 'instances_states': []}
        return self._get_states_by_instance_ids(instance_ids)

    def get_instances_for_service(self, service_name: str) -> dict[str, Any]:
        return self._get_states_by_instance_ids(
            self.instances_by_service_name.get(service_name, []))

    def get_instances_for_services(self) -> dict[str, Any]:
        return self._get_states_by_instance_ids(self.instances)

    def fetch_instance_log(self, log_index: int, pod_name: str | None = None,
                           instance_id: str | None = None) -> Message:
        if pod_name:
            sid = self._pod_sid_by_name.get(pod_name)
        else:
            sid = self.get_pod_sid_by_instance_id(instance_id)
        if not sid:
            return gen_error_msg('Pod not found')
        data = self.backend_namespace.call(
            event='fetch_instance_log',
            sid=sid,
            data={
                'log_index': log_index,
                'instance_id': instance_id
            },
            timeout=5)
        if data['success']:
            data['data'] = convert_ansi_text_to_html(data.get('data'))
        return data

    def fetch_action_log(self, name: str, start_line: int = 0,
                         output_html: bool = False) -> dict[str, Any]:
        log_entries = self._action_logs_by_name.get(name, [])[start_line:]
        if output_html:
            log_entries = convert_ansi_log_to_html(log_entries)
        is_updating = False
        if name in self.pods:
            is_updating = self.pods[name].status == Status.UPDATING
        elif name in self.instances:
            is_updating = self.instances[name].status == Status.UPDATING
        return {
            'log': log_entries,
            'name': name,
            'is_updating': is_updating
        }

    def run_instance_action(self, instance_id: str, command: str,
                            args: dict | None = None) -> Message:
        if get_current_user_role() == UserRoles.READONLY:
            return gen_error_msg('Forbidden')
        if not Commands.has(command):
            return gen_error_msg('Invalid command')
        instance = self.instances.get(instance_id)
        if not instance:
            return gen_error_msg('Instance not found')
        sid = self._pod_sid_by_name.get(instance.pod_name)
        if not sid:
            return gen_error_msg('Pod not found')
        username = get_current_username()
        app_manager.activity_model.add_log(
            username=username,
            text=f'executing "{command}" command for instance "{instance_id}" '
                 f'on "{instance.pod_name}" pod')
        return self.backend_namespace.call(
            'run_instance_action',
            sid=sid,
            data={
                'instance_id': instance_id,
                'command': command,
                'username': username,
                'args': args
            },
            timeout=5)

    def run_update_pod(self, pod_name: str, revision: str) -> Message:
        if get_current_user_role() == UserRoles.READONLY:
            return gen_error_msg('Forbidden')
        sid = self._pod_sid_by_name.get(pod_name)
        if not sid:
            return gen_error_msg('Pod not found')
        username = get_current_username()
        app_manager.activity_model.add_log(
            username=username,
            text=f'updating "{pod_name}" pod')
        return self.backend_namespace.call(
            'run_update_pod',
            sid=sid,
            data={
                'revision': revision,
                'username': username
            },
            timeout=5)


app_manager = AppManager()


# ============================================================================ #
def get_current_username() -> str | None:
    return session.get('username')


def get_current_user_role(username: str | None = None) -> str:
    if username is None:
        username = get_current_username()
    if username is not None:
        role = app_manager.user_model.get_user_role(username)
    else:
        role = None
    return role or UserRoles.READONLY


def roles_required(*roles: str) -> Callable[[Callable], Callable]:
    """Allow logged-in users with one of ``roles`` (admins always); API
    routes also accept the dashboard token."""
    def wrapper(f: Callable) -> Callable:
        @wraps(f)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            api = request.full_path.startswith('/api/')
            if api:
                auth = request.headers.get('authorization')
                if auth and auth == Const.DASHBOARD_TOKEN:
                    return f(*args, **kwargs)

            username = get_current_username()
            if (not username
                    or not app_manager.user_model.is_user_exists(username)):
                if api:
                    return jsonify(message='Login required'), 401
                uri = urlparse(request.url)
                query = uri.query
                if query:
                    query = '?' + query
                uri = code_uri(f'{uri.path}{query}', safe='')
                return redirect(f'/login?from={uri}')
            user_role = get_current_user_role(username)
            if user_role != UserRoles.ADMIN and user_role not in roles:
                if api:
                    return jsonify(message='Forbidden'), 403
                abort(403)
            return f(*args, **kwargs)

        return wrapped

    return wrapper


@app.context_processor
def inject_data() -> dict[str, Any]:
    username = get_current_username()
    current_user = User(
        username=username, role=get_current_user_role(username))
    unread_errors = 0
    if current_user.has_permissions_of(UserRoles.OPERATOR):
        unread_errors = app_manager.error_events_model.unread_count()
    return dict(
        pods=app_manager.pods,
        services=app_manager.instances_by_service_name,
        user_roles=list(UserRoles),
        current_user=current_user,
        unread_errors=unread_errors
    )


@app.template_filter('file_hash')
def apply_static_file_hash(path: str) -> str:
    """Append the file's hash to a static URL to bust browser caches."""
    decoded_path = decode_uri(path)
    if path.startswith('/static/'):
        full_path = os.path.normpath(
            os.path.realpath(MASTER_DIR + decoded_path))
        if os.path.isfile(full_path):
            hashv = STATIC_FILES_HASH_MAP.get(full_path)
            if hashv:
                return f'{path}?hash={hashv}'
    raise FileNotFoundError('Unable to find static file', decoded_path)


@app.route('/')
@roles_required(UserRoles.READONLY, UserRoles.OPERATOR)
def index() -> ResponseReturnValue:
    return render_template('index.html')


@app.route('/login', methods=['GET', 'POST'])
def login() -> ResponseReturnValue:
    from_url = request.args.get('from', '')
    if not from_url.startswith('/'):
        from_url = '/' + from_url
    from_url_encoded = code_uri(from_url, safe='')

    if request.method == 'GET':
        if get_current_username():
            return redirect(from_url)
        return render_template(
            'login.html', from_url=from_url_encoded,
            registration_allowed=app_manager.user_model.registration_allowed())

    form_type = request.form.get('form_type', '').strip().lower()
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '').strip()
    error_msg = None
    user_data = {}
    try:
        if 'login' in form_type:
            user_data = app_manager.user_model.validate_user(username, password)
            app_manager.activity_model.add_log(username, 'login successful')
        elif 'register' in form_type:
            user_data = app_manager.user_model.add_user(username, password)
            app_manager.activity_model.add_log(username, 'register successful')
        else:
            error_msg = 'Unexpected form type'
    except DatabaseError as e:
        error_msg = str(e)

    if error_msg is not None:
        return render_template(
            'login.html', from_url=from_url_encoded, error_msg=error_msg,
            registration_allowed=app_manager.user_model.registration_allowed())

    session['username'] = username
    session['role'] = user_data['role']
    session.permanent = True
    return redirect(from_url)


@app.route('/logout')
def logout() -> ResponseReturnValue:
    username = session.pop('username', None)
    session.pop('role', None)
    if username:
        app_manager.activity_model.add_log(username, 'logout successful')
    return redirect('/')


@app.route('/pods')
@roles_required(UserRoles.READONLY, UserRoles.OPERATOR)
def pods_handler() -> ResponseReturnValue:
    return render_template('dashboard.html',
                           name='Pods', origin=app_manager.config.origin)


@app.route('/services')
@roles_required(UserRoles.READONLY, UserRoles.OPERATOR)
def services_handler() -> ResponseReturnValue:
    return render_template('dashboard.html',
                           name='Services', type='services')


@app.route('/pod/<pod_name>')
@roles_required(UserRoles.READONLY, UserRoles.OPERATOR)
def pod_handler(pod_name: str) -> ResponseReturnValue:
    pod = app_manager.pods.get(pod_name)
    if not pod:
        abort(404)
    return render_template('dashboard.html',
                           name=pod_name, type='pod')


@app.route('/service/<service_name>')
@roles_required(UserRoles.READONLY, UserRoles.OPERATOR)
def service_handler(service_name: str) -> ResponseReturnValue:
    service_ids = app_manager.instances_by_service_name.get(service_name)
    if not service_ids:
        abort(404)
    return render_template('dashboard.html',
                           name=service_name, type='service')


@app.route('/activity')
@roles_required(UserRoles.OPERATOR)
def activity() -> ResponseReturnValue:
    page_cur = request.args.get('page', default=1, type=int)
    page_count = app_manager.activity_model.get_page_count()
    context = {
        'logs': app_manager.activity_model.get_logs(page_cur),
        'pagination': Pagination(page_count, page_cur)
    }
    return render_template('activity.html', **context)


@app.route('/errors')
@roles_required(UserRoles.OPERATOR)
def errors() -> ResponseReturnValue:
    page_cur = request.args.get('page', default=1, type=int)
    page_count = app_manager.error_events_model.get_page_count()
    events = app_manager.error_events_model.get_events(page_cur)
    return render_template(
        'errors.html',
        events=events,
        latest_id=app_manager.error_events_model.latest_id(),
        pagination=Pagination(page_count, page_cur))


@app.route('/api/errors/acknowledge', methods=['POST'])
@roles_required(UserRoles.OPERATOR)
def api_errors_acknowledge() -> ResponseReturnValue:
    data = request.get_json(silent=True) or {}
    up_to_id = data.get('up_to_id')
    if not isinstance(up_to_id, int) or isinstance(up_to_id, bool):
        return jsonify(message='up_to_id must be an integer'), 400
    count = app_manager.error_events_model.acknowledge(up_to_id)
    if count:
        app_manager.activity_model.add_log(
            get_current_username() or 'api',
            f'marked {count} error(s) as read')
        app_manager.notify_error_watchers()
    return jsonify(message=f'{count} error(s) marked as read'), 200


@app.route('/users')
@roles_required()
def users() -> ResponseReturnValue:
    _users = app_manager.user_model.get_users()
    return render_template('users.html', users={
        username: _users[username] for username in sorted(_users.keys())
    })


@app.route('/settings')
@roles_required(UserRoles.READONLY, UserRoles.OPERATOR)
def settings() -> ResponseReturnValue:
    app_settings = None
    if get_current_user_role() == UserRoles.ADMIN:
        app_settings = app_manager.settings_model.get_all()
    return render_template('settings.html', app_settings=app_settings)


@app.route('/api/settings/update', methods=['POST'])
@roles_required()
def api_settings_update() -> ResponseReturnValue:
    data = request.get_json(silent=True) or {}
    key = data.get('key')
    value = data.get('value')
    username = get_current_username() or 'api'
    try:
        changed = app_manager.settings_model.set(key, value, username)
    except DatabaseError as e:
        return jsonify(message=str(e)), 400
    if not changed:
        return jsonify(message='Nothing changed'), 200
    app_manager.activity_model.add_log(
        username, f'changed setting "{key}" to {value!r}')
    log.info(f'{username} changed setting "{key}" to {value!r}')
    return jsonify(message='Setting updated'), 200


@app.route('/api/users/list', methods=['GET'])
@roles_required()
def api_users_list() -> ResponseReturnValue:
    return jsonify(ok=True, users=app_manager.user_model.get_users())


@app.route('/api/users/validate', methods=['POST'])
@roles_required()
def api_users_login() -> ResponseReturnValue:
    data = request.get_json()
    username = data.get('username')
    password = data.get('password')
    try:
        user_data = app_manager.user_model.validate_user(username, password)
    except DatabaseError as e:
        if isinstance(e, BadRequestError):
            code = 400
        elif isinstance(e, UserNotFoundError):
            code = 404
        elif isinstance(e, WrongPasswordError):
            code = 200
        else:
            code = 500
        return jsonify(ok=False, message=str(e)), code
    return jsonify(ok=True, role=user_data.get('role'))


@app.route('/api/users/delete', methods=['POST'])
@roles_required()
def api_users_delete() -> ResponseReturnValue:
    data = request.get_json()
    username = data.get('username')
    try:
        app_manager.user_model.delete_user(username)
        app_manager.activity_model.add_log(
            get_current_username() or 'api', f'deleted user {username}')
        return jsonify(message=f'User {username} successfully deleted'), 200
    except DatabaseError as e:
        return jsonify(message=str(e)), 400


@app.route('/api/users/role_update', methods=['POST'])
@roles_required()
def api_users_role_update() -> ResponseReturnValue:
    data = request.get_json()
    username = data.get('username')
    role = data.get('role')
    try:
        updated = app_manager.user_model.update_user_role(username, role)
        if not updated:
            return jsonify(message='Nothing changed'), 200
        current_username = get_current_username() or 'api'
        app_manager.activity_model.add_log(
            current_username, f'changed {username} user role to {role}')
        if role == UserRoles.ADMIN:
            log.warning(
                f'{current_username} changed {username} user role to {role}')
        return jsonify(message=f'User {username} successfully updated'), 200
    except DatabaseError as e:
        return jsonify(message=str(e)), 400


@app.route('/api/users/password_update', methods=['POST'])
@roles_required(UserRoles.READONLY, UserRoles.OPERATOR)
def api_users_password_update() -> ResponseReturnValue:
    """Change a password: users change their own, admins and the API token
    any (the old password is required in both cases)."""
    data = request.get_json(silent=True) or {}
    username = data.get('username')
    current_username = get_current_username()
    if (current_username and username != current_username
            and get_current_user_role(current_username) != UserRoles.ADMIN):
        return jsonify(message='Forbidden'), 403
    password = data.get('password')
    password_new = data.get('password_new')
    try:
        app_manager.user_model.update_user_password(
            username, password, password_new)
        return jsonify(message='Password successfully updated'), 200
    except DatabaseError as e:
        return jsonify(message=str(e)), 400


def server_error(error: HTTPException) -> ResponseReturnValue:
    # Flask already logs the traceback of an unhandled exception (500).
    error_code = error.code
    return render_template('error.html', error=error), error_code


app.register_error_handler(403, server_error)
app.register_error_handler(404, server_error)
app.register_error_handler(500, server_error)


# ============================================================================ #
def parse_args() -> Namespace:
    parser = ArgumentParser()
    parser.add_argument('-P', '--port', default=7770, type=int, help="port")
    parser.add_argument('-H', '--host', default='0.0.0.0', help="host")
    return parser.parse_args()


def run() -> None:
    args = parse_args()
    log.info(f"Starting up at http://{args.host}:{args.port}")
    app_manager.run(args.host, args.port)
