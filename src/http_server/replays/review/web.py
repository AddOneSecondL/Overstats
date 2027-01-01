"""Build the same evidence request for the web API and for offline model evaluation."""
from __future__ import annotations

from bisect import bisect_right
import hashlib
import json

from .analysis import TOPICS, check_answer, prepare
from .coach import coach_messages
from .overview import Track, fight_notes
from .personal import PERSONAL, personal_job, personal_report
from .plain import reading_guide
from .schema import GLOBAL, require, shape
from .tactical import _aliases, _events, fact, packet_from_data


def _focus(data, aliases, tick, player, lo, hi):
    """A selected slot wins. In auto mode, prefer a nearby death link, then a hit or a cast."""
    chosen = [aliases[player]] if player else []
    best = None
    for event in data["events"]:
        t, kind, p, q = event[:4]
        if not lo <= t <= hi or (player and player not in (p, q)) or p not in aliases:
            continue
        distance = abs(t - tick)
        linked = kind == "d" and event[8] is not None and distance * data["tick_ms"] <= 3000
        order = (0 if linked else 1 if kind in ("d", "u") else 2, distance, t)
        if best is None or order < best[0]:
            best = order, (p, q)
    if best:
        for slot in best[1]:
            if slot in aliases and aliases[slot] not in chosen:
                chosen.append(aliases[slot])
    return chosen


def _objective(objective, rounds, ticks, global_view):
    # Expose the existing timeline's own readings at their original ticks.
    # Do not infer a winner, a push team's identity or which player contested.
    if objective["kind"] != "escort":
        return
    track = objective.get("track", [])
    capture = objective.get("capture") or []
    for i, phase in enumerate(rounds):
        lo, hi = phase["start_tick"], phase["end_tick"]
        cap = capture[i] if i < len(capture) else []
        completed = cap[-1][0] if cap and cap[-1][1] == 100 else None
        frames = {t for t in ticks if lo <= t <= hi}
        if global_view:
            frames.add(hi)
            if completed is not None:
                frames.add(completed)
        seen = set()
        for tick in sorted(frames):
            cart = completed is not None and tick > completed
            series = track if cart else cap
            j = bisect_right(series, tick, key=lambda row: row[0]) - 1
            if j < 0:
                continue
            t, value = series[j][:2]
            if t in seen or not lo <= t <= hi or (cart and t < completed):
                continue
            seen.add(t)
            yield fact(f"O{t}", "objective.state",
                       {"stage": "运载目标位置" if cart else "A 点占领", "progress": value,
                        "unit": "m" if cart else "%"}, round_id=phase["id"], tick=t)


def web_job(data, raw_positions=None, record=None, *, scope=GLOBAL, tick=None, player=0, hero=""):
    """Whole match, selected player stints, or one round-bounded clip at the user's playhead."""
    if scope == PERSONAL:
        require(tick is None, "个人整局不接受片段时刻")
        return personal_job(data, raw_positions, player, hero)
    require(not hero, "仅个人复盘支持筛选英雄")
    require(scope in (GLOBAL, "local"), "复盘范围无效")
    global_view = scope == GLOBAL
    options = {}
    if not global_view:
        aliases = _aliases(data)
        require(not player or player in aliases, "该玩家不在本场回放中")
        require(type(tick) is int, "请选择时间帧")
        phase = next(((a, b) for a, b in data["objective"]["rounds"] if a <= tick <= b), None)
        require(phase, "请先将播放位置移到一个回合内")
        ms = data["tick_ms"]
        lo, hi = max(phase[0], tick - round(8000 / ms)), min(phase[1], tick + round(5000 / ms))
        focus = _focus(data, aliases, tick, player, lo, hi)
        snapshots = {max(lo, tick - round(delta / ms)) for delta in (3000, 1000)}
        snapshots.add(min(hi, tick + 1))
        options = dict(clip=(lo, hi), focus=focus, focus_tick=tick, snapshots=snapshots)
    packet = packet_from_data(data, raw_positions=raw_positions, record=record, include_markers=global_view,
                              match_id="M01", **options)
    match = packet["match"]
    if global_view:
        rows = packet["global_facts"]
        rounds = match["rounds"]
        ticks = {r["tick"] for r in rows if "tick" in r}
    else:
        window = packet["windows"][0]
        rows, rounds = window["facts"], match["rounds"]
        # Include surrounding casts without taking in everyone's health and charge series.
        known = {r["id"] for r in rows}
        duration = round(2000 / ms)
        for row in _events(data, aliases, max(lo, tick - duration), min(hi, tick + duration), ()):
            if row["id"] not in known and row["metric"] in ("ability.action", "ability.timer", "ult.mark"):
                rows.append(row)
        ticks = {lo, tick, hi}
    for entry in _objective(data["objective"], rounds, ticks, global_view):
        if global_view or lo <= entry["tick"] <= hi:
            rows.append(entry)
    rows.sort(key=lambda row: (row.get("tick", -1), row["id"]))
    # An opaque id derived solely from the anonymous evidence also separates
    # clips of the same match and identical time ranges from different matches.
    match["id"] = "M" + hashlib.sha256(json.dumps(packet, sort_keys=True, ensure_ascii=False,
                                                 allow_nan=False).encode()).hexdigest()[:16]
    job = prepare(packet, GLOBAL if global_view else "C01")
    if global_view and raw_positions is not None:
        job.timeline = {"battles": Track(data, raw_positions).battles()}
    return job


