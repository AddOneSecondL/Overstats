window.createRankHistory = function (form, result, localHeaders) {
  "use strict";
  const {rankStart:start, rankEnd:end} = form.elements;
  const [first, live] = window.__OVERSTATS_UI_BOOTSTRAP__.rankRange;
  const queues = {
    "preset:tank":"重装", "preset:dps":"输出", "preset:healer":"支援", "open:overall":"开放职责",
    "stadium:tank":"角斗 · 重装", "stadium:dps":"角斗 · 输出", "stadium:healer":"角斗 · 支援"
  };
  // Icon 9 is Emerald, between Platinum and Diamond.
  const tiers = ["", "青铜", "白银", "黄金", "白金", "钻石", "大师", "宗师", "英杰", "翡翠"];
  const arena = ["", "菜鸟", "新秀", "斗士", "精英", "专家", "全明星", "传奇"];
  const order = [0,1,2,3,4,9,5,6,7,8];

  function configure(active, defaults) {
    document.getElementById("rankRange").classList.toggle("hidden", !active);
    start.disabled = end.disabled = !active;
    start.max = end.max = live;
    if (active) {
      start.value = defaults.start_season || first;
      end.value = defaults.end_season || live;
    }
  }
  function el(tag, cls, text) {
    const item = document.createElement(tag);
    if (cls) item.className = cls;
    if (text != null) item.textContent = text;
    return item;
  }
  function rank(raw, stadium) {
    const level = Number(raw?.rank_level);
    const name = (stadium ? arena : tiers)[level];
    if (!name) return null;
    const division = Number(raw.rank_sub_tier);
    const sub = division > 0 && division <= 5 ? division : 0;
    return {name:name + (sub ? " " + sub : ""),
      icon:"/ui/ranks/" + (stadium ? "c" : "") + level + ".png",
      value:(stadium ? level : order.indexOf(level)) * 5 + (sub ? 5 - sub : 0)};
  }
  function badge(value) {
    const label = el("span","rh-badge",value?.name || "—");
    if (value) {
      const icon = new Image();
      icon.alt = "";
      icon.onerror = () => icon.remove();
      icon.src = value.icon;
      label.prepend(icon);
    }
    return label;
  }
  function render(seasons, from, to, player) {
    const records = new Map();
    for (const season of seasons) {
      for (const row of [...(season.competitive?.roles || []), ...(season.stadium?.roles || [])]) {
        const key = row.queue_key;
        if (!Object.hasOwn(queues, key)) continue;
        const stadium = key.startsWith("stadium:");
        if (!records.has(key)) records.set(key, new Map());
        records.get(key).set(Number(season.season), {
          current:rank(row.current, stadium), peak:rank(row.peak, stadium),
          report:row.source === "report", inferred:row.inferred, matches:row.match_sum ?? "—",
          rate:row.match_sum && row.win_rate != null ? Number(row.win_rate).toFixed(1) + "%" : "—"
        });
      }
    }
    const root = el("section","rh");
    result.replaceChildren(root);
    if (!records.size) {
      root.append(el("p","rh-empty","该范围内没有段位记录，请尝试其他赛季。"));
      return;
    }
    const title = el("div","rh-head");
    title.append(el("h3","",player || "段位走势"), el("span","","第 " + from + " 至 " + to + " 赛季"));
    const filters = el("div","rh-filters");
    filters.setAttribute("role","group");
    filters.setAttribute("aria-label","选择排位队列");
    const body = el("div");
    root.append(title,filters,body);
    for (const [key, label] of Object.entries(queues)) {
      if (!records.has(key)) continue;
      const b = el("button","",label);
      b.type = "button";
      b.onclick = () => {
        for (const other of filters.children) other.setAttribute("aria-pressed", String(other === b));
        draw(body,records.get(key),from,to);
      };
      filters.append(b);
    }
    filters.firstElementChild.click();
  }

  function draw(body, map, from, to) {
    const list = Array.from({length:to-from+1}, (_,i) => ({season:from+i,...map.get(from+i)}));
    const detail = el("div","rh-detail");
    const plot = el("div","rh-plot");
    const scroll = el("div","rh-scroll");
    const table = el("table");
    const head = table.createTHead().insertRow();
    for (const name of ["赛季","当前段位","最高段位","场次","胜率"]) head.append(el("th","",name));
    const rows = table.createTBody();
    const legend = el("div","rh-legend");
    legend.append(el("span","","当前段位"),el("span","","最高段位"));
    const scores = list.flatMap(r => [r.current?.value,r.peak?.value]).filter(Number.isFinite);
    const lo = Math.min(...scores), hi = Math.max(...scores);
    const y = v => 84 - (v - lo + 1) * 76 / (hi - lo + 2);
    const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
    svg.setAttribute("viewBox","0 0 100 100");
    svg.setAttribute("preserveAspectRatio","none");
    svg.setAttribute("aria-hidden","true");
    plot.style.minWidth = list.length * 72 + "px";
    plot.append(svg);
    const width = 100 / list.length;
    const buttons = [];
    function focus(i) {
      const item = list[i];
      buttons.forEach((b,j) => b.setAttribute("aria-pressed",String(i === j)));
      detail.replaceChildren(el("strong","","S" + item.season));
      if (!map.has(item.season)) return detail.append("暂无记录");
      detail.append(el("span","",item.report ? "赛季总结 · 结算" : "当前"),badge(item.current),el("span","","最高"),badge(item.peak),
        el("span","",item.matches + " 场"),el("span","","胜率 " + item.rate));
    }
    list.forEach((item,i) => {
      const b = el("button","rh-season");
      b.type = "button";
      b.setAttribute("aria-label","第 " + item.season + " 赛季");
      b.append(el("span","","S" + item.season));
      b.onmouseenter = b.onfocus = b.onclick = () => focus(i);
      buttons.push(b);
      plot.append(b);
      for (const kind of ["peak","current"]) {
        const value = item[kind];
        if (!value) continue;
        const prev = list[i-1]?.[kind];
        if (prev) {
          const line = document.createElementNS(svg.namespaceURI,"line");
          for (const [k,v] of Object.entries({x1:(i-.5)*width,x2:(i+.5)*width,y1:y(prev.value),y2:y(value.value)}))
            line.setAttribute(k,v);
          line.setAttribute("class",kind);
          svg.append(line);
        }
        const dot = el("i",kind);
        dot.style.top = y(value.value) + "%";
        b.append(dot);
      }
      if (!map.has(item.season)) return;
      const tr = rows.insertRow(0);
      tr.insertCell().textContent = "S" + item.season + (item.inferred ? " · 赛季总结（队列推断）" : item.report ? " · 赛季总结" : "");
      tr.insertCell().append(badge(item.current));
      tr.insertCell().append(badge(item.peak));
      tr.insertCell().textContent = item.matches;
      tr.insertCell().textContent = item.rate;
    });
    detail.setAttribute("aria-live","polite");
    const axis = el("div","rh-axis");
    const labels = new Map();
    for (const item of list) {
      for (const value of [item.current, item.peak]) {
        if (value) labels.set(value.value, value.name);
      }
    }
    let previous = -Infinity;
    for (const score of [...labels.keys()].sort((a,b) => b-a)) {
      const position = y(score);
      if (position - previous < 13) continue;
      const label = el("span","",labels.get(score));
      label.style.top = position + "%";
      axis.append(label);
      previous = position;
    }
    scroll.append(plot);
    const chart = el("div","rh-chart");
    chart.append(axis,scroll);
    const tableBox = el("div","rh-scroll");
    tableBox.append(table);
    body.replaceChildren(detail,legend,chart,tableBox);
    if (!scores.length) chart.replaceChildren(el("p","rh-empty","暂无已定级的赛季"));
    focus(list.findLastIndex(item => map.has(item.season)));
    scroll.scrollLeft = scroll.scrollWidth;
  }

  async function load(identity, signal) {
    const from = Number(start.value || first), to = Number(end.value || live);
    if (from > to) throw new Error("开始赛季不能晚于结束赛季");
    const local = Boolean(identity.account);
    const response = await fetch(local ? "/ui/local-profile" : "/api/v2/dashen-rank-history", {
      method:"POST", signal, headers: local ? localHeaders() : {"Content-Type":"application/json"},
      body:JSON.stringify({...identity, ...(local ? {action:"rank"} : {}),start_season:from,end_season:to})
    });
    const data = await response.json();
    if (signal.aborted) return;
    if (!response.ok || !data.ok) throw new Error(data.message || "段位查询失败，请检查玩家和赛季范围");
    const player = local ? form.elements.storedAccount.selectedOptions[0]?.text : identity.bnet_id;
    render(data.seasons || [],from,to,player);
    if (data.unavailable_reports?.length) {
      result.prepend(el("p","rh-empty","赛季总结暂时无法读取：" + data.unavailable_reports.map(s => "S" + s).join("、")));
    }
  }
  return {configure,load};
};
