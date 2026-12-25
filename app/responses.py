"""边界映射：``ChainResult`` → (HTTP 状态码, 响应体)。

纯函数，不 import 任何 Web 框架——映射规则可以在没有 HTTP 的环境里单测。

状态码口径（本仓库 AGENTS.md 第 2 节）：
- 200 / 201  业务成功（查询 / 创建）
- 400        业务链失败，``error_message`` 原文透传，禁止改写（框架 5.3）
- 404        查询未命中：业务如实返回 ``data=None``，在这里才转译成「不存在」
- 422        请求不合法——FastAPI 对 DTO 的解析错误，请求根本没进业务边界，
             本模块管不到它
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from chain_executor import ChainResult

from .models import User


def _user_payload(user: User) -> Dict[str, Any]:
    return {"id": user.id, "username": user.username, "age": user.age}


def creation_result(result: ChainResult[User]) -> Tuple[int, Dict[str, Any]]:
    if result.is_success:
        return 201, _user_payload(result.data)
    return 400, {"error": result.error_message}


def query_result(result: ChainResult[Optional[User]], user_id: int) -> Tuple[int, Dict[str, Any]]:
    if result.data is not None:
        return 200, _user_payload(result.data)
    if result.is_success:
        return 404, {"error": f"用户不存在：{user_id}"}
    return 400, {"error": result.error_message}


def deletion_result(result: ChainResult[Optional[User]], user_id: int) -> Tuple[int, Dict[str, Any]]:
    if result.data is not None:
        # 返回被删用户：响应即审计记录；不为 DELETE 引入 204 无响应体的特判路径
        return 200, _user_payload(result.data)
    if result.is_success:
        return 404, {"error": f"用户不存在：{user_id}"}
    return 400, {"error": result.error_message}
