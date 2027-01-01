// Only world bounds, markers and camera presets live in the compact index.
// Decode images on demand, scoped to the current replay.
let index;
async function mapFor(record) {
  if (!index) {
    index = fetch("/ui/replays/maps/index.gz").then(response => {
      if (!response.ok) throw Error("缺少地图索引");
      return new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).json();
    }).catch(() => { index = null; return []; });
  }
  const entries = await index;
  // Old timelines have no id. Never let a translated name override an id.
  return entries.find(m => record.map_id == null
    ? m.name === record.map : m.ids.includes(record.map_id));
}

async function load(area) {
  const image = new Image();
  image.src = "/ui/replays/maps/" + area.key + ".avif";
  try {
    await image.decode();
    // Sheets denser than the original 8 px/m need mip filtering at overview
    // scale. Keep the full bitmap and world bounds for the follow camera.
    const detailed = image.naturalWidth > area.rect[2] * 8;
    return {...area, image, detailed, viewpoints: area.views || []};
  } catch {
    // A missing optional map must not prevent playback of the original data.
    return null;
  }
}

const symbols = {
  L: ["大急救包", "#68ebbf", 6], S: ["小急救包", "#68ebbf", 4],
  "+": ["蓝方出生", "#56ceff", 5], "++": ["蓝方初始出生", "#56ceff", 7],
  "-": ["红方出生", "#ff8078", 5], "--": ["红方初始出生", "#ff8078", 7]
};

