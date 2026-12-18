import time
from collections.abc import Iterable
from dataclasses import dataclass
from threading import RLock
from typing import Any, ClassVar

import bcrypt
from sqlalchemy import (JSON, BigInteger, Boolean, CheckConstraint, Index,
    Integer, String, Text, delete, func, select, update)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import (
    DeclarativeBase, Mapped, Session, mapped_column, sessionmaker)

from app.utils.system import ValuesStrEnum

type SessionFactory = sessionmaker[Session]


UNSAFE_PASSWORDS = [
    "test",
    "admin",
    "designer",
]


def check_pw(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def hash_pw(password: str) -> str:
    password_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt(10))
    return password_hash.decode()


class DatabaseError(Exception):
    pass


class UserNotFoundError(DatabaseError):
    pass


class BadRequestError(DatabaseError):
    pass


class WrongPasswordError(DatabaseError):
    pass


class InsecurePasswordError(DatabaseError):
    pass


class RegistrationDisabledError(DatabaseError):
    pass


def is_insecure_password(username: str, password: str) -> bool:
    if len(password) < 5:
        return True
    password = password.strip()
    if password.isdigit():
        return True
    if not password:
        return True
    for pwd in [username] + UNSAFE_PASSWORDS:
        if pwd == password:
            return True
    return False


class Base(DeclarativeBase):
    pass


class UserRecord(Base):
    __tablename__ = 'users'
    __table_args__ = (
        CheckConstraint(
            "role IN ('readonly', 'operator', 'admin')",
            name='ck_users_role'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(128), nullable=False,
                                          unique=True)
    password_hash: Mapped[str] = mapped_column(
        'password', String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)


class UserActivityRecord(Base):
    __tablename__ = 'users_activity'
    __table_args__ = (
        Index('ix_users_activity_order', 'occurred_at_ms', 'id'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_username: Mapped[str] = mapped_column(String(128), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)


class LatestActionLogRecord(Base):
    __tablename__ = 'latest_action_logs'
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('pod', 'instance')",
            name='ck_latest_action_logs_target_type'),
    )

    target_type: Mapped[str] = mapped_column(
        String(16), primary_key=True)
    target_id: Mapped[str] = mapped_column(
        String(255), primary_key=True)
    completed_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    entries: Mapped[list] = mapped_column(JSON, nullable=False)


class AppSettingRecord(Base):
    """Application settings editable at runtime, one row per key."""
    __tablename__ = 'app_settings'

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[object] = mapped_column(JSON, nullable=True)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(128), nullable=True)


