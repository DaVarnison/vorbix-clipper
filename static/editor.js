/* Vorbix Editor: cut, arrange and title whole videos or clips on a timeline, add music, export.
   Exports run through the same ffmpeg engine as clips (engine/editor.py). Uses app.js helpers ($, api, esc...). */

const ED_MIN = 0.3;  // shortest piece, seconds (matches engine/editor.py)
const fmtT = (s) => { s = Math.max(0, s || 0); const m = Math.floor(s / 60), x = s - m * 60; return `${m}:${x.toFixed(1).padStart(4, "0")}`; };
const edId = () => Math.random().toString(16).slice(2, 10);

/* ------------------------------------------------------------------ list of edits */
async function editorHome() {
  crumbs([["Editor"]]);
  const edits = await api("/api/edits");
  view.innerHTML = `<div class="page"><div class="row mb wrap"><div><h1 style="margin:0">Editor</h1>
    <div class="muted small">Cut, arrange and title full videos or clips, add music and text, then export.</div></div>
    <button class="btn primary right" id="ne">+ New edit</button></div>
    ${edits.length ? `<div class="egrid">${edits.map((e) => `<div class="ecard" data-id="${e.id}"><a href="#/editor/${e.id}">${e.thumb ? `<img src="${e.thumb}" alt="">` : `<div class="eph"></div>`}</a>
      <div class="row" style="padding:10px 12px"><a href="#/editor/${e.id}" class="grow" style="color:inherit"><b>${esc(e.title)}</b>
      <div class="small muted">${fmtDur(e.duration)} · edited ${ago(e.updated_at)}${e.has_render ? " · exported" : ""}</div></a>
      <button class="btn small ghost" data-del="${e.id}" title="Delete this edit">🗑</button></div></div>`).join("")}</div>`
      : `<div class="card muted">No edits yet. Start one from a video you've already clipped, or bring in a new video.</div>`}</div>`;
  $("#ne").onclick = () => newEditModal();
  $$("[data-del]").forEach((b) => b.onclick = async () => {
    if (!confirm("Delete this edit? Your videos and clips aren't affected.")) return;
    await api("/api/edits/" + b.dataset.del, { method: "DELETE" }); editorHome();
  });
}

