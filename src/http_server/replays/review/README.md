# Overstats 战术回放复盘

这个目录将机器可核实的记录与需要上下文的判断分开。战术包和 v1 JSON 都可作为输入。生成模型消息、核对回答和串联两层报告可离线运行。网页请求由 [replay_review.py](../../replay_review.py) 处理，回放独立的 AI 配置、请求和用量记录由 [replay_ai.py](../../replay_ai.py) 管理。

## 网页端

通过本机的 `python run.py --web` 打开「回放数据」。已生成战术数据的回放可在顶部打开「AI 复盘」。战术播放器内点「复盘此处」会暂停并选取播放帧前 8 秒、后 5 秒，窗口不会跨回合。可以指定玩家，或自动聚焦附近的伤害双方。回看按钮、关联阵亡头像、血量读数和逐帧依据都可跳到对应帧。

在「回放数据 → 复盘 AI 设置」或报告右上角「AI 设置」填写兼容 Chat Completions 的接口地址、模型 ID 和密钥。可填以 `/v1` 结尾的基础地址或完整的 `/chat/completions` 地址。远程接口需使用 HTTPS。本机服务可用 HTTP，支持免密。保存立即生效，战绩锐评保留自己的配置。切换模型可留空密钥沿用旧值，更换地址需要重填。使用免密本机服务前可以先清除原配置。

设置和用量保存在本机服务的 `config/replay_ai/`，已排除在版本管理之外。Windows 通过当前用户的 DPAPI 加密保存配置，其他系统使用权限受限的文件。网页仅显示是否已保存密钥。浏览器关闭后配置仍有效。清除配置保留用量和录像。

打开面板和保存设置只请求本地状态。点击「测试连接」会发送一次短消息，计入累计用量。点击生成后，[web.py](web.py) 从现有数据构造匿名证据。模型收到局内代号、地图、时间与对应的回放记录，真实昵称、实例号及回放文件均不进入模型请求。已生成的接口结果仅在进程内保留最近 32 份。临时预览只在内存保留最近两份战术数据。

### 默认简明版

片段只讲一个值得记住的动作。选了玩家时优先看他在播放位置附近的决定，找不到与本人相关的点评时会提示换一段。整局和个人保留时间轴。先读「刚才」「为什么」「下次」，点「看这一刻」暂停，或点「看前后」播放。能确定多人配合的出手顺序时，片段下方会列出可以单独点击的动作。

[coach.py](coach.py) 用简短的教练提示替换命令行审查问题，将片段中的本人动作按时间排列，出手和命中分别处理。引用要求和事实校验仍然生效。[plain.py](plain.py) 在校验后为网页整理短版。部分旧回答的文字太长或容易误导时，会按回放中可核实的动作重新组织建议。看不准的判断保留不确定性。「看原文」可查看模型回答和逐帧依据。两个版本在页面内直接切换，不请求模型。

本地已有的旧样例按当时的请求摘要核对。附带原始用量回执的存档标记为「已保存」，只展示原用量，不重复记账。普通在线报告仍按上述内存策略保存。

### Token 用量

- 生成前显示本地估算的输入量。生成后优先显示服务商 `usage` 中的输入、输出和合计。缓存命中和推理明细已算在总量内。若只提供总量，无法确定的分项显示为「—」。
- 有回复但没有完整回执时，按数字、汉字、英文等文本特征本地估算并标注。缺少回复和用量的失败请求记为未知，排除在总量之外。服务商已计量但未通过引用校验的回复仍计入用量。
- 点报告页脚或「AI 设置 → Token 用量」查看本局、今天、累计与最近 16 次请求。连接测试归入今天和累计。重复打开缓存、查看试跑、合并相同的并发请求均不重复记账。「重新生成」会再次请求模型。
- 账本 `usage.sqlite3` 只保存时间、回放编号摘要、模型、范围、结果和用量。数字仅用于核对，实际费用以服务商账单为准。

