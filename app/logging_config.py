"""日志装配：控制台 + 滚动文件，供 ``main.py`` 在装配时调用一次。

uvicorn 自己会把访问日志打到控制台；这里的文件 handler 负责把业务侧
（链路结果、链路明细）留档，便于事后审计。级别用环境变量 ``APP_LOG_LEVEL``
覆盖（默认 INFO；调到 DEBUG 可看每步链路明细）。
"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

from .tracing import TraceIdFilter

_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")
LOG_PATH = os.path.join(_LOG_DIR, "app.log")  # 导出给测试做端到端断言
_FORMAT = "%(asctime)s [%(levelname)s] [%(trace_id)s] %(name)s: %(message)s"


def configure_logging() -> None:
    level_name = os.environ.get("APP_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    os.makedirs(_LOG_DIR, exist_ok=True)

    app_logger = logging.getLogger("app")
    if app_logger.handlers:
        # uvicorn --reload 会重复执行本模块，幂等避免 handler 叠加导致重复日志
        return

    formatter = logging.Formatter(_FORMAT)
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    file_handler = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(formatter)

    # trace id 字段来自过滤器：挂 handler 才能覆盖所有子 logger 的记录（见 tracing.py）
    trace_filter = TraceIdFilter()
    console.addFilter(trace_filter)
    file_handler.addFilter(trace_filter)

    app_logger.addHandler(console)
    app_logger.addHandler(file_handler)
    app_logger.setLevel(level)
