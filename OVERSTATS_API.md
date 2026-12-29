# Overstats API

面向 `overstats` 本地服务的 HTTP 接口说明。

## 英雄云图：大神 / 小程序

`POST /api/v2/dashen-hero-treemap` 返回 JSON；`POST /api/v2/dashen-hero-treemap/image` 返回 PNG。
在 `config/config.py` 配置 `HERO_MODULE_MODE = 1` 使用小程序，`0` 或未配置继续使用大神。

小程序请求示例（示例 ID 与凭据均为占位）：

```json
{"bnetID":"123456789","xcxtoken":"<XCXTOKEN>","mode":"quick"}
```

也可用 `bnet_name: "Player#12345"`，通过既有战网搜索解析数字 ID。
小程序模式支持 `quick`、`competitive`、`stadium_quick`、`stadium_competitive`，仅生涯累计，请省略 `season`。
数字 ID 当前只验证九位；必须提供业务 `xcxtoken`，不接受上游登录 token 替代。
JSON 返回 `data_source: "mini_program"`、`season.scope: "total"`；小时数为接口取整精度，零小时英雄不绘制。
缺少参数返回 400，票据失效返回 401，无可绘制数据返回 404，上游或名称搜索失败返回 502。
配置和样例中不要保存真实票据。完整限制见 [英雄云图模块](src/modules/dashen_hero_treemap/README.md)。

## 服务地址

- 默认：`http://127.0.0.1:18080`
- 健康检查：`GET /healthz`

**healthz 响应示例：**

```json
{
  "ok": true,
  "service": "overstats-core",
  "default_stream": true,
  "dashen_max_concurrent_requests": 2
}
```

## OW Shop API

Endpoints:

- `POST /api/v2/ow-shop`
- `POST /api/v2/ow-shop/image`

Request body:

```json
{}
```

JSON response shape:

```json
{
  "ok": true,
  "generated_at": "2026-04-29 12:34:56",
  "cache_ttl_seconds": 900,
  "sections": [
    {
      "title": "精选商品",
      "expires_text": "5天3小时12分",
      "item_count": 3,
      "items": [
        {
          "title": "礼包名称",
          "description": "传奇 | 礼包（10件物品）",
          "product_ids": [123, 456],
          "price_raw": 1900,
          "price_currency": "XWC",
          "price_discount_percentage": 50,
          "image_url": "https://catalog.blzstatic.cn/example.png"
        }
      ]
    }
  ]
}
```

The `/image` endpoint returns the same overshop-style card layout used by the legacy bot module. It prefers `image/png`, and automatically falls back to `image/jpeg` when the rendered PNG would exceed 5 MiB.

## OW Esports API

Endpoints:

- `POST /api/v2/ow-esports`
- `POST /api/v2/ow-esports/image`

Request body:

```json
{}
```

Required config:

- `OW_ESPORTS_API_KEY`

JSON response shape:

```json
{
  "ok": true,
  "generated_at": "2026-05-07 12:34:56",
  "realtime": true,
  "rows": [
    {
      "league_name": "OWCS Asia",
      "status": "正在进行",
      "raw_status": "running",
      "match_name": "Alpha vs Beta",
      "start_time": "2026-05-07 18:00",
      "start_timestamp": 1778176800,
      "score": "2:1",
      "score1": 2,
      "score2": 1,
      "team1": {
        "id": 1,
        "name": "Alpha",
        "short_name": "ALP",
        "logo": "https://example.com/a.png",
        "region": "CN"
      },
      "team2": {
        "id": 2,
        "name": "Beta",
        "short_name": "BET",
        "logo": "https://example.com/b.png",
        "region": "KR"
      }
    }
  ],
  "sections": [
    {
      "league_name": "OWCS Asia",
      "status_sections": [
        {
          "status": "正在进行",
          "rows": [],
          "hidden_count": 0
        }
      ]
    }
  ]
}
```

Behavior notes:

- Match data is fetched in real time on every request.
- Service-level snapshot caching is not used.
- The service calls PandaScore directly with the configured API key.
- Team logo downloads may reuse the shared remote-image cache.
- The `/image` endpoint returns `image/png` in the same esports overview layout as the legacy overshop implementation.
- If `OW_ESPORTS_API_KEY` is missing, the API returns `ow_esports_not_configured`.
- If the upstream payload cannot be parsed into a match list, the API returns `ow_esports_invalid_payload`.

## OW Guess API

### F1 keyword questions

Both modes merge starred and plain labels before selecting distinct keywords. For example, `无敌*` and `无敌` both match `无敌`. Prompts, question IDs and `question.keywords` omit the stars.

Send either type to `POST /api/v2/ow-guess/replies`. Both are built-in, single-stage text questions with a 45-second timer.

| `question_type` | `question.keywords` | Valid answers |
| --- | --- | --- |
| `f1_keyword_hero` | One F1 label | Any hero with that label on a weapon or ability, including hero aliases |
| `f1_keyword_skill` | Three distinct F1 labels | Any weapon, ability, passive or ultimate with all three labels on the same F1 entry. Additional labels are allowed |

`answer.names` lists all distinct matching names. Each object in `answer.items` contains a `name` and its `aliases` array. For compatibility, `answer.aliases` includes every accepted name and alias in a single array. Match any one entry. Use `answer.canonical` only for display.

### General request and response

Endpoint:

- `POST /api/v2/ow-guess/replies`

Request body:

```json
{
  "question_type": "hero_icon"
}
```

Compatibility notes:

- `questionType` is accepted as an alias of `question_type`.
- Input values may be a slug, legacy numeric ID, or a Chinese label.
- First release supports:
  - `map_music`
  - `hero_icon`
  - `skill_icon_hero`
  - `perk_icon_hero`
  - `map_image`
  - `ult_voice`
  - `hero_silhouette`
  - `skill_icon_name`
  - `hero_description`
