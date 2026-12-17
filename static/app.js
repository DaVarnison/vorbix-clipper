/* Vorbix Clipper front end: Home -> processing -> ranked clips -> editor -> export / post. */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const view = $("#view");
let META = null, timers = [], players = [];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtDur = (s) => { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60; return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0"); };
const ago = (t) => { const d = Date.now() / 1000 - t; return d < 60 ? "just now" : d < 3600 ? Math.floor(d / 60) + "m ago" : d < 86400 ? Math.floor(d / 3600) + "h ago" : Math.floor(d / 86400) + "d ago"; };

async function api(path, opts = {}) {
  const o = Object.assign({ headers: {} }, opts);
  if (o.json !== undefined) { o.body = JSON.stringify(o.json); o.headers["Content-Type"] = "application/json"; delete o.json; }
  const r = await fetch(path, o);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.error || r.statusText); e.status = r.status; throw e; }
  return j;
}
function toast(msg, bad) {
  const t = document.createElement("div"); t.className = "toast" + (bad ? " bad" : ""); t.textContent = msg;
  document.body.appendChild(t); setTimeout(() => t.remove(), 3800);
}
function modal(html, onMount) {
  const bg = document.createElement("div"); bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal">${html}</div>`;
  bg.onclick = (e) => { if (e.target === bg) bg.remove(); };
  document.body.appendChild(bg); onMount && onMount(bg.firstElementChild, () => bg.remove());
  return bg;
}
function cleanup() {
  timers.forEach(clearInterval); timers = []; players.forEach((p) => p.destroy()); players = [];
  if (window.edStop) { window.edStop(); window.edStop = null; }  // the Editor's preview (editor.js)
}
async function refreshCredits() {
  const p = await api("/api/plan"); META && (META.plan = p);
  for (const id of ["#upgrade-btn", "#nav-plans"]) { const el = $(id); if (el) el.style.display = p.unlimited ? "none" : ""; }
  const cr = $("#credits"); if (cr) cr.style.display = p.unlimited ? "none" : "";
  if (p.unlimited) return;
  const pct = p.credits_total ? p.credits_left / p.credits_total * 100 : 0;
  $("#credits").innerHTML = `<b>${p.plan.name}</b><span class="muted">·</span> ${p.credits_left} credits <div class="bar"><i style="width:${pct}%"></i></div>`;
}
function crumbs(parts) { $("#crumbs").innerHTML = parts.length < 2 ? "" : parts.map((p) => p[1] ? `<a href="${p[1]}" class="muted">${esc(p[0])}</a>` : `<b>${esc(p[0])}</b>`).join(` <span class="muted">/</span> `); }
const scoreCls = (s) => s >= 80 ? "" : s >= 65 ? "mid" : "low";

/* ------------------------------------------------------------------ router */
async function route() {
  cleanup();
  if (!META) META = await api("/api/meta");
  refreshCredits();
  const h = location.hash.replace(/^#/, "") || "/";
  const [_, a, b] = h.split("/");
  const tab = a === "brand" ? "settings" : (a === "p" || a === "c" || !a) ? "home" : a;
  $$("#nav a").forEach((x) => x.classList.toggle("on", x.dataset.r === tab));
  window.scrollTo(0, 0);
  if (!a) return home();
  if (a === "p") return projectPage(+b);
  if (a === "c") return editor(+b);
  if (a === "brand") { location.replace("#/settings/brand" + (b ? "/" + b : "")); return; }
  if (a === "social") return socialPage();
  if (a === "editor") return b ? editorPage(+b) : editorHome();
  if (a === "plans") return plansPage();
  if (a === "settings") return b === "brand" ? brandPage(+h.split("/")[3] || null) : settingsPage();
  view.innerHTML = `<div class="page">Not found</div>`;
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------------ home */
async function home() {
  crumbs([["Clipper"]]);
  const [kits, folders] = await Promise.all([api("/api/brand-kits"), api("/api/folders")]);
  const plan = META.plan.plan;
  view.innerHTML = `<div class="page">
  <section class="hero">
    <h1>Turn one long video into a stack of viral shorts</h1>
    <div class="muted">Paste a link or drop a file. AI finds the best moments, scores them, reframes and captions them.</div>
    <div class="drop" id="drop">
      <input id="url" placeholder="Drop a video link (YouTube, Twitch, Vimeo, Google Drive, Zoom…)" autocomplete="off">
      <button class="btn" id="pick">⬆ Upload</button>
      <button class="btn primary" id="go">Get clips in 1 click</button>
      <input type="file" id="file" accept="video/*" class="hidden">
    </div>
    <div class="sources">Supported: ${META.sources.map(esc).join(" · ")}</div>
    <div id="picked" class="mt small hidden"></div>
    <div class="upbar hidden" id="upbar"><i></i></div>
    <div class="opts">
      <label>Video language<select id="lang">${META.languages.map(([c, n]) => `<option value="${c}">${n}</option>`).join("")}</select></label>
      <label>Clip length<select id="clen">${META.clip_lengths.map((k) => `<option value="${k}" ${plan.max_clip_lengths && !plan.max_clip_lengths.includes(k) && k !== "auto" ? "disabled" : ""}>${k === "auto" ? "Auto (30s–90s)" : k}</option>`).join("")}</select></label>
      <label>Brand template<select id="kit">${kits.map((k) => `<option value="${k.id}" ${k.is_default ? "selected" : ""}>${esc(k.name)}</option>`).join("")}</select></label>
      <label>Aspect ratio<select id="aspect"><option value="">From brand template</option><option>9:16</option><option>1:1</option><option>16:9</option></select></label>
      <label class="full">Include specific moments <span class="small">(optional, e.g. "the part about pricing" or "funny moments")</span><input id="prompt" placeholder="Prompt the AI to clip what you want"></label>
      <label>Genre<select id="genre"><option value="">Auto-detect</option><option>Podcast</option><option>Interview</option><option>Educational</option><option>Webinar</option><option>Vlog</option><option>Commentary</option><option>Sales &amp; marketing</option><option>Sports</option><option>Gaming</option></select></label>
      <label>Processing timeframe <span class="small" id="tfl">Whole video</span>
        <div class="row"><input id="tf0" placeholder="0:00" style="width:90px"> to <input id="tf1" placeholder="end" style="width:90px"></div></label>
      <label>Max clips<input id="maxc" type="number" min="1" max="30" placeholder="Auto"></label>
      <label>Transcript (optional)<input type="file" id="side" accept=".srt,.vtt,.txt"></label>
      <label>Chat replay (optional) <span class="small">(TwitchDownloader JSON or a text log: finds the moments chat reacted to)</span><input type="file" id="chatf" accept=".json,.txt,.log,.csv"></label>
      <div class="full toggles">
        <label><input type="checkbox" id="broll" ${plan.broll ? "" : "disabled"}> AI B-roll ${plan.broll ? "" : '<span class="badge-pro">PRO</span>'}</label>
        <label><input type="checkbox" id="fill"> Remove filler words</label>
        <label><input type="checkbox" id="sil"> Remove silences</label>
        <label class="muted small">Folder <select id="folder"><option value="">None</option>${folders.map((f) => `<option value="${f.id}">${esc(f.name)}</option>`).join("")}</select></label>
      </div>
    </div>
    <div class="small muted mt">Speech recognition: ${esc(META.asr_backends.join(", "))} · Clip AI: ${esc(META.ai_engine)}${META.plan.unlimited ? "" : " · 1 credit = 1 minute of video"}</div>
  </section>
  <section class="mt" style="margin-top:30px">
    <div class="row mb"><h2 style="margin:0">All projects</h2>
      <input id="q" placeholder="Search projects and clips" style="margin-left:16px;width:260px">
      <div class="row right" id="folders"></div></div>
    <div class="grid" id="plist"></div>
  </section></div>`;
  let file = null;
  const parseT = (s) => { if (!s) return null; const p = s.split(":").map(Number); return p.reduce((a, x) => a * 60 + x, 0); };
  $("#pick").onclick = () => $("#file").click();
  $("#file").onchange = (e) => setFile(e.target.files[0]);
  const drop = $("#drop");
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("drag"); };
  drop.ondragleave = () => drop.classList.remove("drag");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("drag"); if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); };
  function setFile(f) {
    file = f; $("#url").value = "";
    const el = $("#picked"); el.classList.remove("hidden");
    el.innerHTML = `🎬 ${esc(f.name)} · ${(f.size / 1e6).toFixed(1)} MB <span id="fdur"></span> <a href="#" id="unpick">remove</a>`;
    $("#unpick").onclick = (e) => { e.preventDefault(); file = null; el.classList.add("hidden"); };
    const v = document.createElement("video"); v.preload = "metadata"; v.src = URL.createObjectURL(f);
    v.onloadedmetadata = () => { $("#fdur").textContent = `· ${fmtDur(v.duration)}` + (META.plan.unlimited ? "" : ` · about ${Math.ceil(v.duration / 60)} credits`); $("#tf1").placeholder = fmtDur(v.duration); };
  }
  $("#go").onclick = async () => {
    const url = $("#url").value.trim();
    if (!url && !file) return toast("Paste a video link or upload a file first", true);
    const opts = { clip_length: $("#clen").value, brand_kit_id: +$("#kit").value, prompt: $("#prompt").value.trim(),
      genre: $("#genre").value, broll: $("#broll").checked, remove_fillers: $("#fill").checked,
      remove_silences: $("#sil").checked, folder_id: $("#folder").value ? +$("#folder").value : null };
    if ($("#aspect").value) opts.aspect = $("#aspect").value;
    if ($("#maxc").value) opts.max_clips = +$("#maxc").value;
    const t0 = parseT($("#tf0").value), t1 = parseT($("#tf1").value);
    if (t0 !== null || t1 !== null) opts.timeframe = [t0 || 0, t1 || 1e9];
    const fd = new FormData();
    if (file) fd.append("file", file); else fd.append("url", url);
    fd.append("language", $("#lang").value); fd.append("options", JSON.stringify(opts));
    if ($("#side").files[0]) fd.append("transcript", $("#side").files[0]);
    if ($("#chatf").files[0]) fd.append("chat", $("#chatf").files[0]);
    $("#go").disabled = true;
    const bar = $("#upbar"); bar.classList.remove("hidden");
    const xhr = new XMLHttpRequest(); xhr.open("POST", "/api/projects");
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) bar.firstElementChild.style.width = (e.loaded / e.total * 100) + "%"; };
    xhr.onload = () => {
      $("#go").disabled = false;
      const j = JSON.parse(xhr.responseText || "{}");
      if (xhr.status >= 300) { bar.classList.add("hidden"); return toast(j.error || "Upload failed", true); }
      location.hash = "#/p/" + j.id;
    };
    xhr.onerror = () => { $("#go").disabled = false; toast("Upload failed", true); };
    xhr.send(fd);
  };
  $("#url").onkeydown = (e) => { if (e.key === "Enter") $("#go").click(); };
  let folder = "";
  const renderFolders = () => {
    $("#folders").innerHTML = `<span class="chip ${folder === "" ? "on" : ""}" data-f="">All</span>` +
      folders.map((f) => `<span class="chip ${folder == f.id ? "on" : ""}" data-f="${f.id}">📁 ${esc(f.name)} (${f.n})</span>`).join("") +
      `<button class="btn small ghost" id="nf">+ Folder</button>`;
    $$("#folders .chip").forEach((c) => c.onclick = () => { folder = c.dataset.f; renderFolders(); load(); });
    $("#nf").onclick = async () => { const n = prompt("Folder name"); if (n) { await api("/api/folders", { method: "POST", json: { name: n } }); home(); } };
  };
  renderFolders();
  const load = async () => {
    const list = await api(`/api/projects?q=${encodeURIComponent($("#q").value)}&folder=${folder}`);
    $("#plist").innerHTML = list.length ? list.map(projectCard).join("") : `<div class="muted">No projects yet. Paste a link above to make your first clips.</div>`;
    $$("#plist .pcard").forEach((c) => {
      c.onclick = (e) => { if (!e.target.closest(".menu")) location.hash = "#/p/" + c.dataset.id; };
      const m = $(".menu", c); if (m) m.onclick = (e) => { e.stopPropagation(); projectMenu(+c.dataset.id, folders, load); };
    });
    return list;
  };
  let tq; $("#q").oninput = () => { clearTimeout(tq); tq = setTimeout(load, 250); };
  await load();
  timers.push(setInterval(async () => { if (document.querySelector(".pcard .prog")) load(); }, 3000));
}
function projectCard(p) {
  const status = p.status === "done" ? `<span class="chip">${p.clip_count} clips${p.top_score ? " · top " + p.top_score : ""}</span>`
    : p.status === "failed" ? `<span class="chip" style="color:#fca5a5">Failed</span>`
    : `<span class="chip">⏳ ${Math.round((p.progress || 0) * 100)}%</span>`;
  return `<div class="pcard" data-id="${p.id}"><div class="th" style="background-image:url('${p.thumb || ""}')">
    <span class="st">${status}</span>${p.duration ? `<span class="dur">${fmtDur(p.duration)}</span>` : ""}</div>
    <div class="b"><div class="row"><div class="t grow">${esc(p.title || p.source_url || "Untitled")}</div><button class="btn small ghost menu">⋯</button></div>
    <div class="small muted">${ago(p.created_at)}${p.expires_at ? " · expires in " + Math.max(0, Math.ceil((p.expires_at - Date.now() / 1000) / 86400)) + "d" : ""}</div>
    ${p.status !== "done" && p.status !== "failed" ? `<div class="prog mt"><i style="width:${(p.progress || 0) * 100}%"></i></div>` : ""}</div></div>`;
}
function projectMenu(id, folders, reload) {
  modal(`<h2>Project</h2><div class="field"><span>Rename</span><input id="pn"></div>
    <div class="field"><span>Move to folder</span><select id="pf"><option value="">None</option>${folders.map((f) => `<option value="${f.id}">${esc(f.name)}</option>`).join("")}</select></div>
    <div class="row"><button class="btn danger" id="pd">Delete project</button><button class="btn primary right" id="ps">Save</button></div>`, async (m, close) => {
    const p = await api("/api/projects/" + id); $("#pn", m).value = p.title || ""; $("#pf", m).value = p.folder_id || "";
    $("#ps", m).onclick = async () => { await api("/api/projects/" + id, { method: "PATCH", json: { title: $("#pn", m).value, folder_id: $("#pf", m).value ? +$("#pf", m).value : null } }); close(); reload(); };
    $("#pd", m).onclick = async () => { if (confirm("Delete this project and all its clips? This can't be undone.")) { await api("/api/projects/" + id, { method: "DELETE" }); close(); reload(); } };
  });
}

