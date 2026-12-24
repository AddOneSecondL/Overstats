# Overstats MCP

独立进程提供 7 个只读工具。MCP 客户端负责对话与工具选择，Overstats HTTP 服务负责查询、排队和账号管理。现有机器人和 `auto_route` 的启动方式不变。

## nb2core 的 ~ 查询

`@机器人 ~分析我最近十场竞技` 由机器人直接请求 Overstats 的 [聊天接口](OVERSTATS_API.md)。工具在 Overstats 服务进程内执行，无需启动下方独立 MCP 服务。更新 `requirements.txt` 后，在 `config/config.py` 设置 `ANALYSIS_BASE_URL`、`ANALYSIS_API_KEY`，复用自动路由的模型选择与代理。请使用支持工具调用的模型并重启后端。独立的 Codex 接入方式保持不变。

## 独立 MCP 服务启动

使用 Python 3.11 或更高版本。从仓库根目录执行以下命令。已有运行中的 Overstats 服务时，只需要安装 MCP 依赖。

```shell
python -m pip install -r requirements.txt
python -m pip install -r requirements-mcp.txt
python run.py
```

按原有流程完成服务端账号配置。默认后端地址为 `http://127.0.0.1:18080`，可用 `/healthz` 检查。MCP 进程可在独立虚拟环境中运行，只需 `requirements-mcp.txt`。请把 `OVERSTATS_BASE_URL` 或启动参数 `--base-url` 指向受信任的服务根地址，省略 `/api/v2`。命令行参数优先。两份仓库同时运行时，请为各自的后端和 MCP 设置不同端口。

### stdio（推荐）

在支持 `mcpServers` 的客户端里配置以下内容。把两个路径改成安装了 MCP 依赖的解释器和本仓库的绝对路径。客户端会启动 `run_mcp.py`，无需另外手动执行它。服务启动后会等待标准输入。

```json
{
  "mcpServers": {
    "overstats": {
      "command": "C:/tools/venv/Scripts/python.exe",
      "args": ["C:/projects/Overstats/run_mcp.py"],
      "env": {"OVERSTATS_BASE_URL": "http://127.0.0.1:18080"}
    }
  }
}
```

### Streamable HTTP（本机）

在另一个终端运行以下命令，客户端连接 `http://127.0.0.1:18081/mcp`。

```shell
python run_mcp.py --transport streamable-http --port 18081 --base-url http://127.0.0.1:18080
```

MCP 只监听 IPv4 回环地址，没有用户鉴权。仅供可信的本机客户端使用，勿直接转发到公网或共享网络。工具不接受账号凭据，也不返回原始响应。战网名和对局数据仍会进入所选 AI 客户端和模型上下文，请留意其数据处理设置。

如果部署使用 nb2core 私有自查询模式，群白名单和绑定验证由 nb2core 执行。独立 run_mcp.py 入口直接访问普通查询 API，没有群聊身份或自查询签发流程。仅允许自查询的部署请勿启用此入口。

## 工具

| 名称 | 参数与结果 |
| --- | --- |
| `search_player` | `query` 传完整战网名时用国服资料确认身份。单独昵称查暴雪公开同名档案，`limit` 默认 5。暴雪档案 ID 不能代替国服战网名。 |
| `get_profile` | `bnet_id`、可选 `season` 和 `include_previous_season`。返回名片、竞技和快速数据，英雄列表每类最多 5 条。 |
| `get_matches` | `bnet_id` 和可选 `options`。每场返回从 0 开始的 `index`。 |
| `get_match_detail` | 在列表参数基础上传 `index` 和可选的 `expected_match_id`。后者校验列表位置是否变化。 |
| `get_rank_history` | `bnet_id`、可选 `start_season` 和 `end_season`，含首尾。 |
| `get_summary` | `bnet_id` 和 `scope`。默认 `today` 为近 24 小时内最近一段对局，间隔超过 5 小时即截断。`yesterday` 为服务器本地昨日，`week` 为过去 7 天。 |
| `get_sameplay` | `player1_bnet_id`、`player2_bnet_id`、可选 `limit` 和 `include_previous_season`。以第一名玩家视角返回共同对局，同场不一定同队。`scan_complete=false` 表示只扫描了部分记录。 |

玩家参数使用保留大小写的完整战网名（如 `玩家#12345`）。所有 `limit` 范围为 1–20，战绩和同玩默认 10 场。查询可能访问多个上游接口，尤其是排序和同玩。服务进程最多同时执行 3 个后端调用，总结和同玩超时为 120 秒，其他查询为 60 秒。客户端的工具超时建议设置为 130 秒以上。

### 连续查询示例

先调用 `get_matches` 查最近 5 场安娜竞技。

```json
{"bnet_id":"玩家#12345","options":{"mode":"competitive","hero":"安娜","limit":5}}
```

再调用 `get_match_detail`，保留相同的 `options`，把示例 ID 替换成第一个结果的 `matchId`。如校验失败，刷新列表后再查。

```json
{"bnet_id":"玩家#12345","index":0,"expected_match_id":"example-id","options":{"mode":"competitive","hero":"安娜","limit":5}}
```

`options` 还支持 `map`、`map_mode`、`role`、`sort`、`include_fight` 和 `include_previous_season`。模式、职责与排序可选值见工具参数定义。默认按时间倒序，排序后取前几场的结果不能代表近期平均表现。

### 总结与版本兼容

MCP 调用 `POST /api/v2/dashen-summary/{today|yesterday|week}` 时发送 `"stats_only": true`。返回场次、胜负平、未知结果数，以及各项场均值和有效样本数，跳过图片和赛季天气数据。缺失的指标不按零计算。旧版后端忽略该开关时仍可能渲染图片，工具只返回场次和升级提示。常规 JSON 和图片请求无需更改。

## 离线验证

安装两份依赖后运行 `python -m unittest overstats_mcp.checks -v`。测试使用临时本地 HTTP 端口、真实 MCP 客户端和模拟的上游业务结果，不需要登录或真实玩家资料。