def web_messages(job, *, legacy=False):
    if legacy:
        return historical_messages(job, legacy=True)
    return coach_messages(job)


def historical_messages(job, *, legacy=False):
    """Only for checking saved reports produced before the plain-language UI."""
    messages = job.messages()
    if job.scope == PERSONAL:
        return messages
    instructions = """网页端会用 tick 做回看按钮。用短句对正在看录像的玩家说话，不抄表、不罗列帧号，不要在正文出现证据编号。用英雄名和阵营指明当事人，必要时补局内代号。每条 observed 只说可核对的现场，impact 说它为什么值得看，alternative 给出具体的回看或可尝试的操作。可列一个真正影响判断的其他解释。引用最少且足够的原始证据，每条最多 10 个。未提供的事实留空，不用套话凑数。
每项都要有 topic、verdict、player_id、tick、contributors、observed、impact、other_explanations、alternative、missing、evidence_ids。数组可用 []，player_id 可用 null，不能把英雄名写进代号字段。
这是二维战术回放。能看时序、血条、人物移动和技能标记，没有语音、准星、第一视角、精确视野和障碍物信息。不要建议用户做网页里没有的操作。建议要让玩家知道下次遇到相似局面先看什么、再做什么。涉及假设时用条件句，缺少依据时只给可操作的回看方法。伤害标签不一定等于技能命中，优先使用“记录关联”表达不确定性。
网页额外允许在最外层加一个 summary 对象，包含 headline（20 字以内）、takeaway（80 字以内）和 evidence_ids（选 2 至 8 个下方 findings 也确实引用的证据编号）。用它提炼最值得记住的一条战术取舍。请尽量给出 summary。"""
    if job.scope == GLOBAL:
        instructions += """
整局优先每回合各一条 round_trace，再补一到两条不重复的 ult_trace_global，合计 3 至 5 条为宜。round_trace 必须含该回合 CNT_R1 或对应回合计数和 EV。按出现顺序回看，串起两个阶段。summary 要覆盖各回合的共同点或差别。这里只提供回合内有关联阵亡的伤害和开大标记，目标为抽样，不凭缺行判断无人行动。未知攻守归属时不要猜。coverage 只有遇到重要缺陷时再单列。"""
    else:
        instructions += """
局部挑 2 至 4 个最值得讨论的点，先重建 focus_tick 附近最关键的一次交互，再看站位或技能时机。优先围绕 focus_players 首位，周边玩家只有部分快照和动作。仅依据当时能够看到的证据给建议，不能把没采样到的能力当作没用。"""
    if job.scope == GLOBAL and job.timeline and not legacy:
        notes = fight_notes(job.timeline["battles"])
        if notes:
            payload = json.loads(messages[1]["content"])
            payload["engagements"] = notes
            richer = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            if len(richer.encode()) <= 120000:
                messages[1]["content"] = richer
                instructions += """
engagements 逐行是 [回合序号,起帧,末帧,交战区域,最早可见的掉人EV列表,起帧存活且能量满的局内代号,[[开大EV,该英雄首次满能量帧或null]],起止目标读数]。这是按附近伤害交换与减员间隔估算的交锋，可能拆分或合并。先掉只指区间内最早关联阵亡，不等于先手、过错或输团。重复的大招标记按同一人同英雄0.9秒内合并。结合交战位置、双方首次掉人后的交换、谁在人数变化前后交大、是否有可留资源和目标变化，给出可复用的决策与替代。引用仍只能来自 facts 中同回合的真实证据，不能用估算边界当作关键帧。"""
    if not legacy:
        instructions += """
网页优先展示你的判断。每条 finding 额外允许且建议有一个 title，写成一句能直接照做的战术判断，在 22 字内点明人和选择。不使用“回合关键片段”等分类名。用玩家口语，每条最多保留两个真正改变决定的数字，伤害、血量取整，引用和时间会由界面自动显示。
让没看原录像的人也能看懂。observed 写清哪方的谁在什么信号下做了什么，结果如何。impact 要解释为何这个选择值或不值，指出机会窗口或代价。alternative 给出下一次看见这个信号，先做的具体动作、交给谁处理、什么时候停手。做得好的要写复现条件。把没把握的视线、沟通、技能是否可用写成条件。
不要把“回看一下、核对是否、值得注意、看血条和路线”当成分析；不要写“某标记出现、记录关联、世界高度、净增读数”式的数据说明。证据不足宁可少一条。标题与结论必须受题目证据约束，不能把相关性写成因果。每一条建议都要在当时可实现。不要重复归纳同一事实。"""
    messages[0]["content"] += "\n" + instructions
    return messages


