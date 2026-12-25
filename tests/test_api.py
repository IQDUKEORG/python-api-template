"""边界行为测试：链边界、结果映射、HTTP 路由、持久化与日志。

配套的源码守卫（结构纪律）在 test_boundary_guards.py。
"""

from __future__ import annotations

import os
import tempfile
import unittest
import uuid
from dataclasses import dataclass

from fastapi.testclient import TestClient
from sqlalchemy import Integer, String
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from app.controller.user import creation_result, deletion_result, query_result
from app.logging_config import LOG_PATH
from app.main import create_app
from app.repo import BaseRepository, Database, ModelBase, UserRepository
from app.service import delete_user, find_user, register_user
from app.tracing import TRACE_HEADER
from app.models import User


class _ExplodingRepo:
    """save 必炸的仓储替身：验证 use_transaction 把异常收敛为失败结果。"""

    def exists_username(self, username: str) -> bool:
        return False

    def find(self, user_id: int):
        return None

    def save(self, user):
        raise RuntimeError("数据库连接失败")


class _RepoTestCase(unittest.TestCase):
    """每个测试独享临时数据库，互不污染、与运行数据隔离。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)  # LIFO：最后才跑
        self.db_path = os.path.join(tmp.name, "test.db")
        # 一个 Database 句柄供全部仓储共享；init 显式引导 schema（单测不经 lifespan）
        self.db = Database(backend="sqlite", db_path=self.db_path)
        self.repo = UserRepository(self.db)
        self.db.init()
        # 连接必须先关再删目录：Windows 上文件被占用时 TemporaryDirectory 删不掉
        self.addCleanup(self.db.close)


class ChainBoundaryTest(_RepoTestCase):
    """service/ 是唯一业务入口：成败都以 ChainResult 表达，不外抛异常。"""

    def test_register_user_success_saves_and_assigns_id(self):
        result = register_user(self.repo, "张三", 20)

        self.assertTrue(result.is_success, result.error_message)
        self.assertEqual(1, result.data.id)
        self.assertEqual("张三", result.data.username)
        self.assertEqual(1, len(self.repo))
        self.assertIn("UseTransaction", "\n".join(result.logs))

    def test_underage_registration_fails_and_short_circuits(self):
        result = register_user(self.repo, "李四", 17)

        self.assertFalse(result.is_success)
        self.assertEqual("age 年龄必须≥18", result.error_message)
        self.assertIsNone(result.data)
        self.assertEqual(0, len(self.repo))  # 失败即短路：重名检查与落库都没跑
        self.assertNotIn("UseTransaction", "\n".join(result.logs))

    def test_duplicate_username_interrupts_with_verbatim_message(self):
        register_user(self.repo, "张三", 20)

        result = register_user(self.repo, "张三", 20)

        self.assertFalse(result.is_success)
        # CustomValidationException 的 message 原样进入结果（框架 5.3 口径）
        self.assertEqual("username 已存在：张三", result.error_message)
        self.assertEqual(1, len(self.repo))  # 首个用户不受影响

    def test_transaction_failure_converts_to_rollback_message(self):
        result = register_user(_ExplodingRepo(), "张三", 20)

        self.assertFalse(result.is_success)
        self.assertEqual("事务回滚：数据库连接失败", result.error_message)
        self.assertIsNone(result.data)

    def test_find_missing_user_is_success_with_none_data(self):
        # 未命中不是链路错误：如实返回 data=None（框架 1.8），映射层再转 404
        result = find_user(self.repo, 42)

        self.assertTrue(result.is_success, result.error_message)
        self.assertIsNone(result.data)

    def test_find_existing_user_returns_user(self):
        register_user(self.repo, "张三", 20)

        result = find_user(self.repo, 1)

        self.assertTrue(result.is_success, result.error_message)
        self.assertEqual(1, result.data.id)
        self.assertEqual("张三", result.data.username)

    def test_delete_existing_user_removes_from_repository(self):
        register_user(self.repo, "张三", 20)

        result = delete_user(self.repo, 1)

        self.assertTrue(result.is_success, result.error_message)
        self.assertEqual(1, result.data.id)
        self.assertEqual(0, len(self.repo))
        self.assertIsNone(find_user(self.repo, 1).data)

    def test_delete_missing_user_is_success_with_none_data(self):
        # 与查询同口径：未命中不是链路错误（框架 1.8），映射层再转 404
        result = delete_user(self.repo, 42)

        self.assertTrue(result.is_success, result.error_message)
        self.assertIsNone(result.data)

    def test_database_persists_across_repository_instances(self):
        result = register_user(self.repo, "张三", 20)
        self.assertTrue(result.is_success, result.error_message)
        user_id = result.data.id
        self.db.close()

        # 新开一个 Database 句柄（模拟进程重启）：数据在库里，不在句柄里
        reopened_db = Database(backend="sqlite", db_path=self.db_path)
        self.addCleanup(reopened_db.close)
        reopened_db.init()
        reopened = UserRepository(reopened_db)

        self.assertEqual(1, len(reopened))
        found = find_user(reopened, user_id)
        self.assertTrue(found.is_success, found.error_message)
        self.assertEqual("张三", found.data.username)

    def test_database_unique_constraint_rejects_duplicate_save(self):
        # UNIQUE 是重名检查之后的最后一道防线：并发/绕过边界写入也不产生脏数据
        # SQLAlchemy 把三后端的唯一冲突统一收敛为 IntegrityError
        self.repo.save(User(id=0, username="张三", age=20))

        with self.assertRaises(IntegrityError):
            self.repo.save(User(id=0, username="张三", age=20))
        self.assertEqual(1, len(self.repo))

    def test_success_outcome_is_logged_at_info(self):
        with self.assertLogs("app.service", level="INFO") as captured:
            result = register_user(self.repo, "张三", 20)

        self.assertTrue(result.is_success, result.error_message)
        self.assertTrue(any("链路结束" in message and "success=True" in message for message in captured.output))

    def test_failure_outcome_is_logged_at_warning_with_verbatim_error(self):
        with self.assertLogs("app.service", level="WARNING") as captured:
            register_user(self.repo, "李四", 17)

        self.assertTrue(
            any("链路失败" in message and "age 年龄必须≥18" in message for message in captured.output)
        )


class ResponseMappingTest(_RepoTestCase):
    """ChainResult → (状态码, 响应体) 的映射口径。"""

    def test_creation_result_maps_success_to_201(self):
        result = register_user(self.repo, "张三", 20)

        status, body = creation_result(result)

        self.assertEqual(201, status)
        self.assertEqual({"id": 1, "username": "张三", "age": 20}, body)

    def test_creation_result_maps_failure_to_400_with_verbatim_message(self):
        register_user(self.repo, "张三", 20)

        status, body = creation_result(register_user(self.repo, "张三", 20))

        self.assertEqual(400, status)
        self.assertEqual({"error": "username 已存在：张三"}, body)

    def test_query_result_maps_missing_to_404(self):
        status, body = query_result(find_user(self.repo, 42), 42)

        self.assertEqual(404, status)
        self.assertEqual({"error": "用户不存在：42"}, body)

    def test_query_result_maps_business_failure_to_400(self):
        result = register_user(_ExplodingRepo(), "张三", 20)

        status, body = query_result(result, 7)

        self.assertEqual(400, status)
        self.assertEqual({"error": "事务回滚：数据库连接失败"}, body)

    def test_deletion_result_maps_success_to_200_with_deleted_user(self):
        created = register_user(self.repo, "张三", 20)
        self.assertTrue(created.is_success, created.error_message)

        status, body = deletion_result(delete_user(self.repo, 1), 1)

        self.assertEqual(200, status)
        self.assertEqual({"id": 1, "username": "张三", "age": 20}, body)

    def test_deletion_result_maps_missing_to_404(self):
        status, body = deletion_result(delete_user(self.repo, 42), 42)

        self.assertEqual(404, status)
        self.assertEqual({"error": "用户不存在：42"}, body)


class RouteApiTest(_RepoTestCase):
    """路由只做传输：解析 DTO → 调服务 → 映射结果；app 工厂绑定独立仓储。"""

    def setUp(self):
        super().setUp()
        # with 进入才触发 lifespan：启动建表、关停收尾——顺带把 lifespan 路径纳入测试
        client_cm = TestClient(create_app(self.db))
        self.addCleanup(client_cm.__exit__, None, None, None)
        self.client = client_cm.__enter__()

    def test_registration_api_flow(self):
        created = self.client.post("/users", json={"username": "张三", "age": 20})
        self.assertEqual(201, created.status_code, created.text)
        body = created.json()
        self.assertEqual("张三", body["username"])
        self.assertEqual(20, body["age"])

        fetched = self.client.get(f"/users/{body['id']}")
        self.assertEqual(200, fetched.status_code)
        self.assertEqual(body, fetched.json())

        duplicate = self.client.post("/users", json={"username": "张三", "age": 20})
        self.assertEqual(400, duplicate.status_code)
        self.assertEqual({"error": "username 已存在：张三"}, duplicate.json())

        underage = self.client.post("/users", json={"username": "李四", "age": 17})
        self.assertEqual(400, underage.status_code)
        self.assertEqual({"error": "age 年龄必须≥18"}, underage.json())

        missing = self.client.get("/users/99999")
        self.assertEqual(404, missing.status_code)
        self.assertEqual({"error": "用户不存在：99999"}, missing.json())

    def test_invalid_body_is_422_without_entering_business_chain(self):
        before = len(self.repo)

        response = self.client.post("/users", json={"age": 20})  # 缺 username，DTO 解析即拒

        self.assertEqual(422, response.status_code)
        self.assertEqual(before, len(self.repo))  # 请求没进业务边界，什么都没创建

    def test_deletion_api_flow(self):
        created = self.client.post("/users", json={"username": "王五", "age": 30})
        self.assertEqual(201, created.status_code, created.text)
        user_id = created.json()["id"]

        removed = self.client.delete(f"/users/{user_id}")
        self.assertEqual(200, removed.status_code)
        self.assertEqual(created.json(), removed.json())  # 响应即被删用户的审计记录

        self.assertEqual(404, self.client.get(f"/users/{user_id}").status_code)
        self.assertEqual(404, self.client.delete(f"/users/{user_id}").status_code)


class BackendSelectionTest(unittest.TestCase):
    """后端选择在系统边界显式失败，禁止静默回退到 SQLite（框架 1.10 精神）。"""

    def test_unknown_backend_fails_explicitly(self):
        with self.assertRaises(ValueError):
            Database(backend="oracle")

    def test_network_backends_require_database_name(self):
        with self.assertRaises(ValueError):
            Database(backend="mysql")
        with self.assertRaises(ValueError):
            Database(backend="postgresql")


# ---- 通用仓储基类的 executable spec：现场定义第二个实体，继承即得全套 CRUD ----


@dataclass
class Note:
    id: int
    body: str


class NoteRow(ModelBase):
    __tablename__ = "notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    body: Mapped[str] = mapped_column(String(255), nullable=False)


class NoteRepository(BaseRepository[NoteRow, Note]):
    _row_cls = NoteRow

    def _to_row(self, note: Note) -> NoteRow:
        return NoteRow(body=note.body)

    def _to_domain(self, row: NoteRow) -> Note:
        return Note(id=row.id, body=row.body)


class GenericRepositoryTest(unittest.TestCase):
    """新实体只需继承：BaseRepository 的通用契约由一个非 User 实体验证。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)  # LIFO：最后才跑
        self.db_path = os.path.join(tmp.name, "test.db")
        self.db = Database(backend="sqlite", db_path=self.db_path)
        self.repo = NoteRepository(self.db)
        self.db.init()
        # 连接必须先关再删目录：Windows 上文件被占用时 TemporaryDirectory 删不掉
        self.addCleanup(self.db.close)

    def test_new_entity_inherits_full_crud(self):
        note = self.repo.save(Note(id=0, body="第一条"))

        self.assertEqual(1, note.id)  # 自增 id 回填
        self.assertEqual(1, len(self.repo))
        found = self.repo.find(note.id)
        self.assertEqual("第一条", found.body)

    def test_generic_delete_and_missing_are_honest(self):
        self.repo.save(Note(id=0, body="待删"))
        self.repo.delete(1)

        self.assertEqual(0, len(self.repo))
        self.assertIsNone(self.repo.find(1))  # 未命中如实 None，不造假对象

    def test_missing_row_cls_declaration_fails_at_class_definition(self):
        with self.assertRaises(TypeError):

            class BrokenRepository(BaseRepository[NoteRow, Note]):
                pass  # 漏声明 _row_cls：类定义时显式报错，不拖到运行期