带「试跑」标记的报告来自本地离线评估，查看时不依赖已配置的 AI 接口。使用 `save_evaluations` 写入同一回放目录的 `review-examples.json` 前会核对原始回答。读取时须匹配网页请求内容的摘要，并重新校验回答。模型输出可选顶层 `summary`，其中包含 `headline`、`takeaway` 和 `evidence_ids`，引用必须出现在详细结论里。验证约束覆盖证据、时刻、参与者和题目门槛。战术建议还需要人回看判断。

### 个人与整局时间轴

- 个人复盘可以在「AI 复盘 → 个人」选择玩家、全部英雄或一个实际用过的英雄。也能在战术播放器的角色状态栏点「个人复盘」，直接查看该玩家本局使用当前英雄的所有时段。换回同一英雄时按实际分段取证，不拼接两段之间的动作。
- 有报告时先读「AI 点评」，「先看」和「对照」可切换关键场面。个人摘要可用 `priority`、`compare` 指向两条点评的主帧。每条解释当时局势、关键判断、下次怎么打或怎么复现。其他解释和缺失信息折叠在「判断有哪些限制」内。
- 点左侧标题读点评，点左侧时间、右侧地图、定位按钮或逐帧依据跳转并暂停。「看前后」从关键帧前 4 秒播放到后 6 秒，按当前倍速自动停在片尾，受回合、片段和英雄出场范围限制。个人复盘自动跟随该玩家。播放器上方的箭头切换同一筛选中的时刻，点标题返回点评。进度条上方的圆点沿用当前筛选，相邻时刻过密时数字表示一组，连续点可切换。
- 整局页的「团战分布」按回合画出交锋中心。点编号展开双方减员、开大顺序和目标变化。A、B 颜色标记先发生关联阵亡的一方，双方同帧单列。开大后的减员不必然由该技能造成。满能量等待时间包含阵亡和赶路。
- [overview.py](overview.py) 只读现有战术数据。约 6 秒内、半径 18 米附近的受击位置需涉及双方各至少 2 人、总共至少 5 人，且至少 2 人受击。按交战间歇与减员节奏拆分，范围可能偏早、偏晚或拆并，不能当成胜负或责任判定。区域外的开大和减员列入零散交火。同一玩家同一英雄 0.9 秒内的开大标记在时间轴合并显示。不会改写原始事件顺序或编号。
- [personal.py](personal.py) 取本人时段、技能、生命、站位、附近友敌、目标和队友能量等匿名证据，分优先级从整局采样至多 265 帧。界面保留本地记录，模型只引用实际送入该次请求的帧。个人点评包含当时信号、决策代价、替代打法或复现条件，以及下局练习。过短且没有直接交互的出场仍可回看，生成按钮会隐藏。

个人状态查询使用原有本机 `POST /ui/replays/review`。下例中的玩家编号是本局槽位，留空英雄字符串表示该玩家的全部英雄。查询状态不会请求模型，只有显式选择生成才用 `analyse`。

```json
{"action":"status","code":"回放库编号","scope":"personal","player":9,"hero":"半藏"}
```

可通过 `/?replay=<回放库编号>&view=tactical&review=personal&follow=<槽位>&hero=<英雄名>&tick=<回放帧>#replay` 打开本机已有回放，英雄名须 URL 编码。整局选择 `review=global`。试跑报告 `save_personal_evaluation` 仅在本地写入，不会覆盖其他玩家、英雄、整局或片段的试跑。个人报告必须匹配本次范围标识，主时刻需属于本条逐帧依据，明星球需包含本人行动，大招运营需包含本人满能量或开大标记。

网页测试可用以下命令执行。

```powershell
python -X utf8 -m unittest src.http_server.replays.review.checks src.http_server.replays.review.web_checks src.http_server.replays.review.personal_checks src.http_server.replays.review.ai_checks src.http_server.replays.review.plain_checks
```

## 给统计开发会话

直接把下面这段交给下个会话。

