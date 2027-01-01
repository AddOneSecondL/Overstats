// All time bounds are inclusive replay ticks. Build cumulative series once per
// open panel, then sample them for both the scoreboard and the trend cursor.
const labels = {
  involvement:"参与击杀", finish:"最后一击", death:"阵亡", damage:"造成伤害", heal:"提供治疗",
  taken:"受到伤害", received:"受到治疗", ult:"终极技能", pack:"急救包", self:"自疗估算"
};
const flows = ["damage", "taken", "heal", "received"];
const columns = ["involvement", "finish", "death", "damage", "heal", "taken", "received"];
const breakdowns = {
  damage:"伤害去向", taken:"伤害来源", heal:"治疗去向", received:"治疗来源",
  involvement:"参与击杀的目标", finish:"最后一击的目标", death:"阵亡来源"
};
const reverse = {damage:"taken", taken:"damage", heal:"received", received:"heal", finish:"death", death:"finish"};
const format = n => Math.round(n).toLocaleString("zh-CN");
const clamp = (n, a, b) => Math.max(a, Math.min(b, n));

function at(series, tick, fallback = 0) {
  let a = 0, b = series.length;
  while (a < b) {
    const mid = (a + b) >>> 1;
    if (series[mid][0] <= tick) a = mid + 1;
    else b = mid;
  }
  return a ? series[a-1][1] : fallback;
}