/* Pick a source for a new edit (or, with onPick, for adding to an open edit). */
async function newEditModal(onPick) {
  const lib = await api("/api/editor/library");
  modal(`<h2>${onPick ? "Add a video" : "New edit"}</h2>
    <div class="field"><span>Bring in a new video</span><div class="row"><input type="file" id="nf" accept="video/*" class="grow"></div>
      <div class="row mt"><input id="nu" class="grow" placeholder="…or paste a video link (Twitch, YouTube, Kick…)"><button class="btn" id="nub">Add link</button></div>
      <div class="small muted mt" id="nst"></div></div>
    ${lib.videos.length ? `<div class="field"><span>Or use a video you've clipped</span><div class="elib">${lib.videos.map((v) => `<button class="erow" data-p="${v.id}">
      ${v.thumb ? `<img src="${v.thumb}" alt="">` : `<div class="eph"></div>`}<div class="grow" style="text-align:left"><b>${esc(v.title)}</b>
      <div class="small muted">${fmtDur(v.duration)}${v.trimmed ? " · only the minutes around its clips are kept" : ""}${v.edit_only ? " · uploaded in the Editor" : ""}</div></div></button>`).join("")}</div></div>` : ""}
    <div class="row"><button class="btn" id="cx">Cancel</button></div>`, (m, close) => {
    $("#cx", m).onclick = close;
    const done = async (pid) => {
      close();
      if (onPick) return onPick(pid);
      const r = await api("/api/edits", { method: "POST", json: { project_id: pid } });
      location.hash = "#/editor/" + r.id;
    };
    $$("[data-p]", m).forEach((b) => b.onclick = () => done(+b.dataset.p));
    const bringIn = async (fd) => {
      $("#nst", m).textContent = "Uploading…";
      fd.append("options", JSON.stringify({ edit_only: true }));
      fd.append("language", "auto");
      let p;
      try { p = await api("/api/projects", { method: "POST", body: fd }); } catch (e) { $("#nst", m).textContent = e.message; return; }
      const t = setInterval(async () => {
        if (!document.body.contains(m)) return clearInterval(t);
        const q = await api("/api/projects/" + p.id).catch(() => null);
        if (!q) return;
        if (q.status === "done") { clearInterval(t); done(p.id); }
        else if (q.status === "failed") { clearInterval(t); $("#nst", m).textContent = q.error || "That video couldn't be prepared."; }
        else $("#nst", m).textContent = `${q.stage === "download" ? "Downloading" : "Preparing preview"}… ${Math.round((q.progress || 0) * 100)}%`;
      }, 1500);
    };
    $("#nf", m).onchange = (e) => { const f = e.target.files[0]; if (!f) return; const fd = new FormData(); fd.append("file", f); bringIn(fd); };
    $("#nub", m).onclick = () => { const u = $("#nu", m).value.trim(); if (!u) return; const fd = new FormData(); fd.append("url", u); bringIn(fd); };
  });
}

/* ------------------------------------------------------------------ the editor */
const ED_TRANS = [["cut", "Cut"], ["fade", "Dissolve"], ["fadeblack", "Dip to black"], ["fadewhite", "Dip to white"],
  ["wipeleft", "Wipe left"], ["wiperight", "Wipe right"], ["wipeup", "Wipe up"], ["wipedown", "Wipe down"],
  ["slideleft", "Slide left"], ["slideright", "Slide right"], ["slideup", "Slide up"], ["slidedown", "Slide down"],
  ["smoothleft", "Smooth left"], ["circleopen", "Circle open"], ["circleclose", "Circle close"], ["zoomin", "Zoom in"],
  ["radial", "Radial"], ["pixelize", "Pixelate"], ["hblur", "Blur"]];
const ED_LOOKS = { None: { b: 0, c: 0, s: 0, w: 0 }, Vivid: { b: 0, c: 12, s: 40, w: 0 }, Warm: { b: 3, c: 5, s: 10, w: 35 },
  Cool: { b: 0, c: 5, s: 0, w: -35 }, "B&W": { b: 0, c: 15, s: -100, w: 0 }, Faded: { b: 8, c: -25, s: -25, w: 5 },
  Cinematic: { b: -4, c: 20, s: -12, w: 12 }, Moody: { b: -10, c: 22, s: -35, w: -10 } };
const ED_FONTS = ["Poppins", "Montserrat", "Anton", "Inter", "Archivo Black"];
const ED_SPEEDS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4];
const edNorm = (v) => Object.assign({ volume: 1, speed: 1, fit: null, z0: 1, z1: 1, px: 50, py: 50, fade_in: 0, fade_out: 0 }, v,
  { color: Object.assign({ b: 0, c: 0, s: 0, w: 0 }, v.color || {}), tr: Object.assign({ type: "cut", d: 0.5 }, v.tr || {}) });

async function editorPage(id) {
  let E;
  try { E = await api("/api/edits/" + id); } catch (e) { view.innerHTML = `<div class="page card">That edit doesn't exist anymore. <a href="#/editor">Back to the Editor</a></div>`; return; }
  crumbs([["Editor", "#/editor"], [E.title]]);
  const S = { tl: E.timeline, sources: E.sources, lib: null, sel: null, t: 0, playing: false, pps: 0, hist: [], fut: [],
              ver: 0, cur: 0, main: 0, audio: {}, drag: false, tab: "videos", caps: [], peaks: {}, H: 300 };
  const fixTl = () => {
    const t = S.tl; t.video = (t.video || []).map(edNorm); t.text = t.text || []; t.audio = t.audio || [];
    t.captions = Object.assign({ on: false, style: "karaoke", y: 72, scale: 1 }, t.captions || {}); t.duck = !!t.duck;
    t.text.forEach((x) => { x.font = x.font || "Poppins"; x.anim = x.anim || "none"; });
    t.audio.forEach((m) => { m.fade_in = m.fade_in || 0; m.fade_out = m.fade_out || 0; });
  };
  fixTl();
  view.innerHTML = `<div class="page edpage">
    <div class="row mb wrap edhead"><input id="etitle" value="${esc(E.title)}" class="etitle">
      <div class="seg" id="easp">${["16:9", "9:16", "1:1"].map((a) => `<button data-a="${a}">${a}</button>`).join("")}</div>
      <div class="seg" id="efit"><button data-f="fit" title="Show the whole picture with black bars">Fit</button><button data-f="fill" title="Crop to fill the frame">Fill</button></div>
      <button class="btn small" id="eundo" title="Undo (Ctrl+Z)">↶</button><button class="btn small" id="eredo" title="Redo (Ctrl+Shift+Z)">↷</button>
      <div class="right row" id="eexp"></div></div>
    <div class="edmain">
      <div class="panel edlib"><div class="tabs" id="eltabs"><button data-t="videos">Videos</button><button data-t="music">Music</button><button data-t="text">Text</button><button data-t="captions">Captions</button></div><div id="elib"></div></div>
      <div class="edview"><div class="estage" id="estage">
          ${[0, 1].map((k) => `<div class="elayer" id="el${k}"><video playsinline preload="auto" crossorigin="anonymous"></video><div class="etint"></div></div>`).join("")}
          <div id="ecap"></div><div id="etxt"></div><div class="eempty hidden" id="eempty">Add a video from the left to start</div></div>
        <div class="row ectl"><button class="btn small ghost" id="eback" title="Back 2 seconds (J)">⏪</button><button class="btn small" id="eplay" title="Play / pause (Space, K)">▶</button>
          <button class="btn small ghost" id="efwd" title="Forward 2 seconds">⏩</button><span class="small muted" id="etime">0:00.0 / 0:00.0</span></div></div>
      <div class="panel edprops" id="eprops"></div>
    </div>
    <div class="panel etlwrap"><div class="row mb wrap"><button class="btn small" id="esplit" title="Split at the playhead (S)">✂ Split</button>
      <button class="btn small" id="edel" title="Delete the selected item (Delete). The gap closes by itself.">🗑 Delete</button>
      <button class="btn small" id="edup" title="Duplicate the selected item (Ctrl+D)">⧉ Duplicate</button>
      <button class="btn small" id="eaddt" title="Add a title at the playhead">T+ Text</button>
      <span class="small muted">Drag pieces to reorder and their edges to trim. Click ◆ between pieces for a transition.</span>
      <label class="right row small muted">Zoom <input type="range" id="ezoom" min="0" max="100" value="0" style="width:140px"></label></div>
      <div class="etl" id="etl"></div></div></div>`;
  const stage = $("#estage"), tlEl = $("#etl");
  const L = [0, 1].map((k) => { const w = $("#el" + k); return { wrap: w, vid: $("video", w), tint: $(".etint", w), k: -1, url: "", gain: null }; });

  // ---------------------------------------------------------------- model helpers
  const tl = () => S.tl;
  const plen = (v) => (v.e - v.s) / (v.speed || 1);
  const items = () => {
    const vs = tl().video; let o = 0;
    return vs.map((v, k) => {
      const d = k + 1 < vs.length && v.tr.type !== "cut" ? Math.min(v.tr.d, plen(v) / 2 - 0.05, plen(vs[k + 1]) / 2 - 0.05) : 0;
      const it = { v, k, o0: o, o1: o + plen(v), d: Math.max(0, d) }; o = it.o1 - it.d; return it;
    });
  };
  const total = () => { const its = items(); return its.length ? its[its.length - 1].o1 : 0; };
  const mediaIdx = (v) => { const src = S.sources[v.project_id]; if (!src) return -1; const k = src.media.findIndex((m) => v.s >= m.a - 0.05 && v.s <= m.b + 0.05); return k < 0 ? 0 : k; };
  const media = (v) => { const src = S.sources[v.project_id]; return src ? src.media[mediaIdx(v)] : null; };
  const bounds = (v) => { const m = media(v); return m ? [m.a, m.b] : [v.s, v.e]; };
  const find = (kind, id) => (tl()[kind] || []).find((x) => x.id === id);
  let saveT = null, capT = null;
  const commit = (fn) => {  // every change goes through here: undo history + save
    S.hist.push(JSON.stringify(tl())); if (S.hist.length > 150) S.hist.shift(); S.fut = [];
    fn(); fixTl(); S.ver++; drawAll(); save();
  };
  const save = () => {
    clearTimeout(saveT);
    saveT = setTimeout(async () => {
      const v = S.ver;
      try {
        const r = await api("/api/edits/" + id, { method: "PATCH", json: { timeline: tl() } });
        S.sources = Object.assign(S.sources, r.sources);
        if (v === S.ver && !S.drag) { S.tl = r.timeline; fixTl(); drawAll(); }  // the server may clamp things; take its copy if idle
        E.render_status = r.render_status; drawExport();
      } catch (e) { toast("Couldn't save: " + e.message, true); }
    }, 400);
    loadCaps();
  };
  const loadCaps = () => {
    clearTimeout(capT);
    if (!tl().captions.on) { S.caps = []; drawCaps(); return; }
    capT = setTimeout(async () => { try { S.caps = await api("/api/editor/captions", { method: "POST", json: { timeline: tl() } }); drawCaps(); } catch (e) { /* keep the old ones */ } }, 300);
  };
  const undo = () => { if (!S.hist.length) return; S.fut.push(JSON.stringify(tl())); S.tl = JSON.parse(S.hist.pop()); fixTl(); S.ver++; drawAll(); save(); seek(S.t); };
  const redo = () => { if (!S.fut.length) return; S.hist.push(JSON.stringify(tl())); S.tl = JSON.parse(S.fut.pop()); fixTl(); S.ver++; drawAll(); save(); seek(S.t); };

  // ---------------------------------------------------------------- preview: two layers so cuts are seamless and transitions overlap
  const stageSize = () => {
    const [aw, ah] = tl().aspect.split(":").map(Number);
    const box = $(".edview").clientWidth || 520, maxH = Math.max(260, Math.min(520, window.innerHeight - 380));
    let w = Math.min(box, 760), h = w * ah / aw;
    if (h > maxH) { h = maxH; w = h * aw / ah; }
    return [Math.round(w), Math.round(h)];
  };
  const layoutStage = () => { const [w, h] = stageSize(); Object.assign(stage.style, { width: w + "px", height: h + "px" }); S.H = h; S.W = w; };
  const graph = (ly) => {  // Web Audio per layer: piece volume, fades, crossfades and the quiet-video boost, then a limiter
    if (ly.gain !== null) return;
    try {
      const AC = window.AudioContext || window.webkitAudioContext, ac = window.__vorbixAC = window.__vorbixAC || new AC();
      if (ac.state === "suspended") ac.resume();
      if (!S.lim) { S.lim = ac.createDynamicsCompressor(); S.lim.threshold.value = -3; S.lim.knee.value = 0; S.lim.ratio.value = 20; S.lim.attack.value = 0.003; S.lim.release.value = 0.1; S.lim.connect(ac.destination); }
      ly.gain = ac.createGain(); ac.createMediaElementSource(ly.vid).connect(ly.gain).connect(S.lim);
    } catch (e) { ly.gain = false; }
  };
  const setLevel = (ly, g) => {
    if (ly.gain) { ly.gain.gain.value = g; ly.vid.volume = 1; } else ly.vid.volume = Math.max(0, Math.min(1, g));
  };
  const boostOf = (v) => { const l = (S.sources[v.project_id] || {}).loudness; return l == null ? 1 : Math.pow(10, Math.max(0, Math.min(18, -16 - l)) / 20); };
  // put piece k on layer ly at output time t (paused)
  const prep = (ly, it, t) => new Promise((res) => {
    const m = media(it.v); if (!m) return res();
    const want = Math.max(0, it.v.s - m.a + Math.max(0, t - it.o0) * it.v.speed);
    ly.k = it.k; ly.vid.playbackRate = it.v.speed;
    const go = () => { ly.vid.currentTime = want; res(); };
    if (ly.url !== m.url) {
      ly.url = m.url; ly.vid.src = m.url;
      const ok = () => { ly.vid.removeEventListener("loadedmetadata", ok); ly.vid.playbackRate = it.v.speed; go(); };
      ly.vid.addEventListener("loadedmetadata", ok);
    } else go();
  });
  const env = (it, t) => {  // fade from / to black, 0..1
    const l = t - it.o0, r = it.o1 - t; let a = 1;
    if (it.v.fade_in > 0 && l < it.v.fade_in) a = Math.min(a, Math.max(0, l / it.v.fade_in));
    if (it.v.fade_out > 0 && r < it.v.fade_out) a = Math.min(a, Math.max(0, r / it.v.fade_out));
    return a;
  };
  const look = (ly, it, t) => {  // zoom, framing, color for one layer
    const v = it.v, n = it.o1 - it.o0, f = n > 0 ? Math.max(0, Math.min(1, (t - it.o0) / n)) : 0;
    const z = v.z0 + (v.z1 - v.z0) * f;
    ly.vid.style.objectFit = (v.fit || tl().fit) === "fill" ? "cover" : "contain";
    ly.vid.style.transformOrigin = `${v.px}% ${v.py}%`;
    ly.vid.style.transform = z > 1.001 ? `scale(${z.toFixed(4)})` : "";
    const c = v.color;
    ly.vid.style.filter = (c.b || c.c || c.s) ? `brightness(${(1 + c.b / 250).toFixed(3)}) contrast(${(1 + c.c / 100).toFixed(3)}) saturate(${Math.max(0, 1 + c.s / 100).toFixed(3)})` : "";
    ly.tint.style.background = c.w > 0 ? "#ff8a2a" : "#2a7dff";
    ly.tint.style.opacity = (Math.abs(c.w) / 100 * 0.55).toFixed(3);
  };
  const active = (t) => {  // {main, inc, p}: the piece showing at t and, inside a transition, the one coming in
    const its = items(); if (!its.length) return {};
    let k = 0; for (let i = 0; i < its.length; i++) if (its[i].o0 <= t + 1e-6) k = i;
    if (k > 0 && its[k - 1].d > 0 && t < its[k - 1].o1) return { main: its[k - 1], inc: its[k], p: (t - its[k].o0) / its[k - 1].d, its };
    return { main: its[k], inc: null, p: 0, its };
  };
  const paint = (t) => {
    const a = active(t);
    if (!a.main) { L.forEach((ly) => { ly.wrap.style.opacity = 0; }); return; }
    const mainL = L.find((ly) => ly.k === a.main.k) || L[S.main], other = mainL === L[0] ? L[1] : L[0];
    const ty = a.main.v.tr.type, p = Math.max(0, Math.min(1, a.p));
    let mo = env(a.main, t), io = 0, mv = 1, iv = 0;
    if (a.inc) {
      if (ty === "fadeblack" || ty === "fadewhite") { mo *= Math.max(0, 1 - 2 * p); io = Math.max(0, 2 * p - 1); }
      else io = p;
      mv = 1 - p; iv = p;
      io *= env(a.inc, t);
      look(other, a.inc, t);
    }
    stage.style.background = a.inc && ty === "fadewhite" ? "#fff" : "#000";
    look(mainL, a.main, t);
    mainL.wrap.style.zIndex = 1; mainL.wrap.style.opacity = mo;
    other.wrap.style.zIndex = 2; other.wrap.style.opacity = a.inc && other.k === a.inc.k ? io : 0;
    setLevel(mainL, a.main.v.volume * env(a.main, t) * mv * boostOf(a.main.v));
    if (a.inc) setLevel(other, a.inc.v.volume * env(a.inc, t) * iv * boostOf(a.inc.v));
    else setLevel(other, 0);
  };
  const seek = async (t) => {
    const T = total();
    S.t = Math.max(0, Math.min(t, Math.max(0, T - 0.02)));
    const a = active(S.t);
    if (!a.main) { drawTime(); paint(S.t); return; }
    const mainL = L[S.main], other = L[S.main ^ 1];
    S.cur = a.main.k;
    await prep(mainL, a.main, S.t);
    const nxt = a.inc || a.its[a.main.k + 1];
    if (nxt) prep(other, nxt, a.inc ? S.t : nxt.o0); else other.k = -1;
    if (S.playing) { mainL.vid.play().catch(() => {}); if (a.inc) other.vid.play().catch(() => {}); else other.vid.pause(); }
    drawTime(); paint(S.t); syncMusic(true);
  };
  const play = async () => {
    if (!tl().video.length) return;
    L.forEach(graph);
    S.playing = true; $("#eplay").textContent = "❚❚";
    await seek(S.t >= total() - 0.05 ? 0 : S.t);
    requestAnimationFrame(loop);
  };
  const pause = () => { S.playing = false; L.forEach((ly) => ly.vid.pause()); $("#eplay").textContent = "▶"; Object.values(S.audio).forEach((a) => a.pause()); };
  window.edStop = () => { pause(); };
  const loop = () => {
    if (!S.playing || !document.body.contains(stage)) return;
    const its = items(), mainL = L[S.main], other = L[S.main ^ 1], it = its[S.cur];
    if (!it) { pause(); return; }
    if (mainL.k === it.k && mainL.vid.readyState >= 2) {
      const m = media(it.v);
      S.t = it.o0 + (mainL.vid.currentTime + m.a - it.v.s) / it.v.speed;
    }
    const nx = its[S.cur + 1];
    if (nx) {
      if (other.k !== nx.k && S.t >= nx.o0 - 2) prep(other, nx, nx.o0);  // get the next piece ready
      if (S.t >= nx.o0 && other.k === nx.k && other.vid.paused) other.vid.play().catch(() => {});
      if (S.t >= it.o1 - 0.02 || mainL.vid.ended) {  // this piece is over: the other layer takes over
        mainL.vid.pause(); S.cur = nx.k; S.main ^= 1;
        if (other.vid.paused) other.vid.play().catch(() => {});
        const after = its[nx.k + 1]; if (after) prep(mainL, after, after.o0);
      }
    } else if (S.t >= it.o1 - 0.03 || mainL.vid.ended) { S.t = total(); pause(); }
    paint(S.t); drawTime(); syncMusic(false);
    requestAnimationFrame(loop);
  };
  const syncMusic = (hard) => {
    const live = new Set();
    for (const m of tl().audio) {
      const len = m.e - m.s, local = S.t - m.t0;
      if (local < 0 || local >= len) continue;
      live.add(m.id);
      let a = S.audio[m.id];
      if (!a) { a = S.audio[m.id] = new Audio(`/api/assets/${m.asset_id}/file`); }
      let g = m.volume;
      if (m.fade_in && local < m.fade_in) g *= local / m.fade_in;
      if (m.fade_out && len - local < m.fade_out) g *= (len - local) / m.fade_out;
      if (tl().duck && S.speaking) g *= 0.35;
      a.volume = Math.max(0, Math.min(1, g));
      const want = m.s + local;
      if (hard || Math.abs(a.currentTime - want) > 0.3) a.currentTime = want;
      if (S.playing && a.paused) a.play().catch(() => {});
      if (!S.playing && !a.paused) a.pause();
    }
    for (const [k, a] of Object.entries(S.audio)) if (!live.has(k) && !a.paused) a.pause();
  };
  const drawTime = () => {
    $("#etime").textContent = `${fmtT(S.t)} / ${fmtT(total())}`;
    const ph = $("#eph"); if (ph) ph.style.left = (S.t * S.pps) + "px";
    drawText(); drawCaps();
  };
  const drawText = () => {
    const H = S.H || 300;
    $("#etxt").innerHTML = tl().text.filter((t) => S.t >= t.t0 && S.t < t.t1).map((t) => {
      let op = 1; if (t.anim === "fade") { const fd = Math.min(0.35, (t.t1 - t.t0) / 3); op = Math.min(1, (S.t - t.t0) / fd, (t.t1 - S.t) / fd); }
      const ow = Math.max(1, H * t.size / 100 * 0.06);
      const sh = t.outline ? [...Array(8)].map((_, a) => `${(Math.cos(a / 4 * Math.PI) * ow).toFixed(1)}px ${(Math.sin(a / 4 * Math.PI) * ow).toFixed(1)}px 0 #000`).join(",") : "0 2px 4px rgba(0,0,0,.6)";
      return `<div class="etitem${S.sel && S.sel.id === t.id ? " on" : ""}" data-id="${t.id}"
      style="left:${t.x}%;top:${t.y}%;transform:translate(-${t.x}%,-${t.y}%);opacity:${op.toFixed(2)};font-family:'${t.font}';font-size:${(H * t.size / 100).toFixed(1)}px;color:${t.color};${t.bg ? `background:${t.bg}d9;padding:.12em .35em;` : ""}text-shadow:${t.bg && !t.outline ? "none" : sh}">${esc(t.text).replace(/\n/g, "<br>")}</div>`;
    }).join("");
    $$("#etxt .etitem").forEach((el) => el.onpointerdown = (ev) => dragText(ev, el.dataset.id));
  };
  const capChunks = () => {  // group caption words into lines the way the export does (style's words per line, break on pauses)
    if (S.capKey === S.caps) return S.chunks;
    const st = META.caption_styles[tl().captions.style] || {}, n = st.words || 3, out = []; let cur = [];
    for (const w of S.caps) {
      if (cur.length && (cur.length >= n || w.s - cur[cur.length - 1].e > 0.7)) { out.push(cur); cur = []; }
      cur.push(w);
    }
    if (cur.length) out.push(cur);
    S.capKey = S.caps; S.chunks = out; return out;
  };
  const drawCaps = () => {
    const el = $("#ecap"), c = tl().captions;
    S.speaking = S.caps.some((w) => S.t >= w.s - 0.1 && S.t <= w.e + 0.3);
    if (!c.on || !S.caps.length) { el.innerHTML = ""; return; }
    const ch = capChunks().find((g) => S.t >= g[0].s && S.t <= g[g.length - 1].e + 0.25);
    if (!ch) { el.innerHTML = ""; return; }
    const st = META.caption_styles[c.style] || {}, k = (S.W || 300) / 1080, sz = st.size * c.scale * k;
    const ow = Math.max(0, st.outline_w) * k * 1.3;
    const sh = st.box ? "none" : [...Array(12)].map((_, a) => `${(Math.cos(a / 6 * Math.PI) * ow).toFixed(1)}px ${(Math.sin(a / 6 * Math.PI) * ow).toFixed(1)}px 0 ${st.outline}`).join(",");
    el.style.top = c.y + "%";
    el.innerHTML = `<div style="font-family:'${st.font}';font-weight:${st.weight};font-size:${sz.toFixed(1)}px;color:${st.color};text-shadow:${sh};${st.upper ? "text-transform:uppercase;" : ""}${st.box ? "background:rgba(0,0,0,.6);padding:.1em .4em;border-radius:.2em;" : ""}">${ch.map((w) => {
      const on = S.t >= w.s && S.t < w.e + 0.05 && st.anim !== "none";
      return `<span style="${on ? (st.anim === "box" ? `background:${st.highlight};border-radius:.15em;padding:0 .1em;` : `color:${st.highlight};`) : ""}">${esc(w.w)}</span>`;
    }).join(" ")}</div>`;
  };
  const dragText = (ev, tid) => {  // move a title around the picture
    ev.preventDefault(); select("text", tid);
    const r = stage.getBoundingClientRect(), t = find("text", tid), before = JSON.stringify(tl());
    S.drag = true;
    const mv = (e) => { t.x = Math.max(0, Math.min(100, (e.clientX - r.left) / r.width * 100)); t.y = Math.max(0, Math.min(100, (e.clientY - r.top) / r.height * 100)); drawText(); };
    const up = () => { removeEventListener("pointermove", mv); removeEventListener("pointerup", up); S.drag = false; if (JSON.stringify(tl()) !== before) { S.hist.push(before); S.fut = []; S.ver++; save(); drawProps(); } };
    addEventListener("pointermove", mv); addEventListener("pointerup", up);
  };

  // ---------------------------------------------------------------- timeline
  const fitZoom = () => { const w = (tlEl.clientWidth || 900) - 20; const z = +$("#ezoom").value; S.pps = Math.max(2, w / Math.max(10, total() + 2)) * Math.pow(30, z / 100); };
  const loadPeaks = (pid, mi) => {
    const key = pid + ":" + mi;
    if (S.peaks[key] !== undefined) return S.peaks[key];
    S.peaks[key] = null;
    const get = async () => {
      if (!document.body.contains(stage)) return;
      const r = await fetch(`/api/projects/${pid}/peaks?w=${mi}`).catch(() => null);
      if (r && r.status === 200) { S.peaks[key] = new Uint8Array(await r.arrayBuffer()); drawWaves(); }
      else if (r && r.status === 202) setTimeout(get, 3000);
    };
    get(); return null;
  };
  const drawWaves = () => {
    $$(".eblk.video canvas", tlEl).forEach((cv) => {
      const v = find("video", cv.dataset.id); if (!v) return;
      const m = media(v), pk = m && loadPeaks(v.project_id, mediaIdx(v));
      const w = cv.width = Math.max(1, cv.clientWidth), h = cv.height = cv.clientHeight || 18, ctx = cv.getContext("2d");
      ctx.clearRect(0, 0, w, h); if (!pk) return;
      ctx.fillStyle = v.volume === 0 ? "rgba(255,255,255,.25)" : "rgba(214,255,226,.85)";
      for (let x = 0; x < w; x++) {
        const t0 = v.s + x / S.pps * v.speed - m.a, t1 = v.s + (x + 1) / S.pps * v.speed - m.a;
        let mx = 0; for (let i = Math.floor(t0 * 20); i <= Math.floor(t1 * 20); i++) if (pk[i] > mx) mx = pk[i];
        const bh = Math.max(1, mx / 255 * h * Math.min(1, v.volume)); ctx.fillRect(x, (h - bh) / 2, 1, bh);
      }
    });
  };
  const strip = (v, wpx) => {  // filmstrip tiles for a video block
    const mi = mediaIdx(v), m = media(v); if (!m) return "";
    const tw = 72, secs = tw / S.pps * v.speed, step = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600].find((s) => s >= secs) || 1200;
    let out = ""; for (let x = 0; x < wpx; x += tw) { const ts = Math.round((v.s + x / S.pps * v.speed) / step) * step; out += `<img loading="lazy" src="/api/projects/${v.project_id}/frame?w=${mi}&t=${Math.max(m.a, Math.min(m.b - 0.5, ts)).toFixed(0)}" style="left:${x}px" alt="">`; }
    return out;
  };
  const drawTimeline = () => {
    fitZoom();
    const T = total(), W = Math.max(tlEl.clientWidth - 4, (T + 5) * S.pps);
    const step = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800].find((s) => s * S.pps >= 70) || 3600;
    let ticks = ""; for (let x = 0; x <= T + 5; x += step) ticks += `<span style="left:${x * S.pps}px">${fmtDur(x)}</span>`;
    const blk = (kind, it, o0, o1, label, extra = "") => `<div class="eblk ${kind}${S.sel && S.sel.id === it.id ? " on" : ""}" data-k="${kind}" data-id="${it.id}" style="left:${o0 * S.pps}px;width:${Math.max(4, (o1 - o0) * S.pps)}px">
      ${extra}<i class="hl"></i><span>${label}</span><i class="hr"></i></div>`;
    const its = items();
    const vb = its.map((it) => {
      const v = it.v, wpx = Math.max(4, (it.o1 - it.o0) * S.pps);
      const badges = (v.speed !== 1 ? ` · ${v.speed}×` : "") + (v.z0 > 1 || v.z1 > 1 ? " · 🔍" : "") + (v.color.b || v.color.c || v.color.s || v.color.w ? " · 🎨" : "");
      return blk("video", v, it.o0, it.o1, esc((S.sources[v.project_id] || {}).title || "Video") + ` · ${fmtDur(it.o1 - it.o0)}${badges}`,
        `<div class="efs">${strip(v, wpx)}</div><canvas data-id="${v.id}"></canvas>`);
    }).join("");
    const trs = its.slice(0, -1).map((it) => `<button class="etr${it.d > 0 ? " has" : ""}${S.sel && S.sel.kind === "tr" && S.sel.id === it.v.id ? " on" : ""}" data-tr="${it.v.id}" title="${it.d > 0 ? (ED_TRANS.find((x) => x[0] === it.v.tr.type) || [0, ""])[1] : "Add a transition"}" style="left:${(it.o1 - it.d / 2) * S.pps}px">◆</button>`).join("");
    const ov = its.filter((it) => it.d > 0).map((it) => `<div class="eov" style="left:${(it.o1 - it.d) * S.pps}px;width:${it.d * S.pps}px"></div>`).join("");
    tlEl.innerHTML = `<div class="etlin" style="width:${W}px"><div class="eruler" id="eruler">${ticks}</div>
      <div class="etrack tall" data-track="video"><em>Video</em>${vb}${ov}${trs}</div>
      <div class="etrack thin" data-track="text"><em>Text</em>${tl().text.map((t) => blk("text", t, t.t0, t.t1, esc(t.text.split("\n")[0]))).join("")}</div>
      <div class="etrack thin" data-track="audio"><em>Music${tl().duck ? " · ducked" : ""}</em>${tl().audio.map((m) => blk("audio", m, m.t0, m.t0 + m.e - m.s, "♪ " + esc(m.name || "Music"))).join("")}</div>
      ${tl().captions.on ? `<div class="etrack cap" data-track="captions"><em>Captions</em>${S.caps.length ? capChunks().map((g) => `<div class="ecw" style="left:${g[0].s * S.pps}px;width:${Math.max(2, (g[g.length - 1].e - g[0].s) * S.pps)}px"></div>`).join("") : ""}</div>` : ""}
      <div class="eph" id="eph" style="left:${S.t * S.pps}px"></div></div>`;
    $$(".eblk", tlEl).forEach((el) => el.onpointerdown = (ev) => dragBlock(ev, el));
    $$(".etr", tlEl).forEach((b) => b.onpointerdown = (ev) => { ev.stopPropagation(); select("tr", b.dataset.tr); });
    const scrub = (ev) => {
      const r = $(".etlin", tlEl).getBoundingClientRect();
      const go = (e) => seek((e.clientX - r.left) / S.pps);
      go(ev); const mv = (e) => go(e); const up = () => { removeEventListener("pointermove", mv); removeEventListener("pointerup", up); };
      addEventListener("pointermove", mv); addEventListener("pointerup", up);
    };
    $("#eruler").onpointerdown = scrub;
    $$(".etrack", tlEl).forEach((tr) => tr.onpointerdown = (ev) => { if (ev.target === tr || ev.target.tagName === "EM" || ev.target.classList.contains("ecw")) { select(null); scrub(ev); } });
    requestAnimationFrame(drawWaves);
  };
  const snapPts = (skipId) => {
    const pts = [S.t, 0, total()];
    items().forEach((it) => { if (it.v.id !== skipId) pts.push(it.o0, it.o1); });
    tl().text.forEach((t) => { if (t.id !== skipId) pts.push(t.t0, t.t1); });
    tl().audio.forEach((m) => { if (m.id !== skipId) pts.push(m.t0, m.t0 + m.e - m.s); });
    return pts;
  };
  const snap = (t, pts) => { const tol = 8 / S.pps; let best = t, d = tol; for (const p of pts) if (Math.abs(p - t) < d) { d = Math.abs(p - t); best = p; } return best; };
  const dragBlock = (ev, el) => {
    ev.preventDefault(); ev.stopPropagation();
    const kind = el.dataset.k, iid = el.dataset.id, mode = ev.target.classList.contains("hl") ? "l" : ev.target.classList.contains("hr") ? "r" : "m";
    select(kind, iid);
    const before = JSON.stringify(tl()), x0 = ev.clientX, pts = snapPts(iid);
    const it = find(kind, iid), orig = JSON.parse(JSON.stringify(it));
    let moved = false, ghost = null, order = null;
    S.drag = true;
    const mv = (e) => {
      const dt = (e.clientX - x0) / S.pps;
      if (Math.abs(e.clientX - x0) > 3) moved = true;
      if (!moved) return;
      if (kind === "video") {
        const [a, b] = bounds(it), sp = it.speed;
        if (mode === "l") it.s = Math.max(a, Math.min(orig.e - ED_MIN * sp, orig.s + dt * sp));
        else if (mode === "r") it.e = Math.min(b, Math.max(orig.s + ED_MIN * sp, orig.e + dt * sp));
        else {  // reorder: show where it will land
          const its = items(), xs = (e.clientX - $(".etlin", tlEl).getBoundingClientRect().left) / S.pps;
          const rest = its.filter((x) => x.v.id !== iid);
          order = rest.findIndex((x) => xs < (x.o0 + x.o1) / 2);
          if (!ghost) { ghost = document.createElement("div"); ghost.className = "eins"; $(".etrack[data-track=video]", tlEl).appendChild(ghost); }
          ghost.style.left = ((order < 0 ? (rest.length ? rest[rest.length - 1].o1 : 0) : rest[order].o0) * S.pps) + "px";
          el.style.transform = `translateX(${e.clientX - x0}px)`; el.style.opacity = .7;
          return;
        }
      } else if (kind === "text") {
        const len = orig.t1 - orig.t0;
        if (mode === "l") it.t0 = Math.max(0, Math.min(orig.t1 - ED_MIN, snap(orig.t0 + dt, pts)));
        else if (mode === "r") it.t1 = Math.min(total(), Math.max(orig.t0 + ED_MIN, snap(orig.t1 + dt, pts)));
        else { let t0 = snap(orig.t0 + dt, pts); if (t0 === orig.t0 + dt) t0 = snap(orig.t0 + dt + len, pts) - len; it.t0 = Math.max(0, Math.min(total() - len, t0)); it.t1 = it.t0 + len; }
      } else if (kind === "audio") {
        const len = orig.e - orig.s, n = (S.lib && (S.lib.music.find((x) => x.id === it.asset_id) || {}).duration) || 1e9;
        if (mode === "l") { const d = Math.max(-orig.s, Math.min(len - ED_MIN, snap(orig.t0 + dt, pts) - orig.t0)); it.s = orig.s + d; it.t0 = Math.max(0, orig.t0 + d); }
        else if (mode === "r") it.e = Math.min(n, Math.max(orig.s + ED_MIN, snap(orig.t0 + len + dt, pts) - orig.t0 + orig.s));
        else it.t0 = Math.max(0, snap(orig.t0 + dt, pts));
      }
      drawTimeline(); drawTime();
    };
    const up = () => {
      removeEventListener("pointermove", mv); removeEventListener("pointerup", up); S.drag = false;
      if (kind === "video" && mode === "m" && moved && order !== null) {
        const arr = tl().video, k = arr.findIndex((x) => x.id === iid), [item] = arr.splice(k, 1);
        arr.splice(order < 0 ? arr.length : order, 0, item);
      }
      if (moved && JSON.stringify(tl()) !== before) { S.hist.push(before); S.fut = []; S.ver++; save(); seek(S.t); }
      drawAll();
    };
    addEventListener("pointermove", mv); addEventListener("pointerup", up);
  };

  // ---------------------------------------------------------------- editing actions
  const select = (kind, iid) => { S.sel = kind ? { kind, id: iid } : null; drawTimeline(); drawProps(); drawText(); };
  const split = () => {
    const t = S.t;
    if (S.sel && (S.sel.kind === "text" || S.sel.kind === "audio")) {
      const it = find(S.sel.kind, S.sel.id); if (!it) return;
      if (S.sel.kind === "text" && t > it.t0 + ED_MIN && t < it.t1 - ED_MIN) return commit(() => { const b = Object.assign({}, it, { id: edId(), t0: t }); it.t1 = t; tl().text.push(b); });
      if (S.sel.kind === "audio" && t > it.t0 + ED_MIN && t < it.t0 + it.e - it.s - ED_MIN) return commit(() => { const cut = it.s + (t - it.t0); const b = Object.assign({}, it, { id: edId(), s: cut, t0: t, fade_in: 0 }); it.e = cut; it.fade_out = 0; tl().audio.push(b); });
      return toast("Move the playhead inside the selected item to split it.", true);
    }
    const its = items(), k = its.findIndex((it) => t > it.o0 + ED_MIN && t < it.o1 - ED_MIN);
    if (k < 0) return toast("Move the playhead inside a video piece to split it.", true);
    commit(() => {
      const v = its[k].v, cut = v.s + (t - its[k].o0) * v.speed, z = v.z0 + (v.z1 - v.z0) * (t - its[k].o0) / (its[k].o1 - its[k].o0);
      const b = JSON.parse(JSON.stringify(v)); Object.assign(b, { id: edId(), s: cut, fade_in: 0, z0: z });
      v.e = cut; v.fade_out = 0; v.z1 = z; v.tr = { type: "cut", d: 0.5 };
      tl().video.splice(k + 1, 0, b);
    });
  };
  const del = () => {
    if (!S.sel) return toast("Select something on the timeline first.", true);
    const { kind, id: iid } = S.sel;
    if (kind === "tr") { const v = find("video", iid); if (v) commit(() => { v.tr.type = "cut"; S.sel = null; }); return; }
    commit(() => { tl()[kind] = tl()[kind].filter((x) => x.id !== iid); S.sel = null; });
    if (kind === "video") seek(Math.min(S.t, total()));
  };
  const dup = () => {
    if (!S.sel || S.sel.kind === "tr") return toast("Select a piece on the timeline first.", true);
    const { kind, id: iid } = S.sel, arr = tl()[kind], k = arr.findIndex((x) => x.id === iid); if (k < 0) return;
    const b = JSON.parse(JSON.stringify(arr[k])); b.id = edId();
    commit(() => {
      if (kind === "video") arr.splice(k + 1, 0, b);
      else if (kind === "text") { const n = b.t1 - b.t0; b.t0 = Math.min(b.t1, Math.max(0, total() - n)); b.t1 = b.t0 + n; arr.push(b); }
      else { b.t0 = arr[k].t0 + (arr[k].e - arr[k].s); arr.push(b); }
      S.sel = { kind, id: b.id };
    });
  };
  const addText = () => {
    if (!total()) return toast("Add a video first.", true);
    const t0 = Math.min(S.t, Math.max(0, total() - 1)), it = { id: edId(), t0, t1: Math.min(total(), t0 + 3), text: "Your text", size: 7, color: "#ffffff", bg: "", x: 50, y: 15, font: "Poppins", outline: false, anim: "fade" };
    commit(() => tl().text.push(it)); select("text", it.id);
  };
  const addVideo = (pid, s, e) => {
    const src = S.sources[pid] || (S.lib && S.lib.videos.find((v) => v.id === pid)); if (!src) return;
    S.sources[pid] = src;
    const pieces = s === undefined ? src.media.map((m) => [m.a, m.b]) : [[s, e]];
    const was = total();
    commit(() => pieces.forEach(([a, b]) => tl().video.push(edNorm({ id: edId(), project_id: pid, s: a, e: b }))));
    toast(`Added at ${fmtT(was)}`);
    seek(was ? S.t : 0);
  };
  const addMusic = (m) => {
    if (!total()) return toast("Add a video first.", true);
    const t0 = S.t >= total() - 0.5 ? 0 : S.t;
    const it = { id: edId(), asset_id: m.id, name: m.name, t0, s: 0, e: Math.min(m.duration, Math.max(ED_MIN, total() - t0)), volume: 0.5, fade_in: 1, fade_out: 2 };
    commit(() => tl().audio.push(it)); select("audio", it.id);
  };
  const removePauses = async (v) => {
    let words;
    try { words = await api(`/api/projects/${v.project_id}/words?s=${v.s}&e=${v.e}`); } catch (e) { return toast(e.message, true); }
    words = words.filter((w) => w.s >= v.s - 0.05 && w.e <= v.e + 0.05);
    if (!words.length) return toast("No speech found in this piece, so there are no pauses to cut.", true);
    const segs = [];
    for (const w of words) {
      const a = Math.max(v.s, w.s - 0.12), b = Math.min(v.e, w.e + 0.18);
      const last = segs[segs.length - 1];
      if (last && a - last[1] < 0.45) last[1] = Math.max(last[1], b); else segs.push([a, b]);
    }
    const keep = segs.filter(([a, b]) => (b - a) / v.speed >= ED_MIN);
    const cut = (v.e - v.s) - keep.reduce((x, [a, b]) => x + b - a, 0);
    if (keep.length < 2 && cut < 0.5) return toast("This piece has no long pauses.");
    const k = tl().video.findIndex((x) => x.id === v.id);
    commit(() => {
      const parts = keep.map(([a, b], i) => Object.assign(JSON.parse(JSON.stringify(v)), { id: edId(), s: a, e: b,
        fade_in: i === 0 ? v.fade_in : 0, fade_out: i === keep.length - 1 ? v.fade_out : 0,
        tr: i === keep.length - 1 ? v.tr : { type: "cut", d: 0.5 } }));
      tl().video.splice(k, 1, ...parts); S.sel = null;
    });
    toast(`Cut ${keep.length - 1 + (keep[0][0] > v.s + 0.3 ? 1 : 0)} pauses, ${fmtT(cut / v.speed)} shorter`);
  };

  // ---------------------------------------------------------------- side panels
  const drawLib = async () => {
    $$("#eltabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === S.tab));
    const el = $("#elib");
    if (S.tab === "text") {
      const pres = [["Big title", { size: 10, bg: "", y: 12, font: "Anton", outline: true }], ["Caption bar", { size: 6, bg: "#000000", y: 85, font: "Inter" }],
        ["Highlight", { size: 7, bg: "#7c3aed", y: 15, font: "Poppins" }], ["Lower third", { size: 5, bg: "#111111", y: 82, x: 6, font: "Montserrat" }]];
      el.innerHTML = `<div class="small muted mb">Titles show over the video. Drag them on the picture to place them, and drag their ends on the timeline to set when they show.</div>
        <button class="btn primary" id="lt">T+ Add text at the playhead</button>
        ${pres.map(([n], k) => `<button class="btn small mt" data-pre="${k}" style="display:block">${n}</button>`).join("")}`;
      $("#lt").onclick = addText;
      $$("[data-pre]", el).forEach((b) => b.onclick = () => { addText(); const t = S.sel && find("text", S.sel.id); if (t) commit(() => Object.assign(t, pres[+b.dataset.pre][1])); });
      return;
    }
    if (S.tab === "captions") {
      const c = tl().captions, styles = META.caption_styles;
      el.innerHTML = `<label class="row mb"><input type="checkbox" id="ccon" ${c.on ? "checked" : ""}> <b>Show captions</b></label>
        <div class="small muted mb">Made from each video's transcript, so they follow your cuts, speed changes and removed pauses.</div>
        <div class="ecstyles">${Object.entries(styles).map(([k, st]) => `<button class="ecst${c.style === k ? " on" : ""}" data-cs="${k}" style="font-family:'${st.font}';font-weight:${st.weight};color:${st.color};${st.upper ? "text-transform:uppercase;" : ""}"><span style="color:${st.highlight}">${esc(st.label.split(" ")[0])}</span> ${esc(st.label.split(" ").slice(1).join(" ") || "style")}</button>`).join("")}</div>
        <div class="field mt"><span>Position <b>${Math.round(c.y)}%</b></span><input type="range" id="ccy" min="5" max="95" value="${c.y}"></div>
        <div class="field"><span>Size <b>${Math.round(c.scale * 100)}%</b></span><input type="range" id="ccs" min="40" max="200" value="${Math.round(c.scale * 100)}"></div>`;
      $("#ccon").onchange = (e) => commit(() => { tl().captions.on = e.target.checked; });
      $$("[data-cs]", el).forEach((b) => b.onclick = () => commit(() => { tl().captions.on = true; tl().captions.style = b.dataset.cs; }));
      $("#ccy").oninput = (e) => { tl().captions.y = +e.target.value; drawCaps(); };
      $("#ccy").onchange = () => commit(() => {});
      $("#ccs").oninput = (e) => { tl().captions.scale = +e.target.value / 100; drawCaps(); };
      $("#ccs").onchange = () => commit(() => {});
      return;
    }
    if (!S.lib) { el.innerHTML = `<div class="small muted">Loading…</div>`; S.lib = await api("/api/editor/library"); }
    if (S.tab === "videos") {
      el.innerHTML = `<button class="btn small mb" id="lnew">+ Bring in a new video</button>${S.lib.videos.map((v) => `<div class="evid">
        <div class="row">${v.thumb ? `<img src="${v.thumb}" alt="">` : `<div class="eph"></div>`}<div class="grow"><b class="small">${esc(v.title)}</b><div class="small muted">${fmtDur(v.duration)}${v.trimmed ? " · trimmed" : ""}</div></div></div>
        <div class="row mt"><button class="btn small" data-addv="${v.id}">+ ${v.trimmed ? "All kept footage" : "Whole video"}</button></div>
        ${v.clips.length ? `<details class="mt"><summary class="small muted">${v.clips.length} clips</summary>${v.clips.map((c) => `<div class="row small eclip"><span class="grow">${esc(c.title)}<span class="muted"> · ${fmtDur(c.end - c.start)}</span></span><button class="btn small ghost" data-addc="${v.id}:${c.start}:${c.end}">+</button></div>`).join("")}</details>` : ""}</div>`).join("") || '<div class="small muted">No videos yet.</div>'}`;
      $("#lnew").onclick = () => newEditModal(async (pid) => { S.lib = await api("/api/editor/library"); addVideo(pid); drawLib(); });
      $$("[data-addv]", el).forEach((b) => b.onclick = () => addVideo(+b.dataset.addv));
      $$("[data-addc]", el).forEach((b) => b.onclick = () => { const [p, s, e] = b.dataset.addc.split(":").map(Number); addVideo(p, s, e); });
    } else {
      el.innerHTML = `<label class="btn small mb">⬆ Upload music<input type="file" id="lmu" accept="audio/*" hidden></label>
        <label class="row small mb"><input type="checkbox" id="ldk" ${tl().duck ? "checked" : ""}> Lower the music when people talk</label>
        <div class="small muted mb">Use music you have the rights to. Added music starts at the playhead.</div>
        ${S.lib.music.map((m) => `<div class="row small eclip"><span class="grow">♪ ${esc(m.name)}<span class="muted"> · ${fmtDur(m.duration)}</span></span>
          <button class="btn small ghost" data-addm="${m.id}">+</button><button class="btn small ghost" data-rmm="${m.id}" title="Remove from your music">🗑</button></div>`).join("") || '<div class="small muted">No music uploaded yet.</div>'}`;
      $("#ldk").onchange = (e) => commit(() => { tl().duck = e.target.checked; });
      $("#lmu").onchange = async (e) => {
        const f = e.target.files[0]; if (!f) return;
        const fd = new FormData(); fd.append("file", f);
        try { const m = await api("/api/assets", { method: "POST", body: fd }); S.lib.music.unshift(m); drawLib(); toast("Music uploaded"); } catch (er) { toast(er.message, true); }
      };
      $$("[data-addm]", el).forEach((b) => b.onclick = () => addMusic(S.lib.music.find((m) => m.id === +b.dataset.addm)));
      $$("[data-rmm]", el).forEach((b) => b.onclick = async () => {
        if (tl().audio.some((a) => a.asset_id === +b.dataset.rmm)) return toast("That music is used in this edit. Remove it from the timeline first.", true);
        if (!confirm("Remove this music file? Other edits that use it lose it too.")) return;
        await api("/api/assets/" + b.dataset.rmm, { method: "DELETE" }); S.lib.music = S.lib.music.filter((m) => m.id !== +b.dataset.rmm); drawLib();
      });
    }
  };
  const field = (label, inner) => `<div class="field"><span>${label}</span>${inner}</div>`;
  const slider = (id, label, val, min, max, step, fmt) => field(`${label} <b id="${id}l">${fmt(val)}</b>`, `<input type="range" id="${id}" min="${min}" max="${max}" step="${step}" value="${val}">`);
  // live slider: preview while dragging, one undo step on release
  const live = (id, fmt, apply) => {
    const el = $("#" + id); if (!el) return;
    let before = null;
    el.oninput = () => { if (before === null) before = JSON.stringify(tl()); apply(+el.value); $("#" + id + "l").textContent = fmt(+el.value); paint(S.t); drawText(); };
    el.onchange = () => { if (before !== null && before !== JSON.stringify(tl())) { S.hist.push(before); S.fut = []; S.ver++; save(); drawTimeline(); } before = null; };
  };
  const pct = (x) => Math.round(x) + "%", secs = (x) => (+x).toFixed(1) + "s", sgn = (x) => (x > 0 ? "+" : "") + Math.round(x);
  const drawProps = () => {
    const el = $("#eprops");
    if (S.sel && S.sel.kind === "tr") {
      const v = find("video", S.sel.id); if (!v) { S.sel = null; return drawProps(); }
      el.innerHTML = `<h3>Transition</h3><div class="small muted mb">Between this piece and the next.</div>
        <div class="etrgrid">${ED_TRANS.map(([k, n]) => `<button class="btn small${v.tr.type === k ? " primary" : ""}" data-tt="${k}">${n}</button>`).join("")}</div>
        ${v.tr.type !== "cut" ? slider("ptd", "Length", v.tr.d, 0.1, 3, 0.1, secs) : ""}
        <div class="small muted">The preview shows wipes and slides as a dissolve; the export has the real effect.</div>`;
      $$("[data-tt]", el).forEach((b) => b.onclick = () => commit(() => { v.tr.type = b.dataset.tt; }));
      live("ptd", secs, (x) => { v.tr.d = x; });
      return;
    }
    const it = S.sel && find(S.sel.kind, S.sel.id);
    if (!it) {
      el.innerHTML = `<h3>Edit</h3><div class="small muted">Click a piece on the timeline to change it.</div>
        <div class="small mt"><b>Shortcuts</b><br>Space or K: play / pause<br>J / L: back / forward 2 s<br>← →: 1 second · , . : one frame<br>S: split at the playhead<br>Delete: remove (the gap closes)<br>Ctrl+D: duplicate<br>Ctrl+Z / Ctrl+Shift+Z: undo / redo</div>`;
      return;
    }
    if (S.sel.kind === "video") {
      const v = it, src = S.sources[v.project_id] || {}, [a, b] = bounds(v), c = v.color;
      el.innerHTML = `<h3>Video piece</h3><div class="small muted mb">${esc(src.title || "")}<br>${fmtDur(v.s)}–${fmtDur(v.e)} of the source · plays ${fmtT(plen(v))}</div>
        <div class="tabs" id="ptabs">${["Basics", "Framing", "Color", "Fades"].map((n) => `<button data-pt="${n}" class="${(S.ptab || "Basics") === n ? "on" : ""}">${n}</button>`).join("")}</div><div id="pbody"></div>`;
      $$("[data-pt]", el).forEach((bt) => bt.onclick = () => { S.ptab = bt.dataset.pt; drawProps(); });
      const body = $("#pbody"), tab = S.ptab || "Basics";
      if (tab === "Basics") {
        body.innerHTML = `${field("Speed", `<div class="seg wrap">${ED_SPEEDS.map((x) => `<button data-sp="${x}" class="${v.speed === x ? "on" : ""}">${x}×</button>`).join("")}</div>`)}
          ${slider("pv", "Volume", Math.round(v.volume * 100), 0, 200, 1, pct)}
          <div class="row wrap mb"><button class="btn small" id="pmute">${v.volume === 0 ? "🔊 Unmute" : "🔇 Mute"}</button><button class="btn small" id="ppause" title="Cut out the silent gaps between words, using the transcript">✂ Remove pauses</button></div>
          <div class="row">${field("Start (s)", `<input type="number" id="ps" step="0.1" min="${a}" max="${b}" value="${v.s.toFixed(1)}" style="width:96px">`)}${field("End (s)", `<input type="number" id="pe" step="0.1" min="${a}" max="${b}" value="${v.e.toFixed(1)}" style="width:96px">`)}</div>`;
        $$("[data-sp]", body).forEach((bt) => bt.onclick = () => commit(() => { v.speed = +bt.dataset.sp; }));
        live("pv", pct, (x) => { v.volume = x / 100; });
        $("#pmute").onclick = () => commit(() => { v.volume = v.volume === 0 ? 1 : 0; });
        $("#ppause").onclick = () => removePauses(v);
        $("#ps").onchange = (e) => commit(() => { v.s = Math.max(a, Math.min(v.e - ED_MIN, +e.target.value)); });
        $("#pe").onchange = (e) => commit(() => { v.e = Math.min(b, Math.max(v.s + ED_MIN, +e.target.value)); });
      } else if (tab === "Framing") {
        body.innerHTML = `${field("Fit", `<div class="seg"><button data-pf="" class="${!v.fit ? "on" : ""}">Same as edit</button><button data-pf="fit" class="${v.fit === "fit" ? "on" : ""}">Fit</button><button data-pf="fill" class="${v.fit === "fill" ? "on" : ""}">Fill</button></div>`)}
          <div class="row wrap mb"><button class="btn small" data-zp="1.25,1.25">Punch in</button><button class="btn small" data-zp="1,1.25">Slow zoom in</button><button class="btn small" data-zp="1.25,1">Slow zoom out</button><button class="btn small" data-zp="1,1">Reset</button></div>
          ${slider("pz0", "Zoom at start", Math.round(v.z0 * 100), 100, 300, 1, pct)}${slider("pz1", "Zoom at end", Math.round(v.z1 * 100), 100, 300, 1, pct)}
          ${slider("ppx", "Focus across", v.px, 0, 100, 1, pct)}${slider("ppy", "Focus down", v.py, 0, 100, 1, pct)}
          <div class="small muted">Zoom picks where to look: set the focus on the face or action.</div>`;
        $$("[data-pf]", body).forEach((bt) => bt.onclick = () => commit(() => { v.fit = bt.dataset.pf || null; }));
        $$("[data-zp]", body).forEach((bt) => bt.onclick = () => commit(() => { const [z0, z1] = bt.dataset.zp.split(",").map(Number); v.z0 = z0; v.z1 = z1; }));
        live("pz0", pct, (x) => { v.z0 = x / 100; }); live("pz1", pct, (x) => { v.z1 = x / 100; });
        live("ppx", pct, (x) => { v.px = x; }); live("ppy", pct, (x) => { v.py = x; });
      } else if (tab === "Color") {
        body.innerHTML = `<div class="elooks">${Object.keys(ED_LOOKS).map((n) => `<button class="btn small" data-lk="${n}">${n}</button>`).join("")}</div>
          ${slider("pcb", "Brightness", c.b, -100, 100, 1, sgn)}${slider("pcc", "Contrast", c.c, -100, 100, 1, sgn)}
          ${slider("pcs", "Saturation", c.s, -100, 100, 1, sgn)}${slider("pcw", "Warmth", c.w, -100, 100, 1, sgn)}
          <button class="btn small" id="pcall" title="Use these colors on every piece">Apply to all pieces</button>`;
        $$("[data-lk]", body).forEach((bt) => bt.onclick = () => commit(() => { v.color = Object.assign({}, ED_LOOKS[bt.dataset.lk]); }));
        live("pcb", sgn, (x) => { c.b = x; }); live("pcc", sgn, (x) => { c.c = x; });
        live("pcs", sgn, (x) => { c.s = x; }); live("pcw", sgn, (x) => { c.w = x; });
        $("#pcall").onclick = () => commit(() => tl().video.forEach((x) => { x.color = Object.assign({}, v.color); }));
      } else {
        const mx = Math.max(0.1, Math.min(3, plen(v) / 2));
        body.innerHTML = `${slider("pfi", "Fade in from black", v.fade_in, 0, mx, 0.1, secs)}${slider("pfo", "Fade out to black", v.fade_out, 0, mx, 0.1, secs)}
          <div class="small muted">Fades work on the sound too. For a fade between two pieces, click the ◆ between them.</div>`;
        live("pfi", secs, (x) => { v.fade_in = x; }); live("pfo", secs, (x) => { v.fade_out = x; });
      }
    } else if (S.sel.kind === "text") {
      el.innerHTML = `<h3>Text</h3>${field("Text", `<textarea id="ptx" rows="3">${esc(it.text)}</textarea>`)}
        ${field("Font", `<select id="pfn">${ED_FONTS.map((f) => `<option ${it.font === f ? "selected" : ""} style="font-family:'${f}'">${f}</option>`).join("")}</select>`)}
        ${slider("psz", "Size", it.size, 2, 30, 0.5, (x) => (+x).toFixed(1))}
        <div class="row">${field("Color", `<input type="color" id="pco" value="${it.color}">`)}${field("Background", `<div class="row"><input type="checkbox" id="pbgo" ${it.bg ? "checked" : ""}><input type="color" id="pbg" value="${it.bg || "#000000"}"></div>`)}</div>
        <label class="row small mb"><input type="checkbox" id="pol" ${it.outline ? "checked" : ""}> Outline</label>
        <label class="row small mb"><input type="checkbox" id="pan" ${it.anim === "fade" ? "checked" : ""}> Fade in and out</label>
        ${field("Show from / to (seconds)", `<div class="row"><input type="number" id="pt0" step="0.1" value="${it.t0.toFixed(1)}" style="width:80px"><input type="number" id="pt1" step="0.1" value="${it.t1.toFixed(1)}" style="width:80px"></div>`)}
        <div class="small muted">Drag the text on the picture to move it.</div>`;
      $("#ptx").onchange = (e) => commit(() => { it.text = e.target.value || " "; });
      $("#ptx").oninput = (e) => { it.text = e.target.value; drawText(); };
      $("#pfn").onchange = (e) => commit(() => { it.font = e.target.value; });
      live("psz", (x) => (+x).toFixed(1), (x) => { it.size = x; });
      $("#pco").onchange = (e) => commit(() => { it.color = e.target.value; });
      $("#pbgo").onchange = (e) => commit(() => { it.bg = e.target.checked ? $("#pbg").value : ""; });
      $("#pbg").onchange = (e) => commit(() => { if ($("#pbgo").checked) it.bg = e.target.value; });
      $("#pol").onchange = (e) => commit(() => { it.outline = e.target.checked; });
      $("#pan").onchange = (e) => commit(() => { it.anim = e.target.checked ? "fade" : "none"; });
      $("#pt0").onchange = (e) => commit(() => { it.t0 = Math.max(0, Math.min(it.t1 - ED_MIN, +e.target.value)); });
      $("#pt1").onchange = (e) => commit(() => { it.t1 = Math.min(total(), Math.max(it.t0 + ED_MIN, +e.target.value)); });
    } else {
      const ln = it.e - it.s, mx = Math.max(0.1, Math.min(10, ln / 2));
      el.innerHTML = `<h3>Music</h3><div class="small muted mb">♪ ${esc(it.name || "")}<br>Plays ${fmtT(ln)} from ${fmtT(it.t0)}</div>
        ${slider("pv", "Volume", Math.round(it.volume * 100), 0, 200, 1, pct)}
        ${slider("pfi", "Fade in", it.fade_in, 0, mx, 0.1, secs)}${slider("pfo", "Fade out", it.fade_out, 0, mx, 0.1, secs)}
        <label class="row small mb"><input type="checkbox" id="pdk" ${tl().duck ? "checked" : ""}> Lower the music when people talk</label>
        <div class="small muted">Drag its left edge to skip the start of the song, the right edge to end it sooner.</div>`;
      live("pv", pct, (x) => { it.volume = x / 100; });
      live("pfi", secs, (x) => { it.fade_in = x; }); live("pfo", secs, (x) => { it.fade_out = x; });
      $("#pdk").onchange = (e) => commit(() => { tl().duck = e.target.checked; });
    }
  };
  const drawExport = () => {
    const el = $("#eexp"), st = E.render_status;
    if (st === "queued" || st === "rendering") { el.innerHTML = `<span class="small muted">Exporting… ${Math.round((E.render_progress || 0) * 100)}%</span>`; return; }
    el.innerHTML = `${E.has_render && st === "done" ? `<a class="btn" href="/api/edits/${id}/download?dl=1">⬇ Download MP4</a>` : ""}
      ${st === "failed" ? `<span class="small" style="color:#fca5a5" title="${esc(E.render_error || "")}">Export failed</span>` : ""}
      <select id="eq"><option value="1080p">1080p</option><option value="720p">720p</option></select>
      <button class="btn primary" id="ego">${st === "done" || st === "stale" ? "Export again" : "Export"}</button>`;
    $("#ego").onclick = async () => {
      if (!total()) return toast("Add a video first.", true);
      clearTimeout(saveT);
      await api("/api/edits/" + id, { method: "PATCH", json: { timeline: tl() } });
      await api(`/api/edits/${id}/render`, { method: "POST", json: { quality: $("#eq").value } });
      E.render_status = "queued"; drawExport(); pollExport();
    };
  };
  const pollExport = () => {
    const t = setInterval(async () => {
      if (!document.body.contains(stage)) return clearInterval(t);
      const s = await api(`/api/edits/${id}/status`).catch(() => null); if (!s) return;
      Object.assign(E, s); drawExport();
      if (!["queued", "rendering"].includes(s.render_status)) { clearInterval(t); if (s.render_status === "done") toast("Export ready"); else if (s.render_status === "failed") toast("Export failed: " + (s.render_error || "").slice(-200), true); }
    }, 1500);
    timers.push(t);
  };
  const drawHead = () => {
    $$("#easp button").forEach((b) => b.classList.toggle("on", b.dataset.a === tl().aspect));
    $$("#efit button").forEach((b) => b.classList.toggle("on", b.dataset.f === tl().fit));
  };
  const drawAll = () => {
    layoutStage(); drawHead(); drawTimeline(); drawTime(); drawProps(); paint(S.t);
    $("#eempty").classList.toggle("hidden", tl().video.length > 0);
    if (S.t > total()) seek(total());
    if (S.tab === "captions") drawLib();
  };

  // ---------------------------------------------------------------- wiring
  $("#etitle").onchange = async (e) => { await api("/api/edits/" + id, { method: "PATCH", json: { title: e.target.value } }); crumbs([["Editor", "#/editor"], [e.target.value]]); };
  $$("#easp button").forEach((b) => b.onclick = () => commit(() => { tl().aspect = b.dataset.a; }));
  $$("#efit button").forEach((b) => b.onclick = () => commit(() => { tl().fit = b.dataset.f; }));
  $$("#eltabs button").forEach((b) => b.onclick = () => { S.tab = b.dataset.t; drawLib(); });
  $("#eundo").onclick = undo; $("#eredo").onclick = redo;
  $("#eplay").onclick = () => S.playing ? pause() : play();
  $("#eback").onclick = () => seek(S.t - 2); $("#efwd").onclick = () => seek(S.t + 2);
  stage.onclick = (e) => { if (e.target.tagName === "VIDEO" || e.target === stage || e.target.classList.contains("etint")) S.playing ? pause() : play(); };
  $("#esplit").onclick = split; $("#edel").onclick = del; $("#edup").onclick = dup; $("#eaddt").onclick = addText;
  $("#ezoom").oninput = () => drawTimeline();
  const onKey = (e) => {
    if (!document.body.contains(stage)) return removeEventListener("keydown", onKey);
    if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || document.querySelector(".modal-bg")) return;
    const k = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey;
    if (k === " ") { e.preventDefault(); S.playing ? pause() : play(); }
    else if (k === "k" && !mod) pause();
    else if (k === "l" && !mod) { if (S.playing) seek(S.t + 2); else play(); }
    else if (k === "j" && !mod) seek(S.t - 2);
    else if (k === "s" && !mod) split();
    else if (k === "delete" || k === "backspace") del();
    else if (k === "d" && mod) { e.preventDefault(); dup(); }
    else if (k === "z" && mod) { e.preventDefault(); e.shiftKey ? redo() : undo(); }
    else if (k === "y" && mod) { e.preventDefault(); redo(); }
    else if (k === "arrowleft" || k === "arrowright") { e.preventDefault(); seek(S.t + (k === "arrowleft" ? -1 : 1)); }
    else if (k === "," || k === ".") { pause(); seek(S.t + (k === "," ? -1 : 1) / 30); }
    else if (k === "home") seek(0); else if (k === "end") seek(total());
  };
  addEventListener("keydown", onKey);
  const onResize = () => { if (!document.body.contains(stage)) return removeEventListener("resize", onResize); layoutStage(); drawTimeline(); drawText(); drawCaps(); };
  addEventListener("resize", onResize);
  timers.push(setInterval(() => { if (!document.body.contains(stage)) { pause(); S.audio = {}; } }, 1000));

  drawAll(); drawLib(); drawExport(); loadCaps();
  if (["queued", "rendering"].includes(E.render_status)) pollExport();
  if (tl().video.length) seek(0);
}