/* ------------------------------------------------------------------ project: processing + ranked clips */
const gb = (b) => (b / 1e9).toFixed(b >= 1e10 ? 0 : 1) + " GB";
function spaceCard(p) {
  const s = p.space || {};
  if (s.state === "full") return `<div class="card mb row wrap" style="gap:12px"><div class="grow small">This video takes <b>${gb(s.size)}</b>. Once your clips are posted or scheduled, keep just the minute before and after each clip to free about <b>${gb(Math.max(0, s.size - s.after))}</b>.</div><button class="btn" id="freesp">Free up space</button></div>`;
  if (s.state === "working") return `<div class="card mb small">Freeing up space… this takes a few minutes for a long video.</div>`;
  if (s.state === "saved") return `<div class="card mb small muted">Space freed${s.saved ? `: saved ${gb(s.saved)}` : ""}. Only the minute around each clip is kept.</div>`;
  return "";
}
async function projectPage(id) {
  let p = await api("/api/projects/" + id);
  crumbs([["Clipper", "#/"], [p.title || "Project"]]);
  if (p.status !== "done") return processing(p);
  let sort = "score";
  const draw = () => {
    const clips = [...p.clips].sort((a, b) => sort === "score" ? b.score - a.score : a.start - b.start);
    view.innerHTML = `<div class="page"><div class="row mb wrap">
      <div><h1 style="margin:0">${esc(p.title || "Untitled")}</h1>
      <div class="muted small">${p.clips.length} clips · ${fmtDur(p.duration)} source · ${esc(p.language || "")} · transcribed with ${esc(p.asr_engine)} · clipped by ${esc(p.ai_engine)}${META.plan.unlimited ? "" : ` · ${p.credits_used} credits`}</div></div>
      <div class="right row"><span class="muted small">Sort by</span><div class="seg"><button data-s="score" class="${sort === "score" ? "on" : ""}">Virality Score</button><button data-s="time" class="${sort === "time" ? "on" : ""}">Timeline</button></div>
      <button class="btn" id="edfull" title="Open the whole video in the Editor">🎬 Edit full video</button>
      <button class="btn" id="expall">⬇ Export all</button><button class="btn danger" id="pdel">Delete</button></div></div>
      ${spaceCard(p)}
      ${p.options && p.options.notice ? `<div class="card mb small">${esc(p.options.notice)}</div>` : ""}
      ${META.plan.plan.virality_score ? "" : `<div class="card mb small">Virality Score breakdowns are on Starter and above. Clips are still ranked by it. <a href="#/plans">See plans</a></div>`}
      <div class="cgrid">${clips.map((c, k) => clipCard(c, sort === "score" ? k + 1 : null)).join("")}</div></div>`;
    $$(".seg button").forEach((b) => b.onclick = () => { sort = b.dataset.s; cleanup(); draw(); });
    $("#expall").onclick = async () => { for (const c of p.clips) await api(`/api/clips/${c.id}/render`, { method: "POST", json: { quality: "1080p" } }); toast("Rendering all clips. Download buttons appear on each clip when ready."); };
    $$(".ccard").forEach((card) => wireClipCard(card, p.clips.find((c) => c.id == card.dataset.id)));
    $("#edfull").onclick = async () => { try { const r = await api("/api/edits", { method: "POST", json: { project_id: id } }); location.hash = "#/editor/" + r.id; } catch (e) { toast(e.message, true); } };
    $("#pdel").onclick = async () => {
      if (!confirm(`Delete "${p.title || "this video"}", its ${p.clips.length} clips and all its files? Scheduled posts for these clips are cancelled. This can't be undone.`)) return;
      await api("/api/projects/" + id, { method: "DELETE" }); toast("Deleted"); location.hash = "#/";
    };
    const fs = $("#freesp");
    if (fs) fs.onclick = async () => {
      if (!confirm("Keep only the minute before and after each clip and remove the rest of this video? You won't be able to extend clips past that minute or use the rest in the Editor. This can't be undone.")) return;
      p.space = await api(`/api/projects/${id}/free-space`, { method: "POST" }); cleanup(); draw();
      timers.push(setInterval(async () => { const n = await api("/api/projects/" + id); if (n.space.state !== "working") { p = n; cleanup(); draw(); toast("Space freed"); } }, 4000));
    };
  };
  draw();
  timers.push(setInterval(async () => {
    if (!$$(".ccard[data-rendering]").length) return;
    p = await api("/api/projects/" + id);
    $$(".ccard[data-rendering]").forEach((card) => {
      const c = p.clips.find((x) => x.id == card.dataset.id); updateExport(card, c);
    });
  }, 2000));
}
function clipCard(c, rank) {
  const showBd = META.plan.plan.virality_score;
  return `<div class="ccard" data-id="${c.id}">
    <div class="head"><div class="score ${scoreCls(c.score)}"><b>${c.score}</b><span>/100</span></div>
      <div class="grow"><div class="rank">${rank ? "#" + rank + " · " : ""}${fmtDur(c.duration)}</div><b>${esc(c.title)}</b></div></div>
    ${showBd ? `<div class="grades">${["hook", "flow", "value", "trend"].map((k) => `<span class="grade ${c.grades[k]}" title="${k}: ${c.breakdown[k]}">${k[0].toUpperCase() + k.slice(1)}<b>${c.grades[k]}</b></span>`).join("")}</div>
    <div class="small muted">${esc(c.reason)}</div>` : ""}
    <div class="pv" style="display:flex;justify-content:center"></div>
    <div class="row wrap">
      <a class="btn small primary" href="#/c/${c.id}">✏️ Edit</a>
      <button class="btn small ged" title="Open this clip in the full video Editor">🎬 Editor</button>
      <span class="exp"></span>
      <button class="btn small post">📤 Post</button>
      <span class="right row"><button class="btn small ghost fb" data-v="1" style="${c.feedback === 1 ? "color:#22c55e" : ""}">👍</button><button class="btn small ghost fb" data-v="-1" style="${c.feedback === -1 ? "color:#ef4444" : ""}">👎</button></span>
    </div></div>`;
}
function wireClipCard(card, c) {
  const ge = $(".ged", card);
  if (ge) ge.onclick = async () => { try { const r = await api("/api/edits", { method: "POST", json: { clip_id: c.id } }); location.hash = "#/editor/" + r.id; } catch (e) { toast(e.message, true); } };
  const pv = $(".pv", card);
  const pl = new ClipPlayer(pv, { width: 270, styles: META.caption_styles, emojiMap: META.emoji_map, maxHeight: 480 });
  players.push(pl);
  pl.loadingEl.textContent = "▶ Preview";
  let loaded = false;
  const load = async () => { if (loaded) return; loaded = true; pl.loadingEl.textContent = "Loading…"; pl.setData(await api("/api/clips/" + c.id)); };
  pl.big.onclick = async () => { await load(); pl.toggle(); };
  pl.loadingEl.onclick = pl.big.onclick;
  pl.loadingEl.style.cursor = "pointer";
  const io = new IntersectionObserver((es) => { if (es[0].isIntersecting) { load(); io.disconnect(); } }, { rootMargin: "200px" });
  io.observe(pv);
  updateExport(card, c);
  $(".post", card).onclick = () => postModal(c);
  $$(".fb", card).forEach((b) => b.onclick = async () => { await api("/api/clips/" + c.id, { method: "PATCH", json: { feedback: c.feedback == b.dataset.v ? 0 : +b.dataset.v } }); c.feedback = c.feedback == b.dataset.v ? 0 : +b.dataset.v; $$(".fb", card).forEach((x) => x.style.color = c.feedback == x.dataset.v ? (x.dataset.v === "1" ? "#22c55e" : "#ef4444") : ""); });
}
function updateExport(card, c) {
  const el = $(".exp", card);
  const rendering = ["queued", "rendering"].includes(c.render_status);
  if (rendering) { card.dataset.rendering = 1; el.innerHTML = `<span class="chip">⏳ Rendering ${Math.round((c.render_progress || 0) * 100)}%</span>`; return; }
  delete card.dataset.rendering;
  if (c.has_render) { el.innerHTML = `<a class="btn small" href="/api/clips/${c.id}/download?dl=1">⬇ Download HD</a>`; return; }
  el.innerHTML = `<button class="btn small">⬇ ${c.render_status === "stale" ? "Re-export" : c.render_status === "failed" ? "Retry export" : "Export"}</button>`;
  if (c.render_status === "failed") el.title = c.render_error || "";
  el.firstElementChild.onclick = async () => { await api(`/api/clips/${c.id}/render`, { method: "POST", json: { quality: "1080p" } }); c.render_status = "queued"; updateExport(card, c); };
}
function processing(p) {
  const draw = (p) => {
    const idx = p.stages.findIndex((s) => s[0] === p.stage);
    view.innerHTML = `<div class="page"><div class="proc">
      <div class="card">${p.thumb ? `<img src="${p.thumb}" style="width:100%;border-radius:10px">` : `<div style="aspect-ratio:16/9;background:#000;border-radius:10px;display:grid;place-items:center" class="muted">${esc(p.source_url || "Uploading…")}</div>`}
      <h2 class="mt">${esc(p.title || p.source_url || "Your video")}</h2>
      <div class="muted small">${p.duration ? fmtDur(p.duration) + " · " : ""}${esc(p.language)}</div></div>
      <div class="card">${p.status === "failed" ? `<h2>Processing failed</h2><div class="muted" style="white-space:pre-wrap">${esc(p.error)}</div>
        <div class="row mt"><button class="btn primary" id="retry">Try again</button><a class="btn" href="#/">Back home</a></div>` :
        `<h2>Making your clips</h2><div class="prog mb"><i style="width:${(p.progress || 0) * 100}%"></i></div>
        <ul class="stages">${p.stages.map((s, k) => `<li class="${p.status === "queued" ? "" : k < idx ? "done" : k === idx ? "cur" : ""}"><span class="dot">${k < idx ? "✓" : ""}</span>${esc(s[1])}</li>`).join("")}</ul>
        <div class="muted small mt">${p.status === "queued" ? "Waiting in the processing queue…" : "You can leave this page. Your project keeps processing and appears on Home."}</div>`}</div></div></div>`;
    const r = $("#retry"); if (r) r.onclick = async () => { await api(`/api/projects/${p.id}/retry`, { method: "POST" }); route(); };
  };
  draw(p);
  timers.push(setInterval(async () => {
    const q = await api("/api/projects/" + p.id);
    if (q.status === "done") { route(); refreshCredits(); } else draw(q);
  }, 1500));
}

