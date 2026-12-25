# python-api-template

`chain_executor`（Python 版）作为**业务代码唯一边界**的 FastAPI 服务模板。

路由只做传输（解析 DTO → 调边界 → 映射结果）；业务规则全部住在 `ChainExecutor`
调用链里；业务异常被框架收敛进 `ChainResult`——HTTP 层永远只面对结果对象，
不面对异常，也不 try/except 业务调用。

## 分层

```text
POST /users {"username": "张三", "age": 20}
        │
        ▼
app/main.py        传输层：DTO 解析。禁止业务规则、禁止直呼仓储、禁止 try/except 业务调用
        │  register_user(REPO, username, age)
        ▼
app/chains.py      业务边界：唯一的业务入口。构造领域模型，组链执行
        │  ChainExecutor: validate → process → use_transaction
        ▼
app/repo.py        仓储：SQLite（标准库），真实事务边界写在 save() 内部的 with conn
        │
        ▼  ChainResult（is_success / error_message / data / logs）
app/responses.py   结果映射：ChainResult → (状态码, 响应体) 的纯函数
        │
        ▼
201 {"id": 1, "username": "张三", "age": 20}
```

## 目录结构

```text
app/
├── main.py           传输层（唯一允许 import fastapi / pydantic / uvicorn 的模块；app 工厂）
├── chains.py         业务边界（只依赖标准库 + chain_executor；链路结果日志在此统一落盘）
├── models.py         领域模型
├── repo/             仓储包（持久层细节只允许出现在这里，红线 8）
│   ├── __init__.py   公共出口：re-export，边界层 from app.repo import ... 的写法不变
│   ├── base.py       通用基建：ModelBase / BaseRepository（连接装配、事务边界、按主键 CRUD）
│   └── user.py       用户实体：UserRow + UserRepository（新实体照此建 <entity>.py）
├── logging_config.py 日志装配（控制台 + 滚动文件，级别由 APP_LOG_LEVEL 控制）
├── tracing.py        追踪上下文（每请求 trace id，贯穿业务链路日志与响应头）
└── responses.py      ChainResult → HTTP 映射（纯函数，无 Web 框架依赖）
tests/
├── test_api.py             行为用例：链边界、映射、路由、持久化、日志口径
└── test_boundary_guards.py 源码守卫：钉住 AGENTS.md 的边界红线
```

## 安装

工作区内使用（`chain-executor` 以 `../python/` 仓库的实际发布状态为准，本地安装最可靠）：

```bash
pip install -e ../python -e ".[test]"
# 需要 MySQL 或 PostgreSQL 时（驱动可选，不装也能跑默认 SQLite）：
pip install ".[mysql]"          # PyMySQL
pip install ".[postgresql]"     # psycopg[binary]
```

若 chain-executor 已发布到 PyPI，也可先 `pip install chain-executor` 再
`pip install -e ".[test]"`。Python 3.9+。

## 运行

```bash
uvicorn app.main:app --reload
# 或
python -m app.main

APP_LOG_LEVEL=DEBUG uvicorn app.main:app --reload   # DEBUG 可看每步链路明细
```

## 分层与演进

模板的分层即上方结构图——不需要、也不应该再加层：ChainExecutor 本身就是
强约束的业务层（Service），编排顺序、失败即短路、事务语义由框架统一执行，
边界纪律由源码守卫钉住；经典分层里靠 code review 维持的 Service 纪律，
在这里是 executable spec。给 chains 再包一层接口/实现、或拆 DTO/VO/Entity
三层模型，都是零新保证的仪式（框架规范 2.4：禁止无实质作用的 API）。

真正需要演进的触发点：

