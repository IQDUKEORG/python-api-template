"""用户仓储：数据存取 + 真实事务边界所在。

三后端：SQLite（标准库，默认）、MySQL（PyMySQL）、PostgreSQL（psycopg）。
驱动按需懒加载——不装驱动也能跑 SQLite，与框架规范 2.1 的可选依赖 + 懒加载
桥接范式一致（对齐 chain_executor 的 ``_annotations``）。占位符、DDL、自增 id
的取回差异全部收在本文件：换数据库只动这里（红线 8），边界与映射不动。

真实事务边界在这里（显式 commit / rollback）：三个驱动的连接上下文管理器
语义有微妙差异，显式写是可移植契约。框架的 use_transaction 只负责把异常
转成链路失败，不提供回滚（框架规范 1.7），多语句原子性正是在这一层兑现。

单连接 + 锁是模板取舍：FastAPI 同步路由跑在线程池里，锁保证串行访问；
生产高并发/多副本应替换为连接池或每请求会话（MySQL 空闲断连等也只能
在那一层解决）。``backend``/``db_path`` 显式传入，测试用临时库隔离。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from typing import Optional

from .models import User

# username UNIQUE 是业务重名检查之后的最后一道防线：chains 层给友好提示，
# 数据库层保证并发/绕过边界写入时也不产生脏数据。中文入 username，
# MySQL 必须 utf8mb4（utf8 存不全），InnoDB 才有事务与约束
_DDL = {
    "sqlite": (
        "CREATE TABLE IF NOT EXISTS users ("
        " id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, age INTEGER NOT NULL)"
    ),
    "mysql": (
        "CREATE TABLE IF NOT EXISTS users ("
        " id BIGINT AUTO_INCREMENT PRIMARY KEY, username VARCHAR(255) NOT NULL UNIQUE,"
        " age INT NOT NULL) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    ),
    "postgresql": (
        "CREATE TABLE IF NOT EXISTS users ("
        " id BIGSERIAL PRIMARY KEY, username VARCHAR(255) NOT NULL UNIQUE, age INT NOT NULL)"
    ),
}

# sqlite 用 ?，PyMySQL 与 psycopg 都用 %s
_PH = {"sqlite": "?", "mysql": "%s", "postgresql": "%s"}
_DEFAULT_PORT = {"sqlite": 0, "mysql": 3306, "postgresql": 5432}


def _connect_sqlite(db_path: str):
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    # 连接由实例持有、跨线程复用，串行化由 _lock 保证
    return sqlite3.connect(db_path, check_same_thread=False)


def _connect_mysql(host: str, port: int, user: str, password: str, database: str):
    try:
        import pymysql
    except ImportError as ex:
        raise RuntimeError("backend=mysql 需要 PyMySQL 驱动：pip install '.[mysql]'") from ex
    return pymysql.connect(
        host=host, port=port, user=user, password=password, database=database, charset="utf8mb4"
    )


def _connect_postgresql(host: str, port: int, user: str, password: str, database: str):
    try:
        import psycopg
    except ImportError as ex:
        raise RuntimeError('backend=postgresql 需要 psycopg 驱动：pip install ".[postgresql]"') from ex
    return psycopg.connect(host=host, port=port, user=user, password=password, dbname=database)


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
        if backend not in _DDL:
            raise ValueError(f"未知数据库后端：{backend}（可选 sqlite / mysql / postgresql）")
        if backend != "sqlite" and not database:
            # 配置在系统边界显式失败，比连接后半个库里建表更早、更可读
            raise ValueError(f"backend={backend} 需要显式传入 database")

        self._backend = backend
        self._lock = threading.Lock()
        port = port or _DEFAULT_PORT[backend]
        if backend == "sqlite":
            self._conn = _connect_sqlite(db_path)
        elif backend == "mysql":
            self._conn = _connect_mysql(host, port, user, password, database)
        else:
            self._conn = _connect_postgresql(host, port, user, password, database)

        self._ph = _PH[backend]
        self._q_find = f"SELECT id, username, age FROM users WHERE id = {self._ph}"
        self._q_exists = f"SELECT 1 FROM users WHERE username = {self._ph} LIMIT 1"
        self._q_insert = f"INSERT INTO users(username, age) VALUES ({self._ph}, {self._ph})"
        self._q_delete = f"DELETE FROM users WHERE id = {self._ph}"

        cursor = self._conn.cursor()
        cursor.execute(_DDL[backend])
        # pymysql 的 DDL 隐式提交；sqlite/psycopg 需要显式提交，统一提交无副作用
        self._conn.commit()

    def save(self, user: User) -> User:
        with self._lock:
            try:
                cursor = self._conn.cursor()
                if self._backend == "postgresql":
                    # psycopg3 不再可靠提供 lastrowid，标准做法是 RETURNING
                    cursor.execute(self._q_insert + " RETURNING id", (user.username, user.age))
                    user.id = cursor.fetchone()[0]
                else:
                    cursor.execute(self._q_insert, (user.username, user.age))
                    # sqlite3 与 PyMySQL 的 cursor 都提供 lastrowid
                    user.id = cursor.lastrowid
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise  # 交给 use_transaction 转成链路失败
        return user

    def delete(self, user_id: int) -> None:
        with self._lock:
            try:
                cursor = self._conn.cursor()
                cursor.execute(self._q_delete, (user_id,))
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise  # 交给 use_transaction 转成链路失败

    def find(self, user_id: int) -> Optional[User]:
        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute(self._q_find, (user_id,))
            row = cursor.fetchone()
        # 每次查询构造新对象：仓储外交出的实例与库内状态天然解耦
        return User(*row) if row else None

    def exists_username(self, username: str) -> bool:
        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute(self._q_exists, (username,))
            return cursor.fetchone() is not None

    def __len__(self) -> int:
        with self._lock:
            cursor = self._conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM users")
            return cursor.fetchone()[0]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
