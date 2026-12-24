window.createHeroCloud = function(form, result, localHeaders) {
  "use strict";
  const fields = form.elements;
  const boot = window.__OVERSTATS_UI_BOOTSTRAP__;
  const mini = Boolean(boot.heroCloudMini);
  const modes = {quick:"快速 5v5", competitive:"竞技 5v5", ...(mini ?
    {stadium_quick:"角斗快速", stadium_competitive:"角斗竞技"} :
    {quick6v6:"快速 6v6", competitive6v6:"竞技 6v6", open:"快速开放", competitive_open:"开放竞技"})};
  const roles = {tank:"重装", dps:"输出", healer:"支援", open:"其他"};
  for (const [key,name] of Object.entries(modes)) fields.cloudMode.add(new Option(name,key));

  function toggle(field, visible) {
    field.disabled = !visible;
    (field.closest("label") || field).classList.toggle("hidden", !visible);
  }
  function configure(active, defaults) {
    toggle(fields.cloudMode, active);
    toggle(fields.cloudToken, active && mini);
    fields.target.disabled = active && mini;
    if (!active) {
      fields.cloudToken.value = "";
      return;
    }
    toggle(fields.mode, false);
    toggle(fields.season, !mini);
    toggle(fields.previous, !mini);
    fields.cloudMode.value = Object.hasOwn(modes,defaults.treemap_mode) ? defaults.treemap_mode : "quick";
    fields.season.value = defaults.season || "";
    fields.previous.checked = defaults.include_previous_season ?? true;
  }

  const duration = seconds => {
    const min = Math.floor(seconds/60);
    return min >= 60 ? Math.floor(min/60) + "小时" + min%60 + "分" : min ? min + "分钟" : "不足1分钟";
  };
  const rate = h => h.match_sum ? Number(h.win_rate).toFixed(1) + "%" : "—";
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function portrait(hero) {
    const img = new Image();
    img.alt = "";
    img.onerror = () => img.remove();
    img.src = "/ui/heroes/" + encodeURIComponent(hero.hero_name);
    return img;
  }

  // Split along the longer axis at the closest cumulative half of play time.
  function layout(rows, x, y, width, height) {
    if (rows.length === 1) {
      Object.assign(rows[0].tile.style, {left:x+"px", top:y+"px", width:width+"px", height:height+"px"});
      return;
    }
    const sum = rows.reduce((n,r) => n + r.hero.game_time_sec, 0);
    let cut = 1, left = rows[0].hero.game_time_sec;
    while (cut < rows.length-1) {
      const next = left + rows[cut].hero.game_time_sec;
      if (Math.abs(sum/2-next) >= Math.abs(sum/2-left)) break;
      left = next;
      cut++;
    }
    const vertical = width >= height;
    const w = vertical ? width*left/sum : width;
    const h = vertical ? height : height*left/sum;
    layout(rows.slice(0,cut),x,y,w,h);
    layout(rows.slice(cut),vertical ? x+w : x,vertical ? y : y+h,
      vertical ? width-w : width,vertical ? height : height-h);
  }

  function render(data) {
    const all = (data.heroes || []).filter(h => h.game_time_sec > 0).sort((a,b) => b.game_time_sec-a.game_time_sec);
    if (!all.length) throw new Error("该模式下没有英雄使用记录，请尝试其他模式或赛季。");
    const root = el("section","hc");
    const header = el("div","hc-header");
    const period = data.season?.scope === "total" ? "生涯累计" : "第 " + data.season.logical + " 赛季";
    header.append(el("h3","",data.player?.display_name || "英雄云图"),
      el("span","",period + " · " + modes[data.mode]), el("strong","",data.summary));
    const filters = el("div","hc-filters");
    const stats = el("span","hc-stats");
    const legend = el("div","hc-legend");
    legend.append(el("span","","面积代表游玩时长"),el("span","hc-low","胜率低于 50%"),el("span","hc-mid","50%"),el("span","hc-high","高于 50%"));
    const board = el("div","hc-board");
    const info = el("section","hc-info");
    const select = el("select","");
    select.setAttribute("aria-label","查看英雄明细");
    const detail = el("div","hc-detail");
    detail.setAttribute("aria-live","polite");
    info.append(select,detail);
    root.append(header,filters,legend,board,info);
    result.replaceChildren(root);
    let rows = [];
    function resize() {
      if (rows.length && board.clientWidth) layout(rows,0,0,board.clientWidth,board.clientHeight);
    }
    const observer = new ResizeObserver(resize);
    observer.observe(board);
    function show(i) {
      const hero = rows[i].hero;
      select.selectedIndex = i;
      rows.forEach((row,j) => row.tile.setAttribute("aria-pressed",String(i === j)));
      const metrics = el("div","hc-metrics");
      const entries = [["游玩时长",duration(hero.game_time_sec)],["胜率",rate(hero)],
        ["对局",hero.match_sum + " 场 · " + hero.win_sum + " 胜"]];
      if (hero.kda != null) entries.push(["KDA",Number(hero.kda).toFixed(2)]);
      for (const stat of [...(hero.combat || []), ...(hero.special_stats || [])]) {
        if (stat.value != null) entries.push([(stat.unit || "") + stat.label,Number(stat.value).toLocaleString("zh-CN",{maximumFractionDigits:2})]);
      }
      for (const [label,value] of entries) {
        const cell = el("div","");
        cell.append(el("span","",label),el("strong","",value));
        metrics.append(cell);
      }
      detail.replaceChildren(metrics);
      for (const perk of hero.recent_perks || []) {
        detail.append(el("p","hc-perk","近期 " + perk.level + " 级威能 · " + perk.name +
          "（" + perk.pick_count + "/" + perk.sample_count + " 场）"));
      }
    }
    select.onchange = () => show(select.selectedIndex);
    function filter(role, active) {
      for (const button of filters.querySelectorAll("button")) button.setAttribute("aria-pressed",String(button === active));
      const heroes = all.filter(h => !role || h.hero_role === role);
      const sum = heroes.reduce((n,h) => n+h.game_time_sec,0);
      stats.textContent = heroes.length + " 名英雄 · " + duration(sum);
      select.replaceChildren();
      rows = heroes.map((hero,i) => {
        const shade = !hero.match_sum ? "none" : hero.win_rate > 50 ? "high" : hero.win_rate < 50 ? "low" : "mid";
        const tile = el("button","hc-tile hc-"+shade);
        tile.type = "button";
        tile.title = hero.hero_name + " · " + duration(hero.game_time_sec) + " · 胜率 " + rate(hero);
        tile.setAttribute("aria-label",tile.title);
        tile.append(portrait(hero),el("b","",hero.hero_name),el("strong","",rate(hero)),el("small","",duration(hero.game_time_sec)));
        tile.onclick = () => show(i);
        select.add(new Option(hero.hero_name + " · " + (100*hero.game_time_sec/sum).toFixed(1) + "% 时长",String(i)));
        return {hero,tile};
      });
      board.replaceChildren(...rows.map(r => r.tile));
      resize();
      show(0);
    }
    for (const [role,label] of Object.entries({"":"全部", ...roles})) {
      if (role && !all.some(h => h.hero_role === role)) continue;
      const b = el("button","",label);
      b.type = "button";
      b.onclick = () => filter(role,b);
      filters.append(b);
    }
    filters.append(stats);
    filters.firstElementChild.click();
  }

  async function load(identity, signal) {
    const local = Boolean(identity.account);
    const payload = {...identity,mode:fields.cloudMode.value};
    if (local) payload.action = "hero_cloud";
    if (mini) payload.xcxtoken = fields.cloudToken.value.trim();
    else {
      if (fields.season.value) payload.season = Number(fields.season.value);
      payload.include_previous_season = fields.previous.checked;
    }
    const response = await fetch(local ? "/ui/local-profile" : "/api/v2/dashen-hero-treemap", {
      method:"POST", signal, headers:local ? localHeaders() : {"Content-Type":"application/json"},
      body:JSON.stringify(payload)
    });
    const data = await response.json();
    if (signal.aborted) return;
    if (data.error === "hero_treemap_empty") throw new Error("该模式下没有英雄使用记录，请尝试其他模式或赛季。");
    if (!response.ok || !data.ok) throw new Error(data.message || "英雄云图查询失败，请检查玩家和赛季。");
    render(data);
  }
  return {configure,load,mini};
};
