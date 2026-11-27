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

async function drawTimeline(canvasId, hours, deviceId) {
  const el = document.getElementById(canvasId);
  if (!el || !window.Chart) return;
  const qs = new URLSearchParams({ hours });
  if (deviceId) qs.set("device_id", deviceId);
  const res = await fetch("/api/timeline?" + qs);
  if (!res.ok) return;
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