export function buildScoreboard(match, pack, tickMs = 16) {
  const {start, end} = match;
  const {data, track, index, stride, participants} = pack || {};
  const rounds = match.rounds?.length ? match.rounds : [[start, end]];
  const people = new Map();
  const roster = data?.roster || [];
  const metrics = data ? Object.keys(labels).filter(k => k !== "involvement" || participants)
    : ["finish", "death", "ult", "pack"];
  const names = data?.names || Object.fromEntries(Object.entries(match.players || {}).map(([k,v])=>[k,[v,"?"]]));
  for (const [id, [name, team]] of Object.entries(names)) {
    const slot = Number(id);
    if (!(slot > 0)) continue;
    const lines = Object.fromEntries(metrics.map(k => [k, []]));
    const heroes = [];
    // A missing frame keeps the last observed hero, never the next one.
    if (track && index.has(slot)) {
      let last = 0;
      for (let i=0, off=index.get(slot)*stride*8+6; i<stride; ++i, off+=8) {
        const h = track[off];
        if (!h || h === last || !data.heroes[h]) continue;
        heroes.push([i + data.start, data.heroes[h]]);
        last = h;
      }
    }
    const first = roster.find(([,ids]) => ids.includes(slot));
    people.set(slot, {slot, name, team, lines, heroes, pairs:{}, details:{}, joined:first?.[0] ?? start});
  }

  function accumulate(line, t, amount) {
    const last = line.at(-1);
    if (last?.[0] === t) last[1] += amount;
    else line.push([t, (last?.[1] ?? 0) + amount]);
  }
  function add(p, metric, t, amount, peer, skill, hero) {
    if (!p || !Number.isFinite(amount) || amount <= 0) return;
    p.joined = Math.min(p.joined, t);
    accumulate(p.lines[metric], t, amount);
    // Keep the original credited values, including same-tick hits by different
    // skills. Never try to reconstruct individual sources from rounded totals.
    (p.details[metric] ??= []).push({t, peer, amount, skill, hero});
    if (peer != null) {
      const pairs = p.pairs[metric] ??= new Map();
      if (!pairs.has(peer)) pairs.set(peer, []);
      accumulate(pairs.get(peer), t, amount);
    }
  }
  // Source and recipient share the same unrounded amount and timestamp.
  function transfer(p, q, metric, t, amount, skill, hero) {
    add(p, metric, t, amount, q.slot, skill, hero);
    add(q, reverse[metric], t, amount, p.slot, skill, hero);
  }
  function recovery(e, p, q) {
    const [t, kind, , , , amount] = e;
    if (!q || !(amount > 0) || !Number.isFinite(amount)) return;
    function credit(source, value, skill, hero) {
      hero ||= at(source.heroes, t, "");
      transfer(source, q, "heal", t, value, skill, hero);
      if (source === q) add(source, "self", t, value, null, skill, hero);
    }
    if (kind === "h") {
      if (p?.team === q.team && (!e[11] || /^(友方净增|自身净增)/.test(e[11]))) credit(p, amount, e[4]);
      return;
    }
    // A mixed sample is ONE net gain. Weight by the known components and
    // never count both the estimate and the total or guess a missing share.
    const parts = e[10];
    if (!parts?.length || e[11] === "急救包窗口" ||
        !parts.every(([id,v]) => people.get(id)?.team === q.team && Number.isFinite(v) && v >= 0)) return;
    const total = parts.reduce((s,r) => s+r[1], 0);
    if (total) for (const [id,v,label,kind] of parts) {
      // New packs put a hero in this column. The calibrated pack used a skill.
      const heroOnly = kind === "来源标记" || data.heroes?.includes(label);
      credit(people.get(id), amount*v/total, heroOnly ? "多来源治疗 · 技能未确认" : label, heroOnly ? label : "");
    }
  }

  const deaths = new Set(), lastUlt = new Map();
  const events = data ? data.events : (match.events || []).map(e => [
    e.tick, ({death_candidate:"d", death:"d", ultimate:"u", health_pack:"p"})[e.kind],
    e.source ?? e.player, e.target ?? (e.kind === "death" ? e.player : null), e.skill
  ]);
  for (const e of [...events].sort((a,b) => a[0]-b[0])) {
    const [t, type, source, target, , amount] = e;
    if (!Number.isInteger(t) || t < start || t > end) continue;
    const round = rounds.findIndex(([a,b]) => a <= t && t <= b);
    if (round < 0) continue;
    const p = people.get(source), q = people.get(target);
    if (type === "d" && q) {
      const enemy = p && p !== q && (!data || p.team !== q.team);
      const hero = data?.version >= 2 && e[11] && data.heroes?.includes(e[11]) ? e[11] : p && at(p.heroes,t,"");
      const skill = e[4];
      const linked = !data || e[8] != null;
      if (linked) {
        const key = [round, target, data ? e[8] : t].join("/");
        if (deaths.has(key)) continue;
        deaths.add(key);
        if (enemy) transfer(p, q, "finish", t, 1, skill, hero);
        else add(q, "death", t, 1, 0, skill, hero);
        if (participants) {
          const contributors = new Set([source, ...(participants[e[8]] || [])]);
          for (const id of contributors) {
            const other = people.get(id);
            if (other && other.team !== q.team) {
              if (other === p) add(other, "involvement", t, 1, q.slot, skill, hero);
              else add(other, "involvement", t, 1, q.slot, "协同参与 · 技能未确认", at(other.heroes,t,""));
            }
          }
        }
      }
      if (data && enemy && amount > 0) transfer(p, q, "damage", t, amount, skill, hero);
    } else if (type === "h" || type === "m") {
      recovery(e, p, q);
    } else if (type === "u" && p) {
      const cast = data?.hud?.ultimates?.[source]?.find(row=>row[0]===t);
      const prev = lastUlt.get(source), hero = at(p.heroes, t, "");
      if (prev && prev.round === round && prev.hero === hero && (t-prev.t)*tickMs <= 900) continue;
      lastUlt.set(source, {t, round, hero});
      add(p, "ult", t, 1, null, cast?.[2] || e[4] || "终极技能", cast?.[1] || hero);
    } else if (type === "p" && p) add(p, "pack", t, 1, null, e[4] || "拾取急救包", at(p.heroes,t,""));
  }

  function snapshot(tick) {
    const active = at(roster, tick, null);
    return [...people.values()].filter(p => p.joined <= tick).map(p => ({
      ...p, away:active != null && !active.includes(p.slot), hero:at(p.heroes, tick, ""),
      totals:Object.fromEntries(metrics.map(k => [k, at(p.lines[k],tick)]))
    }));
  }
  return {start, end, metrics, rounds, snapshot};
}

// Keep unrounded totals for attribution. Distribute the last tenths by
// largest remainder, so the displayed shares add up to 100.0%.
export function playerShares(players, player, key, tick) {
  const links = player.pairs[key];
  const amount = slot => at(links?.get(slot) || [], tick);
  const total = at(player.lines[key], tick);
  if (!total) return [];
  const healing = key === "received" || key === "heal";
  const rows = players.filter(other => player.team === "?" ? other !== player :
    (other.team === player.team) === healing).map(other => ({other, value:amount(other.slot)}));
  if (amount(0)) rows.push({other:null, value:amount(0)});
  return withShares(rows, total);
}

