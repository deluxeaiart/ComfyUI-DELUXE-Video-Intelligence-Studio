// DELUXE Video Intelligence Studio page.
(() => {
  const API = "/api/deluxe_vi_studio/api";
  const $ = (id) => document.getElementById(id);
  const FIELDS = [["subject", "Subject"], ["action", "Action"], ["setting", "Setting"], ["camera", "Camera"],
    ["lighting", "Lighting"], ["objects", "Objects"], ["uncertain", "Uncertain"]];
  const TABS = [["shot", "Shot"], ["full", "Full analysis"], ["prompts", "Prompts"], ["story", "Storyboard"]];
  const NO_MODEL = "none";

  const st = { source: null, job: null, report: null, sel: 0, tab: "shot", poll: null, video: null, videoUrl: "", setup: null, follow: true };

  const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
  const clock = (t) => `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
  const clock1 = (t) => `${String(Math.floor(t / 60)).padStart(2, "0")}:${(t % 60).toFixed(1).padStart(4, "0")}`;
  const keep = (k, v) => { try { localStorage.setItem(k, v); } catch { /* storage may be blocked */ } };
  const recall = (k) => { try { return localStorage.getItem(k); } catch { return null; } };

  let toastTimer;
  function toast(msg) { const t = $("toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 1800); }
  function note(msg, cls = "") { const n = $("note"); n.textContent = msg; n.className = "note " + cls; }

  async function api(path, opt = {}) {
    const res = await fetch(API + path, opt);
    if (!res.ok) throw new Error((await res.text()).slice(0, 500) || `Request failed (${res.status})`);
    return res.json();
  }
  async function copy(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch { /* fall back */ }
    const t = el("textarea", { value: text }); t.style.cssText = "position:fixed;opacity:0"; document.body.append(t); t.select();
    const ok = document.execCommand("copy"); t.remove(); return ok;
  }

  // ------------------------------------------------------------------------------------------------ setup
  async function setup() {
    try { st.setup = await api("/setup"); } catch (e) { note("The studio could not reach ComfyUI: " + e.message, "bad"); st.setup = { models: [], videos: [], runs: [] }; }
    const sel = $("model");
    sel.replaceChildren(el("option", { value: NO_MODEL, textContent: "No model · cuts and pictures only" }));
    for (const m of st.setup.models) sel.append(el("option", { value: m.name, textContent: m.name + (m.likely ? "  ✓" : m.note ? "  ✗" : "") }));
    const saved = recall("dvi_model");
    const likely = st.setup.models.find((m) => m.likely);
    sel.value = [...sel.options].some((o) => o.value === saved) ? saved : likely ? likely.name : NO_MODEL;
    modelHint();
    const iv = $("inputvid");
    iv.replaceChildren(el("option", { value: "", textContent: "—" }), ...st.setup.videos.map((n) => el("option", { value: n, textContent: n })));
    renderRuns();
    const last = recall("dvi_job");
    if (last) openJob(last, true);
  }
  function modelHint() {
    const v = $("model").value, m = (st.setup?.models || []).find((x) => x.name === v), h = $("model-hint");
    h.className = "hint";
    if (v === NO_MODEL) h.textContent = "Without a model you get the cuts and one picture per shot.";
    else if (m?.note) { h.textContent = m.note; h.classList.add("warn"); }
    else if (!st.setup.models.length) { h.textContent = "No file found in models/text_encoders. Put a complete Qwen3-VL file there and reload."; h.classList.add("warn"); }
    else h.textContent = "✓ marks files that look like a Qwen3-VL vision model.";
    keep("dvi_model", v);
  }
  function renderRuns() {
    const runs = st.setup?.runs || [];
    $("runs-card").hidden = !runs.length;
    $("runs").replaceChildren(...runs.map((r) => {
      const b = el("button", { textContent: `${r.name} · ${r.shots} shots${r.state === "completed" ? "" : " · " + r.state}` });
      b.onclick = () => openJob(r.id);
      return b;
    }));
  }

  // --------------------------------------------------------------------------------------------- video source
  function setSource(src, previewUrl, facts) {
    st.source = src;
    $("drop-title").textContent = src.name;
    $("drop-sub").textContent = "Click to choose another video";
    $("facts").textContent = facts;
    $("go").disabled = false;
    note("");
    if (previewUrl) showPreview(previewUrl);
  }
  const factText = (v) => `${v.width}×${v.height} · ${+v.fps.toFixed(2)} fps · ${clock(v.duration)}`;
  function showPreview(url) {
    if (st.report) return;
    const main = $("main");
    main.replaceChildren(el("div", { className: "player" }, Object.assign(el("video", { controls: true, preload: "metadata" }), { src: url })));
  }

  function upload(file) {
    const ext = (file.name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
    if (![".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"].includes(ext)) { note("This file type is not supported. Use MP4, MOV, WEBM, MKV, AVI or M4V.", "bad"); return; }
    $("go").disabled = true;
    $("drop-title").textContent = file.name;
    const xhr = new XMLHttpRequest();
    xhr.open("POST", API + "/upload");
    xhr.setRequestHeader("X-File-Name", encodeURIComponent(file.name));
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) $("drop-sub").textContent = `Uploading… ${Math.round((100 * e.loaded) / e.total)}%`; };
    xhr.onerror = () => { $("drop-sub").textContent = "Upload failed"; note("The upload failed. Is ComfyUI still running?", "bad"); };
    xhr.onload = () => {
      if (xhr.status !== 200) { $("drop-sub").textContent = "Upload failed"; note(xhr.responseText.slice(0, 400), "bad"); return; }
      const d = JSON.parse(xhr.responseText);
      st.report = null;
      setSource({ kind: "upload", token: d.token, name: d.name }, URL.createObjectURL(file), factText(d.video));
    };
    xhr.send(file);
  }

  // ------------------------------------------------------------------------------------------------- analysis
  async function analyze() {
    if (!st.source) return;
    const settings = { mode: document.querySelector("input[name=mode]:checked").value, model: $("model").value,
      frames: +$("frames").value, sensitivity: +$("sens").value, max_shot: +$("maxshot").value, focus: $("focus").value };
    $("go").disabled = true;
    note("");
    try {
      const { job } = await api("/analyze", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source: st.source, settings }) });
      st.report = null; st.sel = 0;
      openJob(job);
    } catch (e) { note(e.message, "bad"); $("go").disabled = false; }
  }

  async function openJob(id, quiet) {
    try {
      st.job = id;
      const r = await api(`/jobs/${id}`);
      keep("dvi_job", id);
      st.report = r;
      sync(r);
      renderMain();
      poll();
    } catch (e) { if (!quiet) note(e.message, "bad"); st.job = null; }
  }
  function poll() {
    clearTimeout(st.poll);
    if (!st.report || !["queued", "running"].includes(st.report.state)) return;
    st.poll = setTimeout(async () => {
      try {
        const r = await api(`/jobs/${st.job}`);
        st.report = r; sync(r); updateLive();
      } catch (e) { note(e.message, "bad"); }
      poll();
    }, 1000);
  }
  function sync(r) {
    const busy = ["queued", "running"].includes(r.state);
    $("prog").hidden = !(busy || r.state === "interrupted" || r.state === "error");
    $("fill").style.width = `${Math.round(r.progress * 100)}%`;
    $("pct").textContent = `${Math.round(r.progress * 100)}%`;
    $("stage").textContent = r.stage;
    $("stop").textContent = busy ? "Stop" : "Continue";
    $("stop").hidden = !(busy || r.state === "interrupted" || r.state === "error");
    $("go").disabled = busy || !st.source;
    if (r.state === "error") note(r.stage, "bad");
    else if (r.state === "completed") { note(r.warnings?.length ? r.warnings.join("\n") : "Done.", r.warnings?.length ? "" : "ok"); $("prog").hidden = true; }
    chips(r);
  }
  function chips(r) {
    const c = $("chips");
    const described = r.shots.filter((s) => s.described).length;
    const state = r.state === "completed" ? (described ? ["ok", "● Analysis ready"] : ["warn", "● Cuts only"])
      : r.state === "error" ? ["bad", "● Error"] : r.state === "interrupted" ? ["warn", "● Stopped"] : ["warn", "● Working…"];
    c.replaceChildren(el("span", { className: "chip " + state[0], textContent: state[1] }),
      el("span", { className: "chip" }, el("b", { textContent: r.shots.length }), " shots"), el("span", { className: "chip" }, el("b", { textContent: r.cuts }), " cuts"),
      el("span", { className: "chip" }, "Mode ", el("b", { textContent: r.settings.mode })));
  }
  $("stop").onclick = async () => {
    const r = st.report; if (!r) return;
    try {
      if (["queued", "running"].includes(r.state)) await api(`/jobs/${st.job}/cancel`, { method: "POST" });
      else { await api(`/jobs/${st.job}/continue`, { method: "POST" }); r.state = "queued"; }
      poll();
    } catch (e) { note(e.message, "bad"); }
  };

  // ---------------------------------------------------------------------------------------------- main view
  const parts = {};
  function shotAt(t) {
    const s = st.report.shots;
    for (let i = 0; i < s.length; i++) if (t >= s[i].start - 1e-3 && t < s[i].end - 1e-3) return i;
    return Math.max(0, s.length - 1);
  }
  function select(i, seek) {
    const n = st.report.shots.length;
    st.sel = Math.max(0, Math.min(n - 1, i));
    if (seek && st.video) st.video.currentTime = st.report.shots[st.sel].start + 0.01;
    strip(); badge(); panel();
  }
  function badge() { if (parts.badge) parts.badge.textContent = `SHOT ${st.sel + 1} / ${st.report.shots.length}`; }
  function head() {
    if (!st.video || !parts.head || !st.report.shots.length) return;
    const a = st.report.shots[0].start, span = st.report.shots[st.report.shots.length - 1].end - a || 1;
    parts.head.style.left = `${Math.max(0, Math.min(100, ((st.video.currentTime - a) / span) * 100))}%`;
  }
  function strip() { parts.strip?.querySelectorAll(".shot").forEach((b, i) => b.setAttribute("aria-pressed", i === st.sel)); }

  function updateLive() {
    // re-draw only when something visible changed: more shots, more descriptions, or a new state
    const r = st.report, d = r.shots.filter((x) => x.described).length;
    if (!parts.strip || parts.count !== r.shots.length || parts.described !== d || parts.state !== r.state) renderMain();
  }

  function renderMain() {
    const r = st.report, main = $("main");
    for (const k of Object.keys(parts)) delete parts[k];
    if (!r || !r.shots.length) {
      if (r) main.replaceChildren(el("div", { className: "empty" }, el("b", { textContent: r.state === "error" ? "The analysis stopped" : "Working…" }), el("p", { textContent: r.stage })));
      return;
    }
    const described = r.shots.filter((s) => s.described).length;
    parts.described = described; parts.count = r.shots.length; parts.state = r.state;
    const v = r.video;
    const url = `${API}/jobs/${r.id}/video`;
    if (!st.video || st.videoUrl !== url) {
      st.video = el("video", { controls: true, preload: "metadata", src: url });
      st.videoUrl = url;
      st.video.addEventListener("timeupdate", () => { head(); const i = shotAt(st.video.currentTime); if (st.follow && i !== st.sel && !st.video.paused) select(i, false); });
      st.video.addEventListener("seeked", () => { head(); if (st.video.paused) { const i = shotAt(st.video.currentTime); if (i !== st.sel) select(i, false); } });
    }
    st.sel = Math.min(st.sel, r.shots.length - 1);
    const player = el("div", { className: "player" }, st.video, (parts.badge = el("div", { className: "badge" })));
    const stat = (a, b) => el("div", { className: "card stat" }, el("small", { textContent: a }), el("b", { textContent: b }));
    const end = r.shots[r.shots.length - 1].end;
    const stats = el("div", { className: "stats" }, stat("Length", clock(Math.round(end))), stat("Resolution", `${v.width}×${v.height}`),
      stat("Frame rate", `${+v.fps.toFixed(2)} fps`), stat("Cuts found", String(r.cuts)), stat("Described", `${described} / ${r.shots.length}`));
    const sp = (parts.strip = el("div", { className: "strip" }));
    r.shots.forEach((s, i) => {
      const b = el("button", { className: "shot", title: `Shot ${s.index}: ${clock1(s.start)}` },
        el("img", { src: `${API}/jobs/${r.id}/thumb/${s.thumb}`, alt: `Shot ${s.index}`, loading: "lazy", onerror: (e) => (e.target.style.display = "none") }),
        el("span", { className: "n", textContent: String(s.index).padStart(2, "0") }), el("em", { textContent: clock(s.start) }));
      b.style.flex = `${Math.max(0.2, s.end - s.start)} 1 0`;
      if ((s.uncertain || "").trim()) b.append(el("i", { className: "flag", title: "The model was unsure" }));
      b.onclick = () => select(i, true);
      sp.append(b);
    });
    const tl = el("div", { className: "card tl" }, el("h3", {}, el("span", { textContent: "Timeline" }), el("span", { textContent: "click a shot to jump" })),
      el("div", { className: "wrap" }, sp, (parts.head = el("div", { className: "head" }))));
    const tabs = (parts.tabs = el("div", { className: "tabs", role: "tablist" }));
    for (const [id, name] of TABS) {
      const b = el("button", { className: "tab", textContent: name }); b.dataset.tab = id; b.setAttribute("role", "tab");
      b.onclick = () => { st.tab = id; panel(); };
      tabs.append(b);
    }
    parts.body = el("div", { className: "body" });
    const ready = described > 0;
    const exp = (label, kind, cls = "") => {
      const b = el("button", { textContent: label, className: cls, disabled: kind !== "analysis" && kind !== "json" && !ready });
      b.onclick = async () => { try { const d = await api(`/jobs/${r.id}/export?kind=${kind}`); toast((await copy(d.text)) ? "Copied" : "Copy blocked"); } catch (e) { toast(e.message.slice(0, 80)); } };
      return b;
    };
    const dl = (label, kind) => { const b = el("button", { textContent: label }); b.onclick = () => { location.href = `${API}/jobs/${r.id}/export?kind=${kind}&download=1`; }; return b; };
    const foot = el("div", { className: "foot" }, el("span", { textContent: `● ${described} of ${r.shots.length} shots described` + (r.shots.some((s) => (s.uncertain || "").trim()) ? ` · ${r.shots.filter((s) => (s.uncertain || "").trim()).length} uncertain` : "") }),
      el("div", { className: "ex" }, exp("Copy storyboard", "storyboard", "p"), exp("Shot prompts", "prompts"), exp("Analysis", "analysis"), dl("Export JSON", "json"), dl("Export TXT", "analysis")));
    const warn = r.warnings?.length ? el("div", { className: "warnbox", textContent: r.warnings.join("\n") }) : null;
    main.replaceChildren(player, stats, tl, el("div", { className: "card panel" }, tabs, parts.body, ...(warn ? [warn] : []), foot));
    strip(); badge(); panel(); head();
  }

  function panel() {
    const r = st.report, body = parts.body;
    if (!body || !r) return;
    parts.tabs.querySelectorAll(".tab").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === st.tab));
    const y = body.scrollTop;
    body.replaceChildren();
    const described = r.shots.some((s) => s.described);
    if (st.tab === "shot") {
      const s = r.shots[st.sel];
      const edits = (r.edits || {})[s.key] || {};
      const boxes = {};
      body.append(el("div", { className: "hrow" }, el("h2", { textContent: `Shot ${s.index}` }),
        el("span", { className: "soft", textContent: `${clock1(s.start)} – ${clock1(s.end)} · ${(s.end - s.start).toFixed(1)} s${s.edited ? " · edited" : ""}` }),
        el("div", { className: "r" }, Object.assign(el("button", { textContent: "◀ Prev", disabled: st.sel === 0 }), { onclick: () => select(st.sel - 1, true) }),
          Object.assign(el("button", { textContent: "Next ▶", disabled: st.sel >= r.shots.length - 1 }), { onclick: () => select(st.sel + 1, true) }))));
      if (r.story) body.append(el("div", { className: "story" }, el("b", { textContent: "Story: " }), r.story));
      if (r.subjects) body.append(el("div", { className: "story" }, el("b", { textContent: "Subjects: " }), r.subjects.replaceAll(" | ", "\n")));
      if (!described) body.append(el("div", { className: "msg", textContent: r.state === "completed" ? "No descriptions: no vision model was used. Run the analysis again with a model." : "Descriptions appear here as the model works through the shots." }));
      else for (const [key, title] of FIELDS) {
        boxes[key] = el("textarea", { value: s[key] ?? "", rows: key === "action" ? 3 : 2 });
        body.append(el("div", { className: "f" + (key === "uncertain" ? " u" : "") }, el("label", { textContent: title }), boxes[key]));
      }
      if (described) {
        const msg = el("span", { className: "soft" });
        const saveB = el("button", { textContent: "Save corrections", className: "p" });
        saveB.onclick = async () => {
          const fields = {};
          for (const [k] of FIELDS) if (boxes[k].value !== (s[k] ?? "")) fields[k] = boxes[k].value;
          if (!Object.keys(fields).length) { msg.textContent = "Nothing changed."; return; }
          try { st.report = await api(`/jobs/${r.id}/edit`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: s.key, fields }) }); panel(); toast("Saved"); } catch (e) { msg.textContent = e.message; }
        };
        const undo = el("button", { textContent: "Undo corrections", disabled: !Object.keys(edits).length });
        undo.onclick = async () => { try { st.report = await api(`/jobs/${r.id}/edit`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: s.key, fields: {} }) }); panel(); } catch (e) { msg.textContent = e.message; } };
        body.append(el("div", { className: "hrow" }, saveB, undo, msg));
      }
    } else if (st.tab === "full") {
      body.append(described || r.shots.length ? el("pre", { textContent: fullText(r) }) : el("div", { className: "msg", textContent: "Nothing yet." }));
    } else if (st.tab === "prompts") {
      if (!described) body.append(el("div", { className: "msg", textContent: "Shot prompts need descriptions. Run the analysis with a vision model." }));
      r.shots.forEach((s) => {
        const p = ["subject", "action", "setting", "camera", "lighting"].map((k) => (s[k] || "").trim().replace(/\.$/, "")).filter(Boolean).map((x) => x + ".");
        const text = (p.length && r.style ? [...p, r.style.trim().replace(/\.$/, "") + "."] : p).join(" ");
        if (!text) return;
        const c = el("button", { textContent: "Copy" }); c.onclick = async () => toast((await copy(text)) ? "Copied" : "Copy blocked");
        body.append(el("div", { className: "pc" }, el("div", { className: "h" }, `Shot ${s.index} · ${clock1(s.start)}`, c), el("div", { textContent: text })));
      });
    } else {
      body.append(el("div", { className: "msg", textContent: described ? "Loading…" : "The storyboard text needs descriptions. Run the analysis with a vision model." }));
      if (described) api(`/jobs/${r.id}/export?kind=storyboard`).then((d) => { if (st.tab === "story") { body.replaceChildren(el("pre", { textContent: d.text })); } }).catch(() => {});
    }
    body.scrollTop = y;
  }
  function fullText(r) {
    const lines = [];
    if (r.story) lines.push("STORY", r.story, "");
    if (r.subjects) lines.push("SUBJECTS", r.subjects.replaceAll(" | ", "\n"), "");
    if (r.style) lines.push("STYLE", r.style, "");
    for (const s of r.shots) lines.push(`SHOT ${s.index}  ${clock1(s.start)} – ${clock1(s.end)}`, s.text || "Not described.", "");
    lines.push("Descriptions are automatic and can be wrong.");
    return lines.join("\n");
  }

  // ------------------------------------------------------------------------------------------------- wiring
  const drop = $("drop");
  drop.onclick = () => $("file").click();
  drop.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("file").click(); } };
  $("file").onchange = (e) => { if (e.target.files[0]) upload(e.target.files[0]); e.target.value = ""; };
  for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); });
  drop.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) upload(f); });
  $("inputvid").onchange = (e) => {
    const name = e.target.value; if (!name) return;
    const slash = name.lastIndexOf("/");
    const q = new URLSearchParams({ filename: name.slice(slash + 1), subfolder: slash >= 0 ? name.slice(0, slash) : "", type: "input" });
    st.report = null;
    setSource({ kind: "input", name }, `/api/view?${q}`, "From your ComfyUI input folder");
    $("drop-title").textContent = name.split("/").pop();
  };
  $("modes").addEventListener("change", () => document.querySelectorAll(".mode").forEach((m) => m.classList.toggle("on", m.querySelector("input").checked)));
  $("model").onchange = modelHint;
  $("go").onclick = analyze;
  document.addEventListener("keydown", (e) => {
    if (["TEXTAREA", "INPUT", "SELECT"].includes(e.target.tagName) || !st.video) return;
    if (e.code === "Space") { e.preventDefault(); st.video.paused ? st.video.play() : st.video.pause(); }
  });
  setup();
})();