/* ------------------------------------------------------------------ post / schedule */
async function postModal(c) {
  const accts = await api("/api/social/accounts");
  const cap = `${c.description || ""}\n\n${(c.hashtags || []).join(" ")}`.trim();
  const local = new Date(Date.now() + 3600e3 - new Date().getTimezoneOffset() * 60e3).toISOString().slice(0, 16);
  modal(`<h2>Post or schedule</h2>
    ${META.plan.plan.scheduler ? "" : `<div class="card mb small">Posting starts on the Starter plan. <a href="#/plans">Upgrade</a></div>`}
    ${accts.length ? `<div class="field"><span>Accounts</span>${accts.map((a) => `<label class="row"><input type="checkbox" value="${a.id}" checked> ${esc(META.platforms[a.platform])} · ${esc(a.display_name)}</label>`).join("")}</div>`
      : `<div class="card mb">No social accounts connected yet. <a href="#/social">Connect one</a>.</div>`}
    <div class="field"><span>Title <span class="small muted">(YouTube and LinkedIn)</span></span><input id="ptl" maxlength="100" value="${esc(c.title || "")}"></div>
    <div class="field"><span>Description / caption</span><textarea id="pc" rows="5">${esc(cap)}</textarea></div>
    <div class="field"><span>When</span><div class="row"><label class="row"><input type="radio" name="w" value="now" checked> Post now</label>
      <label class="row"><input type="radio" name="w" value="later"> Schedule</label><input type="datetime-local" id="pt" value="${local}"></div></div>
    <div class="row"><button class="btn" id="cx">Cancel</button><button class="btn primary right" id="pp" ${accts.length ? "" : "disabled"}>Schedule post</button></div>`, (m, close) => {
    $("#cx", m).onclick = close;
    $("#pp", m).onclick = async () => {
      const ids = $$("input[type=checkbox]:checked", m).map((x) => +x.value);
      const later = $("input[name=w]:checked", m).value === "later";
      const when = later ? new Date($("#pt", m).value).getTime() / 1000 : Date.now() / 1000;
      try { await api("/api/posts", { method: "POST", json: { clip_id: c.id, account_ids: ids, title: $("#ptl", m).value, caption: $("#pc", m).value, scheduled_at: when } }); close(); toast(later ? "Scheduled" : "Posting now. Track it in Social scheduler."); }
      catch (e) { toast(e.message, true); }
    };
  });
}

