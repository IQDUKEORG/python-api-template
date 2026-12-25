"""用户业务的服务入口：一切用户业务操作在这里组链执行，对外只交 ``ChainResult``。

边界纪律（AGENTS 红线 1/2）：控制器禁止绕开本包直呼仓储；失败以
``is_success`` / ``error_message`` 表达，绝不向传输层外抛异常；查询/删除
未命中不是错误：成功返回、``data=None``，由映射层转 404（框架 1.8）。
"""

from __future__ import annotations

from typing import Optional

from chain_executor import ChainContext, ChainExecutor, ChainResult, CustomValidationException

from ..models import User
from ..repo import UserRepository
from .base import finish_chain

# 服务键用类型本身，对齐 .NET 版 IServiceProvider 按类型取服务的语义
_REPO_KEY = UserRepository


def register_user(repo: UserRepository, username: str, age: int) -> ChainResult[User]:
    """注册用户：年龄校验 → 重名检查 → 落库。

    传输层传入裸参数，领域模型在本边界内构造；任何失败都收敛为失败结果，
    控制器永远只面对 ``ChainResult``，不面对异常。
    """
    def ensure_username_available(ctx: ChainContext[User]) -> None:
        # 抛 CustomValidationException 让 message 原样进入结果（框架 5.3 口径）
        if ctx.get_service(_REPO_KEY).exists_username(ctx.data.username):
            raise CustomValidationException(f"username 已存在：{ctx.data.username}")

    return finish_chain(
        ChainExecutor[User]()
        .with_service(_REPO_KEY, repo)
        .init_data(User(id=0, username=username, age=age))
        .validate(lambda u: u.age >= 18, "age 年龄必须≥18")
        .process(ensure_username_available)
        # 真实事务边界在 repo.save() 内部；use_transaction 只负责把异常转成链路失败
        .use_transaction(lambda ctx: ctx.get_service(_REPO_KEY).save(ctx.data))
    )


def find_user(repo: UserRepository, user_id: int) -> ChainResult[Optional[User]]:
    """按 id 查询用户。未命中不是错误：成功返回、``data=None``，映射层再转 404
    （框架 1.8：失败/缺失数据如实为 null，禁止凭空造错误）。"""
    return finish_chain(
        ChainExecutor[User]()
        .with_service(_REPO_KEY, repo)
        .process(lambda ctx: setattr(ctx, "data", ctx.get_service(_REPO_KEY).find(user_id)))
    )


def delete_user(repo: UserRepository, user_id: int) -> ChainResult[Optional[User]]:
    """删除用户。未命中不是错误：成功返回、``data=None``，映射层转 404（同
    find_user 的口径）；删除动作在事务步骤内执行，异常收敛为链路失败。"""
    return finish_chain(
        ChainExecutor[User]()
        .with_service(_REPO_KEY, repo)
        .process(lambda ctx: setattr(ctx, "data", ctx.get_service(_REPO_KEY).find(user_id)))
        # 未命中时无可删：如实跳过，链路仍成功（data=None → 映射层 404）
        .use_transaction(
            lambda ctx: ctx.get_service(_REPO_KEY).delete(user_id) if ctx.data is not None else None
        )
    )
