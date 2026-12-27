/* Airwave Log Web Hub — zero-dependency interactive spatiotemporal explorer */
(() => {
  "use strict";

  // Simplified offline vector coastlines covering UK, Ireland, Western Europe, and North Africa.
  // Format: arrays of [lon, lat] rings/polylines.
  const COASTLINES = [
    // Great Britain
    [
      [-5.6, 50.06], [-4.2, 50.25], [-2.5, 50.6], [-0.9, 50.76], [0.55, 50.9], [1.35, 51.12],
      [1.45, 51.38], [0.85, 51.55], [1.75, 52.45], [1.35, 52.95], [0.25, 52.92], [0.05, 53.58],
      [-0.7, 54.45], [-1.5, 55.1], [-2.1, 55.8], [-3.2, 56.05], [-2.5, 56.6], [-1.8, 57.65],
      [-3.1, 57.68], [-3.6, 58.65], [-5.1, 58.6], [-5.6, 57.5], [-4.8, 56.1], [-5.1, 55.0],
      [-3.5, 54.8], [-3.1, 53.4], [-4.3, 53.2], [-4.7, 52.0], [-5.2, 51.7], [-3.1, 51.45],
      [-4.9, 51.0], [-5.6, 50.06]
    ],
    // Ireland
    [
      [-9.8, 51.5], [-6.3, 52.15], [-6.1, 53.35], [-5.5, 54.6], [-6.6, 55.25],
      [-8.5, 54.9], [-10.0, 53.8], [-9.9, 52.4], [-9.8, 51.5]
    ],
    // Mainland Europe (France, Iberia, Benelux, Italy edge)
    [
      [4.2, 52.0], [2.5, 51.1], [1.85, 50.95], [1.6, 50.1], [-0.2, 49.45], [-1.9, 49.65],
      [-4.7, 48.4], [-2.3, 47.2], [-1.15, 45.6], [-1.75, 43.35], [-4.5, 43.4], [-8.8, 42.9],
      [-9.3, 39.0], [-8.9, 37.0], [-7.2, 37.1], [-5.9, 36.15], [-5.35, 36.13], [-4.4, 36.7],
      [-2.1, 36.75], [-0.5, 38.3], [0.2, 39.0], [1.9, 41.2], [3.2, 42.4], [3.1, 43.2],
      [5.4, 43.3], [7.5, 43.8], [9.5, 44.3], [12.3, 41.9], [14.0, 40.7], [16.5, 38.2],
      [18.5, 40.1], [15.5, 42.2], [12.5, 45.4], [14.2, 45.5], [16.5, 43.5]
    ],
    // North Africa (Morocco, Algeria, Tunisia)
    [
      [-13.0, 27.6], [-9.8, 30.4], [-9.3, 31.5], [-8.5, 33.2], [-7.6, 33.6], [-6.8, 34.0],
      [-6.0, 35.1], [-5.8, 35.8], [-5.3, 35.88], [-3.9, 35.25], [-2.2, 35.1], [-0.6, 35.7],
      [1.8, 36.5], [3.1, 36.78], [5.1, 36.8], [7.7, 36.9], [10.2, 36.85], [11.0, 36.9],
      [10.8, 34.8], [11.5, 33.2], [13.5, 32.8], [15.5, 32.3], [15.5, 27.6]
    ]
  ];

  const REGION_PRESETS = {
    overview: { centerLon: 1.5, centerLat: 42.2, zoom: 1.0 },
    uk: { centerLon: 0.65, centerLat: 51.18, zoom: 10.5 },
    europe: { centerLon: 2.5, centerLat: 45.5, zoom: 2.1 },
    morocco: { centerLon: -5.9, centerLat: 31.3, zoom: 6.2 },
  };

  const BAND_COLORS = {
    AIRBAND: "#e5a13e",
    MARINE: "#38b2ac",
    PMR446: "#d49b63",
    CB27: "#6aa0d4",
    HAM: "#6aa0d4",
    HF_VOLMET: "#e5a13e",
    OTHER: "#9aa6b2",
  };

  const state = {
    trips: [],
    transmissions: [],
    telemetry: [],
    timeline: { min_utc: null, max_utc: null, buckets: [] },
    selectedTxId: null,
    selectedTxDetail: null,
    filters: {
      q: "",
      trip_id: "ALL",
      band: "ALL",
      urgency: "ALL",
      starred: false,
      start_utc: null,
      end_utc: null,
      bboxEnabled: false,
    },
    showTelemetry: true,
    showTracks: true,
    showOsm: false,
    tileCache: new Map(),
    map: {
      centerLon: 1.5,
      centerLat: 42.2,
      zoom: 1.0,
      dragging: false,
      dragStartX: 0,
      dragStartY: 0,
      startLon: 0,
      startLat: 0,
    },
    hoveredItem: null,
    screenPins: [],
  };

  const ALLOWED_BANDS = new Set(["airband", "marine", "pmr", "cb", "ham", "ism", "other"]);
  const ALLOWED_URGENCIES = new Set(["normal", "watch", "emergency"]);
  const ENTITY_LABELS = { callsigns: "callsign", vessels: "vessel", mmsi: "mmsi", freqs: "freq" };
  let liveEventSource = null;
  let sseRefreshTimer = null;

  const el = (id) => document.getElementById(id);

  function bandBadgeClass(band) {
    const k = String(band || "other").toLowerCase();
    return `badge-${ALLOWED_BANDS.has(k) ? k : "other"}`;
  }

  function urgencyBadgeClass(urg) {
    const k = String(urg || "normal").toLowerCase();
    return `badge-${ALLOWED_URGENCIES.has(k) ? k : "normal"}`;
  }

  function stopAudio() {
    const audioEl = el("audio-el");
    if (!audioEl) return;
    audioEl.pause();
    audioEl.removeAttribute("src");
    audioEl.load();
    const btn = el("audio-play-btn");
    if (btn) btn.textContent = "Play";
    const timeEl = el("audio-time");
    if (timeEl) timeEl.textContent = "0:00";
  }

  function fmtFreq(freqHz) {
    return `${(freqHz / 1_000_000).toFixed(3)} MHz`;
  }

  function fmtTimeShort(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toISOString().replace("T", " ").slice(5, 19) + "Z";
  }

  function fmtDuration(secs) {
    if (!Number.isFinite(secs)) return "0:00";
    const s = Math.max(0, Math.floor(secs));
    const m = Math.floor(s / 60);
    return `${m}:${String(s % 60).padStart(2, "0")}`;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function highlightKeywords(text, keywords) {
    let html = escapeHtml(text);
    if (!Array.isArray(keywords)) return html;
    keywords.forEach((kw) => {
      const safe = kw.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const re = new RegExp(`(${safe})`, "gi");
      html = html.replace(re, '<mark class="kw-mark">$1</mark>');
    });
    return html;
  }

  function getMapBounds() {
    const canvas = el("rf-map-canvas");
    const w = canvas.clientWidth || 720;
    const h = canvas.clientHeight || 420;
    const degPerPx = 0.068 / state.map.zoom;
    const cosLat = Math.max(0.35, Math.cos((state.map.centerLat * Math.PI) / 180));
    const halfLon = (w * 0.5 * degPerPx) / cosLat;
    const halfLat = h * 0.5 * degPerPx;
    return {
      min_lon: state.map.centerLon - halfLon,
      max_lon: state.map.centerLon + halfLon,
      min_lat: state.map.centerLat - halfLat,
      max_lat: state.map.centerLat + halfLat,
    };
  }

  function project(lon, lat, w, h) {
    const degPerPx = 0.068 / state.map.zoom;
    const cosLat = Math.max(0.35, Math.cos((state.map.centerLat * Math.PI) / 180));
    const x = w * 0.5 + ((lon - state.map.centerLon) * cosLat) / degPerPx;
    const y = h * 0.5 - (lat - state.map.centerLat) / degPerPx;
    return [x, y];
  }

  function unproject(x, y, w, h) {
    const degPerPx = 0.068 / state.map.zoom;
    const cosLat = Math.max(0.35, Math.cos((state.map.centerLat * Math.PI) / 180));
    const lon = state.map.centerLon + ((x - w * 0.5) * degPerPx) / cosLat;
    const lat = state.map.centerLat - (y - h * 0.5) * degPerPx;
    return [lon, lat];
  }

  function buildQueryParams(includeTime = true, includeBbox = true) {
    const p = new URLSearchParams();
    if (state.filters.q.trim()) p.set("q", state.filters.q.trim());
    if (state.filters.trip_id !== "ALL") p.set("trip_id", state.filters.trip_id);
    if (state.filters.band !== "ALL") p.set("band", state.filters.band);
    if (state.filters.urgency !== "ALL") p.set("urgency", state.filters.urgency);
    if (state.filters.starred) p.set("starred", "true");
    if (includeTime && state.filters.start_utc) p.set("start_utc", state.filters.start_utc);
    if (includeTime && state.filters.end_utc) p.set("end_utc", state.filters.end_utc);
    if (includeBbox && state.filters.bboxEnabled) {
      const b = getMapBounds();
      p.set("min_lat", b.min_lat.toFixed(4));
      p.set("max_lat", b.max_lat.toFixed(4));
      p.set("min_lon", b.min_lon.toFixed(4));
      p.set("max_lon", b.max_lon.toFixed(4));
    }
    return p;
  }

  function updateExportLinks() {
    const q = buildQueryParams(true, true).toString();
    const suffix = q ? `?${q}` : "";
    el("export-geojson").href = `/api/v1/export/geojson${suffix}`;
    el("export-gpx").href = `/api/v1/export/gpx${suffix}`;
    el("export-csv").href = `/api/v1/export/csv${suffix}`;
  }

  async function fetchJson(url, opts) {
    const res = await fetch(url, opts);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async function loadSyncStatus() {
    try {
      const data = await fetchJson("/api/v1/sync/status");
      el("sync-status").classList.remove("offline");
      el("sync-label").textContent = `${data.counts.transmissions} logs · ${data.capabilities.fts5 ? "FTS5" : "SQL"}`;
    } catch {
      try {
        await fetchJson("/api/v1/health");
        el("sync-status").classList.remove("offline");
        el("sync-label").textContent = "Online · Auth";
      } catch {
        el("sync-status").classList.add("offline");
        el("sync-label").textContent = "Offline";
      }
    }
  }

  async function loadTrips() {
    const data = await fetchJson("/api/v1/trips");
    state.trips = data.items || [];
    const sel = el("trip-select");
    const prev = sel.value;
    sel.innerHTML = '<option value="ALL">All Trips</option>';
    state.trips.forEach((tr) => {
      const opt = document.createElement("option");
      opt.value = tr.id;
      opt.textContent = `${tr.name} (${tr.transmission_count})`;
      sel.appendChild(opt);
    });
    if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
  }

  async function loadData(refreshTimeline = true) {
    try {
      const txParams = buildQueryParams(true, true).toString();
      const telParams = new URLSearchParams();
      if (state.filters.trip_id !== "ALL") telParams.set("trip_id", state.filters.trip_id);
      if (state.filters.start_utc) telParams.set("start_utc", state.filters.start_utc);
      if (state.filters.end_utc) telParams.set("end_utc", state.filters.end_utc);

      const tasks = [
        fetchJson(`/api/v1/transmissions?${txParams}`),
        fetchJson(`/api/v1/telemetry?${telParams.toString()}`),
      ];
      if (refreshTimeline) {
        const tlParams = buildQueryParams(false, true).toString();
        tasks.push(fetchJson(`/api/v1/transmissions/timeline?buckets=36&${tlParams}`));
      }

      const results = await Promise.all(tasks);
      state.transmissions = results[0].items || [];
      state.telemetry = results[1].items || [];
      if (refreshTimeline && results[2]) {
        state.timeline = results[2];
        renderTimeline();
      }

      el("result-count").textContent = String(results[0].total ?? state.transmissions.length);
      updateActiveFilterHint();
      updateExportLinks();
      renderFeed();
      drawMap();
    } catch (err) {
      el("feed-list").innerHTML = `<div class="empty-state">Failed to load data: ${escapeHtml(err.message)}</div>`;
    }
  }

  function updateActiveFilterHint() {
    const active =
      state.filters.q.trim() ||
      state.filters.trip_id !== "ALL" ||
      state.filters.band !== "ALL" ||
      state.filters.urgency !== "ALL" ||
      state.filters.starred ||
      state.filters.start_utc ||
      state.filters.end_utc ||
      state.filters.bboxEnabled;
    el("reset-filters-btn").classList.toggle("hidden", !active);
    el("timeline-clear-btn").classList.toggle("hidden", !(state.filters.start_utc || state.filters.end_utc));
    const hints = [];
    if (state.filters.bboxEnabled) hints.push("map bounds");
    if (state.filters.start_utc || state.filters.end_utc) hints.push("time slice");
    if (state.filters.q.trim()) hints.push(`"${state.filters.q.trim()}"`);
    el("active-filter-hint").textContent = hints.length ? `· filtered by ${hints.join(", ")}` : "";
  }

  function renderTimeline() {
    const container = el("timeline-bars");
    const buckets = state.timeline.buckets || [];
    if (!buckets.length) {
      container.innerHTML = "";
      el("timeline-range-label").textContent = "No activity";
      el("timeline-selection").style.left = "0%";
      el("timeline-selection").style.width = "100%";
      return;
    }

    const maxCount = Math.max(1, ...buckets.map((b) => b.count));
    const sPct = Number(el("range-start").value);
    const ePct = Number(el("range-end").value);

    container.innerHTML = "";
    buckets.forEach((b, idx) => {
      const div = document.createElement("div");
      const posPct = ((idx + 0.5) / buckets.length) * 100;
      const inWindow = posPct >= sPct && posPct <= ePct;
      div.className = "t-bar";
      if (b.emergency > 0) div.classList.add("emergency");
      else if (b.watch > 0) div.classList.add("watch");
      if (!inWindow) div.classList.add("dim");
      const hPct = b.count === 0 ? 5 : Math.max(14, Math.round((b.count / maxCount) * 100));
      div.style.height = `${hPct}%`;
      div.title = `${fmtTimeShort(b.start_utc)}: ${b.count} tx`;
      container.appendChild(div);
    });

    const sel = el("timeline-selection");
    sel.style.left = `${sPct}%`;
    sel.style.width = `${Math.max(2, ePct - sPct)}%`;

    if (state.filters.start_utc || state.filters.end_utc) {
      el("timeline-range-label").textContent =
        `${fmtTimeShort(state.filters.start_utc || state.timeline.min_utc)} → ${fmtTimeShort(state.filters.end_utc || state.timeline.max_utc)}`;
    } else {
      el("timeline-range-label").textContent =
        `${fmtTimeShort(state.timeline.min_utc)} → ${fmtTimeShort(state.timeline.max_utc)}`;
    }
  }

  function renderFeed() {
    const list = el("feed-list");
    if (!state.transmissions.length) {
      list.innerHTML = '<div class="empty-state">No transmissions match the current filters.</div>';
      return;
    }

    const seenThreads = new Set();
    list.innerHTML = "";
    state.transmissions.forEach((tx) => {
      const isGrouped = seenThreads.has(tx.thread_id);
      seenThreads.add(tx.thread_id);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `tx-card${isGrouped ? " grouped" : ""}${tx.id === state.selectedTxId ? " selected" : ""}`;
      btn.setAttribute("role", "listitem");

      const bandCls = bandBadgeClass(tx.band);
      const urgCls = urgencyBadgeClass(tx.urgency);
      const coordStr = tx.lat != null && tx.lon != null ? `${tx.lat.toFixed(3)}, ${tx.lon.toFixed(3)}` : "No GPS";
      const starMark = tx.starred ? "★ " : "";

      btn.innerHTML = `
        <div class="tx-top">
          <span class="tx-freq">${starMark}${fmtFreq(tx.freq_hz)}</span>
          <span class="badge ${bandCls}">${escapeHtml(tx.band)}</span>
          ${tx.urgency !== "NORMAL" ? `<span class="badge ${urgCls}">${escapeHtml(tx.urgency)}</span>` : ""}
          <span class="tx-label">${escapeHtml(tx.channel_label)}</span>
          <span class="tx-time">${fmtTimeShort(tx.started_utc)}</span>
        </div>
        <p class="tx-transcript">${highlightKeywords(tx.transcript, tx.keywords)}</p>
        <div class="tx-footer">
          <span>${escapeHtml(tx.modulation)}</span>
          <span>RSSI ${tx.rssi_db != null ? tx.rssi_db.toFixed(1) : "—"} dB</span>
          <span>SNR ${tx.snr_db != null ? tx.snr_db.toFixed(1) : "—"} dB</span>
          <span>${coordStr}</span>
          ${tx.audio_url ? "<span>♪ Audio</span>" : ""}
        </div>
      `;
      btn.addEventListener("click", () => selectTransmission(tx.id));
      list.appendChild(btn);
    });
  }

  function renderWaveform(seed) {
    const wf = el("waveform");
    wf.innerHTML = "";
    for (let i = 0; i < 36; i++) {
      const bar = document.createElement("span");
      const v = 22 + Math.abs(Math.sin(i * 0.65 + seed) * Math.cos(i * 0.27)) * 74;
      bar.style.height = `${Math.round(v)}%`;
      wf.appendChild(bar);
    }
  }

  async function selectTransmission(txId) {
    state.selectedTxId = txId;
    renderFeed();
    drawMap();

    const detail = await fetchJson(`/api/v1/transmissions/${txId}`);
    state.selectedTxDetail = detail;

    const insp = el("inspector");
    insp.classList.remove("hidden");
    el("insp-freq").textContent = `${fmtFreq(detail.freq_hz)} · ${detail.channel_label}`;

    const bandEl = el("insp-band");
    bandEl.textContent = detail.band;
    bandEl.className = `badge ${bandBadgeClass(detail.band)}`;

    const urgEl = el("insp-urgency");
    urgEl.textContent = detail.urgency;
    urgEl.className = `badge ${urgencyBadgeClass(detail.urgency)}`;

    el("insp-meta").textContent =
      `${fmtTimeShort(detail.started_utc)} · ${detail.modulation} · RSSI ${detail.rssi_db ?? "—"} dB · ` +
      `GPS ${detail.lat != null ? `${detail.lat.toFixed(4)}, ${detail.lon.toFixed(4)}` : "—"}`;
    el("insp-transcript").innerHTML = highlightKeywords(detail.transcript, detail.keywords);
    el("insp-star-btn").textContent = detail.starred ? "★" : "☆";
    el("insp-notes-input").value = detail.notes || "";

    // Entities & keywords tags
    const tagsEl = el("insp-tags");
    tagsEl.innerHTML = "";
    Object.entries(detail.entities || {}).forEach(([k, vals]) => {
      const label = ENTITY_LABELS[k] || k;
      (Array.isArray(vals) ? vals : []).forEach((v) => {
        const span = document.createElement("span");
        span.className = "badge";
        span.textContent = `${label}: ${v}`;
        tagsEl.appendChild(span);
      });
    });

    // Audio player
    const audioEl = el("audio-el");
    const variantSel = el("audio-variant");
    const hasAudio = detail.has_denoised_audio || detail.has_raw_audio;
    el("audio-bar").classList.toggle("hidden", !hasAudio);
    if (hasAudio) {
      variantSel.value = detail.has_denoised_audio ? "denoised" : "raw";
      audioEl.src = `/api/v1/transmissions/${detail.id}/audio?variant=${variantSel.value}`;
      el("audio-play-btn").textContent = "Play";
      el("audio-time").textContent = "0:00";
      renderWaveform(detail.id);
    } else {
      stopAudio();
    }

    // Correlated telemetry
    const telUl = el("insp-telemetry");
    const corr = detail.correlated_telemetry || [];
    if (!corr.length) {
      telUl.innerHTML = '<li class="muted">No targets within ±5 min</li>';
    } else {
      telUl.innerHTML = corr
        .map((t) => `<li>${escapeHtml(t.source)} · ${escapeHtml(t.callsign_or_name || t.target_id)}</li>`)
        .join("");
    }

    el("insp-status-msg").classList.add("hidden");

    // RSSI proximity / approach sparkline (+/- 5 kHz)
    const sparkEl = el("insp-rssi-spark");
    try {
      const trend = await fetchJson(`/api/v1/transmissions/${detail.id}/rssi-trend`);
      const pts = trend.points || [];
      if (pts.length < 2) {
        sparkEl.textContent = pts.length === 1 ? `${Number(pts[0].rssi_db).toFixed(1)} dB (single hit)` : "No RSSI samples";
      } else {
        const vals = pts.map((p) => Number(p.rssi_db));
        const minV = Math.min(...vals);
        const maxV = Math.max(...vals);
        const span = Math.max(1, maxV - minV);
        const coords = pts.map((p, idx) => {
          const x = (idx / (pts.length - 1)) * 180;
          const y = 24 - ((Number(p.rssi_db) - minV) / span) * 20;
          return `${x.toFixed(1)},${y.toFixed(1)}`;
        }).join(" ");
        const lastDb = vals[vals.length - 1];
        const delta = lastDb - vals[0];
        const arrow = delta > 1 ? "↗" : delta < -1 ? "↘" : "→";
        sparkEl.innerHTML = `<svg viewBox="0 0 180 28" preserveAspectRatio="none"><polyline fill="none" stroke="#38b2ac" stroke-width="1.8" points="${coords}" /></svg><span>${minV.toFixed(0)} → ${lastDb.toFixed(0)} dB ${arrow} (${pts.length} hits)</span>`;
      }
    } catch {
      sparkEl.textContent = "—";
    }
  }

  function drawMap() {
    const canvas = el("rf-map-canvas");
    const wrap = el("map-wrap");
    const dpr = window.devicePixelRatio || 1;
    const w = wrap.clientWidth || 720;
    const h = wrap.clientHeight || 420;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
    }

    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // Sea background
    ctx.fillStyle = "#0b1117";
    ctx.fillRect(0, 0, w, h);

    // Subtle graticule lines (lat/lon reference)
    ctx.strokeStyle = "rgba(130, 150, 175, 0.08)";
    ctx.lineWidth = 1;
    const step = state.map.zoom >= 5 ? 1 : state.map.zoom >= 2 ? 2 : 5;
    const bounds = getMapBounds();
    const startLon = Math.floor(bounds.min_lon / step) * step;
    const startLat = Math.floor(bounds.min_lat / step) * step;
    for (let lon = startLon; lon <= bounds.max_lon + step; lon += step) {
      const [x] = project(lon, state.map.centerLat, w, h);
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }
    for (let lat = startLat; lat <= bounds.max_lat + step; lat += step) {
      const [, y] = project(state.map.centerLon, lat, w, h);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }

    // Optional OSM dark-muted tile underlay (OFF by default for 100% offline use)
    if (state.showOsm) {
      const osmZoom = Math.max(3, Math.min(12, Math.round(state.map.zoom + 3)));
      const n = Math.pow(2, osmZoom);
      const b = getMapBounds();
      const lon2x = (lon) => Math.floor(((lon + 180) / 360) * n);
      const lat2y = (lat) => {
        const rad = (Math.max(-85, Math.min(85, lat)) * Math.PI) / 180;
        return Math.floor(((1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2) * n);
      };
      const tile2lon = (tx) => (tx / n) * 360 - 180;
      const tile2lat = (ty) => {
        const m = Math.PI - (2 * Math.PI * ty) / n;
        return (180 / Math.PI) * Math.atan(0.5 * (Math.exp(m) - Math.exp(-m)));
      };
      const minX = Math.max(0, lon2x(b.min_lon));
      const maxX = Math.min(n - 1, lon2x(b.max_lon));
      const minY = Math.max(0, lat2y(b.max_lat));
      const maxY = Math.min(n - 1, lat2y(b.min_lat));
      if ((maxX - minX + 1) * (maxY - minY + 1) <= 36) {
        ctx.save();
        ctx.filter = "invert(0.92) hue-rotate(180deg) brightness(0.72) contrast(0.9)";
        for (let tx = minX; tx <= maxX; tx++) {
          for (let ty = minY; ty <= maxY; ty++) {
            const key = `${osmZoom}/${tx}/${ty}`;
            let img = state.tileCache.get(key);
            if (!img) {
              img = new Image();
              img.crossOrigin = "anonymous";
              img.onload = () => drawMap();
              img.src = `https://tile.openstreetmap.org/${key}.png`;
              state.tileCache.set(key, img);
            }
            if (img.complete && img.naturalWidth > 0) {
              const [x0, y0] = project(tile2lon(tx), tile2lat(ty), w, h);
              const [x1, y1] = project(tile2lon(tx + 1), tile2lat(ty + 1), w, h);
              ctx.drawImage(img, x0, y0, Math.max(1, x1 - x0), Math.max(1, y1 - y0));
            }
          }
        }
        ctx.restore();
      }
    }

    // Coastlines / Landmasses
    ctx.fillStyle = state.showOsm ? "rgba(23, 32, 42, 0.25)" : "#17202a";
    ctx.strokeStyle = "#324354";
    ctx.lineWidth = 1.2;
    COASTLINES.forEach((ring) => {
      ctx.beginPath();
      ring.forEach(([lon, lat], idx) => {
        const [x, y] = project(lon, lat, w, h);
        if (idx === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.fill();
      ctx.stroke();
    });

    // Regional labels
    ctx.fillStyle = "rgba(154, 166, 178, 0.35)";
    ctx.font = '10px "JetBrains Mono", monospace';
    [
      ["UK", -1.6, 52.8],
      ["FRANCE", 2.1, 46.7],
      ["SPAIN", -3.9, 40.1],
      ["MOROCCO", -6.2, 31.8],
      ["GIBRALTAR", -5.3, 36.15],
    ].forEach(([lbl, lon, lat]) => {
      const [x, y] = project(lon, lat, w, h);
      if (x > -40 && x < w + 40 && y > -20 && y < h + 20) {
        ctx.fillText(lbl, x, y);
      }
    });

    // GPS drive tracks
    if (state.showTracks) {
      state.trips.forEach((tr) => {
        if (state.filters.trip_id !== "ALL" && tr.id !== state.filters.trip_id) return;
        const pts = tr.track_points || [];
        if (pts.length < 2) return;
        ctx.save();
        ctx.strokeStyle = "#d49b63";
        ctx.lineWidth = 2;
        ctx.setLineDash([5, 4]);
        ctx.beginPath();
        pts.forEach((p, idx) => {
          const [x, y] = project(p.lon, p.lat, w, h);
          if (idx === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        });
        ctx.stroke();
        ctx.restore();
      });
    }

    // Telemetry targets
    state.screenPins = [];
    if (state.showTelemetry) {
      state.telemetry.forEach((tp) => {
        if (tp.lat == null || tp.lon == null) return;
        const [x, y] = project(tp.lon, tp.lat, w, h);
        if (x < -20 || x > w + 20 || y < -20 || y > h + 20) return;

        ctx.save();
        ctx.translate(x, y);
        ctx.fillStyle = tp.source === "AIS" ? "#38b2ac" : tp.source === "ADSB" ? "#e5a13e" : "#c9d4df";
        ctx.strokeStyle = "#0b1117";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(0, -6);
        ctx.lineTo(5, 4);
        ctx.lineTo(-5, 4);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
        ctx.restore();

        state.screenPins.push({ kind: "telemetry", item: tp, x, y, r: 9 });
      });
    }

    // RF Transmission Pins
    state.transmissions.forEach((tx) => {
      if (tx.lat == null || tx.lon == null) return;
      const [x, y] = project(tx.lon, tx.lat, w, h);
      if (x < -30 || x > w + 30 || y < -30 || y > h + 30) return;

      const isSelected = tx.id === state.selectedTxId;
      const isEmerg = tx.urgency === "EMERGENCY";
      const color = isEmerg ? "#e05252" : (BAND_COLORS[tx.band] || "#9aa6b2");
      const rssiStrength = tx.rssi_db != null ? Math.max(0.2, Math.min(1, (tx.rssi_db + 90) / 50)) : 0.5;
      const ringR = 10 + rssiStrength * 14;

      // Signal strength ring
      ctx.beginPath();
      ctx.arc(x, y, isSelected ? ringR + 5 : ringR, 0, Math.PI * 2);
      ctx.fillStyle = isEmerg ? "rgba(224, 82, 82, 0.16)" : "rgba(229, 161, 62, 0.08)";
      ctx.fill();
      if (isSelected || isEmerg) {
        ctx.strokeStyle = color;
        ctx.lineWidth = isSelected ? 1.8 : 1.0;
        ctx.stroke();
      }

      // Core pin
      ctx.beginPath();
      ctx.arc(x, y, isSelected ? 6.5 : 5, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.strokeStyle = "#0b1117";
      ctx.lineWidth = 1.4;
      ctx.stroke();

      state.screenPins.push({ kind: "tx", item: tx, x, y, r: 12 });
    });
    updateCoordsBadge();
  }

  function applyTimelineRange() {
    const sEl = el("range-start");
    const eEl = el("range-end");
    let sVal = Number(sEl.value);
    let eVal = Number(eEl.value);
    if (sVal > eVal - 3) {
      if (this === sEl) sVal = Math.max(0, eVal - 3);
      else eVal = Math.min(100, sVal + 3);
      sEl.value = String(sVal);
      eEl.value = String(eVal);
    }

    const { min_utc, max_utc } = state.timeline;
    if (min_utc && max_utc) {
      if (sVal === 0 && eVal === 100) {
        state.filters.start_utc = null;
        state.filters.end_utc = null;
      } else {
        const minMs = new Date(min_utc).getTime();
        const maxMs = new Date(max_utc).getTime();
        const span = Math.max(60000, maxMs - minMs);
        state.filters.start_utc = new Date(minMs + (sVal / 100) * span).toISOString().replace(".000Z", "Z");
        state.filters.end_utc = new Date(minMs + (eVal / 100) * span).toISOString().replace(".000Z", "Z");
      }
    }
    renderTimeline();
    loadData(false);
  }

  async function openDigest() {
    const tripId = state.filters.trip_id !== "ALL"
      ? state.filters.trip_id
      : (state.trips[0]?.id || null);
    const modal = el("digest-modal");
    const body = el("digest-body");
    modal.classList.remove("hidden");

    if (!tripId) {
      body.innerHTML = '<p class="muted">No trips available yet.</p>';
      return;
    }

    const d = await fetchJson(`/api/v1/trips/${encodeURIComponent(tripId)}/digest`);
    el("digest-title").textContent = `Digest · ${d.trip.name}`;
    const highlightsHtml = (d.highlights || [])
      .map(
        (h) => `<div class="digest-highlight ${h.urgency === "WATCH" ? "watch" : ""}">
          <strong>${h.freq_mhz.toFixed(3)} MHz · ${escapeHtml(h.urgency)}</strong> — ${escapeHtml(h.transcript)}
        </div>`
      )
      .join("");
    const bandEntries = Object.entries(d.by_band || {}).sort((a, b) => b[1] - a[1]);
    const maxBand = Math.max(1, ...bandEntries.map(([, c]) => c));
    const bandBarsHtml = bandEntries.map(([b, c]) => {
      const pct = Math.round((c / maxBand) * 100);
      return `<div class="band-bar-row"><span>${escapeHtml(b)}</span><div class="band-bar-track"><div class="band-bar-fill" style="width:${pct}%"></div></div><span>${c}</span></div>`;
    }).join("");
    body.innerHTML = `
      <p class="digest-summary">${escapeHtml(d.summary)}</p>
      <div class="digest-grid">
        <div class="digest-stat"><strong>${d.total_transmissions}</strong><span>Transmissions</span></div>
        <div class="digest-stat"><strong>${d.by_urgency.EMERGENCY || 0}</strong><span>Emergency</span></div>
        <div class="digest-stat"><strong>${d.rfi_masks_stored}</strong><span>RFI Masks</span></div>
      </div>
      ${bandBarsHtml ? `<h3>Activity by Band</h3><div class="band-bars">${bandBarsHtml}</div>` : ""}
      <h3>Key Alerts &amp; Watch Events</h3>
      ${highlightsHtml || '<p class="muted">No emergency or watch events in this session.</p>'}
    `;
  }

  function wireEvents() {
    el("search-form").addEventListener("submit", (e) => {
      e.preventDefault();
      state.filters.q = el("search-input").value;
      loadData(true);
    });
    el("search-input").addEventListener("input", () => {
      if (!el("search-input").value.trim() && state.filters.q) {
        state.filters.q = "";
        loadData(true);
      }
    });

    el("trip-select").addEventListener("change", (e) => {
      state.filters.trip_id = e.target.value;
      if (e.target.value === "trip-uk-channel-home") {
        Object.assign(state.map, REGION_PRESETS.uk);
      } else if (e.target.value === "trip-morocco-atlas-2026") {
        Object.assign(state.map, REGION_PRESETS.morocco);
      }
      el("range-start").value = "0";
      el("range-end").value = "100";
      state.filters.start_utc = null;
      state.filters.end_utc = null;
      loadData(true);
    });

    el("band-select").addEventListener("change", (e) => {
      state.filters.band = e.target.value;
      loadData(true);
    });

    el("urgency-select").addEventListener("change", (e) => {
      state.filters.urgency = e.target.value;
      loadData(true);
    });

    el("starred-toggle").addEventListener("click", (e) => {
      state.filters.starred = !state.filters.starred;
      e.target.classList.toggle("active", state.filters.starred);
      loadData(true);
    });

    el("reset-filters-btn").addEventListener("click", () => {
      state.filters = {
        q: "", trip_id: "ALL", band: "ALL", urgency: "ALL",
        starred: false, start_utc: null, end_utc: null, bboxEnabled: false,
      };
      el("search-input").value = "";
      el("trip-select").value = "ALL";
      el("band-select").value = "ALL";
      el("urgency-select").value = "ALL";
      el("starred-toggle").classList.remove("active");
      el("bbox-filter-toggle").checked = false;
      el("range-start").value = "0";
      el("range-end").value = "100";
      loadData(true);
    });

    el("timeline-clear-btn").addEventListener("click", () => {
      el("range-start").value = "0";
      el("range-end").value = "100";
      state.filters.start_utc = null;
      state.filters.end_utc = null;
      renderTimeline();
      loadData(false);
    });

    el("range-start").addEventListener("input", applyTimelineRange);
    el("range-end").addEventListener("input", applyTimelineRange);

    el("bbox-filter-toggle").addEventListener("change", (e) => {
      state.filters.bboxEnabled = e.target.checked;
      loadData(true);
    });
    el("telemetry-toggle").addEventListener("change", (e) => {
      state.showTelemetry = e.target.checked;
      drawMap();
    });
    el("tracks-toggle").addEventListener("change", (e) => {
      state.showTracks = e.target.checked;
      drawMap();
    });

    document.querySelectorAll("[data-region]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const preset = REGION_PRESETS[btn.dataset.region];
        if (!preset) return;
        Object.assign(state.map, preset);
        if (state.filters.bboxEnabled) loadData(true);
        else drawMap();
      });
    });

    el("zoom-in-btn").addEventListener("click", () => {
      state.map.zoom = Math.min(40, state.map.zoom * 1.45);
      if (state.filters.bboxEnabled) loadData(true);
      else drawMap();
    });
    el("zoom-out-btn").addEventListener("click", () => {
      state.map.zoom = Math.max(0.6, state.map.zoom / 1.45);
      if (state.filters.bboxEnabled) loadData(true);
      else drawMap();
    });

    // Export dropdown
    el("export-btn").addEventListener("click", (e) => {
      e.stopPropagation();
      const menu = el("export-menu");
      const open = menu.classList.toggle("hidden");
      el("export-btn").setAttribute("aria-expanded", String(!open));
    });
    document.addEventListener("click", () => {
      el("export-menu").classList.add("hidden");
      el("export-btn").setAttribute("aria-expanded", "false");
    });

    // OSM tile overlay toggle
    el("osm-toggle").addEventListener("change", (e) => {
      state.showOsm = e.target.checked;
      drawMap();
    });

    // Rigs & RFI modal
    el("rigs-btn").addEventListener("click", openRigsModal);
    el("rigs-close").addEventListener("click", () => el("rigs-modal").classList.add("hidden"));
    el("rigs-modal").addEventListener("click", (e) => {
      if (e.target === el("rigs-modal")) el("rigs-modal").classList.add("hidden");
    });

    // Digest modal
    el("digest-btn").addEventListener("click", openDigest);
    el("digest-close").addEventListener("click", () => el("digest-modal").classList.add("hidden"));
    el("digest-modal").addEventListener("click", (e) => {
      if (e.target === el("digest-modal")) el("digest-modal").classList.add("hidden");
    });

    // Inspector actions
    el("insp-close-btn").addEventListener("click", () => {
      el("inspector").classList.add("hidden");
      state.selectedTxId = null;
      renderFeed();
      drawMap();
    });
    el("insp-star-btn").addEventListener("click", async () => {
      if (!state.selectedTxDetail) return;
      const next = !state.selectedTxDetail.starred;
      const updated = await fetchJson(`/api/v1/transmissions/${state.selectedTxDetail.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ starred: next }),
      });
      state.selectedTxDetail.starred = updated.starred;
      el("insp-star-btn").textContent = updated.starred ? "★" : "☆";
      loadData(false);
    });
    el("insp-retranscribe-btn").addEventListener("click", async () => {
      if (!state.selectedTxDetail) return;
      const msgEl = el("insp-status-msg");
      msgEl.classList.remove("hidden");
      msgEl.textContent = "Requesting Whisper re-transcription…";
      try {
        const res = await fetch(`/api/v1/transmissions/${state.selectedTxDetail.id}/retranscribe`, { method: "POST" });
        const payload = await res.json();
        if (!res.ok) {
          msgEl.textContent = payload.detail || `HTTP ${res.status}`;
          return;
        }
        msgEl.textContent = "Updated via server Whisper!";
        selectTransmission(state.selectedTxDetail.id);
        loadData(false);
      } catch (err) {
        msgEl.textContent = `Re-transcribe failed: ${err.message}`;
      }
    });
    el("insp-delete-btn").addEventListener("click", async () => {
      if (!state.selectedTxDetail) return;
      const id = state.selectedTxDetail.id;
      const res = await fetch(`/api/v1/transmissions/${id}`, { method: "DELETE" });
      if (res.ok) {
        stopAudio();
        el("inspector").classList.add("hidden");
        state.selectedTxId = null;
        state.selectedTxDetail = null;
        await loadSyncStatus();
        await loadTrips();
        await loadData(true);
      }
    });
    el("insp-notes-save").addEventListener("click", async () => {
      if (!state.selectedTxDetail) return;
      const notes = el("insp-notes-input").value;
      await fetchJson(`/api/v1/transmissions/${state.selectedTxDetail.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ notes }),
      });
      el("insp-notes-save").textContent = "Saved";
      setTimeout(() => { el("insp-notes-save").textContent = "Save"; }, 1000);
    });

    // Keyboard shortcuts (ignored while typing inside input/textarea/select)
    window.addEventListener("keydown", (e) => {
      const tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : "";
      if (tag === "input" || tag === "textarea" || tag === "select") {
        if (e.key === "Escape") e.target.blur();
        return;
      }
      if (e.key === "/") {
        e.preventDefault();
        el("search-input").focus();
      } else if (e.key === "Escape") {
        stopAudio();
        el("digest-modal").classList.add("hidden");
        el("rigs-modal").classList.add("hidden");
        el("inspector").classList.add("hidden");
        state.selectedTxId = null;
        renderFeed();
        drawMap();
      } else if (e.key === "j" || e.key === "k") {
        if (!state.transmissions.length) return;
        const curIdx = state.transmissions.findIndex((t) => t.id === state.selectedTxId);
        const nextIdx = e.key === "j"
          ? Math.min(state.transmissions.length - 1, curIdx + 1)
          : Math.max(0, curIdx <= 0 ? 0 : curIdx - 1);
        selectTransmission(state.transmissions[nextIdx].id);
      } else if (e.key === "s" && state.selectedTxDetail) {
        el("insp-star-btn").click();
      } else if (e.key === " " && !el("audio-bar").classList.contains("hidden") && state.selectedTxDetail) {
        e.preventDefault();
        el("audio-play-btn").click();
      }
    });

    // Audio player
    const audioEl = el("audio-el");
    el("audio-play-btn").addEventListener("click", async () => {
      if (audioEl.paused) {
        try {
          await audioEl.play();
          el("audio-play-btn").textContent = "Pause";
        } catch {
          el("audio-play-btn").textContent = "Play";
        }
      } else {
        audioEl.pause();
        el("audio-play-btn").textContent = "Play";
      }
    });
    audioEl.addEventListener("play", () => {
      el("audio-play-btn").textContent = "Pause";
    });
    audioEl.addEventListener("pause", () => {
      el("audio-play-btn").textContent = "Play";
    });
    audioEl.addEventListener("error", () => {
      el("audio-play-btn").textContent = "Play";
    });
    audioEl.addEventListener("timeupdate", () => {
      el("audio-time").textContent = fmtDuration(audioEl.currentTime);
      const frac = audioEl.duration ? audioEl.currentTime / audioEl.duration : 0;
      const bars = el("waveform").children;
      const playedCount = Math.floor(frac * bars.length);
      for (let i = 0; i < bars.length; i++) {
        bars[i].classList.toggle("played", i < playedCount);
      }
    });
    audioEl.addEventListener("ended", () => {
      el("audio-play-btn").textContent = "Play";
    });
    el("audio-variant").addEventListener("change", (e) => {
      if (!state.selectedTxDetail) return;
      audioEl.src = `/api/v1/transmissions/${state.selectedTxDetail.id}/audio?variant=${e.target.value}`;
      el("audio-play-btn").textContent = "Play";
    });

    // Canvas pan, zoom, hover, click
    const canvas = el("rf-map-canvas");
    canvas.addEventListener("mousedown", (e) => {
      state.map.dragging = true;
      state.map.dragStartX = e.clientX;
      state.map.dragStartY = e.clientY;
      state.map.startLon = state.map.centerLon;
      state.map.startLat = state.map.centerLat;
    });
    window.addEventListener("mousemove", (e) => {
      const rect = canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;

      if (state.map.dragging) {
        const dx = e.clientX - state.map.dragStartX;
        const dy = e.clientY - state.map.dragStartY;
        const degPerPx = 0.068 / state.map.zoom;
        const cosLat = Math.max(0.35, Math.cos((state.map.startLat * Math.PI) / 180));
        state.map.centerLon = state.map.startLon - (dx * degPerPx) / cosLat;
        state.map.centerLat = Math.max(-60, Math.min(72, state.map.startLat + dy * degPerPx));
        drawMap();
        return;
      }

      if (x >= 0 && y >= 0 && x <= rect.width && y <= rect.height) {
        const [lon, lat] = unproject(x, y, rect.width, rect.height);
        el("map-coords").textContent = `${lat.toFixed(4)}°, ${lon.toFixed(4)}° · z${state.map.zoom.toFixed(1)}`;
        const hit = [...state.screenPins].reverse().find((p) => Math.hypot(p.x - x, p.y - y) <= p.r);
        const tip = el("map-tooltip");
        if (hit) {
          tip.classList.remove("hidden");
          tip.style.left = `${Math.min(rect.width - 230, x + 12)}px`;
          tip.style.top = `${Math.max(8, y - 12)}px`;
          if (hit.kind === "tx") {
            tip.innerHTML = `<strong>${fmtFreq(hit.item.freq_hz)}</strong> · ${escapeHtml(hit.item.channel_label)}<br>${escapeHtml((hit.item.transcript || "").slice(0, 90))}`;
          } else {
            tip.innerHTML = `<strong>${escapeHtml(hit.item.source)}</strong> · ${escapeHtml(hit.item.callsign_or_name || hit.item.target_id)}`;
          }
          canvas.style.cursor = "pointer";
        } else {
          tip.classList.add("hidden");
          canvas.style.cursor = "grab";
        }
      }
    });
    window.addEventListener("mouseup", () => {
      if (state.map.dragging) {
        state.map.dragging = false;
        if (state.filters.bboxEnabled) loadData(true);
      }
    });
    canvas.addEventListener("click", (e) => {
      const rect = canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      const hit = [...state.screenPins].reverse().find((p) => p.kind === "tx" && Math.hypot(p.x - x, p.y - y) <= p.r);
      if (hit) selectTransmission(hit.item.id);
    });
    canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.22 : 1 / 1.22;
      state.map.zoom = Math.max(0.6, Math.min(40, state.map.zoom * factor));
      if (state.filters.bboxEnabled) loadData(true);
      else drawMap();
    }, { passive: false });

    window.addEventListener("resize", drawMap);
  }

  async function openRigsModal() {
    const modal = el("rigs-modal");
    const body = el("rigs-body");
    modal.classList.remove("hidden");
    body.innerHTML = '<p class="muted">Loading devices and RFI calibrations…</p>';

    try {
      const [devRes, maskRes] = await Promise.all([
        fetchJson("/api/v1/devices"),
        fetchJson("/api/v1/rfi-masks"),
      ]);
      const devices = devRes.items || [];
      const masks = maskRes.items || [];
      const serverOrigin = window.location.origin;

      const devHtml = devices.length
        ? devices.map((d) => `
            <div class="rig-row">
              <div>
                <strong>${escapeHtml(d.name)}</strong>
                <span>${escapeHtml(d.id)} · ${escapeHtml(d.model || "Android")} · v${escapeHtml(d.app_version || "—")}</span>
              </div>
              <div>
                <strong>${d.transmission_count ?? 0} logs</strong>
                <span>${fmtTimeShort(d.last_sync_utc)}</span>
              </div>
            </div>
          `).join("")
        : '<p class="muted">No hardware clients synced yet.</p>';

      const maskHtml = masks.length
        ? masks.map((m) => `
            <div class="rig-row" style="display:block;">
              <div style="display:flex;justify-content:space-between;">
                <strong>${escapeHtml(m.vehicle_name)}</strong>
                <span>${fmtTimeShort(m.calibrated_utc)}</span>
              </div>
              <div class="rfi-bins">
                ${(m.bins || []).map((b) => `<span class="badge">${(b.freq_hz / 1_000_000).toFixed(3)} MHz (${Number(b.power_db).toFixed(1)} dB)</span>`).join("")}
              </div>
            </div>
          `).join("")
        : '<p class="muted">No RFI spur masks uploaded yet.</p>';

      body.innerHTML = `
        <h3 class="rig-section-title">Synced Hardware Clients (${devices.length})</h3>
        ${devHtml}
        <h3 class="rig-section-title">Vehicle RFI Spur Masks (${masks.length})</h3>
        ${maskHtml}
        <h3 class="rig-section-title">Android Tablet Pairing &amp; Bench Test</h3>
        <p class="muted" style="margin:0;">Enter this URL in the Android app's <strong>Overland &amp; Sync</strong> tab (or use Tailscale/WireGuard):</p>
        <pre class="code-snippet">${escapeHtml(serverOrigin)}
python3 tools/sdr_simulator.py --server ${escapeHtml(serverOrigin)} --route morocco --count 3</pre>
      `;
    } catch (err) {
      body.innerHTML = `<p class="muted">Failed to load hardware status: ${escapeHtml(err.message)}</p>`;
    }
  }

  function flashSyncPill() {
    const pill = el("sync-status");
    pill.classList.add("live-flash");
    setTimeout(() => pill.classList.remove("live-flash"), 900);
  }

  function connectLiveEvents() {
    if (typeof EventSource === "undefined") return;
    if (liveEventSource) {
      liveEventSource.close();
      liveEventSource = null;
    }
    const es = new EventSource("/api/v1/events");
    liveEventSource = es;

    const runRefresh = () => {
      flashSyncPill();
      loadSyncStatus();
      loadTrips().catch(() => {});
      loadData(true);
    };
    const scheduleRefresh = () => {
      if (sseRefreshTimer) clearTimeout(sseRefreshTimer);
      sseRefreshTimer = setTimeout(() => {
        sseRefreshTimer = null;
        runRefresh();
      }, 150);
    };

    es.addEventListener("sync_batch", scheduleRefresh);
    es.addEventListener("audio_uploaded", scheduleRefresh);
    es.addEventListener("transmission_updated", scheduleRefresh);
    es.addEventListener("transmission_deleted", (ev) => {
      if (sseRefreshTimer) {
        clearTimeout(sseRefreshTimer);
        sseRefreshTimer = null;
      }
      try {
        const payload = JSON.parse(ev.data || "{}");
        if (payload.tx_id === state.selectedTxId) {
          stopAudio();
          el("inspector").classList.add("hidden");
          state.selectedTxId = null;
          state.selectedTxDetail = null;
        }
      } catch {
        // Ignore malformed SSE payload and still refresh.
      }
      runRefresh();
    });
    es.onerror = () => {
      if (es.readyState === EventSource.CLOSED) {
        el("sync-status").classList.add("offline");
        el("sync-label").textContent = "Offline";
      }
    };
  }

  window.addEventListener("pagehide", () => {
    if (sseRefreshTimer) {
      clearTimeout(sseRefreshTimer);
      sseRefreshTimer = null;
    }
    if (liveEventSource) {
      liveEventSource.close();
      liveEventSource = null;
    }
  });

  function updateCoordsBadge() {
    el("map-coords").textContent =
      `${state.map.centerLat.toFixed(4)}°, ${state.map.centerLon.toFixed(4)}° · z${state.map.zoom.toFixed(1)}`;
  }

  async function init() {
    wireEvents();
    updateCoordsBadge();
    await loadSyncStatus();
    try {
      await loadTrips();
    } catch {
      // Keep UI functional even if /trips temporarily fails.
    }
    await loadData(true);
    connectLiveEvents();
  }

  init();
})();