/* ------------------------------------------------------------------ editor */
async function editor(id) {
  let d = await api("/api/clips/" + id);
  crumbs([["Clipper", "#/"], [d.project.title || "Project", "#/p/" + d.project.id], ["Edit clip"]]);
  const kits = await api("/api/brand-kits");
  let tab = "captions", sel = null, saveT = null;
  view.innerHTML = `<div class="editor">
    <div class="panel"><div class="row mb wrap"><h3 style="margin:0">Transcript</h3>
      <div class="right row wrap"><button class="btn small" id="del" title="Delete selected words (Backspace)">✂ Delete</button>
      <button class="btn small" id="res">↺ Restore</button><button class="btn small" id="ed">✎ Fix word</button></div></div>
      <div class="row wrap mb small"><label class="row"><input type="checkbox" id="rf"> Remove filler words <span class="muted" id="fcount"></span></label>
      <label class="row"><input type="checkbox" id="rs"> Remove silences</label></div>
      <div class="row mb small wrap"><button class="btn small ghost" id="xs">◀ Extend start</button><button class="btn small ghost" id="ts">Trim start ▶</button>
      <button class="btn small ghost right" id="te">◀ Trim end</button><button class="btn small ghost" id="xe">Extend end ▶</button></div>
      <div class="transcript" id="tr"></div>
      <div class="small muted mt">Click a word to jump to it. Click then shift-click to select a range, then delete it to cut it from the video.</div></div>
    <div class="center-col"><div id="pl"></div>
      <input class="titlebox" id="title"><div class="row wrap" style="justify-content:center">
      <div class="seg" id="asp">${["9:16", "1:1", "16:9"].map((a) => `<button data-v="${a}">${a}</button>`).join("")}</div>
      <div class="seg" id="lay">${[["auto", "Auto"], ["fill", "Fill"], ["fit", "Fit"], ["split", "Split"]].map(([k, l]) => `<button data-v="${k}">${l}</button>`).join("")}<button id="laycus" title="Your own framing (Framing tab)">Custom</button></div></div>
      <div class="row small"><div class="score ${scoreCls(d.clip.score)}" style="min-width:54px;padding:3px"><b style="font-size:18px">${d.clip.score}</b></div><span class="muted">${esc(d.clip.reason)}</span></div></div>
    <div class="panel"><div class="tabs" id="tabs">${[["captions", "Captions"], ["framing", "Framing"], ["brand", "Brand"], ["broll", "B-roll"], ["text", "Text"], ["export", "Export"]].map(([k, l]) => `<button data-t="${k}">${l}</button>`).join("")}</div><div id="side"></div></div></div>`;
  const pl = new ClipPlayer($("#pl"), { width: 360, maxHeight: Math.max(380, window.innerHeight - 260), styles: META.caption_styles, emojiMap: META.emoji_map, onTime: (o, src) => markNow(src) });
  players.push(pl);
  pl.setData(d);
  const E = () => d.clip.edits;
  const save = (patch, now) => {
    Object.assign(d.clip.edits, patch.edits || {});
    clearTimeout(saveT);
    const go = async () => { d = await api("/api/clips/" + id, { method: "PATCH", json: patch }); pl.setData(d); drawTranscript(); segSync(); if (tab !== "text") drawSide(); };
    if (now) return go(); saveT = setTimeout(go, 250);
  };
  // ---- transcript
  function drawTranscript() {
    const del = new Set(E().deleted || []), fills = new Set(d.fillers), kw = new Set(E().keywords_idx || []);
    const edited = E().word_text || {};
    const removeF = E().remove_fillers;
    let html = "", prev = null;
    for (const w of d.words) {
      if (prev && w.s - prev.e > 1.0) html += `<span class="gap">⏸ ${(w.s - prev.e).toFixed(1)}s</span>`;
      const inClip = w.i >= d.i0 && w.i <= d.i1;
      const cls = ["w", !inClip && "out", inClip && (del.has(w.i) || (removeF && fills.has(w.i))) && "del", fills.has(w.i) && "fill",
        kw.has(w.i) && "kw", edited[w.i] && "edited", sel && w.i >= sel[0] && w.i <= sel[1] && "sel"].filter(Boolean).join(" ");
      html += `<span class="${cls}" data-i="${w.i}" data-s="${w.s}">${esc(edited[w.i] || w.w)}</span> `;
      prev = w;
    }
    $("#tr").innerHTML = html;
    $("#fcount").textContent = `(${d.fillers.length} found)`;
    $("#rf").checked = !!E().remove_fillers; $("#rs").checked = !!E().remove_silences;
  }
  let anchor = null;
  $("#tr").onclick = (e) => {
    const w = e.target.closest(".w"); if (!w) return;
    const i = +w.dataset.i;
    if (e.shiftKey && anchor !== null) sel = [Math.min(anchor, i), Math.max(anchor, i)];
    else { anchor = i; sel = [i, i]; if (i >= d.i0 && i <= d.i1) { const t = VX.mapTime(d.segments, +w.dataset.s); pl.seek(t); } }
    drawTranscript();
  };
  var lastNow = null;  // var: markNow can run during setData, before this line
  function markNow(src) {
    const w = d.words.find((x) => src >= x.s && src <= x.e + 0.05);
    if (w && w.i !== lastNow) { $$("#tr .now").forEach((x) => x.classList.remove("now")); const el = $(`#tr [data-i="${w.i}"]`); if (el) { el.classList.add("now"); if (!pl.video.paused) el.scrollIntoView({ block: "nearest" }); } lastNow = w.i; }
  }
  const doDelete = () => { if (!sel) return; const s = new Set(E().deleted || []); for (let i = sel[0]; i <= sel[1]; i++) s.add(i); save({ edits: { deleted: [...s] } }, true); sel = null; };
  const doRestore = () => { if (!sel) return; const s = new Set(E().deleted || []); for (let i = sel[0]; i <= sel[1]; i++) s.delete(i); save({ edits: { deleted: [...s] } }, true); sel = null; };
  $("#del").onclick = doDelete; $("#res").onclick = doRestore;
  $("#ed").onclick = () => {
    if (!sel) return toast("Click a word first", true);
    const w = d.words.find((x) => x.i === sel[0]); const cur = (E().word_text || {})[w.i] || w.w;
    const n = prompt("Correct this word (affects captions only):", cur);
    if (n !== null) { const wt = Object.assign({}, E().word_text || {}); wt[w.i] = n.trim() || w.w; save({ edits: { word_text: wt } }, true); }
  };
  document.onkeydown = (e) => {
    if (!location.hash.startsWith("#/c/") || ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
    if (e.key === "Backspace" || e.key === "Delete") { e.preventDefault(); doDelete(); }
    if (e.key === " ") { e.preventDefault(); pl.toggle(); }
  };
  $("#rf").onchange = (e) => save({ edits: { remove_fillers: e.target.checked } }, true);
  $("#rs").onchange = (e) => save({ edits: { remove_silences: e.target.checked } }, true);
  // boundaries: move by one sentence
  // Places a clip can start or end: after a full stop, or at a pause. Stream transcripts often have no
  // punctuation at all, so pauses (and failing that, a few seconds of words) keep the buttons working.
  const edgesAfter = () => { const ws = d.words, out = [];
    ws.forEach((w, k) => { const nx = ws[k + 1]; if (/[.!?]$/.test(w.w) || !nx || nx.s - w.e >= 0.5) out.push(k); }); return out; };
  const STEP_MIN = 1.0, STEP_MAX = 12, STEP_FALLBACK = 3;  // seconds
  const KEPT = "The rest of this video was removed to save space (about a minute either side of each clip is kept), so the clip can't go further.";
  const bound = (which, dir) => {
    const ws = d.words, ends = edgesAfter();
    let st = E().start ?? d.clip.start, en = E().end ?? d.clip.end;
    const k0 = ws.findIndex((w) => w.i === d.i0), k1 = ws.findIndex((w) => w.i === d.i1);
    if (k0 < 0 || k1 < 0) return;
    if (which === "start") {
      if (dir < 0) {  // extend start: back to the previous edge, 1-12 s earlier
        const e = ends.filter((k) => k < k0 - 1 && st - ws[k + 1].s >= STEP_MIN && st - ws[k + 1].s <= STEP_MAX).pop();
        let k = e !== undefined ? e + 1 : k0; if (e === undefined) while (k > 0 && st - ws[k - 1].s <= STEP_FALLBACK) k--;
        if (e === undefined && k > 0 && k === k0) k--;
        if (ws[k].s < d.range[0] - 0.05) { while (k < k0 && ws[k].s < d.range[0] - 0.05) k++; if (k === k0) return toast(KEPT, true); }
        st = ws[k].s;
      } else {  // trim start: forward to the next edge, keeping at least a couple of seconds
        const e = ends.find((k) => k >= k0 && k < k1 - 1 && ws[k + 1].s - st >= STEP_MIN && ws[k + 1].s - st <= STEP_MAX);
        let k = e !== undefined ? e + 1 : k0; if (e === undefined) while (k < k1 - 1 && ws[k + 1].s - st <= STEP_FALLBACK) k++;
        if (e === undefined && k === k0 && k < k1 - 1) k++;
        if (k >= k1 || ws[k1].e - ws[k].s < 2) return toast("The clip can't get any shorter from the start.", true);
        st = ws[k].s;
      }
    } else {
      if (dir > 0) {  // extend end: forward to the next edge, 1-12 s later
        const e = ends.find((k) => k > k1 && ws[k].e - en >= STEP_MIN && ws[k].e - en <= STEP_MAX);
        let k = e !== undefined ? e : k1; if (e === undefined) while (k < ws.length - 1 && ws[k + 1].e - en <= STEP_FALLBACK) k++;
        if (e === undefined && k === k1 && k < ws.length - 1) k++;
        if (k === k1) return toast("That's as far as the transcript goes here.", true);
        if (ws[k].e > d.range[1] + 0.05) { while (k > k1 && ws[k].e > d.range[1] + 0.05) k--; if (k === k1) return toast(KEPT, true); }
        en = ws[k].e;
      } else {  // trim end: back to the previous edge
        const e = ends.filter((k) => k < k1 && k > k0 && en - ws[k].e >= STEP_MIN && en - ws[k].e <= STEP_MAX).pop();
        let k = e !== undefined ? e : k1; if (e === undefined) while (k > k0 + 1 && en - ws[k - 1].e <= STEP_FALLBACK) k--;
        if (e === undefined && k === k1 && k > k0 + 1) k--;
        if (k <= k0 || ws[k].e - st < 2) return toast("The clip can't get any shorter from the end.", true);
        en = ws[k].e;
      }
    }
    save({ edits: { start: st, end: en } }, true);
  };
  $("#xs").onclick = () => bound("start", -1); $("#ts").onclick = () => bound("start", 1);
  $("#te").onclick = () => bound("end", -1); $("#xe").onclick = () => bound("end", 1);
  // ---- title + layout
  $("#title").value = d.clip.title;
  $("#title").oninput = (e) => { d.clip.title = e.target.value; clearTimeout(saveT); saveT = setTimeout(async () => { d = await api("/api/clips/" + id, { method: "PATCH", json: { title: d.clip.title } }); pl.setData(d); }, 500); };
  const segSync = () => {
    $$("#asp button").forEach((b) => b.classList.toggle("on", b.dataset.v === (E().aspect || d.brand.aspect)));
    $$("#lay button[data-v]").forEach((b) => b.classList.toggle("on", !d.manual_framing && b.dataset.v === (E().layout || d.brand.layout)));
    $("#laycus").classList.toggle("on", !!d.manual_framing);
  };
  $$("#asp button").forEach((b) => b.onclick = async () => { await save({ edits: { aspect: b.dataset.v } }, true); segSync(); });
  $$("#lay button[data-v]").forEach((b) => b.onclick = async () => { await save({ edits: { layout: b.dataset.v } }, true); segSync(); });
  $("#laycus").onclick = async () => {
    tab = "framing";
    if (!d.manual_framing) await startOwnFraming(); else drawSide();
    $("#side").scrollIntoView({ block: "nearest", behavior: "smooth" });
  };
  segSync();
  // ---- manual framing (Framing tab): shots {t0, t1, layout: "frame", panels: [{x, y, h}], top}
  const curShot = () => { const t = pl.vt; const k = d.shots.findIndex((s) => t >= s.t0 - 0.01 && t < s.t1); return k < 0 ? d.shots.length - 1 : k; };
  function toFrame(s) {
    // start manual framing from an Auto Reframe shot
    const mid = (r) => ({ x: (r[0] + r[2]) / 2, y: (r[1] + r[3]) / 2, h: r[3] - r[1] });
    if (s.layout === "stream" && s.cam && s.game) return { layout: "frame", panels: [mid(s.cam), mid(s.game)], top: s.top || 0.4 };
    if (s.layout === "split") {
      const h = Math.min(1, Math.max(0.4, (s.fh || 0.3) * 3.4));
      return { layout: "frame", panels: [{ x: s.x, y: (s.y ?? 0.4) + h * 0.08, h }, { x: s.x2 ?? s.x, y: (s.y2 ?? s.y ?? 0.4) + h * 0.08, h }], top: 0.5 };
    }
    return { layout: "frame", panels: [{ x: s.layout === "fill" ? s.x : 0.5, y: 0.5, h: 1 }], top: 0.5 };
  }
  const startOwnFraming = () => save({ edits: { camera: [Object.assign(toFrame(pl.shotAt(pl.vt)), { t0: E().start ?? d.clip.start, t1: E().end ?? d.clip.end })] } }, true);
  let frameT = null;
  function saveFrames(now) {
    clearTimeout(frameT);
    const go = () => save({ edits: { camera: d.shots.map((s) => ({ t0: s.t0, t1: s.t1, layout: "frame", panels: s.panels, top: s.top })) } }, true);
    if (now) go(); else frameT = setTimeout(go, 300);
  }
  // drag to move, scroll to zoom, on the preview while the Framing tab is open
  let drag = null;
  const framingOn = () => tab === "framing" && d.manual_framing;
  const hit = (e) => {
    const r = pl.canvas.getBoundingClientRect(), k = pl.canvas.width / r.width;
    const cy = (e.clientY - r.top) * k, sh = d.shots[curShot()], lay = VX.panelLayout(sh, pl.canvas.width, pl.canvas.height);
    const j = lay.length > 1 && cy >= lay[1].y ? 1 : 0;
    return { sh, j, lay: lay[j], k };
  };
  pl.canvas.addEventListener("pointerdown", (e) => {
    if (!framingOn()) return;
    const h = hit(e); drag = Object.assign(h, { x: e.clientX, y: e.clientY, moved: false });
    pl.canvas.setPointerCapture(e.pointerId); pl.canvas.style.cursor = "grabbing";
  });
  pl.canvas.addEventListener("pointermove", (e) => {
    if (!framingOn()) { pl.canvas.style.cursor = ""; return; }
    if (!drag) { pl.canvas.style.cursor = "grab"; return; }
    const v = pl.video, srcAr = v.videoWidth / v.videoHeight, p = drag.sh.panels[drag.j];
    const r = VX.frameRect(p, drag.lay.ar, srcAr), w = r[2] - r[0], h = r[3] - r[1];
    const dx = (e.clientX - drag.x) * drag.k, dy = (e.clientY - drag.y) * drag.k;
    if (Math.abs(dx) + Math.abs(dy) > 2) drag.moved = true;
    // dragging the picture right shows more of the left: the crop centre moves the other way
    p.x = Math.min(1 - w / 2, Math.max(w / 2, (r[0] + r[2]) / 2 - dx / pl.canvas.width * w));
    p.y = Math.min(1 - h / 2, Math.max(h / 2, (r[1] + r[3]) / 2 - dy / drag.lay.h * h));
    drag.x = e.clientX; drag.y = e.clientY; pl.draw();
  });
  pl.canvas.addEventListener("pointerup", () => {
    if (!drag) return;
    if (drag.moved) { pl.skipClick = true; saveFrames(); }
    drag = null; pl.canvas.style.cursor = "grab";
  });
  pl.canvas.addEventListener("wheel", (e) => {
    if (!framingOn()) return;
    e.preventDefault();
    const h = hit(e), p = h.sh.panels[h.j];
    p.h = Math.min(1, Math.max(1 / 6, p.h * (e.deltaY > 0 ? 1.08 : 1 / 1.08)));
    pl.draw(); saveFrames();
    const r = $(`.fz[data-j="${h.j}"]`); if (r) { r.value = Math.round(100 / p.h); r.previousElementSibling.querySelector("b").textContent = r.value + "%"; }
  }, { passive: false });
  // ---- side panel
  $$("#tabs button").forEach((b) => b.onclick = () => { tab = b.dataset.t; drawSide(); });
  function drawSide() {
    $$("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === tab));
    const el = $("#side");
    const cap = E().captions || {};
    const { b } = VX.mergedStyle(META.caption_styles, d.brand, cap);
    if (tab === "captions") {
      el.innerHTML = `<label class="row mb"><input type="checkbox" id="ce" ${b.captions_enabled ? "checked" : ""}> Show captions</label>
        <div class="stylegrid">${Object.entries(META.caption_styles).map(([k, s]) => `<button data-k="${k}" class="${b.caption_style === k ? "on" : ""}" style="font-family:'${s.font}';font-weight:${s.weight};text-transform:${s.upper ? "uppercase" : "none"};${s.box ? "background:#000a" : ""}">
          <span style="color:${s.color}">${s.label.split(" ")[0]}</span> <span style="color:${s.anim === "box" ? "#fff;background:" + s.highlight + ";border-radius:5px;padding:0 4px" : s.highlight}">${s.label.split(" ")[1] || "Aa"}</span></button>`).join("")}</div>
        <div class="field"><span>Font</span><select id="cf"><option value="">Style default</option>${Object.keys({ Montserrat: 1, Anton: 1, Poppins: 1, Inter: 1, "Archivo Black": 1 }).map((f) => `<option ${b.font === f ? "selected" : ""}>${f}</option>`).join("")}</select></div>
        <div class="row mb"><div class="field"><span>Text</span><input type="color" id="cc" value="${b.color || META.caption_styles[b.caption_style].color}"></div>
          <div class="field"><span>Highlight</span><input type="color" id="ch" value="${b.highlight || META.caption_styles[b.caption_style].highlight}"></div>
          <div class="field"><span>Keywords</span><input type="color" id="ck" value="${b.keyword_color}"></div></div>
        <div class="field"><span>Size <b>${Math.round(b.caption_scale * 100)}%</b></span><input type="range" id="cs" min="60" max="160" value="${b.caption_scale * 100}"></div>
        <div class="field"><span>Position <b>${b.caption_y}%</b></span><input type="range" id="cy" min="10" max="92" value="${b.caption_y}"></div>
        <label class="row mb"><input type="checkbox" id="ckw" ${b.keyword_highlight ? "checked" : ""}> Highlight keywords</label>
        <label class="row mb"><input type="checkbox" id="cem" ${b.emoji ? "checked" : ""}> Auto emoji ${META.emoji_render ? "" : '<span class="small muted">(preview only: no colour emoji font on the server)</span>'}</label>
        <button class="btn small" id="csave">Save caption style to brand template</button>`;
      const setCap = (k, v) => { const c = Object.assign({}, E().captions || {}); c[k] = v; save({ edits: { captions: c } }); };
      $$(".stylegrid button", el).forEach((x) => x.onclick = () => { const c = Object.assign({}, E().captions || {}, { caption_style: x.dataset.k, color: null, highlight: null, font: null }); save({ edits: { captions: c } }, true); });
      $("#ce").onchange = (e) => setCap("captions_enabled", e.target.checked);
      $("#cf").onchange = (e) => setCap("font", e.target.value || null);
      $("#cc").oninput = (e) => setCap("color", e.target.value);
      $("#ch").oninput = (e) => setCap("highlight", e.target.value);
      $("#ck").oninput = (e) => setCap("keyword_color", e.target.value);
      $("#cs").oninput = (e) => setCap("caption_scale", e.target.value / 100);
      $("#cy").oninput = (e) => setCap("caption_y", +e.target.value);
      $("#ckw").onchange = (e) => setCap("keyword_highlight", e.target.checked);
      $("#cem").onchange = (e) => setCap("emoji", e.target.checked);
      $("#csave").onclick = async () => { await api("/api/brand-kits/" + d.brand._id, { method: "PATCH", json: { settings: E().captions || {} } }); toast("Saved to brand template"); };
    } else if (tab === "brand") {
      const head = E().headline ?? d.brand.headline;
      el.innerHTML = `<div class="field"><span>Brand template</span><select id="bk">${kits.map((k) => `<option value="${k.id}" ${k.id === d.brand._id ? "selected" : ""}>${esc(k.name)}</option>`).join("")}</select></div>
        <div class="mb">${d.logo ? `<img src="${d.logo}" style="max-height:48px">` : '<span class="muted small">No logo in this template.</span>'} <a href="#/settings/brand/${d.brand._id}" class="small">Edit template</a></div>
        <label class="row mb"><input type="checkbox" id="hl" ${head ? "checked" : ""}> Auto headline (hook text on the first seconds)</label>
        <div class="field"><span>Headline text</span><input id="ht" value="${esc(E().headline_text || "")}" placeholder="${esc(d.clip.title)}"></div>
        <label class="row mb"><input type="checkbox" id="ea" ${E().enhance_audio !== false ? "checked" : ""}> Even out the volume (quiet videos get louder, to the level TikTok, YouTube and Instagram use)</label>
        <h3 class="mt">Camera (Auto Reframe)</h3><div class="small muted">${d.shots.map((s) => `${VX.fmt(s.t0 - (E().start ?? d.clip.start))}–${VX.fmt(s.t1 - (E().start ?? d.clip.start))} ${s.layout}`).join(" · ")}</div>`;
      $("#bk").onchange = (e) => save({ edits: { brand_kit_id: +e.target.value } }, true);
      $("#hl").onchange = (e) => save({ edits: { headline: e.target.checked } }, true);
      $("#ht").oninput = (e) => save({ edits: { headline_text: e.target.value || null } });
      $("#ea").onchange = (e) => save({ edits: { enhance_audio: e.target.checked } });
    } else if (tab === "framing") {
      const start = E().start ?? d.clip.start;
      if (!d.manual_framing) {
        el.innerHTML = `<div class="small muted mb">Auto Reframe picks the framing and can move between people. To hold one steady shot and choose what's shown yourself, switch to your own framing.</div>
          <div class="small muted mb">Right now: ${d.shots.map((s) => `${VX.fmt(s.t0 - start)}–${VX.fmt(s.t1 - start)} ${s.layout}`).join(" · ")}</div>
          <button class="btn" id="fmgo">Use my own framing</button>
          <div class="small muted mt">It starts from what's on screen at the playhead, held for the whole clip.</div>`;
        $("#fmgo").onclick = () => startOwnFraming();
        return;
      }
      const i = curShot(), sh = d.shots[i], two = sh.panels.length > 1;
      const zoom = (p) => Math.round(100 / p.h);
      el.innerHTML = `<div class="small muted mb">Drag the picture in the preview to move it. Scroll on it (or use the sliders) to zoom.${two ? " Each half moves on its own." : ""}</div>
        <div class="field"><span>Layout${d.shots.length > 1 ? ` for section ${i + 1}` : ""}</span><div class="seg"><button data-n="1" class="${two ? "" : "on"}">One picture</button><button data-n="2" class="${two ? "on" : ""}">Stacked (two)</button></div></div>
        ${sh.panels.map((p, j) => `<div class="field"><span>${two ? (j ? "Bottom" : "Top") + " zoom" : "Zoom"} <b>${zoom(p)}%</b></span><input type="range" class="fz" data-j="${j}" min="100" max="600" value="${zoom(p)}"></div>`).join("")}
        ${two ? `<div class="field"><span>Top size <b>${Math.round(sh.top * 100)}%</b></span><input type="range" id="ftop" min="25" max="75" value="${Math.round(sh.top * 100)}"></div>
          <button class="btn small mb" id="fswap">⇅ Swap top and bottom</button>` : ""}
        <h3 class="mt">Sections</h3>
        <div class="small muted mb">Cut the clip into sections to change the framing partway through.</div>
        <div class="sections">${d.shots.map((s, k) => `<button class="btn small ${k === i ? "" : "ghost"}" data-k="${k}">${k + 1}: ${VX.fmt(VX.mapTime(d.segments, s.t0))}–${VX.fmt(VX.mapTime(d.segments, s.t1))}${s.panels.length > 1 ? " ⇅" : ""}</button>`).join(" ")}</div>
        <div class="row wrap mt"><button class="btn small" id="fcut">✂ Cut at playhead</button>${d.shots.length > 1 ? `<button class="btn small ghost" id="fjoin">Remove this section's cut</button>` : ""}</div>
        <button class="btn small ghost mt" id="fauto">↺ Back to Auto Reframe</button>`;
      $$(".seg button", el).forEach((b) => b.onclick = () => {
        const n = +b.dataset.n; if (n === sh.panels.length) return;
        if (n === 2) sh.panels = [Object.assign({}, sh.panels[0]), Object.assign({}, sh.panels[0], { y: Math.min(1, sh.panels[0].y + 0.2) })];
        else sh.panels = sh.panels.slice(0, 1);
        sh.top = sh.top ?? 0.5; saveFrames(true);
      });
      $$(".fz", el).forEach((r) => {
        r.oninput = () => { sh.panels[+r.dataset.j].h = 100 / +r.value; r.previousElementSibling.querySelector("b").textContent = r.value + "%"; pl.draw(); };
        r.onchange = () => saveFrames();
      });
      if (two) {
        $("#ftop").oninput = (e) => { sh.top = e.target.value / 100; e.target.previousElementSibling.querySelector("b").textContent = e.target.value + "%"; pl.draw(); };
        $("#ftop").onchange = () => saveFrames();
        $("#fswap").onclick = () => { sh.panels.reverse(); sh.top = 1 - sh.top; saveFrames(true); };
      }
      $$(".sections button", el).forEach((b) => b.onclick = () => { pl.seek(VX.mapTime(d.segments, d.shots[+b.dataset.k].t0) + 0.05); drawSide(); });
      $("#fcut").onclick = () => {
        const t = pl.vt, k = d.shots.findIndex((s) => t > s.t0 + 0.3 && t < s.t1 - 0.3);
        if (k < 0) return toast("Move the playhead away from the start or end of a section first", true);
        const a = d.shots[k], b = JSON.parse(JSON.stringify(a));
        a.t1 = b.t0 = t; d.shots.splice(k + 1, 0, b); saveFrames(true);
      };
      $("#fjoin") && ($("#fjoin").onclick = () => {
        const k = Math.max(1, i);  // join this section into the one before it (the first joins the second)
        d.shots[k - 1].t1 = d.shots[k].t1; d.shots.splice(k, 1); saveFrames(true);
      });
      $("#fauto").onclick = () => save({ edits: { camera: null } }, true);
    } else if (tab === "broll") {
      const pro = META.plan.plan.broll;
      const spots = E().broll || [];
      el.innerHTML = `${pro ? "" : `<div class="card mb small"><span class="badge-pro">PRO</span> AI B-roll is on the Pro plan. <a href="#/plans">Upgrade</a></div>`}
        <label class="row mb"><input type="checkbox" id="be" ${E().broll_enabled ? "checked" : ""} ${pro ? "" : "disabled"}> AI B-roll on this clip</label>
        <div class="small muted mb">Source: ${META.pexels ? "Pexels stock video" : "generated keyword graphics (add PEXELS_API_KEY for stock footage)"}</div>
        <div id="spots">${spots.map((s, k) => `<div class="spot" data-k="${k}"><video muted loop playsinline></video><div class="grow">
          <input value="${esc(s.query || s.keyword)}" class="q" style="width:100%;padding:5px 8px"><div class="small muted">${VX.fmt(VX.mapTime(d.segments, s.s))} · ${(s.e - s.s).toFixed(1)}s</div></div>
          <input type="checkbox" class="on" ${s.enabled !== false ? "checked" : ""} title="Use this B-roll"><button class="btn small ghost rm">✕</button></div>`).join("") || '<div class="muted small mb">No B-roll spots.</div>'}</div>
        <button class="btn small" id="addb" ${pro ? "" : "disabled"}>+ Add B-roll at playhead</button>`;
      $("#be") && ($("#be").onchange = (e) => save({ edits: { broll_enabled: e.target.checked } }, true));
      $$(".spot", el).forEach((row) => {
        const k = +row.dataset.k, s = spots[k];
        if (pro) fetch(`/api/broll/preview?keyword=${encodeURIComponent(s.query || s.keyword)}&aspect=${E().aspect || "9:16"}`).then((r) => r.json()).then((j) => { if (j.url) { const v = $("video", row); v.src = j.url; v.play().catch(() => {}); } });
        const upd = (patch) => { const arr = spots.map((x) => Object.assign({}, x)); Object.assign(arr[k], patch); save({ edits: { broll: arr } }, true); };
        $(".q", row).onchange = (e) => upd({ query: e.target.value.trim() });
        $(".on", row).onchange = (e) => upd({ enabled: e.target.checked });
        $(".rm", row).onclick = () => save({ edits: { broll: spots.filter((_, j) => j !== k) } }, true);
      });
      $("#addb").onclick = () => {
        const src = pl.vt; const q = prompt("What should the B-roll show?", ""); if (!q) return;
        const arr = [...spots, { s: src, e: src + 2.6, keyword: q, query: q, enabled: true }].sort((a, b) => a.s - b.s);
        save({ edits: { broll: arr, broll_enabled: true } }, true);
      };
    } else if (tab === "text") {
      el.innerHTML = `<div class="field"><span>Title</span><input id="tt" value="${esc(d.clip.title)}"></div>
        <div class="field"><span>Description</span><textarea id="td" rows="4">${esc(d.clip.description)}</textarea></div>
        <div class="field"><span>Hashtags</span><input id="th" value="${esc((d.clip.hashtags || []).join(" "))}"></div>
        <button class="btn small" id="regen">✨ Regenerate with AI</button>`;
      const upd = async () => { d = await api("/api/clips/" + id, { method: "PATCH", json: { title: $("#tt").value, description: $("#td").value, hashtags: $("#th").value.split(/[\s,]+/).filter(Boolean).map((h) => h.startsWith("#") ? h : "#" + h) } }); $("#title").value = d.clip.title; pl.setData(d); };
      ["#tt", "#td", "#th"].forEach((s) => $(s).onchange = upd);
      $("#regen").onclick = async () => { const r = await api(`/api/clips/${id}/rewrite`, { method: "POST", json: {} }); if (r.title) $("#tt").value = r.title; if (r.description) $("#td").value = r.description; if (r.hashtags) $("#th").value = r.hashtags.join(" "); upd(); };
    } else if (tab === "export") {
      const c = d.clip;
      el.innerHTML = `<div class="field"><span>Quality</span><div class="seg" id="q"><button data-v="1080p" class="on">1080p HD</button><button data-v="720p">720p</button></div></div>
        <button class="btn primary" id="rd" style="width:100%">⬇ Export clip</button>
        <div id="rst" class="mt small"></div>
        <div class="row wrap mt"><a class="btn small" href="/api/clips/${id}/srt">Captions .srt</a><a class="btn small" href="/api/clips/${id}/xml">Premiere / Resolve XML</a></div>
        <button class="btn mt" id="ps" style="width:100%">📤 Post or schedule</button>
        ${META.plan.plan.watermark ? `<div class="small muted mt">Free plan exports include a watermark. <a href="#/plans">Remove it</a></div>` : ""}`;
      let q = "1080p";
      $$("#q button").forEach((b) => b.onclick = () => { q = b.dataset.v; $$("#q button").forEach((x) => x.classList.toggle("on", x === b)); });
      const poll = async () => {
        const s = await api(`/api/clips/${id}/status`);
        const st = $("#rst"); if (!st) return;
        if (["queued", "rendering"].includes(s.render_status)) { st.innerHTML = `<div class="prog"><i style="width:${(s.render_progress || 0) * 100}%"></i></div><div class="muted mt">Rendering… ${Math.round((s.render_progress || 0) * 100)}%</div>`; setTimeout(poll, 1000); }
        else if (s.render_status === "done") st.innerHTML = `<a class="btn primary" href="/api/clips/${id}/download?dl=1">⬇ Download MP4</a> <a class="btn" href="/api/clips/${id}/download" target="_blank">Open</a>`;
        else if (s.render_status === "failed") st.innerHTML = `<div style="color:#fca5a5;white-space:pre-wrap;max-height:160px;overflow:auto">${esc(s.render_error)}</div>`;
        else if (s.render_status === "stale") st.innerHTML = `<span class="muted">You've edited the clip since the last export. Export again to update the file.</span>`;
      };
      $("#rd").onclick = async () => { await api(`/api/clips/${id}/render`, { method: "POST", json: { quality: q } }); poll(); };
      $("#ps").onclick = () => postModal(c);
      poll();
    }
  }
  drawTranscript(); drawSide();
}

