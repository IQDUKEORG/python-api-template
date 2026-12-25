"""传输层装配：请求 DTO 解析 → 业务边界（chains）→ 结果映射（responses）。

本模块只做传输职责。禁止直呼仓储实例、禁止 try/except 包裹业务调用——
框架已把业务异常收敛进 ``ChainResult``，再包一层即边界破坏
（本仓库 AGENTS.md 边界红线 1/2，由 tests 的源码守卫钉住）。
业务约束（如年龄下限、重名）不写在这里，那是 DTO 之后链内 validate / process 的事。
"""

from __future__ import annotations

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.chains import find_user, register_user
from app.repo import UserRepository
from app.responses import creation_result, query_result

app = FastAPI(title="chain-executor python api template")

# 演示用单例仓储；真实部署替换为容器 / 依赖注入，事务边界在其 save() 内部
REPO = UserRepository()


class UserCreateRequest(BaseModel):
    """传输层 DTO：只描述请求长什么样，不承载业务约束。"""

    username: str
    age: int


@app.post("/users")
def create_user(req: UserCreateRequest):
    status, body = creation_result(register_user(REPO, req.username, req.age))
    return JSONResponse(status_code=status, content=body)


@app.get("/users/{user_id}")
def get_user(user_id: int):
    status, body = query_result(find_user(REPO, user_id), user_id)
    return JSONResponse(status_code=status, content=body)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
