"use strict";

/* ------------------------------------------------------------------ data
   Two sources with one interface: the FastAPI backend when it's running,
   otherwise the static snapshot in data/demo.json (GitHub Pages).        */

const ApiSource = {
  mode: "api",
  async init() {
    const h = await fetch("api/health").then(r => (r.ok ? r.json() : Promise.reject()));
    this.lastIngested = h.last_ingested;
  },
  machines: () => fetch("api/machines").then(r => r.json()),
  materials: () => fetch("api/materials").then(r => r.json()),
  runs: q => fetch("api/runs?" + qs(q)).then(r => r.json()),
  run: id => fetch("api/runs/" + id).then(r => r.json()),
  csv: q => { location.href = "api/runs.csv?" + qs(q); },
  async changed() {
    const h = await fetch("api/health").then(r => r.json());
    const moved = h.last_ingested !== this.lastIngested;
    this.lastIngested = h.last_ingested;
    return moved;
  },
};

const StaticSource = {
  mode: "static",
  async init() {
    this.data = await fetch("data/demo.json").then(r => r.json());
  },
  machines() { return Promise.resolve(this.data.machines); },
  materials() { return Promise.resolve(this.data.materials); },
  runs(q) {
    return Promise.resolve(this.data.runs.filter(r =>
      (!q.machine || r.machine_serial === q.machine) &&
      (!q.material || r.material === q.material) &&
      (!q.start || r.measured_at >= q.start) &&
      (!q.end || r.measured_at <= q.end)));
  },
  run(id) {
    const r = this.data.runs.find(x => x.id === id);
    return Promise.resolve({ ...r, sizes: this.data.sizes, cum: r.cum100.map(c => c / 100) });
  },
  csv(q) {
    this.runs(q).then(rows => {
      const cols = ["measured_at", "machine_serial", "sample_name", "material", "d10", "d50", "d90",
                    "span", "d43", "d32", "uniformity", "ssa", "metrics_source"];
      const body = rows.map(r => cols.map(c => JSON.stringify(r[c] ?? "")).join(","));
      const blob = new Blob([[cols.join(","), ...body].join("\n")], { type: "text/csv" });
      const a = Object.assign(document.createElement("a"),
        { href: URL.createObjectURL(blob), download: "psd-runs.csv" });
      a.click();
      URL.revokeObjectURL(a.href);
    });
  },
  changed: () => Promise.resolve(false),
};

const qs = q => new URLSearchParams(Object.entries(q).filter(([, v]) => v)).toString();

/* ------------------------------------------------- plain-language helpers */

const HAIR_UM = 70;

function sizeInWords(um) {
  if (um >= HAIR_UM * 1.5) return `about ${(um / HAIR_UM).toFixed(1)}× the width of a human hair`;
  if (um >= HAIR_UM * 0.75) return "about the width of a human hair";
  const n = Math.round(HAIR_UM / um);
  return `about 1/${n} the width of a human hair`;
}

function spreadInWords(span) {
  if (span < 1.2) return "Very uniform";
  if (span < 2) return "Fairly uniform";
  if (span < 3) return "Wide mix of sizes";
  return "Very wide mix of sizes";
}

function status(run, specs) {
  const s = specs[run.material];
  if (!s) return { key: "none", label: "No spec" };
  if (run.d50 > s.d50_max || run.d90 > s.d90_max) return { key: "coarse", label: "Too coarse" };
  if (run.d50 < s.d50_min) return { key: "fine", label: "Too fine" };
  return { key: "ok", label: "On spec" };
}

