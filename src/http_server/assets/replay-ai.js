// One settings surface in both the replay page and its full-screen tactical frame.
// The API key is write-only. No AI credentials are kept in browser storage.
const fmt = value => value == null ? "—" : Number(value).toLocaleString("zh-CN");
const scopeName = {personal:"个人",global:"整局",local:"片段",test:"连接测试"};
const element = (tag, cls, text) => {
  const el = document.createElement(tag);
  if (cls) el.className=cls;
  if (text!=null) el.textContent=text;
  return el;
};

async function call(body) {
  const response=await fetch("/ui/replays/review-ai",{
    method:"POST", cache:"no-store",signal:AbortSignal.timeout(body.action==="test"?35000:9000),
    headers:{"Content-Type":"application/json","X-Overstats-View":"replay-ai"},
    body:JSON.stringify(body),
  });
  const result=await response.json().catch(()=>null);
  if(!result?.ok||!response.ok) {
    const error=Error(result?.message||"无法打开复盘 AI 设置，请重启本机 Overstats 网页服务后刷新。");
    error.usage=result?.usage;
    throw error;
  }
  return result;
}

function renderTotals(root, ledger) {
  if(!ledger?.all) {
    root.replaceChildren(element("p","rai-info",ledger?.error||"用量尚未读取。"));
    return;
  }
  const {all,today,match,recent}=ledger;
  const cards=element("div","rai-cards");
  for(const [name,info] of [["累计",all],["今天",today],["本局",match]]) {
    if(!info)continue;
    const card=element("div","rai-card");
    card.append(element("span","",name+" Token"),element("strong","",fmt(info.total)),
      element("small","",fmt(info.calls)+" 次请求"+(info.estimates?" · 含估算":"")));
    cards.append(card);
  }
  const bar=element("div","rai-bar");
  const fill=element("b");
  fill.style.width=100*all.input/Math.max(1,all.input+all.output)+"%";
  if(all.input+all.output)bar.append(fill);else bar.classList.add("empty");
  const key=element("div","rai-barLegend");
  key.append(element("b","","输入 "+fmt(all.input)),element("b","","输出 "+fmt(all.output)));
  const info=["服务商回执 "+fmt(all.reported)+" · 本地估算 "+fmt(all.estimated)];
  if(all.unknown)info.push(fmt(all.unknown)+" 次未取得用量，已从总数排除");
  if(all.incomplete)info.push(fmt(all.incomplete)+" 次仅返回总量，未分配到输入与输出");
  if(all.cached || all.reasoning)info.push("缓存命中 "+fmt(all.cached)+" · 推理 "+fmt(all.reasoning)+"，已包含在总数内");
  const note=element("p","rai-caption",info.join("。")+"。");
  const title=element("h4","","最近请求");
  const history=element("div","rai-history");
  if(!recent.length)history.append(element("p","rai-blank","还没有模型请求。查看录像、试跑报告和已有结果不消耗 Token。"));
  else {
    const table=element("table");
    const header=table.createTHead().insertRow();
    for(const label of ["时间 / 范围","模型","输入","输出","合计"])header.append(element("th","",label));
    const tbody=table.createTBody();
    for(const it of recent) {
      const row=tbody.insertRow();
      const when=new Date(it.time);
      const name=scopeName[it.scope]||"复盘";
      const first=row.insertCell();
      first.append(element("strong","",name),element("small","",when.toLocaleString("zh-CN",{
        month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false})));
      const model=row.insertCell();
      model.append(element("span","",it.model),element("small",it.outcome==="ok"?"":"bad",
        {failed:"请求失败",invalid:"未通过校验"}[it.outcome]||
        ({reported:"服务商回执",estimated:"本地估算",unknown:"未返回用量"}[it.source])));
      model.title=it.model;
      for(const k of ["input","output","total"])row.insertCell().textContent=
        (k==="total"&&it.source==="estimated"?"≈":"")+fmt(it[k]);
      row.title="缓存 "+fmt(it.cached)+" · 推理 "+fmt(it.reasoning);
    }
    history.append(table);
  }
  const foot=element("p","rai-caption","只统计这套 Overstats 的回放模型请求，含连接测试和返回内容未通过校验的请求。未返回用量时按文本估算，实际扣费以服务商账单为准。");
  root.replaceChildren(cards,key,bar,note,title,history,foot);
}

