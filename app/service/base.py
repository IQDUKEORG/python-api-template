"""服务层通用基建：链的统一执行与链路结果日志。

只放与具体实体无关的部分；实体入口在 ``<entity>.py``（参考 ``user.py``）。
"""

from __future__ import annotations

import logging

from chain_executor import ChainExecutor, ChainResult

_logger = logging.getLogger(__name__)


def finish_chain(chain: ChainExecutor) -> ChainResult:
    """统一执行、落日志：链路结果在服务层一处埋点，控制器不接触执行细节。

    口径：成功 INFO、失败 WARNING（error_message 原文）；每步明细仅 DEBUG——
    明细多行且含全链路日志，默认级别下不刷屏，调 APP_LOG_LEVEL=DEBUG 可审计。
    """
    result = chain.execute()
    if result.is_success:
        _logger.info("链路结束 success=True elapsed=%sms", result.elapsed_ms)
    else:
        _logger.warning("链路失败 elapsed=%sms error=%s", result.elapsed_ms, result.error_message)
    _logger.debug("链路明细\n%s", "\n".join(result.logs))
    return result