- `hero_conversation` is intentionally unavailable and returns `ow_guess_type_unavailable`.

JSON response shape:

```json
{
  "ok": true,
  "generated_at": "2026-05-07 12:34:56",
  "question_type": "hero_icon",
  "question_type_id": 2,
  "question_type_label": "英雄图标",
  "question_id": "0x02E0000000000002",
  "difficulty": 3,
  "recommended_wait_seconds": 30,
  "question": {
    "prompt_text": "请尝试猜出英雄图标对应的英雄",
    "media_kind": "image",
    "hint_steps": []
  },
  "answer": {
    "canonical": "死神",
    "aliases": ["死神", "Reaper"]
  },
  "replies": [
    {
      "type": "text",
      "data": "请尝试猜出英雄图标对应的英雄"
    },
    {
      "type": "image",
      "media_type": "image/png",
      "base64": "<base64>"
    }
  ]
}
```

Behavior notes:

- This endpoint is bot-facing and returns the question, the answer, and a recommended wait duration in one call.
- The API does not send staged hints, sleep, or manage game state.
- `hero_description` returns the full hint plan in `question.hint_steps`; bot plugins decide when to reveal each hint.
- `replies` may contain `text`, `image`, or `audio` items.
- Use `recommended_wait_seconds` for the round timer. Both F1 question types return `45`.
- `hero_icon`, `map_image`, and `hero_silhouette` rebuild their remote image candidate lists from `res/query_tool.json` on every service startup.
- Local-only assets such as map music, ult voice, hero icon packs, and silhouette backgrounds are read from the optional external asset pack root configured by `OW_GUESS_ASSET_ROOT`.
- The default optional install location is `<repo>/ow_guess_assets/`; the legacy sibling path `../ow_guess_assets` is still accepted for compatibility.
- If the optional asset pack is not installed, local-asset-dependent question types return `ow_guess_type_unavailable`.
- Remote image caches are also written under the external OW guess asset root instead of inside the main project tree.

## Patch Notes API

Endpoints:

- `POST /api/v2/patch-notes`
- `POST /api/v2/patch-notes/image`

Request body:

```json
{}
```

Optional request fields:

```json
{
  "patch_kind": "latest"
}
```

`patch_kind` also accepts `small` or `big`, and `kind` is supported as a compatibility alias.

JSON response shape:

```json
{
  "ok": true,
  "requested_kind": "latest",
  "selected_kind": "latest",
  "source": "en",
  "source_name": "外服",
  "translated": true,
  "summary": "国服最新：2026-04-17\n外服最新：2026-04-18",
  "selected": {
    "title": "April 18, 2026 Retail Patch",
    "section_title": "Hero Updates",
    "date_text": "April 18, 2026",
    "date": "2026-04-18",
    "bucket": "small",
    "bucket_name": "小更新",
    "text": "Patch body",
    "sections": [],
    "hero_updates": []
  },
  "sources": {
    "cn": {
      "source_name": "国服",
      "latest": "2026-04-17",
      "small": "2026-04-17",
      "big": "2026-04-01"
    },
    "en": {
      "source_name": "外服",
      "latest": "2026-04-18",
      "small": "2026-04-18",
      "big": "2026-04-10"
    }
  }
}
```

The `/image` endpoint returns `image/png` rendered in the same dark patch-note card style as the legacy overshop patch note output. External-source translation follows the configured `ANALYSIS_*` model settings, and only translated external renders are persisted under `cache/patch_notes/`.

## Quick Strength API

Endpoints:

- `POST /api/v2/dashen-quick-strength`
- `POST /api/v2/dashen-quick-strength/image`

Request body:

```json
{
  "bnet_id": "Player#12345",
  "limit": 12,
  "include_previous_season": true
}
```

You may provide `customer_token` instead of `bnet_id`. `limit` is clamped to `3-12`.

JSON response shape:

```json
{
  "ok": true,
  "customer_token": "...",
  "full_id": "Player#12345",
  "bnet_id": "123456",
  "resolved": {
    "query": "Player#12345",
    "full_id": "Player#12345",
    "bnet_id": "123456",
    "has_customer_token": true
  },
  "summary": {
    "match_count": 12,
    "overall_avg_score": 2875.4,
    "overall_avg_rank": "Emerald 2",
    "score_range": {
      "min": 2410,
      "max": 3310
    },
    "used_previous_season_fallback": false,
    "personal_data_exceeded_percent": 87.7,
    "personal_data_top_percent": 12.3,
    "personal_data_metric_count": 18
  },
  "matches": [
    {
      "match_id": "uuid",
      "begin_ts": 1777098388787,
      "result": 1,
      "map_guid": "map-guid",
      "avg_score": 2920.0,
      "avg_rank": "Emerald 1",
      "role_range": {
        "min": 2510,
        "max": 3350
      },
      "all_role_range": {
        "min": 2320,
        "max": 3470
      },
      "current_role_range": {
        "min": 2550,
        "max": 3220
      },
      "current_all_role_range": {
        "min": 2410,
        "max": 3340
      },
      "team_scores": [3010, 2890, 2760],
      "enemy_scores": [2940, 2810, 2670],
      "team_streak_avg": 1.2,
      "enemy_streak_avg": -0.4
    }
  ]
}
```

When database recording is enabled and comparable feature data exists, the three
`personal_data_*` fields report the equally weighted database percentile. The
`/image` endpoint displays `personal_data_top_percent` in the upper-right header.
If recording is disabled or no comparison sample exists, both percentage fields
are `null` and the metric count is `0`.

The comparison includes available hero feature and common stats such as damage,
eliminations, assists, and accuracy. KDA is derived per player from eliminations,
assists, and deaths; deaths use a reversed percentile, so fewer deaths rank higher.
Accumulated play time is excluded from the combined percentage.

