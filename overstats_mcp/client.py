"""Only server-defined routes and sanitized errors cross the MCP boundary."""
import asyncio
import json

import httpx
from mcp.server.fastmcp.exceptions import ToolError

DEFAULT_URL = "http://127.0.0.1:18080"
ERRORS = {
    "bnet_not_found": "未找到玩家，请核对完整战网名、大小写和数字后缀。",
    "summary_empty": "该时间段内没有可用的对局。",
    "summary_busy": "总结服务繁忙，请稍后重试。",
    "invalid_match_filter": "无法识别筛选条件，请检查英雄、地图或模式。",
    "invalid_season_range": "请检查赛季范围。",
    "match_index_out_of_range": "对局序号超出范围，请重新查询列表。",
}


class OverstatsClient:
    def __init__(self, base_url: str = DEFAULT_URL, *, transport=None):
        url = httpx.URL(base_url)
        if url.scheme not in {"http", "https"} or not url.host or url.userinfo or url.query or url.fragment:
            raise ValueError("请使用无凭据、查询参数和片段的 HTTP(S) 服务根地址。")
        self.url = str(url).rstrip("/") + "/api/v2/"
        self.transport = transport
        # Load the trust store once, without carrying cookies between tool calls.
        self.verify = httpx.create_ssl_context(trust_env=False) if transport is None else True
        self.slots = asyncio.Semaphore(3)

    async def post(self, route: str, **params) -> dict:
        timeout = 120 if route.startswith(("dashen-summary/", "dashen-sameplay")) else 60
        try:
            async with self.slots, asyncio.timeout(timeout), httpx.AsyncClient(
                transport=self.transport, timeout=timeout, trust_env=False, follow_redirects=False, verify=self.verify
            ) as client:
                async with client.stream("POST", self.url + route, json=params) as response:
                    if response.status_code == 429:
                        raise ToolError("查询频率过高，请稍后重试。")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > 8 * 1024 * 1024:
                            raise ToolError("Overstats 响应过大，请缩小查询范围。")
                        body.extend(chunk)
                    data = json.loads(body)
        except (httpx.TimeoutException, TimeoutError):
            raise ToolError("Overstats 查询超时，请稍后重试。") from None
        except httpx.HTTPError:
            raise ToolError("无法连接 Overstats，请检查服务地址和运行状态。") from None
        except (ValueError, RecursionError):
            raise ToolError(f"Overstats 响应格式异常（HTTP {response.status_code}）。") from None

        if not isinstance(data, dict):
            raise ToolError("Overstats 未返回 JSON 对象。")
        if not response.is_success or data.get("ok") is not True:
            message = ERRORS.get(str(data.get("error")))
            raise ToolError(message or f"Overstats 查询失败（HTTP {response.status_code}），请检查参数和服务日志。")
        return data