def web_report(job, answer):
    report = _verified_report(job, answer)
    report["guide"] = reading_guide(job, report)
    return report


def _verified_report(job, answer):
    """Reject references to other matches, players, clips or unsupported topics."""
    if job.scope == PERSONAL:
        return personal_report(job, answer)
    shape(answer, "match_id scope_id findings", "summary", where="网页复盘")
    rows = answer["findings"]
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), "点评列表无效")
    # Only the web UI supports a coach's title. Retain the strict, reusable
    # fact checker for all evidence and decisions, including their order.
    plain = [{"contributors": [], "other_explanations": [], "missing": [],
              **{k: v for k, v in row.items() if k != "title"}} for row in rows]
    checked = check_answer(job, dict(match_id=answer["match_id"], scope_id=answer["scope_id"], findings=plain))
    findings = checked["findings"]
    require(findings, "没有可回看的结论")
    citations = set()
    for item, raw in zip(findings, rows):
        require(len(item["evidence_ids"]) <= 10 and len(item["alternative"]) <= 500, "复盘条目过长")
        title = raw.get("title")
        require(title is None or isinstance(title, str) and 0 < len(title.strip()) <= 64, "点评标题无效")
        item["title"] = title.strip() if title else job.tasks[item["topic"]]["title"]
        item["has_title"] = bool(title)
        citations.update(item["evidence_ids"])
    summary = answer.get("summary")
    if summary is not None:
        shape(summary, "headline takeaway evidence_ids", where="摘要")
        for key, limit in (("headline", 40), ("takeaway", 180)):
            text = summary[key]
            require(isinstance(text, str) and 0 < len(text.strip()) <= limit, "复盘摘要长度无效")
        refs = summary["evidence_ids"]
        require(isinstance(refs, list) and 2 <= len(refs) <= 8 and all(isinstance(k, str) for k in refs)
                and len(set(refs)) == len(refs) and set(refs) <= citations, "摘要缺少已核对的引用")
    return {
        "scope": job.scope, "window": job.window, "summary": summary, "findings": findings,
        "evidence": {k: v for k, v in job.evidence.items() if k in citations},
        "count": len(job.evidence), "rounds": len(job.match["rounds"]),
        "blocked": [t["title"] for t in TOPICS[job.scope] if t["id"] in job.blocked],
    }
