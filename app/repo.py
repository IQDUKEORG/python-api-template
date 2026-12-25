"""用户仓储：数据存取 + 真实事务边界所在。

演示实现为内存 dict。真实部署时把这个类替换为数据库实现，
事务边界写在 ``save()`` 内部（``session.begin()`` / ``@transaction.atomic``
等）——框架的 use_transaction 只负责把异常转成链路失败，不提供回滚
（框架规范 1.7，不得在文档或注释中宣称自动回滚）。
"""

from __future__ import annotations

import threading
from typing import Dict, Optional

from .models import User


class UserRepository:
    def __init__(self) -> None:
        # FastAPI 的同步路由跑在线程池里，并发请求真实存在，锁是必要守护而非防御代码
        self._lock = threading.Lock()
        self._users: Dict[int, User] = {}
        self._next_id = 1

    def save(self, user: User) -> User:
        with self._lock:
            user.id = self._next_id
            self._next_id += 1
            self._users[user.id] = user
        return user

    def find(self, user_id: int) -> Optional[User]:
        with self._lock:
            return self._users.get(user_id)

    def exists_username(self, username: str) -> bool:
        with self._lock:
            return any(u.username == username for u in self._users.values())

    def __len__(self) -> int:
        with self._lock:
            return len(self._users)