function withShares(rows, total) {
  for (const row of rows) {
    const exact = 1000 * row.value / total;
    row.tenths = Math.floor(exact);
    row.remainder = exact - row.tenths;
  }
  const left = 1000 - rows.reduce((sum,r) => sum+r.tenths, 0);
  rows.sort((a,b) => b.remainder-a.remainder);
  for (const r of rows.slice(0,left)) r.tenths++;
  return rows.sort((a,b) => b.value-a.value);
}

const genericSkills = new Set(["伤害","阵亡","无伤害命中","友方回血","血量净增","多来源回血"]);
const amountText = value => value > 0 && value < .5 ? "<1" : format(value);
const shareText = row => row.value > 0 && !row.tenths ? "<0.1%" : (row.tenths/10).toFixed(1)+"%";

// Never group by nickname or by the hero at the end of the match.
export function statTree(player, key, tick, bySkill = false) {
  const first = breakdowns[key] ? "player" : "hero";
  const levels = bySkill && first === "player" ? ["skill",first] : [first,"skill"];
  const roots = new Map();
  let total = 0;
  for (const event of player.details[key] || []) {
    const {t, peer, amount, hero} = event;
    if (t > tick) break;
    const skill = !event.skill || genericSkills.has(event.skill) ? "技能未确认" : event.skill;
    total += amount;
    let nodes = roots;
    for (const type of levels) {
      const id = type === "player" ? peer : type === "hero" ? hero : JSON.stringify([hero,skill]);
      if (!nodes.has(id)) {
        const group = type === "player" ? {peer} : type === "hero" ? {hero} : {hero,skill};
        nodes.set(id, {type, ...group, value:0, times:[], children:type === levels[0] ? new Map() : null});
      }
      const node = nodes.get(id);
      node.value += amount;
      if (key === "pack" || key === "ult") node.times.push(t);
      nodes = node.children;
    }
  }
  const rows = withShares([...roots.values()],total);
  for (const row of rows) {
    row.children = withShares([...row.children.values()],row.value);
  }
  return rows;
}

function stepPath(series, start, end, width, height, max) {
  const span = Math.max(1, end-start);
  let path = "M0 " + height, prev = -1, y = height;
  for (const [tick,value] of series) {
    if (tick > end) break;
    const x = Math.round((tick-start)*width/span);
    if (prev >= 0 && x !== prev) path += "H"+prev+"V"+y;
    prev = x;
    y = +(height * (1-value/max)).toFixed(2);
  }
  if (prev >= 0) path += "H"+prev+"V"+y;
  return path+"H"+width;
}

const roles = {
  tank:["重装", "M8 1 14 3V7Q14 12 8 15 2 12 2 7V3Z"],
  dps:["输出", "M1 5 3 2 5 5V14H1ZM6 5 8 2 10 5V14H6ZM11 5 13 2 15 5V14H11Z"],
  healer:["支援", "M5 1H11V5H15V11H11V15H5V11H1V5H5Z"]
};
const teamName = side => side === "?" ? "玩家" : side+" 队";

