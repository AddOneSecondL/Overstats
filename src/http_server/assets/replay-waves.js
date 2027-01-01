// One score strip for objective, event and tactical playback. The two
// documents have different clocks and controls but share one set of windows.
const template=`<style>
/* Time-aligned fight intervals share the event graph's horizontal scale. */
#waveMount{container:waveHost / inline-size;--blue:#56d9ff;--red:#ff7987;font-variant-numeric:tabular-nums}
#waveBar{margin:7px 0 0;font-size:13px}
#waveSummary button{border-radius:3px}
#waveMount .wavePeriod{font-weight:400}
#waveSheet h2{font-size:16px;margin:0}
#waveSheet small{font-size:12px;color:#a6b8ce}
#waveSheet form button{padding:4px 9px}
#waveSummary,.waveStats,.waveMeta,.waveHeading,#waveRecord{display:flex;align-items:center;gap:10px}
#waveSummary{flex-wrap:wrap;row-gap:5px;margin-bottom:6px}
#waveSummary button,.waveHeading button{font-size:13px;padding:4px 9px;white-space:nowrap}
#waveIndex{font-weight:700;background:#243950;border-color:#4c6d8c}
#waveIndex:hover,#waveReplay:hover{background:#324e69;border-color:#c9e6ff}
.waveMeta{white-space:nowrap;gap:7px}.wavePeriod{color:#b5c8da;font-size:12px}
.waveVerdict{font-weight:700;min-width:38px;text-align:center;border-radius:3px;padding:2px 6px;color:var(--wave);background:color-mix(in srgb,var(--wave) 13%,transparent)}
[data-winner=A],.waveA{--wave:var(--blue)}[data-winner=B],.waveB{--wave:var(--red)}
[data-winner=tie]{--wave:var(--gold)}[data-winner=unknown]{--wave:#a3b4c8}
.waveA,.waveB{color:var(--wave);font-weight:700}
.waveStats{gap:clamp(10px,2vw,36px);justify-content:center;margin:auto}
.wavePair{display:inline-flex;align-items:center;gap:6px;white-space:nowrap;color:#bdcde1}
.wavePair i{color:#64778e;font-style:normal}.wavePair b{font-size:14px}
#waveReplay{color:#fbd59f;border-color:#986642;background:#412e24;margin-left:auto}
#waveRail{position:relative;height:21px;background:#101c2b;border-radius:3px}
#waveRail button{position:absolute;min-width:0;top:0;bottom:0;border:0;border-right:1px solid #101c2b;border-radius:2px;padding:0;
 background:color-mix(in srgb,var(--wave) 28%,#0d1928);color:var(--wave);box-shadow:inset 0 -2px var(--wave);font:700 12px/1 "Segoe UI",sans-serif;overflow:hidden;container-type:inline-size}
@container (max-width:17px){#waveRail button span{display:none}}
#waveRail button:hover,#waveRail button:focus-visible,#waveRail button[aria-current]{background:var(--wave);color:#07111e;z-index:1}
#waveRail button[aria-current]{outline:1px solid white;outline-offset:-1px}
#waveClock{position:absolute;pointer-events:none;top:0;bottom:-4px;width:2px;background:white;transform:translateX(-1px);box-shadow:0 0 3px #061526;z-index:2}
#waveSheet{position:fixed;inset:0;margin:auto;width:min(860px,96vw);max-width:96vw;max-height:78vh;padding:0;border:1px solid #49637c;border-radius:8px;
 color:#e8f1fb;background:#0f1b2a;box-shadow:0 12px 48px #0009;overflow-y:auto;overscroll-behavior:contain}
#waveSheet::backdrop{background:#050a13ba}
.waveHeading{position:sticky;top:0;padding:12px 14px;background:#192b40;z-index:1;flex-wrap:wrap}
.waveHeading form{margin:0 0 0 auto}#waveRecord{font-size:13px;flex-wrap:wrap;gap:8px}
#waveSheet details{padding:8px 14px;color:#bbcbde;font-size:12px}
#waveSheet summary{cursor:pointer}
#waveSheet details p{padding:6px 0 0;margin:0}
#waveRows{padding:0 8px 8px}
#waveRows button{display:grid;border-radius:4px;grid-template-columns:1fr auto 2.2fr auto;align-items:center;gap:14px;width:100%;
 padding:9px 8px;background:#152538;border:1px solid transparent;margin:3px 0;font-size:13px;text-align:left}
#waveRows button:hover,#waveRows button[aria-current]{background:#21374d;border-color:var(--wave)}
#waveRows .waveStats{display:grid;grid-template-columns:auto auto auto;justify-content:space-between;margin:0;gap:5px 8px}
.waveEvidence{grid-column:1/-1;display:flex;align-items:center;gap:4px 12px;flex-wrap:wrap;font-size:12px;color:#bccee0}
.waveEvidence .wavePair{gap:4px}.waveEvidence b{font-size:12px}
.waveGoal{white-space:normal}.waveGoal[data-team=A]{color:var(--blue)}.waveGoal[data-team=B]{color:var(--red)}
#waveRows .waveMeta{flex-wrap:wrap;gap:2px 8px}#waveRows small{flex-basis:100%;white-space:normal}
#waveRows .wavePlay{color:#ffb466;font-size:12px}
@container waveHost (max-width:850px){
 #waveSummary{gap:5px 8px}#waveSummary .waveStats{order:4;width:100%;justify-content:space-between}
 .wavePair{gap:4px;font-size:12px}.wavePair b{font-size:13px}
 #waveRows button{grid-template-columns:1fr auto auto;gap:8px}#waveRows .waveStats{grid-column:1/-1;grid-row:2}
 #waveRows .wavePlay{grid-column:3;grid-row:1}#waveRail{height:24px}
}
@container waveHost (max-width:480px){
 #waveSummary button{padding:4px;font-size:12px}#waveSummary{gap:5px}
 .waveMeta{gap:4px;font-size:12px}.wavePeriod{font-size:11px}.waveVerdict{padding:2px 3px;min-width:30px}
 .waveStats,#waveRows .waveStats{gap:3px;flex-wrap:wrap}.wavePair{gap:3px}.wavePair b{font-size:12px}
 .waveHeading{padding:8px;gap:6px}#waveRecord{order:3;width:100%}
}
</style>
<dialog id="waveSheet" aria-labelledby="waveTitle">
<div class="waveHeading"><h2 id="waveTitle">全部团战</h2><div id="waveRecord"></div><form method="dialog"><button>关闭</button></form></div>
<details><summary>胜负判定与统计口径</summary>
<p>优先看占点完成、过检查点和送达终点。其余比较双方击杀、波尾存活人数和目标收益。人数范围表示部分玩家缺帧，只计确定的人数优势。</p>
<p>击杀差每人 1 分，存活差每人 0.75 分。占点每 10 个百分点或新推进 8 米计 1 分，夺取控制权计 2 分。回退和重走的距离按一半计算。目标分差上限 2.5 分，总分差不超过 0.5 分为持平，没有有效依据为未决。</p>
<p>攻守按各回合开局站位推断。占点读条在采样间按时间估算。治疗按队友生命净增估算，排除自疗和来源不明的回复。</p></details>
<div id="waveRows"></div>
</dialog>
<div id="waveBar">
 <div id="waveSummary">
  <button id="waveIndex" type="button" aria-haspopup="dialog" title="查看全部团战"></button>
  <div id="waveMeta" class="waveMeta"></div>
  <div id="waveStats" class="waveStats"></div>
  <button id="waveReplay" type="button">▶ 回看</button>
 </div>
 <div id="waveRail" role="group" aria-label="团战时间轴"><i id="waveClock"></i></div>
</div>
`;