> 请在 `src/http_server/replays/review/` 下接入机器统计。先读 `metrics.json`、`schema.py`、`tactical.py` 和本文。保持 v1 接口及既有十组读数，用独立模块将统计追加到 `global_facts` 和对应 `windows[].facts`。先完成下面 18 组 P0，完整团战用 kind=fight，手选片段保留 clip。每个统计保留来源帧，无法证明的字段留空。用本地旧包、v2 补位、控制多回合三类样本验证。不要代替 AI 下结论，不要调用外部模型。统计项真正可用并有回归验证后再更新 stage。

| 建议顺序 | 统计键 | 验收重点 |
|---|---|---|
| 1 · 先对齐人和时间 | `quality.samples`、`roster.period`、`round.result`、`objective.state` | 区分在场与名单。英雄换人和形态要分段，跨回合清空旧状态，攻守与结果须有依据。 |
| 2 · 还原行为 | `life.death`、`space.distance`、`ability.cast`、`ult.cycle` | 同一死亡引用只记一次。高度与水平距离分开。技能多段归一，首次观测满能与实际满能分开。 |
| 3 · 划分交锋 | `fight.interval`、`fight.balance`、`fight.first_loss`、`fight.swing` | 区分远程试探、开团投入、先抓单、独立团战与清场。保存首个有效减员及局势变化候选。 |
| 4 · 核对收益 | `objective.delta`、`fight.result`、`ult.bank` | 目标换点不能直接做差。团战结果和整局胜负分开。库存保留未知名单。 |
| 5 · 汇总整局 | `fight.record`、`life.summary`、`combat.summary` | 仅按实际参团、在场时间和可比机会统计，分队、分人、分英雄、分回合保留分母。 |

下一批为 20 组 P1 待统计。另有 6 组需补源，含加时时钟、血量分池、视野、掩体、支援可达性和技能机会。部分字段即使属于 P0 也会依赖后续材料，例如未确定复活、伤害参与或有效治疗归属时可以只输出有依据的列。**字段优先级表示用途，不能保证每包都有数据。** 同一个问题经常同时依赖几组统计，不要求凑齐所有组才开始分析。

## 文件与接口

- [metrics.json](metrics.json) 定义 54 组指标的稳定键、粒度、输出列及类型、来源、优先级、接入状态和计算口径。范围 `global` 包含队伍、玩家及回合汇总，`local` 对应一次交锋或切片，`both` 两层均可用。
- [topics.json](topics.json) 定义 15 个整局问题、18 个局部问题、最低证据条件、输出等级和每个问题的具体要求。额外开放的「回合关键片段」和「大招与减员时序」只还原原始记录。明星球、进场是否必要、是否存在更优操作交给模型提出候选。
- [tactical.py](tactical.py) 读取已有 `tactical.gz` 和可选 `positions.gz`。回合统计只描述记录数和去重的死亡关联数。手动时间窗仅导出局部证据，默认在起点、焦点、终点取全员坐标，可附加指定帧。指定重点玩家后，事件只保留施受方涉及这些玩家的行，血量和能量只保留重点玩家的原始读数。坐标保留周围所有有记录的槽位，未做载具相对坐标修正。
- [schema.py](schema.py) 约束输入。[analysis.py](analysis.py) 包含系统指令、证据门槛、消息生成及结果校验。[checks.py](checks.py) 用独立小样例覆盖契约，不依赖真实回放。

## 最短试跑

在包含 `run.py` 的 Overstats 项目根目录执行，以下帧号仅对应本机已导入的国王大道样例。仅有目标时间轴的回放无法生成战术分析。

