# Overstats 回放事件导出

适用于国服版本 `156318` 已下载的本地归档。输入文件夹中需要有 `manifest.json` 和清单列出的分段。导出过程离线运行，读取回放，不启动 OW，不改原始归档或网页缓存。六位分享码本身不能作为这个命令的输入。

## 运行

在包含 `src` 的 Overstats 项目目录里，使用项目 Python 环境。压缩分段需要 `zstandard`。示例中的文件夹名可替换为任意已保存的同版本回放。

```powershell
python -X utf8 -m src.http_server.replays.event_export -o ./replay-events ../research/ow_replay_lookup/local/F1MR8V
```

支持一次传入多个归档，`-j 3` 并行处理三局。默认拒绝覆盖。需要重新导出同一实例时添加 `--replace`。每局以实例号命名，先写临时 SQLite，再校验源数据、完整性和外键。校验通过后才发布。命令每局输出一行 JSON，其中 `verified` 是源分段回读计数，`issues` 是关联或索引异常。合并多局时用 `instance` 和局内编号共同定位事件。

在主会话中直接读取已经发布的数据库即可。若要接入 Python 流程，可使用以下函数。

```python
from pathlib import Path
from src.http_server.replays.event_export import read_archive, save

source = Path("../research/ow_replay_lookup/local/F1MR8V")
result = save(read_archive(source), Path("./new-events"), verify_from=source)
print(result["instance"], result["kinds"], result["issues"], result["verified"])
```

如需单独复核，调用 `event_check.verify(source, sqlite_path)`。校验器根据源分段重新取位，逐条比对原始载荷，同时核对时间轴记录及其关联。消息与源字节一致只能证明提取无误，无法单独证明标签或战术判断正确。

## 数据入口

| 表 | 作用 | 注意事项 |
|---|---|---|
| `events` | 逻辑事件、时间、双方、技能、数值、证据和关联 | 依 `ORDER BY tick,id` 排序。每次导出以当前文件里的 ID 为准 |
| `signals` | 通道 1 的事件消息及原始位串 | `event_id` 精确指向一条逻辑事件。同一事件可能有多个见证 |
| `timeline` | 通道 5 原始时间轴、参数与字节偏移 | `event_id` 对应 `events.id`，`id` 对应 `events.timeline_id` |
| `entities` | 屏障、召唤物、陷阱、传送面板等的生命周期 | `actor` 为局内实体。区分所有者、受保护者、附着实体和已在场对象 |
| `players` | 局内玩家编号和 A/B 队伍 | 没有导出账号或玩家姓名表。队伍标识不固定为攻守方 |
| `health` / `charge` | 生命、能量变化与关键帧样本 | 采样之间可能有换人、复活、复制或数据空档，不宜跨段插值 |
| `tracks` | 每人逐帧位置，zlib 压缩 | 读取示例见下方，坐标可能使用局部参考系 |
| `metadata` | JSON 格式的摘要、目标轨迹、地图、轮次、队伍快照、坐标原点、比例、屏障和分段描述 | `summary` 含版本与清单摘要，`objective` 保存地图模式数据 |

### 时间和字段

- `tick` 取自回放时钟，单位 16 毫秒。`ms = (tick - start) × 16`。回放起点和首回合开战时间可能不同。跨局只比较相对于相同起点的时长。
- `player` 多为发起者，`target` 多为受影响者。阵亡事件中 `player` 为击杀方，`target` 为阵亡者。对象受击可通过 `actor` 关联 `entities.actor`。设备损失中的 `target` 是设备所有者。
- `end_tick` 随类型变化。阵亡的结束表示返场，状态结束可能是估计值或观测窗口终点，对象结束表示移除。空值表示缺少结束依据或事件为瞬时事件。
- `detail` 和 `signals.fields` 是 JSON。可用 `json_extract` 读取。`detail.hit`、`death`、`return_event`、`launch`、`parent_volley`、`duplicate` 等都指向本局 `events.id`。其中 `death_index` 指向时间轴编号。
- `signals.part` 为从零开始的通道 1 分段序号。`byte_offset` 从分段解压后的记录头起算。`bit_offset` 从这条记录的帧体起算，`raw` 按低位在前重排，尾部多余高位补零。原始记录的玩家字段可能表示接收者。
- `tactical_id` 在本次解析中与网页战术数组相连。旧缓存可能经过不同的解析器或人工校准，跨版本不要直接沿用编号。

### 证据强度

