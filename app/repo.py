"""用户仓储：数据存取 + 真实事务边界所在（SQLAlchemy ORM）。

ORM 是仓储的私有实现细节：领域模型 ``models.User``（纯 dataclass）不感知
SQLAlchemy，chains / responses 零改动；``UserRow``（声明式模型）只活在本
文件，进出仓储时与领域模型互转（红线 8：持久层细节不出仓储）。

通用基类 ``BaseRepository`` 承接连接装配、真实事务边界与按主键 CRUD；
新增实体 = 继承 ``ModelBase`` 声明 ORM 模型 + 继承 ``BaseRepository`` 实现
``_to_row`` / ``_to_domain`` 两个转换函数，实体特有查询写在子类。

三后端：SQLite（标准库驱动，默认）、MySQL（PyMySQL）、PostgreSQL（psycopg）。
驱动缺装时给出带安装指引的错误（框架规范 2.1 可选依赖 + 懒加载范式）；
方言差异由 SQLAlchemy 吸收——换数据库只动这里。

真实事务边界显式写（commit / rollback）：框架的 use_transaction 只负责把
异常转成链路失败，不提供回滚（框架规范 1.7）。并发模型是 Engine 连接池 +
每操作短会话——Session 非线程安全，但自建自毁；共享的只有线程安全的 Engine。
"""

from __future__ import annotations

import importlib
import os
from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import ClassVar, Generic, Iterator, Optional, TypeVar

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


class ModelBase(DeclarativeBase):
    """所有 ORM 模型的共同基类：共享一份 metadata，create_all 一次建全部表。"""


class UserRow(ModelBase):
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
        ModelBase.metadata.create_all(self._engine)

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

    def close(self) -> None:
        self._engine.dispose()

    @abstractmethod
    def _to_row(self, domain: DomainT) -> RowT:
        """领域模型 → ORM 行（不含自增主键）。"""

    @abstractmethod
    def _to_domain(self, row: RowT) -> DomainT:
        """ORM 行 → 领域模型（每次新对象，与持久化状态解耦）。"""


class UserRepository(BaseRepository[UserRow, User]):
    _row_cls = UserRow

    def _to_row(self, user: User) -> UserRow:
        return UserRow(username=user.username, age=user.age)

    def _to_domain(self, row: UserRow) -> User:
        return User(id=row.id, username=row.username, age=row.age)

    def exists_username(self, username: str) -> bool:
        # 实体特有查询写在子类：基类只承接与具体字段无关的通用读写
        stmt = select(UserRow.username).where(UserRow.username == username).limit(1)
        with Session(self._engine) as session:
            return session.scalar(stmt) is not None