export function createWaveBar(host,battles,{lo,hi,time,tick,pause,play,fitOverlay}){
 host.innerHTML=template;
 const $=id=>host.querySelector('#'+id),set=(id,value)=>$(id).textContent=value;
 function el(parent,tag,text='',cls=''){
  const e=host.ownerDocument.createElement(tag);e.textContent=text;e.className=cls;parent.append(e);return e
 }
 const digits=i=>String(i).padStart(2,'0');
 const multipleRounds=battles.some(w=>w.round>1);
 const waves=battles.map(w=>({...w}));
 const waveLabels={A:'A 胜',B:'B 胜',tie:'持平',unknown:'未决'};
 const waveMetrics=[['kills','击杀'],['damage','伤害'],['healing','治疗']];
 const waveValue=value=>Math.round(value).toLocaleString('zh-CN');
 const living=(s,k)=>s.missing[k]?s.alive[k]+'–'+(s.alive[k]+s.missing[k]):String(s.alive[k]);
 function objectiveText(g){
  if(!g)return '';
  const parts=[];
  if(g.milestone)parts.push((g.winner||g.attack||'')+' '+g.milestone);
  else if(g.captured)parts.push(g.captured+' 夺点');
  if(g.A||g.B)parts.push('占点 A +'+g.A+'% / B +'+g.B+'%');
  const advance=g.attack&&!g.milestone?g.attack+' ':'';
  if(g.progress)parts.push(advance+'占点 '+(g.progress>0?'+':'')+g.progress+'%');
  if(g.distance)parts.push(advance+(g.distance>0?'推进 ':'回退 ')+Math.abs(g.distance)+' m');
  return parts.join(' · ')||('distance' in g||'A' in g?'目标无变化':'')
 }
 function evidence(s){
  if(!s.alive)return '';
  return ['波尾存活 A '+living(s,'A')+' / B '+living(s,'B'),objectiveText(s.goal)].filter(Boolean).join(' · ')
 }
 const wavePeriod=w=>time(w.start).split('.')[0]+'–'+time(w.end).split('.')[0];
 const waveX=u=>(u-lo)*100/(hi-lo)+'%';
 let activeWave=-1,previewWave=-1,displayWave=-1;
 function waveStats(box,w){
  const {A,B}=w.score.teams;
  box.replaceChildren();
  for(const [key,label] of waveMetrics){
   const pair=el(box,'span',label,'wavePair');
   el(pair,'b',(key==='kills'?'A ':'')+waveValue(A[key]),'waveA');
   el(pair,'i','/');
   el(pair,'b',(key==='kills'?'B ':'')+waveValue(B[key]),'waveB');
   pair.setAttribute('aria-label',label+'，A 方 '+waveValue(A[key])+'，B 方 '+waveValue(B[key]));
   if(key==='healing')pair.title='队友生命净增估算。另计自疗 A '+waveValue(A.selfHeal)+' / B '+waveValue(B.selfHeal)
     +'，未归属回复 A '+waveValue(A.unattributed)+' / B '+waveValue(B.unattributed)
  }
  if(box.id!=='waveStats'&&w.score.alive){
   const s=w.score,detail=el(box,'span','','waveEvidence');
   const pair=el(detail,'span','波尾存活','wavePair');
   el(pair,'b','A '+living(s,'A'),'waveA');el(pair,'i','/');el(pair,'b','B '+living(s,'B'),'waveB');
   const note=el(detail,'span',objectiveText(s.goal),'waveGoal');
   note.dataset.team=s.goal?.winner||s.goal?.captured||
     (s.goal?.progress||s.goal?.distance||s.goal?.milestone?s.goal.attack||'':'');
   if(s.goal?.record)note.title='本波最远纪录增加 '+s.goal.record+' m'
  }
 }
 function waveMeta(box,w,i,lead=''){
  box.replaceChildren();
  el(box,'strong',lead?lead+' '+digits(i+1):'第 '+digits(i+1)+' 波');
  el(box,'span',wavePeriod(w),'wavePeriod');
  const badge=el(box,'b',waveLabels[w.score.outcome],'waveVerdict');
  badge.dataset.winner=w.score.outcome;badge.title=evidence(w.score)
 }
 function updateWaves(reset=false){
  if(reset)previewWave=-1;
  const t=tick();
  $('waveClock').style.left=waveX(t);
  const at=waves.findIndex(w=>w.end>=t);
  const current=at>=0&&waves[at].start<=t?at:-1;
  if(current!==activeWave){
   for(const k of ['marker','row']){
    waves[activeWave]?.[k].removeAttribute('aria-current');
    waves[current]?.[k].setAttribute('aria-current','true')
   }
   activeWave=current
  }
  const i=previewWave>=0?previewWave:at<0?waves.length-1:at;
  const lead=previewWave>=0||current>=0?'':at<0?'最后一波':'下一波';
  if(displayWave===i&&$('waveMeta').dataset.lead===lead)return;
  displayWave=i;$('waveMeta').dataset.lead=lead;
  waveMeta($('waveMeta'),waves[i],i,lead);waveStats($('waveStats'),waves[i]);
  $('waveReplay').setAttribute('aria-label','回看第 '+(i+1)+' 波团战')
 }
 function replayWave(i){
  const w=waves[i];if(!w)return;
  if($('waveSheet').open)$('waveSheet').close();
  previewWave=-1;play(w)
 }
 function addWave(w,i){
  const {outcome,teams}=w.score;
  const marker=w.marker=el($('waveRail'),'button');
  marker.type='button';marker.dataset.winner=outcome;
  marker.style.left=waveX(w.start);marker.style.width=(w.end-w.start)*100/(hi-lo)+'%';
  el(marker,'span',i+1);
  marker.setAttribute('aria-label','回看第 '+(i+1)+' 波，'+wavePeriod(w)+'，'+waveLabels[outcome]+'，'
    +waveMetrics.map(([k,label])=>label+' A '+waveValue(teams.A[k])+' B '+waveValue(teams.B[k])).join('，')+'，'+evidence(w.score));
  marker.title=evidence(w.score);
  marker.onpointerenter=e=>{if(e.pointerType==='mouse'){previewWave=i;updateWaves()}};
  marker.onpointerleave=()=>{previewWave=-1;updateWaves()};
  marker.onfocus=()=>{if(marker.matches(':focus-visible')){previewWave=i;updateWaves()}};
  marker.onblur=marker.onpointerleave;
  const row=w.row=el($('waveRows'),'button');
  row.type='button';row.dataset.winner=outcome;
  const meta=el(row,'span','','waveMeta');
  waveMeta(meta,w,i);row.append(meta.lastChild);
  const location=[multipleRounds?'第 '+w.round+' 回合':'',w.place].filter(Boolean).join(' · ');
  if(location)el(meta,'small',location);
  waveStats(el(row,'span','','waveStats'),w);
  el(row,'span','▶ 回看','wavePlay');
  marker.onclick=row.onclick=()=>replayWave(i)
 }
 $('waveReplay').onclick=()=>replayWave(displayWave);
 $('waveIndex').onclick=()=>{
  pause();
  const dlg=$('waveSheet');
  if(fitOverlay){
   const events=new AbortController(),fit=()=>fitOverlay(dlg);
   fit();
   for(const type of ['scroll','resize'])window.addEventListener(type,fit,{signal:events.signal,passive:true});
   dlg.onclose=()=>events.abort()
  }
  dlg.showModal();
  dlg.scrollTop=Math.max(0,waves[displayWave].row.offsetTop-dlg.clientHeight/2)
 };
 waves.forEach(addWave);
 set('waveIndex','☷ 团战 '+waves.length);set('waveTitle','全部团战 · '+waves.length);
 for(const [kind,label] of Object.entries(waveLabels)){
  const n=waves.filter(w=>w.score.outcome===kind).length;
  if(n||kind==='A'||kind==='B')el($('waveRecord'),'span',label+' '+n,'wave'+kind)
 }
 updateWaves();
 return {update:updateWaves}
}
