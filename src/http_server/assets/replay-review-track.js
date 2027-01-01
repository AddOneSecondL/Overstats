// The review uses replay ticks end to end. Nothing here mutates the combat event list.
const slot = id => Number(id?.slice(1)) || 0;
const byTick = (a,b) => a.tick - b.tick;
const style = {
  "明星球":"star", "失误":"risk", "转折":"turn", "配合":"skill", "站位":"space",
  "技能运营":"skill", "大招运营":"ult", finish:"star", death:"risk", ult:"ult",
  perk:"skill", pack:"space", ready:"ult", fight:"turn", isolated:"neutral",
  low:"risk", skill:"skill", appearance:"space",
};
const names = {finish:"最后一击", death:"阵亡", ult:"开大", ready:"满能量", perk:"威能", pack:"血包",
  low:"低血量", skill:"技能", appearance:"出场"};
const readable = s => s.replace(/([AB])\d{2,3}(?=[^\d])/g, "$1 方");
const durationBetween = (ctx, a, b) => Number(((b-a)*ctx.ms/1000).toFixed(1)) + " 秒";
const pct = (start, end, t) => Math.max(0, Math.min(100, (t-start) / Math.max(1,end-start)*100)) + "%";
const sideName = (id, hero) => (id ? id[0] + " 方" : "") + (hero || "未知英雄");
const countSide = (rows, key, side) => rows.filter(m => m[key]?.[0] === side).length;

function firstLoss(b) {
  return b.marks.filter(m => b.first.includes(m.id));
}
function openingSide(entry) {
  const sides = new Set(firstLoss(entry.fight).map(m=>m.target[0]));
  return sides.size>1 ? "both" : [...sides][0];
}
function opening(b) {
  const first = firstLoss(b);
  if (!first.length) return b.kind === "fight" ? "没有关联阵亡" : "零散交火";
  if (first.length > 1) return "同帧减员 · " + first.map(m => sideName(m.target, m.target_hero)).join("、");
  return sideName(first[0].target, first[0].target_hero) + "先掉";
}

function globalTitle(ctx,report,f,tick){
  if (f.has_title) return f.title;
  const rows=f.evidence_ids.map(id=>report.evidence[id]);
  if (f.topic==="ult_trace_global" && f.player_id) {
    const hero=ctx.hero(slot(f.player_id),tick);
    return sideName(f.player_id,hero)+"开大前后";
  }
  if (f.topic==="round_trace") {
    const losses=rows.filter(e=>e.metric==="combat.hit"&&e.value.death_ref!=null&&e.target_id).sort(byTick);
    const [one,two]=losses;
    if (one && two && one.target_id[0]===two.target_id[0] && one.value.target_hero && two.value.target_hero)
      return sideName(one.target_id,one.value.target_hero)+"、"+two.value.target_hero+"的阵亡时机";
  }
  return f.title;
}

function entries(ctx, timeline, report, personal) {
  const groups = timeline.battles || [];
  const notes = (report?.findings || []).map(f => {
    const tick = f.tick ?? f.evidence_ids.map(id => report.evidence[id]?.tick).find(t => t != null);
    const fight = groups.find(b => b.start <= tick && tick <= b.end);
    const label = personal ? f.verdict : f.topic === "ult_trace_global" ? "大招运营" : "整局点评";
    return {kind:"comment", tick:tick ?? ctx.rounds[0][0], noTime:tick == null, tag:label,
      title:personal?f.title:globalTitle(ctx,report,f,tick), tone:style[label] || "ai", fight, finding:f};
  });
  if (personal) {
    const records = [];
    for (const m of timeline.marks) {
      const prev = records.at(-1);
      if (m.kind === "finish" && prev?.kind === "finish" && (m.tick-prev.tick)*ctx.ms <= 1200 && prev.mark.hero === m.hero) {
        prev.hits.push(m);
        prev.title = m.hero + " · 连续击杀 " + prev.hits.length + " 人";
        continue;
      }
      records.push({kind:m.kind, tick:m.tick, title:readable(m.title), mark:m, hits:[m], tag:names[m.kind], tone:style[m.kind]});
    }
    for (const m of timeline.moments || []) {
      records.push({kind:m.kind,tick:m.tick,title:m.title,mark:m,hits:[m],tag:names[m.kind],tone:style[m.kind]});
    }
    return {notes, main:[...notes,...records].sort(byTick), ults:records.filter(m => ["ult","ready"].includes(m.kind))};
  }
  let n = 0;
  const ults = [];
  const waves = groups.map(b => {
    const fight = b.kind === "fight";
    const tag = fight ? "团战 " + String(++n).padStart(2,"0") : "零散";
    const title = fight ? opening(b) : b.marks[0].kind === "death" ?
      sideName(b.marks[0].target,b.marks[0].target_hero) + "阵亡" : sideName(b.marks[0].player,b.marks[0].hero) + "开大";
    for (const m of b.marks.filter(m => m.kind === "ult"))
      ults.push({kind:"ult", tick:m.tick, title:sideName(m.player,m.hero) + "开大", tag:"大招",
        mark:m, tone:"ult", fight:b, sub:m.ready != null ? "满能量后 " + durationBetween(ctx,m.ready,m.tick) : tag});
    return {kind:b.kind, tick:b.tick, tag, number:fight?n:0, title, sub:b.place, fight:b, tone:style[b.kind]};
  });
  return {notes, main:[...notes,...waves].sort(byTick), ults};
}

