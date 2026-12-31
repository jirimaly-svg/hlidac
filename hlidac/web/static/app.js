// Hlídač – drobné skripty GUI. Žádné externí knihovny kromě přibaleného Chart.js.

const CAT_COLORS = {
  ads: "#d9480f", tracking: "#c2255c", telemetry: "#7048e8", malware: "#b91c1c",
  other: "#94a3b8", social: "#1c7ed6", streaming: "#0ca678", cloud: "#3b5bdb", cdn: "#868e96",
  update: "#5c940d", os: "#495057", local: "#adb5bd", unknown: "#f59f00",
};
const CAT_LABELS = {
  ads: "Reklama", tracking: "Sledování", telemetry: "Telemetrie", malware: "Škodlivé", other: "Ostatní",
  social: "Sociální sítě", streaming: "Streaming", cloud: "Cloud", cdn: "CDN", update: "Aktualizace",
  os: "Systémové služby", local: "Místní síť", unknown: "Neznámé",
};

function chartFail(el) {
  const t = el && el.parentElement;
  if (t && !t.querySelector('.chart-fail')) t.insertAdjacentHTML('beforeend', '<p class="muted small chart-fail">Graf se nepodařilo načíst.</p>');
}

async function drawTimeline(canvasId, hours, deviceId) {
  const el = document.getElementById(canvasId);
  if (!el || !window.Chart) return;
  const qs = new URLSearchParams({ hours });
  if (deviceId) qs.set("device_id", deviceId);
  const res = await fetch("/api/timeline?" + qs);
  if (!res.ok) return chartFail(el);
  const data = await res.json();
  const labels = data.buckets.map((b) => {
    const d = new Date(b * 1000);
    return hours > 48 ? `${d.getDate()}.${d.getMonth() + 1}. ${d.getHours()}h` : `${d.getHours()}:00`;
  });
  const order = ["other", "telemetry", "tracking", "ads", "malware"];
  const datasets = order.filter((k) => data.series[k]).map((k) => ({
    label: CAT_LABELS[k], data: data.series[k], backgroundColor: CAT_COLORS[k], borderWidth: 0,
  }));
  new Chart(el, {
    type: "bar",
    data: { labels, datasets },
    options: {
      maintainAspectRatio: false, animation: false,
      scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, beginAtZero: true } },
      plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
    },
  });
}

function drawCategories(canvasId, breakdown) {
  const el = document.getElementById(canvasId);
  if (!el || !window.Chart) return;
  const keys = Object.keys(breakdown);
  if (!keys.length) return;
  new Chart(el, {
    type: "doughnut",
    data: {
      labels: keys.map((k) => CAT_LABELS[k] || k),
      datasets: [{ data: keys.map((k) => breakdown[k]), backgroundColor: keys.map((k) => CAT_COLORS[k] || "#999"), borderWidth: 0 }],
    },
    options: { maintainAspectRatio: false, animation: false, plugins: { legend: { position: "right", labels: { boxWidth: 12 } } } },
  });
}

// Upozornění: počet nepřečtených v menu + (volitelně) systémová notifikace prohlížeče
(function pollAlerts() {
  let lastId = Number(sessionStorage.getItem("hlidac_last_alert") || 0);
  async function tick() {
    try {
      const res = await fetch("/api/alerts/latest?after_id=" + lastId);
      if (!res.ok) return;
      const data = await res.json();
      const badge = document.getElementById("alert-count");
      if (badge) { badge.textContent = data.unread; badge.style.display = data.unread ? "" : "none"; }
      if (lastId && data.new.length && "Notification" in window && Notification.permission === "granted") {
        for (const a of data.new.slice(0, 3)) new Notification("Hlídač", { body: a.title });
      }
      lastId = data.max_id;
      sessionStorage.setItem("hlidac_last_alert", String(lastId));
    } catch (e) { /* aplikace neběží */ }
  }
  tick();
  setInterval(tick, 20000);
})();

function enableNotifications() {
  if ("Notification" in window) Notification.requestPermission();
}

// Automatická obnova stránky (přehled, zařízení, upozornění).
// Neobnovuje, když je karta skrytá nebo když uživatel právě něco vyplňuje.
document.addEventListener("DOMContentLoaded", () => {
  const box = document.getElementById("autorefresh");
  if (!box) return;
  const at = document.getElementById("refreshed-at");
  if (at) at.textContent = "aktualizováno " + new Date().toLocaleTimeString("cs-CZ");
  let enabled = true;
  try { enabled = localStorage.getItem("hlidac_autorefresh") !== "0"; } catch (e) {}
  box.checked = enabled;
  box.addEventListener("change", () => {
    try { localStorage.setItem("hlidac_autorefresh", box.checked ? "1" : "0"); } catch (e) {}
  });
  const seconds = Number(box.dataset.seconds || 30);
  setInterval(() => {
    const typing = document.activeElement && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)
      && document.activeElement !== box;
    if (box.checked && document.visibilityState === "visible" && !typing) location.reload();
  }, seconds * 1000);
});