| 触发条件 | 动作 |
|----------|------|
| 业务域增多，chains.py 拥挤 | 拆 `chains/` 包按域分文件，入口函数模式不变；守卫扫描清单同步加文件 |
| 新增表 / 实体 | 在 `repo/<entity>.py` 声明 ORM 模型（继承 `ModelBase`）与 `BaseRepository` 子类（`_to_row` / `_to_domain` 两个转换），回到 `repo/__init__.py` 导出；实体特有查询写在子类（参考 `exists_username`）。连接、事务、按主键 CRUD 全部白拿 |
| 整个仓储换实现（换存储介质） | 才引入 `typing.Protocol` 抽象；测试的 `_ExplodingRepo` 已证明 duck-type 接缝可用 |
| 出现非 HTTP 调用方（定时任务 / CLI / 队列消费者） | 直接调 `chains.py` 入口函数拿 `ChainResult`，复用全部边界纪律；映射按需独立于 HTTP 写 |
| 单笔业务要写多个仓储 | 真实事务边界显式上移到 chains 层：开事务后把连接/会话经 `with_service` 注入各仓储操作（框架的 useTransaction 仍不是真事务） |

## 数据库配置

默认 SQLite（零依赖，落 `data/app.db`）。MySQL / PostgreSQL 经可选驱动支持，
驱动在 `repo.py` 内懒加载——不装驱动也能跑 SQLite（框架规范 2.1 的可选依赖 +
懒加载桥接范式）。装配时经环境变量选择（`main.py` 读取）：

| 环境变量 | 说明 | 默认 |
|----------|------|------|
| `APP_DB_BACKEND` | sqlite / mysql / postgresql | sqlite |
| `APP_DB_PATH` | SQLite 文件路径 | data/app.db |
| `APP_DB_HOST` / `APP_DB_PORT` | 网络后端地址 | 127.0.0.1 / 驱动默认端口 |
| `APP_DB_USER` / `APP_DB_PASSWORD` | 认证 | 空 |
| `APP_DB_NAME` | 库名（网络后端必填，缺省显式报错） | 空 |

```bash
APP_DB_BACKEND=mysql APP_DB_NAME=chain_demo APP_DB_USER=root APP_DB_PASSWORD=secret uvicorn app.main:app
```

三后端共用同一份 `UserRepository`（SQLAlchemy ORM）：占位符、DDL、自增 id
回填、utf8mb4/InnoDB 等方言差异由 SQLAlchemy 方言层吸收，`chains.py` /
`responses.py` / `models.py` 零改动——红线 8「换数据库只动 repo.py」的兑现。
ORM 模型 `UserRow` 只住在仓储内，与领域模型 `User`（纯 dataclass）互转，
业务代码不感知 SQLAlchemy。真实事务边界（显式 commit / rollback）三后端
语义一致；`username UNIQUE`（MySQL 侧 InnoDB + utf8mb4 经 table_args 指定）
兜底重名。并发模型为 Engine 连接池 + 每操作短会话。

试一下：

```bash
curl -X POST http://127.0.0.1:8000/users -H "Content-Type: application/json" -d "{\"username\": \"张三\", \"age\": 20}"
# 201 {"id": 1, "username": "张三", "age": 20}

curl http://127.0.0.1:8000/users/1
# 200 {"id": 1, "username": "张三", "age": 20}
```

## 测试

```bash
PYTHONPATH=. python -m unittest discover -s tests -v
```

32 个用例：行为用例（链边界 / 映射 / 路由 / 持久化 / 日志口径 / 追踪关联 / 后端选择 / 通用仓储）+ 源码守卫（边界红线）。

## 日志

`logging_config.py` 在装配时配置一次：控制台 + `logs/app.log` 滚动文件（1MB × 5）。
链路结果在 `chains.py` 边界统一落盘，路由层不重复打：

| 级别 | 内容 |
|------|------|
| INFO | 链路结束：成功、耗时 |
| WARNING | 链路失败：耗时 + `error_message` 原文 |
| DEBUG | 每步链路明细（框架的全链路日志），`APP_LOG_LEVEL=DEBUG` 开启 |

