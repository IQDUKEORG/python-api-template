"""用户仓储：数据存取 + 真实事务边界所在。

SQLite（标准库 ``sqlite3``，零第三方依赖）。真实事务边界在这里：
``with self._conn`` 成功提交、异常回滚——框架的 use_transaction 只负责
把异常转成链路失败，不提供回滚（框架规范 1.7），两条以上写入的原子性
正是在这一层兑现的。

单连接 + 锁是模板取舍：FastAPI 同步路由跑在线程池里，锁保证串行访问；
生产高并发/多副本场景应替换为连接池或每请求会话。``db_path`` 显式传入，
测试用临时目录隔离，不与运行数据混用。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from typing import Optional

from .models import User

# username UNIQUE 是业务重名检查之后的最后一道防线：chains 层给友好提示，
# 数据库层保证并发/绕过边界写入时也不产生脏数据
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS users ("
    " id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, age INTEGER NOT NULL)"
)


class UserRepository:
    def __init__(self, db_path: str = os.path.join("data", "app.db")) -> None:
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        # 连接由实例持有、跨线程复用，串行化由 _lock 保证
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        with self._conn:
            # 模板从简：无迁移框架，建表语句幂等
            self._conn.execute(_SCHEMA)

    def save(self, user: User) -> User:
        with self._lock:
            with self._conn:  # 事务边界：异常自动回滚，成功自动提交
                cursor = self._conn.execute(
                    "INSERT INTO users(username, age) VALUES(?, ?)",
                    (user.username, user.age),
                )
                user.id = cursor.lastrowid
        return user

    def find(self, user_id: int) -> Optional[User]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, age FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        # 每次查询构造新对象：仓储外交出的实例与库内状态天然解耦
        return User(*row) if row else None

    def exists_username(self, username: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM users WHERE username = ? LIMIT 1", (username,)
            ).fetchone()
        return row is not None

    def __len__(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
