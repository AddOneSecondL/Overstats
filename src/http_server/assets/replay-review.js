// Tactical review. Display names stay inside the replay page.
// A server can pick up new static files before its Python routes are reloaded.
// Keep existing clip reports available until it can serve the timeline module.
let createReviewTrack;
const node = (tag, cls, text) => {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text != null) el.textContent = text;
  return el;
};
const button = (cls, text, click) => {
  const el = node("button", cls, text);
  el.type = "button";
  el.onclick = click;
  return el;
};
const slot = alias => Number(alias?.slice(1)) || 0;
const fmt = value => value == null ? "未记录" : Number(value.toFixed(2));
const evIndex = id => /^EV\d+$/.test(id) ? Number(id.slice(2)) : -1;
const byTime = (a, b) => (a.tick ?? -1) - (b.tick ?? -1);
const scopes = { global: "整局", personal: "个人", local: "片段" };
const tokens = n => n == null ? "—" : Number(n).toLocaleString("zh-CN");

export function createReview(ctx) {
  const dialog = node("dialog");
  dialog.id = "replayReviewSheet";
  dialog.setAttribute("aria-labelledby", "rrTitle");
  // Only a static template is used here. All model and replay text is inserted via textContent.
  dialog.innerHTML = `
    <div class="rr-head">
      <div class="rr-mark" aria-hidden="true"><svg viewBox="0 0 24 24" width="23" height="23" fill="currentColor">
        <path d="m10 3 2.3 6.7L19 12l-6.7 2.3L10 21l-2.3-6.7L1 12l6.7-2.3zM19 0l1.2 3.8L24 5l-3.8 1.2L19 10l-1.2-3.8L14 5l3.8-1.2z"/></svg></div>
      <h2 id="rrTitle">AI 复盘</h2><span class="rr-map"></span>
      <span class="rr-model"></span>
      <button class="rr-viewMode" type="button" hidden>看原文</button>
      <button class="rr-aiOpen" type="button" aria-haspopup="dialog">AI 设置</button>
      <button type="button" class="rr-close" aria-label="关闭复盘" title="关闭复盘 (Esc)">×</button>
    </div>
    <div class="rr-scroll">
      <div class="rr-tools">
        <div class="rr-switch" role="group" aria-label="复盘范围">
          <button type="button" data-scope="global">整局</button><button type="button" data-scope="personal">个人</button><button type="button" data-scope="local">当前片段</button>
        </div>
        <select class="rr-focus" aria-label="重点分析玩家"></select>
        <select class="rr-role" aria-label="复盘英雄" hidden></select>
        <div class="rr-when"></div>
        <div class="rr-samples" role="group" aria-label="其他复盘"></div>
      </div>
      <div class="rr-body" aria-live="polite"></div>
    </div>
    <div class="rr-foot">
      <div class="rr-footText"><button class="rr-bill" type="button" aria-haspopup="dialog" hidden></button>
        <span class="rr-note"></span></div>
      <button type="button" class="rr-generate" hidden></button>
    </div>`;
  document.body.append(dialog);
  const get = selector => dialog.querySelector(selector);
  const body = get(".rr-body"), focus = get(".rr-focus"), generate = get(".rr-generate");
  const model = get(".rr-model"), note = get(".rr-note"), samples = get(".rr-samples");
  const bill = get(".rr-bill");
  const viewMode=get(".rr-viewMode");
  const scroll = get(".rr-scroll"), when = get(".rr-when");
  const tabs = [...dialog.querySelectorAll("[data-scope]")];
  const active = new Map();
  let scope, tick, player, info, report, track, requestId = 0;
  let selectedHero = "", remembered, initialHero = ctx.initialHero;
  let original=false;
  const roles = get(".rr-role");
  const duration = ticks => {
    const s = Math.round(ticks * ctx.ms / 1000);
    return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  };
  const clock = t => ctx.time(t).slice(0, 5);
  const phase = t => ctx.rounds.findIndex(([a,b]) => t >= a && t <= b);
  const hero = (alias, at) => alias ? ctx.hero(slot(alias), at) || alias : "";
  const identity = (alias, at) => alias ? alias[0] + " 方" + hero(alias, at) : "";
  const fits = () => ctx.fitOverlay(dialog);
  const key = () => JSON.stringify([info?.revision,scope,...(scope==="global"?[]:[scope === "local" ? tick : selectedHero, player])]);
  const here = () => { tick = ctx.tick(); player = ctx.selected() || 0; };
  const switchTo = (value, at, who = 0, example = false, role = "") => {
    scope = value;
    if (scope === "personal") {
      tick = Number.isInteger(at) ? at : ctx.tick();
      const saved = info?.samples.find(s => s.hero != null && ctx.roster.has(s.player));
      player = [who, ctx.selected(), remembered?.player, saved?.player, ...ctx.roster.keys()]
        .find(p => ctx.roster.has(p)) || 0;
      const preferred = who ? role : initialHero || (player === remembered?.player ? remembered.hero :
        player === saved?.player ? saved.hero : ctx.selected() ? ctx.hero(player, tick) : "");
      initialHero = "";
      selectedHero = ctx.roster.get(player)?.some(r => r.hero === preferred) ? preferred : "";
    } else if (Number.isInteger(at)) { tick = at; player = who; }
    else here();
    load(false, example);
  };
  get(".rr-map").textContent = ctx.map;
  get(".rr-close").onclick = () => dialog.close();
  function refreshAI({changed,totals}){
    if(!info)return;
    if(changed) {
      info=null;
      if(dialog.open)load();
    } else if(totals) {
      info.totals=totals;
      drawBill();
    }
  }
  async function openSettings(tab) {
    try {
      const {openReplayAI}=await import("./replay-ai.js");
      await openReplayAI({code:ctx.code,tab,fit:ctx.fitOverlay,onChange:refreshAI});
    } catch {note.textContent="设置模块载入失败，请检查本机网页服务并刷新。"}
  }
  get(".rr-aiOpen").onclick=()=>openSettings("settings");
  function presentReport(raw){
    viewMode.hidden=!raw?.guide;
    viewMode.textContent=original?"看简明版":"看原文";
    viewMode.title=original?"看结合回放整理的简明版，不请求模型":"查看模型原回答和逐帧数据，不请求模型";
    const brief=!!raw?.guide&&!original;
    dialog.dataset.reading=brief?"brief":"full";
    if(!brief)return raw;
    const findings=raw.guide.cards.map(({index,...copy})=>({
      ...raw.findings[index], ...copy, has_title:true, missing:[], other_explanations:[]
    }));
    const summary={...raw.guide.summary,priority_tick:raw.summary?.priority_tick,
      compare_tick:raw.summary?.compare_tick,evidence_ids:raw.summary?.evidence_ids||[]};
    return {...raw,brief:true,findings,summary};
  }
  viewMode.onclick=()=>{
    if(!info?.report?.guide)return;
    const at=track?.selected?.();
    track?.destroy();
    track=null;
    original=!original;
    report=presentReport(info.report);
    scroll.scrollTop=0;
    updateTools();
    if(scope!=="local"&&info.timeline)renderTrack(at);
    else renderReport(at);
    refreshFooter();
  };
  bill.onclick=()=>openSettings("tokens");
  tabs.forEach(tab => tab.onclick = () => switchTo(tab.dataset.scope));
  focus.onchange = () => { player = Number(focus.value); selectedHero = ""; load(); };
  roles.onchange = () => { selectedHero = roles.value; load(); };
  generate.onclick = () => load(true);
  dialog.addEventListener("close", () => { requestId++; });
  dialog.addEventListener("click", e => {
    if (e.target !== dialog) return;
    const r = dialog.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) dialog.close();
  });

  function show() {
    ctx.pause();
    if (!dialog.open) {
      const frame = window.frameElement;
      if (frame && !document.fullscreenElement) {
        const box = frame.getBoundingClientRect();
        if (box.top > parent.innerHeight * .15 || box.bottom < parent.innerHeight * .8)
          frame.scrollIntoView({block: "start", behavior: "instant"});
      }
      const events = new AbortController();
      for (const event of ["resize","scroll"])
        parent.addEventListener(event, fits, {passive:true, signal:events.signal});
      dialog.addEventListener("close", () => events.abort(), {once:true});
      window.addEventListener("pagehide", () => events.abort(), {once:true, signal:events.signal});
      fits();
      dialog.showModal();
    }
  }
  function open(next, who) {
    show();
    if (next === "personal" && ctx.roster.has(who))
      switchTo(next, null, who, false, ctx.hero(who, ctx.tick()) || "");
    else switchTo(next);
  }

  function updateTools() {
    for (const tab of tabs) tab.setAttribute("aria-pressed", String(scope === tab.dataset.scope));
    const clip = scope === "local";
    const personal = scope === "personal";
    dialog.dataset.scope = scope;
    focus.hidden = !clip && !personal;
    roles.hidden = !personal;
    if (clip) {
      focus.replaceChildren(new Option("自动聚焦", "0"));
      for (const p of ctx.ids) {
        const role = ctx.hero(p, tick);
        focus.add(new Option([ctx.team(p) + " 方", role, ctx.name(p)].filter(Boolean).join(" · "), String(p)));
      }
      focus.value = String(player);
      const i = phase(tick);
      when.textContent = (i >= 0 ? "第 " + (i + 1) + " 回合 · " : "") + ctx.time(tick);
    } else if (personal) {
      focus.replaceChildren();
      for (const side of ["A", "B"]) {
        const group = node("optgroup");
        group.label = side + " 队";
        for (const [p, used] of ctx.roster) if (ctx.team(p) === side) {
          const heroes = used.map(row => row.hero).join(" / ");
          const opt = new Option(side + " · " + ctx.name(p) + (p===player ? "" : "　" + heroes), String(p));
          opt.title = heroes;
          group.append(opt);
        }
        if (group.children.length) focus.append(group);
      }
      focus.value = String(player);
      roles.replaceChildren(new Option("全部英雄", ""));
      // Server periods bridge small gaps in the position stream. Only show
      // durations from this player's own timeline after the lookup completes.
      const used = slot(info?.timeline?.player) === player ? info.timeline.heroes : ctx.roster.get(player);
      for (const {hero, ticks} of used || []) {
        roles.add(new Option(ticks ? hero + " · " + duration(ticks) : hero, hero));
      }
      roles.value = selectedHero;
      when.textContent = "整局出场";
    } else when.textContent = ctx.rounds.length + " 回合";
    samples.replaceChildren();
    const clips = (info?.samples || []).filter(s => s.tick != null).sort(byTime);
    if (scope === "global" && report?.source === "api" && info.samples.some(s => s.tick == null && s.hero == null))
      samples.append(button("rr-sample","整局试跑",() => switchTo("global", null, 0, true)));
    for (const sample of (info?.samples || []).filter(s => s.hero != null)) {
      const chip = button("rr-sample rr-personalSample", (sample.hero || ctx.name(sample.player)) + " · 个人试跑",
        () => switchTo("personal", null, sample.player, true, sample.hero));
      chip.title = ctx.name(sample.player) + " · " + sample.model;
      chip.setAttribute("aria-pressed", String(personal && sample.player === player && sample.hero === selectedHero && report?.source === "evaluation"));
      samples.append(chip);
    }
    if (personal) return;
    if (!clips.length) return;
    if(clips.length===1&&clip&&clips[0].saved&&report?.source==="saved")return;
    samples.append(node("span", "", clips.some(s=>s.saved)?"已保存片段":"试跑片段"));
    for (const sample of clips) {
      const chip = button("rr-sample", clock(sample.tick), () => switchTo("local", sample.tick, sample.player, true));
      chip.title = sample.model + " · " + ctx.time(sample.tick);
      chip.setAttribute("aria-pressed", String(clip && sample.tick === tick && sample.player === player && ["evaluation","saved"].includes(report?.source)));
      samples.append(chip);
    }
  }

  async function request(analyse, example = false) {
    const payload = {code:ctx.code, action:analyse ? "analyse" : "status", scope};
    if (example) payload.example = true;
    if (ctx.preview) payload.preview = ctx.preview;
    if (scope === "local") Object.assign(payload, {tick, player});
    if (scope === "personal") Object.assign(payload, {player, hero:selectedHero});
    if (analyse && info?.revision) payload.revision = info.revision;
    if (analyse && report) payload.refresh = true;
    const response = await fetch("/ui/replays/review", {
      method:"POST", headers:{"Content-Type":"application/json"}, cache:"no-store",
      signal:AbortSignal.timeout(analyse ? 170000 : 20000), body:JSON.stringify(payload),
    });
    const data = await response.json().catch(() => null);
    if (scope === "personal" && response.status === 400 && data?.message === "复盘请求无效，请刷新页面。")
      throw Error("当前网页服务还未支持个人复盘，请重启 Overstats 网页服务后刷新。");
    if (!data?.ok || !response.ok) {
      const error=Error(data?.message || "无法读取复盘数据，请刷新页面并检查本机服务。");
      error.usage=data?.usage;
      error.stale=response.status===409;
      throw error;
    }
    return data;
  }

  function message(title, detail, busy = false) {
    const box = node("div", "rr-message");
    if (busy) box.append(node("div","rr-spinner"));
    box.append(node("strong","",title),node("p","",detail));
    body.replaceChildren(box);
    return box;
  }

  function drawBill(failed) {
    const u=failed || report?.usage;
    const pieces=[];
    const saved=info?.cached||info?.shared;
    if(u){
      if(saved && !failed)pieces.push((info.shared?"合并请求":report?.source==="saved"?"已保存":"命中缓存")+" · 本次新增 0");
      if(u.total!=null){
        pieces.push((failed?"本次请求":saved?"原报告":"本次")+(u.source==="estimated"?"估算 ":" ")+tokens(u.total)+" Token");
        if((!report?.brief||!saved||failed)&&(u.input!=null||u.output!=null))pieces.push("输入 "+tokens(u.input)+" / 输出 "+tokens(u.output));
      }else pieces.push("未取得用量");
    } else if(report?.source==="evaluation")pieces.push("离线试跑 · 本次 0 Token");
    if(info?.estimate!=null&&(!u||saved)&&info.canAnalyse!==false)
      pieces.push((report?"再生成预计输入":"预计输入")+" ≈ "+tokens(info.estimate));
    const total=info?.totals?.match;
    if(total&&(!report?.brief||total.total>0&&total.total!==u?.total))
      pieces.push("本局 "+(total.estimates?"≈ ":"")+tokens(total.total));
    pieces.push("Token 用量 ›");
    bill.textContent=pieces.join("　");
    bill.title="查看输入、输出、缓存、推理和累计用量";
    if (report?.brief && u && saved && !failed) {
      bill.title=pieces.join(" · ");
      bill.textContent="本次新增 0 Token" + (u.total!=null?"　原报告 "+(u.source==="estimated"?"约 ":"")+tokens(u.total):"") + "　Token 用量 ›";
    }
    bill.hidden=false;
  }

  function refreshFooter() {
    drawBill();
    generate.hidden = !info?.ready || info.canAnalyse === false;
    generate.textContent = ["api","saved"].includes(report?.source) ? "重新生成" : "生成" + scopes[scope] + "复盘";
    generate.title = info?.estimate==null ? "" : "预计发送约 "+tokens(info.estimate)+" 个输入 Token";
    if (info?.canAnalyse === false) {
      note.textContent = info.unavailable || "有效记录较少，暂时只能查看本机时间轴。";
    } else if (info?.ready) {
      note.textContent = "生成时仅向 " + info.model + " 发送匿名战术记录。" +
        (report?.usage?.warning||info.totals?.error||"");
    } else {
      note.textContent = info?.profileError || "在右上角「AI 设置」单独配置回放模型，即可生成新点评。";
    }
  }

  async function load(analyse = false, example = false) {
    const id = ++requestId, cacheKey = key();
    track?.destroy();
    track = null;
    if (scope === "personal") remembered = {player, hero:selectedHero};
    if (!analyse) report = null;
    viewMode.hidden=true;
    updateTools();
    scroll.scrollTop = 0;
    generate.hidden = true;
    bill.hidden = true;
    model.textContent = "";
    note.textContent = "仅在本机读取回放。";
    if (scope === "personal" && !player) {
      message("没有可复盘的出场记录", "这条回放没有可定位到玩家和英雄的回合内数据。");
      return;
    }
    if (scope === "local" && phase(tick) < 0) {
      const box = message("播放位置在回合外", "选择要回看的回合，或在时间轴中定位到交战时刻。");
      ctx.rounds.forEach(([start], i) => box.append(button("rr-link","第 " + (i+1) + " 回合 · " + clock(start),
        () => seek(start))));
      return;
    }
    let pending = !example && active.get(cacheKey);
    if (analyse && !pending) {
      pending = request(true).finally(() => active.delete(cacheKey));
      active.set(cacheKey, pending);
    }
    message(pending ? "正在生成" + scopes[scope] + "复盘" : "正在核对回放证据",
      pending ? "分析完成后会校验每条引用，关闭面板不影响生成。" : ctx.map + " · " +
        (scope === "local" ? ctx.time(tick) : scope === "personal" ? selectedHero || "全部英雄" : "整局"), true);
    if (pending) note.textContent = "已提交匿名复盘请求。";
    try {
      const data = await (pending || request(false, example));
      if (!dialog.open || requestId !== id) return;
      info = data;
      original=false;
      report = presentReport(info.report);
      if (scope !== "local" && info.timeline && !createReviewTrack) {
        try { ({createReviewTrack} = await import("./replay-review-track.js")); }
        catch { throw Error("复盘时间轴未能加载，请检查本机网页服务版本并刷新。"); }
        if (!dialog.open || requestId !== id) return;
      }
      updateTools();
      refreshFooter();
      if (scope !== "local" && info.timeline) {
        renderTrack();
        if (info.pending) {
          const pendingNote = node("div", "rr-warning", "这份复盘正在生成。");
          pendingNote.append(button("rr-link","刷新状态", () => load()));
          body.prepend(pendingNote);
          generate.hidden = true;
        }
      } else if (report) {
        renderReport();
      } else if (info.pending) {
        message("这份复盘正在生成", "请稍后再查看已有结果。")
          .append(button("rr-link", "刷新状态", () => load()));
      } else {
        model.textContent = info.model || "接口未配置";
        const detail = scope === "global" ? "选取各回合的减员、大招标记和目标记录，定位值得回看的关键片段。" :
          "从当前帧向前取 8 秒、向后取 5 秒，在同一回合内核对位置、技能与血量。";
        const box = message(scopes[scope] + "尚未生成复盘", detail);
        if (!info.ready) box.append(node("p", "", info.samples.length ?
          "可选上方已有的试跑片段。生成新报告需先配置本页的回放 AI。" :
          "在本页「AI 设置」填写接口地址、密钥和模型，保存后立即生效。"));
      }
    } catch (err) {
      if (requestId !== id || !dialog.open) return;
      const warning = err.name === "TimeoutError" ? "等待时间过长，请稍后再查看。" : err.message;
      if (analyse && (report || info?.timeline)) {
        viewMode.hidden=!report?.guide;
        if (scope !== "local" && info.timeline && createReviewTrack) renderTrack();
        else renderReport();
        body.prepend(node("p", "rr-warning", "此次生成失败，已保留之前的内容。" + warning));
      } else message("暂时无法复盘", warning).append(button("rr-link","重新读取状态", () => load()));
      refreshFooter();
      if (!analyse) generate.hidden = true;
      if (err.usage) {
        drawBill(err.usage);
        const latest=await request(false).catch(()=>null);
        if (latest && info && requestId===id) {info.totals=latest.totals; drawBill(err.usage)}
      }
      if(err.stale && requestId===id) {
        generate.hidden=true;
        body.prepend(button("rr-link","更新 AI 配置状态",()=>load()));
      }
    }
  }

  function seek(at, evidenceId, point = null, target, until = null) {
    if (dialog.open) track?.pin(at,undefined,until);
    dialog.close();
    const index = evIndex(report?.evidence[evidenceId]?.value?.event || evidenceId || "");
    const follow = scope === "personal" ? player : target ?? (scope === "global" ? 0 : player || undefined);
    ctx.seek(at, index, follow, point);
    if (until!=null) ctx.playUntil?.(until);
    const frame = window.frameElement;
    if (frame && !document.fullscreenElement) {
      frame.scrollIntoView({block:"start",behavior:"instant"});
      const nav = parent.document.querySelector(".sidebar")?.getBoundingClientRect();
      const box = frame.getBoundingClientRect();
      if (nav && nav.right > box.left + box.width / 2 && nav.bottom > box.top)
        parent.scrollBy({top:box.top - nav.bottom, behavior:"instant"});
    }
  }

  function playback(at,onSeek,period,point,follow){
    const group=node("div","rr-playback");
    const still=button("rr-seek",report?.brief?"看这一刻 "+clock(at):"定位 "+ctx.time(at),onSeek);
    still.title="跳到 "+ctx.time(at)+" 并暂停";
    group.append(still);
    const round=ctx.rounds.find(([a,b])=>a<=at&&at<=b);
    if(!ctx.playUntil||!round)return group;
    const start=Math.max(round[0],period?.[0]??ctx.lo,at-Math.round(4000/ctx.ms));
    const end=Math.min(round[1],period?.[1]??ctx.hi,at+Math.round(6000/ctx.ms));
    if((end-start)*ctx.ms>=1000){
      const replay=button("rr-rewatch","▶ 看前后 "+Math.round((end-start)*ctx.ms/1000)+" 秒",
        ()=>seek(start,null,point,follow,end));
      replay.title=ctx.time(start)+" 至 "+ctx.time(end)+" · 播放后自动暂停";
      group.append(replay);
    }
    return group;
  }

  function coaching(detail,entry,title){
    detail.append(node("h3","rr-heading",title));
    const group=node("div","rr-choices");
    for(const [key,caption,copy] of [
      ["observed",report?.brief?"刚才":"当时局势",entry.observed],
      ["impact",report?.brief?"为什么":"关键判断",entry.impact],
      ["tip",report?.brief?"下次":entry.verdict==="明星球"?"怎么复现":"下次怎么打",entry.alternative]
    ]){
      if(!copy)continue;
      const row=node("div","rr-"+key);
      row.append(node("strong","",caption),node("span","",copy));
      group.append(row);
    }
    detail.append(group);
    if(entry.other_explanations.length||entry.missing.length){
      const limits=node("details","rr-limits");
      limits.append(node("summary","","判断有哪些限制"));
      if(entry.other_explanations.length)limits.append(node("p","",entry.other_explanations.join(" ")));
      if(entry.missing.length)limits.append(node("p","","还需确认 · "+entry.missing.join("、")));
      detail.append(limits);
    }
  }

  function renderTrack(at) {
    model.textContent = report ? report.model + (report.source === "evaluation" ? " · 试跑" : info.cached ? " · 缓存" : "") :
      info.ready ? info.model : "本机时间轴";
    track = createReviewTrack({
      ctx, node, button, body, when, scroll, scope, report, timeline:info.timeline,
      player, selectedHero, duration, portrait, keyframes, evidenceList, seek, show, coaching, playback,
      focusAt:at??(scope === "personal" ? tick : ctx.tick()),
      person:(p,hero,at) => switchTo("personal",at,p,false,hero || ""),
      clipButton:at => {
        const demo = info.samples.find(s => s.tick === at && (scope !== "personal" || !s.player || s.player === player));
        if (demo) return button("rr-deeper", demo.saved?"查看已保存的片段 →":"查看这段的试跑报告 →", () => switchTo("local", at, demo.player, true));
        if (info.ready) return button("rr-deeper", "分析当前片段 →", () => switchTo("local", at, scope === "personal" ? player : 0));
      }
    });
  }

  function describe(row) {
    const v = row.value, at = row.tick;
    const a = identity(row.player_id, at), b = identity(row.target_id, at);
    const pair = [a, b].filter(Boolean).join(" → ");
    switch (row.metric) {
      case "personal.frame": return [v.hero, v.label, v.hp == null ? "" : fmt(v.hp)+" 血",
        v.energy == null ? "" : fmt(v.energy)+"% 大招", v.xyz ? "高度 " + fmt(v.xyz[1])+" m" : "",
        v.near?.length ? "附近 " + v.near.join("，") : "",
        v.objective ? v.objective[0]+" "+v.objective[1]+v.objective[2] : ""]
        .filter(Boolean).join(" · ").replace(/([AB])\d{2,3}(?=[^\d])/g, "$1 方");
      case "source.inventory":
        return "第 " + row.round_id.slice(1) + " 回合 · " + v.death_links + " 个阵亡关联，" + v.ult_marks + " 个开大标记";
      case "source.coverage": return "数据覆盖 · " + v.slots + " 个玩家槽位";
      case "objective.state": return v.stage + " · " + fmt(v.progress) + " " + v.unit;
      case "combat.hit":
        return [pair, v.label, v.amount == null ? "" : fmt(v.amount) + " 伤害", v.death_ref == null ? "" : "关联阵亡"].filter(Boolean).join(" · ");
      case "hp.sample": return a + " · 血量 " + fmt(v.hp) + (v.max_hp == null ? "" : " / " + fmt(v.max_hp));
      case "ult.mark": return a + " · 大招标记";
      case "ult.charge": return a + " · 大招能量 " + fmt(v.pct) + "%";
      case "ability.action": return a + " · " + v.label + " · 动作";
      case "ability.timer": return a + " · " + v.label + " · 冷却计时";
      case "combat.health_gain": return pair + " · 生命净增 " + fmt(v.delta);
      case "position.sample":
        return a + " · X " + fmt(v.x) + "  Y " + fmt(v.y) + "  Z " + fmt(v.z) + (v.dead ? " · 阵亡" : "");
      default: return [pair, row.metric].filter(Boolean).join(" · ");
    }
  }

  function evidenceList(ids, label) {
    const details = node("details","rr-evidence");
    details.append(node("summary", "", label + " · " + ids.length));
    for (const row of ids.map(id => report.evidence[id]).sort(byTime)) {
      const entry = row.tick == null ? node("div", "rr-record") : button("rr-record", "", () => seek(row.tick, row.id));
      entry.title = row.id + (row.tick == null ? "" : " · 跳到第 " + row.tick + " 帧");
      entry.append(node("span","rr-mono",row.tick == null ? "回合记录" : ctx.time(row.tick)),
        node("span","",describe(row)), node("span","rr-code",row.id));
      details.append(entry);
    }
    return details;
  }

  function portrait(alias, at, known) {
    const role = known || hero(alias, at);
    if (!role || role === alias) return null;
    const img = node("img","rr-portrait rr-team-" + alias[0]);
    img.alt = "";
    img.onerror = () => img.remove();
    img.src = ctx.portrait(role);
    return img;
  }

  function keyframes(entry) {
    const rows = entry.evidence_ids.map(id => report.evidence[id]).sort(byTime);
    const hits = rows.filter(r => r.metric === "combat.hit" && r.value.death_ref != null && r.target_id);
    const hp = rows.filter(r => r.metric === "hp.sample" && r.value.hp != null);
    const health = hp.length >= 2 && hp.every(r => r.player_id === hp[0].player_id);
    const points = health ? hp : hits;
    if (points.length < 2) return null;
    const strip = node("div","rr-frames");
    const label = node("span","rr-framesLabel");
    if (health) {
      const first = hp[0], image = portrait(first.player_id, first.tick);
      if (image) label.append(image);
      label.append(node("span","",hero(first.player_id, first.tick) + " 血量"));
    } else label.textContent = "关联阵亡";
    strip.append(label);
    const chain = node("div","rr-chain");
    const max = hp[0]?.value.max_hp;
    const bars = max && hp.every(r => r.value.hp <= max && (r.value.max_hp == null || r.value.max_hp === max));
    for (const row of points) {
      const step = button("rr-step","",() => seek(row.tick,row.id));
      if (health) {
        const amount = row.value.hp;
        step.append(node("strong",amount ? "" : "rr-zero", fmt(amount)));
        if (bars) {
          const bar = node("span","rr-bar");
          bar.style.setProperty("--rr-fill", (amount / max * 100) + "%");
          step.append(bar);
        }
      } else {
        const who = row.target_id, role = row.value.target_hero || hero(who, row.tick);
        const image = portrait(who, row.tick, role);
        if (image) step.append(image);
        step.append(node("span","",role));
      }
      step.title = ctx.time(row.tick) + " · " + describe(row);
      step.setAttribute("aria-label","回看 " + step.title);
      chain.append(step);
    }
    strip.append(chain);
    return strip;
  }

  function storySteps(steps,who){
    const line=node("div","rr-storySteps");
    line.setAttribute("role","group");
    line.setAttribute("aria-label","动作顺序，点击回看");
    for(const [i,step] of steps.entries()){
      if(i)line.append(node("span","rr-stepArrow","→"));
      const b=button("rr-storyStep","",()=>seek(step.tick,step.id,null,who));
      b.append(node("strong","",step.label),node("span","rr-mono",ctx.time(step.tick)));
      b.title="在 "+ctx.time(step.tick)+" 暂停";
      line.append(b);
    }
    return line;
  }

  function renderReport(preferredAt) {
    const simple=report.brief&&scope==="local";
    model.textContent = report.model + (report.source === "evaluation" ? " · 试跑" :
      report.source==="saved"?" · 已保存":info.cached ? " · 已生成" : "");
    const clip = report.window;
    when.textContent = clip ? clock(clip.start_tick) + " – " + clock(clip.end_tick) + (simple?"":" · " + report.count + " 条证据") :
      report.rounds + " 回合 · " + report.count + " 条证据";
    if(simple&&!report.findings.length){
      const box=message("这段没看清你的动作","这份回答讲的是其他人。换一段有你出手的回放，更容易看出下一次该怎么打。");
      box.append(button("rr-link","看完整回答",()=>viewMode.click()));
      return;
    }
    const intro = node("div", "rr-intro");
    if (!simple&&report.summary) {
      const {headline, takeaway, evidence_ids} = report.summary;
      intro.append(node("h3", "", headline), node("p", "", takeaway), evidenceList(evidence_ids,"摘要依据"));
    } else {
      intro.append(node("h3", "", scopes[scope] + "复盘 · " + report.findings.length + " 个观察"));
    }
    const layout = node("div", "rr-layout");
    const nav = node("div", "rr-index"), detail = node("div", "rr-detail");
    nav.setAttribute("role","group");
    nav.setAttribute("aria-label","关键时刻");
    const findings = report.findings;
    // Local findings share a short window. Keep its original focus when
    // returning from a seek, even after a preview has finished playing.
    const dock=node("div","rr-dock");
    dock.dataset.tone="ai";
    let activeIndex=0;
    const go=i=>{
      const entry=findings[i];
      if(entry?.tick==null)return;
      if(i!==activeIndex)select(i);
      const ev=entry.evidence_ids.find(id=>evIndex(id)>=0&&report.evidence[id].tick===entry.tick);
      seek(entry.tick,ev,null,player||slot(entry.player_id)||undefined);
    };
    const prev=button("","‹",()=>go(activeIndex-1)),next=button("","›",()=>go(activeIndex+1));
    const dockTime=button("rr-mono","",()=>go(activeIndex));
    const reopen=button("rr-read","",()=>{show();select(activeIndex,true)});
    const hide=button("rr-hide","×",()=>{dock.hidden=true});
    prev.setAttribute("aria-label","上一条片段点评");
    next.setAttribute("aria-label","下一条片段点评");
    hide.setAttribute("aria-label","隐藏片段导航");
    dock.setAttribute("role","group");
    dock.setAttribute("aria-label","片段点评导航");
    dock.append(node("b","",scopes[scope]+"复盘"),prev,next,dockTime,reopen,hide);
    dock.hidden=true;
    track={
      selected:()=>findings[activeIndex]?.tick,
      pin(){
        if(!dock.isConnected)document.querySelector("main>header")?.after(dock);
        dock.hidden=false;
      },
      update(){},
      destroy(){dock.remove()}
    };
    const items = [];
    function select(index, scrollTo = false) {
      activeIndex=index;
      items.forEach((btn, i) => btn.setAttribute("aria-pressed", String(i === index)));
      const entry = findings[index], at = entry.tick;
      prev.disabled=findings[index-1]?.tick==null;
      next.disabled=findings[index+1]?.tick==null;
      dockTime.textContent=at==null?"整局":ctx.time(at);
      dockTime.disabled=at==null;
      reopen.textContent=entry.title;
      reopen.title="返回片段点评 · "+entry.title;
      const head = node("div", "rr-detailHead");
      const context = node("div","rr-context");
      if(simple){
        const who=report.guide.viewer||entry.player_id;
        const face=who&&portrait(who,at);
        if(face)context.append(face);
        context.append(node("strong","",who&&at!=null?ctx.hero(slot(who),at)||"这次配合":"这次配合"));
        if(at!=null&&phase(at)>=0)context.append(node("span","","第 "+(phase(at)+1)+" 回合"));
      }else{
        context.append(node("span", "rr-verdict", entry.verdict === "事实" ? "记录还原" : entry.verdict));
        if (at != null && phase(at) >= 0) context.append(node("span","","第 " + (phase(at)+1) + " 回合"));
      }
      if (!simple&&entry.player_id) {
        const alias = entry.player_id;
        const actor = node("span","rr-team-" + alias[0], identity(alias, at ?? tick));
        actor.title = ctx.name(slot(alias));
        context.append(actor);
      }
      head.append(context);
      if (at != null) {
        head.append(playback(at,()=>go(index),clip?[clip.start_tick,clip.end_tick]:null,null,
          player||slot(entry.player_id)||undefined));
      }
      detail.replaceChildren(head);
      coaching(detail,entry,entry.title);
      if(simple){
        if(entry.steps?.length>1){
          detail.append(node("div","rr-storyLabel","按回放整理 · 点一个动作回看"),
            storySteps(entry.steps,player||slot(report.guide.viewer)||undefined));
        }
      }else{
        const strip = keyframes(entry);
        if (strip) detail.append(strip);
        detail.append(evidenceList(entry.evidence_ids, "逐帧依据"));
      }
      if (scope === "global" && at != null) {
        const exists = info.samples.some(s => s.tick === at);
        if (exists || info.ready) detail.append(button("rr-deeper", exists ? "查看这段的局部复盘  →" : "选择这段进行局部复盘  →",
          () => switchTo("local", at, 0, exists && report.source === "evaluation")));
      }
      if(scrollTo){
        const delta=detail.getBoundingClientRect().top-scroll.getBoundingClientRect().top;
        if(dialog.clientWidth<700||delta<0||scroll.clientHeight-delta<280)
          scroll.scrollTop+=delta-10;
      }
    }
    for (const [i, entry] of findings.entries()) {
      const btn = button("rr-indexItem","", () => select(i, true));
      const who = entry.player_id || entry.contributors[0];
      const role = who ? identity(who, entry.tick ?? tick) : null;
      const side = entry.tick == null ? "" : "第 " + (phase(entry.tick) + 1) + " 回合";
      const label = entry.tick == null ? "整局" : ctx.time(entry.tick).slice(0, scope === "local" ? 9 : 5);
      btn.title = [label,role || side,entry.title].filter(Boolean).join(" · ");
      const card=node("div","rr-clipCard");
      const time=button("rr-mono rr-clipTime",label,()=>go(i));
      time.disabled=entry.tick==null;
      time.title="跳转 "+label;
      time.setAttribute("aria-label",time.title);
      const top = node("div","rr-indexTop");
      const face = who && portrait(who, entry.tick ?? tick);
      if (face) top.append(face);
      top.append(time,node("span","",role||side));
      btn.append(node("strong","",entry.title));
      card.append(top,btn);
      items.push(btn);
      nav.append(card);
    }
    layout.append(nav, detail);
    const caveats = node("details","rr-coverage");
    caveats.append(node("summary","", "分析范围与限制"),
      node("p","","引用已匹配到本次回放。模型对决策的解读仍需回看确认。开大标记、阵亡关联和冷却读数无法单独证明团战胜负或个人责任。"));
    if (report.blocked.length) caveats.append(node("p","", "当前证据不足，暂不分析 " + report.blocked.join("、") + "。"));
    if(simple){
      detail.classList.add("rr-story");
      body.replaceChildren(detail);
    }else body.replaceChildren(intro, layout, caveats);
    const cited = new Set(report.summary?.evidence_ids);
    const weight = entry => entry.evidence_ids.filter(id => cited.has(id)).length;
    const first = findings.reduce((best, f, i) => weight(f) > weight(findings[best]) ? i : best, 0);
    const restore=preferredAt==null?-1:findings.findIndex(f=>f.tick===preferredAt);
    select(restore>=0?restore:first);
  }
  return {open,refreshAI,update:at => track?.update(at)};
}