// Připojení (LTE): grafy odezvy, signálu, profilu podle hodin a rychlosti
async function drawLte(hours) {
  if (!window.Chart) return;
  const [sres, hres] = await Promise.all([fetch("/api/lte/series?hours=" + hours), fetch("/api/lte/by-hour?days=30")]);
  if (!sres.ok || !hres.ok) return chartFail(document.getElementById("lte-lat"));
  const data = await sres.json();
  const byHour = await hres.json();
  const s = data.series;
  const labels = data.buckets.map((b) => {
    const d = new Date(b * 1000);
    const hm = `${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
    return hours > 24 ? `${d.getDate()}.${d.getMonth() + 1}. ${hm}` : hm;
  });
  const common = {
    maintainAspectRatio: false, animation: false, spanGaps: false,
    interaction: { mode: "index", intersect: false },
    plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
  };
  const line = (label, values, color, axis, extra = {}) => ({
    type: "line", label, data: values, borderColor: color, backgroundColor: color, yAxisID: axis,
    pointRadius: 0, borderWidth: 1.5, ...extra,
  });
  const el = (id) => document.getElementById(id);

  if (el("lte-lat")) new Chart(el("lte-lat"), {
    data: { labels, datasets: [
      line("Odezva (ms)", s.latency_ms, "#2563eb", "y"),
      line("Router (ms)", s.router_ms, "#94a3b8", "y", { borderDash: [4, 3] }),
      { type: "bar", label: "Ztráta paketů (%)", data: s.loss_pct, backgroundColor: "#c92a2a", yAxisID: "y2" },
      // provoz domácnosti jako šedá plocha: plná výška grafu = kapacita linky (medián testů rychlosti)
      line("Provoz domácnosti (Mbit/s)", s.home_mbps || [], "rgba(148,163,184,0.9)", "y3",
           { fill: "origin", backgroundColor: "rgba(148,163,184,0.25)", borderWidth: 1, order: 10 }),
    ] },
    options: { ...common, scales: {
      x: { ticks: { maxTicksLimit: 12 }, grid: { display: false } },
      y: { beginAtZero: true, title: { display: true, text: "ms" } },
      y2: { position: "right", beginAtZero: true, suggestedMax: 20, grid: { display: false }, title: { display: true, text: "%" } },
      y3: { display: false, min: 0, suggestedMax: data.capacity || 10 },
    } },
  });

  if (el("lte-sig")) new Chart(el("lte-sig"), {
    data: { labels, datasets: [
      line("SNR (dB)", s.snr, "#7048e8", "y"),
      line("RSRQ (dB)", s.rsrq, "#e67700", "y"),
      line("RSRP (dBm)", s.rsrp, "#2b8a3e", "y2"),
    ] },
    options: { ...common, scales: {
      x: { ticks: { maxTicksLimit: 12 }, grid: { display: false } },
      // pevné rozumné rozsahy: jinak Chart.js roztáhne osu na data a změna o 0,1 dB vypadá jako skok
      y: { suggestedMin: -20, suggestedMax: 20, ticks: { precision: 0 }, title: { display: true, text: "SNR, RSRQ (dB)" } },
      y2: { position: "right", suggestedMin: -120, suggestedMax: -70, ticks: { precision: 0 }, grid: { display: false },
            title: { display: true, text: "RSRP (dBm)" } },
    } },
  });

  if (el("lte-hours")) new Chart(el("lte-hours"), {
    data: { labels: byHour.map((r) => r.h + ":00"), datasets: [
      { type: "bar", label: "Odezva (ms)", data: byHour.map((r) => r.latency_ms ?? null), backgroundColor: "#2563eb", yAxisID: "y" },
      line("Problémová měření (%)", byHour.map((r) => r.bad_pct ?? null), "#c92a2a", "y2", { pointRadius: 2 }),
      line("SNR (dB)", byHour.map((r) => r.snr ?? null), "#7048e8", "y3", { pointRadius: 2, borderDash: [4, 3] }),
    ] },
    options: { ...common, scales: {
      x: { grid: { display: false } },
      y: { beginAtZero: true, title: { display: true, text: "ms" } },
      y2: { position: "right", beginAtZero: true, max: 100, grid: { display: false }, title: { display: true, text: "%" } },
      y3: { display: false },
    } },
  });

  if (el("lte-speed")) {
    const pts = data.buckets.map((b, i) => [labels[i], s.download_mbps[i]]).filter((p) => p[1] !== null);
    if (!pts.length) {
      el("lte-speed").parentElement.innerHTML = '<div class="empty">Zatím žádný test rychlosti (běží jednou za nastavený interval).</div>';
    } else {
      new Chart(el("lte-speed"), {
        type: "bar",
        data: { labels: pts.map((p) => p[0]), datasets: [{ label: "Mbit/s", data: pts.map((p) => p[1]), backgroundColor: "#0ca678" }] },
        options: { ...common, plugins: { legend: { display: false } },
                   scales: { x: { ticks: { maxTicksLimit: 12 }, grid: { display: false } }, y: { beginAtZero: true } } },
      });
    }
  }
}

// Spotřeba dat po dnech: domácnost + testy rychlosti Hlídače (MB)
async function drawTrafficDaily(days) {
  const el = document.getElementById("traffic-daily");
  if (!el || !window.Chart) return;
  const res = await fetch("/api/traffic/daily?days=" + days);
  if (!res.ok) return chartFail(el);
  const data = await res.json();
  const mb = (b) => Math.round((b / 1e6) * 10) / 10;
  new Chart(el, {
    type: "bar",
    data: {
      labels: data.map((d) => { const [y, m, dd] = d.date.split("-"); return `${+dd}.${+m}.`; }),
      datasets: [
        { label: "Domácnost (MB)", data: data.map((d) => mb(d.household)), backgroundColor: "#2563eb", stack: "s" },
        { label: "Testy rychlosti (MB)", data: data.map((d) => mb(d.own)), backgroundColor: "#94a3b8", stack: "s" },
      ],
    },
    options: {
      maintainAspectRatio: false, animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
      scales: { x: { stacked: true, grid: { display: false }, ticks: { maxTicksLimit: 15 } },
                y: { stacked: true, beginAtZero: true, title: { display: true, text: "MB" } } },
    },
  });
}

// Počasí: předpověď (příští dny) a historie počasí s LTE pod sebou
async function drawWeather(days) {
  if (!window.Chart) return;
  const el = (id) => document.getElementById(id);
  const label = (ts, withDay) => {
    const d = new Date((ts - 3600) * 1000);   // údaj platí pro hodinu PŘED časem
    return withDay ? `${d.getDate()}.${d.getMonth() + 1}. ${d.getHours()}:00` : `${d.getHours()}:00`;
  };
  const common = {
    maintainAspectRatio: false, animation: false,
    interaction: { mode: "index", intersect: false },
    plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
  };
  const line = (label, values, color, axis, extra = {}) => ({
    type: "line", label, data: values, borderColor: color, backgroundColor: color, yAxisID: axis,
    pointRadius: 0, borderWidth: 1.5, spanGaps: false, ...extra,
  });
  const wxScales = {
    x: { ticks: { maxTicksLimit: 14 }, grid: { display: false } },
    y: { title: { display: true, text: "°C" } },
    y2: { position: "right", beginAtZero: true, suggestedMax: 2, grid: { display: false }, title: { display: true, text: "mm/h" } },
    y3: { position: "right", beginAtZero: true, suggestedMax: 60, grid: { display: false }, title: { display: true, text: "km/h" } },
  };

  if (el("wx-forecast")) {
    const res = await fetch("/api/weather/forecast");
    if (res.ok) {
      const f = await res.json();
      const h = f.hours;
      new Chart(el("wx-forecast"), {
        data: { labels: h.map((r) => label(r.ts, true)), datasets: [
          { type: "bar", label: "Srážky (mm/h)", data: h.map((r) => r.precip_mm), backgroundColor: "#4dabf7", yAxisID: "y2" },
          line("Teplota (°C)", h.map((r) => r.temp_c), "#e8590c", "y"),
          line("Nárazy větru (km/h)", h.map((r) => r.gust_kmh), "#868e96", "y3", { borderDash: [4, 3] }),
          line("Pravděpodobnost srážek (%)", h.map((r) => r.precip_prob), "#1c7ed6", "y4", { borderWidth: 1, borderDash: [2, 2] }),
        ] },
        options: { ...common, scales: { ...wxScales, y4: { display: false, min: 0, max: 100 } } },
      });
    }
  }

  if (el("wx-history")) {
    const res = await fetch("/api/weather/history?days=" + days);
    if (!res.ok) return chartFail(el("wx-history"));
    const d = await res.json();
    const s = d.series;
    const labels = d.hours.map((ts) => label(ts, days > 1));
    new Chart(el("wx-history"), {
      data: { labels, datasets: [
        { type: "bar", label: "Srážky (mm/h)", data: s.precip_mm, backgroundColor: "#4dabf7", yAxisID: "y2" },
        line("Teplota (°C)", s.temp_c, "#e8590c", "y"),
        line("Nárazy větru (km/h)", s.gust_kmh, "#868e96", "y3", { borderDash: [4, 3] }),
      ] },
      options: { ...common, scales: wxScales },
    });
    if (el("wx-lte")) new Chart(el("wx-lte"), {
      data: { labels, datasets: [
        line("SNR (dB)", s.snr, "#7048e8", "y"),
        { type: "bar", label: "Problémová měření (%)", data: s.bad_pct, backgroundColor: "rgba(201,42,42,0.6)", yAxisID: "y2" },
      ] },
      options: { ...common, scales: {
        x: { ticks: { maxTicksLimit: 14 }, grid: { display: false } },
        y: { suggestedMin: -5, suggestedMax: 25, title: { display: true, text: "SNR (dB)" } },
        y2: { position: "right", min: 0, max: 100, grid: { display: false }, title: { display: true, text: "%" } },
      } },
    });
  }
}

// Mapa srážek: podklad OpenStreetMap + radar RainViewer. Nic se nestahuje, dokud uživatel
// mapu nezobrazí (nebo si nezapamatoval „zobrazovat vždy“). Radar je zdarma pro osobní použití,
// limit 100 požadavků/min z jedné IP a nejvyšší přiblížení radaru 7 – výš se jen zvětšuje.
function initRadarMap(lat, lon, place, tower, points) {
  const el = (id) => document.getElementById(id);
  if (!el("radar-load")) return;
  const KEY = "hlidac_radar";
  const remembered = () => { try { return localStorage.getItem(KEY) === "1"; } catch (e) { return false; } };
  const remember = (on) => { try { on ? localStorage.setItem(KEY, "1") : localStorage.removeItem(KEY); } catch (e) {} };
  let started = false;

  async function start() {
    if (started || !window.L) return;
    started = true;
    el("radar-off").hidden = true;
    el("radar-on").hidden = false;
    const map = L.map("radar-map", { zoomControl: true }).setView([lat, lon], 8);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 12, minZoom: 5,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
    }).addTo(map);
    L.circleMarker([lat, lon], { radius: 7, color: "#e8590c", weight: 3, fillOpacity: 0.2 })
      .addTo(map).bindTooltip(place);
    if (tower) {
      L.polyline([[lat, lon], [tower.lat, tower.lon]], { color: "#7048e8", weight: 2, dashArray: "6 5" }).addTo(map);
      (points || []).forEach((p) => L.circleMarker(p, { radius: 3, color: "#7048e8", weight: 1, fillOpacity: 0.8 })
        .addTo(map).bindTooltip("bod trasy, kde se měří srážky"));
      L.circleMarker([tower.lat, tower.lon], { radius: 8, color: "#7048e8", weight: 3, fillColor: "#7048e8", fillOpacity: 0.5 })
        .addTo(map).bindTooltip(`Vysílač${tower.name ? " " + tower.name : ""} · ${String(tower.km).replace(".", ",")} km ${tower.dir}`);
      map.fitBounds([[lat, lon], [tower.lat, tower.lon]], { padding: [60, 60], maxZoom: 11 });
    }
    // výběr polohy vysílače kliknutím: vyplní pole se souřadnicemi, uloží se až tlačítkem Uložit
    const pick = el("tower-pick");
    if (pick) {
      pick.hidden = false;
      let picking = false, tmp = null;
      pick.onclick = () => {
        picking = !picking;
        pick.textContent = picking ? "Klikni do mapy na vysílač…" : "Vybrat v mapě";
        map.getContainer().style.cursor = picking ? "crosshair" : "";
      };
      map.on("click", (e) => {
        if (!picking) return;
        const c = `${e.latlng.lat.toFixed(4)}, ${e.latlng.lng.toFixed(4)}`;
        el("tower-coords").value = c;
        if (tmp) tmp.remove();
        tmp = L.circleMarker(e.latlng, { radius: 8, color: "#7048e8", dashArray: "3 3", fillOpacity: 0.1 }).addTo(map)
          .bindTooltip("nová poloha – ulož tlačítkem Uložit", { permanent: true }).openTooltip();
        picking = false;
        pick.textContent = "Vybrat v mapě";
        map.getContainer().style.cursor = "";
        el("tower-coords").focus();
      });
    }

    let frames = [], host = "", layers = {}, ready = {}, pos = 0, timer = null, failed = 0;
    const status = (t) => { el("radar-status").textContent = t; };
    try {
      const res = await fetch("https://api.rainviewer.com/public/weather-maps.json");
      if (!res.ok) throw new Error(res.status);
      const data = await res.json();
      host = data.host;
      frames = (data.radar && data.radar.past) || [];
    } catch (e) {
      status("Radar teď není dostupný (RainViewer). Mapa funguje i bez něj.");
      return;
    }
    if (!frames.length || !host) { status("Radar nevrátil žádné snímky."); return; }
    map.attributionControl.addAttribution('Weather data by <a href="https://www.rainviewer.com/" target="_blank" rel="noopener">RainViewer</a>');

    // RainViewer od 1. 1. 2026: nejvýš zoom 7 a 100 požadavků za minutu z jedné IP. Snímky se stahují
    // postupně, jeden po druhém, a přehrávání jde jen po stažených - dřív se každý snímek začal
    // stahovat až při zobrazení a na pomalém LTE animace ukazovala prázdnou mapu. Stažený snímek
    // se z mapy zase sundá (zůstane v mezipaměti prohlížeče): posun mapy pak stahuje jen ten zobrazený.
    const layer = (f) => {
      if (!layers[f.path]) {
        // barevné schéma 2 (Universal Blue), vyhlazení 1, sníh zvlášť 1; cesta přesně z API (ne skládat z času)
        const l = L.tileLayer(host + f.path + "/256/{z}/{x}/{y}/2/1_1.png", {
          opacity: 0, maxNativeZoom: 7, maxZoom: 12, zIndex: 10, updateWhenIdle: true, keepBuffer: 0,
        });
        l.on("load", () => { ready[f.path] = true; progress(); });
        l.on("tileerror", () => { failed += 1; });
        layers[f.path] = l;
      }
      return layers[f.path];
    };
    const loadedCount = () => frames.filter((f) => ready[f.path]).length;
    const progress = () => {
      const n = loadedCount();
      if (failed >= 4) status("Radar omezil stahování (nejvýš 100 dlaždic za minutu) – zkus to za chvíli.");
      else status(n < frames.length ? `staženo ${n}/${frames.length} snímků` : `${frames.length} snímků`);
      el("radar-play").disabled = n < 2;
    };
    const hide = (f) => {                      // snímek pryč z mapy, jen když se zrovna neukazuje
      const l = layers[f.path];
      if (l && f !== frames[pos] && map.hasLayer(l)) map.removeLayer(l);
    };
    const show = (i) => {
      const prev = frames[pos];
      pos = (i + frames.length) % frames.length;
      const f = frames[pos];
      const l = layer(f);
      if (!map.hasLayer(l)) l.addTo(map);
      l.setOpacity(0.7);
      if (prev && prev !== f && layers[prev.path]) {
        layers[prev.path].setOpacity(0);
        setTimeout(() => hide(prev), 400);
      }
      const d = new Date(f.time * 1000);
      const ago = Math.round((Date.now() / 1000 - f.time) / 60);
      el("radar-time").textContent = `${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")} (před ${ago} min)`
        + ` · snímek ${pos + 1}/${frames.length}`;
    };
    // další stažený snímek (přeskočí nestažené, ať animace neukazuje prázdnou mapu)
    const nextReady = (from, step) => {
      for (let k = 1; k <= frames.length; k++) {
        const j = (from + step * k + frames.length * k) % frames.length;
        if (ready[frames[j].path]) return j;
      }
      return from;
    };
    // stahovat snímky postupně od nejnovějšího, vždy až po dokončení předchozího
    const queue = frames.map((f, i) => i).reverse();
    const preload = () => {
      if (failed >= 4) return;
      const i = queue.find((j) => !ready[frames[j].path] && !map.hasLayer(layer(frames[j])));
      if (i === undefined) return;
      const f = frames[i];
      const l = layer(f);
      // sundat až po doznění prolnutí dlaždic (Leaflet je dokončuje ještě po události load)
      l.once("load", () => setTimeout(() => { hide(f); preload(); }, 400));
      l.addTo(map);
    };
    const stop = () => { clearInterval(timer); timer = null; el("radar-play").textContent = "▶ Přehrát"; };
    el("radar-prev").onclick = () => { stop(); show(nextReady(pos, -1)); };
    el("radar-next").onclick = () => { stop(); show(nextReady(pos, 1)); };
    el("radar-play").onclick = () => {
      if (timer) return stop();
      el("radar-play").textContent = "⏸ Zastavit";
      timer = setInterval(() => show(nextReady(pos, 1)), 800);
    };
    pos = frames.length - 1;
    show(pos);                       // nejnovější snímek hned
    layer(frames[pos]).once("load", () => setTimeout(preload, 300));   // ostatní až po něm
    progress();
  }

  el("radar-load").onclick = () => { if (el("radar-remember").checked) remember(true); start(); };
  el("radar-forget").onclick = (e) => { e.preventDefault(); remember(false); e.target.textContent = "Dobře, příště až po kliknutí"; };
  // „zobrazovat vždy“: mapu stáhnout až když je vidět a stránka je načtená (grafy mají přednost)
  if (remembered()) {
    const box = el("radar-off");
    const go = () => {
      if ("IntersectionObserver" in window) {
        const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { io.disconnect(); start(); } });
        io.observe(box);
      } else start();
    };
    if (document.readyState === "complete") go(); else window.addEventListener("load", go, { once: true });
  }
}