// Compact a crowded time range into one button per small group. Every frame
// remains directly addressable in the vertical list or by cycling its marker.
function ruler(ctx, node, button, entries, start, end, activate, compact = false) {
  const root = node("div", "rr-track" + (compact ? " rr-compact" : ""));
  root.setAttribute("role", "group");
  root.setAttribute("aria-label", compact ? "回放点评标记" : "复盘时间轴");
  for (const [a,b] of ctx.rounds) {
    if (b < start || a > end) continue;
    const band = node("div", "rr-roundBand");
    band.style.left = pct(start,end,a);
    band.style.right = pct(start,end,start+end-b);
    root.append(band);
  }
  const cursor = node("i","rr-cursor");
  const layer = node("div","rr-dots");
  root.append(cursor,layer);
  let selected = -1, dots = [], x0 = -1;
  function select(index) {
    selected = index;
    for (const dot of dots) dot.el.classList.toggle("chosen",dot.ids.includes(index));
  }
  function draw(width) {
    if (!width || Math.floor(width) === x0) return;
    x0 = Math.floor(width);
    dots = [];
    for (let i=0; i<entries.length; i++) {
      const entry = entries[i];
      if (entry.noTime) continue;
      const x = Math.max(8, Math.min(width-8, width*(entry.tick-start)/Math.max(end-start,1)));
      const prev = dots.at(-1);
      if (prev && x-prev.x < (compact ? 14 : 18)) prev.ids.push(i);
      else dots.push({ids:[i],x});
    }
    layer.replaceChildren();
    for (const d of dots) {
      const lead = entries[d.ids.find(i => entries[i].kind === "comment") ?? d.ids[0]];
      const el = d.el = button("rr-dot",d.ids.length > 1 ? String(d.ids.length) : "",() => {
        const i = d.ids[(d.ids.indexOf(selected)+1)%d.ids.length];
        activate(i);
      });
      el.dataset.tone = lead.tone;
      el.style.left = d.x + "px";
      el.title = d.ids.map(i => ctx.time(entries[i].tick) + " · " + entries[i].title).join("\n");
      el.setAttribute("aria-label","跳转 " + el.title + (d.ids.length>1 ? "，再次点击切换" : ""));
      layer.append(el);
    }
    select(selected);
  }
  const resize = new ResizeObserver(() => draw(root.clientWidth));
  resize.observe(root);
  return {root, select, update:t => { cursor.style.left = pct(start,end,t); }, destroy:()=>resize.disconnect()};
}

// Draw the actual replay map at a referenced frame, without moving the live camera.
function drawMap(ctx, canvas, t, center, actor) {
  const pos = actor ? ctx.pos(actor,t) : null;
  const origin = actor && pos ? [pos.x,pos.z] : center;
  if (!origin || !origin.every(Number.isFinite)) return false;
  const [cx,cz] = origin;
  const g = canvas.getContext("2d");
  const w=canvas.width=840,h=canvas.height=396,k=actor?15:11;
  const X=x=>w/2+(x-cx)*k, Y=z=>h/2+(z-cz)*k;
  g.fillStyle="#0a131f";g.fillRect(0,0,w,h);
  g.globalAlpha=.73;
  for(const layer of ctx.layers) {
    const [x,z,dx,dz]=layer.rect;
    if (X(x)>w || Y(z)>h || X(x+dx)<0 || Y(z+dz)<0) continue;
    if(layer.image?.naturalWidth)g.drawImage(layer.image,X(x),Y(z),dx*k,dz*k);
  }
  g.globalAlpha=1;
  if (!actor) {
    g.strokeStyle="#ffcb7a";g.lineWidth=4;g.setLineDash([10,6]);
    g.beginPath();g.arc(w/2,h/2,k*9,0,2*Math.PI);g.stroke();g.setLineDash([]);
  }
  const dots = ctx.lineup(t).map(p=>ctx.pos(p,t)).filter(a=>a&&(!(a.flags&1)||a.p===actor));
  dots.sort((a,b)=>Number(a.p===actor)-Number(b.p===actor)||a.y-b.y);
  const trail = actor && ctx.rounds.find(([a,b])=>t>=a&&t<=b);
  if (trail && pos) {
    let prev;
    g.strokeStyle="#ffe285";g.lineWidth=5;g.beginPath();
    for(let at=Math.max(trail[0],t-Math.round(3800/ctx.ms));at<=t;at+=Math.max(1,Math.round(80/ctx.ms))) {
      const a=ctx.pos(actor,at);
      if(!a||a.flags&1||a.hero!==pos.hero){prev=null;continue}
      if(!prev||Math.hypot(a.x-prev.x,a.z-prev.z)>4)g.moveTo(X(a.x),Y(a.z));
      else g.lineTo(X(a.x),Y(a.z));
      prev=a;
    }
    g.stroke();
  }
  for(const a of dots) {
    const x=X(a.x),y=Y(a.z),focus=a.p===actor,r=focus?36:24;
    if(x<-r||x>w+r||y<-r||y>h+r)continue;
    const color=ctx.colors[ctx.team(a.p)]||"#b6c9dc", face=ctx.face(a.hero);
    g.save();
    g.beginPath();g.arc(x,y,r,0,2*Math.PI);
    g.strokeStyle="#091525";g.lineWidth=11;g.stroke();
    g.strokeStyle=focus?"#fff":color;g.lineWidth=6;g.stroke();
    g.fillStyle=focus?color:"#1e3045";g.fill();g.clip();
    if(face?.naturalWidth)g.drawImage(face,x-r,y-r,2*r,2*r);
    else {g.fillStyle="#fff";g.font="bold 20px Microsoft YaHei";g.textAlign="center";g.fillText(a.hero.slice(0,2),x,y+7)}
    g.restore();
    if(focus){
      g.font="bold 20px Microsoft YaHei";g.textAlign="center";
      g.fillStyle="#08131de6";g.fillRect(x-63,y+r+7,126,32);
      g.fillStyle=color;g.fillText(a.hero,x,y+r+30)
    }
  }
  return true;
}

