"""仓储包：持久层细节（ORM / 驱动 / SQL）只允许出现在本包（红线 8）。

公共出口在此 re-export——边界层 ``from app.repo import UserRepository`` 的
写法不因包化而改变，chains / main / tests 零改动。
新实体：新建 ``<entity>.py`` 声明 ORM 模型（继承 ``ModelBase``）与
``BaseRepository`` 子类，并回到本文件导出。
"""

from .base import BaseRepository, Database, ModelBase
from .user import UserRepository

__all__ = ["BaseRepository", "Database", "ModelBase", "UserRepository"]
