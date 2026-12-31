// Local replay preview. This never uses the account picker or a Dashen session.
(() => {
  const $ = id => document.getElementById(id);
  const panel = $("replayPanel"), status = $("replayStatus"), choice = $("replayChoice");
  const stage = $("replayStage"), detail = $("replayDetail"), content = $("replayContent");
  const gallery = window.__OVERSTATS_UI_BOOTSTRAP__?.matchGallery;
  const maps = new Map((gallery?.map || []).filter(m => m.image).map(m => [m.name, m.image]));
  const cover = $("replayCover");
  let active = false, loaded = false, busy = false, version = 0, controller;
  let records = [], current, timeline, frame, view, record, temporary, eventArt;
  const saveKey = "overstats.replay.save";
  const save = $("saveReplays"), input = $("replayInstance");
  const progress = $("replayProgress"), progressBox = $("replayProgressBox");

  function setPreference(value) {
    save.checked = value;
    $("replayStorage").textContent = value ? "本地保存" : "临时预览";
    $("replaySaveHint").textContent = "";
  }
  function readPreference() {
    try { setPreference(localStorage.getItem(saveKey) === "on"); }
    catch { setPreference(false); }
  }
  readPreference();
  save.onchange = () => {
    try {
      localStorage.setItem(saveKey, save.checked ? "on" : "off");
      setPreference(save.checked);
    } catch {
      setPreference(false);
      $("replaySaveHint").textContent = "浏览器无法保存设置，将使用临时预览。";
    }
  };
  window.addEventListener("storage", e => {if (e.key === saveKey || !e.key) readPreference()});
  $("replayStorage").onclick = () => { $("openSettings").click(); save.focus() };
  const formatTime = ms => [Math.floor(ms / 60000), Math.floor(ms / 1000) % 60]
    .map(value => String(value).padStart(2, "0")).join(":");

  function message(text) {
    status.textContent = text;
    status.hidden = !text;
  }

  function pause() {
    timeline?.pause();
    frame?.contentWindow?.replayControls?.pause();
  }

  async function request(resource, signal) {
    const response = await fetch("/ui/replays/" + resource, {cache: "no-store", signal});
    if (response.status === 403) throw Error("请在本机通过 python run.py --web 打开回放数据。");
    if (!response.ok) throw Error("无法读取本机回放数据，请刷新列表或重新导入。");
    return response;
  }

  function selectView(next) {
    if (!current) return;
    pause();
    const previous = view;
    view = next;
    $("replayTimeline").hidden = current.kind === "events";
    $("replayEvents").hidden = !record.events;
    $("replayTactical").hidden = !current.tactical;
    $("replayBuild").hidden = !current.can_rebuild;
    for (const [key, id] of [["timeline","replayTimeline"], ["events","replayEvents"], ["tactical","replayTactical"]]) {
      $(id).setAttribute("aria-pressed", String(key === view));
    }
    stage.hidden = view === "tactical";
    detail.hidden = !stage.hidden;
    if (stage.hidden) {
      const tick = timeline.tick();
      if (!frame) {
        frame = document.createElement("iframe");
        frame.title = current.map + "战术回放";
        frame.allowFullscreen = true;
        frame.dataset.tick = String(tick);
        frame.src = "/ui/replay-tactical.html";
        detail.replaceChildren(frame);
      } else {
        frame.dataset.tick = String(tick);
        frame.contentWindow.replayControls?.seek(tick);
      }
    } else {
      const tick = previous === "tactical" ? frame?.contentWindow?.replayControls?.tick() : timeline.tick();
      timeline.showEvents(view === "events");
      if (view === "events" && current.tactical && !eventArt) {
        eventArt = loadEventHeroes(record, controller.signal).catch(error => {
          if (error.name !== "AbortError") console.warn("回放英雄信息不可用，保留通用图标。", error);
        });
      }
      if (Number.isFinite(tick)) timeline.seek(tick);
      else timeline.draw();
    }
  }

  function resource(name) {
    if (!current) return "";
    return temporary?.item.code === current.code ? temporary.urls[name] : "/ui/replays/" + current.code + "/" + name;
  }

  async function loadEventHeroes(match, signal) {
    async function unpack(name) {
      const response = await fetch(resource(name), {cache: "no-store", signal});
      if (!response.ok) throw Error("缺少战术数据");
      return new Response(response.body.pipeThrough(new DecompressionStream("gzip")));
    }
    const [data, bytes] = await Promise.all([
      unpack("tactical.gz").then(res => res.json()),
      unpack("positions.gz").then(res => res.arrayBuffer()),
    ]);
    if (signal.aborted || match !== record) return;
    const stride = data.end - data.start + 1;
    const track = new Uint8Array(bytes);
    const players = data.slots || Object.keys(data.names).map(Number);
    const index = new Map(players.map((id, i) => [id, i]));
    if (stride <= 0 || track.length !== players.length * stride * 8 ||
        !players.every(id => data.names[id][0] === match.players[id])) return;
    // Read the hero at the event, including swaps. Never use an adjacent
    // frame across a swap or infer a player from a display name.
    timeline.applyHeroes(match, (id, tick) => {
      if (!Number.isInteger(tick) || tick < data.start || tick > data.end || !data.names[id]) return;
      const offset = (index.get(Number(id)) * stride + tick - data.start) * 8 + 6;
      const hero = track[offset];
      if (hero) return {name: data.heroes[hero]};
      if (tick > data.start && tick < data.end && track[offset-8] && track[offset-8] === track[offset+8]) {
        return {name: data.heroes[track[offset-8]], estimated: true};
      }
    });
  }

  async function selectRecord() {
    const item = records.find(record => record.code === choice.value);
    if (!item) return;
    const ticket = ++version;
    pause();
    controller?.abort();
    controller = new AbortController();
    current = record = view = eventArt = null;
    detail.replaceChildren();
    frame = null;
    content.hidden = true;
    message("正在加载 " + item.map + " · " + item.code + "…");
    try {
      const [module, response] = await Promise.all([
        import("/ui/replay-timeline.js"),
        temporary?.item.code === item.code
          ? fetch(temporary.urls["timeline.gz"], {signal: controller.signal})
          : request(item.code + "/timeline.gz", controller.signal),
      ]);
      const decoded = await new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).json();
      if (ticket !== version) return;
      record = decoded;
      if (record.code !== item.code) throw Error("回放编号不匹配，请重新导入。");
      // The calibrated tactical dataset includes the pre-round interval.
      // Use its original tick domain in both renderers, including the final tick.
      if (item.tactical && item.code === "F1MR8V") {
        record.start = record.track[0][0];
        record.end = 69680;
      }
      current = item;
      const image = maps.get(item.map);
      cover.hidden = !image;
      if (image) cover.src = image.replace("/ui/thumb/map/", "/ui/banner/map/");
      else cover.removeAttribute("src");
      choice.title = item.sample ? "" : item.code.replace("-", ":");
      $("replayMap").textContent = item.map;
      const stats = [item.mode, formatTime((record.end - record.start) * item.tick_ms)];
      if (item.player_count) stats.push(item.player_count + " 人");
      $("replayMode").textContent = stats.join("　");
      timeline ??= module.createTimeline(stage);
      content.hidden = stage.hidden = false;
      detail.hidden = true;
      timeline.show(record);
      selectView(current.kind === "events" ? "events" : "timeline");
      message((record.warnings || []).join(" "));
    } catch (error) {
      if (ticket !== version || error.name === "AbortError") return;
      content.hidden = true;
      message(error.message || "回放载入失败");
    }
  }

  function fillChoices(desired) {
    choice.replaceChildren();
    for (const item of records) {
      const short = item.chunks ? item.code.slice(0, 6) + "…" + item.code.slice(-6) : item.code;
      const label = item.sample ? "斗兽场 · 示例" :
        item.map + "　" + short + (item.saved ? " · 已保存" : item.chunks ? " · 临时" : "");
      const option = new Option(label, item.code);
      option.title = item.code;
      choice.add(option);
    }
    if (records.some(item => item.code === desired)) choice.value = desired;
  }

  function setBusy(value) {
    busy = value;
    $("replayRefresh").disabled = $("replaySubmit").disabled = input.disabled = value;
    $("replayBuild").disabled = value;
    choice.disabled = value || !records.length;
  }

  async function refresh() {
    if (busy) return;
    setBusy(true);
    ++version;
    controller?.abort();
    pause();
    const previous = choice.value;
    content.hidden = progressBox.hidden = true;
    message("正在读取本机回放库…");
    try {
      const reply = await (await request("index")).json();
      records = reply.items;
      if (temporary && !records.some(r => r.code === temporary.item.code)) records.push(temporary.item);
      else if (temporary) forgetTemporary();
      loaded = true;
      const query = new URLSearchParams(location.search);
      fillChoices(previous || query.get("replay"));
      if (records.length) {
        await selectRecord();
        if (!previous && current?.tactical && current.code === query.get("replay") &&
            query.get("view") === "tactical") {
          const tick = Number(query.get("tick"));
          if (Number.isInteger(tick) && tick >= record.start && tick <= record.end) timeline.seek(tick);
          selectView("tactical");
        }
      } else message("请通过实例号导入回放。");
    } catch (error) {
      message(error.message || "读取回放列表失败");
    } finally {
      setBusy(false);
    }
  }

  function forgetTemporary() {
    if (!temporary) return;
    for (const url of Object.values(temporary.urls)) URL.revokeObjectURL(url);
    records = records.filter(r => r !== temporary.item);
    temporary = null;
  }

  function progressMessage(text, percent, failed = false) {
    progressBox.hidden = false;
    progressBox.dataset.error = String(failed);
    progress.hidden = percent === undefined;
    progress.value = percent ?? 0;
    $("replayImportMessage").textContent = text;
  }

  async function importInstance(instance, persist, rebuild = false) {
    const response = await fetch("/ui/replays/import", {
      method: "POST", cache: "no-store", headers: {"Content-Type":"application/json"},
      body: JSON.stringify({instance, save: persist, rebuild})
    });
    if (!response.ok) throw Error((await response.json()).message || "回放导入失败");
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      buffer += value;
      if (!value.includes("\n")) continue;
      let end;
      while ((end = buffer.indexOf("\n")) >= 0) {
        const result = JSON.parse(buffer.slice(0, end));
        buffer = buffer.slice(end + 1);
        if (result.error) throw Error(result.error);
        if (result.item) return result;
        progressMessage(result.message, result.progress);
      }
    }
    throw Error("导入连接已中断，请重试。");
  }

  $("replayImport").onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    const instance = input.value.trim().replace("：", ":").replace(/\s*([:-])\s*/, "$1");
    if (!/^[0-9a-f]{16}[:-][0-9a-f]{16}$/i.test(instance)) {
      progressMessage("实例号格式应为两组 16 位十六进制数，用冒号或短横线分隔。", undefined, true);
      input.focus();
      return;
    }
    await loadInstance(instance, save.checked);
  };

  $("replayBuild").onclick = () => {
    if (!busy && current?.can_rebuild) loadInstance(current.code, true, true);
  };

  async function loadInstance(instance, persist, rebuild = false) {
    setBusy(true);
    pause();
    progressMessage("正在读取回放…", 0);
    try {
      const result = await importInstance(instance, persist, rebuild);
      const item = result.item;
      if (!rebuild) forgetTemporary();
      if (result.assets) {
        temporary = {item, urls:{}};
        for (const [name, encoded] of Object.entries(result.assets)) {
          const bytes = Uint8Array.from(atob(encoded), ch => ch.charCodeAt(0));
          const type = name.endsWith(".png") ? "image/png" : "application/gzip";
          temporary.urls[name] = URL.createObjectURL(new Blob([bytes], {type}));
        }
      }
      records = records.filter(r => r.code !== item.code);
      records.push(item);
      fillChoices(item.code);
      await selectRecord();
      if (rebuild && current?.tactical) selectView("tactical");
      progressBox.hidden = true;
      $("replayImportMessage").textContent = "";
    } catch (error) {
      progressMessage(error.message || "导入失败，请重试。", undefined, true);
    } finally {
      setBusy(false);
    }
  };

  cover.onerror = () => {cover.hidden = true};
  $("replayRefresh").onclick = refresh;
  $("replayTimeline").onclick = () => selectView("timeline");
  $("replayEvents").onclick = () => selectView("events");
  $("replayTactical").onclick = () => selectView("tactical");
  $("replayExpand").onclick = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await panel.requestFullscreen();
    } catch { message("当前浏览器不支持面板全屏，可以使用 F11。"); }
  };
  document.addEventListener("fullscreenchange", () => {
    $("replayExpand").textContent = document.fullscreenElement === panel ? "退出全屏" : "全屏";
  });
  document.addEventListener("visibilitychange", () => {if (document.hidden) pause()});
  choice.onchange = () => {if (!busy) progressBox.hidden = true; selectRecord()};
  window.replayPreview = {
    resource,
    scene: () => timeline?.scene(),
    ultimateIcon: (hero, method) => timeline?.ultimateIcon?.(hero, method),
    setActive(value) {
      if (active === value) return;
      active = value;
      if (!value) pause();
      else if (!loaded) refresh();
      else if (current && view !== "tactical") timeline?.draw();
    }
  };
})();
