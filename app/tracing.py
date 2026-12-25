"""请求追踪上下文：每个请求一个 trace id，经 logging 字段贯穿全部业务日志。

- 入口（main.py 中间件）从 ``X-Trace-Id`` 头取 id，没有就生成；
- id 存在 ContextVar 里——同步路由跑在线程池里，ContextVar 随任务上下文
  正确传播，业务代码不需要层层传参；
- logging 过滤器把它注入每条 LogRecord，格式串的 ``%(trace_id)s`` 自动携带；
- 响应头回传同一 id，客户端报障时拿 id 就能检索该请求的全部链路日志。

trace id 只做关联（日志 / 响应头 / 外呼透传），禁止业务逻辑依赖它做行为分支。
生产接入 OpenTelemetry 时，本模块退化为 traceparent 的解析适配层。
"""

from __future__ import annotations

import logging
import uuid
from contextvars import ContextVar

TRACE_HEADER = "X-Trace-Id"

_TRACE_ID: ContextVar[str] = ContextVar("trace_id", default="")


def current_trace_id() -> str:
    return _TRACE_ID.get()


def begin_trace(incoming: str = "") -> str:
    """开启一段追踪：客户端带了 id 就如实透传，缺省生成 32 位十六进制。

    入站值截断到 64 字符——头部是外部输入，日志是落盘文件，不能放任任意
    长度的内容写进去。
    """
    trace_id = incoming.strip()[:64] or uuid.uuid4().hex
    _TRACE_ID.set(trace_id)
    return trace_id


class TraceIdFilter(logging.Filter):
    """把当前 trace id 注入每条 LogRecord（无请求上下文时显示 ``-``）。

    挂在 handler 上而非 logger 上：logger 级过滤器只在产生记录的那个
    logger 上生效，而记录都从 ``app.chains`` 等子 logger 发出。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = current_trace_id() or "-"
        return True