class ErrorEventRecord(Base):
    __tablename__ = 'error_events'
    __table_args__ = (
        Index('ix_error_events_acknowledged', 'acknowledged'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source: Mapped[str] = mapped_column(String(255), nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False)
    logger: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[str] = mapped_column(Text, nullable=True)
    acknowledged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False)


class UserRoles(ValuesStrEnum):
    READONLY = 'readonly'
    OPERATOR = 'operator'
    ADMIN = 'admin'


ROLE_HIERARCHY = {
    UserRoles.READONLY: 0,
    UserRoles.OPERATOR: 1,
    UserRoles.ADMIN: 2,
}


@dataclass(frozen=True)
class User:
    """The current user as seen by templates and permission checks."""
    username: str | None
    role: str | None

    @property
    def is_authenticated(self) -> bool:
        return bool(self.username and self.role)

    @property
    def is_admin(self) -> bool:
        return self.role == UserRoles.ADMIN

    @property
    def is_readonly(self) -> bool:
        return self.role == UserRoles.READONLY

    # noinspection bad-argument-type
    def has_permissions_of(self, required_role: str) -> bool:
        if not self.is_authenticated:
            return False
        user_level = ROLE_HIERARCHY.get(self.role, -1)
        required_level = ROLE_HIERARCHY.get(required_role, -1)
        return user_level >= required_level


@dataclass(frozen=True)
class SettingDefinition:
    key: str
    value_type: type
    default: Any
    title: str
    description: str = ''


class AppSettings:
    ALLOW_REGISTRATION = 'allow_registration'

    DEFINITIONS = {
        definition.key: definition for definition in (
            SettingDefinition(
                ALLOW_REGISTRATION, bool, True,
                title='Allow registration',
                description='Allow new users to register. The first account '
                            'can always be registered while there are no '
                            'users.'),
        )
    }


class SettingsModel:
    """Typed key-value application settings stored in ``app_settings``.

    A setting without a row (or with an invalid stored value) has its default
    value; a row is written on the first change."""

    def __init__(self, session_factory: SessionFactory):
        self.session_factory = session_factory

    @staticmethod
    def _definition(key) -> SettingDefinition:
        definition = AppSettings.DEFINITIONS.get(key)
        if definition is None:
            raise BadRequestError(f'Unknown setting "{key}"')
        return definition

    def get(self, key: str) -> Any:
        definition = self._definition(key)
        with self.session_factory() as session:
            record = session.get(AppSettingRecord, key)
        if record is None or not isinstance(
                record.value, definition.value_type):
            return definition.default
        return record.value

    def get_all(self) -> list[dict[str, Any]]:
        with self.session_factory() as session:
            records = {
                record.key: record for record in
                session.scalars(select(AppSettingRecord))
            }
        result = []
        for key, definition in AppSettings.DEFINITIONS.items():
            record = records.get(key)
            value = definition.default
            if record is not None and isinstance(
                    record.value, definition.value_type):
                value = record.value
            result.append({
                'key': key,
                'title': definition.title,
                'description': definition.description,
                'type': definition.value_type.__name__,
                'value': value,
                'updated_at': record.updated_at_ms // 1000 if record else None,
                'updated_by': record.updated_by if record else None
            })
        return result

    def set(self, key: str, value: Any, username: str | None = None) -> bool:
        """Validate and store a value; return ``True`` if it changed."""
        definition = self._definition(key)
        # bool is a subclass of int: check the exact type
        if type(value) is not definition.value_type:
            raise BadRequestError(
                f'Setting "{key}" expects a value of type '
                f'{definition.value_type.__name__}')
        with self.session_factory.begin() as session:
            record = session.get(AppSettingRecord, key)
            if record is not None and record.value == value:
                return False
            if record is None:
                record = AppSettingRecord(key=key)
                session.add(record)
            record.value = value
            record.updated_at_ms = int(time.time() * 1000)
            record.updated_by = username
            return True


class UsersModel:
    def __init__(self, session_factory: SessionFactory,
                 settings_model: SettingsModel):
        self.session_factory = session_factory
        self.settings_model = settings_model
        self._registration_lock = RLock()

    @property
    def allow_registration(self) -> bool:
        """The stored setting; see ``registration_allowed`` for the effective
        value."""
        return self.settings_model.get(AppSettings.ALLOW_REGISTRATION)

    @staticmethod
    def _serialize_user(user: UserRecord) -> dict[str, str]:
        return {
            'username': user.username,
            'password': user.password_hash,
            'role': user.role
        }

    def has_users(self) -> bool:
        with self.session_factory() as session:
            return bool(session.scalar(
                select(func.count()).select_from(UserRecord)))

    def registration_allowed(self) -> bool:
        """Registration is always open while there are no users, so the
        first account (an admin) can be created."""
        return not self.has_users() or self.allow_registration

    def is_user_exists(self, username: str) -> bool:
        return self.get_user(username) is not None

    def ensure_user_exists(self, username: str) -> dict[str, str]:
        user_data = self.get_user(username)
        if not user_data:
            raise UserNotFoundError('User not found')
        return user_data

    def get_user(self, username: str) -> dict[str, str] | None:
        with self.session_factory() as session:
            user = session.scalar(
                select(UserRecord).where(UserRecord.username == username))
            if user:
                return self._serialize_user(user)

    def get_user_role(self, username: str) -> str | None:
        with self.session_factory() as session:
            return session.scalar(
                select(UserRecord.role).where(
                    UserRecord.username == username))

    def get_users(self) -> dict[str, dict[str, str]]:
        with self.session_factory() as session:
            rows = session.execute(
                select(UserRecord.username, UserRecord.role)).all()
        return {username: {'role': role} for username, role in rows}

    def add_user(self, username: str, password: str,
                 role: str = UserRoles.READONLY) -> dict[str, str]:
        if not username or not password:
            raise BadRequestError('Empty username or password')
        if not UserRoles.has(role):
            raise DatabaseError('Invalid role for user')
        if is_insecure_password(username, password):
            raise InsecurePasswordError('Insecure password')

        password_hash = hash_pw(password)
        with self._registration_lock:
            try:
                with self.session_factory.begin() as session:
                    user_count = session.scalar(
                        select(func.count()).select_from(UserRecord))
                    if user_count and not self.allow_registration:
                        raise RegistrationDisabledError(
                            'Registration is disabled')
                    if session.scalar(select(UserRecord.id).where(
                            UserRecord.username == username)):
                        raise DatabaseError('User already exists')
                    user = UserRecord(
                        username=username,
                        password_hash=password_hash,
                        role=UserRoles.ADMIN if not user_count else role)
                    session.add(user)
                    session.flush()
            except IntegrityError as error:
                raise DatabaseError('User already exists') from error
        return self._serialize_user(user)

    def validate_user(self, username: str, password: str) -> dict[str, str]:
        if not username or not password:
            raise BadRequestError('Empty username or password')
        user_data = self.ensure_user_exists(username)
        if not check_pw(password, user_data['password']):
            raise WrongPasswordError('Wrong password')
        return user_data

    def delete_user(self, username: str) -> None:
        with self.session_factory.begin() as session:
            user = session.scalar(
                select(UserRecord).where(UserRecord.username == username))
            if not user:
                raise UserNotFoundError('User not found')
            session.delete(user)

    def update_user_role(self, username: str, role: str) -> bool:
        if not UserRoles.has(role):
            raise DatabaseError('Invalid role for user')
        with self.session_factory.begin() as session:
            user = session.scalar(
                select(UserRecord).where(UserRecord.username == username))
            if not user:
                raise UserNotFoundError('User not found')
            if user.role == role:
                return False
            user.role = role
            return True

    def update_user_password(self, username: str, old_password: str,
                             new_password: str) -> None:
        self.validate_user(username, old_password)
        if not new_password:
            raise BadRequestError('Empty password')
        if is_insecure_password(username, new_password):
            raise InsecurePasswordError('Insecure password')
        with self.session_factory.begin() as session:
            user = session.scalar(
                select(UserRecord).where(UserRecord.username == username))
            if not user:
                raise UserNotFoundError('User not found')
            user.password_hash = hash_pw(new_password)


@dataclass
class Pagination:
    TOTAL_PAGE_BUTTONS: ClassVar[int] = 5

    page_total: int
    page_cur: int

    @property
    def has_prev(self) -> bool:
        return self.page_cur > 1

    @property
    def has_next(self) -> bool:
        return self.page_cur < self.page_total

    @property
    def is_first_page(self) -> bool:
        return self.page_cur == 1

    @property
    def is_last_page(self) -> bool:
        return self.page_cur == self.page_total

    def page_range(self) -> range:
        half = self.TOTAL_PAGE_BUTTONS // 2
        start = max(1, self.page_cur - half)
        end = start + self.TOTAL_PAGE_BUTTONS - 1

        if end > self.page_total:
            end = self.page_total
            start = max(1, end - self.TOTAL_PAGE_BUTTONS + 1)

        return range(start, end + 1)


class ActivityModel:
    LOGS_PER_PAGE = 100

    def __init__(self, session_factory: SessionFactory):
        self.session_factory = session_factory

    def add_log(self, username: str, text: str) -> None:
        with self.session_factory.begin() as session:
            session.add(UserActivityRecord(
                occurred_at_ms=int(time.time() * 1000),
                actor_username=username,
                message=text))

    def get_logs(self, page: int = 1) -> list[tuple[int, str, str]]:
        statement = (
            select(UserActivityRecord.occurred_at_ms,
                   UserActivityRecord.actor_username,
                   UserActivityRecord.message)
            .order_by(UserActivityRecord.occurred_at_ms.desc(),
                      UserActivityRecord.id.desc())
            .limit(self.LOGS_PER_PAGE)
            .offset((page - 1) * self.LOGS_PER_PAGE))
        with self.session_factory() as session:
            rows = session.execute(statement).all()
        return [
            (occurred_at_ms // 1000, username, message)
            for occurred_at_ms, username, message in rows
        ]

    def get_page_count(self) -> int:
        with self.session_factory() as session:
            rows_count = session.scalar(
                select(func.count()).select_from(UserActivityRecord))
        return (rows_count + self.LOGS_PER_PAGE - 1) // self.LOGS_PER_PAGE


class ActionLogsModel:
    def __init__(self, session_factory: SessionFactory):
        self.session_factory = session_factory

    def load_and_prune(self, expected_targets: Iterable[tuple[str, str]]
                       ) -> dict[str, list[dict]]:
        expected_targets = set(expected_targets)
        logs = {}
        with self.session_factory.begin() as session:
            records = session.scalars(select(LatestActionLogRecord)).all()
            for record in records:
                target = (record.target_type, record.target_id)
                if target not in expected_targets:
                    session.delete(record)
                else:
                    logs[record.target_id] = record.entries
        return logs

    def save(self, target_type: str, target_id: str,
             entries: list[dict]) -> None:
        record = LatestActionLogRecord(
            target_type=target_type,
            target_id=target_id,
            completed_at_ms=int(time.time() * 1000),
            entries=entries)
        with self.session_factory.begin() as session:
            session.merge(record)


class ErrorEventsModel:
    """Errors logged by the master, pods and updaters, shown in the UI."""
    EVENTS_PER_PAGE = 50

    def __init__(self, session_factory: SessionFactory,
                 max_events: int = 1000):
        self.session_factory = session_factory
        self.max_events = max_events

    def add(self, source: str, level: str, logger: str, message: str,
            details: str | None = None,
            occurred_at_ms: int | None = None) -> int:
        with self.session_factory.begin() as session:
            record = ErrorEventRecord(
                occurred_at_ms=occurred_at_ms or int(time.time() * 1000),
                source=source,
                level=level,
                logger=logger,
                message=message,
                details=details,
                acknowledged=False)
            session.add(record)
            session.flush()
            # Keep only the newest events.
            session.execute(delete(ErrorEventRecord).where(
                ErrorEventRecord.id <= record.id - self.max_events))
            return record.id

    def unread_count(self) -> int:
        with self.session_factory() as session:
            return session.scalar(
                select(func.count()).select_from(ErrorEventRecord).where(
                    ErrorEventRecord.acknowledged.is_(False)))

    def get_events(self, page: int = 1) -> list[dict[str, Any]]:
        statement = (
            select(ErrorEventRecord)
            .order_by(ErrorEventRecord.id.desc())
            .limit(self.EVENTS_PER_PAGE)
            .offset((page - 1) * self.EVENTS_PER_PAGE))
        with self.session_factory() as session:
            return [{
                'id': record.id,
                'ts': record.occurred_at_ms // 1000,
                'source': record.source,
                'level': record.level,
                'logger': record.logger,
                'message': record.message,
                'details': record.details,
                'acknowledged': record.acknowledged
            } for record in session.scalars(statement)]

    def latest_id(self) -> int:
        with self.session_factory() as session:
            return session.scalar(select(func.max(ErrorEventRecord.id))) or 0

    def get_page_count(self) -> int:
        with self.session_factory() as session:
            rows_count = session.scalar(
                select(func.count()).select_from(ErrorEventRecord))
        return max(1, (rows_count + self.EVENTS_PER_PAGE - 1)
                   // self.EVENTS_PER_PAGE)

    def acknowledge(self, up_to_id: int) -> int:
        """Mark events with ``id <= up_to_id`` as read; return how many.

        The bound keeps events that arrived after the page was rendered
        unread."""
        with self.session_factory.begin() as session:
            result = session.execute(
                update(ErrorEventRecord)
                .where(ErrorEventRecord.id <= up_to_id,
                       ErrorEventRecord.acknowledged.is_(False))
                .values(acknowledged=True))
            return result.rowcount
