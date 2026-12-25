"""服务包：业务边界——一切业务操作经本包入口函数组链执行（红线 1）。

公共出口在此 re-export；新实体新建 ``<entity>.py`` 声明链入口函数，
回到本文件导出。跨实体的执行与日志基建在 ``base.py``。
"""

from .user import delete_user, find_user, register_user

__all__ = ["delete_user", "find_user", "register_user"]