The `/image` endpoint returns `image/png` rendered with Pillow instead of matplotlib.

## Competitive Strength API

Endpoints:

- `POST /api/v2/dashen-competitive-strength`
- `POST /api/v2/dashen-competitive-strength/image`

Request body:

```json
{
  "bnet_id": "Player#12345",
  "limit": 12,
  "include_previous_season": true
}
```

You may provide `customer_token` instead of `bnet_id`. `limit` is clamped to `3-12`.

JSON response shape:

```json
{
  "ok": true,
  "customer_token": "...",
  "full_id": "Player#12345",
  "bnet_id": "123456",
  "resolved": {
    "query": "Player#12345",
    "full_id": "Player#12345",
    "bnet_id": "123456",
    "has_customer_token": true
  },
  "summary": {
    "match_count": 12,
    "overall_avg_score": 3322.9,
    "overall_avg_rank": "Diamond 2",
    "score_range": {
      "min": 3138,
      "max": 3657
    },
    "used_previous_season_fallback": false,
    "personal_data_exceeded_percent": 87.7,
    "personal_data_top_percent": 12.3,
    "personal_data_metric_count": 18
  },
  "matches": [
    {
      "match_id": "uuid",
      "begin_ts": 1777098388787,
      "result": 1,
      "map_guid": "map-guid",
      "avg_score": 3410.0,
      "avg_rank": "Diamond 1",
      "role_range": {
        "min": 3250,
        "max": 3550
      },
      "all_role_range": {
        "min": 3180,
        "max": 3680
      },
      "current_role_range": {
        "min": 3250,
        "max": 3550
      },
      "current_all_role_range": {
        "min": 3180,
        "max": 3680
      },
      "team_scores": [3450, 3380, 3320],
      "enemy_scores": [3550, 3410, 3250],
      "team_streak_avg": 0.0,
      "enemy_streak_avg": 0.0
    }
  ]
}
```

The `personal_data_*` fields follow the same database-switch and percentile rules
as quick strength. The `/image` endpoint returns `image/png` rendered with the same
PIL layout as quick strength, using the competitive rose-red theme.

## Dashen Rank Leaderboard API

Endpoints:

- `POST /api/v2/dashen-rank-leaderboard`
- `POST /api/v2/dashen-rank-leaderboard/image`

Request body:

```json
{
  "province": "北京",
  "role": "tank"
}
```

`region` is also accepted as a compatibility alias for `province`. `role` supports the canonical values `tank`, `dps`, `healer`, and `open`.

JSON response shape:

```json
{
  "ok": true,
  "province": "北京",
  "role": "tank",
  "role_label": "重装",
  "entry_count": 10,
  "groups": [
    {
      "rank_label": "英杰5",
      "rank_icon_level": 8,
      "count": 2,
      "entries": [
        {
          "rank_num": 1,
          "user_name": "PlayerA",
          "match_sum": 10,
          "win_rate": 70.0,
          "wins": 7,
          "rank_score": 4550
        }
      ]
    }
  ]
}
```

The `/image` endpoint returns `image/png` in the same grouped leaderboard layout as the legacy overshop output, with the overstats map background blended underneath.

## Dashen Hero Leaderboard API

Endpoints:

- `POST /api/v2/dashen-hero-leaderboard`
- `POST /api/v2/dashen-hero-leaderboard/image`

Request body:

```json
{
  "province": "北京",
  "hero": "猎空",
  "mode": "preset"
}
```

`mode` supports `preset` and `open`. `hero` supports heroGuid, hero Chinese name, hero English name, and configured aliases.

JSON response shape:

```json
{
  "ok": true,
  "province": "北京",
  "mode": "preset",
  "mode_label": "预设",
  "hero": {
    "hero_guid": "tracer-guid",
    "hero_name": "猎空",
    "hero_role": "dps",
    "icon_url": "https://...",
    "accent_color": "#F59E0BFF"
  },
  "entry_count": 10,
  "groups": [
    {
      "rank_label": "英杰5",
      "rank_icon_level": 8,
      "count": 2,
      "entries": [
        {
          "rank_num": 1,
          "user_name": "PlayerA",
          "match_sum": 10,
          "win_rate": 70.0,
          "wins": 7,
          "ranked_level": 4550
        }
      ]
    }
  ]
}
```

The `/image` endpoint returns `image/png` using the same grouped rank-board structure as the province leaderboard, with hero color accents and hero icon decoration when cached assets are available.

## Hero Perk API

Endpoints:

- `POST /api/v2/ow-hero-perk`
- `POST /api/v2/ow-hero-perk/image`

Request body:

```json
{
  "hero": "安娜"
}
```

`hero` supports Chinese hero names, common aliases, and direct `heroGuid`.

JSON response shape:

```json
{
  "ok": true,
  "hero": {
    "hero_guid": "1014",
    "hero_id": "0x02E000000000013B",
    "hero_name": "安娜",
    "hero_role": "healer",
    "icon_url": "https://..."
  },
  "minor": {
    "level": 1,
    "title": "次级威能",
    "sample_count": 1280,
    "perks": [
      {
        "perk_guid": "2147499902",
        "perk_guid_hex": "0x0000000080002BDE",
        "name": "示例威能",
        "desc": "威能描述",
        "icon_url": "https://...",
        "pick_count": 612,
        "sample_count": 1280,
        "pick_rate": 0.478125
      }
    ]
  },
  "major": {
    "level": 2,
    "title": "主要威能",
    "sample_count": 1280,
    "perks": [
      {
        "perk_guid": "2147500010",
        "perk_guid_hex": "0x0000000080002C4A",
        "name": "示例威能 2",
        "desc": "威能描述 2",
        "icon_url": "https://...",
        "pick_count": 544,
        "sample_count": 1280,
        "pick_rate": 0.425
      }
    ]
  }
}
```

