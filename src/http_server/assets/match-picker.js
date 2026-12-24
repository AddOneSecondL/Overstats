function setupMatchPickers(controls, catalog) {
  if (!catalog) return () => {};
  const roles = {tank:"重装", dps:"输出", healer:"支援"};
  const titles = {hero:"英雄", role:"职责", map:"地图", map_mode:"地图玩法", mode:"比赛模式", result:"对局结果"};
  const roleKeys = Object.keys(roles);
  const modes = [...new Set([...Object.keys(catalog.icons), ...catalog.map.map(m => m.group)])]
    .filter(m => m !== "其他" && catalog.map.some(row => row.group === m));
  const glyph = id => id ? "/ui/glyph/" + id : "";
  const options = {
    hero:catalog.hero, map:catalog.map,
    role:roleKeys.map(id => ({name:roles[id], image:glyph(id), group:id})),
    map_mode:modes.map(name => ({name, image:glyph(catalog.icons[name])})),
  };
  for (const key of ["mode", "result"]) {
    options[key] = Array.from(controls[key].options).filter(o => o.value).map(o => ({name:o.value}));
  }
  const marks = {"胜利":"✓","失败":"×","平局":"＝","快速":"ϟ","竞技":"★","角斗领域":"◆","角斗快速":"ϟ","角斗竞技":"★"};
  const triggers = {};
  function make(tag, cls, text) {
    const el = document.createElement(tag);
    el.className = cls;
    if (text) el.textContent = text;
    if (tag === "button") el.type = "button";
    return el;
  }
  function visual(item, kind) {
    const art = make("span", "pick-art", item.image ? "" : marks[item.name] || item.name.slice(0, 1));
    art.dataset.kind = kind;
    art.dataset.tone = item.group || item.name;
    if (!item.image && kind === "map" && catalog.icons[item.group]) {
      art.replaceChildren(visual({name:item.group, image:glyph(catalog.icons[item.group])}, "map_mode"));
    }
    if (item.image) {
      const img = new Image();
      img.alt = "";
      img.loading = "lazy";
      img.decoding = "async";
      img.onerror = () => { art.textContent = item.name.slice(0, 1); };
      img.src = item.image;
      art.append(img);
    }
    return art;
  }
  const dialog = make("dialog", "match-picker");
  dialog.setAttribute("aria-labelledby", "pickTitle");
  const head = make("div","pick-head");
  const title = make("h2",""); title.id = "pickTitle";
  const search = make("input","pick-search");
  search.type = "search";
  search.maxLength = 256;
  const clear = make("button","pick-clear","不限");
  const close = make("button","pick-close","×");
  close.setAttribute("aria-label","关闭选择器");
  close.onclick = () => dialog.close();
  head.append(title, search, clear, close);
  const tabs = make("div","pick-tabs");
  const body = make("div","pick-body");
  dialog.append(head, tabs, body);
  document.body.append(dialog);
  dialog.onclick = e => {
    const r = dialog.getBoundingClientRect();
    if (e.target === dialog && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)) dialog.close();
  };
  let kind, group;
  function canonical(key, value) {
    const aliases = catalog.aliases?.[key] || {};
    return Object.hasOwn(aliases, value) ? aliases[value] : value;
  }
  function parentGroup(key) {
    if (key === "hero") return roleKeys.find(id => roles[id] === controls.role.value) || "";
    if (key === "map") return canonical("map_mode", controls.map_mode.value);
    return "";
  }
  function available(key) {
    const parent = parentGroup(key);
    return parent ? options[key].filter(item => item.group === parent) : options[key];
  }
  function refresh() {
    for (const [key, button] of Object.entries(triggers)) {
      const input = controls[key];
      const name = canonical(key, input.value);
      const found = available(key).find(item => item.name === name);
      if (parentGroup(key) && !found) input.value = "";
      const value = input.value;
      button.classList.toggle("picked", !!value);
      button.replaceChildren();
      if (found) button.append(visual(found, key));
      button.append(make("span","pick-name",value || "全部"));
      button.title = value || "全部";
      button.setAttribute("aria-label", titles[key] + " " + button.title);
    }
  }
  function choose(value) {
    const input = controls[kind];
    input.value = value;
    input.dispatchEvent(new Event("input",{bubbles:true}));
    input.dispatchEvent(new Event("change",{bubbles:true}));
    refresh();
    dialog.close();
  }
  clear.onclick = () => choose("");
  function draw() {
    const text = search.value.trim().toLowerCase();
    const grouped = kind === "hero" || kind === "map";
    const groups = kind === "hero" ? roleKeys : [...modes, "其他"];
    const term = canonical(kind, search.value.trim()).toLowerCase();
    const matches = available(kind).filter(item => item.name.toLowerCase().includes(term) ||
      item.name.toLowerCase().includes(text));
    body.replaceChildren();
    for (const tab of tabs.children) tab.setAttribute("aria-pressed", String(tab.dataset.group === group));
    for (const id of grouped ? (group ? [group] : groups) : [""]) {
      const items = matches.filter(item => !id || item.group === id);
      if (!items.length) continue;
      if (grouped) {
        const heading = make("h3","pick-heading");
        const label = roles[id] || id;
        const icon = glyph(roles[id] ? id : catalog.icons[id]);
        if (icon) heading.append(visual({name:label, image:icon, group:id}, "role"));
        heading.append(label, make("small","",String(items.length)));
        body.append(heading);
      }
      const grid = make("div","pick-grid");
      for (const item of items) {
        const tile = make("button","pick-tile");
        tile.setAttribute("aria-pressed", String(canonical(kind, controls[kind].value) === item.name));
        tile.append(visual(item,kind),make("span","pick-caption",item.name));
        tile.onclick = () => choose(item.name);
        grid.append(tile);
      }
      body.append(grid);
    }
    if (!body.childElementCount && parentGroup(kind)) {
      body.append(make("p", "pick-empty", "没有匹配项"));
    } else if (!body.childElementCount && text) {
      const custom = make("button","pick-clear","使用「" + search.value.trim() + "」");
      custom.type = "button";
      custom.onclick = () => choose(search.value.trim());
      body.append(custom);
    }
    body.scrollTop = 0;
  }
  search.oninput = draw;
  search.onkeydown = e => {
    if (e.key !== "Enter" || e.isComposing || !search.value.trim()) return;
    e.preventDefault();
    const tiles = body.querySelectorAll(".pick-tile");
    if (tiles.length === 1) tiles[0].click();
    else if (!parentGroup(kind) && ["hero","map","map_mode"].includes(kind)) choose(search.value.trim());
  };
  function open(key) {
    kind = key;
    group = parentGroup(key);
    dialog.dataset.kind = key;
    title.textContent = "选择" + titles[key];
    search.placeholder = "搜索" + titles[key];
    search.setAttribute("aria-label", search.placeholder);
    search.value = "";
    search.hidden = !["hero","map","map_mode"].includes(key);
    tabs.replaceChildren();
    if (!group && (key === "map" || key === "hero")) {
      const groups = key === "hero" ? roleKeys : [...modes,"其他"];
      for (const id of ["", ...groups]) {
        if (id && !options[key].some(item => item.group === id)) continue;
        const tab = make("button","",roles[id] || id || "全部");
        tab.dataset.group = id;
        tab.onclick = () => { group = id; draw(); };
        tabs.append(tab);
      }
    }
    draw();
    dialog.showModal();
    tabs.scrollLeft = 0;
    if (!search.hidden && matchMedia("(pointer:fine)").matches) search.focus();
    else close.focus();
  }
  for (const key of Object.keys(titles)) {
    const input = controls[key];
    const button = triggers[key] = make("button","pick-trigger");
    button.setAttribute("aria-haspopup","dialog");
    const label = input.parentElement;
    const wrap = make("div","pick-field");
    wrap.append(make("span","",titles[key]), button, input);
    label.replaceWith(wrap);
    input.classList.add("hidden");
    button.onclick = () => open(key);
  }
  return refresh;
}
