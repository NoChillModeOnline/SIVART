"""The one SQLAlchemy MetaData that every table registers on. Alembic compares against it."""

from sqlalchemy import MetaData

metadata = MetaData()