The JSON response returns the full sorted minor/major perk lists. The `/image` endpoint returns `image/png` in the overstats background-card layout and only renders the top 2 perks for each tier, while still using the real sample count for pick-rate calculation.

## Hero Pick Rate API

Endpoints:

- `POST /api/v2/ow-hero-pick-rate`
- `POST /api/v2/ow-hero-pick-rate/image`

Request body for latest ranking:

```json
{
  "view": "ranking",
  "game_mode": "quick",
  "mmr": "all"
}
```

Request body for hero history:

```json
{
  "view": "history",
  "game_mode": "competitive",
  "mmr": "Master",
  "hero": "安娜",
  "history_limit": 20
}
```

`view` supports `ranking` and `history`. `game_mode` supports `quick` and `competitive`. `mmr` supports `all`, `Bronze`, `Silver`, `Gold`, `Platinum`, `Emerald`, `Diamond`, `Master`, `Grandmaster`, and `Champion`.

Ranking JSON response shape:

```json
{
  "ok": true,
  "view": "ranking",
  "region": "cn",
  "game_mode": "quick",
  "mmr": "all",
  "snapshot": {
    "season": 2,
    "ds": "2026-04-29",
    "hero_count": 43
  },
  "heroes": [
    {
      "rank": 1,
      "hero_guid": "ana",
      "hero_name": "安娜",
      "hero_role": "support",
      "selection_ratio": 7.12,
      "ban_ratio": 0.0,
      "win_ratio": 51.4,
      "kda": 4.21,
      "icon_url": "https://..."
    }
  ]
}
```

History JSON response shape:

```json
{
  "ok": true,
  "view": "history",
  "region": "cn",
  "game_mode": "competitive",
  "mmr": "Master",
  "hero": {
    "hero_guid": "ana",
    "hero_name": "安娜",
    "hero_role": "support",
    "icon_url": "https://..."
  },
  "history_limit": 20,
  "history_total": 37,
  "latest": {
    "season": 2,
    "ds": "2026-04-29",
    "selection_ratio": 6.84,
    "ban_ratio": 0.0,
    "win_ratio": 50.9,
    "kda": 4.03
  },
  "series": [
    {
      "season": 1,
      "ds": "2026-04-10",
      "selection_ratio": 4.82,
      "ban_ratio": 0.0,
      "win_ratio": 49.5,
      "kda": 3.88
    }
  ]
}
```

The `/image` endpoint returns `image/png` in the same visual family as quick strength and competitive strength. `quick` uses the blue theme, while `competitive` uses the bright red theme.

## 通用约定

- 除图片接口外，返回 `application/json; charset=utf-8`
- 所有 `POST` 请求体均为 JSON 对象
- 兼容字段别名：
  - `bnet_id` / `bnetId`
  - `customer_token` / `customerToken`
  - `match_id` / `matchId`
  - `index` / `idx`

通用错误格式：

```json
{
  "ok": false,
  "error": "error_code",
  "message": "错误描述",
  "hint": "可选建议",
  "details": {}
}
```

常见错误码：

| 错误码 | 场景 | 解决方式 |
|--------|------|----------|
| `bnet_not_found` | 无法将 `bnet_id` 解析为 `customer_token` | 检查大小写和 `#` 后数字；或直接传入 `customer_token` |
| `invalid_json` | 请求体格式错误 | 检查 `Content-Type` 和 JSON 语法 |

## 1. `dashen_profile`

端点：

- `POST /api/v2/dashen-profile`
- `POST /api/v2/dashen-profile/image`

请求至少提供一项：

- `bnet_id`
- `customer_token`

可选字段：

- `season`
- `include_previous_season`
- `mode`: `quick` / `competitive`

**响应关键字段：**

```json
{
  "ok": true,
  "customer_token": "c2lnbj00OWExMjQ0MDdhNjBkMDhl...",
  "resolved": {
    "query": "Gulee#5667",
    "full_id": "Gulee#5667",
    "bnet_id": "673886420",
    "has_customer_token": true
  },
  "profile_card": {
    "data": {
      "bnetId": 673886420,
      "name": "Gulee#5667",
      "icon": "https://ld5picproxy.ds.163.com/...",
      "title": "纸糊的支援",
      "level": 3,
      "gameTime": "833.28"
    }
  },
  "sport": {
    "data": {
      "guideCountData": [
        {
          "roleType": "healer",
          "lastRankInfo": {
            "rank_name": "Platinum",
            "rank_sub_tier": 5,
            "rankScore": 395
          },
          "matchSum": 62,
          "winRate": "53.23"
        }
      ]
    }
  }
}
```

## 2. `dashen_match`

### 2.1 列表

端点：

- `POST /api/v2/dashen-match`
- `POST /api/v2/dashen-match/image`
- `POST /api/v2/dashen-match/replies`

请求至少提供一项：

- `bnet_id`
- `customer_token`

可选字段：

- `limit`
- `include_fight`
- `include_previous_season`
- `mode` 支持 `快速`、`竞技`、`角斗领域`、`角斗快速`、`角斗竞技`。快速、竞技也可用 `quick`、`competitive`。
- `map_mode` 支持 `推车`（运载目标）、`占点`（占领要点）、`混合`（攻击/护送）、`机动推进`、`闪点作战`、`攻防阵线`、`攻防作战`等地图玩法名称。
- `map` 和 `hero` 分别接受地图名和英雄名，英雄支持别名。`search` 接受由空格分隔的地图名、英雄名和地图玩法。
- `sort` 支持 `击杀`、`助攻`、`死亡`、`伤害`、`治疗`、`阻挡`、`KDA`。也可传对应字段名 `kill`、`assist`、`death`、`heroDamage`、`cure`、`resistDamage`、`kda`。