// Vlastní čidla: graf posledních 7 dní pro každou veličinu (data vložená do stránky)
function drawSensor(canvasId, series, labels, outages) {
  if (!window.Chart) return;
  const el = document.getElementById(canvasId);
  if (!el) return;
  const colors = ["#1c7ed6", "#e8590c", "#2b8a3e", "#862e9c", "#868e96", "#c92a2a"];
  const fmt = (ts) => { const d = new Date(ts * 1000); return `${d.getDate()}.${d.getMonth() + 1}. ${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`; };
  // hlavní osa: váha (u úlů), pak ostatní; signál a příznaky do grafu nepatří
  const skip = ["rssi", "snr", "battery_low", "uptime_h", "wifi_dbm", "lora_dbm"];
  const order = ["weight_kg", "temp_chamber_c", "temp_meat_c", "temp_c"];
  const rank = (k) => (order.indexOf(k) < 0 ? order.length : order.indexOf(k));
  let keys = Object.keys(series).filter((k) => !skip.includes(k) && series[k].length);
  // čidlo, které měří jen Wi-Fi: ukáže se aspoň signál
  if (!keys.length) keys = Object.keys(series).filter((k) => ["rssi", "wifi_dbm", "lora_dbm"].includes(k) && series[k].length);
  keys = keys.sort((a, b) => rank(a) - rank(b));
  // nejmenší rozsah osy: bez něj graf roztáhne skok o rozlišení čidla (vlhkost 60 ↔ 61 %) přes celou výšku
  const MIN_SPAN = { humidity: 10, temp_c: 2, temp_chamber_c: 5, temp_meat_c: 5, pressure_hpa: 10, weight_kg: 2 };
  // meteostanice: veličiny s různými jednotkami se nekreslí do jednoho grafu, ale po skupinách pod sebou
  const WEATHER = [["Vítr", ["wind_kmh", "gust_kmh"]], ["Srážky", ["rain_rate_mm"]], ["Sluneční záření a UV", ["solar_wm2", "uv"]]];
  const isWeather = keys.some((k) => WEATHER.some((g) => g[1].includes(k)));
  // herní PC: procenta, stupně, otáčky a watty mají každé svůj graf
  const PC = [["Teploty (°C)", "°C"], ["Ventilátory (ot/min)", "ot/min"], ["Vytížení (%)", "%"], ["Příkon (W)", "W"]];
  const isPc = keys.includes("procesor_pct");
  let groups = [[null, keys]];
  if (isPc) {
    const pcUnit = (k) => (k.endsWith("_rpm") ? "ot/min" : (labels[k] && labels[k][1]) || "");
    groups = PC.map((g) => [g[0], keys.filter((k) => pcUnit(k) === g[1])])
      .concat([["Ostatní", keys.filter((k) => !PC.some((g) => g[1] === pcUnit(k)))]])
      .filter((g) => g[1].length);
  } else if (isWeather) {
    const used = new Set(WEATHER.flatMap((g) => g[1]));
    groups = [["Teplota a vlhkost", keys.filter((k) => !used.has(k))]]
      .concat(WEATHER.map((g) => [g[0], keys.filter((k) => g[1].includes(k))])).filter((g) => g[1].length);
  }
  const build = (canvas, gkeys) => {
    const all = [...new Set(gkeys.flatMap((k) => series[k].map((p) => p[0])))].sort((a, b) => a - b);
    // veličiny se stejnou jednotkou (vítr a nárazy) sdílejí osu
    const unit = (k) => (labels[k] && labels[k][1]) || "";
    const axisOf = {};
    const axes = [];
    gkeys.forEach((k) => {
      const u = unit(k) || k;
      if (!(u in axisOf)) { axisOf[u] = axes.length === 0 ? "y" : "y" + axes.length; axes.push([u, []]); }
      axes[Object.keys(axisOf).indexOf(u)][1].push(k);
    });
    const datasets = gkeys.map((k, i) => {
      const m = new Map(series[k]);
      return { type: "line", label: (labels[k] && labels[k][0]) || k, data: all.map((t) => (m.has(t) ? m.get(t) : null)),
        borderColor: colors[i % colors.length], backgroundColor: colors[i % colors.length], pointRadius: 0,
        borderWidth: 1.5, spanGaps: true, yAxisID: axisOf[unit(k) || k] };
    });
    const scales = { x: { ticks: { maxTicksLimit: 10 }, grid: { display: false } } };
    axes.forEach((ax, i) => {
      const k = ax[1][0];
      const sc = { display: i < 2, position: i === 0 ? "left" : "right", grid: { display: i === 0 },
        title: { display: true, text: unit(k) || (labels[k] && labels[k][0]) || k } };
      if (isWeather && ["rain_rate_mm", "wind_kmh", "gust_kmh", "solar_wm2", "uv"].includes(k)) sc.beginAtZero = true;
      if (isPc) {
        if (unit(k) === "°C") { sc.suggestedMin = 20; sc.suggestedMax = 80; } else sc.beginAtZero = true;
      }
      const vals = ax[1].flatMap((kk) => series[kk].map((p) => p[1])).filter((v) => v !== null && v !== undefined);
      if (MIN_SPAN[k] && vals.length) {
        const lo = Math.min(...vals), hi = Math.max(...vals);
        if (hi - lo < MIN_SPAN[k]) {
          const mid = (lo + hi) / 2;
          sc.suggestedMin = mid - MIN_SPAN[k] / 2;
          sc.suggestedMax = mid + MIN_SPAN[k] / 2;
          if (k === "humidity") { sc.suggestedMin = Math.max(0, sc.suggestedMin); sc.suggestedMax = Math.min(100, sc.suggestedMax); }
        }
      }
      scales[i === 0 ? "y" : "y" + i] = sc;
    });
    // výpadky proudu: šedý pruh od posledního měření před výpadkem po první po něm (v době výpadku data nejsou)
    const pruhy = (outages || []).map((o) => {
      if (all.length < 2 || o[1] < all[0] || o[0] > all[all.length - 1]) return null;
      let l = -1, r = -1;
      all.forEach((t, i) => { if (t < o[0]) l = i; if (r < 0 && t > o[1]) r = i; });
      return [Math.max(l, 0), r < 0 ? all.length - 1 : r];
    }).filter((x) => x && x[1] > x[0]);
    const vypadky = { id: "vypadkyProudu", beforeDatasetsDraw(ch) {
      const xs = ch.scales.x, a = ch.chartArea, c = ch.ctx;
      c.save();
      pruhy.forEach((p) => {
        const x0 = xs.getPixelForValue(p[0]), x1 = xs.getPixelForValue(p[1]);
        c.fillStyle = "rgba(134,142,150,0.22)"; c.fillRect(x0, a.top, Math.max(x1 - x0, 2), a.bottom - a.top);
        if (x1 - x0 > 60) { c.fillStyle = "#495057"; c.font = "11px sans-serif"; c.fillText("výpadek proudu", x0 + 4, a.top + 12); }
      });
      c.restore();
    } };
    new Chart(canvas, { data: { labels: all.map(fmt), datasets }, plugins: [vypadky],
      options: { maintainAspectRatio: false, animation: false, interaction: { mode: "index", intersect: false },
        plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } }, scales } });
  };
  if (groups.length < 2) { build(el, groups[0][1]); return; }
  // více grafů pod sebou: první použije stávající plátno, další se přidají za něj
  const box = el.parentNode;
  let after = box;
  groups.forEach((g, i) => {
    let canvas = el, cb = box;
    if (i > 0) {
      cb = document.createElement("div");
      cb.className = "chart-box";
      canvas = document.createElement("canvas");
      cb.appendChild(canvas);
      after.parentNode.insertBefore(cb, after.nextSibling);
    }
    cb.style.height = "190px";
    cb.style.marginTop = "10px";
    const h = document.createElement("div");
    h.className = "small muted";
    h.textContent = g[0];
    cb.parentNode.insertBefore(h, cb);
    after = cb;
    build(canvas, g[1]);
  });
}

