"""日志装配：控制台 + 滚动文件，供 ``main.py`` 在装配时调用一次。

uvicorn 自己会把访问日志打到控制台；这里的文件 handler 负责把业务侧
（链路结果、链路明细）留档，便于事后审计。级别用环境变量 ``APP_LOG_LEVEL``
覆盖（默认 INFO；调到 DEBUG 可看每步链路明细）。
"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")
_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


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
    file_handler = RotatingFileHandler(
        os.path.join(_LOG_DIR, "app.log"), maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    app_logger.addHandler(console)
    app_logger.addHandler(file_handler)
    app_logger.setLevel(level)
