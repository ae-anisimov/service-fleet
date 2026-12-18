"""SQLAlchemy engine and session setup for the master process."""

import os

from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def create_database(database_url: str | None = None
                    ) -> tuple[Engine, sessionmaker[Session]]:
    """Engine and session factory for ``DATABASE_URL``, by default a
    SQLite file in ``MASTER_CACHE_PATH``."""
    if database_url is None:
        database_url = os.getenv('DATABASE_URL')

    if database_url:
        url = database_url
    else:
        cache_path = os.environ['MASTER_CACHE_PATH']
        os.makedirs(cache_path, exist_ok=True)
        url = URL.create(
            drivername='sqlite',
            database=os.path.join(cache_path, 'dashboard.sqlite'))

    engine = create_engine(url, pool_pre_ping=True)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)