export function createReplayMap(root, pause, redraw) {
  const button = root.getElementById("openMap");
  const box = document.createElement("dialog");
  box.id = "areaMap";
  box.setAttribute("aria-labelledby", "areaTitle");
  box.innerHTML = `<style>
    #openMap{font-size:13px;padding:3px 10px}
    #areaMap{background:#101d2b;color:inherit;border:1px solid #3c556d;border-radius:12px;
      padding:14px;width:min(1020px,96vw);max-width:96vw;max-height:96dvh}
    #areaMap::backdrop{background:#020b18bf}
    #areaMap .row{gap:8px;flex-wrap:wrap;justify-content:start}
    #areaMap button,#areaMap select{padding:4px 9px;font-size:14px}
    #areaMap label{font-size:13px;color:#bfdaed;white-space:nowrap;cursor:pointer}
    #areaMap input{accent-color:var(--gold);vertical-align:middle}
    #areaMap canvas{height:clamp(165px,67dvh,710px);background:#0f1d2a;margin:10px 0;cursor:crosshair;touch-action:none}
    #areaMap output{color:var(--gold);font:14px/1.5 Consolas,monospace}
    #areaMap small{margin-left:auto;font-size:12px}
    #areaMap .closeMap{margin-left:auto}
    @media(max-width:530px){#areaMap{padding:10px}#areaMap small{margin:0}#areaMap canvas{height:55dvh}
      #areaMap output{flex-basis:100%;font-size:13px}}
    @media(max-height:510px){#areaMap canvas{height:calc(92dvh - 126px)}}
  </style>
  <div class="row">
    <b id="areaTitle"></b><select aria-label="地图区域"></select>
    <label><input type="checkbox" checked> 标记</label>
    <button type="button" class="closeMap" aria-label="关闭地图">关闭</button>
  </div>
  <canvas aria-label="地图坐标，点击查看位置"></canvas>
  <div class="row">
    <button type="button" data-factor="0.75" aria-label="缩小地图">−</button>
    <button type="button" data-factor="1.333333" aria-label="放大地图">＋</button>
    <button type="button" data-factor="0">复位</button>
    <output></output><small>金色目标　蓝红出生区　绿色急救包</small>
  </div>`;
  root.append(box);
  const canvas = box.querySelector("canvas"), ctx = canvas.getContext("2d");
  const select = box.querySelector("select"), marks = box.querySelector("input");
  const info = box.querySelector("output");
  let request, entry, route, current, scene, offset, pin, drag, hits = [];
  let scale, zoom, dx, dz;

  // The reference dialog and tactical view share a decoded bitmap, even
  // when both request the same control sector while it is still loading.
  const sheets = new Map();
  function sheet(area) {
    const cached = sheets.get(area);
    if (cached) return cached;
    const pending = load(area).then(result => {
      if (sheets.get(area) !== pending) return null;
      if (!result) sheets.delete(area);
      else if (entry.areas.length === 1) {
        route = result;
        redraw();
      }
      return result;
    });
    sheets.set(area, pending);
    return pending;
  }

  // Do not guess which area a control round played from its ordinal.
  function bind(record) {
    if (box.open) box.close();
    sheets.clear();
    entry = current = route = scene = null;
    button.hidden = true;
    const next = request = mapFor(record).then(map => {
      if (next !== request || !map) return;
      entry = map;
      button.hidden = false;
      // Score and event timelines never paint terrain. Wait for a dialog
      // or tactical view before downloading their full-resolution sheets.
      if (map.areas.length === 1 && record.kind !== "events" && (record.walls || record.track)) {
        return sheet(map.areas[0]);
      }
    });
  }

  function paint(c, X, Z, opacity) {
    if (!route) return;
    const [x, z, w, h] = route.rect;
    c.save();
    c.globalAlpha = opacity;
    if (route.detailed) c.imageSmoothingQuality = "medium";
    c.drawImage(route.image, X(x), Z(z), X(x+w)-X(x), Z(z+h)-Z(z));
    c.restore();
  }

  function draw() {
    if (!box.open || !scene) return;
    const w = canvas.clientWidth, h = canvas.clientHeight, ratio = Math.min(devicePixelRatio, 2);
    if (!w || !h) return;
    if (canvas.width !== Math.round(w*ratio)) canvas.width = Math.round(w*ratio);
    if (canvas.height !== Math.round(h*ratio)) canvas.height = Math.round(h*ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const [x, z, width, height] = scene.rect;
    scale = Math.min(w/width, h/height) * zoom;
    const limit = (a, n) => Math.max(-n, Math.min(n, a));
    dx = limit(dx, Math.max(0, (width-w/scale)/2));
    dz = limit(dz, Math.max(0, (height-h/scale)/2));
    const left = (w-width*scale)/2 + dx*scale, top = (h-height*scale)/2 + dz*scale;
    offset = [left-x*scale, top-z*scale];
    ctx.imageSmoothingQuality = scene.detailed ? "medium" : "low";
    ctx.drawImage(scene.image, left, top, width*scale, height*scale);
    hits = [];
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = "bold 12px sans-serif";
    ctx.lineWidth = 2;
    if (marks.checked) for (const p of scene.points) {
      const [key, px, pz] = p, u = px*scale+offset[0], v = pz*scale+offset[1];
      const style = symbols[key], pack = key === "S" || key === "L";
      const [label, color, r] = style || ["目标 "+key, "#ffbf55", 10];
      hits.push({u, v, p, label});
      ctx.fillStyle = "#091623"; ctx.strokeStyle = color;
      ctx.beginPath();
      if (style && !pack) ctx.rect(u-r, v-r, 2*r, 2*r);
      else ctx.arc(u, v, r, 0, Math.PI*2);
      ctx.fill(); ctx.stroke();
      ctx.fillStyle = color;
      if (!style) ctx.fillText(key, u, v+.5);
      else if (pack) {
        ctx.fillRect(u-r+1, v-.8, r*2-2, 1.6);
        ctx.fillRect(u-.8, v-r+1, 1.6, r*2-2);
      }
    }
    if (pin) {
      ctx.strokeStyle = "#fff";
      ctx.beginPath();
      ctx.arc(pin[0]*scale+offset[0], pin[1]*scale+offset[1], 13, 0, Math.PI*2);
      ctx.stroke();
    }
  }

  function reset() {
    zoom = 1; dx = dz = 0; pin = drag = null;
    info.textContent = "点选位置　X →　Z ↓";
    draw();
  }
  async function choose() {
    const area = current = entry.areas[+select.value];
    if (area.key === scene?.key) { reset(); return; }
    scene = null;
    canvas.width = 1;
    info.textContent = "载入中…";
    const result = await sheet(area);
    if (area !== current) return;
    if (!result) { info.textContent = "底图暂不可用"; return; }
    scene = result;
    reset();
  }
  button.onclick = () => {
    if (!entry) return;
    pause();
    box.querySelector("b").textContent = entry.name;
    select.replaceChildren(...entry.areas.map((a,i) => new Option(a.sub, i)));
    if (scene) select.value = String(entry.areas.findIndex(a => a.key === scene.key));
    select.hidden = entry.areas.length === 1;
    box.showModal();
    choose();
  };
  box.querySelector(".closeMap").onclick = () => box.close();
  // Remember the selected submap for this replay. Release the large canvas.
  box.onclose = () => {
    if (box.open) return;
    current = drag = null;
    canvas.width = 1;
  };
  marks.onchange = draw;
  select.onchange = choose;
  function resize(f, x = canvas.clientWidth/2, y = canvas.clientHeight/2) {
    if (!scene) return;
    if (!f) return reset();
    const next = Math.max(1, Math.min(6, zoom*f));
    dx += (x-canvas.clientWidth/2)*(zoom/next-1)/scale;
    dz += (y-canvas.clientHeight/2)*(zoom/next-1)/scale;
    zoom = next; draw();
  }
  for (const b of box.querySelectorAll("[data-factor]")) b.onclick = () => resize(+b.dataset.factor);
  canvas.onwheel = e => { e.preventDefault(); resize(Math.exp(-e.deltaY*.0015), e.offsetX, e.offsetY); };
  canvas.onpointerdown = e => {
    if (!scene || !e.isPrimary) return;
    canvas.setPointerCapture(e.pointerId);
    drag = {x:e.offsetX, y:e.offsetY, dx, dz};
  };
  canvas.onpointermove = e => {
    if (!scene || !e.isPrimary || !drag) return;
    const x = e.offsetX-drag.x, y = e.offsetY-drag.y;
    if (Math.hypot(x,y) < 4 && !drag.moved) return;
    drag.moved = true;
    dx = drag.dx+x/scale; dz = drag.dz+y/scale; draw();
  };
  canvas.onpointercancel = () => { drag = null; };
  canvas.onpointerup = e => {
    if (!drag || !scene || !e.isPrimary) return;
    const moved = drag.moved;
    drag = null;
    if (moved) return;
    const u = e.offsetX, v = e.offsetY;
    const dist = h => Math.hypot(h.u-u, h.v-v);
    const hit = hits.filter(h => dist(h)<12).sort((a,b) => dist(a)-dist(b))[0];
    const [x, z] = hit ? hit.p.slice(1) : [(u-offset[0])/scale, (v-offset[1])/scale];
    const [x0,z0,w,h] = scene.rect;
    if (x<x0 || z<z0 || x>x0+w || z>z0+h) return;
    pin = [x,z];
    info.textContent = (hit ? hit.label+"　" : "") + "X "+x.toFixed(2)+"　Z "+z.toFixed(2)
      + (hit ? "　Y "+hit.p[3].toFixed(2) : "")+" m";
    draw();
  };
  new ResizeObserver(draw).observe(canvas);
  async function tacticalScene() {
    const pending = request;
    await pending;
    if (pending !== request || !entry) return null;
    if (entry.areas.length === 1) return sheet(entry.areas[0]);
    // Register every control submap in world coordinates. Camera position,
    // not round number, determines which area is visible.
    const layers = (await Promise.all(entry.areas.map(sheet))).filter(Boolean);
    if (pending !== request || !layers.length) return null;
    return {layers, detailed: layers.some(a => a.detailed),
            viewpoints: layers.flatMap(a => a.viewpoints)};
  }
  return {bind, paint, scene: tacticalScene, isOpen: () => box.open};
}
