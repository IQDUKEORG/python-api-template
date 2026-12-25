"""传输层装配：app 工厂 + 中间件 + 生命周期。路由壳在 ``controller/``，
业务边界在 ``service/``。

本模块与 controller/ 只做传输职责：禁止直呼仓储实例、禁止 try/except 包裹
业务调用、禁止触碰 SQL——框架已把业务异常收敛进 ``ChainResult``（本仓库
AGENTS.md 边界红线 1/2/8，由 tests 的源码守卫钉住）。
``create_app(repo)`` 是 app 工厂：仓储显式传入，测试用独立数据库隔离；
模块级 ``app`` 绑定默认仓储，供 ``uvicorn app.main:app`` 使用。
"""

from __future__ import annotations

import atexit
import os
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.controller.user import build_user_controller
from app.logging_config import configure_logging
from app.repo import UserRepository
from app.tracing import TRACE_HEADER, begin_trace

configure_logging()


def create_app(repo: UserRepository) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        repo.close()  # uvicorn 关停时收尾，不留悬挂连接

    web = FastAPI(title="chain-executor python api template", lifespan=lifespan)

    @web.middleware("http")
    async def trace_middleware(request, call_next):
        # 每请求一个 trace id：客户端带了就如实透传，没带就生成；响应头回传同一 id，
        # 业务链路日志经 logging 过滤器自动携带（见 app/tracing.py）
        trace_id = begin_trace(request.headers.get(TRACE_HEADER, ""))
        response = await call_next(request)
        response.headers[TRACE_HEADER] = trace_id
        return response

    web.include_router(build_user_controller(repo))
    return web


REPO = UserRepository(
    backend=os.environ.get("APP_DB_BACKEND", "sqlite"),
    db_path=os.environ.get("APP_DB_PATH", os.path.join("data", "app.db")),
    host=os.environ.get("APP_DB_HOST", "127.0.0.1"),
    port=int(os.environ.get("APP_DB_PORT", "0")),
    user=os.environ.get("APP_DB_USER", ""),
    password=os.environ.get("APP_DB_PASSWORD", ""),
    database=os.environ.get("APP_DB_NAME", ""),
)
app = create_app(REPO)
# 模块被非 uvicorn 方式导入（脚本 / 测试 / REPL）时也能收尾；close 幂等，
# 与 lifespan 的关停收尾不冲突
atexit.register(REPO.close)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
