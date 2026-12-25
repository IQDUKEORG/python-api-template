"""业务模型：边界内唯一的数据模型层。

传输层的请求 DTO（pydantic）住在 controller/——那是传输关心的事；
一旦进入 service/，领域里只有这个 dataclass。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class User:
    id: int
    username: str
    age: int