```powershell
$mod = 'src.http_server.replays.review'
$games = @(Get-ChildItem -Path 'cache/replays/*/record.json' -File | Where-Object {
    $r = Get-Content -LiteralPath $_.FullName -Encoding utf8 -Raw | ConvertFrom-Json
    $r.map -eq '国王大道' -and $r.start -eq 1915 -and $r.end -eq 69680 -and
        (Test-Path -LiteralPath (Join-Path $_.DirectoryName 'tactical.gz'))
})
if ($games.Count -ne 1) { throw '请核对本地国王大道样本和帧范围' }
$folder = $games[0].DirectoryName
python -X utf8 -m $mod extract $folder --match-id KR01 --clip 23907 24565 --at 24315 --focus A04 A10 B09 --snapshots 24152 24171 -o output/review/packet.json
python -X utf8 -m $mod plan output/review/packet.json
python -X utf8 -m $mod plan output/review/packet.json --scope C01
python -X utf8 -m $mod request output/review/packet.json --scope C01 -o output/review/local_request.json
python -X utf8 -m $mod request output/review/packet.json -o output/review/global_request.json
python -X utf8 -m unittest src.http_server.replays.review.checks
```

不传 `--clip` 时只输出全局数据。CLI 单次创建一个手选窗口 C01。分团模块可向同一 packet 添加任意多个不同编号的窗口。窗口必须在单一回合之内。以动作前 5 秒、后 8 秒作为初始观察范围，再按机制和交战边界调整。时间换算使用本局 `tick_ms`，不要假定固定帧率。禁止将回合外记录自动归入上一团。

`plan` 给出当前证据可进入哪些问题、哪些被挡住及原因。`request` 只输出 `messages`，不会访问模型。接入方选择模型后，将其**原始 JSON 回答**放入 `local_answer.json`。以下命令的 `--local-answer` 可以重复使用，每个窗口一份原始回答。核对后的展示文件含额外字段，不能当作原始回答再次导入。

```powershell
python -X utf8 -m $mod check output/review/packet.json output/review/local_answer.json --scope C01 -o output/review/local_checked.json
python -X utf8 -m $mod request output/review/packet.json --local-answer output/review/local_answer.json -o output/review/global_request.json
python -X utf8 -m $mod check output/review/packet.json output/review/global_answer.json --local-answer output/review/local_answer.json -o output/review/global_checked.json
```

## 交付给模型之前

一局一个 packet。固定字段为 `version=1`、`match`、`global_facts` 和 `windows`。复用现有 `read_packet` 生成基础对象。完整包的 `coverage=complete` 只表示数据跨度覆盖全局，不保证所有统计完整。只有片段时设 `partial`，禁止据此做全局归因。

| 层级 | 必要信息 | 约定 |
|---|---|---|
| 对局 | id、map、mode、coverage、start_tick、end_tick、tick_ms、players、rounds | 全程使用匿名局号和 A04、B09 这类局内代号。可补数字 build 或双方 capacity。不要传 BattleTag、原始回放码、账号 ID 或聊天。 |
| 回合 | id、start_tick、end_tick | 帧号为原始整数，闭区间，按时间排序且互不重叠。秒数为帧差乘 tick_ms 再除 1000。 |
| 局部 | id、kind、round_id、start_tick、end_tick、focus_tick、focus_players、facts | kind 取 clip 或 fight。完整团战必须能重建开头。单局内窗口 id 唯一，不与回合号和 global 重名。 |
| 证据 | id、metric、quality、value | 本窗口内唯一。可附 player_id、target_id、team、round_id、tick。局部必填 tick。整局内按团汇总时附 window_id，便于把结果与局部归因对应。 |
| 证据主体 | player_id、target_id、team | 施加方放 player_id，受方放 target_id，状态采样放该玩家本人的 player_id。死亡事件须明示死者 target_id。队级统计填 team。 |
| 数据质量 | observed、derived、estimated、conflict | 对应观测、确定性计算、推算和冲突。后两类只能当线索。未知值用 null 或省略，整条未知就省略，零只表示真实的零。 |
| 数据类型 | int、num、str、bool、id、ids | int 为非负整数，num 为有限数字，id 为本局玩家，ids 为玩家代号数组。能量按 0 到 100，坐标按米，时长按秒，帧号以 tick 结尾。 |