const fmt = (v, d = 1) => (v == null ? "–" : Number(v).toFixed(d));
const day = iso => iso.slice(0, 10);
const when = iso => new Date(iso).toLocaleString(undefined,
  { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

function frequency(sizes, cum) {
  const out = [];
  for (let i = 1; i < sizes.length; i++) {
    const w = Math.log10(sizes[i]) - Math.log10(sizes[i - 1]);
    out.push({ x: Math.sqrt(sizes[i - 1] * sizes[i]), y: (cum[i] - cum[i - 1]) / w / 10 });
  }
  return out;
}

/* ------------------------------------------------------------------ state */

const $ = id => document.getElementById(id);
const SWATCHES = ["#1f5fbf", "#c4312b", "#1a7f4b", "#a35a00"];
const PAGE = 60;

let src, machines = [], specs = {}, runs = [], picked = [], shown = PAGE, trendChart, distChart;

function query() {
  return {
    machine: $("machine").value,
    material: $("material").value,
    start: $("start").value,
    end: $("end").value ? $("end").value + "T23:59:59" : "",
  };
}

/* ------------------------------------------------------------------ render */

function renderKpis() {
  const latest = runs[runs.length - 1];
  if (!latest) {
    for (const k of ["d50", "span", "spec", "runs"]) { $("k-" + k).textContent = "–"; $("k-" + k + "-text").textContent = ""; }
    $("k-runs-text").textContent = "No measurements in this range.";
    return;
  }
  $("k-d50").textContent = `${fmt(latest.d50)} µm`;
  $("k-d50-text").textContent = `Latest result: half of the sample is finer than this, ${sizeInWords(latest.d50)}.`;
  $("k-span").textContent = spreadInWords(latest.span);
  $("k-span-text").textContent = `Span ${fmt(latest.span, 2)} on the latest result (lower is more uniform).`;
  const withSpec = runs.filter(r => specs[r.material]);
  const ok = withSpec.filter(r => status(r, specs).key === "ok").length;
  $("k-spec").textContent = withSpec.length ? `${Math.round((100 * ok) / withSpec.length)} %` : "–";
  $("k-spec-text").textContent = withSpec.length
    ? `${withSpec.length - ok} of ${withSpec.length} results outside the target band.`
    : "No specification set for this material.";
  $("k-runs").textContent = runs.length.toLocaleString();
  $("k-runs-text").textContent = `Most recent: ${when(latest.measured_at)}.`;
}

const LINE_COLORS = ["#90b0e6", "#c9b48a", "#a8c9b4", "#c7a3c4"];

function renderTrend() {
  // One line per material: different materials never share a line.
  const groups = {};
  for (const r of runs) (groups[r.material] ??= []).push(r);
  const datasets = Object.entries(groups).map(([name, rs], i) => {
    const points = rs.map(r => ({ x: Date.parse(r.measured_at), y: r.d50, id: r.id, st: status(r, specs).key }));
    return {
      label: name,
      data: points,
      showLine: true,
      borderColor: LINE_COLORS[i % LINE_COLORS.length],
      backgroundColor: LINE_COLORS[i % LINE_COLORS.length],
      borderWidth: 1.2,
      pointRadius: runs.length > 300 ? 2 : 3,
      pointHoverRadius: 6,
      pointBackgroundColor: points.map(p => (p.st === "coarse" ? "#c4312b" : p.st === "fine" ? "#a35a00" : "#1f5fbf")),
      pointBorderWidth: 0,
      order: 1,
      kind: "run",
    };
  });
  const s = specs[$("material").value];
  if (s && runs.length) {
    const xs = [Date.parse(runs[0].measured_at), Date.parse(runs[runs.length - 1].measured_at)];
    const band = { borderColor: "rgba(26,127,75,.45)", borderDash: [5, 4], borderWidth: 1, pointRadius: 0, showLine: true, order: 2 };
    datasets.push(
      { ...band, label: "Spec min", data: xs.map(x => ({ x, y: s.d50_min })) },
      { ...band, label: "Spec max", data: xs.map(x => ({ x, y: s.d50_max })), fill: "-1", backgroundColor: "rgba(26,127,75,.07)" },
    );
  }
  trendChart.data.datasets = datasets;
  const xs = runs.map(r => Date.parse(r.measured_at));
  Object.assign(trendChart.options.scales.x, xs.length ? { min: Math.min(...xs), max: Math.max(...xs) } : { min: undefined, max: undefined });
  trendChart.options.plugins.legend.display = Object.keys(groups).length > 1;
  trendChart.update();
}

async function renderDist() {
  const full = await Promise.all(picked.map(id => src.run(id)));
  distChart.data.datasets = full.map((r, i) => ({
    label: `${r.sample_name} (${day(r.measured_at)})`,
    data: frequency(r.sizes, r.cum),
    borderColor: SWATCHES[i],
    backgroundColor: SWATCHES[i] + "18",
    fill: full.length === 1,
    borderWidth: 2,
    pointRadius: 0,
    tension: 0.25,
  }));
  distChart.update();
  const r = full[0];
  $("dist-hint").textContent = r
    ? `${r.sample_name}: 10 % finer than ${fmt(r.d10)} µm, half finer than ${fmt(r.d50)} µm, 90 % finer than ${fmt(r.d90)} µm.`
    : "Pick a measurement to see its distribution.";
}

function renderTable() {
  const rows = runs.slice().reverse().slice(0, shown);
  $("rows").innerHTML = rows.length ? rows.map(r => {
    const st = status(r, specs);
    const i = picked.indexOf(r.id);
    return `<tr data-id="${r.id}" class="${i >= 0 ? "picked" : ""}" style="${i >= 0 ? `--swatch:${SWATCHES[i]}` : ""}">
      <td>${when(r.measured_at)}</td><td>${esc(r.sample_name)}</td><td>${esc(r.material)}</td>
      <td class="num">${fmt(r.d50, 2)}</td><td class="num">${fmt(r.d10, 2)} / ${fmt(r.d90, 1)}</td>
      <td>${spreadInWords(r.span)}</td><td><span class="pill ${st.key}">${st.label}</span></td></tr>`;
  }).join("") : `<tr><td colspan="7" class="empty">No measurements match these filters.</td></tr>`;
  $("more").hidden = runs.length <= shown;
}

const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function refresh() {
  runs = await src.runs(query());
  const ids = new Set(runs.map(r => r.id));
  picked = picked.filter(id => ids.has(id));
  if (!picked.length && runs.length) picked = [runs[runs.length - 1].id];
  shown = PAGE;
  renderKpis();
  renderTrend();
  renderTable();
  await renderDist();
}

function togglePick(id) {
  const i = picked.indexOf(id);
  if (i >= 0) picked.splice(i, 1);
  else { picked.push(id); if (picked.length > SWATCHES.length) picked.shift(); }
  renderTable();
  renderDist();
}

/* ------------------------------------------------------------------ controls */

function fillMaterials() {
  const m = machines.find(x => x.serial === $("machine").value);
  const names = [...new Set(m?.materials ?? Object.keys(specs))];
  $("material").innerHTML = `<option value="">All materials</option>` +
    names.map(n => `<option>${esc(n)}</option>`).join("");
  if (names.length) $("material").value = names[0];
}

function setRange(days) {
  const m = machines.find(x => x.serial === $("machine").value);
  if (!m || !m.last) { $("start").value = $("end").value = ""; return; }
  const end = new Date(m.last);
  $("end").value = day(m.last);
  $("start").value = days ? day(new Date(end - days * 864e5).toISOString()) : day(m.first);
  document.querySelectorAll(".quick button").forEach(b => b.setAttribute("aria-pressed", String(+b.dataset.days === days)));
}

function clearQuick() {
  document.querySelectorAll(".quick button").forEach(b => b.setAttribute("aria-pressed", "false"));
}

function makeCharts() {
  Chart.defaults.font.family = getComputedStyle(document.documentElement).fontFamily;
  Chart.defaults.color = "#5f6b7d";
  const grid = { color: "#eef1f5" };
  trendChart = new Chart($("trend"), {
    type: "scatter",
    data: { datasets: [] },
    options: {
      maintainAspectRatio: false,
      animation: { duration: 250 },
      plugins: {
        legend: { display: false, labels: { boxWidth: 12, filter: l => !l.text.startsWith("Spec") } },
        tooltip: {
          filter: item => item.dataset.kind === "run",
          callbacks: {
            title: items => when(new Date(items[0].raw.x).toISOString()),
            label: item => `${item.dataset.label}: median ${fmt(item.raw.y, 2)} µm`,
          },
        },
      },
      scales: {
        x: { type: "linear", grid, ticks: { maxTicksLimit: 7, callback: v => new Date(v).toLocaleDateString(undefined, { day: "numeric", month: "short" }) } },
        y: { grid, title: { display: true, text: "Median size (µm)" } },
      },
      onClick: (_, els) => {
        const el = els.find(e => trendChart.data.datasets[e.datasetIndex].kind === "run");
        if (el) togglePick(trendChart.data.datasets[el.datasetIndex].data[el.index].id);
      },
    },
  });
  distChart = new Chart($("dist"), {
    type: "line",
    data: { datasets: [] },
    options: {
      maintainAspectRatio: false,
      animation: { duration: 250 },
      parsing: false,
      plugins: {
        legend: { position: "bottom", labels: { boxWidth: 12 } },
        tooltip: { callbacks: { title: items => `${fmt(items[0].raw.x, 2)} µm`, label: i => `${i.dataset.label}: ${fmt(i.raw.y, 2)} %` } },
      },
      scales: {
        x: { type: "logarithmic", min: 0.1, max: 2000, grid, title: { display: true, text: "Particle size (µm, log scale)" },
             ticks: { maxRotation: 0, autoSkip: false, callback: v => ([0.1, 1, 10, 100, 1000].includes(v) ? v : "") } },
        y: { beginAtZero: true, grid, title: { display: true, text: "Share of sample (%)" } },
      },
    },
  });
}

async function boot() {
  const pagesHost = location.hostname.endsWith("github.io");   // static demo: no API to probe
  try { if (pagesHost) throw 0; await ApiSource.init(); src = ApiSource; }
  catch { await StaticSource.init(); src = StaticSource; }

  const mode = $("mode");
  mode.textContent = src.mode === "api" ? "Live · auto-updating" : "Demo · synthetic data";
  mode.classList.toggle("live", src.mode === "api");

  const materials = await src.materials();
  specs = Object.fromEntries(materials.map(m => [m.name, m]));
  machines = await src.machines();
  const all = await src.runs({});
  for (const m of machines) m.materials = [...new Set(all.filter(r => r.machine_serial === m.serial).map(r => r.material))];

  $("machine").innerHTML = machines.map(m =>
    `<option value="${esc(m.serial)}">${esc(m.name)}${m.location ? " · " + esc(m.location) : ""}</option>`).join("");
  // Deep links: ?machine=SERIAL&days=N (0 = all) open a specific view.
  const params = new URLSearchParams(location.search);
  if (machines.some(m => m.serial === params.get("machine"))) $("machine").value = params.get("machine");
  makeCharts();
  fillMaterials();
  setRange(params.has("days") ? +params.get("days") : 30);

  $("machine").addEventListener("change", () => { picked = []; fillMaterials(); setRange(30); refresh(); });
  $("material").addEventListener("change", () => { picked = []; refresh(); });
  for (const id of ["start", "end"]) $(id).addEventListener("change", () => { clearQuick(); refresh(); });
  document.querySelectorAll(".quick button").forEach(b =>
    b.addEventListener("click", () => { setRange(+b.dataset.days); refresh(); }));
  $("rows").addEventListener("click", e => { const tr = e.target.closest("tr[data-id]"); if (tr) togglePick(tr.dataset.id); });
  $("more").addEventListener("click", () => { shown += PAGE; renderTable(); });
  $("csv").addEventListener("click", () => src.csv(query()));

  await refresh();

  if (src.mode === "api") {
    setInterval(async () => {
      if (await src.changed()) {
        const fresh = await src.machines();
        for (const m of fresh) m.materials = machines.find(x => x.serial === m.serial)?.materials ?? [];
        machines = fresh;
        const m = machines.find(x => x.serial === $("machine").value);
        if (m?.last && day(m.last) > $("end").value) $("end").value = day(m.last);   // widen to include new data
        mode.textContent = "New result received";
        mode.classList.add("flash");
        setTimeout(() => { mode.textContent = "Live · auto-updating"; mode.classList.remove("flash"); }, 4000);
        await refresh();
      }
    }, 15000);
  }
}

boot();