uvicorn 的访问日志只进控制台；文件留档的是业务侧记录。`logs/` 与 `data/`
（SQLite 数据文件）均不入库。

### 链路追踪

每请求自动携带 trace id（`app/tracing.py`，纯标准库）：入口中间件从
`X-Trace-Id` 头取 id——客户端带了就如实透传（截断到 64 字符），没带就生成
32 位十六进制；响应头原样回传，业务链路日志经 logging 过滤器自动携带同一 id。
客户端报障时，拿响应头里的 id 就能检索出该请求的全部链路日志：

```text
2026-12-25 16:45:57,489 [INFO] [3f9c2a7e4b1d4e6f8a2c5d7e9b0f1a3c] app.chains: 链路结束 success=True elapsed=6ms
2026-12-25 16:45:57,495 [WARNING] [5d1e8f2a9c3b4d5e6f7a8b9c0d1e2f3a] app.chains: 链路失败 elapsed=0ms error=username 已存在：张三
```

trace id 存在 ContextVar 里，随任务上下文传播到线程池里的同步路由——业务代码
零改动即可被关联；步骤内如需向下游外呼透传，可读 `current_trace_id()`，但
trace id 只做关联，禁止参与业务分支（红线 9）。生产接 OpenTelemetry 时，
`tracing.py` 退化为 traceparent 解析适配层。

## 状态码口径

| 状态码 | 含义 | 决定者 |
|--------|------|--------|
| 200 / 201 | 业务成功（查询 / 创建 / 删除） | `responses.py` |
| 400 | 业务链失败，`error_message` 原文透传，禁止改写 | `responses.py`（消息由链产生） |
| 404 | 查询未命中——业务如实返回 `data=None`，映射层才转译成「不存在」 | `responses.py` |
| 422 | 请求不合法（DTO 解析失败），请求未进业务边界 | FastAPI |

## 注意事项 / 限制（如实）

- **useTransaction 不是真事务**。框架只负责把异常转成链路失败；真实事务边界写在
  `repo.save()` 内部的 `with conn:`（异常回滚、成功提交）。模板当前是单条 INSERT，
  事务的原子性价值在多语句写入场景兑现——那正是必须在仓储层写、框架给不了的东西。
- **执行器非线程安全，一请求一链**。每个请求经 `chains.py` 入口新建执行器实例，
  用完即弃；禁止模块级共享执行器（有源码守卫）。仓储的锁只守护共享连接的串行
  访问，不改变执行器的这一限制。
- **SQLite 是全量实测的后端**：29 个用例中的持久化、约束回滚、事务短路均在
  SQLite 上验证。**MySQL / PostgreSQL 的真实连通未本地实测**（本机无服务端/无
  凭据）——已验证的是后端选择与参数校验的显式报错、驱动可安装性（PyMySQL /
  psycopg）；事务语义按 SQLAlchemy 方言文档实现。接入生产前请对目标服务端先
  跑一遍注册/查询冒烟。
- **仓储取舍**：Engine 连接池 + 每操作短会话；建表用 `create_all` 幂等初始化、
  无迁移框架（生产接 Alembic）；未定制断连重试策略。换数据库 / 换 ORM 只动
  `repo.py`（守卫钉住持久层细节不出仓储）。
- **`chain-executor` 的安装以 `../python/` 仓库为准**。本模板依赖它但未锁定具体版本。
- **本模板未发布 PyPI**，仅作为工作区内的参考实现 / 起步模板。

## 与框架规范的关系

本仓库的 [AGENTS.md](AGENTS.md) 是 chain-executor 四语言框架规范的**姊妹篇**
（先例见 `../web/AGENTS.md`）：执行器内部语义由 `../python/` 仓库的测试钉住，
本仓库钉的是「chain_executor 是业务代码唯一边界」的架构契约——每条边界红线
均有源码守卫或行为测试背书。