筛选可组合。指定排序时，先检索选定赛季内的匹配对局，再取最多 20 场。死亡从少到多，其余指标从高到低。同分优先显示较新对局，缺少对应统计的对局排在最后。KDA 为 `(击杀 + 助攻) / max(1, 死亡)`。省略 `sort` 时按时间倒序。只传玩家 ID 会走常规近期查询，当前赛季不足时按原有配置回退上赛季。

**`/api/v2/dashen-match` 返回结构：**

```json
{
  "ok": true,
  "customer_token": "...",
  "resolved": { "query": "Gulee#5667", ... },
  "count": 48,
  "matches": [
    {
      "mapGuid": "...",
      "matchId": "6bb47c56-6a77-3448-81b8-bcf414396391",
      "matchRet": 1,
      "instanceType": "IT_RANKED",
      "heroGuid": "...",
      "roleType": "healer",
      "heroIcon": "https://...",
      "teamScore": 2,
      "opponentScore": 0,
      "kill": 9,
      "assist": 10,
      "death": 2,
      "heroDamage": 1966,
      "cure": 8408,
      "cureMax": true,
      "beginTs": 1777098388787,
      "gameMode": "SportPreset",
      "_dashenSeason": 22
    }
  ]
}
```

`/api/v2/dashen-match/replies` 返回：

```json
{
  "ok": true,
  "customer_token": "string",
  "resolved": {
    "query": "Player#12345",
    "full_id": "Player#12345",
    "bnet_id": "12345",
    "has_customer_token": true
  },
  "replies": [
    {
      "type": "meta",
      "meta_type": "ds_match_list",
      "data": {
        "full_id": "Player#12345",
        "resolved": {},
        "match_entries": []
      }
    },
    {
      "type": "image",
      "media_type": "image/png",
      "base64": "..."
    }
  ]
}
```

### 2.2 详情

端点：

- `POST /api/v2/dashen-match/detail`
- `POST /api/v2/dashen-match/detail/image`
- `POST /api/v2/dashen-match/detail/replies`

详情请求方式二选一：

1. `bnet_id|customer_token + index`
2. `customer_token + match_id`

按 `index` 查询详情时使用与列表相同的筛选、排序及 `limit`，索引从 0 开始。

`/api/v2/dashen-match/detail/replies` 额外字段：

- `show_all_heroes: bool`
- `analyze: bool`

**`/api/v2/dashen-match/detail` 返回结构：**

```json
{
  "ok": true,
  "customer_token": "...",
  "resolved": {},
  "match_id": "6bb47c56-6a77-3448-81b8-bcf414396391",
  "match_kind": "normal",
  "source_match": { ... },
  "detail": { ... }
}
```

**`/api/v2/dashen-match/detail/replies` 返回结构：**

```json
{
  "ok": true,
  "customer_token": "string",
  "resolved": {},
  "match_id": "6bb47c56-6a77-3448-81b8-bcf414396391",
  "match_kind": "normal",
  "replies": [
    {
      "type": "meta",
      "meta_type": "ds_match_detail_players",
      "data": {
        "player_ids": [],
        "competitive": true
      }
    },
    {
      "type": "image",
      "media_type": "image/png",
      "base64": "..."
    },
    {
      "type": "image",
      "media_type": "image/png",
      "base64": "..."
    }
  ]
}
```

详情输出规则：

- 默认：主战绩图 + 查询者英雄详细图
- `show_all_heroes=true`：主战绩图 + 全员瀑布图
  - 全员图顶部显示「MVP 候选 · 模拟评选」。按单项数据乘权重，取每人得分最高的一项，每队选两人，同分按记分板顺序。名单与展示项均为本地推算，无法保证与游戏内一致。
  - 英雄明细齐全时同时比较记分板和英雄统计。缺少明细时双方统一按记分板选人，再为入选者展示可用的最佳单项。任意一队不足两人有有效数据时隐藏候选区。无需额外请求。
- `show_all_heroes=true` 且 `analyze=true`：主战绩图 + 全员瀑布图 + AI锐评图
- `match_kind == "fight"`：只返回角斗主图；若请求全员详细 / AI锐评，会追加文本说明

## 2.3 `dashen_sameplay`

端点：

- `POST /api/v2/dashen-sameplay`
- `POST /api/v2/dashen-sameplay/image`
- `POST /api/v2/dashen-sameplay/replies`
- `POST /api/v2/dashen-sameplay/detail`
- `POST /api/v2/dashen-sameplay/detail/image`
- `POST /api/v2/dashen-sameplay/detail/replies`

列表请求至少提供：

- `player1_bnet_id` 或 `player1_customer_token`
- `player2_bnet_id` 或 `player2_customer_token`

列表可选字段：

- `limit`
- `include_previous_season`

详情请求额外支持：

- `index` 或 `match_id`
- `show_all_heroes`
- `analyze`

同玩查询只统计快速/竞技对局，默认回溯当前赛季和上一赛季。

**`/api/v2/dashen-sameplay` 返回结构示例**

```json
{
  "ok": true,
  "players": {
    "resolved": {
      "player1": {
        "query": "Alpha#1111",
        "full_id": "Alpha#1111",
        "bnet_id": "1111",
        "customer_token": "token-alpha",
        "has_customer_token": true
      },
      "player2": {
        "query": "Bravo#2222",
        "full_id": "Bravo#2222",
        "bnet_id": "2222",
        "customer_token": "token-bravo",
        "has_customer_token": true
      }
    }
  },
  "customer_tokens": {
    "player1": "token-alpha",
    "player2": "token-bravo"
  },
  "summary": {
    "total_common_count": 6,
    "returned_count": 6,
    "quick_count": 4,
    "competitive_count": 2,
    "scanned_count": 84
  },
  "matches": [
    {
      "matchId": "match-uuid",
      "beginTs": 1777098388787,
      "gameMode": "sport"
    }
  ]
}
```

**`/api/v2/dashen-sameplay/replies` 返回规则**