`metrics.json` 的 fields 列出允许的 value 键，避免把未经检查的原始对象传给模型。一个统计键可以有多行，编号稳定指回原始记录。跨帧计算的代表帧用 tick，起止帧用对应字段。建议统计模块用证据编号把详细底稿存到本地索引。下面是样例中的一条实际伤害记录。

```json
{"id":"EV9555","metric":"combat.hit","tick":24271,"player_id":"B09","target_id":"A04","quality":"observed","value":{"amount":250,"label":"风","death_ref":null}}
```

## 复盘执行顺序

1. 统计模块先输出原始事实、确定性汇总及局部窗口。每个窗口单独调用 `prepare(packet, "C01")`，查看 `job.tasks` 和 `job.blocked`。
2. 仅将 `job.messages()` 交给选定模型。模型收到当前范围的统计和已经满足最低要求的问题。每条结论引用本层证据 id，回放可以按 tick 定位。缺少完整开头的片段不判谁开的整团、谁整团首死。
3. 调用 `check_answer(job, raw_answer)`。不认识的统计键、跨范围引用、伪造帧、输出越级和关键证据缺失都应报错。校验只检查结构、引用与部分一致性，无法证明自然语言的逻辑正确。输出只能是候选或待补证。
4. `prepare(packet, local_answers={"C01": raw_answer})` 生成整局任务。传入原始回答后会重新核对。局部候选按编号接入，待补证不会升级为整局依据。不汇总逐帧轨迹，也不把片段次数当作全局分母。重复失误只接受同一玩家至少两场不重叠的完整团战。最终仍要人工复核相同情境和实际可行选择。
5. 整局展示按目标与回合、关键团、资源运营、玩家职责、候选亮点与改进排序。局部展示按动作前条件、关键帧、收益与代价、共同贡献、反例、替代选择与复测排序。没有结论的任务留在 blocked 或 unanswered，不补排名。

### Python 接口

```python
import json
from pathlib import Path
from src.http_server.replays.review import prepare, run_review, validate_packet

packet = json.loads(Path("output/review/packet.json").read_text(encoding="utf8"))
# 此处由统计模块追加 global_facts 或各窗口 facts
validate_packet(packet)
job = prepare(packet, "C01")
print(list(job.tasks), job.blocked)
# 只有主动传入模型回调才会发生实际推理
# reports = run_review(packet, complete)
```

`complete(messages)` 是调用方提供的同步函数，返回已解析字典或一段纯 JSON。框架依次请求局部和整局，若整个任务没有任何可答问题则跳过。单次输入过大时会要求重新切片，不做静默截断。对外发送之前要确认自定义标签和局部回答已匿名化。

### 模型输出与回放定位

模型原文只含 match_id、scope_id 和 findings。scope_id 为 global 或指定窗口编号。以下是人工根据上述真实国王大道片段写的**格式示范**，没有调用外部模型。

```json
{
  "match_id": "KR01",
  "scope_id": "C01",
  "findings": [{
    "topic": "timeline",
    "verdict": "事实",
    "player_id": "B09",
    "tick": 24315,
    "contributors": [],
    "observed": "B09 对 A04 的三次命中分别记录 250、140 和 10 点伤害。",
    "impact": "最后一次有死亡关联，下一帧 A04 的生命读数为零。",
    "other_explanations": ["局部片段未排除队友此前创造机会。"],
    "alternative": "",
    "missing": ["要评选明星球还需要本团人数、资源或目标变化。"],
    "evidence_ids": ["EV9555", "EV9563", "EV9568", "H24316-A04-1205"]
  }]
}
```

每项用 topic 指定分析问题。verdict 按该问题的约定或写“待补证”。后者必须写 missing。训练建议要另外包含 `training.trigger`、`training.action` 和 `training.check`。检查后由程序补 finding_id、seconds、review_state、blocked 和 unanswered。点击局部判断跳转到原始 tick，整局可通过 F_窗口号_序号 关联回局部报告和证据。不要把模型给出的候选当成已确认结论。
