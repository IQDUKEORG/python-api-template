"""用户实体仓储：UserRow（仓储私有 ORM 模型）+ UserRepository。

新实体照这个文件的样子建 ``<entity>.py``：ORM 模型 + Repository 子类 +
两个转换函数；实体特有查询写在子类里。
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Integer, String, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..models import User
from .base import BaseRepository, ModelBase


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
