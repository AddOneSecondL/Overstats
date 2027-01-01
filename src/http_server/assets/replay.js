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
  let battleRequest, combatRequest;
  const saveKey = "overstats.replay.save";
  const save = $("saveReplays"), input = $("replayInstance");
  const progress = $("replayProgress"), progressBox = $("replayProgressBox");
  const scan = setupConsoleScan();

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

  // Fetch once per selected record. Both timelines share this promise, including
  // when the tactical iframe is opened before the local analysis completes.
  async function mountWaves(host, options, ready) {
    const item = current, signal = controller.signal;
    if (!item?.tactical || options.hi <= options.lo) return;
    try {
      battleRequest ??= fetch("/ui/replays/review", {
        method: "POST", headers: {"Content-Type":"application/json"}, cache: "no-store",
        signal: AbortSignal.any([signal, AbortSignal.timeout(20000)]),
        body: JSON.stringify({action:"battles", scope:"global", code:item.code, preview:item.review_preview || ""}),
      }).then(async response => {
        const data = await response.json();
        if (!response.ok || !data.ok || !Array.isArray(data.battles)) throw Error(data.message || "读取团战失败");
        return data;
      });
      const [{battles:waves, objective}, {createWaveBar}] = await Promise.all([battleRequest, import("/ui/replay-waves.js")]);
      if (signal.aborted || !host.isConnected) return;
      if (objective) options.onObjective?.(objective);
      if (waves.length) ready(createWaveBar(host, waves, options));
      else host.textContent = "未识别到团战";
      host.hidden = false;
    } catch (error) {
      if (signal.aborted || !host.isConnected) return;
      battleRequest = null;
      const retry = host.ownerDocument.createElement("button");
      retry.type = "button";
      retry.textContent = "重新读取团战";
      retry.title = error.message;
      retry.onclick = () => { host.hidden = true; mountWaves(host, options, ready); };
      host.replaceChildren(retry);
      host.hidden = false;
    }
  }

  function playWave(wave) {
    timeline.seek(wave.start);
    selectView("tactical");
    const controls = frame.contentWindow.replayControls;
    if (controls?.playWave) controls.playWave(wave);
    else frame.dataset.pendingWaveEnd = String(wave.end);
  }

  function selectView(next) {
    if (!current) return;
    pause();
    const previous = view;
    view = next;
    $("replayTimeline").hidden = current.kind === "events";
    $("replayEvents").hidden = !record.events;
    $("replayTactical").hidden = !current.tactical;
    $("replayReview").hidden = !current.tactical;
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
        frame.addEventListener("load", event => scan.listen(event.target.contentDocument));
        frame.title = current.map + "战术回放";
        frame.allowFullscreen = true;
        frame.dataset.replayCode = current.code;
        frame.dataset.reviewPreview = current.review_preview || "";
        frame.dataset.tick = String(tick);
        frame.src = "/ui/replay-tactical.html";
        detail.replaceChildren(frame);
      } else {
        frame.dataset.tick = String(tick);
        frame.contentWindow.replayControls?.seek(tick);
      }
    } else {
      if (frame) delete frame.dataset.pendingWaveEnd;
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

  function openReview(scope) {
    if (!current?.tactical) return;
    if (view !== "tactical") selectView("tactical");
    const controls = frame.contentWindow?.replayControls;
    if (controls?.review) controls.review(scope);
    else frame.dataset.pendingReview = scope;
  }

  function resource(name) {
    if (!current) return "";
    return temporary?.item.code === current.code ? temporary.urls[name] : "/ui/replays/" + current.code + "/" + name;
  }

  // Both the combat feed and scoreboard use the same participant evidence.
  // Only the original calibrated recording predates the participants field.
  function participantsFor(data) {
    if (data.participants) return data.participants;
    if (data.stats?.source?.manifest_sha256 !== "59b4c29dd7b8132eb80ab68699b60d320b51557c8bec952828163cffcaa6f5b9") return null;
    return {
      3686:[5],4839:[1],4901:[4,10],6654:[5],7085:[5],9444:[10],9963:[10,5],
      10788:[2,1,8],10969:[11,4],14456:[2,9,12],14560:[4],14862:[3,9],15326:[11],15770:[2,9],
      16472:[12],17519:[3,12],17679:[3,2],18401:[2,8],18585:[8,3],19910:[7,5],21672:[3,1,2],
      21768:[3,1,2],21773:[3,2],21793:[1,12,3,2],21882:[10,4,5],22683:[9,8,2],23305:[5,10,11],26226:[8,9],
      26237:[11],26509:[8,3,12],26658:[3,9,8,1],27123:[1,3,8],28902:[9,8,3],30926:[4],31935:[10,4],
      33206:[8],33410:[3,2],34027:[2,8],34750:[8,1],34865:[3,9],38370:[4],38628:[12],
      38900:[3,9,12],39252:[12],41199:[3,12],43287:[8,1,12],43390:[11,4],46435:[4,11,7,5],47508:[4,11],
      47816:[3],50532:[7],51040:[2,8,3],55454:[12,8,3],55887:[8],56311:[8,3,1],57017:[3],
      58440:[12],59114:[3,12],60444:[1,8,12],60884:[3,1,8,12],60982:[3,8],61111:[8,9],61383:[8],
      62671:[3,12],66266:[8,12,3],67838:[8,2],69660:[8],70730:[2],72526:[12],75243:[5],
      76360:[4],77216:[11,4],77894:[4],79649:[6,11,7],81375:[4,6],81404:[4],83233:[11,5],
      83585:[11],84875:[5],85977:[11,4],86460:[3],86935:[5],88401:[9],88702:[8],
      89941:[3,12],90153:[3,2,1],90477:[8,12,3]
    };
  }

  async function readCombat(match, signal) {
    async function unpack(name) {
      const response = await fetch(resource(name), {cache: "no-store", signal});
      if (!response.ok) throw Error("缺少战术数据");
      return new Response(response.body.pipeThrough(new DecompressionStream("gzip")));
    }
    const [data, bytes] = await Promise.all([
      unpack("tactical.gz").then(res => res.json()),
      unpack("positions.gz").then(res => res.arrayBuffer()),
    ]);
    signal.throwIfAborted();
    const stride = data.end - data.start + 1;
    const track = new Uint8Array(bytes);
    const players = data.slots || Object.keys(data.names).map(Number);
    const index = new Map(players.map((id, i) => [id, i]));
    if (stride <= 0 || track.length !== players.length * stride * 8 ||
        !players.every(id => data.names[id][0] === match.players[id])) throw Error("战术数据与玩家名单不匹配");
    return {data, track, stride, index, participants:participantsFor(data)};
  }

  function combatFor(match, signal) {
    return combatRequest ??= readCombat(match, signal).catch(error => {
      if (match === record) combatRequest = null;
      throw error;
    });
  }

  async function loadEventHeroes(match, signal) {
    const {data, track, stride, index} = await combatFor(match, signal);
    if (signal.aborted || match !== record) return;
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

  async function openStats() {
    if (!record || busy || !active) return;
    pause();
    const match = record, item = current, signal = controller.signal;
    const player = view === "tactical" && frame?.contentWindow?.replayControls;
    const tick = player ? player.tick() : timeline.tick();
    const doc = frame && document.fullscreenElement === frame ? frame.contentDocument : document;
    if (doc.getElementById("replayStatsSheet")) return;
    const sheet = doc.createElement("dialog");
    sheet.id = "replayStatsSheet";
    sheet.setAttribute("aria-label", "数据统计");
    sheet.setAttribute("closedby", "any");
    sheet.textContent = "正在统计对局数据…";
    doc.body.append(sheet);
    const close = () => sheet.close();
    signal.addEventListener("abort", close, {once:true});
    sheet.onclose = () => { signal.removeEventListener("abort", close); sheet.remove(); };
    sheet.showModal();
    try {
      const [stats, pack] = await Promise.all([
        import("/ui/replay-stats.js"), item.tactical ? combatFor(match, signal) : null,
      ]);
      if (!sheet.open || signal.aborted || record !== match) return;
      stats.showScoreboard(sheet, {match, item, tick, pack, gallery});
    } catch (error) {
      if (!sheet.open || signal.aborted) return;
      const button = doc.createElement("button");
      button.textContent = "关闭";
      button.onclick = close;
      sheet.replaceChildren("无法读取本局统计，请刷新页面或重新导入回放。", button);
      console.warn("回放统计加载失败", error);
    }
  }

  async function selectRecord() {
    const item = records.find(record => record.code === choice.value);
    if (!item) return;
    const ticket = ++version;
    pause();
    controller?.abort();
    controller = new AbortController();
    battleRequest = null;
    combatRequest = null;
    $("replayStats").disabled = true;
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
      timeline.show(record, item.tactical ? {mountWaves, playWave} : null);
      selectView(current.kind === "events" ? "events" : "timeline");
      $("replayStats").disabled = false;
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
    if (value) scan.reset();
    $("replayRefresh").disabled = $("replayScan").disabled = $("replaySubmit").disabled = input.disabled = value;
    $("replayBuild").disabled = value;
    $("replayStats").disabled = value || !record || content.hidden;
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
          if (["global", "personal", "local"].includes(query.get("review"))) openReview(query.get("review"));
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
    if (busy || $("replaySubmit").disabled) return;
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
  $("replayStats").onclick = openStats;
  $("replayTimeline").onclick = () => selectView("timeline");
  $("replayEvents").onclick = () => selectView("events");
  $("replayTactical").onclick = () => selectView("tactical");
  $("replayReview").onclick = () => openReview("global");
  $("replayAISettings")?.addEventListener("click",async()=>{
    pause();
    try {
      const {openReplayAI}=await import("/ui/replay-ai.js");
      await openReplayAI({code:current?.code, onChange:state=>frame?.contentWindow?.replayControls?.refreshAI(state)});
    }catch{message("无法载入复盘 AI 设置，请检查本机服务并刷新。")}
  });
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
    resource, mountWaves, openStats, participantsFor,
    scene: () => timeline?.scene(),
    abilityIcon: (hero, method) => timeline?.abilityIcon?.(hero, method),
    setActive(value) {
      if (active === value) return;
      active = value;
      if (!value) { pause(); scan.reset(); }
      else if (!loaded) refresh();
      else if (current && view !== "tactical") timeline?.draw();
    }
  };

  // Only the active replay form consumes a user-initiated paste/drop.
  // A scan never submits the form or stores the image.
  function setupConsoleScan() {
    const toggle = $("replayScan"), zone = $("replayScanDrop"), file = $("replayScanFile");
    const paste = $("replayScanPaste"), hint = $("replayPasteHint");
    const result = $("replayScanResult"), list = $("replayScanRows"), notice = $("replayScanMessage");
    const submit = $("replaySubmit");
    let reader, revision = 0, pasteRequest = 0, filled = "";

    function showZone(open) {
      ++pasteRequest;
      paste.disabled = false;
      hint.textContent = "";
      toggle.setAttribute("aria-expanded", String(open));
      zone.classList.remove("is-dropping");
      zone.hidden = !open;
    }

    function dragging(value) {
      zone.classList.toggle("is-dropping", value);
      zone.hidden = !value && toggle.getAttribute("aria-expanded") !== "true";
    }

    function reset() {
      ++revision;
      showZone(false);
      result.hidden = true;
      result.removeAttribute("aria-busy");
      result.removeAttribute("data-error");
      notice.textContent = "";
      list.replaceChildren();
      submit.disabled = busy;
    }

    function strip(src, x, y, width, label) {
      const img = document.createElement("canvas");
      img.width = width;
      img.height = 12;
      img.style.width = (width * 1.5 + 6) + "px";
      img.setAttribute("aria-label", label);
      img.getContext("2d").drawImage(src, x, y, width, 12, 0, 0, width, 12);
      return img;
    }

    function display(rows, src) {
      const multi = rows.length > 1;
      function fill(row, button) {
        filled = input.value = row.id;
        submit.disabled = false;
        for (const item of list.querySelectorAll("button")) {
          item.setAttribute("aria-pressed", String(item === button));
          item.lastChild.textContent = item === button ? "已选" : "选择";
        }
        notice.textContent = (row.code ? row.code + " · " : "") + "已填入实例号，核对后再导入。";
      }
      if (multi) notice.textContent = "识别到 " + rows.length + " 局，请按分享码选择一局。";
      for (const row of rows) {
        const item = document.createElement(multi ? "button" : "div");
        item.className = "rp-scan-row";
        const label = document.createElement("strong");
        label.textContent = row.kind === "share" ? row.code || "核对原码" :
          row.kind === "note" ? "备注成功" : row.verified ? "导入 · 清单一致" : "导入记录";
        item.append(label);
        if (src && row.kind === "share") item.append(strip(src, row.x + 36 * 7, row.y + 26, 6 * 7, "原图分享码"));
        if (multi) {
          const id = document.createElement("code");
          id.textContent = row.id;
          item.append(id);
        }
        if (src) item.append(strip(src, row.x, row.y + 26, 33 * 7, "原图实例号"));
        if (row.times > 1) item.append("已合并 " + row.times + " 条相同记录");
        if (multi) {
          item.type = "button";
          item.setAttribute("aria-pressed", "false");
          item.onclick = () => fill(row, item);
          const action = document.createElement("small");
          action.textContent = "选择";
          item.append(action);
        }
        list.append(item);
      }
      if (!multi) fill(rows[0]);
    }

    async function read(files, text = "") {
      reset();
      const ticket = revision;
      if (filled && input.value === filled) input.value = "";
      filled = "";
      progressBox.hidden = true;
      result.hidden = false;
      result.setAttribute("aria-busy", "true");
      submit.disabled = true;
      notice.textContent = "正在本机识别…";
      if (toggle.getBoundingClientRect().bottom < 0) toggle.scrollIntoView({block:"start"});
      let src;
      try {
        reader ??= createConsoleReader();
        if (files.length > 1) throw new reader.Problem("每次只能识别一张 PNG 截图。");
        if (files.length) src = await reader.decode(files[0]);
        if (ticket !== revision) return;
        display(reader.unique(src ? reader.scan(src) : reader.fromText(text)), src);
      } catch (error) {
        if (ticket !== revision) return;
        result.setAttribute("data-error", "");
        notice.textContent = reader && error instanceof reader.Problem ? error.message : "无法读取截图，请用原始 PNG 重试。";
        if (input.value) notice.textContent += " 已保留原输入。";
        submit.disabled = busy;
      } finally {
        if (src) src.width = src.height = 0;
        if (ticket === revision) result.removeAttribute("aria-busy");
      }
    }

    function available(doc = document) {
      return active && !busy && !document.querySelector("dialog[open]") &&
        (doc === document || !doc.querySelector("dialog[open]"));
    }
    toggle.onclick = () => showZone(zone.hidden);
    $("replayScanPick").onclick = () => file.click();
    paste.onclick = async () => {
      if (!available()) return;
      const ticket = ++pasteRequest;
      paste.disabled = true;
      hint.textContent = "";
      try {
        const items = await navigator.clipboard.read();
        if (ticket !== pasteRequest) return;
        const pictures = items.filter(item => item.types.includes("image/png"));
        if (pictures.length !== 1) {
          hint.textContent = pictures.length ? "请一次只复制一张截图。" : "剪贴板里没有 PNG 图片。请用 Win+Shift+S 截图后再粘贴。";
          return;
        }
        const image = await pictures[0].getType("image/png");
        if (ticket === pasteRequest && available()) read([image]);
      } catch {
        if (ticket === pasteRequest) hint.textContent = "无法直接读取剪贴板。请按 Ctrl+V 粘贴截图，或拖入 PNG。";
      } finally {
        if (ticket === pasteRequest) paste.disabled = false;
      }
    };
    file.onchange = () => {
      const files = Array.from(file.files);
      file.value = "";
      if (available() && files.length) read(files);
    };
    input.addEventListener("input", () => { filled = ""; reset(); });
    $("replayScanClose").onclick = () => { reset(); input.focus(); };
    function onPaste(event) {
      if (!available(event.currentTarget) || event.defaultPrevented || !event.clipboardData) return;
      if (event.target !== input && event.target.closest?.("input, textarea, [contenteditable]")) return;
      const files = transferFiles(event.clipboardData);
      const text = files.length ? "" : event.clipboardData.getData("text/plain");
      if (!files.length && !/\|\s*InstanceID\s*\|/.test(text)) return;
      event.preventDefault();
      read(files, text);
    }

    function transferFiles(data) {
      if (data.files.length) return Array.from(data.files);
      return Array.from(data.items).filter(item => item.kind === "file").map(item => item.getAsFile()).filter(Boolean);
    }

    function onDrag(event) {
      if (!active || !event.dataTransfer?.types.includes("Files")) return;
      // Never let a dropped file navigate away from an active replay.
      event.preventDefault();
      const ready = available(event.currentTarget);
      event.dataTransfer.dropEffect = ready ? "copy" : "none";
      dragging(ready && event.type !== "drop");
      if (ready && event.type === "drop") read(transferFiles(event.dataTransfer));
    }

    // Paste and drop events in the tactical view do not bubble out of its iframe.
    function listen(doc) {
      if (!doc) return;
      doc.addEventListener("paste", onPaste);
      for (const type of ["dragenter", "dragover", "drop"]) doc.addEventListener(type, onDrag);
      doc.addEventListener("dragleave", event => {
        if (!event.relatedTarget) dragging(false);
      });
    }
    listen(document);
    window.addEventListener("pagehide", reset);
    return {reset, listen};
  }

  // Recognize the game's 7×12 Console font, with 13 pixels between baselines.
  // Each hex mask holds 84 pixels from the screenshot assistant, top left at bit 0.
  function createConsoleReader() {
    const glyphs = {
      " ": "000000000000000000000", "-": "000000000f80000000000", ".": "000020400000000000000",
      "/": "000810408204102081000", "0": "0000e2244a95224470000", "1": "0001f08102040a1820000",
      "2": "0001f0208208204470000", "3": "0000e224080c204470000", "4": "0001020fc892286080000",
      "5": "0000e224080f0204f8000", "6": "0000e224488f020860000", "7": "0000204102081040f8000",
      "8": "0000e224488e224470000", "9": "000061040f11224470000", ":": "000040800004080000000",
      "a": "0001e2244f101c0000000", "b": "0000f22448911e0408100", "c": "0000e22040911c0000000",
      "d": "0001e22448913c4081000", "e": "0000e2204f911c0000000", "f": "0000204081021e0811c00",
      "g": "4081e22448913c0000000", "h": "0001122448911e0408100", "i": "0000408102040c0000400",
      "j": "1c4081020408180000800", "l": "000040810204081020600", "m": "00024c993264b70000000",
      "n": "0001122448911e0000000", "o": "0000e22448911c0000000", "p": "0408f22448911e0000000",
      "r": "0000102040931a0000000", "s": "0000f20203013c0000000", "t": "0001c04081023c0810000",
      "u": "0001e2244891220000000", "w": "0001136ab264c10000000", "y": "4081e2244891220000000",
      "z": "0001f04104103e0000000", "|": "102040810204081020400", "E": "0001f020408f0204f8000",
      "M": "00020c19326ad5c78c000", "C": "0001c44040810288e0000", "R": "000212224791224478000",
      "I": "0000e0810204081070000", "D": "0000f22850a1424478000", "L": "0001f0204081020408000",
      "k": "00011121c289220408100", "G": "0001c4485c810288e0000", "N": "0003162a54a54a8d18000",
      "A": "000214284f12243060000", "Y": "00004081020a228304000", "K": "000212224385124508000",
      "Z": "0003f02082082081f8000", "Q": "0102c24850a1424860000", "T": "0000408102040811fc000",
      "V": "000040828511228304000", "S": "0001e4280c060284f0000", "P": "000010204791224478000",
      "H": "0002142850bf428508000", "X": "00021424860c248508000", "B": "0001f428509f224478000"
    };
    const font = {}, letters = new Map();
    for (const [symbol, hex] of Object.entries(glyphs)) {
      const bits = Array.from(BigInt("0x" + hex).toString(2).padStart(84, "0")).reverse().join("");
      font[symbol] = bits;
      letters.set(bits, symbol);
    }
    const pattern = Uint8Array.from([..."InstanceID"].map(c => font[c].slice(28,35)).join(""), Number);
    const firstBit = pattern.indexOf(1);
    const header = "| InstanceID" + " ".repeat(24) + "| ";
    const noteTitle = "Edit Match Comment Result";
    const validID = id => /^[a-f0-9]{16}:[a-f0-9]{16}$/.test(id) && !id.split(":").includes("0".repeat(16));
    const cap = 40 * 1024 * 1024;
    class Problem extends Error {}
    function check(ok, msg) { if (!ok) throw new Problem(msg); }

    async function decode(file) {
      const bad = "请选择原分辨率的单帧 PNG。请勿用聊天软件转存或缩放图片。";
      check(file && file.size > 32, bad);
      check(file.size <= cap, "截图太大，请截取表格区域，文件最多 40 MB。");
      const bytes = new Uint8Array(await file.arrayBuffer());
      const dv = new DataView(bytes.buffer);
      check(dv.getUint32(0) === 0x89504e47 && dv.getUint32(4) === 0x0d0a1a0a &&
            dv.getUint32(8) === 13 && dv.getUint32(12) === 0x49484452, bad);
      const w = dv.getUint32(16), h = dv.getUint32(20);
      check(w > 0 && h > 0 && w <= 8192 && h <= 4320 && w*h <= 19000000,
            "图片尺寸太大，请只截表格区域并保留原始像素。");
      for (let p = 8; p + 12 <= bytes.length;) {
        const size = dv.getUint32(p), type = dv.getUint32(p+4);
        check(p+size+12 <= bytes.length && type !== 0x6163544c, bad);
        if (type === 0x49454e44) break;
        p += size+12;
      }
      const bitmap = await createImageBitmap(file, {colorSpaceConversion:"none"});
      try {
        check(bitmap.width === w && bitmap.height === h, bad);
        const src = document.createElement("canvas");
        src.width = w;
        src.height = h;
        src.getContext("2d",{willReadFrequently:true}).drawImage(bitmap,0,0);
        return src;
      } finally { bitmap.close(); }
    }

    function checkAddress(right, id) {
      const pos = right.indexOf("https:/");
      if (pos < 0) {
        check(!right.includes("manifest.json"), "清单列的开头不清楚，无法复核。请重新截取原图。");
        return false;
      }
      const end = right.indexOf(" |",pos);
      if (end < 0) return false;
      const address = right.slice(pos,end);
      const parts = /^https:\/{1,2}ow-replays(?:-(?:chengdu|shenzhen|beijing))?\.necdn\.leihuo\.netease\.com\/([a-f0-9]{4})\/[0-9]{4,8}\/([a-f0-9]{16})-([a-f0-9]{16})\/manifest\.json$/.exec(address);
      check(parts && parts[2]+":"+parts[3] === id && parts[1] === [...id.slice(-4)].reverse().join(""),
            "清单列无法与实例号核对。请只截同一局的清晰原图。");
      return true;
    }

    function scan(src) {
      const w = src.width, h = src.height;
      const raw = src.getContext("2d").getImageData(0,0,w,h).data;
      const mask = new Uint8Array(w*h);
      for (let k = 0, j = 0; k < mask.length; k++, j+=4)
        mask[k] = raw[j]>=225 && raw[j+1]>=225 && raw[j+2]>=225 && raw[j+3]>=225 ? 1 : 0;
      const rows = [];
      let candidates = 0;
      scan: for (let at = 4*w+firstBit; at < w*h;) {
        const hit = mask.indexOf(1,at);
        if (hit < 0) break;
        at = hit+1;
        const i = hit-firstBit;
        for (let j=0; j<pattern.length; j++)
          if (pattern[j]!==mask[i+j]) continue scan;
        const x = i%w, y = Math.floor(i/w)-4;
        if (x<14 || x+70>w || y<0) continue;
        check(++candidates<=256, "候选行过多，请截取一条完整记录。");
        function cell(k,dy) {
          if (x+k*7<0 || x+(k+1)*7>w || y+dy<0 || y+dy+12>h) return "?";
          let bits = "", start = (y+dy)*w+x+k*7;
          for (let r = 0; r<12; r++,start+=w)
            for (let col=0;col<7;col++) bits += mask[start+col];
          return letters.get(bits) ?? "?";
        }
        function line(start,end,dy=0) {
          let s="";
          for (let col=start; col<end; col++) s+=cell(col,dy);
          return s;
        }
        if (line(0,10)!=="InstanceID") continue;
        const entry = {x, y};
        const headerEnd = "请保留左边竖线、InstanceID 和右边一整列，包含表头和数据行。";
        check(line(-2,36)===header,headerEnd);
        const id = line(0,33,26);
        check(validID(id) &&
              line(-2,0,26)==="| " && line(33,36,26)===" | ",
              "实例号缺字或不清楚。请用原始 PNG，保留完整数据行。");
        entry.id = id;
        if (line(36,42)==="Map  |") {
          check(line(40,42,26)===" |",headerEnd);
          entry.kind="import";
          entry.verified=checkAddress(line(42,Math.min(260,Math.floor((w-x)/7)),26),id);
        } else if (line(36,46)==="LinkCode |") {
          const code = line(36,42,26);
          check(!code.includes(" ") && line(42,46,26)==="   |","请保留整列 LinkCode 和右边竖线。");
          entry.kind="share";
          if (/^[A-Z0-9]{6}$/.test(code)) entry.code=code;
        } else if (line(36,47)==="ErrorCode |") {
          check(line(-2,noteTitle.length-2,-26)===noteTitle,"请向上多截两行，保留 Edit Match Comment Result 标题。");
          check(line(36,47,26)==="0         |","备注结果不完整或 ErrorCode 非零，不能确认本场编号。");
          entry.kind="note";
        } else throw new Problem(headerEnd);
        rows.push(entry);
      }
      return rows;
    }

    // Text copied from a Console table can be read without rasterizing it.
    // Ordinary instance-number paste stays with the input's native handler.
    function fromText(text) {
      check(text.length <= 65536, "请只粘贴要识别的表格。");
      const lines = text.split(/[\r\n]+/).map(s => s.trim()).filter(s => !/^[=-]*$/.test(s));
      const rows = [];
      for (let i = 0; i < lines.length; ++i) {
        if (!/^\|\s*InstanceID\s*\|/.test(lines[i])) continue;
        const kind = lines[i].split("|")[2].trim();
        const data = lines[i+1] || "";
        const [, id, value] = data.split("|").map(s => s.trim());
        check(/^\|[^|]+\|[^|]+\|/.test(data) && validID(id), "请保留完整的 InstanceID 表头和数据行。");
        if (kind === "LinkCode") {
          check(/^[A-Z0-9]{6}$/.test(value), "请保留完整的六位分享码。");
          rows.push({id, kind:"share", code:value});
        } else if (kind === "Map") {
          rows.push({id, kind:"import", verified:checkAddress(data, id)});
        } else {
          check(kind === "ErrorCode" && lines[i-1] === noteTitle && value === "0",
                "请保留备注结果标题，并确认 ErrorCode 为 0。");
          rows.push({id, kind:"note"});
        }
      }
      return rows;
    }

    function unique(rows) {
      const matches = [];
      for (const entry of rows) {
        const same = matches.find(r => r.id === entry.id && r.kind === entry.kind && r.code === entry.code);
        if (same && (entry.kind !== "share" || entry.code)) {
          same.times++;
          same.verified ||= entry.verified;
        } else {
          check(matches.length < 32, "表格过多，请只截取目标记录。");
          matches.push({...entry, times:1});
        }
      }
      check(matches.length, "未找到 InstanceID 表头。请截取游戏内 Console 表格的原始 PNG，保留表头、数据行和右侧一列。");
      check(matches.length === 1 || matches.every(row => row.kind === "share"),
            "多局同屏时只能识别分享表。请单独截取本次操作新增的表格。");
      const codes = matches.map(row => row.code).filter(Boolean);
      check(new Set(codes).size === codes.length, "同一分享码出现不同实例号。请只截要核对的分享表。");
      return matches;
    }

    return {decode, scan, fromText, unique, Problem};
  }
})();
