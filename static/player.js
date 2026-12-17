/* Live clip preview: plays the edited timeline of a clip from the source proxy, applying the same layout,
   caption, B-roll, headline and logo rules the ffmpeg renderer uses, so what you see is what you export. */
(function () {
  const ASPECTS = { "9:16": 9 / 16, "1:1": 1, "16:9": 16 / 9 };

  function chunk(words, perLine) {
    const groups = []; let cur = [];
    const len = (g) => g.reduce((a, j) => a + words[j].w.length, 0);
    words.forEach((w, i) => {
      if (cur.length && (cur.length >= perLine || w.s - words[cur[cur.length - 1]].e > 0.6 || len(cur) > perLine * 7)) {
        groups.push(cur); cur = [];
      }
      cur.push(i);
      if (/[.!?,;:]$/.test(w.w) && cur.length >= Math.max(1, perLine - 1)) { groups.push(cur); cur = []; }
    });
    if (cur.length) groups.push(cur);
    return groups;
  }

  function mapTime(segs, t) {
    let acc = 0;
    for (const [s, e] of segs) {
      if (t < s - 0.001) return acc;
      if (t <= e + 0.001) return acc + (Math.min(t, e) - s);
      acc += e - s;
    }
    return acc;
  }
  function unmapTime(segs, o) {
    let acc = 0;
    for (const [s, e] of segs) {
      if (o <= acc + (e - s)) return s + (o - acc);
      acc += e - s;
    }
    return segs.length ? segs[segs.length - 1][1] : 0;
  }
  function mapInterval(segs, a, b) {
    const out = []; let acc = 0;
    for (const [s, e] of segs) {
      const lo = Math.max(a, s), hi = Math.min(b, e);
      if (hi > lo) out.push([acc + lo - s, acc + hi - s]);
      acc += e - s;
    }
    return out;
  }
  // manual framing (mirrors engine/reframe.py frame_rect / panel_aspects)
  function frameRect(p, par, srcAr) {
    let h = Math.max(0.05, Math.min(1, p.h ?? 1)), w = h * par / srcAr;
    if (w > 1) { w = 1; h = w * srcAr / par; }
    const x0 = Math.min(Math.max(0, (p.x ?? 0.5) - w / 2), 1 - w), y0 = Math.min(Math.max(0, (p.y ?? 0.5) - h / 2), 1 - h);
    return [x0, y0, x0 + w, y0 + h];
  }
  function panelLayout(shot, cw, ch) {
    // panels of a manual shot as output rects [y, height] plus their aspect
    if ((shot.panels || []).length < 2) return [{ y: 0, h: ch, ar: cw / ch }];
    const top = Math.min(0.75, Math.max(0.25, shot.top ?? 0.5)), th = ch * top;
    return [{ y: 0, h: th, ar: cw / th }, { y: th, h: ch - th, ar: cw / (ch - th) }];
  }
  const fmt = (t) => { t = Math.max(0, t); const m = Math.floor(t / 60), s = Math.floor(t % 60); return `${m}:${String(s).padStart(2, "0")}`; };

  function mergedStyle(styles, brand, ovr) {
    const b = Object.assign({}, brand);
    Object.entries(ovr || {}).forEach(([k, v]) => { if (v !== null && v !== undefined) b[k] = v; });
    const st = Object.assign({}, styles[b.caption_style] || styles.karaoke);
    if (b.font) st.font = b.font;
    if (b.color) st.color = b.color;
    if (b.highlight) st.highlight = b.highlight;
    st.size = st.size * (parseFloat(b.caption_scale) || 1);
    return { b, st };
  }

  class ClipPlayer {
    constructor(el, opts = {}) {
      this.el = el; this.opts = opts; this.styles = opts.styles || {}; this.emojiMap = opts.emojiMap || {};
      el.innerHTML = `<div class="player"><div class="stage"><canvas></canvas><div class="head hidden"><div></div></div>
        <img class="logo-ov hidden"><div class="cap"></div><div class="wm hidden">Made with Vorbix Clipper</div>
        <button class="bigplay">▶</button><div class="loading">Loading…</div></div>
        <div class="ctrls ${opts.controls === false ? "hidden" : ""}"><button class="btn small pp">▶</button>
        <input type="range" min="0" max="1000" value="0"><span class="tm">0:00 / 0:00</span>
        <button class="btn small mute">🔊</button></div></div>`;
      this.stage = el.querySelector(".stage"); this.canvas = el.querySelector("canvas");
      this.ctx = this.canvas.getContext("2d"); this.capEl = el.querySelector(".cap");
      this.headEl = el.querySelector(".head"); this.logoEl = el.querySelector(".logo-ov");
      this.wmEl = el.querySelector(".wm"); this.big = el.querySelector(".bigplay");
      this.loadingEl = el.querySelector(".loading");
      this.range = el.querySelector("input[type=range]"); this.tm = el.querySelector(".tm");
      this.video = document.createElement("video");
      this.video.playsInline = true; this.video.preload = "auto"; this.video.crossOrigin = "anonymous";
      this.brollVids = {}; this.lastCapKey = null; this.emojiEl = null;
      this.big.onclick = () => this.toggle();
      el.querySelector(".pp").onclick = () => this.toggle();
      el.querySelector(".mute").onclick = (e) => { this.video.muted = !this.video.muted; e.target.textContent = this.video.muted ? "🔇" : "🔊"; };
      this.range.oninput = () => this.seek(this.range.value / 1000 * this.outDur);
      this.stage.onclick = (e) => { if (e.target === this.canvas && !this.skipClick) this.toggle(); this.skipClick = false; };
      this.video.addEventListener("loadeddata", () => { this.loadingEl.classList.add("hidden"); this.draw(); });
      this.video.addEventListener("seeked", () => this.draw());
      this._loop = this._loop.bind(this);
      this.width = opts.width || 300;
    }

    setData(d) {
      const first = !this.d;
      this.d = d;
      if ("loudness" in d) this.setLoudness(d.loudness);
      const e = d.clip.edits || {};
      this.aspect = e.aspect || d.brand.aspect || "9:16";
      const ar = ASPECTS[this.aspect] || 9 / 16;
      const W = this.width, H = Math.round(W / ar);
      const maxH = this.opts.maxHeight || 10000;
      const scale = H > maxH ? maxH / H : 1;
      this.W = Math.round(W * scale); this.H = Math.round(H * scale);
      Object.assign(this.stage.style, { width: this.W + "px", height: this.H + "px" });
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      this.canvas.width = Math.round(this.W * dpr); this.canvas.height = Math.round(this.H * dpr);
      this.segs = d.segments; this.outDur = d.out_duration || 0;
      this.shots = d.shots || [];
      const kw = new Set(e.keywords_idx || []);
      this.words = d.out_words.map((w) => Object.assign({}, w, { kw: kw.has(w.i) }));
      const { b, st } = mergedStyle(this.styles, d.brand, e.captions);
      this.b = b; this.st = st;
      this.groups = chunk(this.words, st.words);
      this.headline = (e.headline ?? b.headline ?? true) ? (e.headline_text || d.clip.title || "") : "";
      this.broll = [];
      if (e.broll_enabled && d.plan.plan.broll) {
        (e.broll || []).filter((s) => s.enabled !== false).forEach((s) => {
          const iv = mapInterval(this.segs, s.s, s.e)[0];
          if (iv) this.broll.push({ spot: s, a: iv[0], b: iv[1], q: s.query || s.keyword });
        });
        this.broll.forEach((x) => this._loadBroll(x.q));
      }
      this.emojis = [];
      if (b.emoji && b.captions_enabled) {
        let last = -10;
        for (const w of this.words) {
          const k = w.w.toLowerCase().replace(/[^\w%'-]/g, "");
          const em = this.emojiMap[k];
          if (em && w.s - last >= 2.5 && this.emojis.length < 8) { this.emojis.push({ a: w.s, b: w.s + 1.2, em }); last = w.s; }
        }
      }
      this._styleStatic();
      // the proxy may be a kept piece of the video that starts at source time `off` (save-space projects)
      const px = d.proxy || { url: d.project.proxy, offset: 0 };
      if (first || px.url !== this.pxUrl) {
        this.pxUrl = px.url; this.off = px.offset || 0; this.video.src = px.url;
        this.vt = this.segs.length ? this.segs[0][0] : 0;
      }
      this.lastCapKey = null;
      if (this.video.readyState >= 2) { const t = this.outTime(); this.seek(Math.min(t, this.outDur)); }
      this.draw();
    }

    _loadBroll(q) {
      if (this.brollVids[q]) return;
      const v = document.createElement("video");
      v.muted = true; v.loop = true; v.playsInline = true; v.crossOrigin = "anonymous";
      this.brollVids[q] = v;
      fetch(`/api/broll/preview?keyword=${encodeURIComponent(q)}&aspect=${encodeURIComponent(this.aspect)}`)
        .then((r) => r.json()).then((j) => { if (j.url) { v.src = j.url; v.load(); } });
    }

    _styleStatic() {
      const { b, st } = this, k = this.W / 1080;
      const c = this.capEl;
      c.className = "cap" + (st.box ? " boxed" : "");
      c.style.top = b.caption_y + "%";
      c.style.fontFamily = `"${st.font}"`; c.style.fontWeight = st.weight;
      c.style.fontSize = st.size * k + "px"; c.style.color = st.color;
      c.style.textTransform = st.upper ? "uppercase" : "none";
      const ow = Math.max(0, st.outline_w) * k * 1.4;
      const sh = [];
      if (ow) for (let a = 0; a < 16; a++) sh.push(`${(Math.cos(a / 8 * Math.PI) * ow).toFixed(1)}px ${(Math.sin(a / 8 * Math.PI) * ow).toFixed(1)}px 0 ${st.outline}`);
      if (st.shadow) sh.push(`0 ${st.shadow * k * 2}px ${st.shadow * k * 3}px rgba(0,0,0,.6)`);
      if (st.anim === "glow") sh.push(`0 0 ${10 * k}px ${st.outline}`);
      c.style.textShadow = st.box ? "none" : sh.join(",");
      c.style.display = b.captions_enabled ? "" : "none";
      // headline
      const hd = this.headEl.firstElementChild;
      hd.textContent = this.headline; hd.style.background = b.headline_bg; hd.style.color = b.headline_color;
      // logo
      if (this.d.logo) {
        const L = this.logoEl, m = this.W * 0.04;
        L.src = this.d.logo; L.classList.remove("hidden");
        L.style.width = this.W * (b.logo_size || 14) / 100 + "px"; L.style.opacity = (b.logo_opacity || 90) / 100;
        L.style.top = L.style.bottom = L.style.left = L.style.right = "";
        const p = b.logo_pos || "top-right";
        L.style[p.startsWith("top") ? "top" : "bottom"] = m + "px";
        L.style[p.endsWith("left") ? "left" : "right"] = m + "px";
      } else this.logoEl.classList.add("hidden");
      this.wmEl.classList.toggle("hidden", !this.d.plan.plan.watermark);
    }

    get vt() { return this.video.currentTime + (this.off || 0); }  // source-video time
    set vt(t) { this.video.currentTime = Math.max(0, t - (this.off || 0)); }
    outTime() { return this.segs && this.segs.length ? mapTime(this.segs, this.vt) : 0; }
    seek(o) { if (!this.segs || !this.segs.length) return; this.vt = unmapTime(this.segs, Math.max(0, Math.min(this.outDur - 0.01, o))); this.draw(); }
    /* Quiet videos sound near-silent in the preview, so boost them toward the level the export evens them out to.
       Web Audio gain plus a limiter; set from the video's measured loudness (LUFS). */
    setLoudness(lufs) {
      this.gainDb = lufs == null ? 0 : Math.max(0, Math.min(18, -16 - lufs));
      if (this.gainNode) this.gainNode.gain.value = Math.pow(10, this.gainDb / 20);
    }
    _audioGraph() {
      if (this.gainNode || !this.gainDb) return;
      try {
        const AC = window.AudioContext || window.webkitAudioContext;
        const ac = window.__vorbixAC = window.__vorbixAC || new AC();
        if (ac.state === "suspended") ac.resume();
        const src = ac.createMediaElementSource(this.video);
        this.gainNode = ac.createGain(); this.gainNode.gain.value = Math.pow(10, this.gainDb / 20);
        const lim = ac.createDynamicsCompressor();
        lim.threshold.value = -3; lim.knee.value = 0; lim.ratio.value = 20; lim.attack.value = 0.003; lim.release.value = 0.1;
        src.connect(this.gainNode).connect(lim).connect(ac.destination);
      } catch (e) { /* no boost; plays at the original volume */ }
    }
    play() { if (!this.segs || !this.segs.length) return; this._audioGraph(); if (this.outTime() >= this.outDur - 0.05) this.seek(0); this.video.play(); this.big.classList.add("hidden"); this.el.querySelector(".pp").textContent = "❚❚"; requestAnimationFrame(this._loop); }
    pause() { this.video.pause(); this.big.classList.remove("hidden"); this.el.querySelector(".pp").textContent = "▶"; Object.values(this.brollVids).forEach((v) => v.pause()); }
    toggle() { this.video.paused ? this.play() : this.pause(); }
    destroy() { this.pause(); this.video.removeAttribute("src"); this.video.load(); this.dead = true; }

    _loop() {
      if (this.dead) return;
      const v = this.video, t = this.vt;
      if (!v.paused) {
        let idx = this.segs.findIndex(([s, e]) => t >= s - 0.05 && t < e - 0.03);
        if (idx < 0) {
          const nxt = this.segs.find(([s]) => s > t);
          if (nxt) this.vt = nxt[0];
          else { this.pause(); this.seek(0); if (this.opts.loop) this.play(); return; }
        }
      }
      this.draw();
      if (!v.paused) requestAnimationFrame(this._loop);
    }

    shotAt(t) { return this.shots.find((s) => t >= s.t0 - 0.01 && t < s.t1 + 0.01) || this.shots[this.shots.length - 1] || { layout: "fit", x: 0.5 }; }

    draw() {
      if (!this.d) return;
      const ctx = this.ctx, cw = this.canvas.width, ch = this.canvas.height, v = this.video;
      const o = this.outTime();
      this.range.value = this.outDur ? o / this.outDur * 1000 : 0;
      this.tm.textContent = `${fmt(o)} / ${fmt(this.outDur)}`;
      if (this.opts.onTime) this.opts.onTime(o, this.vt);
      ctx.fillStyle = "#000"; ctx.fillRect(0, 0, cw, ch);
      const br = this.broll.find((x) => o >= x.a && o <= x.b);
      const bv = br && this.brollVids[br.q];
      if (bv && bv.readyState >= 2) {
        if (!v.paused && bv.paused) { bv.currentTime = Math.max(0, o - br.a); bv.play(); }
        this._cover(bv, 0, 0, cw, ch);
      } else if (v.readyState >= 2) {
        Object.values(this.brollVids).forEach((x) => { if (!x.paused) x.pause(); });
        this._drawLayout(this.shotAt(this.vt), cw, ch);
      }
      this._captions(o);
      this.headEl.classList.toggle("hidden", !(this.headline && o < (parseFloat(this.b.headline_secs) || 3)));
    }

    _cover(src, x, y, w, h) {
      const sw = src.videoWidth, sh = src.videoHeight; if (!sw) return;
      const s = Math.max(w / sw, h / sh), dw = w / s, dh = h / s;
      this.ctx.drawImage(src, (sw - dw) / 2, (sh - dh) / 2, dw, dh, x, y, w, h);
    }

    _drawLayout(shot, cw, ch) {
      const ctx = this.ctx, v = this.video, vw = v.videoWidth, vh = v.videoHeight;
      const outAr = cw / ch;
      let lay = shot.layout;
      if (lay === "frame") {
        const srcAr = vw / vh, pl = panelLayout(shot, cw, ch);
        shot.panels.slice(0, 2).forEach((p, j) => {
          const r = frameRect(p, pl[j].ar, srcAr);
          ctx.drawImage(v, r[0] * vw, r[1] * vh, (r[2] - r[0]) * vw, (r[3] - r[1]) * vh, 0, pl[j].y, cw, pl[j].h);
        });
        if (pl.length > 1) { ctx.fillStyle = "rgba(0,0,0,.8)"; ctx.fillRect(0, pl[1].y - 2, cw, 4); }
        if (this.onFrameDraw) this.onFrameDraw(shot, pl, cw, ch);
        return;
      }
      if (this.aspect === "16:9" && vw / vh >= 1.7) lay = (this.d.clip.edits.layout === "fit") ? "fit" : "fill";
      if (lay === "fill") {
        const cropW = Math.min(vw, vh * outAr), cropH = cropW < vw ? vh : Math.min(vh, vw / outAr);
        const x = Math.max(0, Math.min(vw - cropW, shot.x * vw - cropW / 2));
        ctx.drawImage(v, x, (vh - cropH) / 2, cropW, cropH, 0, 0, cw, ch);
      } else if (lay === "split") {
        const hh = ch / 2, ar = cw / hh, fh = shot.fh || 0.3;
        let cropH = Math.min(vh, Math.max(vh * 0.4, fh * vh * 3.4));
        let cropW = Math.min(vw, cropH * ar); cropH = Math.min(cropH, cropW / ar);
        const cx = (p) => Math.max(0, Math.min(vw - cropW, p * vw - cropW / 2));
        const cy = (p) => Math.max(0, Math.min(vh - cropH, p * vh - cropH * 0.42));
        ctx.drawImage(v, cx(shot.x), cy(shot.y ?? 0.4), cropW, cropH, 0, 0, cw, hh);
        ctx.drawImage(v, cx(shot.x2 ?? shot.x), cy(shot.y2 ?? shot.y ?? 0.4), cropW, cropH, 0, hh, cw, ch - hh);
        ctx.fillStyle = "rgba(0,0,0,.8)"; ctx.fillRect(0, hh - 2, cw, 4);
      } else if (lay === "stream" && shot.cam && shot.game) {
        // streamer layout: facecam on top, gameplay below (rects are normalised source coordinates)
        const th = ch * (shot.top || 0.4);
        const draw = (r, y, h) => ctx.drawImage(v, r[0] * vw, r[1] * vh, (r[2] - r[0]) * vw, (r[3] - r[1]) * vh, 0, y, cw, h);
        draw(shot.cam, 0, th);
        draw(shot.game, th, ch - th);
        ctx.fillStyle = "rgba(0,0,0,.8)"; ctx.fillRect(0, th - 2, cw, 4);
      } else {
        ctx.save(); ctx.filter = "blur(18px) brightness(0.85)"; this._cover(v, -20, -20, cw + 40, ch + 40); ctx.restore();
        const s = Math.min(cw / vw, ch / vh), dw = vw * s, dh = vh * s;
        ctx.drawImage(v, 0, 0, vw, vh, (cw - dw) / 2, (ch - dh) / 2, dw, dh);
      }
    }

    _captions(o) {
      const { b, st } = this;
      if (!b.captions_enabled) return;
      let gi = this.groups.findIndex((g) => o >= this.words[g[0]].s - 0.02 && o <= this.words[g[g.length - 1]].e + 0.05);
      let wi = -1;
      if (gi >= 0) {
        const g = this.groups[gi];
        for (let k = 0; k < g.length; k++) if (o >= this.words[g[k]].s - 0.02) wi = k;
        if (wi < 0) wi = 0;
      }
      const key = gi + ":" + wi;
      if (key !== this.lastCapKey) {
        this.lastCapKey = key;
        if (gi < 0) this.capEl.innerHTML = "";
        else {
          const g = this.groups[gi], k = this.W / 1080;
          const html = g.map((j, m) => {
            const w = this.words[j];
            const esc = w.w.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
            let style = "";
            if (w.kw && b.keyword_highlight) style = `color:${b.keyword_color}`;
            if (st.anim !== "none" && m === wi) {
              if (st.anim === "highlight") style = `color:${st.highlight}`;
              if (st.anim === "pop" || st.anim === "reveal") style = `color:${st.highlight};transform:scale(1.12)`;
              if (st.anim === "box") style = `background:${st.highlight};border-radius:${10 * k}px;padding:0 ${10 * k}px;text-shadow:none`;
              if (st.anim === "glow") style = `color:${st.highlight};text-shadow:0 0 ${14 * k}px ${st.highlight},0 0 ${4 * k}px ${st.highlight}`;
            }
            if (st.anim === "reveal" && m > wi) style = "visibility:hidden";
            return `<span style="${style}">${esc}</span>`;
          }).join(" ");
          this.capEl.innerHTML = st.box ? `<div>${html}</div>` : html;
        }
      }
      const em = this.emojis.find((x) => o >= x.a && o <= x.b);
      if (em) {
        if (!this.emojiEl || this.emojiEl.dataset.a != em.a) {
          if (this.emojiEl) this.emojiEl.remove();
          this.emojiEl = document.createElement("div"); this.emojiEl.className = "emo"; this.emojiEl.dataset.a = em.a;
          this.emojiEl.textContent = em.em;
          this.emojiEl.style.top = `calc(${b.caption_y}% - ${st.size * this.W / 1080 * 0.6}px)`;
          this.stage.appendChild(this.emojiEl);
        }
      } else if (this.emojiEl) { this.emojiEl.remove(); this.emojiEl = null; }
    }
  }

  window.ClipPlayer = ClipPlayer;
  window.VX = { chunk, mapTime, unmapTime, mapInterval, fmt, mergedStyle, frameRect, panelLayout };
})();
