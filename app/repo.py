"""用户仓储：数据存取 + 真实事务边界所在（SQLAlchemy ORM）。

ORM 是仓储的私有实现细节：领域模型 ``models.User``（纯 dataclass）不感知
SQLAlchemy，chains / responses 零改动；``UserRow``（声明式模型）只活在本
文件，进出仓储时与领域模型互转（红线 8：持久层细节不出仓储）。

三后端：SQLite（标准库驱动，默认）、MySQL（PyMySQL）、PostgreSQL（psycopg）。
驱动缺装时给出带安装指引的错误（框架规范 2.1 可选依赖 + 懒加载范式）；
占位符、自增 id 回填、utf8mb4/InnoDB 等方言差异由 SQLAlchemy 吸收——
换数据库只动这里。

真实事务边界显式写（commit / rollback）：框架的 use_transaction 只负责把
异常转成链路失败，不提供回滚（框架规范 1.7）。并发模型是 Engine 连接池 +
每操作短会话——Session 非线程安全，但自建自毁；共享的只有线程安全的 Engine。
"""

from __future__ import annotations

import importlib
import os
from contextlib import contextmanager
from typing import Iterator, Optional

from sqlalchemy import BigInteger, Integer, String, URL, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from .models import User

_DEFAULT_PORTS = {"mysql": 3306, "postgresql": 5432}
_DIALECTS = {"mysql": "mysql+pymysql", "postgresql": "postgresql+psycopg"}
# 驱动缺装自己报，比 SQLAlchemy 的方言加载错误（Can't load plugin）可读
_DRIVER_HINTS = {"mysql": ("pymysql", "pip install '.[mysql]'"), "postgresql": ("psycopg", 'pip install ".[postgresql]"')}


def _require_driver(module: str, hint: str) -> None:
    try:
        importlib.import_module(module)
    except ImportError as ex:
        raise RuntimeError(f"需要数据库驱动：{hint}") from ex


class _Base(DeclarativeBase):
    pass


class UserRow(_Base):
    """users 表的声明式模型：仓储私有的持久化形状，与领域模型分离。"""

    __tablename__ = "users"
    # 中文入 username，MySQL 必须 utf8mb4（utf8 存不全）；InnoDB 才有事务与唯一约束
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(
        # sqlite 的行 id 别名要求 INTEGER PRIMARY KEY，variant 收敛方言差异
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
    )
    # username UNIQUE 是业务重名检查之后的最后一道防线：并发/绕过边界写入也不产生脏数据
    username: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    age: Mapped[int] = mapped_column(Integer, nullable=False)


def _to_domain(row: UserRow) -> User:
    return User(id=row.id, username=row.username, age=row.age)


class UserRepository:
    def __init__(
        self,
        backend: str = "sqlite",
        db_path: str = os.path.join("data", "app.db"),
        host: str = "127.0.0.1",
        port: int = 0,
        user: str = "",
        password: str = "",
        database: str = "",
    ) -> None:
        if backend not in ("sqlite",) + tuple(_DIALECTS):
            raise ValueError(f"未知数据库后端：{backend}（可选 sqlite / mysql / postgresql）")
        if backend != "sqlite" and not database:
            # 配置在系统边界显式失败，比连接后半个库里建表更早、更可读
            raise ValueError(f"backend={backend} 需要显式传入 database")

        if backend == "sqlite":
            os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
            url = URL.create("sqlite", database=db_path)
            kwargs = {"connect_args": {"check_same_thread": False}}  # 引擎池跨线程复用连接
        else:
            _require_driver(*_DRIVER_HINTS[backend])
            url = URL.create(
                _DIALECTS[backend],
                username=user,
                password=password,
                host=host,
                port=port or _DEFAULT_PORTS[backend],
                database=database,
                query={"charset": "utf8mb4"} if backend == "mysql" else {},
            )
            kwargs = {}

        self._engine = create_engine(url, **kwargs)
        # 模板从简：建表幂等，无迁移框架；生产接 Alembic
        _Base.metadata.create_all(self._engine)

    @contextmanager
    def _transaction(self) -> Iterator[Session]:
        """真实事务边界的唯一实现：写操作统一经此，成功提交、异常回滚再上抛
        （交给 use_transaction 转成链路失败）。

        显式 commit / rollback 而非依赖 ``with Session`` 的隐式语义，是三后端
        可移植契约，也是本仓储对框架 1.7 的正面回答。expire_on_commit=False：
        提交不使实例过期，close 后仍可读回自增 id，省一次刷新 SELECT。
        """
        session = Session(self._engine, expire_on_commit=False)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def save(self, user: User) -> User:
        with self._transaction() as session:
            row = UserRow(username=user.username, age=user.age)
            session.add(row)
        # 提交后自增 id 已回填；expire_on_commit=False 使 close 后仍可读
        user.id = row.id
        return user

    def delete(self, user_id: int) -> None:
        with self._transaction() as session:
            row = session.get(UserRow, user_id)
            if row is not None:
                session.delete(row)

    def find(self, user_id: int) -> Optional[User]:
        with Session(self._engine) as session:
            row = session.get(UserRow, user_id)
        # 每次查询构造新领域对象：仓储外交出的实例与持久化状态天然解耦
        return _to_domain(row) if row else None

    def exists_username(self, username: str) -> bool:
        stmt = select(UserRow.id).where(UserRow.username == username).limit(1)
        with Session(self._engine) as session:
            return session.scalar(stmt) is not None

    def __len__(self) -> int:
        stmt = select(func.count()).select_from(UserRow)
        with Session(self._engine) as session:
            return session.scalar(stmt) or 0

    def close(self) -> None:
        self._engine.dispose()