// Spread overlapping number badges, but keep a leader to the exact local
// centre. The world transform is shared with the tactical map and ignores names.
function plotPositions(ctx, board, rows, node, button, hover, choose) {
  const canvas=node("canvas"), ink=canvas.getContext("2d");
  board.replaceChildren(canvas);
  const xz=rows.map(e=>e.fight.point);
  const xs=xz.map(v=>v[0]), zs=xz.map(v=>v[1]);
  const bounds=[Math.min(...xs),Math.min(...zs),Math.max(...xs),Math.max(...zs)];
  const center=[(bounds[0]+bounds[2])/2,(bounds[1]+bounds[3])/2];
  const pins=rows.map(e=>{
    const el=button("rr-pin",String(e.number).padStart(2,"0"),()=>choose(e));
    el.dataset.first=openingSide(e)||"none";
    el.setAttribute("aria-label",e.tag+" · "+ctx.time(e.tick)+" · "+e.title);
    el.onmouseenter=el.onfocus=()=>hover(e);
    board.append(el);
    return el;
  });
  function render(){
    const w=board.clientWidth,h=board.clientHeight;
    if(!w||!h)return;
    const ratio=Math.min(devicePixelRatio||1,2);
    canvas.width=Math.round(w*ratio);canvas.height=Math.round(h*ratio);
    ink.setTransform(ratio,0,0,ratio,0,0);
    const zoom=Math.min(w/(bounds[2]-bounds[0]+41),h/(bounds[3]-bounds[1]+34));
    const X=x=>w/2+(x-center[0])*zoom, Z=z=>h/2+(z-center[1])*zoom;
    ink.globalAlpha=.78;
    for(const {image,rect} of ctx.layers){
      if(image?.naturalWidth)ink.drawImage(image,X(rect[0]),Z(rect[1]),rect[2]*zoom,rect[3]*zoom);
    }
    ink.globalAlpha=1;
    for(const pt of ctx.landmarks){
      const x=X(pt.x),y=Z(pt.z);
      if(x<10||y<10||x>w-10||y>h-10)continue;
      ink.save();ink.translate(x,y);ink.rotate(Math.PI/4);
      ink.fillStyle="#132234";ink.fillRect(-8,-8,16,16);
      ink.strokeStyle="#ffe198";ink.lineWidth=1.5;ink.strokeRect(-8,-8,16,16);
      ink.rotate(-Math.PI/4);ink.fillStyle="#ffe198";ink.textAlign="center";
      ink.font="bold 11px Segoe UI";ink.fillText(pt.id,0,4);ink.restore();
    }
    const used=[],spacing=pins[0].offsetWidth+3;
    for(const [i,el] of pins.entries()){
      const x0=X(xs[i]),y0=Z(zs[i]);
      let x=x0,y=y0;
      outer:for(let layer=0;layer<=12;layer++){
        const count=Math.max(1,layer*8);
        for(let angle=0;angle<count;angle++){
          const theta=angle*2*Math.PI/count-Math.PI/2;
          const nx=x0+Math.cos(theta)*layer*spacing,ny=y0+Math.sin(theta)*layer*spacing;
          if(nx<spacing/2||nx>w-spacing/2||ny<spacing/2||ny>h-spacing/2)continue;
          if(used.every(([a,b])=>Math.hypot(nx-a,ny-b)>=spacing-.1)){
            x=nx;y=ny;break outer;
          }
        }
      }
      used.push([x,y]);
      if(x!==x0||y!==y0){
        ink.beginPath();ink.moveTo(x0,y0);ink.lineTo(x,y);
        ink.strokeStyle="#091526";ink.lineWidth=3;ink.stroke();
        ink.strokeStyle="#ffeacc";ink.lineWidth=1;ink.stroke();
        ink.fillStyle="#ffeacc";ink.fillRect(x0-2,y0-2,4,4);
      }
      el.style.left=x+"px";el.style.top=y+"px";
    }
  }
  const resize=new ResizeObserver(render);
  resize.observe(board);
  render();
  return resize;
}