- 第一条为 `meta_type=ds_sameplay_list`
- 其后返回同玩列表图片
- `data.match_entries` 只缓存当前可见列表条目，便于 bot 回复 `1` / `1*` / `1**`

**`/api/v2/dashen-sameplay/detail/replies` 返回规则**

- 第一条为 `meta_type=ds_match_detail_players`
- 默认顺序：主战绩图、玩家1英雄详情图、玩家2英雄详情图
- `show_all_heroes=true` 时追加全员详细瀑布图
- `analyze=true` 时再追加 AI 锐评图
- 若某一侧英雄详情补全失败，会保留已成功图片并追加一条文本说明

`/api/v2/dashen-sameplay/detail/image` 只返回主战绩图。

## 3. `dashen_summary`

日、昨日和周总结的 JSON 接口支持可选布尔字段 `stats_only`。设为 `true` 时跳过图片生成和赛季天气查询，仅返回 `ok`、`scope`、`title` 和 `summary`。其中 `summary` 包含 `match_count`、`wins`、`losses`、`draws`、`unknown` 和 `averages`。每个有数据的指标以 `{"mean": 4.5, "samples": 2}` 表示场均值和有效样本数。省略该参数沿用下方默认响应。时间范围见 [MCP 使用说明](MCP.md)。

端点：

- `POST /api/v2/dashen-summary/today`
- `POST /api/v2/dashen-summary/today/image`
- `POST /api/v2/dashen-summary/yesterday`
- `POST /api/v2/dashen-summary/yesterday/image`
- `POST /api/v2/dashen-summary/week`
- `POST /api/v2/dashen-summary/week/image`

请求至少提供一项：

- `bnet_id`
- `full_id`
- `customer_token`

**响应关键字段：**

```json
{
  "ok": true,
  "scope": "today",
  "title": "今日总结",
  "customer_token": "...",
  "resolved": { ... },
  "summary": {
    "worker_url": "local-module",
    "match_count": 3,
    "all_match_count": 307,
    "payload_kb": 361,
    "timings": [
      { "stage": "REQUEST_START", "delta_ms": 0, "total_ms": 0 },
      { "stage": "MATCH_LIST_FETCHED", "delta_ms": 6893, "total_ms": 6893 },
      { "stage": "RENDER_DONE", "delta_ms": 0, "total_ms": 18470 },
      { "stage": "ENCODE_DONE", "delta_ms": 17, "total_ms": 18488 }
    ]
  }
}
```

**超时建议：**

| 范围 | 典型场次 | 渲染耗时 | 建议 timeout |
|------|----------|----------|-------------|
| today | 3~10 场 | ~18s | 30s |
| yesterday | 10~20 场 | ~27s | 45s |
| week | 100~200 场 | **~62s** | **90s+** |

> ⚠️ `week` 数据量大，默认 30s 超时几乎一定失败，请调高 timeout。

`/image` 端点直接返回 `image/png` 二进制流。

**图片主题：**

总结、赛季报告、玩家资料、强度、历史段位、英雄威能与双方概览图片按北京时间自动切换主题，07:00–19:00 为日间（书页色），其余时段为夜间。

| 环境变量 | 默认 | 说明 |
|------|------|------|
| `OVERSTATS_THEME` | 空 | 设为 `day` 或 `night` 时固定主题，不按时间切换 |
| `OVERSTATS_THEME_DAY_START` | `7` | 日间主题开始的小时（0–24） |
| `OVERSTATS_THEME_DAY_END` | `19` | 日间主题结束的小时（0–24） |

## 4. `dashen_rank_history`

端点：

- `POST /api/v2/dashen-rank-history`
- `POST /api/v2/dashen-rank-history/image`

请求至少提供一项：

- `bnet_id`
- `customer_token`

可选字段：

- `start_season`
- `end_season`

**响应关键字段：**

```json
{
  "ok": true,
  "customer_token": "...",
  "resolved": { ... },
  "season_range": {
    "start_season": 15,
    "end_season": 22
  },
  "seasons": [
    {
      "season": 22,
      "has_competitive": true,
      "competitive": {
        "roles": [
          {
            "queue_type": "preset",
            "queue_key": "preset:healer",
            "role_type": "healer",
            "match_sum": 62,
            "win_rate": 53.23,
            "current": {
              "rankScore": 395,
              "rank_sub_tier": 5,
              "rank_level": 4
            },
            "peak": {
              "rankScore": 395,
              "rank_sub_tier": 5,
              "rank_level": 4
            }
          }
        ]
      },
      "stadium": null
    }
  ],
  "missing_assets": [
    "overstats/res/season_logo/s22.png"
  ]
}
```

历史段位和赛季总结共用 `queue_key`。预设职责和角斗领域各按重装、输出、支援记录，开放职责的综合段位使用 `open:overall`。

## 5. 其他公共接口

### `POST /api/v2/mcp/chat`

使用服务端 `ANALYSIS_*` 模型连接配置，按需调用现有 7 个 MCP 工具，返回中文文本。该接口会消耗模型额度，仅向可信调用方开放。无需另开 18081 端口。

```json
{"text":"分析我最近十场竞技","bnet_id":"玩家#12345","targets":[]}
```

`text` 必填，最多 600 字。`bnet_id` 表示发送者绑定的完整战网名。机器人传入的 `targets` 是本次允许查询的其他战网名列表，最多两项，必须出现在正文里。省略列表时仍要求显式目标出现在正文里。仅 private 节点支持 `private_query_mode=2`，由 nb2core 提供 `private_credentials`（战网名到自查询凭据的映射），未获授权的玩家不回退为常规查询。请保护传输链路，不记录请求体。服务端不会将凭据映射发给模型。

成功示例为 `{"ok":true,"answer":"……","tools":["get_matches"]}`。每个请求最多 5 次工具调用、4 次模型请求，总超时 140 秒。未配置模型时返回 HTTP 503 和 `analysis_not_configured`。接口使用现有查询队列，模型只能使用只读工具。

