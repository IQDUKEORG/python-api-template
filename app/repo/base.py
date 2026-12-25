"""通用仓储基建：连接装配、真实事务边界、按主键 CRUD。

新增实体不 here：本文件只放与具体表无关的部分；实体定义放 ``<entity>.py``
（参考 ``user.py``）。
"""

from __future__ import annotations

import importlib
import os
from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import ClassVar, Generic, Iterator, Optional, TypeVar

from sqlalchemy import URL, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

_DEFAULT_PORTS = {"mysql": 3306, "postgresql": 5432}
_DIALECTS = {"mysql": "mysql+pymysql", "postgresql": "postgresql+psycopg"}
# 驱动缺装自己报，比 SQLAlchemy 的方言加载错误（Can't load plugin）可读
_DRIVER_HINTS = {"mysql": ("pymysql", "pip install '.[mysql]'"), "postgresql": ("psycopg", 'pip install ".[postgresql]"')}


def _require_driver(module: str, hint: str) -> None:
    try:
        importlib.import_module(module)
    except ImportError as ex:
        raise RuntimeError(f"需要数据库驱动：{hint}") from ex


class ModelBase(DeclarativeBase):
    """所有 ORM 模型的共同基类：共享一份 metadata，create_all 一次建全部表。"""


class Database:
    """应用级数据库句柄：一个进程一个 Engine，全部仓储共享。

    连接配置（backend / 凭据）全进程只在这里装配一次；仓储经 ``BaseRepository(db)``
    认句柄，不再各自持有连接配置。构造零副作用（引擎惰性不连库）；``init()``
    由 lifespan 启动调用——sqlite 目录 + 幂等建表，一次建全 metadata 的所有表；
    ``close()`` 释放连接池。
    """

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

        self._backend = backend
        if backend == "sqlite":
            # 目录推迟到 init() 再建：构造保持零副作用
            self._sqlite_dir = os.path.dirname(db_path) or "."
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

        self.engine = create_engine(url, **kwargs)

    def init(self) -> None:
        """schema 引导：sqlite 目录 + 幂等建表（一次建全所有实体表）。
        由 lifespan 启动调用（单元测试显式调用）。"""
        if self._backend == "sqlite":
            os.makedirs(self._sqlite_dir, exist_ok=True)
        ModelBase.metadata.create_all(self.engine)

    def close(self) -> None:
        self.engine.dispose()


RowT = TypeVar("RowT", bound=ModelBase)
DomainT = TypeVar("DomainT")


class BaseRepository(ABC, Generic[RowT, DomainT]):
    """通用仓储基类：连接装配、真实事务边界、按主键 CRUD。

    子类只需三件事：声明 ``_row_cls``、实现 ``_to_row`` / ``_to_domain`` 两个
    转换函数；实体特有查询（如按用户名查重）写在子类。领域模型约定带自增
    ``id`` 属性（模板的表主键统一命名为 id），``save`` 据此回填。
    """

    _row_cls: ClassVar[type]

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        if not getattr(cls, "_row_cls", None):
            # 漏声明在类定义时显式失败，好过运行到 session.get(None) 才炸
            raise TypeError(f"{cls.__name__} 未声明 _row_cls")

    def __init__(self, db: Database) -> None:
        # 连接配置与引擎统一在 Database 持有；仓储只认句柄，
        # 新增实体不再重复装配连接（一进程一 Engine）
        self._db = db

    @property
    def _engine(self):
        return self._db.engine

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

    def save(self, domain: DomainT) -> DomainT:
        with self._transaction() as session:
            row = self._to_row(domain)
            session.add(row)
        # 提交后自增 id 已回填；expire_on_commit=False 使 close 后仍可读
        domain.id = row.id
        return domain

    def delete(self, entity_id: int) -> None:
        with self._transaction() as session:
            row = session.get(self._row_cls, entity_id)
            if row is not None:
                session.delete(row)

    def find(self, entity_id: int) -> Optional[DomainT]:
        with Session(self._engine) as session:
            row = session.get(self._row_cls, entity_id)
        # 每次查询构造新领域对象：仓储外交出的实例与持久化状态天然解耦
        return self._to_domain(row) if row else None

    def __len__(self) -> int:
        stmt = select(func.count()).select_from(self._row_cls)
        with Session(self._engine) as session:
            return session.scalar(stmt) or 0

    @abstractmethod
    def _to_row(self, domain: DomainT) -> RowT:
        """领域模型 → ORM 行（不含自增主键）。"""

    @abstractmethod
    def _to_domain(self, row: RowT) -> DomainT:
        """ORM 行 → 领域模型（每次新对象，与持久化状态解耦）。"""
