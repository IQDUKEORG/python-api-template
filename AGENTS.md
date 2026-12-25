# python-api-template AI 编码规范（强制）

适用范围：本仓库（`python-api-template/`）的一切 AI 辅助改动。
优先级：本文件 > 本仓库 README > 通用编码习惯。条款与需求冲突时，停下来向维护者确认，禁止绕过实现。

本文件是 chain-executor 四语言框架 AGENTS.md 的**姊妹篇，不是逐字副本**：四个语言
仓库是同一制品的移植，故逐字共用一份规范；本仓库是**使用**框架的业务服务模板
（不同制品），执行器内部语义（步骤时序 / 短路 / 钩子契约）在此没有指涉对象，
已由 `../python/` 仓库的测试钉住。本文件钉的是模板自身的架构契约——
**chain_executor 是业务代码的唯一边界**。本文件继承的是框架规范的文化——
executable spec、诚实文档、注释只写 WHY。
禁止把本文件"修复"成框架规范的副本（对齐 `../web/AGENTS.md` 的姊妹篇先例）。

语义基准：`chain_executor` (Python) 1.x，源码在 `../python/`，本地安装方式见 README。

---

## 1. 边界红线（架构契约，违反即 bug）

以下语义已被测试钉住。要改语义：先改测试、说明理由、经维护者确认，否则禁止。

1. **业务入口只经链边界**：控制器 handler 禁止直呼仓储实例或业务函数，一切业务
   操作经 `app/service/` 包的入口函数组链执行，以 `ChainResult` 交还传输层。
   钉住：`BoundaryGuardTest.test_route_handlers_stay_on_chain_boundary`。
2. **业务异常不进传输层**：框架已把步骤异常收敛进结果对象，控制器禁止
   try/except 包裹业务调用——再包一层即边界破坏，也违反框架规范 2.5（为不可能
   发生的场景写防御代码）。
   钉住：`BoundaryGuardTest.test_route_handlers_stay_on_chain_boundary`。
3. **失败映射单向透传**：`!is_success` → 400 + `error_message` 原文；禁止翻译、
   改写、拼接错误口径（框架 5.3 对齐）。钉住：responses 与路由行为用例。
4. **查询缺失如实 None**：读操作未命中 → 成功结果 `data=None`，由控制器内的
   映射纯函数转译 404；禁止把「未找到」记为链路错误（框架 1.8 对齐）。
   钉住：`find_user` 行为用例。
5. **useTransaction 非真事务**：真实事务边界写在仓储 `save()` / action 内部；
   文档与注释不得宣称框架提供自动回滚（框架 1.7 对齐）。
   钉住：事务异常行为用例。
6. **一请求一链一实例**：执行器一次性、非线程安全，入口函数每次调用新建链，
   禁止模块级共享执行器实例（框架红线 6 对齐）。
   钉住：`BoundaryGuardTest.test_chains_build_executor_per_call`。
6. **一请求一链一实例**：执行器一次性、非线程安全，入口函数每次调用新建链，
   禁止模块级共享执行器实例（框架红线 6 对齐）。
   钉住：`BoundaryGuardTest.test_chains_build_executor_per_call`。
7. **业务核心零传输依赖**：`app/service/` 包 / `models.py` / `tracing.py` /
   `logging_config.py` / `repo/` 包只依赖标准库 + `chain_executor`（`repo/`
   作为持久层额外允许 sqlalchemy 与数据库驱动，可选 extras、懒加载）；
   fastapi / pydantic / uvicorn / httpx / httpx2 只准出现在 `main.py`、
   `controller/` 与 `tests/`。
   钉住：`BoundaryGuardTest.test_business_core_imports_no_transport_stack`
   与 `test_sql_stays_in_repository`。
8. **持久层只住在仓储包**：数据库驱动、ORM（sqlalchemy）、SQL 语句只准出现在
   `app/repo/` 包内；chains / models / responses / logging_config / tracing /
   main / controller 不得触碰——换数据库或换 ORM 时只动仓储包，边界与映射
   不动。领域模型（`models.User`）禁止改为 ORM 模型，仓储包内声明的 ORM 模型
   （如 `UserRow`）与之互转。
   钉住：`BoundaryGuardTest.test_sql_stays_in_repository`。
9. **每请求必有 trace id，只关联不分支**：入口中间件从 `X-Trace-Id` 取 id
   （如实透传、截断到 64 字符，缺省生成）并注入响应头；业务链路日志经
   logging 过滤器自动携带同一 id。trace id 禁止参与业务行为分支。
   钉住：`TraceCorrelationTest`。

## 2. 分层职责

- `main.py` 装配层：app 工厂、追踪中间件、include_router；装配应用级
  `Database`（连接配置全进程只在此读一次 env），lifespan 承担生命周期两端——
  启动 `db.init()` 引导 schema、关停 `db.close()`。不含业务规则、不含 SQL；
  导入零副作用（建表/连库不发生在 import）。
