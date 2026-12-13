/* Дашборд паспортов GLB: таблица, фильтры, карточка файла. Данные — window.GLB_ASSETS. */

const DATA = window.GLB_ASSETS;
const MB = 1024 * 1024;

const state = {
  sort: "size",
  desc: true,
  query: "",
  filters: new Set(),
};

/* ---------- подготовка строк ---------- */

function maxTexture(asset) {
  return (asset.images || []).reduce((best, image) => Math.max(best, image.width || 0), 0);
}

function textureBytes(asset) {
  return (asset.images || []).reduce((sum, image) => sum + (image.bytes || 0), 0);
}

function row(asset) {
  const clips = asset.animations || [];
  const bounds = asset.bounds;
  const height = bounds ? bounds.max[1] - bounds.min[1] : 0;
  const size = bounds
    ? [bounds.max[0] - bounds.min[0], height, bounds.max[2] - bounds.min[2]]
    : null;
  return {
    asset,
    name: asset.name || "",
    path: asset.path || "",
    size: asset.size || 0,
    triangles: asset.triangles || 0,
    meshes: asset.meshes || 0,
    materials: asset.materials || 0,
    images: (asset.images || []).length,
    maxTexture: maxTexture(asset),
    textureBytes: textureBytes(asset),
    skins: asset.skins || 0,
    clips: clips.length,
    longest: clips.reduce((best, clip) => Math.max(best, clip.seconds || 0), 0),
    height,
    dims: size,
    broken: Boolean(asset.error),
  };
}

/* ---------- форматирование ---------- */

const spaces = (value) => Math.round(value).toString().replace(/\B(?=(\d{3})+(?!\d))/g, " ");
const one = (value) => (value >= 100 ? Math.round(value) : value.toFixed(1));
const mb = (bytes) => one(bytes / MB);

/* ---------- отрисовка ---------- */

function summarize(rows) {
  const totalBytes = rows.reduce((sum, item) => sum + item.size, 0);
  const totalTris = rows.reduce((sum, item) => sum + item.triangles, 0);
  const totalTex = rows.reduce((sum, item) => sum + item.textureBytes, 0);
  const plates = rows.reduce((sum, item) => sum + item.images, 0);
  const broken = rows.filter((item) => item.broken).length;
  const cards = [
    ["файлов", spaces(rows.length)],
    ["объём", `${mb(totalBytes)} МБ`],
    ["треугольников", spaces(totalTris)],
    ["карт", `${spaces(plates)} (${mb(totalTex)} МБ)`],
    ["уникальных карт", spaces(DATA.uniqueTextures || 0)],
    ["дубли карт", `${mb(DATA.duplicatedTextureBytes || 0)} МБ`],
    ["битых", spaces(broken)],
  ];
  document.getElementById("cards").innerHTML = cards
    .map(([label, value]) => `<div class="card"><b>${value}</b><span>${label}</span></div>`)
    .join("");
}

function passes(item) {
  const text = state.query.trim().toLowerCase();
  if (text && !item.path.toLowerCase().includes(text)) return false;
  const filters = state.filters;
  if (filters.has("big") && item.size < 50 * MB) return false;
  if (filters.has("heavy") && item.triangles < 500000) return false;
  if (filters.has("bigtexture") && item.maxTexture < 2048) return false;
  if (filters.has("skinned") && item.skins === 0) return false;
  if (filters.has("animated") && item.clips === 0) return false;
  if (filters.has("broken") && !item.broken) return false;
  return true;
}

function compare(a, b) {
  const key = state.sort;
  const left = a[key];
  const right = b[key];
  const result = typeof left === "string" ? left.localeCompare(right, "ru") : left - right;
  return state.desc ? -result : result;
}

function shortPath(item) {
  const parts = item.path.split(/[\\/]/);
  const folder = parts.length > 1 ? parts[parts.length - 2] : "";
  return `${item.name} <span>${folder ? "/" + folder : ""}</span>`;
}

function render() {
  const rows = ALL.filter(passes).sort(compare);
  document.getElementById("count").textContent =
    `${spaces(rows.length)} из ${spaces(ALL.length)} файлов`;
  document.getElementById("empty").hidden = rows.length > 0;
  document.getElementById("rows").innerHTML = rows
    .map((item, index) => {
      const dims = item.dims
        ? item.dims.map((value) => one(value)).join(" × ")
        : "—";
      const tris = item.broken
        ? '<td class="num bad">ошибка</td>'
        : `<td class="num">${spaces(item.triangles)}</td>`;
      return `<tr data-index="${index}">
        <td class="path" title="${item.path.replace(/"/g, "&quot;")}">${shortPath(item)}</td>
        <td class="num">${mb(item.size)}</td>
        ${tris}
        <td class="num">${item.meshes}</td>
        <td class="num">${item.materials}</td>
        <td class="num">${item.images}</td>
        <td class="num">${item.maxTexture || "—"}</td>
        <td class="num">${mb(item.textureBytes)}</td>
        <td class="num">${item.skins}</td>
        <td class="num">${item.clips}${item.clips ? ` <span class="muted">${one(item.longest)}s</span>` : ""}</td>
        <td class="num">${dims}</td>
      </tr>`;
    })
    .join("");

  document.querySelectorAll("#rows tr").forEach((tr) => {
    tr.addEventListener("click", () => openDetail(rows[Number(tr.dataset.index)]));
  });

  for (const th of document.querySelectorAll("thead th")) {
    th.classList.toggle("sorted", th.dataset.sort === state.sort);
    th.dataset.arrow = th.dataset.sort === state.sort ? (state.desc ? " ↓" : " ↑") : "";
  }
  document.querySelectorAll("thead th").forEach((th) => {
    if (th.dataset.sort === state.sort) th.textContent = th.textContent.replace(/ [↓↑]$/, "") + th.dataset.arrow;
  });
}

