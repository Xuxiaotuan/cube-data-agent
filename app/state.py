from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Iterator

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


@contextmanager
def sqlite_checkpointer(path: str | Path = "data/checkpoints.sqlite") -> Iterator[SqliteSaver]:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with SqliteSaver.from_conn_string(str(db_path)) as saver:
        yield saver


@asynccontextmanager
async def async_sqlite_checkpointer(path: str | Path = "data/checkpoints.sqlite"):
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as saver:
        yield saver