/* ------------------------------------------------------------------ brand templates */
async function brandPage(selId) {
  crumbs([]);
  const kits = await api("/api/brand-kits");
  const kit = kits.find((k) => k.id === selId) || kits[0];
  const s = kit.settings;
  view.innerHTML = `<div class="page"><h1>Settings</h1>${settingsTabs("brand")}<div class="kitgrid"><div>
    <div class="row mb"><h2 style="margin:0">Brand templates</h2><button class="btn small right" id="nk">+ New</button></div>
    ${kits.map((k) => `<div class="kit ${k.id === kit.id ? "on" : ""}" data-id="${k.id}"><div class="row"><b>${esc(k.name)}</b>${k.is_default ? '<span class="chip right">Default</span>' : ""}</div>
      <div class="small muted">${esc(META.caption_styles[k.settings.caption_style]?.label || "")} · ${k.settings.aspect} · ${k.settings.layout}</div></div>`).join("")}
    <div class="small muted" ${META.plan.unlimited ? 'style="display:none"' : ""}>Your plan includes ${META.plan.plan.brand_kits} brand template${META.plan.plan.brand_kits > 1 ? "s" : ""}.</div></div>
    <div class="card"><div class="row mb"><input id="kn" value="${esc(kit.name)}" style="font-size:18px;font-weight:700" class="grow">
      ${kit.is_default ? "" : '<button class="btn small" id="kd">Make default</button>'}<button class="btn small danger" id="kx">Delete</button></div>
      <div class="row" style="align-items:flex-start;gap:24px"><div class="grow">
      <h3>Logo</h3><div class="row mb">${kit.logo ? `<img src="${kit.logo}" style="max-height:50px;background:#222;border-radius:6px;padding:4px">` : '<span class="muted small">None</span>'}
        <input type="file" id="lg" accept="image/png,image/jpeg,image/webp">${kit.logo ? '<button class="btn small" id="lgx">Remove</button>' : ""}</div>
      <div class="formgrid">
        <label class="field"><span>Logo position</span><select data-k="logo_pos">${["top-left", "top-right", "bottom-left", "bottom-right"].map((p) => `<option ${s.logo_pos === p ? "selected" : ""}>${p}</option>`).join("")}</select></label>
        <label class="field"><span>Logo size (% width)</span><input type="number" data-k="logo_size" value="${s.logo_size}" min="5" max="40"></label>
      </div>
      <h3>Captions</h3>
      <div class="formgrid">
        <label class="field"><span>Show captions</span><select data-k="captions_enabled" data-bool><option value="1" ${s.captions_enabled ? "selected" : ""}>On</option><option value="0" ${!s.captions_enabled ? "selected" : ""}>Off</option></select></label>
        <label class="field"><span>Caption style</span><select data-k="caption_style">${Object.entries(META.caption_styles).map(([k, v]) => `<option value="${k}" ${s.caption_style === k ? "selected" : ""}>${v.label}</option>`).join("")}</select></label>
        <label class="field"><span>Font</span><select data-k="font"><option value="">Style default</option>${["Montserrat", "Anton", "Poppins", "Inter", "Archivo Black"].map((f) => `<option ${s.font === f ? "selected" : ""}>${f}</option>`).join("")}</select></label>
        <label class="field"><span>Position (% from top)</span><input type="number" data-k="caption_y" value="${s.caption_y}" min="10" max="92"></label>
        <label class="field"><span>Text colour</span><input type="color" data-k="color" value="${s.color || META.caption_styles[s.caption_style].color}"></label>
        <label class="field"><span>Highlight colour</span><input type="color" data-k="highlight" value="${s.highlight || META.caption_styles[s.caption_style].highlight}"></label>
        <label class="field"><span>Keyword colour</span><input type="color" data-k="keyword_color" value="${s.keyword_color}"></label>
        <label class="field"><span>Brand colour</span><input type="color" data-k="brand_color" value="${s.brand_color}"></label>
      </div>
      <div class="toggles mb">${[["keyword_highlight", "Keyword highlight"], ["emoji", "Auto emoji"], ["headline", "Auto headline"], ["remove_fillers", "Remove filler words"], ["remove_silences", "Remove silences"], ["broll", "AI B-roll"]].map(([k, l]) => `<label class="row"><input type="checkbox" data-k="${k}" ${s[k] ? "checked" : ""}> ${l}</label>`).join("")}</div>
      <h3>Layout & headline</h3>
      <div class="formgrid">
        <label class="field"><span>Aspect ratio</span><select data-k="aspect">${["9:16", "1:1", "16:9"].map((a) => `<option ${s.aspect === a ? "selected" : ""}>${a}</option>`).join("")}</select></label>
        <label class="field"><span>Layout</span><select data-k="layout">${[["auto", "Auto (AI picks per scene)"], ["fill", "Fill"], ["fit", "Fit"], ["split", "Split (two speakers)"]].map(([k, l]) => `<option value="${k}" ${s.layout === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
        <label class="field"><span>Headline background</span><input type="color" data-k="headline_bg" value="${s.headline_bg}"></label>
        <label class="field"><span>Headline text</span><input type="color" data-k="headline_color" value="${s.headline_color}"></label>
        <label class="field"><span>Headline seconds</span><input type="number" data-k="headline_secs" value="${s.headline_secs}" min="1" max="10" step="0.5"></label>
      </div></div>
      <div><div class="small muted mb">Preview</div><div id="kprev" class="stage" style="width:220px;height:391px;background:linear-gradient(160deg,#334155,#0f172a)"></div></div></div></div></div></div>`;
  $$(".kit").forEach((k) => k.onclick = () => location.hash = "#/settings/brand/" + k.dataset.id);
  $("#nk").onclick = async () => { try { const k = await api("/api/brand-kits", { method: "POST", json: { name: "New template" } }); location.hash = "#/settings/brand/" + k.id; } catch (e) { toast(e.message, true); } };
  $("#kd") && ($("#kd").onclick = async () => { await api("/api/brand-kits/" + kit.id, { method: "PATCH", json: { is_default: true } }); brandPage(kit.id); });
  $("#kx").onclick = async () => { if (!confirm("Delete this template?")) return; try { await api("/api/brand-kits/" + kit.id, { method: "DELETE" }); location.hash = "#/settings/brand"; } catch (e) { toast(e.message, true); } };
  $("#kn").onchange = (e) => api("/api/brand-kits/" + kit.id, { method: "PATCH", json: { name: e.target.value } });
  $("#lg").onchange = async (e) => { const fd = new FormData(); fd.append("logo", e.target.files[0]); const r = await fetch(`/api/brand-kits/${kit.id}/logo`, { method: "POST", body: fd }); if (!r.ok) toast((await r.json()).error, true); brandPage(kit.id); };
  $("#lgx") && ($("#lgx").onclick = async () => { await api(`/api/brand-kits/${kit.id}/logo`, { method: "DELETE" }); brandPage(kit.id); });
  const preview = () => {
    const { b, st } = VX.mergedStyle(META.caption_styles, s, {});
    const k = 220 / 1080;
    const words = ["This", "is", "your", "caption", "style"];
    const el = $("#kprev");
    el.innerHTML = `<div class="head" style="${b.headline ? "" : "display:none"}"><div style="background:${b.headline_bg};color:${b.headline_color}">Your auto headline</div></div>
      ${kit.logo ? `<img src="${kit.logo}" class="logo-ov" style="width:${220 * b.logo_size / 100}px;${b.logo_pos.startsWith("top") ? "top" : "bottom"}:9px;${b.logo_pos.endsWith("left") ? "left" : "right"}:9px">` : ""}
      <div class="cap${st.box ? " boxed" : ""}" style="top:${b.caption_y}%;font-family:'${st.font}';font-weight:${st.weight};font-size:${st.size * k}px;color:${st.color};text-transform:${st.upper ? "uppercase" : "none"};text-shadow:${st.box ? "none" : `0 0 ${3 * k * st.outline_w}px ${st.outline},0 0 ${2 * k * st.outline_w}px ${st.outline},0 0 ${2 * k * st.outline_w}px ${st.outline}`}">${st.box ? "<div>" : ""}${words.map((w, i) => `<span style="${i === 3 ? (st.anim === "box" ? `background:${st.highlight};border-radius:4px;padding:0 3px` : `color:${st.highlight}`) : i === 2 && b.keyword_highlight ? `color:${b.keyword_color}` : ""}">${w}</span>`).join(" ")}${st.box ? "</div>" : ""}</div>`;
  };
  preview();
  $$("[data-k]").forEach((inp) => {
    inp.onchange = inp.oninput = async () => {
      let v = inp.type === "checkbox" ? inp.checked : inp.value;
      if (inp.dataset.bool !== undefined) v = v === "1";
      if (inp.type === "number") v = +v;
      if (inp.dataset.k === "font" && !v) v = null;
      s[inp.dataset.k] = v;
      if (inp.dataset.k === "caption_style") { s.color = null; s.highlight = null; }
      preview();
      clearTimeout(inp._t); inp._t = setTimeout(() => api("/api/brand-kits/" + kit.id, { method: "PATCH", json: { settings: { [inp.dataset.k]: v, ...(inp.dataset.k === "caption_style" ? { color: null, highlight: null } : {}) } } }), 300);
    };
  });
}

/* ------------------------------------------------------------------ social scheduler */
async function socialPage() {
  crumbs([["Social scheduler"]]);
  const [accts, posts] = await Promise.all([api("/api/social/accounts"), api("/api/posts")]);
  const byDay = {};
  posts.forEach((p) => { const k = new Date(p.scheduled_at * 1000).toDateString(); (byDay[k] = byDay[k] || []).push(p); });
  const icon = { scheduled: "🕒", posting: "⏳", posted: "✅", failed: "⚠️" };
  view.innerHTML = `<div class="page"><div class="proc"><div class="card"><h2>Scheduled &amp; published</h2>
    ${Object.keys(byDay).length ? Object.entries(byDay).map(([day, ps]) => `<h3 class="mt">${day}</h3>${ps.map((p) => `<div class="post">
      <span style="font-size:20px">${icon[p.status] || ""}</span><div class="grow"><b>${esc(p.clip_title || "Clip")}</b>
      <div class="small muted">${esc(META.platforms[p.platform])} · ${esc(p.account_name || "")} · ${new Date(p.scheduled_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} · ${p.status}</div>
      ${p.result && p.result.error ? `<div class="small" style="color:#fca5a5">${esc(p.result.error)}</div>` : ""}${p.result && p.result.url ? `<a class="small" href="${esc(p.result.url)}" target="_blank">View post</a>` : ""}</div>
      ${p.status === "failed" ? `<button class="btn small" data-retry="${p.id}">Retry</button>` : ""}${p.status === "scheduled" ? `<button class="btn small ghost" data-del="${p.id}">Cancel</button>` : ""}</div>`).join("")}`).join("")
      : `<div class="muted">Nothing scheduled yet. Open a clip and choose Post.</div>`}</div>
    <div class="card"><h2>Social accounts</h2>
      ${accts.map((a) => { const left = a.expires_at ? Math.ceil((a.expires_at - Date.now() / 1000) / 86400) : null;
        return `<div class="post"><b>${esc(META.platforms[a.platform])}</b><span class="grow"><span class="muted">${esc(a.display_name)}</span>
        ${left === null ? "" : `<div class="small" style="color:${left < 7 ? "#fca5a5" : "var(--muted)"}">${left > 0 ? `Sign-in lasts ${left} more day${left === 1 ? "" : "s"}. Connect again before then.` : "Sign-in expired. Connect again."}</div>`}</span>
        <button class="btn small ghost" data-rm="${a.id}">Disconnect</button></div>`; }).join("") || '<div class="muted mb">None connected.</div>'}
      <h3 class="mt">Connect an account</h3>
      <div class="small muted mb">Click a platform and sign in on its own page in your browser. Connecting an account again refreshes its sign-in.</div>
      <div class="row" style="flex-wrap:wrap;gap:8px" id="cbtns">${META.connectable.map((k) => `<button class="btn" data-connect="${k}">${esc(META.platforms[k])}</button>`).join("")}</div>
      <div class="small muted mt" id="cstat"></div>
      <details class="mt"><summary class="small muted" style="cursor:pointer">Paste tokens by hand, or use a Webhook</summary>
      <div class="field mt"><span>Platform</span><select id="sp">${Object.entries(META.platforms).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></div>
      <div class="field"><span>Display name</span><input id="sn" placeholder="e.g. @vorbixstudios"></div>
      <div id="sf"></div><button class="btn primary" id="sc">Add account</button>
      <div class="small muted mt">Pasted tokens come from your own developer app (see the README), or use a Webhook to hand posts to Zapier, Make or n8n.</div></details></div></div></div>`;
  $$("[data-connect]").forEach((b) => b.onclick = () => connectAccount(b.dataset.connect));
  api("/api/social/signin-status").then((st) => {
    if (!document.body.contains($("#cbtns"))) return;
    const off = META.connectable.filter((k) => !(st.ready || {})[k]);
    off.forEach((k) => { const b = $(`[data-connect="${k}"]`); b.disabled = true; b.title = "Sign-in for this platform isn't set up yet"; });
    if (st.error) $("#cstat").textContent = st.error;
    else if (off.length) $("#cstat").textContent = `Not set up yet: ${off.map((k) => META.platforms[k]).join(", ")}.`;
  }).catch(() => {});
  const fields = () => { $("#sf").innerHTML = META.platform_fields[$("#sp").value].map((f) => `<div class="field"><span>${f}</span><input data-f="${f}" ${/secret|token/.test(f) ? 'type="password"' : ""}></div>`).join(""); };
  $("#sp").onchange = fields; fields();
  $("#sc").onclick = async () => {
    const creds = {}; $$("#sf [data-f]").forEach((i) => creds[i.dataset.f] = i.value.trim());
    try { await api("/api/social/accounts", { method: "POST", json: { platform: $("#sp").value, display_name: $("#sn").value, credentials: creds } }); socialPage(); }
    catch (e) { toast(e.message, true); }
  };
  $$("[data-rm]").forEach((b) => b.onclick = async () => { await api("/api/social/accounts/" + b.dataset.rm, { method: "DELETE" }); socialPage(); });
  $$("[data-del]").forEach((b) => b.onclick = async () => { await api("/api/posts/" + b.dataset.del, { method: "DELETE" }); socialPage(); });
  $$("[data-retry]").forEach((b) => b.onclick = async () => { await api(`/api/posts/${b.dataset.retry}/retry`, { method: "POST" }); socialPage(); });
  timers.push(setInterval(async () => { if (location.hash === "#/social" && posts.some((p) => ["scheduled", "posting"].includes(p.status))) { const n = await api("/api/posts"); if (JSON.stringify(n.map((x) => x.status)) !== JSON.stringify(posts.map((x) => x.status))) socialPage(); } }, 5000));
}

async function connectAccount(platform) {
  let r;
  try { r = await api("/api/social/connect", { method: "POST", json: { platform } }); } catch (e) { return toast(e.message, true); }
  const name = META.platforms[platform];
  modal(`<h2>Connect ${esc(name)}</h2><div id="cbody"><p>Your browser opened the ${esc(name)} sign-in page. Sign in there and allow Vorbix Clipper, then come back here.</p>
    <div class="small muted mb">Browser didn't open? Copy this link into it:</div><input readonly id="curl" value="${esc(r.url)}" style="width:100%"></div>
    <div class="row mt"><button class="btn" id="cx">Cancel</button></div>`, (m, close) => {
    const stop = () => { clearInterval(t); api("/api/social/connect/" + r.nonce, { method: "DELETE" }).catch(() => {}); close(); };
    $("#cx", m).onclick = stop;
    $("#curl", m).onclick = (e) => e.target.select();
    const t = setInterval(async () => {
      if (!document.body.contains(m)) { clearInterval(t); return; }
      const st = await api("/api/social/connect/" + r.nonce).catch(() => null);
      if (!st || st.status === "waiting") return;
      clearInterval(t);
      if (st.status === "done") { close(); toast(`Connected ${st.saved.join(", ")}`); socialPage(); }
      else if (st.status === "choose") {
        $("#cbody", m).innerHTML = `<p>Which ${platform === "facebook" ? "Pages" : "accounts"} should Vorbix Clipper post to?</p>
          ${st.choices.map((c, i) => `<label class="row"><input type="checkbox" value="${i}" ${i ? "" : "checked"}> ${esc(c)}</label>`).join("")}
          <button class="btn primary mt" id="cadd">Add</button>`;
        $("#cadd", m).onclick = async () => {
          const indexes = $$("#cbody input:checked", m).map((x) => +x.value);
          try { await api(`/api/social/connect/${r.nonce}/choose`, { method: "POST", json: { indexes } }); close(); toast("Connected"); socialPage(); }
          catch (e) { toast(e.message, true); }
        };
      } else {
        $("#cbody", m).innerHTML = `<p style="color:#fca5a5">${esc(st.error || "The sign-in expired. Try again.")}</p>`;
        $("#cx", m).textContent = "Close";
      }
    }, 1500);
  });
}

/* ------------------------------------------------------------------ plans */
async function plansPage() {
  crumbs([["Plans & credits"]]);
  const s = await api("/api/plan");
  if (s.unlimited) {
    view.innerHTML = `<div class="page"><h1>Unlimited</h1><div class="muted">This install runs with VORBIX_UNLIMITED=1:
      every feature is on and there's no credit limit.</div></div>`;
    return;
  }
  let yearly = false;
  const order = ["free", "starter", "pro", "business"];
  const draw = () => {
    view.innerHTML = `<div class="page"><div class="row mb wrap"><div><h1 style="margin:0">Plans &amp; credits</h1>
      <div class="muted">You're on <b>${esc(s.plan.name)}</b>: ${s.credits_left} of ${s.credits_total} credits left this cycle. 1 credit = 1 minute of video processed.</div></div>
      <div class="seg right"><button class="${yearly ? "" : "on"}" data-y="0">Monthly</button><button class="${yearly ? "on" : ""}" data-y="1">Yearly (save up to 50%)</button></div></div>
      <div class="prog mb" style="height:8px"><i style="width:${s.credits_total ? (s.credits_used / s.credits_total * 100) : 0}%"></i></div>
      <div class="plans">${order.map((k) => { const p = s.plans[k]; const cur = s.key === k || (s.key === "pro_trial" && k === "pro");
        const price = p.price_month === null ? "Custom" : "$" + (yearly && p.price_year_month ? p.price_year_month : p.price_month);
        return `<div class="plan ${k === "pro" ? "hl" : ""}"><div class="row"><h2 style="margin:0">${p.name}</h2>${k === "pro" ? '<span class="chip on right">Most popular</span>' : ""}</div>
          <div class="muted small">${esc(p.tagline)}</div><div class="price">${price}<span class="small muted">${p.price_month ? "/mo" : ""}</span></div>
          <div class="small muted">${yearly && k === "starter" ? "Monthly billing only" : yearly && k === "pro" ? "$174 billed yearly" : "&nbsp;"}</div>
          <ul>${p.features.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>
          <button class="btn ${cur ? "" : "primary"} mt" data-p="${k}" ${cur && s.key !== "pro_trial" ? "disabled" : ""}>${cur ? (s.key === "pro_trial" ? "On trial: activate Pro" : "Current plan") : k === "business" ? "Contact sales (demo: switch)" : "Switch to " + p.name}</button></div>`; }).join("")}</div>
      <table class="cmp"><tr><th>Feature</th>${order.map((k) => `<th>${s.plans[k].name}</th>`).join("")}</tr>
      ${[["Credits / month", (p) => p.credits_month >= 10000 ? "Custom" : p.credits_month], ["Watermark-free", (p) => !p.watermark], ["Virality Score breakdown", (p) => p.virality_score], ["AI B-roll", (p) => p.broll], ["Post & schedule", (p) => p.scheduler], ["Brand templates", (p) => p.brand_kits >= 100 ? "Custom" : p.brand_kits], ["Clip lengths", (p) => p.max_clip_lengths ? "up to 90s" : "up to 15m"]].map(([l, f]) => `<tr><td>${l}</td>${order.map((k) => { const v = f(s.plans[k]); return `<td>${v === true ? "✓" : v === false ? "–" : v}</td>`; }).join("")}</tr>`).join("")}</table>
      <div class="small muted mt">Demo billing: switching plans here changes features and credits immediately. No payment is taken.</div></div>`;
    $$(".seg button").forEach((b) => b.onclick = () => { yearly = b.dataset.y === "1"; draw(); });
    $$("[data-p]").forEach((b) => b.onclick = async () => { await api("/api/plan", { method: "POST", json: { plan: b.dataset.p } }); META = await api("/api/meta"); refreshCredits(); plansPage(); });
  };
  draw();
}

/* ------------------------------------------------------------------ settings */
function settingsTabs(cur) {
  return `<div class="subtabs">${[["general", "General", "#/settings"], ["brand", "Brand templates", "#/settings/brand"]]
    .map(([k, l, href]) => `<a href="${href}" class="${k === cur ? "on" : ""}">${l}</a>`).join("")}</div>`;
}
async function settingsPage() {
  crumbs([]);
  view.innerHTML = `<div class="page" style="max-width:860px"><h1>Settings</h1>${settingsTabs("general")}
    <div class="card mb"><h3>Trending topics</h3><div class="muted small mb">Comma-separated topics used for the Trend part of the Virality Score. Leave empty to use the built-in list.</div>
      <textarea id="tr" rows="3" style="width:100%">${esc(META.trends)}</textarea><button class="btn mt" id="ts">Save</button></div>
    <div class="card mb"><h3>Storage</h3>
      <div id="stf" class="mb"><div class="small muted">Checking storage…</div></div>
      <label class="row"><input type="checkbox" id="ss" ${META.save_space ? "checked" : ""}> <b>Free up space automatically</b></label>
      <div class="muted small mt">When off (the default), each video's page has a <b>Free up space</b> button you can press once you've posted or scheduled its clips. Freeing up space keeps only the minute of video either side of each clip (compressed${META.gpu_encode ? " on your GPU" : ""}) and removes the full download, so a 6-hour stream drops from ~16 GB to ~1 GB. Turn this on to do it as soon as clips are found. Either way, clips can't be extended past that minute and the Editor can't use the rest of the video afterwards.</div>
      <div class="small mt">${META.space_saved > 0 ? `Saved so far: <b>${(META.space_saved / 1e9).toFixed(1)} GB</b>` : ""}</div></div>
    <div class="card mb"><h3>Video encoding</h3><div class="small">${META.gpu_encode ? `Using your ${esc(META.gpu_encode)}: faster previews and exports.` : "Using the CPU (no NVIDIA, AMD or Intel GPU encoder found). Everything works, just slower."}</div>
      <div id="gpk" class="mt"></div></div>
    <div class="card mb"><h3>Local AI</h3><div class="muted small mb">A free AI model running on this computer through <a href="https://ollama.com" target="_blank" rel="noopener">Ollama</a> grades every clip and writes its title, caption and hashtags. Nothing leaves your computer and there's no API key.</div>
      <div id="olc"><div class="small muted">Checking for Ollama…</div></div></div>
    <div class="card mb"><h3>Notifications</h3><div class="muted small mb">Get a message when a video's clips are ready, and when a new version of the app is out. One link per line: a Discord channel webhook, an <a href="https://ntfy.sh" target="_blank" rel="noopener">ntfy</a> topic for your phone, Telegram, or <a href="https://github.com/caronc/apprise/wiki" target="_blank" rel="noopener">90+ other services</a>. Links stay on this computer.</div>
      <textarea id="nfu" rows="2" style="width:100%" placeholder="https://discord.com/api/webhooks/…&#10;ntfy://vorbix-${Math.random().toString(36).slice(2, 12)}"></textarea>
      <div class="small muted mt">For ntfy, anyone who knows the topic name can read it, so use a random one like the example above and subscribe to it in the ntfy app.</div>
      <label class="row small mt"><input type="checkbox" id="nff"> Also tell me when a video fails</label>
      <div class="row mt"><button class="btn primary" id="nfs">Save</button><button class="btn" id="nft">Send test</button></div></div>
    <div class="card"><h3>Engines</h3><table class="cmp">
      <tr><td>Speech recognition</td><td>${esc(META.asr_backends.join(", "))}</td></tr>
      <tr><td>Clip selection AI</td><td>${esc(META.ai_engine)}</td></tr>
      <tr><td>B-roll source</td><td>${META.pexels ? "Pexels" : "Generated graphics"}</td></tr>
      <tr><td>Colour emoji in exports</td><td>${META.emoji_render ? "Yes" : "No (install fonts-noto-color-emoji)"}</td></tr>
      <tr><td>Public URL (Instagram posting)</td><td>${esc(META.public_base_url || "not set")}</td></tr></table>
      <div class="small muted mt">Configure these with environment variables; see README.md.</div></div></div>`;
  const gpk = async () => {
    const el = $("#gpk"); if (!el) return;
    const s = await api("/api/gpu-pack");
    if (!s.available) { el.innerHTML = ""; return; }
    if (s.installed) { el.innerHTML = `<div class="small">Speech recognition: <b>on your NVIDIA GPU</b>.</div>`; return; }
    if (s.state === "downloading") {
      el.innerHTML = `<div class="small mb">Downloading the GPU pack… ${Math.round(s.progress * 100)}%</div><div class="prog"><i style="width:${s.progress * 100}%"></i></div>`;
      timers.push(setTimeout(gpk, 1500)); return;
    }
    el.innerHTML = `<div class="small mb">Speech recognition runs on the CPU. The <b>GPU pack</b> (NVIDIA's CUDA libraries, about 1.3 GB download, 2 GB on disk) makes transcription several times faster.</div>
      ${s.state === "failed" ? `<div class="small mb" style="color:#fca5a5">Download failed: ${esc(s.error || "")}</div>` : ""}
      <button class="btn" id="gpkb">Download GPU pack</button>`;
    $("#gpkb").onclick = async () => { try { await api("/api/gpu-pack", { method: "POST" }); gpk(); } catch (e) { toast(e.message, true); } };
  };
  gpk();
  const gb = (b) => b == null ? "?" : b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : Math.max(0, Math.round(b / 1e6)) + " MB";
  const stf = async () => {
    const el = $("#stf"); if (!el) return;
    const s = await api("/api/storage");
    const c = s.copy;
    if (c.state === "copying") {
      el.innerHTML = `<div class="small mb">Copying your files to <b>${esc(c.target)}</b>… ${Math.round(c.progress * 100)}%</div><div class="prog"><i style="width:${c.progress * 100}%"></i></div>
        <div class="small muted mt">Don't add videos until it's done.</div>`;
      timers.push(setTimeout(stf, 1500)); return;
    }
    const restart = s.pending ? `<div class="small mt" style="color:#fde68a">Close and reopen Vorbix Clipper to switch to <b>${esc(s.pending)}</b>.</div>` : "";
    const failed = c.state === "failed" ? `<div class="small mt" style="color:#fca5a5">Copy failed: ${esc(c.error || "")}. Nothing was changed.</div>` : "";
    const old = s.old ? `<div class="small mt">Your previous folder <b>${esc(s.old)}</b> (${gb(s.old_size)}) is still there. Everything was copied here, so you can <a href="#" id="stdel">delete it</a>.</div>` : "";
    el.innerHTML = `<div class="small">Your videos, clips and AI model are stored in<br><b style="word-break:break-all">${esc(s.path)}</b></div>
      <div class="small muted">Using ${gb(s.used)}${s.free != null ? `, ${gb(s.free)} free on that drive` : ""}.</div>
      ${s.can_change ? `<div class="row mt"><button class="btn" id="stc">Change folder</button>${s.default && s.path !== s.default ? `<button class="btn" id="std">Use the default folder</button>` : ""}</div>` : `<div class="small muted mt">Set with the VORBIX_DATA environment variable.</div>`}
      ${restart}${failed}${old}`;
    if (el.querySelector("#stc")) el.querySelector("#stc").onclick = () => modal(`<h2 style="margin-top:0">Change storage folder</h2>
      <div class="small muted mb">Type a folder path, for example on a bigger drive. It's created if it doesn't exist.</div>
      <input id="stp" style="width:100%" placeholder="D:\\Vorbix Clipper" value="">
      <label class="row small mt"><input type="checkbox" id="stcp" checked> Copy my projects, clips and AI model there (${gb(s.used)})</label>
      <div class="small muted mt">Without copying, the new folder starts empty; your current files stay where they are and you can switch back.</div>
      <div class="row mt" style="justify-content:flex-end"><button class="btn" id="stx">Cancel</button><button class="btn primary" id="sto">Change</button></div>`,
      (box, close) => {
        box.querySelector("#stx").onclick = close;
        box.querySelector("#sto").onclick = async () => {
          try { await api("/api/storage", { method: "POST", json: { path: box.querySelector("#stp").value, copy: box.querySelector("#stcp").checked } }); close(); stf(); }
          catch (e) { toast(e.message, true); }
        };
      });
    if (el.querySelector("#std")) el.querySelector("#std").onclick = async () => {
      if (!confirm("Switch back to the default folder? Your current files stay where they are.")) return;
      try { await api("/api/storage", { method: "POST", json: { default: true } }); stf(); } catch (e) { toast(e.message, true); }
    };
    if (el.querySelector("#stdel")) el.querySelector("#stdel").onclick = async (e) => {
      e.preventDefault();
      if (!confirm(`Permanently delete ${s.old} (${gb(s.old_size)})? This can't be undone.`)) return;
      try { await api("/api/storage/delete-old", { method: "POST" }); toast("Old folder deleted"); stf(); } catch (err) { toast(err.message, true); }
    };
  };
  stf();
  let pulling = false;
  const olc = async () => {
    const el = $("#olc"); if (!el) return;
    const s = await api("/api/ollama");
    const has = (n) => s.models.includes(n) || (!n.includes(":") && s.models.includes(n + ":latest"));
    if (s.pull.state === "downloading") {
      pulling = true;
      el.innerHTML = `<div class="small mb">Downloading ${esc(s.pull.model)}… ${Math.round(s.pull.progress * 100)}%</div><div class="prog"><i style="width:${s.pull.progress * 100}%"></i></div>`;
      timers.push(setTimeout(olc, 1500)); return;
    }
    if (pulling && s.pull.state === "done") { META = await api("/api/meta"); toast(`Local AI is on: ${s.pull.model}`); }
    pulling = false;
    const L = s.local;
    if (L.setup.state === "running") {
      el.innerHTML = `<div class="small mb">${esc(L.setup.phase)}… ${Math.round(L.setup.progress * 100)}%</div><div class="prog"><i style="width:${L.setup.progress * 100}%"></i></div>
        <div class="small muted mt">This runs in the background: you can keep using the app.</div>`;
      timers.push(setTimeout(olc, 1500)); localAiPill(); return;
    }
    if (!s.running && L.installed) {
      el.innerHTML = `<div class="small muted">Starting local AI…</div>`;
      timers.push(setTimeout(olc, 2000)); return;
    }
    if (!s.running) {
      const failed = L.setup.state === "failed" ? `<div class="small mb" style="color:#fca5a5">Setup failed: ${esc(L.setup.error || "")}</div>` : "";
      el.innerHTML = L.supported ? `${failed}<div class="small mb">Not set up yet. One click downloads it (about ${L.download_gb} GB) and runs it in the background whenever the app is open.</div>
        <div class="row"><button class="btn primary" id="ols">Set up local AI</button>${s.model ? `<button class="btn" id="olx">Turn off</button>` : ""}</div>`
        : `<div class="small mb">${s.model ? `Set to <b>${esc(s.model)}</b>, but ` : ""}Ollama isn't running on this computer. Install it free from <a href="https://ollama.com/download" target="_blank" rel="noopener">ollama.com</a>, open it, then check again.${s.model ? " Until then, clips use the built-in engine." : ""}</div>
        <div class="row"><button class="btn" id="olr">Check again</button>${s.model ? `<button class="btn" id="olx">Turn off</button>` : ""}</div>`;
      if (el.querySelector("#ols")) el.querySelector("#ols").onclick = async () => {
        try { await api("/api/localai/setup", { method: "POST" }); olc(); } catch (e) { toast(e.message, true); }
      };
    } else {
      const sugg = s.suggested.filter((m) => !has(m.name));
      el.innerHTML = `${s.pull.state === "failed" ? `<div class="small mb" style="color:#fca5a5">Download failed: ${esc(s.pull.error || "")}</div>` : ""}
        <div class="row"><select id="olm" style="flex:1">
          <option value="">Off: use the built-in engine</option>
          ${s.models.length ? `<optgroup label="On this computer">${s.models.map((m) => `<option value="${esc(m)}" ${m === s.model ? "selected" : ""}>${esc(m)}</option>`).join("")}</optgroup>` : ""}
          ${sugg.length ? `<optgroup label="Download">${sugg.map((m) => `<option value="${esc(m.name)}" ${m.name === s.model ? "selected" : ""}>${esc(m.label)} (${esc(m.note)})</option>`).join("")}</optgroup>` : ""}
        </select><button class="btn primary" id="olu">Save</button></div>
        <div class="small muted mt">${s.model ? (has(s.model) ? `On: <b>${esc(s.model)}</b>. Takes about 5 seconds per clip on a graphics card.` : `<b>${esc(s.model)}</b> isn't downloaded yet, so clips use the built-in engine.`) : "Off."}</div>`;
      el.querySelector("#olu").onclick = async () => {
        const m = el.querySelector("#olm").value;
        try {
          if (m && !has(m)) { await api("/api/ollama/pull", { method: "POST", json: { model: m } }); return olc(); }
          await api("/api/settings", { method: "POST", json: { ollama_model: m } });
          META = await api("/api/meta"); toast(m ? `Local AI is on: ${m}` : "Local AI is off"); olc();
        } catch (e) { toast(e.message, true); }
      };
    }
    if (el.querySelector("#olr")) el.querySelector("#olr").onclick = olc;
    if (el.querySelector("#olx")) el.querySelector("#olx").onclick = async () => { await api("/api/settings", { method: "POST", json: { ollama_model: "" } }); META = await api("/api/meta"); olc(); };
  };
  olc();
  api("/api/notify").then((n) => { $("#nfu").value = n.urls; $("#nff").checked = n.failures; });
  $("#nfs").onclick = async () => {
    try { await api("/api/settings", { method: "POST", json: { notify_urls: $("#nfu").value, notify_failures: $("#nff").checked } }); toast("Saved"); }
    catch (e) { toast(e.message, true); }
  };
  $("#nft").onclick = async () => {
    const b = $("#nft"); b.disabled = true;
    try { const r = await api("/api/notify/test", { method: "POST", json: { urls: $("#nfu").value } }); toast(r.message); }
    catch (e) { toast(e.message, true); } finally { b.disabled = false; }
  };
  $("#ss").onchange = async (e) => { await api("/api/settings", { method: "POST", json: { save_space: e.target.checked } }); META = await api("/api/meta"); toast(e.target.checked ? "Space will be freed as soon as clips are found" : "Full videos are kept until you press Free up space"); };
  $("#ts").onclick = async () => { await api("/api/settings", { method: "POST", json: { trends: $("#tr").value } }); META = await api("/api/meta"); toast("Saved"); };
}

/* ------------------------------------------------------------------ built-in local AI setup (engine/localai.py) */
// A small progress pill while the app downloads its own Ollama and the model, on any page.
let localAiTimer = null;
async function localAiPill() {
  clearTimeout(localAiTimer);
  let s;
  try { s = await api("/api/localai"); } catch { return; }
  let pill = $("#aipill");
  const st = s.setup;
  if (st.state === "running") {
    if (!pill) { pill = document.createElement("a"); pill.id = "aipill"; pill.className = "aipill"; pill.href = "#/settings"; document.body.appendChild(pill); }
    pill.innerHTML = `<b>Setting up local AI</b><span>${esc(st.phase)}… ${Math.round(st.progress * 100)}%</span><div class="prog"><i style="width:${st.progress * 100}%"></i></div>`;
    localAiTimer = setTimeout(localAiPill, 1500);
    return;
  }
  if (pill) {
    pill.remove();
    META = await api("/api/meta");
    if (st.state === "done") toast("Local AI is ready: new videos get AI-graded clips and titles.");
    if (st.state === "failed") toast("Local AI setup failed: " + (st.error || "") + " You can retry in Settings.", true);
  }
}
function localAiOffer() {
  if (!META || !META.local_ai_offer) return;
  api("/api/localai").then((s) => {
    if (!s.offer) return;
    modal(`<h2 style="margin-top:0">Set up free local AI?</h2>
      <p>Vorbix Clipper can use an AI model that runs on your own computer to grade clips and write their titles, captions and hashtags.
      Nothing is sent online and there's no account or key.</p>
      <p class="small muted">It downloads about ${s.download_gb} GB once, in the background, so you can keep using the app. You can change this any time in Settings.</p>
      <div class="row mt" style="justify-content:flex-end"><button class="btn" id="ain">Not now</button><button class="btn primary" id="aiy">Set it up</button></div>`,
    (box, close) => {
      box.querySelector("#ain").onclick = async () => { await api("/api/localai/answer", { method: "POST", json: { yes: false } }); META.local_ai_offer = false; close(); };
      box.querySelector("#aiy").onclick = async () => {
        try { await api("/api/localai/answer", { method: "POST", json: { yes: true } }); META.local_ai_offer = false; close(); localAiPill(); }
        catch (e) { toast(e.message, true); }
      };
    });
  });
}

route().then(() => { localAiPill(); localAiOffer(); });