export function showScoreboard(sheet, {match, item, tick, pack, gallery}) {
  const doc = sheet.ownerDocument;
  const ms = item.tick_ms || pack?.data.tick_ms || 16;
  const {start,end,metrics,rounds,snapshot} = buildScoreboard(match, pack, ms);
  const current = clamp(Number.isFinite(tick) ? Math.floor(tick) : start, start, end);
  const heroes = new Map((gallery?.hero || []).map(row => [row.name, row]));
  const clock = t => {
    const seconds = Math.floor((t-start)*ms/1000);
    return [Math.floor(seconds/60),seconds%60].map(n => String(n).padStart(2,"0")).join(":");
  };
  const el = (tag, cls, text) => {
    const node = doc.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  const find = selector => sheet.querySelector(selector);
  const fields = (pack ? columns : metrics).filter(k=>metrics.includes(k));
  const pressed = (button, state) => button.setAttribute("aria-pressed",String(state));
  const info = p => heroes.get(p.hero) || heroes.get(gallery?.aliases?.hero?.[p.hero]);
  const order = p => (p.away ? 4 : 0) + ({tank:0,dps:1,healer:2}[info(p)?.group] ?? 3);
  function avatar(p) {
    const src = info(p)?.image;
    const face = el("span","rs-face",p.hero.slice(0,1) || "·");
    if (src) {
      const img = el("img");
      img.alt = "";
      img.onerror = () => img.remove();
      img.src = src;
      face.append(img);
    }
    face.title = p.hero || "尚未记录英雄";
    return face;
  }
  function role(p) {
    const r = roles[info(p)?.group];
    const node = el("span","rs-role");
    if (r) {
      node.title = r[0];
      node.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="'+r[1]+'"/></svg>';
    }
    return node;
  }
  const shortName = key => ({involvement:"参与",damage:"伤害",heal:"治疗≈",taken:"承伤",received:"受疗≈",ult:"开大"})[key] || labels[key];
  sheet.innerHTML = '<div class="rs-head"><div class="rs-title"><b>数据统计</b><span></span></div>'+
    '<div class="rs-scope" role="group" aria-label="统计范围"><button>截至目前 <b></b></button><button>全局 <b></b></button></div>'+
    '<button class="rs-close" type="button" aria-label="关闭数据统计" title="关闭 (Esc)">×</button></div>'+
    '<div class="rs-body"><div class="rs-teams"></div><div class="rs-detail"></div></div>'+
    '<div class="rs-note"></div>';
  find(".rs-title span").textContent = [item.map,item.mode].filter(Boolean).join("　");
  find(".rs-close").onclick = () => sheet.close();
  const [now, all] = sheet.querySelectorAll(".rs-scope button");
  now.querySelector("b").textContent = clock(current);
  all.querySelector("b").textContent = clock(end);
  const board = find(".rs-teams"), detail = find(".rs-detail");
  let full = current === start, selected, metric = pack ? "damage" : "finish", cutoff, players;
  const buttons = new Map();
  const note = find(".rs-note");
  note.textContent = pack
    ? "占比按所选玩家在这段时间的该项总量计算。伤害只计敌我双方之间的伤害。治疗和受疗均按可归属的生命净增估算，含自疗，不计急救包。参与含最后一击及协同伤害，不代表官方助攻。"
    : "仅有对局事件。最后一击与阵亡按时间轴关联推定，缺少双方分组与伤害、治疗明细。";
  if (!snapshot(end).length) {
    find(".rs-scope").hidden = true;
    find(".rs-body").replaceChildren(el("p","rs-empty","这段回放只有目标轨迹。请在录像列表中选择一场含玩家事件的回放。"));
    note.hidden = true;
    find(".rs-close").focus();
    return;
  }

  function metricSelect(title, compact = false) {
    const select = el("select",compact ? "rs-compact" : "");
    select.setAttribute("aria-label", title);
    for (const k of metrics) {
      const option = el("option","",compact ? labels[k] : "累计"+labels[k]);
      option.value = k;
      select.append(option);
    }
    select.value = metric;
    select.onchange = () => changeMetric(select.value);
    return select;
  }

  function treeTrigger(button, p, key, update) {
    button.type = "button";
    button.dataset.metric = key;
    button.setAttribute("aria-haspopup","dialog");
    button.setAttribute("aria-label",p.name+"，"+labels[key]+" "+amountText(p.totals[key])+"，查看明细");
    button.title = "查看"+p.name+"的"+labels[key]+"明细";
    button.onclick = () => {
      selected = p.slot;
      if (update) changeMetric(key);
      openTree(p,key);
    };
    return button;
  }

  function teamBlock(side, team, peak) {
    const section = el("section","rs-team");
    section.dataset.side = side;
    const head = el("div","rs-grid rs-fields");
    const title = el("div","rs-side",teamName(side));
    const away = team.filter(p=>p.away).length;
    title.append(el("small","",away ? (team.length-away)+" 在场 · "+away+" 离场" : team.length+" 人"));
    head.append(title);
    for (const k of fields) {
      const b = el("button","rs-number",shortName(k));
      b.title = "查看所有玩家的"+labels[k]+"趋势";
      b.dataset.metric = k;
      pressed(b,k===metric);
      b.onclick = () => changeMetric(k);
      head.append(b);
    }
    head.append(metricSelect(teamName(side)+"趋势指标", true), el("span","rs-trend-title",labels[metric]+"趋势"));
    section.append(head);
    for (const p of team) {
      const row = el("div","rs-grid rs-player");
      const who = el("button","rs-who"), names = el("span","rs-names");
      names.append(el("b","",p.name),el("small","",[p.hero,p.away?"已离场":""].filter(Boolean).join(" · ") || "待选英雄"));
      who.append(role(p),avatar(p),names);
      row.append(who);
      row.dataset.slot = p.slot;
      who.title = p.name+" · 查看个人趋势";
      for (const k of fields) {
        const n = el("button","rs-number",amountText(p.totals[k]));
        if (metric === k) n.classList.add("rs-focus");
        row.append(treeTrigger(n,p,k,true));
      }
      row.append(treeTrigger(el("button","rs-number rs-compact",amountText(p.totals[metric])),p,metric,true));
      const spark = el("button","rs-spark");
      spark.setAttribute("aria-label",p.name+" · 查看个人趋势");
      const path = stepPath(p.lines[metric], start, cutoff, 136, 24, peak);
      spark.innerHTML = '<svg viewBox="0 0 136 28" preserveAspectRatio="none" aria-hidden="true">'+
        '<path d="'+path+'V27H0Z" fill="currentColor" opacity=".15"/>'+
        '<path d="'+path+'" stroke="currentColor" stroke-width="1.65" vector-effect="non-scaling-stroke" fill="none"/></svg>';
      row.append(spark);
      spark.onclick = who.onclick = () => {
        selected = p.slot;
        selectPlayer();
        if (detail.offsetTop > board.offsetTop) detail.scrollIntoView({block:"nearest"});
      };
      buttons.set(p.slot, row);
      section.append(row);
    }
    return section;
  }

  function changeMetric(key) {
    const target = doc.activeElement;
    const side = target?.closest(".rs-team")?.dataset.side;
    const card = target?.closest(".rs-values button");
    metric = key;
    render();
    if (target?.closest(".rs-player")) {
      const selector = target.matches(".rs-compact") ? ".rs-compact" : 'button[data-metric="'+key+'"]';
      buttons.get(selected)?.querySelector(selector)?.focus({preventScroll:true});
    } else if (side) {
      const selector = target.matches("select") ? "select" : 'button[data-metric="'+key+'"]';
      find('.rs-team[data-side="'+side+'"] '+selector)?.focus({preventScroll:true});
    } else if (card) find('.rs-values button[data-metric="'+key+'"]')?.focus({preventScroll:true});
    else find(".rs-detail select")?.focus({preventScroll:true});
  }

  function breakdown(p) {
    const box = el("section","rs-distribution");
    const title = breakdowns[metric];
    const head = el("div","rs-dist-head");
    const measured = flows.includes(metric);
    head.append(el("b","",title), el("span","",measured ? "数值" : "次数"), el("span","","占比"));
    box.append(head);
    const rows = playerShares(players, p, metric, cutoff);
    if (!rows.length) {
      box.append(el("p","rs-no-shares","当前范围内暂无"+labels[metric]+"记录"));
      return box;
    }
    for (const {other, value, tenths} of rows) {
      const linked = other && other !== p && reverse[metric];
      const row = el(linked ? "button" : "div","rs-dist-row");
      const person = el("span","rs-peer");
      if (other) {
        row.dataset.slot = other.slot;
        row.dataset.side = other.team;
        person.append(avatar(other));
        const duplicate = players.some(o=>o.slot!==other.slot && o.name===other.name);
        const name = other.name + (duplicate ? " #"+other.slot : "");
        person.append(el("span","rs-peer-name",name));
        if (other === p) person.append(el("small","","自疗"));
        row.title = [name,other.hero,other.away?"已离场":""].filter(Boolean).join(" · ");
      } else person.append("环境或其他原因");
      const bar = el("span","rs-share-bar");
      bar.style.width = (tenths/10)+"%";
      row.append(person, el("span","rs-amount",amountText(value)), el("b","",shareText({value,tenths})), bar);
      if (linked) {
        row.type = "button";
        row.title += " · 查看该玩家的"+breakdowns[linked];
        row.onclick = () => {
          selected = other.slot;
          changeMetric(linked);
          find('.rs-dist-row[data-slot="'+p.slot+'"]')?.focus({preventScroll:true});
        };
      }
      box.append(row);
    }
    return box;
  }
  function selectPlayer() {
    for (const [id,node] of buttons) {
      node.dataset.selected = String(selected === id);
      pressed(node.querySelector(".rs-who"),selected===id);
    }
    const p = players.find(row=>row.slot===selected);
    detail.hidden = !p;
    if (!p) return;
    detail.dataset.side = p.team;
    const identity = el("div","rs-identity");
    const name = el("div");
    name.append(el("b","",p.name),el("span","",[teamName(p.team),p.hero,p.away?"已离场":""].filter(Boolean).join(" · ")));
    identity.append(avatar(p),name);
    const controls = el("div","rs-chart-head");
    const total = treeTrigger(el("button"),p,metric,false);
    total.append(el("b","",amountText(p.totals[metric])));
    controls.append(metricSelect("趋势指标"),total);
    const chart = el("div","rs-chart");
    const transfers = el("div","rs-values rs-transfers");
    const cards = el("div","rs-values rs-secondary");
    for (const k of metrics) {
      const card = treeTrigger(el("button"),p,k,true);
      pressed(card,k===metric);
      card.append(el("span","",labels[k]),el("b","",amountText(p.totals[k])));
      (flows.includes(k) ? transfers : cards).append(card);
    }
    detail.replaceChildren(identity);
    if (transfers.childElementCount) detail.append(transfers);
    detail.append(controls,chart);
    if (breakdowns[metric]) detail.append(breakdown(p));
    detail.append(cards);
    plot(chart, p.lines[metric], p.totals[metric]);
  }
  function openTree(p, key) {
    const tree = el("dialog");
    tree.id = "replayStatTree";
    tree.dataset.side = p.team;
    tree.setAttribute("aria-labelledby","rs-tree-title");
    const head = el("div","rt-head");
    const caption = el("div","rt-title");
    const title = el("b","",labels[key]+"明细");
    title.append(el("strong","",amountText(p.totals[key])));
    title.id = "rs-tree-title";
    caption.append(title,el("span","",[p.name, item.map, (full ? "全局 " : "截至 ")+clock(cutoff)].filter(Boolean).join("　·　")));
    const close = el("button","rt-close","×");
    close.setAttribute("aria-label","关闭统计明细");
    close.title = "关闭 (Esc)";
    close.onclick = () => tree.close();
    head.append(avatar(p),caption,close);
    const tools = el("div","rt-tools");
    const group = el("div","rs-scope");
    const peerMode = el("button","","按玩家"), skillMode = el("button","","按技能");
    group.append(peerMode,skillMode);
    group.hidden = !breakdowns[key];
    const hint = el("span","rt-hint");
    const expand = el("button","rt-expand");
    tools.append(group,hint,expand);
    const scroll = el("div","rt-scroll");
    const plot = el("div","rt-tree");
    const root = el("div","rt-root");
    root.append(el("span","",labels[key]),el("b","",amountText(p.totals[key])),el("small","",breakdowns[key] || "使用英雄"));
    const branches = el("div","rt-branches");
    plot.append(root,branches);
    scroll.append(plot);
    const note = el("div","rs-note");
    const explanation = {
      involvement:"协同参与仅计入参与次数，未确认具体技能的记录单列。",
      pack:"按拾取时的英雄和急救包记录统计，时间为回放进度。",
      ult:"按施放时的英雄统计，时间为回放进度。",
      heal:"治疗按可归属的生命净增估算，含自疗，不含急救包。",
      received:"受疗按可归属的生命净增估算，含自疗，不含急救包。",
      self:"只统计归属于自己的生命净增，不含急救包。"
    };
    note.textContent = (explanation[key] || "") + (key === "pack" ? "" : "技能可能由回放事件推断，无法确定的记录单列。");
    tree.append(head,tools,scroll,note);
    const roster = new Map(players.map(row=>[row.slot,row]));
    function node(row, branch, parent) {
      const card = el(branch ? "button" : "div","rt-card");
      const copy = el("span","rt-copy");
      let name, meta, face;
      if (row.type === "player") {
        const other = roster.get(row.peer);
        name = other?.name || "环境或其他原因";
        if (other) {
          if (players.some(o=>o.slot!==other.slot && o.name===name)) name += " #"+other.slot;
          card.dataset.side = other.team;
          meta = other.slot === p.slot ? "自疗" : teamName(other.team);
          // Incoming skills can belong to a hero the source has since swapped off.
          const incoming = ["taken","received","death"].includes(key);
          const actors = new Set(incoming ? (parent ? [parent.hero] : row.children.map(r=>r.hero)).filter(Boolean) : []);
          if (actors.size > 1) meta += " · 多位英雄";
          face = avatar(actors.size === 1 ? {hero:[...actors][0]} : other);
        }
      } else if (row.type === "hero") {
        name = row.hero || "英雄未记录";
        face = avatar({hero:row.hero || ""});
      } else {
        const method = row.skill.replace(/（(?:直击|持续伤害|强化燃烧)）$/,"");
        const icon = window.replayPreview?.abilityIcon?.(row.hero,method);
        name = row.skill === "终极技能" && icon?.name ? icon.name : row.skill;
        if (row.skill.includes(" / ")) name += "（候选）";
        meta = row.times.length ? row.times.map(clock).join(" · ") : row.hero;
        if (icon?.src) {
          face = el("img","rt-icon");
          face.alt = "";
          face.onerror = () => face.remove();
          face.src = icon.src;
        } else if (row.hero && breakdowns[key]) face = avatar({hero:row.hero});
      }
      if (face) card.append(face);
      copy.append(el("b","",name));
      if (meta) copy.append(el("small","",meta));
      const bar = el("span","rs-share-bar");
      bar.style.width = (row.tenths/10)+"%";
      card.append(copy,el("b","rt-value",amountText(row.value)),el("span","rt-share",shareText(row)),bar);
      if (branch) card.append(el("span","rt-arrow","›"));
      card.title = [name,meta,amountText(row.value),shareText(row)].filter(Boolean).join(" · ");
      return card;
    }

    function draw(bySkill) {
      const rows = statTree(p,key,cutoff,bySkill);
      if (!rows.length) {
        tools.hidden = true;
        scroll.replaceChildren(el("p","rs-empty","当前范围内暂无"+labels[key]+"记录"));
        return;
      }
      pressed(peerMode,!bySkill);
      pressed(skillMode,bySkill);
      const first = group.hidden ? "英雄" : bySkill ? "技能" : "玩家";
      const second = bySkill ? "玩家" : key === "pack" ? "急救包" : "技能";
      hint.textContent = first+"占总量，"+second+"占该"+first+"的小计";
      branches.replaceChildren();
      const folds = [];
      const allOpen = () => folds.every(f=>!f.leaves.hidden);
      const update = () => { expand.textContent = allOpen() ? "全部收起" : "全部展开"; };
      function setOpen(fold, open) {
        fold.leaves.hidden = !open;
        fold.button.setAttribute("aria-expanded",String(open));
      }
      const small = rows.reduce((n,r)=>n+r.children.length,0) <= 7;
      for (const row of rows) {
        const branch = el("div","rt-branch");
        const button = node(row,true);
        const leaves = el("div","rt-leaves");
        for (const child of row.children) {
          const leaf = el("div","rt-leaf");
          leaf.append(node(child,false,row));
          leaves.append(leaf);
        }
        const fold = {button,leaves};
        folds.push(fold);
        setOpen(fold,small || folds.length===1);
        button.onclick = () => { setOpen(fold,leaves.hidden); update(); };
        branch.append(button,leaves);
        branches.append(branch);
      }
      expand.onclick = () => {
        const open = !allOpen();
        for (const fold of folds) setOpen(fold,open);
        update();
        scroll.scrollTop = 0;
      };
      update();
      scroll.scrollTop = 0;
    }
    peerMode.onclick = () => draw(false);
    skillMode.onclick = () => draw(true);
    tree.onclick = e => {
      if (!e.target.closest("button,.rt-card,.rt-root,.rt-title,.rs-note,.rt-hint,.rs-empty,.rs-face")) tree.close();
    };
    tree.onclose = () => tree.remove();
    draw(false);
    sheet.append(tree);
    tree.showModal();
    close.focus({preventScroll:true});
  }
  function plot(root, series, value) {
    const width = 360, height = 148, span = Math.max(1,cutoff-start);
    const step = Math.pow(10,Math.max(0,Math.floor(Math.log10(Math.max(value,1)))-1));
    const peak = Math.max(2,Math.ceil(value/(step*2))*step*2);
    const path = stepPath(series,start,cutoff,width,height,peak);
    const cursor = (current-start)*width/span;
    const markers = rounds.slice(1).filter(([t])=>t<=cutoff).map(([t])=>
      '<path d="M'+(t-start)*width/span+' 0v148" stroke="#96bbdd66" stroke-dasharray="3 5"/>').join("");
    root.innerHTML = '<div class="rs-plot"><svg viewBox="0 0 360 148" preserveAspectRatio="none" aria-hidden="true">'+
      '<path d="M0 0H360M0 74H360M0 148H360" fill="none" stroke="#99b5cc55"/>'+markers+
      '<path d="'+path+'V148H0Z" fill="currentColor" opacity=".18"/>'+
      '<path d="'+path+'" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke" fill="none"/>'+
      (full ? '<path d="M'+cursor+' 0v148" stroke="#ffb45e" stroke-width="1.8"/>' : "")+
      '</svg><span class="rs-cross"></span></div>';
    const field = root.firstElementChild, cross = field.lastElementChild;
    for (const [y,n] of [[0,peak],[50,peak/2],[100,0]]) {
      const label = el("span","rs-y",format(n)); label.style.top = y+"%"; field.append(label);
    }
    const times = el("div","rs-times");
    times.append(el("span","","00:00"),el("span","",clock(start+span/2)),el("span","",clock(cutoff)));
    const point = el("div","rs-point");
    const range = el("input");
    range.type = "range";
    range.min = start; range.max = cutoff; range.value = cutoff;
    range.setAttribute("aria-label","查看任意时刻的累计"+labels[metric]);
    field.append(range);
    function inspect(t) {
      const percent = (t-start)*100/span;
      cross.style.left = percent+"%";
      cross.style.setProperty("--y",100*(1-at(series,t)/peak)+"%");
      const label = clock(t)+"　"+labels[metric]+" "+format(at(series,t));
      point.textContent = label;
      range.value = t;
      range.setAttribute("aria-valuetext",label);
    }
    range.oninput = () => inspect(+range.value);
    range.onpointermove = event => {
      const rect = field.getBoundingClientRect();
      inspect(Math.round(start + clamp((event.clientX-rect.left)/rect.width,0,1)*(cutoff-start)));
    };
    range.onpointerleave = event => { if (event.pointerType === "mouse") inspect(cutoff); };
    root.append(times,point);
    inspect(cutoff);
  }
  function render() {
    cutoff = full ? end : current;
    pressed(now,!full); pressed(all,full);
    players = snapshot(cutoff);
    if (!players.some(p => p.slot === selected)) {
      selected = players.slice().sort((a,b)=>b.totals[metric]-a.totals[metric])[0]?.slot;
    }
    buttons.clear();
    board.replaceChildren();
    board.style.setProperty("--fields",fields.length);
    const peak = Math.max(1,...players.map(p=>p.totals[metric]));
    for (const side of ["A","B","?"]) {
      const team = players.filter(p=>p.team===side).sort((a,b)=>order(a)-order(b) || a.slot-b.slot);
      if (!team.length) continue;
      if (side === "B" && board.childElementCount) board.append(el("div","rs-vs","VS"));
      board.append(teamBlock(side,team,peak));
    }
    if (!players.length) board.append(el("p","rs-empty","这个时间点还没有玩家记录。"));
    const help = el("div","rs-tip","点击数值查看来源与技能，点击玩家查看趋势，点击表头切换指标。");
    if (full) help.append(el("span","","橙线为当前进度"));
    board.append(help);
    selectPlayer();
  }
  now.onclick = () => { full = false; render(); };
  all.onclick = () => { full = true; render(); };
  render();
  now.focus({preventScroll:true});
}
