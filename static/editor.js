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
async function editorPage(id) {
  let E;
  try { E = await api("/api/edits/" + id); } catch (e) { view.innerHTML = `<div class="page card">That edit doesn't exist anymore. <a href="#/editor">Back to the Editor</a></div>`; return; }
  crumbs([["Editor", "#/editor"], [E.title]]);
  const S = { tl: E.timeline, sources: E.sources, lib: null, sel: null, t: 0, playing: false, pps: 0, hist: [], fut: [],
              ver: 0, cur: -1, loading: false, audio: {}, drag: null, tab: "videos" };
  view.innerHTML = `<div class="page edpage">
    <div class="row mb wrap edhead"><input id="etitle" value="${esc(E.title)}" class="etitle">
      <div class="seg" id="easp">${["16:9", "9:16", "1:1"].map((a) => `<button data-a="${a}">${a}</button>`).join("")}</div>
      <div class="seg" id="efit"><button data-f="fit" title="Show the whole picture with black bars">Fit</button><button data-f="fill" title="Crop to fill the frame">Fill</button></div>
      <button class="btn small" id="eundo" title="Undo (Ctrl+Z)">↶</button><button class="btn small" id="eredo" title="Redo (Ctrl+Shift+Z)">↷</button>
      <div class="right row" id="eexp"></div></div>
    <div class="edmain">
      <div class="panel edlib"><div class="tabs" id="eltabs"><button data-t="videos">Videos</button><button data-t="music">Music</button><button data-t="text">Text</button></div><div id="elib"></div></div>
      <div class="edview"><div class="estage" id="estage"><video id="evid" playsinline preload="auto"></video><div id="etxt"></div><div class="eempty hidden" id="eempty">Add a video from the left to start</div></div>
        <div class="row ectl"><button class="btn small" id="eplay">▶</button><span class="small muted" id="etime">0:00.0 / 0:00.0</span></div></div>
      <div class="panel edprops" id="eprops"></div>
    </div>
    <div class="panel etlwrap"><div class="row mb wrap"><button class="btn small" id="esplit" title="Split at the playhead (S)">✂ Split</button>
      <button class="btn small" id="edel" title="Delete the selected item (Delete)">🗑 Delete</button>
      <button class="btn small" id="eaddt" title="Add a title at the playhead">T+ Text</button>
      <span class="small muted">Drag pieces to reorder, drag their edges to trim. Space plays, S splits.</span>
      <label class="right row small muted">Zoom <input type="range" id="ezoom" min="0" max="100" value="0" style="width:140px"></label></div>
      <div class="etl" id="etl"></div></div></div>`;
  const vid = $("#evid"), stage = $("#estage"), tlEl = $("#etl");

  // ---------------------------------------------------------------- model helpers
  const tl = () => S.tl;
  const items = () => { let o = 0; return tl().video.map((v) => { const it = { v, o0: o, o1: o + (v.e - v.s) }; o = it.o1; return it; }); };
  const total = () => tl().video.reduce((a, v) => a + v.e - v.s, 0);
  const media = (v) => { const src = S.sources[v.project_id]; if (!src) return null; return src.media.find((m) => v.s >= m.a - 0.05 && v.s <= m.b + 0.05) || src.media[0]; };
  const bounds = (v) => { const m = media(v); return m ? [m.a, m.b] : [v.s, v.e]; };
  const find = (kind, id) => (tl()[kind] || []).find((x) => x.id === id);
  let saveT = null;
  const commit = (fn, label) => {  // every change goes through here: undo history + save
    S.hist.push(JSON.stringify(tl())); if (S.hist.length > 100) S.hist.shift(); S.fut = [];
    fn(); S.ver++; drawAll(); save();
  };
  const save = () => {
    clearTimeout(saveT);
    saveT = setTimeout(async () => {
      const v = S.ver;
      try {
        const r = await api("/api/edits/" + id, { method: "PATCH", json: { timeline: tl() } });
        S.sources = Object.assign(S.sources, r.sources);
        if (v === S.ver && !S.drag) { S.tl = r.timeline; drawAll(); }  // server may clamp things; take its copy if idle
        E.render_status = r.render_status; drawExport();
      } catch (e) { toast("Couldn't save: " + e.message, true); }
    }, 400);
  };
  const undo = () => { if (!S.hist.length) return; S.fut.push(JSON.stringify(tl())); S.tl = JSON.parse(S.hist.pop()); S.ver++; drawAll(); save(); };
  const redo = () => { if (!S.fut.length) return; S.hist.push(JSON.stringify(tl())); S.tl = JSON.parse(S.fut.pop()); S.ver++; drawAll(); save(); };

  // ---------------------------------------------------------------- preview
  const stageSize = () => {
    const [aw, ah] = tl().aspect.split(":").map(Number);
    const box = $(".edview").clientWidth || 520, maxH = Math.max(260, Math.min(520, window.innerHeight - 380));
    let w = Math.min(box, 760), h = w * ah / aw;
    if (h > maxH) { h = maxH; w = h * aw / ah; }
    return [Math.round(w), Math.round(h)];
  };
  const layoutStage = () => {
    const [w, h] = stageSize();
    Object.assign(stage.style, { width: w + "px", height: h + "px" });
    vid.style.objectFit = tl().fit === "fill" ? "cover" : "contain";
    S.H = h;
  };
  const loadSrc = (url) => new Promise((res) => {
    if (vid.dataset.url === url) return res();
    S.loading = true; vid.dataset.url = url; vid.src = url;
    const ok = () => { vid.removeEventListener("loadedmetadata", ok); S.loading = false; res(); };
    vid.addEventListener("loadedmetadata", ok);
  });
  const seek = async (t, keepPlaying) => {
    const its = items();
    S.t = Math.max(0, Math.min(t, Math.max(0, total() - 0.02)));
    const k = its.findIndex((it) => S.t >= it.o0 && S.t < it.o1);
    S.cur = k < 0 ? its.length - 1 : k;
    const it = its[S.cur];
    if (!it) { drawTime(); return; }
    const m = media(it.v); if (!m) return;
    await loadSrc(m.url);
    vid.currentTime = Math.max(0, it.v.s - m.a + (S.t - it.o0));
    vid.volume = Math.min(1, it.v.volume ?? 1);
    if (keepPlaying && S.playing) vid.play().catch(() => {});
    drawTime(); syncMusic(true);
  };
  const play = async () => {
    if (!tl().video.length) return;
    if (S.t >= total() - 0.05) await seek(0);
    else await seek(S.t);
    S.playing = true; $("#eplay").textContent = "❚❚";
    vid.play().catch(() => {}); requestAnimationFrame(loop);
  };
  window.edStop = () => { S.playing = false; vid.pause(); Object.values(S.audio).forEach((a) => a.pause()); };
  const pause = () => { S.playing = false; vid.pause(); $("#eplay").textContent = "▶"; Object.values(S.audio).forEach((a) => a.pause()); };
  const loop = () => {
    if (!S.playing || !document.body.contains(stage)) return pause();
    const its = items(), it = its[S.cur];
    if (it && !S.loading) {
      const m = media(it.v);
      const src = vid.currentTime + m.a;
      S.t = it.o0 + (src - it.v.s);
      if (src >= it.v.e - 0.04 || vid.ended) {
        if (S.cur + 1 < its.length) { seek(its[S.cur + 1].o0, true); }
        else { S.t = total(); pause(); }
      }
    }
    drawTime(); syncMusic(false);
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
      a.volume = Math.min(1, m.volume ?? 0.5);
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
    drawText();
  };
  const drawText = () => {
    const H = S.H || 300;
    $("#etxt").innerHTML = tl().text.filter((t) => S.t >= t.t0 && S.t < t.t1).map((t) => `<div class="etitem${S.sel && S.sel.id === t.id ? " on" : ""}" data-id="${t.id}"
      style="left:${t.x}%;top:${t.y}%;transform:translate(-${t.x}%,-${t.y}%);font-size:${(H * t.size / 100).toFixed(1)}px;color:${t.color};${t.bg ? `background:${t.bg}d9;padding:.12em .35em;` : "text-shadow:0 2px 4px rgba(0,0,0,.6);"}">${esc(t.text).replace(/\n/g, "<br>")}</div>`).join("");
    $$("#etxt .etitem").forEach((el) => el.onpointerdown = (ev) => dragText(ev, el.dataset.id));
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
  const fitZoom = () => { const w = (tlEl.clientWidth || 900) - 20; const z = +$("#ezoom").value; S.pps = Math.max(2, w / Math.max(10, total() + 2)) * Math.pow(20, z / 100); };
  const drawTimeline = () => {
    fitZoom();
    const T = total(), W = Math.max(tlEl.clientWidth - 4, (T + 5) * S.pps);
    const step = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800].find((s) => s * S.pps >= 70) || 3600;
    let ticks = ""; for (let x = 0; x <= T + 5; x += step) ticks += `<span style="left:${x * S.pps}px">${fmtDur(x)}</span>`;
    const blk = (kind, it, o0, o1, label, extra = "") => `<div class="eblk ${kind}${S.sel && S.sel.id === it.id ? " on" : ""}" data-k="${kind}" data-id="${it.id}" style="left:${o0 * S.pps}px;width:${Math.max(4, (o1 - o0) * S.pps)}px">
      <i class="hl"></i><span>${label}</span>${extra}<i class="hr"></i></div>`;
    tlEl.innerHTML = `<div class="etlin" style="width:${W}px"><div class="eruler" id="eruler">${ticks}</div>
      <div class="etrack" data-track="video"><em>Video</em>${items().map((it) => blk("video", it.v, it.o0, it.o1, esc((S.sources[it.v.project_id] || {}).title || "Video") + ` · ${fmtDur(it.v.e - it.v.s)}`)).join("")}</div>
      <div class="etrack thin" data-track="text"><em>Text</em>${tl().text.map((t) => blk("text", t, t.t0, t.t1, esc(t.text.split("\n")[0]))).join("")}</div>
      <div class="etrack thin" data-track="audio"><em>Music</em>${tl().audio.map((m) => blk("audio", m, m.t0, m.t0 + m.e - m.s, "♪ " + esc(m.name || "Music"))).join("")}</div>
      <div class="eph" id="eph" style="left:${S.t * S.pps}px"></div></div>`;
    $$(".eblk", tlEl).forEach((el) => el.onpointerdown = (ev) => dragBlock(ev, el));
    const scrub = (ev) => {
      const r = $(".etlin", tlEl).getBoundingClientRect();
      const go = (e) => seek((e.clientX - r.left) / S.pps);
      go(ev); const mv = (e) => go(e); const up = () => { removeEventListener("pointermove", mv); removeEventListener("pointerup", up); };
      addEventListener("pointermove", mv); addEventListener("pointerup", up);
    };
    $("#eruler").onpointerdown = scrub;
    $$(".etrack", tlEl).forEach((tr) => tr.onpointerdown = (ev) => { if (ev.target === tr || ev.target.tagName === "EM") { select(null); scrub(ev); } });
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
    const it = find(kind, iid), orig = Object.assign({}, it);
    let moved = false, ghost = null, order = null;
    S.drag = true;
    const mv = (e) => {
      const dt = (e.clientX - x0) / S.pps;
      if (Math.abs(e.clientX - x0) > 3) moved = true;
      if (!moved) return;
      if (kind === "video") {
        const [a, b] = bounds(it);
        if (mode === "l") it.s = Math.max(a, Math.min(orig.e - ED_MIN, orig.s + dt));
        else if (mode === "r") it.e = Math.min(b, Math.max(orig.s + ED_MIN, orig.e + dt));
        else {  // reorder: show where it will land
          const its = items(), xs = (e.clientX - $(".etlin", tlEl).getBoundingClientRect().left) / S.pps;
          order = its.filter((x) => x.v.id !== iid).findIndex((x) => xs < (x.o0 + x.o1) / 2);
          if (!ghost) { ghost = document.createElement("div"); ghost.className = "eins"; $(".etrack[data-track=video]", tlEl).appendChild(ghost); }
          const rest = its.filter((x) => x.v.id !== iid);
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
      if (moved && JSON.stringify(tl()) !== before) { S.hist.push(before); S.fut = []; S.ver++; save(); }
      drawAll();
    };
    addEventListener("pointermove", mv); addEventListener("pointerup", up);
  };

  // ---------------------------------------------------------------- editing actions
  const select = (kind, iid) => { S.sel = kind ? { kind, id: iid } : null; $$(".eblk", tlEl).forEach((b) => b.classList.toggle("on", b.dataset.id === iid)); drawProps(); drawText(); };
  const split = () => {
    const t = S.t;
    if (S.sel && S.sel.kind !== "video") {
      const it = find(S.sel.kind, S.sel.id); if (!it) return;
      if (S.sel.kind === "text" && t > it.t0 + ED_MIN && t < it.t1 - ED_MIN) return commit(() => { const b = Object.assign({}, it, { id: edId(), t0: t }); it.t1 = t; tl().text.push(b); });
      if (S.sel.kind === "audio" && t > it.t0 + ED_MIN && t < it.t0 + it.e - it.s - ED_MIN) return commit(() => { const cut = it.s + (t - it.t0); const b = Object.assign({}, it, { id: edId(), s: cut, t0: t }); it.e = cut; tl().audio.push(b); });
      return toast("Move the playhead inside the selected item to split it.", true);
    }
    const its = items(), k = its.findIndex((it) => t > it.o0 + ED_MIN && t < it.o1 - ED_MIN);
    if (k < 0) return toast("Move the playhead inside a video piece to split it.", true);
    commit(() => { const v = its[k].v, cut = v.s + (t - its[k].o0); const b = Object.assign({}, v, { id: edId(), s: cut }); v.e = cut; tl().video.splice(k + 1, 0, b); });
  };
  const del = () => {
    if (!S.sel) return toast("Select something on the timeline first.", true);
    const { kind, id: iid } = S.sel;
    commit(() => { tl()[kind] = tl()[kind].filter((x) => x.id !== iid); S.sel = null; });
    if (kind === "video") seek(Math.min(S.t, total()));
  };
  const addText = () => {
    if (!total()) return toast("Add a video first.", true);
    const t0 = Math.min(S.t, Math.max(0, total() - 1)), it = { id: edId(), t0, t1: Math.min(total(), t0 + 3), text: "Your text", size: 7, color: "#ffffff", bg: "", x: 50, y: 15 };
    commit(() => tl().text.push(it)); select("text", it.id);
  };
  const addVideo = (pid, s, e) => {
    const src = S.sources[pid] || (S.lib && S.lib.videos.find((v) => v.id === pid)); if (!src) return;
    S.sources[pid] = src;
    const pieces = s === undefined ? src.media.map((m) => [m.a, m.b]) : [[s, e]];
    const was = total();
    commit(() => pieces.forEach(([a, b]) => tl().video.push({ id: edId(), project_id: pid, s: a, e: b, volume: 1 })));
    toast(`Added at ${fmtT(was)}`);
    if (!was) seek(0);
  };
  const addMusic = (m) => {
    if (!total()) return toast("Add a video first.", true);
    const t0 = S.t >= total() - 0.5 ? 0 : S.t;
    const it = { id: edId(), asset_id: m.id, name: m.name, t0, s: 0, e: Math.min(m.duration, Math.max(ED_MIN, total() - t0)), volume: 0.5 };
    commit(() => tl().audio.push(it)); select("audio", it.id);
  };

  // ---------------------------------------------------------------- side panels
  const drawLib = async () => {
    $$("#eltabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === S.tab));
    const el = $("#elib");
    if (S.tab === "text") {
      el.innerHTML = `<div class="small muted mb">Titles show over the video. Drag them on the picture to place them, and drag their ends on the timeline to set when they show.</div>
        <button class="btn primary" id="lt">T+ Add text at the playhead</button>
        ${[["Big title", { size: 10, bg: "", y: 12 }], ["Caption bar", { size: 6, bg: "#000000", y: 85 }], ["Highlight", { size: 7, bg: "#7c3aed", y: 15 }]].map(([n, p], k) => `<button class="btn small mt" data-pre="${k}" style="display:block">${n}</button>`).join("")}`;
      $("#lt").onclick = addText;
      const pres = [{ size: 10, bg: "", y: 12 }, { size: 6, bg: "#000000", y: 85 }, { size: 7, bg: "#7c3aed", y: 15 }];
      $$("[data-pre]", el).forEach((b) => b.onclick = () => { addText(); const t = S.sel && find("text", S.sel.id); if (t) commit(() => Object.assign(t, pres[+b.dataset.pre])); });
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
        <div class="small muted mb">Use music you have the rights to. Added music starts at the playhead.</div>
        ${S.lib.music.map((m) => `<div class="row small eclip"><span class="grow">♪ ${esc(m.name)}<span class="muted"> · ${fmtDur(m.duration)}</span></span>
          <button class="btn small ghost" data-addm="${m.id}">+</button><button class="btn small ghost" data-rmm="${m.id}" title="Remove from your music">🗑</button></div>`).join("") || '<div class="small muted">No music uploaded yet.</div>'}`;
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
  const drawProps = () => {
    const el = $("#eprops"), it = S.sel && find(S.sel.kind, S.sel.id);
    if (!it) {
      el.innerHTML = `<h3>Edit</h3><div class="small muted">Click a piece on the timeline to change it.</div>
        <div class="small mt"><b>Shortcuts</b><br>Space: play / pause<br>S: split at the playhead<br>Delete: remove the selected piece<br>Ctrl+Z / Ctrl+Shift+Z: undo / redo<br>← →: move 1 second</div>`;
      return;
    }
    const field = (label, inner) => `<div class="field"><span>${label}</span>${inner}</div>`;
    const set = (fn) => commit(fn);
    if (S.sel.kind === "video") {
      const src = S.sources[it.project_id] || {}, [a, b] = bounds(it);
      el.innerHTML = `<h3>Video piece</h3><div class="small muted mb">${esc(src.title || "")}<br>From ${fmtDur(it.s)} to ${fmtDur(it.e)} of the source (${fmtT(it.e - it.s)})</div>
        ${field("Start in source (seconds)", `<input type="number" id="ps" step="0.1" min="${a}" max="${b}" value="${it.s.toFixed(1)}">`)}
        ${field("End in source (seconds)", `<input type="number" id="pe" step="0.1" min="${a}" max="${b}" value="${it.e.toFixed(1)}">`)}
        ${field(`Volume <b id="pvl">${Math.round((it.volume ?? 1) * 100)}%</b>`, `<input type="range" id="pv" min="0" max="200" value="${Math.round((it.volume ?? 1) * 100)}">`)}
        <button class="btn small" id="pmute">${it.volume === 0 ? "Unmute" : "Mute"}</button>`;
      $("#ps").onchange = (e) => set(() => { it.s = Math.max(a, Math.min(it.e - ED_MIN, +e.target.value)); });
      $("#pe").onchange = (e) => set(() => { it.e = Math.min(b, Math.max(it.s + ED_MIN, +e.target.value)); });
      $("#pv").oninput = (e) => { $("#pvl").textContent = e.target.value + "%"; };
      $("#pv").onchange = (e) => set(() => { it.volume = +e.target.value / 100; });
      $("#pmute").onclick = () => set(() => { it.volume = it.volume === 0 ? 1 : 0; });
    } else if (S.sel.kind === "text") {
      el.innerHTML = `<h3>Text</h3>${field("Text", `<textarea id="ptx" rows="3">${esc(it.text)}</textarea>`)}
        ${field(`Size <b>${it.size.toFixed(0)}</b>`, `<input type="range" id="psz" min="2" max="30" value="${it.size}">`)}
        <div class="row">${field("Color", `<input type="color" id="pco" value="${it.color}">`)}${field("Background", `<div class="row"><input type="checkbox" id="pbgo" ${it.bg ? "checked" : ""}><input type="color" id="pbg" value="${it.bg || "#000000"}"></div>`)}</div>
        ${field("Show from / to (seconds)", `<div class="row"><input type="number" id="pt0" step="0.1" value="${it.t0.toFixed(1)}" style="width:80px"><input type="number" id="pt1" step="0.1" value="${it.t1.toFixed(1)}" style="width:80px"></div>`)}
        <div class="small muted">Drag the text on the picture to move it.</div>`;
      $("#ptx").onchange = (e) => set(() => { it.text = e.target.value || " "; });
      $("#ptx").oninput = (e) => { it.text = e.target.value; drawText(); };
      $("#psz").oninput = (e) => { it.size = +e.target.value; drawText(); };
      $("#psz").onchange = () => set(() => {});
      $("#pco").onchange = (e) => set(() => { it.color = e.target.value; });
      $("#pbgo").onchange = (e) => set(() => { it.bg = e.target.checked ? $("#pbg").value : ""; });
      $("#pbg").onchange = (e) => set(() => { if ($("#pbgo").checked) it.bg = e.target.value; });
      $("#pt0").onchange = (e) => set(() => { it.t0 = Math.max(0, Math.min(it.t1 - ED_MIN, +e.target.value)); });
      $("#pt1").onchange = (e) => set(() => { it.t1 = Math.min(total(), Math.max(it.t0 + ED_MIN, +e.target.value)); });
    } else {
      el.innerHTML = `<h3>Music</h3><div class="small muted mb">♪ ${esc(it.name || "")}<br>Plays ${fmtT(it.e - it.s)} from ${fmtT(it.t0)}</div>
        ${field(`Volume <b id="pvl">${Math.round(it.volume * 100)}%</b>`, `<input type="range" id="pv" min="0" max="200" value="${Math.round(it.volume * 100)}">`)}
        <div class="small muted">Drag its left edge to skip the start of the song, the right edge to end it sooner.</div>`;
      $("#pv").oninput = (e) => { $("#pvl").textContent = e.target.value + "%"; };
      $("#pv").onchange = (e) => set(() => { it.volume = +e.target.value / 100; });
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
    layoutStage(); drawHead(); drawTimeline(); drawTime(); drawProps();
    $("#eempty").classList.toggle("hidden", tl().video.length > 0);
    if (S.t > total()) seek(total());
  };

  // ---------------------------------------------------------------- wiring
  $("#etitle").onchange = async (e) => { await api("/api/edits/" + id, { method: "PATCH", json: { title: e.target.value } }); crumbs([["Editor", "#/editor"], [e.target.value]]); };
  $$("#easp button").forEach((b) => b.onclick = () => commit(() => { tl().aspect = b.dataset.a; }));
  $$("#efit button").forEach((b) => b.onclick = () => commit(() => { tl().fit = b.dataset.f; }));
  $$("#eltabs button").forEach((b) => b.onclick = () => { S.tab = b.dataset.t; drawLib(); });
  $("#eundo").onclick = undo; $("#eredo").onclick = redo;
  $("#eplay").onclick = () => S.playing ? pause() : play();
  stage.onclick = (e) => { if (e.target === vid || e.target === stage) S.playing ? pause() : play(); };
  $("#esplit").onclick = split; $("#edel").onclick = del; $("#eaddt").onclick = addText;
  $("#ezoom").oninput = () => drawTimeline();
  const onKey = (e) => {
    if (!document.body.contains(stage)) return removeEventListener("keydown", onKey);
    if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || document.querySelector(".modal-bg")) return;
    const k = e.key.toLowerCase();
    if (k === " ") { e.preventDefault(); S.playing ? pause() : play(); }
    else if (k === "s" && !e.ctrlKey && !e.metaKey) split();
    else if (k === "delete" || k === "backspace") del();
    else if (k === "z" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); e.shiftKey ? redo() : undo(); }
    else if (k === "y" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); redo(); }
    else if (k === "arrowleft" || k === "arrowright") { e.preventDefault(); seek(S.t + (k === "arrowleft" ? -1 : 1)); }
  };
  addEventListener("keydown", onKey);
  const onResize = () => { if (!document.body.contains(stage)) return removeEventListener("resize", onResize); layoutStage(); drawTimeline(); drawText(); };
  addEventListener("resize", onResize);
  // pause and release audio when leaving the page
  timers.push(setInterval(() => { if (!document.body.contains(stage)) { pause(); S.audio = {}; } }, 1000));

  drawAll(); drawLib(); drawExport();
  if (["queued", "rendering"].includes(E.render_status)) pollExport();
  if (tl().video.length) seek(0);
}