| 值 | 含义 |
|---|---|
| `recorded` | 由时间轴、明确的通知或对象状态记录直接提供 |
| `matched` | 标识、数值、实体、游戏资源索引或时序条件相符 |
| `inferred` | 按时序或上下文推断，需留意证据和估计时长 |
| `partial` | 只确定类别或部分含义，保留原始编号，勿强行指定技能 |

`quality` 针对事件解释。即使一次击中得到匹配，暴击依据、受击位置、治疗归属和效果持续时间仍要分别检查。未解析出专名不等于丢失消息。遇到未支持的消息结构，严格导出会报告失败。

## 计数规则

- 通道 1 的 `action` 是发射动作，`object` 是对象运动或状态。关键帧重放和旁观者副本保存在 `signals`，不重复记作发射或伤害。同一帧同一接收者的真实多段命中仍各自保留。半藏分裂弹体通过 `parent_volley` 指向原箭。
- `weapon_effect` 为有匹配弹体的武器视觉特效。艾什的 `251C.003` 通过武器配置项 `EBF3.01C` 引用 `5293.01B`，第 39 号节点指向 `6296.003`。回放也必须观测到同一个关联弹体才作此分类。物件索引 `771F.0A5` 的本地化名称为瑰丽铅玫。这里没有推断玩家具体按了哪个键。旧战术数组保留原始 `a` 类别，做命中率统计时应按数据库的 `kind` 过滤。
- `2.0` 是受击侧信息，`2.1` 是位置反馈，`2.3` 是攻击侧反馈。算伤害时只累加目标类型允许的 `events.amount`。对同一事件的多条 `signals` 求和会重复。`object_damage` 是打到屏障等对象，`device_damage` 是设备打到人，`health_adjustment` 是额外生命值变化候选，`contact` 是零值接触。
- `2.5` 的 `protection` 保存零值保护反馈。不能从这些行计算吸收量。`entities.reported` 表示收到的命中反馈总和，未必等于屏障的实际减伤量。
- `2.7` 和 `2.8` 按目标和时间关联阵亡或设备损失。`contributions` 是参与信息，不能直接认作官方助攻。`death` 的 `hit` 连接最后一击。设备移除可能源于到期或换人，只有证据匹配才另记 `device_loss`。
- `2.9` 可能为重生、选角朝向初始化或普通朝向初始化。`2.11` 和 `2.12` 关联位置与视角切换。`2.19` 保存选角与清空。名单变化只精确到两次快照之间。
- 选角和回声退出复制到下一次关键帧之间，槽位可短暂保留旧模型。仅在新英雄与后续首个有效模型一致时补齐这段空档。`detail.hero_evidence` 与 `target_hero_evidence` 指向选角或复制事件和确认帧。离场、清空、再次选角、阵亡或回合结束都会截断验证。原始 `signals.hero` 仍保留当时的槽位信息。
- `hero_selection` 和 `spawn_reset` 的英雄为当次选择，`next_hero` 为后续可见模型，连续换人时可能不同。两次快照间的短暂选角只有在语音发出实体模型和槽位吻合时才会关联到对应语音。对象状态缺少角色位置时可通过同一玩家的实际发射追溯 `firing_hero`。清空英雄与名单变化允许没有英雄。
- `3.0` 和 `3.1` 保存语音触发。用 `.078` 触发编号和 `.06F` 行号校验，接收者副本归并。语音本身不足以证明施法成功或命中。
- 多个状态图可能共用触发器。末日铁拳的拳套充能和格挡反馈、布丽吉塔的屏障告急和失效、安娜的换弹提示均保留为 `voice`。美的 `3D7.078` 仅在同一玩家同一帧有急冻起点时标为急冻反馈。
- `ultimate` 是原始时间轴大招。`duplicate` 是回声复制区间。`duplicate_ultimate` 需要复制期间满能量及同一复制实体的实际发射。连发归在同一能量窗口。`duplicate_ultimate_cue` 只有满能量和配对语音证据，不能算作实际发射。
- `cooldown` 是可识别的冷却计时，可能从技能结束才开始。不要将每个冷却样本都当成施法。`perk` 由选择事件和后续快照确认。`buff`、`debuff` 中的估计截止时间写在 `detail.estimated_end`，提前解除、死亡和回合边界可能改变实际时长。
- `recovery` 和 `mixed_recovery` 保留生命净变化或多个候选来源。无法据此保证还原完整治疗量。未覆盖的同帧伤害、溢出治疗和护盾变化均可能影响数值。
- 美的急冻以 4 秒状态起点和 12 秒冷却首帧配对，允许提前结束。连续自身回血只有在至少三个样本数值和间隔吻合时才标注技能。冰墙按所有者和部署帧合并墙柱来关联冷却。未出现冷却的部署仍保留在 `entities`。末日铁拳的悍猛格挡保留 7 秒和 8 秒两种计时及对应的样本。
- `relocation` 若有 `local_before` 或 `coordinate_change`，禁止用前后向量差计算实际位移。其他位置样本同样要留意移动平台、传送、冲锋与阵亡。推车进入终点的事件有距离容差，原值和容差在 `detail` 中。
- 若 `endpoint_only` 为真，只有落点与同一时刻的友方传送面板吻合。若 `cooldown_confirmed` 为假，只有暗影步语音与位移的时序吻合。两类均为推断。位置缺失时可通过 `reference_hero` 检查切换通知中的角色模型。
- `position_source="creation_delta"` 表示在首个玩家关键帧之前，从切换引用的新实体创建记录和逐帧差分恢复位置。只有该实体后续绑定同一玩家、三帧坐标完整，且前后位置与同一对友方传送面板吻合时，才标为匹配的传送。`landing_position` 是切换当帧的坐标。此补充证据保存在事件里，不向原始轨迹填入插值。