/* ---------- карточка файла ---------- */

function openDetail(item) {
  const asset = item.asset;
  const panel = document.getElementById("detail");
  document.getElementById("detail-title").textContent = asset.path;
  const rowsTextures = (asset.images || [])
    .map((image) => {
      const size = image.width && image.height ? `${image.width} × ${image.height}` : "—";
      const flag = image.width >= 2048 ? ' class="warn"' : "";
      return `<tr><td>${image.name || "(без имени)"}</td><td${flag}>${size}</td>
        <td class="num">${one(image.bytes / 1024)} КБ</td><td><code>${image.sha1.slice(0, 8)}</code></td></tr>`;
    })
    .join("");
  const clips = (asset.animations || [])
    .map((clip) => `<tr><td>${clip.name}</td><td class="num">${clip.seconds} s</td>
      <td class="num">${clip.channels}</td></tr>`)
    .join("");
  const bounds = asset.bounds
    ? `min ${asset.bounds.min.map(one).join(", ")} · max ${asset.bounds.max.map(one).join(", ")}`
    : "—";
  const extensions = (asset.extensions || []).join(", ") || "нет";

  document.getElementById("detail-body").innerHTML = `
    <div class="kv">
      <div>объём</div><div>${mb(asset.size)} МБ (${spaces(asset.size)} Б)</div>
      <div>треугольники</div><div>${spaces(asset.triangles || 0)}</div>
      <div>меши / узлы</div><div>${asset.meshes} / ${asset.nodes}</div>
      <div>материалы</div><div>${asset.materials}</div>
      <div>скины</div><div>${asset.skins}</div>
      <div>габариты</div><div>${item.dims ? item.dims.map(one).join(" × ") + " м" : "—"}</div>
      <div>bbox</div><div><code>${bounds}</code></div>
      <div>генератор</div><div>${asset.generator || "—"}</div>
      <div>расширения</div><div>${extensions}</div>
      <div>разбор</div><div>${asset.seconds} s</div>
    </div>
    <h3>Карты (${(asset.images || []).length})</h3>
    <table><thead><tr><th>Имя</th><th>Размер</th><th class="num">Байты</th><th>sha1</th></tr></thead>
      <tbody>${rowsTextures || '<tr><td colspan="4" class="muted">нет карт</td></tr>'}</tbody></table>
    <h3>Клипы (${(asset.animations || []).length})</h3>
    <table><thead><tr><th>Имя</th><th class="num">Длина</th><th class="num">Каналы</th></tr></thead>
      <tbody>${clips || '<tr><td colspan="3" class="muted">нет клипов</td></tr>'}</tbody></table>`;
  panel.hidden = false;
}

/* ---------- события ---------- */

document.getElementById("query").addEventListener("input", (event) => {
  state.query = event.target.value;
  render();
});

for (const button of document.querySelectorAll("#chips button")) {
  button.addEventListener("click", () => {
    const key = button.dataset.filter;
    if (state.filters.has(key)) state.filters.delete(key);
    else state.filters.add(key);
    button.classList.toggle("active", state.filters.has(key));
    render();
  });
}

for (const th of document.querySelectorAll("thead th")) {
  th.addEventListener("click", () => {
    const key = th.dataset.sort;
    if (state.sort === key) state.desc = !state.desc;
    else {
      state.sort = key;
      state.desc = key === "size" || key === "triangles" || key === "textureBytes";
    }
    render();
  });
}

document.getElementById("close").addEventListener("click", () => {
  document.getElementById("detail").hidden = true;
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") document.getElementById("detail").hidden = true;
});

/* ---------- старт ---------- */

const ALL = DATA ? DATA.assets.map(row) : [];

if (!DATA) {
  document.getElementById("stamp").textContent =
    "данные не найдены: запусти python tools/scan_glb.py --roots <папка> --out data";
} else {
  document.getElementById("stamp").textContent =
    `снято ${DATA.generated} · корни: ${DATA.roots.join(", ")}`;
  summarize(ALL);
  render();
}
