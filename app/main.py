"""传输层装配：app 工厂 + 中间件 + 生命周期。路由壳在 ``controller/``，
业务边界在 ``service/``；应用级数据库句柄 ``Database`` 也在这里装配一次，
全部仓储共享（新增实体的仓储经 ``XRepository(DB)`` 复用连接，不再重复装配）。

本模块与 controller/ 只做传输职责：禁止直呼仓储实例、禁止 try/except 包裹
业务调用、禁止触碰 SQL——框架已把业务异常收敛进 ``ChainResult``（本仓库
AGENTS.md 边界红线 1/2/8，由 tests 的源码守卫钉住）。
``create_app(repo)`` 是 app 工厂：仓储显式传入，测试用独立数据库隔离；
模块级 ``app`` 绑定默认仓储，供 ``uvicorn app.main:app`` 使用。
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.controller.user import build_user_controller
from app.logging_config import configure_logging
from app.repo import Database, UserRepository
from app.tracing import TRACE_HEADER, begin_trace

configure_logging()


def create_app(db: Database) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.init()   # 启动期 schema 引导：一次建全所有实体表；生产接 Alembic 的替换点
        yield
        db.close()  # 关停收尾，不留悬挂连接

    web = FastAPI(title="chain-executor python api template", lifespan=lifespan)

    @web.middleware("http")
    async def trace_middleware(request, call_next):
        # 每请求一个 trace id：客户端带了就如实透传，没带就生成；响应头回传同一 id，
        # 业务链路日志经 logging 过滤器自动携带（见 app/tracing.py）
        trace_id = begin_trace(request.headers.get(TRACE_HEADER, ""))
        response = await call_next(request)
        response.headers[TRACE_HEADER] = trace_id
        return response

    # 新实体在这里追加一行：web.include_router(build_order_controller(OrderRepository(db)))
    web.include_router(build_user_controller(UserRepository(db)))
    return web


# 连接配置全进程只在 Database 装配一次；新实体的仓储经 XRepository(DB) 复用同一句柄
DB = Database(
    backend=os.environ.get("APP_DB_BACKEND", "sqlite"),
    db_path=os.environ.get("APP_DB_PATH", os.path.join("data", "app.db")),
    host=os.environ.get("APP_DB_HOST", "127.0.0.1"),
    port=int(os.environ.get("APP_DB_PORT", "0")),
    user=os.environ.get("APP_DB_USER", ""),
    password=os.environ.get("APP_DB_PASSWORD", ""),
    database=os.environ.get("APP_DB_NAME", ""),
)
app = create_app(DB)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