### `POST /api/v2/auto-route`

Use a natural-language request and let the core service choose the best existing module plus canonical payload with LLM tool calling.

Request body:

```json
{
  "text": "帮我看一下 Gulee#5667 这周总结"
}
```

Response shape:

```json
{
  "ok": true,
  "selection": {
    "tool_name": "summary_week",
    "module_name": "dashen_summary",
    "endpoint": "/api/v2/dashen-summary/week/image",
    "endpoint_mode": "image",
    "payload": {
      "bnet_id": "Gulee#5667",
      "full_id": "Gulee#5667"
    }
  },
  "execution": {
    "result_kind": "replies",
    "payload": null,
    "replies": [
      {
        "type": "image",
        "media_type": "image/png",
        "base64": "..."
      }
    ]
  }
}
```

Routing priority is fixed:

- Prefer `/replies` when the selected capability provides it
- Otherwise prefer `/image` and wrap the binary into a single image reply
- Fall back to plain JSON only when no richer endpoint exists

This API is stateless:

- no reply-context lookup
- no last-target inheritance
- no streaming response

Common auto-route errors:

- `missing_text`
- `auto_route_not_configured`
- `auto_route_no_tool_call`
- `auto_route_invalid_tool`
- `auto_route_invalid_arguments`

### `POST /api/v2/query`

默认流式响应（`default_stream: true`），返回 NDJSON（每行一个 JSON 对象）：

```ndjson
{"type": "meta", "data": {"route": "default", "stream": true}}
{"type": "text", "data": "overstats core received: default"}
{"type": "done", "data": {"ok": true}}
```

### `GET /healthz`

```json
{
  "ok": true,
  "service": "overstats-core",
  "default_stream": true,
  "dashen_max_concurrent_requests": 2
}
```


## 英雄对比

`POST /api/v2/dashen-hero-compare` 和 `/api/v2/dashen-hero-compare/image` 接受 `player1`、`player2`、可选 `hero`、`mode`（默认quick）、`season`。默认各自当前赛季时长前三；无目标英雄数据时依次回查前三赛季，返回各列实际赛季。详见 `src/modules/dashen_hero_compare/README.md`。

## 双方概览（Base64 导入）

常用英雄按输入数据中的对手人数选择来源，统一应用于双方玩家。对手恰好 6 人时：6v6 竞技 → 5v5 竞技 → 6v6 快速 → 5v5 快速；其他人数时：5v5 竞技 → 5v5 快速 → 6v6 竞技 → 6v6 快速。取首个非空来源，按该模式游玩时间降序显示前三，不混合模式补足；图片和 JSON 的 `hero_source` 标明实际来源。人数依据导入的对手记录计算，查询失败不会改变人数判断。

网页选择“双方概览”，粘贴 `player-id-exporter` 输出的版本 2 Base64，点击图片或 JSON 查询。

- `POST /api/v2/dashen-team-overview`：返回结构化概览。
- `POST /api/v2/dashen-team-overview/image`：返回 `image/png`，第一排队友，第二排对手。
- 请求：`{"base64":"<导出器输出的字符串>"}`。
- Base64 解码格式：`{"version":2,"players":[{"battletag":"玩家#1234","team_type":"teammate"},{"battletag":"对手#5678","team_type":"enemy"}]}`。

接受 1–24 人，完整 ID 必须唯一，队伍仅接受 `teammate` / `enemy`。不接受无队伍标记的旧 ID 数组。仅展示导出器包含的玩家，未被导出的好友或自己不会补入。

概览显示玩家头像、总游玩时间、本赛季四职责段位、竞技常用前三英雄（按 `gameTime` 排序；竞技无记录时回退快速并注明来源），以及英雄省级榜单，例如“源氏 · 广东省12强”。图片展示最靠前的两条省级记录，JSON `leaderboards` 保留全部。上榜接口失败显示“省榜暂不可用”，不冒充未上榜；单个玩家失败保留错误卡片，响应 `partial=true`。头像加载失败使用昵称首字占位。

JSON 返回 `teams.teammate` 和 `teams.enemy`；每人含 `battletag`、`team_type`、`status`、`season`、`avatar_url`、`total_playtime_hours`、`hero_source`、`heroes`、`ranks`、`leaderboards`、`leaderboard_status`。`total_playtime_hours` 单位小时，缺失时为 `null`；`heroes[].game_time` 单位秒。仅图片请求下载头像，与省榜查询并行，头像请求限时 3 秒。每次请求最多并发查询三名玩家，每名限时 45 秒。段位和省榜沿用既有大神接口，图片沿用历史段位资源和字体。

双方概览默认额外查询上一赛季段位，与头像及省榜并行，补查限时 10 秒，失败不影响当前资料。按职责仅填补当前缺失的段位，保留 `is_history` 和 `history_season`，图片在对应职责下标注来源赛季；不回退常用英雄。对手使用 5 像素外框，按补齐后四职责的最高已知段位着色：青铜棕、白银银、黄金金、白金青、翡翠绿、钻石蓝、大师紫、宗师橙、英杰红；未知为灰色。这是段位提示，不是胜率预测。

每名玩家的 `recent_stats.quick` / `recent_stats.competitive` 分别统计快速和竞技最近最多 24 场，按 `beginTs` 倒序、`matchId` 去重，当前赛季不足时尝试上一赛季。两个模式并行补充分页，各限时 10 秒，不请求对局详情。字段包括 `sample_size`（实际场数）、`known_results`、`win_rate`（百分比）、`streak`（连胜正数、连败负数、平局为零）、`incomplete`。胜率为胜场 / 已知结果场数（包含平局）；未知结果不算胜负且中断连胜推断，最新结果未知时 `streak=null`。无战绩显示 `—`，部分读取失败保留已获取样本并在场数后标 `*`。连胜连败最多统计到这 24 场。胜率颜色分界为 45%、55%、70%；连胜或连败达到 5 场加深提示色。

