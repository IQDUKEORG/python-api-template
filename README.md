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
app/repo.py        仓储：数据存取，真实事务边界写在 save() 内部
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
├── main.py        传输层（唯一允许 import fastapi / pydantic / uvicorn 的模块）
├── chains.py      业务边界（只依赖标准库 + chain_executor）
├── models.py      领域模型
├── repo.py        仓储（内存 dict，仅演示）
└── responses.py   ChainResult → HTTP 映射（纯函数，无 Web 框架依赖）
tests/
├── test_api.py             行为用例：链边界、映射、HTTP 路由
└── test_boundary_guards.py 源码守卫：钉住 AGENTS.md 的边界红线
```

## 安装

工作区内使用（`chain-executor` 以 `../python/` 仓库的实际发布状态为准，本地安装最可靠）：

```bash
pip install -e ../python -e ".[test]"
```

若 chain-executor 已发布到 PyPI，也可先 `pip install chain-executor` 再
`pip install -e ".[test]"`。Python 3.9+。

## 运行

```bash
uvicorn app.main:app --reload
# 或
python -m app.main
```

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

15 个用例：行为用例（链边界 / 映射 / 路由）+ 源码守卫（边界红线）。

## 状态码口径

| 状态码 | 含义 | 决定者 |
|--------|------|--------|
| 200 / 201 | 业务成功（查询 / 创建） | `responses.py` |
| 400 | 业务链失败，`error_message` 原文透传，禁止改写 | `responses.py`（消息由链产生） |
| 404 | 查询未命中——业务如实返回 `data=None`，映射层才转译成「不存在」 | `responses.py` |
| 422 | 请求不合法（DTO 解析失败），请求未进业务边界 | FastAPI |

## 注意事项 / 限制（如实）

- **useTransaction 不是真事务**。框架只负责把异常转成链路失败；真实事务边界必须写在
  `repo.save()` / action 内部（`session.begin()` / `@transaction.atomic` 等）。
  本模板的内存仓储没有回滚语义。
- **执行器非线程安全，一请求一链**。每个请求经 `chains.py` 入口新建执行器实例，
  用完即弃；禁止模块级共享执行器（有源码守卫）。仓储内部的锁只守护演示实现的
  并发字典访问，不改变执行器的这一限制。
- **内存仓储仅演示**。重启即失，无持久化；真实部署替换为数据库实现并自带事务边界。
- **`chain-executor` 的安装以 `../python/` 仓库为准**。本模板依赖它但未锁定具体版本。
- **本模板未发布 PyPI**，仅作为工作区内的参考实现 / 起步模板。

## 与框架规范的关系

本仓库的 [AGENTS.md](AGENTS.md) 是 chain-executor 四语言框架规范的**姊妹篇**
（先例见 `../web/AGENTS.md`）：执行器内部语义由 `../python/` 仓库的测试钉住，
本仓库钉的是「chain_executor 是业务代码唯一边界」的架构契约——每条边界红线
均有源码守卫或行为测试背书。
