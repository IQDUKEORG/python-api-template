"""边界守卫：源码级断言，钉住「chain_executor 是业务代码唯一边界」。

行为测试（test_api.py）验证运行时语义；本文件验证结构纪律——控制器不许
触碰仓储与业务异常、业务核心不许混入传输栈、执行器不许模块级共享、持久层
不许出仓储包。写进 AGENTS.md 的红线必须有对应守卫，否则只是口号。

各守卫的许可区互为镜像：
- 传输栈（fastapi/pydantic/...）的家：main.py 与 controller/
- 持久层（驱动/ORM/SQL）的家：repo/
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path
from typing import Iterator, Union

_APP_DIR = Path(__file__).resolve().parent.parent / "app"

_ROUTE_DECORATORS = {"get", "post", "put", "delete", "patch"}
_TRANSPORT_MODULES = {"fastapi", "pydantic", "uvicorn", "starlette", "httpx", "httpx2"}
_PERSISTENCE_MODULES = {"sqlite3", "sqlalchemy"}

_FunctionDef = Union[ast.FunctionDef, ast.AsyncFunctionDef]


def _controller_sources():
    return sorted((_APP_DIR / "controller").glob("*.py"))


def _service_sources():
    return sorted((_APP_DIR / "service").glob("*.py"))


def _iter_sources(*, allow_transport: bool, allow_persistence: bool):
    """按相对路径枚举 app 源码，跳过本守卫的许可区。"""
    for path in sorted(_APP_DIR.rglob("*.py")):
        rel = path.relative_to(_APP_DIR).as_posix()
        if not allow_transport and (rel == "main.py" or rel.startswith("controller/")):
            continue
        if not allow_persistence and rel.startswith("repo/"):
            continue
        yield rel, path.read_text(encoding="utf-8")


def _imports(source: str) -> set:
    modules = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module.split(".")[0])
    return modules


def _route_functions(tree: ast.AST) -> Iterator[_FunctionDef]:
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            name = getattr(target, "attr", None) or getattr(target, "id", "")
            if name in _ROUTE_DECORATORS:
                yield node
                break


class BoundaryGuardTest(unittest.TestCase):

    def test_route_handlers_stay_on_chain_boundary(self):
        paths = list(_controller_sources())
        self.assertGreaterEqual(len(paths), 1, "控制器目录缺失，守卫失去检查对象")
        for path in paths:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for fn in _route_functions(tree):
                for node in ast.walk(fn):
                    # 红线 1：禁止 repo.xxx 直呼仓储，业务只能经 service 入口
                    is_repo_access = (
                        isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Name)
                        and node.value.id == "repo"
                    )
                    self.assertFalse(
                        is_repo_access,
                        f"{path.name}::{fn.name} 直接访问仓储实例，绕过了链边界（红线 1）",
                    )
                    # 红线 2：框架已隔离业务异常，路由再 try/except 即边界破坏
                    self.assertNotIsInstance(
                        node,
                        ast.Try,
                        f"{path.name}::{fn.name} 用 try/except 包裹了业务调用（红线 2）",
                    )

    def test_business_core_imports_no_transport_stack(self):
        for rel, source in _iter_sources(allow_transport=False, allow_persistence=True):
            leaked = _imports(source) & _TRANSPORT_MODULES
            self.assertFalse(
                leaked,
                f"{rel} 混入了传输层依赖：{sorted(leaked)}（红线 7：传输栈只准在 main.py 与 controller/）",
            )

    def test_chains_build_executor_per_call(self):
        paths = list(_service_sources())
        self.assertGreaterEqual(len(paths), 1, "服务目录缺失，守卫失去检查对象")
        for path in paths:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:
                if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
                    continue
                value = node.value
                is_executor_instance = (
                    isinstance(value, ast.Call)
                    and getattr(value.func, "id", "") == "ChainExecutor"
                )
                self.assertFalse(
                    is_executor_instance,
                    f"{path.name} 出现模块级执行器实例——执行器一次性、非线程安全（红线 6），必须每次调用新建",
                )

    def test_sql_stays_in_repository(self):
        for rel, source in _iter_sources(allow_transport=True, allow_persistence=False):
            leaked = _imports(source) & _PERSISTENCE_MODULES
            self.assertFalse(
                leaked,
                f"{rel} 触碰了数据库驱动 / ORM：{sorted(leaked)}（红线 8：持久层只住在 app/repo/）",
            )


if __name__ == "__main__":
    unittest.main()