class TraceCorrelationTest(_RepoTestCase):
    """红线 9：每请求必有 trace id，响应头回传，业务日志自动携带同一 id。"""

    def setUp(self):
        super().setUp()
        client_cm = TestClient(create_app(self.db))
        self.addCleanup(client_cm.__exit__, None, None, None)
        self.client = client_cm.__enter__()

    def test_every_response_carries_trace_id(self):
        incoming = "test-trace-" + uuid.uuid4().hex[:8]

        # 客户端带了 id：如实透传
        echoed = self.client.post(
            "/users", json={"username": "张三", "age": 20}, headers={TRACE_HEADER: incoming}
        )
        self.assertEqual(201, echoed.status_code)
        self.assertEqual(incoming, echoed.headers[TRACE_HEADER])

        # 没带 id：生成非空
        generated = self.client.get("/users/1")
        self.assertTrue(generated.headers.get(TRACE_HEADER))

    def test_trace_id_correlates_business_logs(self):
        trace_id = "test-trace-" + uuid.uuid4().hex[:8]
        register_user(self.repo, "张三", 20)  # 先占位，制造重名失败

        response = self.client.post(
            "/users", json={"username": "张三", "age": 20}, headers={TRACE_HEADER: trace_id}
        )
        self.assertEqual(400, response.status_code)

        with open(LOG_PATH, encoding="utf-8") as log_file:
            lines = [line for line in log_file if trace_id in line]
        self.assertTrue(lines, "该 trace id 没有出现在日志文件里")
        self.assertTrue(
            any("链路失败" in line and "username 已存在：张三" in line for line in lines),
            f"trace id 没有关联到失败链路日志：{lines}",
        )


if __name__ == "__main__":
    unittest.main()