离线验证：`python validation/test_team_overview.py`。测试包含 Base64 校验、分队、英雄排序、上一赛季补齐与失败降级、边框段位顺序、战绩分页/去重/胜率/连胜连败、部分失败、并发限制、HTTP JSON/PNG/400 响应和示例图片渲染，不代表真实账号数据已验证。
## 守望人格卡（生涯人格测试，暂时隐藏）

查询页和自动路由入口仍隐藏，以下接口用于内部开发验证。

`POST /api/v2/career-personality` 返回可解释 JSON；追加 `/image` 返回 PNG。

```json
{"player":"Player#12345","mode":"quick","xcxtoken":"<XCXTOKEN>"}
```

`player` 支持九位数字 ID 或完整战网名称。省略 `season`、传空值或 `total` 时使用小程序生涯累计，需要 `xcxtoken`，支持 `quick`、`competitive`、`stadium_quick`、`stadium_competitive`。F1 构建 155905 覆盖 55 位英雄。

本赛季卡使用大神的快速或竞技预设职责统计，无需小程序票据。请求示例如下。

```json
{"player":"Player#12345","mode":"competitive","season":"current"}
```

赛季查询支持 `quick` 和 `competitive`，无记录返回 404。暂不支持历史赛季、开放或 6v6。`scope=season` 时，`source_scope` 给出所选赛季、模式和队列。`season_pool.groups` 保留全部英雄按出场秒数汇总的打法占比，每位英雄只计入一类。`season_pool.direction` 给出总体倾向，`season_pool.examples` 列出至多三位代表，`heroes[].season_style` 提供 F1 依据和本赛季实战数据。赛季满 10 小时可出称号，单英雄满 2 小时可参与实战判定。主打法明确时，实战特征或已登记双英雄组合需覆盖主打法且占全季过半。多种打法轮换时，至少两种职责的达标英雄各占全季至少 20%，合计超过 50%，可触发组合称号 `mixed_playstyle`。实际触发来源见 `season_pool.title_source`，各项依据见 `season_pool.mixed_playstyle.votes`。

本赛季保留每 10 分钟原值和至少 5 场的场均特色数据 `heroes[].specialties[].per_game`。技能占比使用同英雄同单位分母，重合指标优先按原始每 10 分钟值判定。场均换算的事件率须通过同英雄场次、时长和共有指标校验，记录在 `per_ten_from_games`。生涯雷达和跨赛季样本不参加赛季判定。

默认返回一张 `card` 主卡，展示称号、台词、打法概括和关键数据。可选 `view=detail` 查看单英雄精简详情，`view=full` 合并两张图。单独传 `hero` 时默认查看该英雄详情，支持中文名、别名或英文标识。选择英雄不改变主称号。JSON 保留完整分析。指定英雄没有正时长记录返回 404。单独查看回声生涯详情的图片请求体如下。

```json
{"player":"Player#12345","mode":"quick","hero":"echo","view":"detail","xcxtoken":"<XCXTOKEN>"}
```

#### 生涯累计字段

`heroes[].specialties` 给出英雄特色数据、F1 来源、每 10 分钟、累计和单场最佳。小程序的同英雄中位数与前 20% 线在 `statistics`，个人其他同职责英雄的时长加权均值在 `other_role_mean`。`sample_mean` 使用本地匿名混合模式、赛季和段位的同英雄记录，不能代表全服。出场时长中位数满 3 分钟、至少 2 条记录才显示样本均值，至少 5 条且均值大于零才计算相对差异。

`combat` 包含实战副称号、目标时间、职责雷达、按英雄时长加权的表现和样本覆盖信息。`dimensions.mechanics` 给出六类 F1 机制覆盖及移除最常用英雄后的变化。缺失数据不按零处理。

`persona.title` 为实战与英雄池共同决定的主称号。`persona.playstyle` 记录触发条件、代表英雄、证据和投票。英雄时长满 5 小时才参与实战判定，结合对同英雄中位数的相对表现、技能记录、目标时间和收尾占比。缺乏明确倾向时回退到英雄池称号。胜率和 KDA 不决定称号。

判定完成后，`persona.explanation` 返回主卡的判定依据类型、时长背景、称号解释和示例英雄。主卡最多展示两位实际影响称号的英雄，逐英雄的依据在 `persona.playstyle.votes[].evidence`。同英雄对照同时显示个人每 10 分钟数据和相对中位数的差异。`persona.explanation.details` 在按英雄实战判定时按英雄名给出最多两项补充数据，包含 `key`、`label`、`value` 和 `unit`，只用于展示。按职责雷达判定时只展示职责整体数据。

`persona.pool_match` 保留原英雄池结果。`persona.score` 和 `persona.evidence` 仍对应职责、子职责、F1 武器及技能匹配，`persona.f1` 给出构建号与标签覆盖率。`persona.bonus` 是可选彩蛋，`persona.alternate` 在排除最常用英雄后重新判定。票据仅通过请求体传入。

完整口径与维护说明见 [生涯人格模块](src/modules/career_personality/README.md)。


### 大神数据图片与投票身份元数据

`POST /api/v2/dashen-profile` 支持可选 `render: true`，同时传原有 `mode`（`quick` / `competitive`）。返回 `ok: true` 和 `replies`，顺序为 `meta_type: ds_profile_player` 的元数据、base64 图片。元数据 `data.bnet_id` 为本次实际查询玩家的数字 ID，`data.name` 为当前战网名。用于 NB 端在图片发送后展示持久化评价投票，不能以名字作为投票主键。不传 `render` 时保留原有 JSON 格式；原 `/image` 接口不变。投票存储和回调在 NB 端完成。