export async function openReplayAI({code="",tab="settings",fit,onChange}={}) {
  if(document.getElementById("replayAIPrefs"))return;
  const dlg=element("dialog");
  dlg.id="replayAIPrefs";
  dlg.setAttribute("aria-labelledby","raiTitle");
  dlg.innerHTML=`
    <div class="rai-head">
      <span class="rai-logo" aria-hidden="true">✦</span>
      <h3 id="raiTitle">复盘 AI</h3><span class="rai-state">读取中</span>
      <button class="rai-x" type="button" aria-label="关闭 AI 设置">×</button>
    </div>
    <div class="rai-tabs" role="group" aria-label="回放 AI 设置与用量">
      <button type="button" data-pane="settings">连接设置</button>
      <button type="button" data-pane="tokens">Token 用量</button>
    </div>
    <div class="rai-scroll">
      <form class="rai-form" autocomplete="off">
        <p class="rai-info">仅用于回放的个人、整局和片段复盘。支持 OpenAI 兼容的 Chat Completions 接口。</p>
        <label>接口地址<input type="url" id="raiEndpoint" required spellcheck="false" autocomplete="off" maxlength="800" placeholder="https://api.example.com/v1"></label>
        <small class="rai-caption">可填基础地址或完整的 /chat/completions 地址。</small>
        <label>模型名称<input type="text" id="raiModel" required autocomplete="off" maxlength="120" spellcheck="false" placeholder="填写服务商提供的模型 ID"></label>
        <label>API 密钥<input type="password" id="raiKey" maxlength="4096" spellcheck="false" autocomplete="new-password" placeholder="输入密钥"></label>
        <small class="rai-caption rai-keyHint"></small>
        <div class="rai-actions">
          <button type="button" class="rai-reset">清除设置</button>
          <button type="button" class="rai-test">测试连接</button>
          <button type="submit" class="rai-save">保存设置</button>
        </div>
        <p class="rai-caption rai-safety"></p>
      </form>
      <section class="rai-totals" aria-label="Token 用量" hidden></section>
      <p class="rai-feedback" role="status" hidden></p>
    </div>`;
  const $=s=>dlg.querySelector(s);
  const form=$("form"),endpoint=$("#raiEndpoint"),model=$("#raiModel"),key=$("#raiKey");
  const feedback=$(".rai-feedback"),state=$(".rai-state"),test=$(".rai-test"),reset=$(".rai-reset");
  const tabs=Array.from(dlg.querySelectorAll("[data-pane]"));
  const lifecycle=new AbortController();
  let profile, busy=false, changed=false, clearing=false, totals, touched=false;
  function say(message="",kind="info"){
    feedback.hidden=!message;
    feedback.textContent=message;
    feedback.dataset.kind=kind;
    if(message)feedback.scrollIntoView({block:"nearest"});
  }
  function select(pane){
    form.hidden=pane!=="settings";
    $(".rai-totals").hidden=!form.hidden;
    tabs.forEach(el=>el.setAttribute("aria-pressed",String(el.dataset.pane===pane)));
    $(".rai-scroll").scrollTop=0;
    say();
    cancelClear();
  }
  function cancelClear(){
    clearing=false;
    reset.textContent="清除设置";
  }
  function update(){
    const dirty=!(profile && endpoint.value.trim()===profile.endpoint && model.value.trim()===profile.model && !key.value);
    const keep=profile?.hasKey && endpoint.value.trim()===profile.endpoint;
    key.placeholder=keep?"密钥已保存，留空沿用":"本机免密接口可留空";
    $(".rai-keyHint").textContent=keep?"更换接口地址时需重填密钥。":"密钥只发送给你选择的接口。远程接口请使用 HTTPS。";
    for(const el of form.querySelectorAll("button,input"))el.disabled=busy||!profile;
    tabs.forEach(el=>el.disabled=busy);
    test.disabled=busy||dirty||!profile?.ready;
    test.title=dirty?"请先保存设置":"向当前模型发送一条简短请求";
    reset.hidden=!profile?.ready&&!profile?.error;
    $(".rai-save").disabled=busy||!dirty||!profile;
    $(".rai-safety").textContent=(profile?.protection==="windows"?"使用本机 Windows 用户加密保存。":"配置文件仅限当前系统用户读写。")+
      "保存不发请求。测试会发送一条短消息并计入用量。";
  }
  function setCurrent(data){
    profile=data.settings;
    endpoint.value=profile.endpoint;
    model.value=profile.model;
    key.value="";
    state.dataset.ready=String(profile.ready);
    state.textContent=profile.ready?"已配置":"未配置";
    totals=data.totals;
    renderTotals($(".rai-totals"),totals);
  }
  async function perform(action) {
    if(busy)return;
    const body={action,code};
    if(action!=="status")body.revision=profile.revision;
    if(action==="save"){
      body.endpoint=endpoint.value.trim();
      body.model=model.value.trim();
      body.key=key.value.trim();
    }
    busy=true;
    cancelClear();
    update();
    say(action==="test"?"正在发送一条测试消息…":"");
    try{
      const data=await call(body);
      if(action!=="status"){
        changed ||= action!=="test";
        touched=true;
      }
      if(!dlg.open){
        if(touched)onChange?.({changed,totals:data.totals});
        return;
      }
      setCurrent(data);
      if(profile.error)say(profile.error,"error");
      else if(action==="test"){
        const u=data.usage;
        say("连接成功 · "+(u.source==="estimated"?"估算 ":"")+"输入 "+fmt(u.input)+"，输出 "+fmt(u.output)+
          "，合计 "+fmt(u.total)+" Token。"+(u.warning||""),"ok");
      }else if(action==="save")say("设置已保存，回放 AI 已生效。可以测试连接或关闭此窗口开始复盘。","ok");
      else if(action==="clear")say("已清除回放 AI 配置，用量记录仍保留。","ok");
    }catch(error){
      if(action==="test"){
        touched=true;
        try{
          totals=(await call({action:"status",code})).totals;
          renderTotals($(".rai-totals"),totals);
        }catch{}
      }
      if(!dlg.open){
        if(touched)onChange?.({changed,totals});
        return;
      }
      const msg=error.name==="TimeoutError"?"读取超时，请稍后再试。":error.message;
      say(msg+(error.usage?.total!=null?" 此次请求共 "+fmt(error.usage.total)+" Token。":""),"error");
    }finally{
      busy=false;
      update();
    }
  }
  form.onsubmit=e=>{e.preventDefault();perform("save")};
  form.oninput=()=>{cancelClear();say();update()};
  test.onclick=()=>perform("test");
  reset.onclick=()=>{
    if(clearing)return perform("clear");
    clearing=true;
    reset.textContent="确认清除";
    say("再次点击将删除本机保存的回放接口、模型和密钥。不会清除用量或录像。");
  };
  for(const btn of tabs)btn.onclick=()=>select(btn.dataset.pane);
  $(".rai-x").onclick=()=>dlg.close();
  dlg.addEventListener("close",()=>{
    key.value="";
    lifecycle.abort();
    dlg.remove();
    if(touched&&!busy)onChange?.({changed,totals});
  },{once:true});
  (document.fullscreenElement||document.body).append(dlg);
  select(tab);
  update();
  if(fit){
    const adapt=()=>fit(dlg);
    for(const event of ["scroll","resize"])
      parent.addEventListener(event,adapt,{passive:true,signal:lifecycle.signal});
    adapt();
  }
  dlg.showModal();
  await perform("status");
}