## 查询示例

查看半藏的致死命中和随后返场。切换为 `d.target_hero='半藏'` 可查半藏本人阵亡。

```sql
SELECT round(d.ms/1000.0, 3) AS replay_s, d.player, d.target, d.target_hero,
       hit.label, hit.amount, back.kind AS return_kind,
       round((back.tick-d.tick)*0.016, 3) AS downtime_s
FROM events AS d
LEFT JOIN events AS hit ON hit.id=json_extract(d.detail,'$.hit')
LEFT JOIN events AS back ON back.id=json_extract(d.detail,'$.return_event')
WHERE d.kind='death' AND d.hero='半藏'
ORDER BY d.tick, d.id;
```

追查多段命中、发射或重复通知。将参数 `?` 绑定为本局事件编号。

```sql
SELECT e.kind, e.label, s.tag, s.role, s.part, s.byte_offset,
       s.bit_offset, s.bit_length, s.oid, s.fields
FROM events AS e JOIN signals AS s ON s.event_id=e.id
WHERE e.id=? ORDER BY s.id;
```

读取坐标前用实际的玩家和帧号替换下例的参数。坐标轴为 X、Y、Z，Y 为高度。返回的末两位标记分别是未激活和受控实体。

```python
import json, struct, zlib

def position(db, player, tick):
    meta = {k: json.loads(v) for k, v in db.execute(
        "SELECT key,value FROM metadata WHERE key IN ('origin','scale','heroes','summary')")}
    s = meta["summary"]
    if not s["start"] <= tick <= s["end"]:
        return None
    row = db.execute("SELECT packed_xyz FROM tracks WHERE player=?", (player,)).fetchone()
    if not row:
        return None
    raw = zlib.decompress(row[0])
    x, y, z, hero, flags = struct.unpack_from("<hhhBB", raw, (tick-s["start"])*8)
    if not hero:
        return None
    xyz = [v/meta["scale"]+o for v, o in zip((x, y, z), meta["origin"])]
    return xyz, meta["heroes"][hero], bool(flags & 1), bool(flags & 2)
```

## 复现与边界

游戏内资源索引仅用于识别 156318 的编号。标签来自技能配置 `.09E`、威能 `.134`、英雄与弹体 `.003`、状态图 `.01B`、触发器 `.078` 和语音行 `.06F`。表中覆盖 55 位英雄的 220 个威能条目和 55,691 组触发器与语音行。能验证语音编号属于该触发器，并不代表能解释每条未见过的触发器。

单元测试可在项目根目录运行 `python -m pytest -q src/http_server/replays/event_checks.py`。这套导出专门处理 156318 版本已观察的事件消息和可核对的状态字段。完整回读只覆盖导出的主通道事件位串和时间轴记录。它不能证明已理解每一项实体属性、每个按键或所有英雄技能。新增技能、其他地图和版本需要独立验证。

网页常规解析已经可以取得新增的冷却、威能、状态区间、屏障、召唤物、复活和复制形态字段。完整的原始消息及关联表通过离线 SQLite 提供，未自动重建旧的网页缓存。