- `controller/` 控制器包：路由壳 + 传输 DTO + `ChainResult` → (状态码, 响应体)
  的映射纯函数（可在无 HTTP 环境下单测）。不含业务规则、不含 SQL、
  不 try/except 业务调用。
- `service/` 业务边界包：唯一的业务入口；构造领域模型、编排步骤、注册服务，
  链路结果日志经 `base.finish_chain` 统一落盘（口径见 5.3）。
  新实体在 `<entity>.py` 声明链入口并回 `__init__.py` 导出。
- `logging_config.py` 日志装配：控制台 + 滚动文件，级别由 `APP_LOG_LEVEL` 控制。
- `tracing.py` 追踪上下文：ContextVar 保存每请求 trace id，logging 过滤器注入
  日志字段；业务步骤需外呼透传时可读 `current_trace_id()`，但不做业务分支。
- `repo/` 仓储包：数据存取 + 真实事务边界所在（显式 commit / rollback）。
  应用级 `Database`（`base.py`）：一个进程一个 Engine，全部仓储共享——仓储经
  `BaseRepository(db)` 认句柄，不持有连接配置。通用基类 `BaseRepository`
  （`base.py`）承接事务边界与按主键 CRUD，新实体在 `<entity>.py` 声明 ORM
  模型与子类即得（漏声明 `_row_cls` 在类定义时显式报错），公共出口经
  `__init__.py` re-export；ORM 模型是仓储私有细节、与领域模型互转；驱动可选
  extras + 懒加载。每操作短会话；schema 由 lifespan 启动经 `db.init()` 引导，
  构造零副作用（引擎惰性、目录/建表推迟到 init），无迁移框架（生产接
  Alembic 替换 `Database.init()`）。
- 状态码口径：200/201 业务成功（查询/创建）；400 业务链失败（`error_message`
  原文）；404 查询未命中（业务如实 `None` 后在此转译）；422 请求不合法
  （FastAPI DTO 解析失败，请求未进业务边界）。

本模板分层即上表——ChainExecutor 承载业务层纪律（编排顺序、短路、失败契约
由框架统一执行并由守卫钉住），**不要再往上叠加层**：单实现的接口/包装违反
框架 2.4（无实质作用 API），DTO/VO/Entity 三层模型在本规模是纯仪式。真实的
演进触发点见 README「分层与演进」，触发前维持现状。

## 3. 文档诚实条款

1. README 必须保留「注意事项 / 限制」章节，至少如实声明：useTransaction 非真
   事务、执行器非线程安全（一请求一链）、仓储取舍（连接池短会话、无迁移框架）、
   MySQL / PostgreSQL 的真实连通未本地实测（只验证显式报错路径）、
   chain-executor 的实际安装状态以 `../python/` 仓库为准。
2. 禁止营销话术（框架 3.2 对齐）：每条能力声明必须有本仓库可运行测试背书。

## 4. 测试条款

1. 测试是 executable spec：第 1 节每条红线都要有对应断言测试或源码守卫测试；
   新增边界约束先写测试。
2. 提交前实际运行并通过：
   `PYTHONPATH=. python -m unittest discover -s tests -v`
   （TestClient 依赖 httpx2，装法见 pyproject 的 `test` extra 与 README。）
3. 测试名描述行为，禁止编号命名；禁止演示冒充测试（框架 4.2 / 4.3 对齐）。
4. 本地无法验证时（缺依赖、缺环境），提交说明必须显式声明。

## 5. 代码风格

1. 注释只写 WHY：隐藏约束、反直觉语义、边界纪律的依据；禁止 WHAT 式逐行注释。
2. 错误信息口径透传：业务失败的 message 原文进入 HTTP 响应，不加前缀、不改写。
3. 链路结果日志口径：成功 INFO、失败 WARNING（error_message 原文入日志）；
   每步明细仅 DEBUG。
4. 新业务操作按三步落地：`service/<entity>.py` 入口函数（组链）→
   `controller/<entity>.py` 映射与路由（工厂由 `main.py` 装配），
   并按第 1 节补对应测试。

## 6. 与框架仓库的关系

1. 本仓库不复制框架源码，只经包管理引用 `chain_executor`；禁止 vendor 进本仓库。
2. 执行器语义以 `../python/` 仓库为准；其 API 变更时本模板跟随适配，
   不在此复刻语义测试。
3. 本文件独立演化；框架规范（顶层 AGENTS.md）的修改不自动适用于本仓库，
   反之亦然。

## 7. 提交前 checklist

- [ ] `PYTHONPATH=. python -m unittest discover -s tests -v` 全绿
- [ ] 业务核心未新增第三方依赖（第 1 节第 7 条守卫通过）
- [ ] README 限制章节仍准确；新限制已写入
- [ ] 路由未绕过链边界（守卫通过）；新操作三步齐全且有测试
- [ ] 构建产物未入库，`git status` 干净
