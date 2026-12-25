"""用户资源的控制器：路由壳 + DTO + 结果映射，不含业务规则、不含 SQL。

路由禁止直呼仓储实例、禁止 try/except 包裹业务调用——框架已把业务异常
收敛进 ``ChainResult``（本仓库 AGENTS.md 边界红线 1/2，源码守卫钉住）。
业务约束（如年龄下限、重名）不写在这里，那是链内 validate / process 的事。
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.repo import UserRepository
from app.service.user import delete_user, find_user, register_user


class UserCreateRequest(BaseModel):
    """传输层 DTO：只描述请求长什么样，不承载业务约束。"""

    username: str
    age: int


# ---- 结果映射：ChainResult → (状态码, 响应体) 的纯函数，无 HTTP 环境可单测 ----
# 口径：200/201 业务成功；400 业务链失败（error_message 原文，禁止改写）；
# 404 查询/删除未命中（业务如实 data=None 后在此转译）；422 是 FastAPI 对
# DTO 的解析错误，请求未进业务边界，本文件管不到它。


def _user_payload(user) -> Dict[str, Any]:
    return {"id": user.id, "username": user.username, "age": user.age}


def creation_result(result) -> Tuple[int, Dict[str, Any]]:
    if result.is_success:
        return 201, _user_payload(result.data)
    return 400, {"error": result.error_message}


def query_result(result, user_id: int) -> Tuple[int, Dict[str, Any]]:
    if result.data is not None:
        return 200, _user_payload(result.data)
    if result.is_success:
        return 404, {"error": f"用户不存在：{user_id}"}
    return 400, {"error": result.error_message}


def deletion_result(result, user_id: int) -> Tuple[int, Dict[str, Any]]:
    if result.data is not None:
        # 返回被删用户：响应即审计记录；不为 DELETE 引入 204 无响应体的特判路径
        return 200, _user_payload(result.data)
    if result.is_success:
        return 404, {"error": f"用户不存在：{user_id}"}
    return 400, {"error": result.error_message}


def build_user_controller(repo: UserRepository) -> APIRouter:
    """工厂：绑定仓储构造路由。repo 由 main.create_app 注入，路由壳只经
    service 入口触碰业务。"""

    router = APIRouter()

    @router.post("/users")
    def create_user(req: UserCreateRequest):
        status, body = creation_result(register_user(repo, req.username, req.age))
        return JSONResponse(status_code=status, content=body)

    @router.get("/users/{user_id}")
    def get_user(user_id: int):
        status, body = query_result(find_user(repo, user_id), user_id)
        return JSONResponse(status_code=status, content=body)

    @router.delete("/users/{user_id}")
    def remove_user(user_id: int):
        status, body = deletion_result(delete_user(repo, user_id), user_id)
        return JSONResponse(status_code=status, content=body)

    return router