export function createReviewTrack(params) {
  const {ctx,node,button,body,when,scroll,scope,player,selectedHero,timeline,report,
    seek,portrait,evidenceList,keyframes,duration,clipButton,show,person,focusAt,coaching,playback} = params;
  const personal=scope==="personal", entriesByType=entries(ctx,timeline,report,personal);
  const {main,notes,ults}=entriesByType;
  const fights = main.filter(e=>e.kind==="fight");
  const openings = ["A","B","both"].map(side=>fights.filter(e=>openingSide(e)===side));
  const stats = timeline.counts||{};
  const intro=node("div","rr-intro rr-overview"), copy=node("div","rr-copy");
  const phases=timeline.periods||[];
  const start=personal?phases[0].start:ctx.rounds[0][0],end=personal?phases.at(-1).end:ctx.rounds.at(-1)[1];
  const clock=t=>ctx.time(t).slice(0,5);
  const matchTime=t=>ctx.time(t);
  const team=id=>id?"rr-team-"+id[0]:"";
  const actorLabel=personal?ctx.name(player) + " · " + (selectedHero||"全部英雄"):ctx.map;
  const count=personal?duration(phases.reduce((s,r)=>s+r.end-r.start+1,0)):ctx.rounds.length+" 回合";
  const summary=report?.summary;
  const cited=new Set(summary?.evidence_ids);
  const weight=e=>e.finding.evidence_ids.filter(k=>cited.has(k)).length;
  const ranked=notes.filter(e=>!e.noTime).sort((a,b)=>weight(b)-weight(a));
  const primary=ranked.find(e=>e.tick===summary?.priority_tick)||
    (personal?ranked.find(e=>e.tag==="失误"):ranked.find(e=>weight(e)))||ranked[0];
  const comparison=ranked.find(e=>e.tick===summary?.compare_tick)||
    (!personal&&ranked.find(e=>e!==primary&&weight(e)>0&&e.fight?.round!==primary.fight?.round));
  const statList=node("div","rr-summaryStats");
  const stat=(label,n)=>{const line=node("span");line.append(node("strong","",n||0),node("small","",label));statList.append(line)};
  if(personal){
    const image=portrait(timeline.player,start,selectedHero||phases[0].hero);
    if(image)intro.append(image);
    stat("最后一击",stats.finish);stat("阵亡",stats.death);stat("开大",stats.ult);
    when.textContent=count+" · "+phases.length+" 段出场";
  }else{
    stat("交锋",fights.length);stat("A 先掉",openings[0].length);stat("B 先掉",openings[1].length);stat("开大",ults.length);
    when.textContent=count+" · 交锋范围为估算";
  }
  copy.append(node("h3","",summary?.headline || (personal ? actorLabel : "交锋与大招时间轴")));
  const takeaway=summary?.takeaway || (report?.brief ? "" : personal ?
    "按英雄出场时段整理关键记录。选时间回看站位和队友接应，生成个人复盘可查看选择理由与替代打法。" :
    "查看每波交锋的发生位置、最早减员与双方开大顺序。团战范围按战术记录估算，零散交火单独列出。");
  if(takeaway)copy.append(node("p","",takeaway));
  intro.append(copy,statList);

  const chips=node("div","rr-chips"), holder=node("div","rr-rows");
  const layout=node("div","rr-layout rr-split");
  const nav=node("div","rr-index rr-lane"), detail=node("div","rr-detail");
  nav.setAttribute("role","group");nav.setAttribute("aria-label","关键时刻");
  const railMount=node("div","rr-railRow");
  const more=node("details","rr-coverage");
  more.append(node("summary","","分析范围与依据"));
  const quick=[];
  if(primary){
    const picks=node("div","rr-picks");
    for(const [label,item] of [["先看",primary],["对照",comparison]]){
      if(!item)continue;
      const pick=button("rr-pick","",()=>display(notes,item,true));
      pick.append(node("b","",label),node("span","rr-mono",clock(item.tick)),node("strong","",item.title));
      quick.push({item,pick});picks.append(pick);
    }
    holder.append(picks);
  }
  if (summary?.exercise) {
    const practice=node("details","rr-practice");
    practice.append(node("summary","","下局怎么练"),node("span","",summary.exercise));
    holder.append(practice);
  }
  if (!report?.brief && summary?.evidence_ids?.length) more.append(evidenceList(summary.evidence_ids,"摘要依据"));
  if (personal) {
    const spells=node("div","rr-spells");
    for(const r of phases) {
      const s=button("rr-link","第 "+r.round+" 回合 · "+r.hero+"　"+clock(r.start)+" – "+clock(r.end),()=>seek(r.start));
      spells.append(s);
    }
    more.append(spells,node("p","","只看回合内的出场，重复使用同一英雄会合并复盘。终结指有关联阵亡的最后一击。低血量标记是生命值降至 55 或以下的读数，技能列出有冷却记录的动作，同名动作 1.5 秒内合并。地图黄线是最近约 4 秒的移动，不能确认准星、语音或精确遮挡。"));
  }else{
    more.append(node("p","","交锋按本地伤害交换估算。约 6 秒内，18 米附近双方各至少 2 人、合计至少 5 人、受击者至少 2 人。连续交战按间歇和减员节奏分段。圈出的是交战区域，首掉只计该段内最早的关联阵亡，同帧并列。未达到条件的减员和开大标记归到零散交火。"),
      node("p","","同人同英雄 0.9 秒内的开大标记合并显示。满能量等待从本轮首次连续满能量读数起算，包含阵亡和赶路时间。前后发生的事件不代表因果，减员差不能直接判定团战胜负。"));
  }
  if (report)more.append(node("p","","点评已检查引用时间与数据范围。战术判断还需结合当时视角核对。"));
  layout.append(nav,detail);
  body.replaceChildren(intro,holder,chips,railMount,layout,more);

  const filters=[];
  function filter(label,list){
    if(!list.length)return;
    const chip=button("rr-chip",label+" "+list.length,()=>display(list));
    chip.dataset.filter=label;
    filters.push({chip,list});chips.append(chip);
  }
  filter("AI 点评",notes);
  filter(personal?"全部":"总览",main);
  if(personal){
    for(const label of ["明星球","失误","站位"])filter(label,notes.filter(e=>e.tag===label));
    filter("技能",main.filter(e=>e.tag==="技能运营"||["skill","perk"].includes(e.kind)));
    filter("大招",main.filter(e=>e.tag==="大招运营"||["ult","ready"].includes(e.kind)));
    filter("低血量",main.filter(e=>e.kind==="low"));
    filter("阵亡",main.filter(e=>e.kind==="death"));
    if(phases.length>1)filter("出场",main.filter(e=>e.kind==="appearance"));
  }else{
    filter("团战",fights);
    if(fights.some(f=>f.fight.point)){
      const atlas=button("rr-chip rr-atlasToggle","团战分布",()=>showAtlas());
      atlas.setAttribute("aria-pressed","false");
      chips.append(atlas);
    }
    filter("A 先掉",openings[0]);
    filter("B 先掉",openings[1]);
    filter("双方同帧",openings[2]);
    filter("大招",ults);
    filter("零散",main.filter(e=>e.kind==="isolated"));
  }

  let atlasResize;
  function dismissAtlas(){
    atlasResize?.disconnect();
    atlasResize=undefined;
    chips.querySelector(".rr-atlasToggle")?.setAttribute("aria-pressed","false");
  }
  function showAtlas(){
    if(atlasResize){ select(visible.indexOf(activeEntry),true);return; }
    const pick=fights.find(e=>e.fight===activeEntry?.fight);
    if(visible!==fights)display(fights,pick);
    const tabs=node("div","rr-atlasTabs"), head=node("div","rr-detailHead");
    head.append(node("strong","","团战分布"),tabs);
    const board=node("div","rr-atlas");
    const key=node("div","rr-stock");
    key.append(node("span","rr-team-A","● A 先掉"),node("span","rr-team-B","● B 先掉"),
      node("span","","○ 同帧或无减员"),node("span","","点编号展开这波交锋"));
    const hover=node("div","rr-atlasHover");
    const onHover=e=>{
      hover.replaceChildren(button("rr-at rr-mono",matchTime(e.tick),()=>select(fights.indexOf(e),false,true)),
        node("span","",e.tag+" · "+e.title+" · "+e.sub));
    };
    const rounds=[...new Set(fights.filter(f=>f.fight.point).map(f=>f.fight.round))];
    function plot(round){
      atlasResize?.disconnect();
      const rows=fights.filter(e=>e.fight.round===round&&e.fight.point);
      [...tabs.children].forEach((el,i)=>el.setAttribute("aria-pressed",String(rounds[i]===round)));
      onHover(rows.includes(activeEntry)?activeEntry:rows[0]);
      atlasResize=plotPositions(ctx,board,rows,node,button,onHover,e=>select(fights.indexOf(e),true));
    }
    for(const round of rounds)tabs.append(button("rr-chip","第 "+round+" 回合",()=>plot(round)));
    detail.replaceChildren(head,key,board,hover);
    chips.querySelector(".rr-atlasToggle").setAttribute("aria-pressed","true");
    plot(rounds.includes(activeEntry?.fight?.round)?activeEntry.fight.round:rounds[0]);
    const offset=detail.getBoundingClientRect().top-scroll.getBoundingClientRect().top;
    if(scroll.clientWidth<=720||offset+detail.offsetHeight>scroll.clientHeight)
      scroll.scrollTop+=offset-(scroll.clientWidth<=720?8:62);
  }

  function preview(entry,actor,point){
    const box=button("rr-minimap","",()=>go(entry));
    const canvas=node("canvas");
    if(!drawMap(ctx,canvas,entry.tick,point,actor))return null;
    const caption=personal?"个人站位":entry.fight?.place||"团战位置";
    box.title="查看 "+matchTime(entry.tick)+" 的战术地图";
    box.setAttribute("aria-label",box.title);
    box.append(canvas,node("span","rr-mapTag",caption),node("span","rr-mapClock","▶ "+matchTime(entry.tick)));
    return box;
  }

  function detailsForFight(entry,box){
    const b=entry.fight;
    if(!b)return;
    const loss=b.marks.filter(m=>m.kind==="death"), spent=b.marks.filter(m=>m.kind==="ult");
    const first=firstLoss(b);
    if(!entry.finding&&first.length&&b.kind==="fight"){
      const start=first[0].tick;
      const reply=loss.find(m=>m.tick>start&&m.target[0]!==first[0].target[0]);
      const next=loss.find(m=>m.tick>start);
      const after=spent.filter(m=>m.tick>start);
      const outcome=[];
      if(first.length===1){
        if(!reply)outcome.push(first[0].target[0]+" 方在这段交锋内没能换掉对方英雄");
        else if(next===reply)outcome.push(durationBetween(ctx,start,reply.tick)+"后，"+sideName(reply.target,reply.target_hero)+"也倒下");
        else outcome.push("再过 "+durationBetween(ctx,start,next.tick)+"，同队的"+next.target_hero+"也倒下");
      }
      if(after.length)outcome.push("首人阵亡后，双方又开了 "+after.length+" 个大招");
      if(outcome.length)box.append(node("p","rr-fightNote",outcome.join("。")+"。"));
    }
    const facts=node("div","rr-battleInfo");
    const map=preview(entry,0,b.point);
    if(map)facts.append(map);
    const sums=node("div","rr-battleSums");
    const title=b.kind==="fight"?opening(b):"零散交火 · 不计首掉";
    sums.append(node("strong",first.length===1?team(first[0].target):"",title));
    for(const side of ["A","B"]){
      const strip=node("div",team(side));
      strip.append(node("strong","",side+" 方"),node("span","","掉 "+countSide(loss,"target",side)+" 人"),
        node("span","","开 "+countSide(spent,"player",side)+" 大"));
      sums.append(strip);
    }
    const [a,z]=b.objective;
    if(a&&z)sums.append(node("small","",(a[0]===z[0]?a[0]+"　":a[0]+" "+a[1]+a[2]+" → "+z[0]+" ")+
      (a[0]===z[0]?a[1]+" → ":"")+z[1]+z[2]));
    if(b.kind==="fight"){
      sums.append(button("rr-link rr-from","从交锋开始看　"+clock(b.start)+" – "+clock(b.end),
        ()=>seek(b.start,null,b.point,0)));
    }
    facts.append(sums);box.append(facts);
    // Keep the map visible, but let readers opt in to the event-by-event log.
    if(report?.brief && entry.finding){
      const more=node("details","rr-limits rr-fightEvents");
      more.append(node("summary","","谁先倒下，谁用了大招"));
      box.append(more);
      box=more;
    }
    const prep=node("div","rr-stock");
    if(b.ready.length){
      prep.append(node("span","","开始时满能量"));
      for(const id of b.ready){
        const p=slot(id), hero=ctx.hero(p,b.start);
        const btn=button("rr-actor "+team(id),hero||id,()=>seek(b.start,null,null,p));
        btn.title=ctx.name(p)+" · "+matchTime(b.start);
        prep.append(btn);
      }
      box.append(prep);
    }
    if(!b.marks.length)box.append(node("p","rr-limit","本段有密集伤害交换，未找到可关联的减员或大招。"));
    const events=node("div","rr-combatLog");
    for(const m of b.marks){
      const ult=m.kind==="ult", primary=b.first.includes(m.id);
      const id=ult?m.player:m.target, name=ult?m.hero:m.target_hero;
      const row=button("rr-combatRow"+(m.tick===entry.tick?" current":""),"",()=>seek(m.tick,m.id,null,slot(id)));
      row.title=matchTime(m.tick)+" · "+(id?ctx.name(slot(id)):"");
      const pill=node("span","rr-category",ult?"开大":primary?"首掉":"阵亡");
      pill.dataset.tone=ult?"ult":primary?"risk":"neutral";
      const who=node("div","rr-combatWho");
      const pic=id&&portrait(id,m.tick,name);
      if(pic)who.append(pic);
      who.append(node("span",team(id),sideName(id,name)));
      if(!ult&&m.player)who.append(node("span","","←"),node("span",team(m.player),sideName(m.player,m.hero)));
      if(ult&&first.length)who.append(node("small","",m.tick<first[0].tick?"首掉前":m.tick===first[0].tick?"与首掉同帧":"首掉后"));
      row.append(node("span","rr-mono",matchTime(m.tick)),pill,who,
        node("small","",ult?(m.ready==null?"开大标记":"满能量后 "+durationBetween(ctx,m.ready,m.tick)):m.label));
      events.append(row);
    }
    box.append(events);
  }

  function detailsForPerson(entry,box){
    const refs=entry.finding?.evidence_ids.map(id=>report.evidence[id]).sort(byTick)||[];
    const map=preview(entry,player,null);
    const block=node("div","rr-personView");
    if(map)block.append(map);
    const list=node("div","rr-moments");
    if(refs.length){
      const at=refs.find(r=>r.tick===entry.tick)?.value;
      list.append(node("strong","",actorLabel));
      if (at) list.append(node("small","", [at.hero, at.hp!=null?Math.round(at.hp)+" 血":"", at.energy!=null?at.energy+"% 大招":""].filter(Boolean).join(" · ")));
      list.append(node("div","rr-otherTimes","点一下，回到对应画面"));
      const buttons=node("div","rr-momentBtns");
      const nearby=refs.filter(r=>Math.abs(r.tick-entry.tick)*ctx.ms<=10000);
      const anchor=refs.find(r=>r.tick===entry.tick);
      const picks=new Set([nearby[0],anchor,nearby.at(-1)]);
      if(picks.size<3&&nearby.length>2)picks.add(nearby[Math.floor(nearby.length/2)]);
      for(const row of refs.filter(r=>picks.has(r))){
        const btn=button("rr-ref","",()=>seek(row.tick,row.id));
        const label=row===anchor?"这一刻":row.tick<entry.tick?"之前":"之后";
        const {hp,energy}=row.value;
        btn.append(node("span","",label),node("span","rr-mono",matchTime(row.tick)),
          node("span","",hp!=null?Math.round(hp)+" 血":energy!=null?Math.round(energy)+"% 大招":""));
        btn.classList.toggle("active",row.tick===entry.tick);
        btn.title=readable(row.value.label);
        btn.setAttribute("aria-label",btn.textContent+" · "+btn.title);
        buttons.append(btn);
      }
      list.append(buttons);
    }else{
      const m=entry.mark;
      list.append(node("strong","",ctx.name(player)+" · "+m.hero));
      for(const item of entry.hits)list.append(button("rr-ref",matchTime(item.tick)+"　"+readable(item.title),()=>seek(item.tick,item.id)));
    }
    const phase=phases.find(r=>r.start<=entry.tick&&r.end>=entry.tick);
    if (!refs.length && phase && entry.tick > phase.start) {
      const at=Math.max(phase.start,entry.tick-Math.round(4000/ctx.ms));
      list.append(button("rr-link","从 "+matchTime(at)+" 看起",()=>seek(at)));
    }
    block.append(list);
    box.append(block);
  }


  function go(entry) {
    if (!entry || entry.noTime) return;
    const id=entry.mark?.id || entry.finding?.evidence_ids.find(k=>report.evidence[k]?.tick===entry.tick) ||
      entry.fight?.marks.find(m=>m.tick===entry.tick)?.id;
    const who=entry.kind==="ult" && !personal ? slot(entry.mark.player) : 0;
    seek(entry.tick,id,entry.fight?.point,who);
  }

  function fill(entry) {
    const f=entry.finding, header=node("div","rr-detailHead");
    const label=node("div","rr-context"), tag=node("span","rr-category",entry.tag);
    tag.dataset.tone=entry.tone;
    const round=ctx.rounds.findIndex(([a,b])=>a<=entry.tick&&entry.tick<=b);
    label.append(tag);
    if(round>=0&&!entry.noTime)label.append(node("span","","第 "+(round+1)+" 回合"));
    const who=f?.player_id||(personal?timeline.player:null);
    if(who){
      const icon=portrait(who,entry.tick);
      if(icon)label.append(icon);
      label.append(node("span",team(who),ctx.hero(slot(who),entry.tick)||(report?.brief?"":who)));
    }
    header.append(label);
    if(!entry.noTime){
      const phase=phases.find(r=>r.start<=entry.tick&&r.end>=entry.tick);
      const follow=entry.kind==="ult"&&!personal?slot(entry.mark.player):0;
      header.append(playback(entry.tick,()=>go(entry),phase?[phase.start,phase.end]:null,entry.fight?.point,follow));
    }
    detail.replaceChildren(header);
    if(f){
      coaching(detail,f,entry.title);
      if(!personal&&!report.brief) {
        const strip=keyframes(f);
        if(strip)detail.append(strip);
      }
    }
    if(personal)detailsForPerson(entry,detail);
    else detailsForFight(entry,detail);
    if(f&&!report.brief)detail.append(evidenceList(f.evidence_ids,"逐帧依据"));
    const links=node("div","rr-actions");
    const clip=!entry.noTime&&clipButton(entry.tick);
    if(clip)links.append(clip);
    if(!personal){
      const candidates = entry.kind==="ult"?[entry.mark.player]:f?[f.player_id]:
        entry.fight ? firstLoss(entry.fight).map(m=>m.target) : [];
      for(const id of new Set(candidates)){
        const p=slot(id), hero=p&&ctx.hero(p,entry.tick);
        if(!hero||!ctx.roster.get(p)?.some(h=>h.hero===hero))continue;
        const link=button("rr-deeper",sideName(id,hero)+" · 个人复盘 →",()=>person(p,hero,entry.tick));
        link.title=ctx.name(p)+" · "+hero;
        links.append(link);
      }
    }
    if(entry.fight&&!f){
      for(const n of notes.filter(rec=>rec.fight===entry.fight&&!rec.noTime)){
        links.append(button("rr-deeper","看点评 · "+clock(n.tick),()=>display(notes,n)));
      }
    }
    if(links.childElementCount)detail.append(links);
  }

  const dock=node("div","rr-dock");
  dock.setAttribute("role","group");
  dock.setAttribute("aria-label","回放点评导航");
  const back=button("","‹",()=>move(-1)),next=button("","›",()=>move(1));
  back.setAttribute("aria-label","上一条点评");next.setAttribute("aria-label","下一条点评");
  const close=button("rr-hide","×",()=>{dock.hidden=true;playRuler.root.hidden=true});
  close.setAttribute("aria-label","隐藏点评标记");
  const dockTime=button("rr-mono","",()=>go(current));
  const reopen=button("rr-read","",()=>{
    show();
    select(visible.indexOf(current),true);
  });
  reopen.title="回到这条点评";
  dock.append(node("b","",personal?"个人复盘":"整局复盘"),back,next,dockTime,reopen,close);
  const parent=document.querySelector(".transport");
  let visible=[], activeEntry, current, buttons=[], fullRuler, dockIndex=-1, lastTick;
  let playRuler, dockEntries=[], pinned;
  function mountDock(list) {
    playRuler?.destroy();
    playRuler?.root.remove();
    dockEntries=list.filter(e=>!e.noTime);
    current=pinned=lastTick=undefined;
    dockIndex=-1;
    if(!dockEntries.length) {dock.remove();return}
    playRuler=ruler(ctx,node,button,dockEntries,ctx.lo,ctx.hi,moveTo,true);
    if(!dock.isConnected)document.querySelector("main>header").after(dock);
    dock.hidden=false;
    parent.querySelector(".seek").before(playRuler.root);
    update(ctx.tick());
  }
  // Keep the originating comment when jumping to supporting evidence, which
  // may be several minutes away. A manual scrub returns to the nearest entry.
  function pin(at,entry=activeEntry,until=null){
    const i=dockEntries.indexOf(entry);
    if(i<0)return;
    pinned={i,at,until:until??at+4500/ctx.ms};
    lastTick=undefined;
    update(at);
  }
  function moveTo(i) {
    const entry=dockEntries[i];
    if(!entry)return;
    pin(entry.tick,entry);
    go(entry);
  }
  function move(delta){
    if(!pinned&&ctx.tick()<dockEntries[0].tick&&delta>0)moveTo(0);
    else moveTo(dockIndex+delta);
  }
  function sync(){
    if(!current)return;
    dockTime.textContent=matchTime(current.tick);
    dock.dataset.tone=current.tone;
    reopen.textContent=current.tag+" · "+current.title;
    playRuler.select(dockIndex);
  }
  function update(at) {
    if(lastTick===at || !dockEntries.length)return;
    lastTick=at;
    playRuler.update(at);
    if(!dock.hidden) {
      if(pinned && (at<pinned.at || at>pinned.until))pinned=undefined;
      const index=pinned?.i??Math.max(0,dockEntries.findLastIndex(e=>e.tick<=at));
      if(index!==dockIndex){
        dockIndex=index;
        current=dockEntries[index];
        sync();
      }
      back.disabled=index===0;
      next.disabled=index===dockEntries.length-1&&(!!pinned||at>=dockEntries[0].tick);
    }
  }
  function select(i,focus=false,jump=false) {
    const entry=visible[i];
    if(!entry)return;
    activeEntry=entry;
    for(const {item,pick} of quick)pick.setAttribute("aria-pressed",String(item===entry));
    dismissAtlas();
    buttons.forEach((btn,n)=>btn.setAttribute("aria-pressed",String(i===n)));
    fullRuler.select(i);fullRuler.update(entry.tick);
    fill(entry);
    const target=buttons[i];
    if(target) {
      nav.scrollTop=Math.max(0,target.parentElement.offsetTop-nav.clientHeight/2+target.offsetHeight/2);
    }
    if(focus && !jump){
      const small=scroll.clientWidth<=720;
      const panel=small ? detail : layout;
      const delta=panel.getBoundingClientRect().top-scroll.getBoundingClientRect().top;
      if(small||delta<0||scroll.clientHeight-delta<360)scroll.scrollTop+=delta-(small?9:42);
    }
    if(jump)go(entry);
  }
  function display(list, pick, focus=false) {
    visible=list;
    mountDock(list);
    filters.forEach(f=>f.chip.setAttribute("aria-pressed",String(list===f.list)));
    railMount.replaceChildren();
    fullRuler?.destroy();
    fullRuler=ruler(ctx,node,button,list,start,end,i=>select(i,false,true));
    railMount.append(node("span","rr-mono",clock(start)),fullRuler.root,node("span","rr-mono",clock(end)));
    nav.replaceChildren();
    buttons=[];
    let round=-1;
    for(const [i,entry] of list.entries()){
      const phase=ctx.rounds.findIndex(([a,b])=>entry.tick>=a&&entry.tick<=b);
      if(phase!==round && phase>=0) {
        nav.append(node("div","rr-divider","第 "+(phase+1)+" 回合"));
        round=phase;
      }
      const row=node("div","rr-row");
      row.dataset.tone=entry.tone;
      const time=button("rr-at rr-mono",entry.noTime?"整局":clock(entry.tick),()=>select(i,false,true));
      time.title="跳转 "+matchTime(entry.tick);
      time.setAttribute("aria-label",time.title);
      time.disabled=!!entry.noTime;
      const btn=button("rr-indexItem","",()=>select(i,true));
      const copy=node("span","rr-copy"), info=node("span","rr-indexTop");
      info.append(node("b","rr-kind",entry.tag));
      if(entry.sub)info.append(node("span","",entry.sub));
      else if (entry.kind==="comment" && !personal && entry.fight?.place)
        info.append(node("span","",entry.fight.place));
      copy.append(info,node("strong","",entry.title));
      btn.append(copy);
      btn.title="展开 "+entry.title;
      row.append(time,btn);buttons.push(btn);nav.append(row);
    }
    if(!list.length){
      layout.hidden=railMount.hidden=true;
      body.insertBefore(node("p","rr-limit","所选范围暂无可定位的减员或大招记录。"),more);
      return;
    }
    const at=focusAt??ctx.tick();
    let target=pick?list.indexOf(pick):list.findIndex(e=>!e.noTime&&e.tick===at);
    if(target<0 && personal){
      let gap=8_000;
      for(const [i,e] of list.entries()){
        const ms=Math.abs(e.tick-at)*ctx.ms;
        if(!e.noTime&&ms<gap){target=i;gap=ms}
      }
    }
    if(target<0 && !personal)
      target=list.findIndex(e=>e.kind==="fight"&&e.fight.start<=at&&e.fight.end>=at);
    if(target<0&&list===notes)target=list.indexOf(primary);
    select(target>=0?target:0,focus);
  }
  display(notes.length?notes:main);
  return {
    update,pin,selected:()=>activeEntry?.tick,
    destroy(){ dismissAtlas();fullRuler.destroy();playRuler?.destroy();dock.remove();playRuler?.root.remove(); },
  };
}