// ---------------------------------------------------------------- mapa pokrytí Wi-Fi (/mapa-wifi)
// Obrázek pozemku v Leafletu bez podkladu z internetu (CRS.Simple); poloha bodu = zlomek šířky/výšky.
function initWifiMap(imgUrl, points, repeaterIds, hasMeters, maxAge, band) {
  const el = document.getElementById("wm-map");
  if (!el || typeof L === "undefined") return;
  const img = new Image();
  img.onload = function () {
    const w = img.naturalWidth, h = img.naturalHeight;
    const bounds = [[0, 0], [h, w]];
    // výška podle poměru stran obrázku: na mobilu bez prázdného pruhu nad a pod pozemkem
    el.style.height = Math.round(Math.max(240, Math.min(window.innerHeight * 0.7, el.clientWidth * h / w))) + "px";
    const map = L.map(el, { crs: L.CRS.Simple, minZoom: -5, maxZoom: 3, zoomSnap: 0.25, attributionControl: false });
    L.imageOverlay(imgUrl, bounds).addTo(map);
    map.fitBounds(bounds);
    map.setMaxBounds(L.latLngBounds(bounds).pad(0.2));
    const toLL = (p) => [h * (1 - p.y), w * p.x];
    points.forEach(function (p) {
      const ll = toLL(p);
      if (repeaterIds.indexOf(p.id) >= 0) {
        L.circleMarker(ll, { radius: 17, color: "#1c7ed6", weight: 3, fill: false }).addTo(map);
      }
      L.circleMarker(ll, { radius: 10, color: "#222", weight: 1, fillColor: p.color, fillOpacity: 0.9 })
        .bindTooltip(Math.round(p.rssi) + " dBm – " + p.label + (p.note ? " · " + p.note : ""))
        .addTo(map);
    });
    let pick = null;
    const form = document.getElementById("wm-form");
    map.on("click", function (e) {
      const x = e.latlng.lng / w, y = 1 - e.latlng.lat / h;
      if (x < 0 || x > 1 || y < 0 || y > 1) return;
      document.getElementById("wm-x").value = x.toFixed(4);
      document.getElementById("wm-y").value = y.toFixed(4);
      // výchozí ikona Leafletu potřebuje obrázky, které Hlídač nebalí - kroužek stačí
      const gpsBox = document.getElementById("wm-coords");
      if (gpsBox) gpsBox.value = "";             // klepnutí do mapy má přednost před dříve zadaným GPS
      if (pick) pick.setLatLng(e.latlng);
      else pick = L.circleMarker(e.latlng, { radius: 12, color: "#111", weight: 2, dashArray: "3 3", fillColor: "#fff", fillOpacity: 0.5 }).addTo(map);
      form.hidden = false;
      form.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
    const gpsBtn = document.getElementById("wm-gps");
    if (gpsBtn) gpsBtn.addEventListener("click", function () {
      document.getElementById("wm-x").value = "";
      document.getElementById("wm-y").value = "";
      if (pick) { map.removeLayer(pick); pick = null; }
      form.hidden = false;
      const box = document.getElementById("wm-coords");
      if (box) box.focus();
      form.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
    document.getElementById("wm-cancel").addEventListener("click", function () {
      form.hidden = true;
      if (pick) { map.removeLayer(pick); pick = null; }
    });
    const rssi = document.getElementById("wm-rssi");
    if (rssi) rssi.addEventListener("focus", function () {
      const manual = form.querySelector('input[name=source][value=manual]');
      if (manual) manual.checked = true;
    });
  };
  img.src = imgUrl;
  if (!hasMeters) return;
  const live = document.getElementById("wm-live"), sel = document.getElementById("wm-meter");
  function refresh() {
    fetch("/api/mapa-wifi/meridla?vrstva=" + encodeURIComponent(band || "wifi"), { credentials: "same-origin" }).then((r) => r.json()).then(function (d) {
      const m = (d.meters || []).find((x) => String(x.id) === sel.value);
      if (!m) { live.textContent = ""; return; }
      live.textContent = Math.round(m.rssi) + " dBm, před " + m.age + " s" + (m.fresh ? "" : " – čeká se na novou hodnotu");
      live.className = "small " + (m.fresh ? "" : "muted");
    }).catch(function () {});
  }
  sel.addEventListener("change", refresh);
  refresh();
  setInterval(refresh, 5000);
}
