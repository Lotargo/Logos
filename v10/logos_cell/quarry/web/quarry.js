const $ = id => document.getElementById(id);
const format = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 2});
const state = {case: null, result: null, taskId: null, block: 0, hillshade: null, satellite: null, camera: null};
const labels = {greedy: "Жадный", mutation: "Мутации", exact: "Полный перебор"};
const exclusionLabels = {
  support: "недостаточно опорных наблюдений", mined: "архивная выемка",
  historical_restriction: "архивное ограничение", surveyed_disturbance: "выемка по съёмке", relief: "перепад выше порога",
};
const million = value => format.format(value / 1_000_000);

function node(tag, text) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
}

async function json(url, init) {
  const reply = await fetch(url, init);
  const data = await reply.json();
  if (!reply.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Ошибка HTTP ${reply.status}`);
  return data;
}

function contextFor(id) {
  const canvas = $(id);
  const {width, height} = canvas.getBoundingClientRect();
  const density = window.devicePixelRatio || 1;
  if (!width || !height) return null;
  canvas.width = Math.round(width * density);
  canvas.height = Math.round(height * density);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(density, 0, 0, density, 0, 0);
  return {ctx, width, height};
}

function createHillshade(grid) {
  const raster = document.createElement("canvas");
  const rows = raster.height = grid.length;
  const cols = raster.width = grid[0].length;
  const ctx = raster.getContext("2d");
  const image = ctx.createImageData(cols, rows);
  const heights = grid.flat();
  const min = Math.min(...heights), range = Math.max(...heights) - min || 1;
  for (let row = 0; row < rows; row++) {
    for (let col = 0; col < cols; col++) {
      const i = ((rows - row - 1) * cols + col) * 4;
      const dx = grid[row][Math.min(cols - 1, col + 1)] - grid[row][Math.max(0, col - 1)];
      const dy = grid[Math.min(rows - 1, row + 1)][col] - grid[Math.max(0, row - 1)][col];
      const tint = 10 + 21 * (grid[row][col] - min) / range + Math.max(-29, Math.min(29, 1.35 * (dx - dy)));
      image.data.set([239 - tint, 238 - tint, 224 - tint, 255], i);
    }
  }
  ctx.putImageData(image, 0, 0);
  return raster;
}

function polygonRings(geometry) {
  if (geometry.type === "Polygon") return [geometry.coordinates];
  if (geometry.type === "MultiPolygon") return geometry.coordinates;
  if (geometry.type === "GeometryCollection") return geometry.geometries.flatMap(polygonRings);
  return [];
}

function drawOverlay(ctx, geometry, camera, fill, stroke) {
  const [originX, originY] = state.case.bounds;
  for (const polygon of polygonRings(geometry)) {
    ctx.beginPath();
    for (const ring of polygon) {
      ring.forEach(([x, y], index) => {
        const px = camera.x + (x - originX) * camera.scale;
        const py = camera.y - (y - originY) * camera.scale;
        if (index === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.closePath();
    }
    ctx.fillStyle = fill;
    ctx.fill("evenodd");
    ctx.strokeStyle = stroke;
    ctx.stroke();
  }
}

function drawMap() {
  if (!state.case) return;
  const view = contextFor("map");
  if (!view) return;
  const {ctx, width, height} = view;
  const {cols, rows, block_m: size} = state.case;
  const scale = Math.min((width - 20) / (cols * size), (height - 20) / (rows * size));
  const x = (width - cols * size * scale) / 2, y = (height + rows * size * scale) / 2;
  const camera = state.camera = {x, y, scale};
  const side = size * scale;
  const scenario = Number($("scenario").value);
  const selected = new Set(state.result?.[$("method").value].blocks ?? []);
  const satellite = $("basemap").value === "satellite" && state.satellite;
  ctx.drawImage(satellite || state.hillshade, x, y - rows * side, cols * side, rows * side);
  for (const block of state.case.blocks) {
    const alpha = (0.16 + Math.min(24, block.scenarios[scenario].coal_m) / (satellite ? 105 : 50)).toFixed(2);
    const chosen = selected.has(block.id);
    if (chosen || !satellite || !block.exclusions.length) {
      ctx.fillStyle = chosen ? "rgba(28,146,131,.73)"
        : block.exclusions.length ? "rgba(245,245,238,.19)" : `rgba(166,116,57,${alpha})`;
      ctx.fillRect(x + block.col * side, y - (block.row + 1) * side, side, side);
    }
    ctx.strokeStyle = satellite ? "rgba(242,239,222,.30)" : "rgba(50,63,55,.23)";
    ctx.strokeRect(x + block.col * side, y - (block.row + 1) * side, side, side);
  }
  drawOverlay(ctx, state.case.historical_mined, camera, "rgba(170,93,86,.40)", "#9a6d62");
  drawOverlay(ctx, state.case.historical_restrictions, camera, "rgba(77,62,88,.30)", "#5f4d69");
  if (state.case.surveyed_disturbance) {
    drawOverlay(ctx, state.case.surveyed_disturbance, camera, "rgba(181,107,64,.55)", "#a06445");
  }
  ctx.save();
  ctx.setLineDash([5, 3]);
  ctx.lineWidth = 1.5;
  for (const permit of state.case.permits ?? []) {
    drawOverlay(ctx, permit.geometry, camera, "rgba(0,0,0,0)", satellite ? "#d9e7ee" : "#32637b");
  }
  ctx.restore();
  const active = state.case.blocks[state.block];
  ctx.beginPath();
  ctx.moveTo(x, y - (active.row + .5) * side);
  ctx.lineTo(x + cols * side, y - (active.row + .5) * side);
  ctx.strokeStyle = "#21687c";
  ctx.setLineDash([5, 4]);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.strokeStyle = "#173f48";
  ctx.lineWidth = 2;
  ctx.strokeRect(x + active.col * side, y - (active.row + 1) * side, side, side);
  ctx.fillStyle = "#222f2d";
  for (const well of state.case.observations) {
    ctx.beginPath();
    ctx.arc(x + well.x * scale, y - well.y * scale, 2.1, 0, Math.PI * 2);
    ctx.fill();
    if (satellite) {
      ctx.lineWidth = .65;
      ctx.strokeStyle = "#fbfaf5";
      ctx.stroke();
    }
  }
  ctx.fillStyle = "#fbfaf5";
  ctx.fillRect(width - scale * 1000 - 24, height - 35, scale * 1000 + 18, 25);
  ctx.fillStyle = "#293530";
  ctx.fillRect(width - scale * 1000 - 15, height - 17, scale * 1000, 2);
  ctx.font = "11px Segoe UI, sans-serif";
  ctx.textAlign = "right";
  ctx.fillText("1 км", width - 15, height - 21);
}

function drawProfile() {
  if (!state.case) return;
  const view = contextFor("profile");
  if (!view) return;
  const {ctx, width, height} = view;
  const block = state.case.blocks[state.block];
  const scenario = Number($("scenario").value);
  const size = state.case.block_m;
  const row = state.case.blocks.filter(item => item.row === block.row && !item.exclusions.includes("support"));
  const wells = state.case.observations.filter(item => Math.floor(item.y / size) === block.row);
  const depth = Math.ceil(Math.max(50, ...row.map(item => {
    const scenarioRow = item.scenarios[scenario];
    return scenarioRow.roof_m + scenarioRow.coal_m + scenarioRow.parting_m;
  }), ...wells.map(well => well.floor_m)) / 50) * 50;
  const sx = metre => 44 + metre / (size * state.case.cols) * (width - 60);
  const sy = value => 12 + value / depth * (height - 30);
  ctx.fillStyle = "rgba(35,122,119,.15)";
  ctx.fillRect(sx(block.x), sy(0), sx(size) - sx(0), sy(depth) - sy(0));
  ctx.font = "11px Segoe UI, sans-serif";
  ctx.fillStyle = "#51635a";
  for (let value = 0; value <= depth; value += depth / 4) {
    ctx.fillText(`${format.format(value)} м`, 4, sy(value) + 4);
    ctx.strokeStyle = "#d3d8cc";
    ctx.beginPath(); ctx.moveTo(sx(0), sy(value)); ctx.lineTo(width - 16, sy(value)); ctx.stroke();
  }
  for (const item of row) {
    const value = item.scenarios[scenario];
    const foot = value.roof_m + value.coal_m + value.parting_m;
    ctx.fillStyle = "#bd8f52";
    ctx.fillRect(sx(item.x), sy(value.roof_m), sx(size) - sx(0) - 1, Math.max(2, sy(foot) - sy(value.roof_m)));
  }
  ctx.strokeStyle = "#293830";
  ctx.lineWidth = 2;
  for (const well of wells) {
    ctx.beginPath(); ctx.moveTo(sx(well.x), sy(well.roof_m)); ctx.lineTo(sx(well.x), sy(well.floor_m)); ctx.stroke();
  }
  ctx.fillStyle = "#51635a";
  ctx.fillText("Запад", sx(0), height - 4);
  ctx.textAlign = "right";
  ctx.fillText("Восток", width - 16, height - 4);
}

function selectBlock(index) {
  state.block = index;
  $("block").value = String(index);
  const block = state.case.blocks[index];
  const value = block.scenarios[Number($("scenario").value)];
  const restrictions = block.exclusions.map(key => exclusionLabels[key]).join(", ");
  $("block-info").textContent = `Блок ${index + 1} · ближайшая скважина ${format.format(block.nearest_m)} м · ` +
    (restrictions ? `исключён · ${restrictions}` : `кровля ${format.format(value.roof_m)} м · мощность угля ${format.format(value.coal_m)} м`);
  if (block.lonlat) {
    const [lon, lat] = block.lonlat.map(coordinate => coordinate.toFixed(5));
    const wells = block.nearby_wells.map(well => well.id).join(", ");
    const permits = block.permits.map(hit => hit.id).join(", ");
    const overlap = permits ? ` · Пересечение с ${permits}` : "";
    $("block-evidence").textContent = `Центр ${lat}°, ${lon}° · ID ближайших скважин USGS ${wells}${overlap}`;
  }
  drawMap();
  drawProfile();
}

function renderResult() {
  if (!state.result) return;
  const scenario = Number($("scenario").value);
  const table = node("table");
  const header = table.createTHead().insertRow();
  for (const title of ["Метод", "Уголь, млн т", "Порода, млн м³"]) {
    const th = node("th", title);
    th.scope = "col";
    header.append(th);
  }
  const body = table.createTBody();
  for (const [method, label] of Object.entries(labels)) {
    const row = body.insertRow();
    const plan = state.result[method];
    const title = node("th", label);
    title.scope = "row";
    row.append(title, node("td", million(plan.coal_t[scenario])), node("td", million(plan.rock_m3[scenario])));
  }
  const footer = node("p", `Оценок поиска · ${state.result.evaluations}. Проверено перебором · ${state.result.exact_evaluations}.`);
  footer.className = "result-foot";
  $("result").replaceChildren(table, footer);
}

function renderValidation() {
  const validation = state.case.validation;
  const metrics = node("dl");
  metrics.className = "metrics";
  for (const [index, name] of ["Ошибка кровли", "Ошибка мощности"].entries()) {
    const box = node("div");
    box.append(node("dt", name), node("dd", `${format.format(validation.mae_m[index])} м`));
    metrics.append(box);
  }
  const copy = node("p", `Средняя абсолютная ошибка. Проверено ${validation.samples} наблюдений с исключением их зоны ${format.format(validation.holdout_grid_m / 1000)} км из подгонки.`);
  copy.className = "validation-copy";
  $("validation").replaceChildren(metrics, copy);
  if (validation.coal_test_holdouts?.length) {
    const largest = Math.max(...validation.coal_test_holdouts.map(row => Math.abs(row.error_m[0])));
    const test = node("p", `Отдельная проверка на угольных скважинах (${validation.coal_test_holdouts.length}). Максимальная ошибка кровли ${format.format(largest)} м учтена в проверке консервативного плана.`);
    test.className = "validation-copy";
    $("validation").append(test);
  }
}

function updateField() {
  if (!state.case.field_export || !state.result) return;
  const method = $("method").value;
  const selected = state.result[method].blocks;
  const covered = selected.filter(id => state.case.blocks[id].permits.length).length;
  $("field-summary").textContent = `Блоков в плане ${selected.length}. С пересечением разрешений ${covered}. В пакете координаты, журналы и проверка модели.`;
  const url = new URLSearchParams({case_revision: state.case.revision, method});
  if (state.taskId) url.set("task_id", state.taskId);
  $("download").href = `/v1/quarry/export?${url}`;
  $("download").hidden = false;
  $("field").hidden = false;
}

function installPlan(result, taskId = null) {
  state.result = result;
  state.taskId = taskId;
  renderResult();
  updateField();
  selectBlock(result[$("method").value].blocks[0]);
}

function setStatus(text, error = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", error);
}

$("scenario").addEventListener("change", () => { if (state.case) { renderResult(); selectBlock(state.block); } });
$("method").addEventListener("change", () => {
  if (!state.result) return;
  updateField();
  selectBlock(state.result[$("method").value].blocks[0]);
});
$("basemap").addEventListener("change", drawMap);
$("block").addEventListener("change", () => selectBlock(Number($("block").value)));
$("map").addEventListener("click", event => {
  if (!state.camera) return;
  const {x, y, scale} = state.camera;
  const side = state.case.block_m * scale;
  const col = Math.floor((event.offsetX - x) / side), row = Math.floor((y - event.offsetY) / side);
  if (col >= 0 && col < state.case.cols && row >= 0 && row < state.case.rows) selectBlock(row * state.case.cols + col);
});
new ResizeObserver(drawMap).observe($("map-frame"));
new ResizeObserver(drawProfile).observe($("profile-frame"));

$("plan-form").addEventListener("submit", async event => {
  event.preventDefault();
  $("submit").disabled = true;
  try {
    setStatus("Задание отправляется…");
    let task = await json("/v1/tasks", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({operation: "quarry.plan", input: {
        case_revision: state.case.revision, max_blocks: Number($("count").value),
        rock_budget_m3: Math.round(Number($("rock").value) * 1_000_000),
      }}),
    });
    const path = `/v1/tasks/${encodeURIComponent(task.task_id)}`;
    const deadline = Date.now() + 45000;
    while ((task.status === "queued" || task.status === "running") && Date.now() < deadline) {
      setStatus(task.status === "queued" ? "В очереди…" : "Проверяем конфигурации…");
      await new Promise(resolve => setTimeout(resolve, 180));
      task = await json(path);
    }
    if (task.status !== "succeeded") throw new Error(task.error?.message || "Сервис пока не вернул результат.");
    installPlan(task.result, task.task_id);
    setStatus(`Расчёт завершён · ${format.format(task.result.duration_ms)} мс`);
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    $("submit").disabled = false;
  }
});

function renderSources(data) {
  const {sentinel, permits, surveyed_disturbance: survey} = data.sources;
  $("permit-source").hidden = !permits;
  $("permit-key").hidden = !data.permits?.length;
  $("survey-key").hidden = !survey;
  $("assumptions").textContent = `Модельная масса в пласте при плотности ${format.format(data.density_t_m3)} т/м³. Проверка качества и плотности требует проб выбранных блоков.`;
  $("survey-status").textContent = survey
    ? `Фактическая выемка учтена по съёмке от ${survey.surveyed_on}.`
    : "Архивная выемка отражает данные на декабрь 2013 года. Остаток пласта требует сверки с актуальной съёмкой.";
  if (!sentinel) return;
  $("satellite-source").hidden = false;
  $("satellite-link").href = sentinel.url;
  const image = new Image();
  image.onload = () => {
    state.satellite = image;
    $("basemap").value = "satellite";
    $("basemap-control").hidden = false;
    $("imagery-note").textContent = `Copernicus Sentinel‑2 · ${sentinel.acquired_at.slice(0, 10)} · ${sentinel.pixel_m} м/пиксель`;
    $("imagery-note").hidden = false;
    drawMap();
  };
  image.onerror = () => {
    $("imagery-note").textContent = "Снимок недоступен. Показан рельеф USGS.";
    $("imagery-note").hidden = false;
  };
  image.src = `/v1/quarry/imagery/${encodeURIComponent(data.revision)}`;
}

async function start() {
  try {
    state.case = await json("/v1/quarry/case");
    const data = state.case;
    state.hillshade = createHillshade(data.terrain);
    $("facts").textContent = `${data.observations.length} скважин с пластом · ${data.eligible_blocks} блоков-кандидатов · шаг ${data.block_m}\u00a0м`;
    $("revision").textContent = `Снимок ${data.retrieved_at.slice(0, 10)} · ${data.revision}`;
    $("block").replaceChildren(...data.blocks.map(block => new Option(`Блок ${block.id + 1}`, block.id)));
    $("rock").min = Math.ceil(data.minimum_rock_m3 / 100000) / 10;
    $("rock").value = data.default_rock_budget_m3 / 1_000_000;
    renderSources(data);
    renderValidation();
    selectBlock(data.blocks.find(block => !block.exclusions.length).id);
    const reference = await fetch("/v1/quarry/reference");
    if (reference.ok) {
      const result = await reference.json();
      $("count").value = result.max_blocks;
      $("rock").value = result.rock_budget_m3 / 1_000_000;
      installPlan(result);
      setStatus("Показан сохранённый прогон");
    }
    $("submit").disabled = false;
  } catch (error) {
    setStatus(error.message, true);
  }
}

start();
