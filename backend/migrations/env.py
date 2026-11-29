from alembic import context
from sqlalchemy import create_engine

from app.config import get_settings
from app.database.models import Base

url = context.config.get_main_option("sqlalchemy.url") or get_settings().database_url
with create_engine(url).connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
