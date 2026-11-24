const $ = id => document.getElementById(id);
const canvas = $("map");
const context = canvas.getContext("2d");
const basemap = new Image();
const format = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 1});
const state = { case: null, result: null, exact: null, benchmark: null, study: null, timedStudy: null, selected: null, zoom: 1, x: 0, y: 0 };
let buildings = [];
let drag = null;
let camera = { width: 0, height: 0, x: 0, y: 0, scale: 1 };

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function read(url, init) {
  const reply = await fetch(url, init);
  const data = await reply.json();
  if (!reply.ok) throw new Error(typeof data.detail === "string" ? data.detail : `Ошибка HTTP ${reply.status}`);
  return data;
}

function status(message, failed = false) {
  $("status").textContent = message;
  $("status").classList.toggle("failure", failed);
}

function pathsFor(building) {
  const path = new Path2D();
  for (const polygon of building.rings) {
    for (const ring of polygon) {
      path.moveTo(ring[0][0], -ring[0][1]);
      for (const [x, y] of ring.slice(1)) path.lineTo(x, -y);
      path.closePath();
    }
  }
  return path;
}

function sceneSize() {
  const [x0, y0, x1, y1] = state.case.bounds;
  return [x1 - x0, y1 - y0];
}

function selectedLayout() {
  if (!state.result) return null;
  return $("layout").value === "exact" ? state.exact?.plan : state.result[$("layout").value];
}

function draw() {
  if (!state.case) return;
  const {width, height} = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const density = window.devicePixelRatio || 1;
  const rasterWidth = Math.round(width * density);
  const rasterHeight = Math.round(height * density);
  if (canvas.width !== rasterWidth || canvas.height !== rasterHeight) {
    canvas.width = rasterWidth;
    canvas.height = rasterHeight;
  }
  const [east, north] = sceneSize();
  const scale = Math.min(width / east, height / north) * state.zoom;
  camera = {width, height, scale, x: (width - east * scale) / 2 + state.x, y: (height + north * scale) / 2 + state.y};
  context.setTransform(density, 0, 0, density, 0, 0);
  context.clearRect(0, 0, width, height);
  context.save();
  context.translate(camera.x, camera.y);
  context.scale(scale, scale);
  if (basemap.complete && basemap.naturalWidth) {
    const [left, bottom, right, top] = state.case.map_bounds_m;
    context.globalAlpha = .82;
    context.drawImage(basemap, left, -top, right - left, top - bottom);
    context.globalAlpha = 1;
  }
  context.lineWidth = 1.5 / scale;
  context.strokeStyle = "rgba(25,49,66,.7)";
  context.setLineDash([5 / scale, 4 / scale]);
  context.strokeRect(0, -north, east, north);
  context.setLineDash([]);
  const plan = selectedLayout();
  const margins = plan?.margin_db[Number($("scenario").value)];
  context.lineWidth = 0.6 / scale;
  context.strokeStyle = "rgba(20,49,60,.62)";
  buildings.forEach((path, index) => {
    const value = margins?.[index];
    context.fillStyle = value === undefined ? "rgba(85,113,121,.31)"
      : value < 0 ? "rgba(181,91,96,.76)" : value < 3 ? "rgba(210,146,52,.84)" : "rgba(22,112,154,.76)";
    context.fill(path, "evenodd");
    context.stroke(path);
  });
  if (state.selected !== null) {
    context.lineWidth = 2.1 / scale;
    context.strokeStyle = "#102a35";
    context.stroke(buildings[state.selected]);
  }
  context.restore();

  function marker(index, text) {
    const [x, y] = state.case.buildings[index].point;
    const sx = camera.x + x * scale, sy = camera.y - y * scale;
    context.beginPath();
    context.arc(sx, sy, text ? 12 : 4, 0, Math.PI * 2);
    context.fillStyle = text ? "#154354" : "#edf6f5";
    context.fill();
    context.lineWidth = text ? 2.5 : 1.3;
    context.strokeStyle = text ? "#fff" : "#154354";
    context.stroke();
    if (text) {
      context.fillStyle = "#fff";
      context.font = "700 12px Segoe UI, sans-serif";
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillText(text, sx, sy);
    }
  }
  state.case.candidate_indices.forEach(index => marker(index, ""));
  for (const site of plan?.sites ?? []) {
    if (site.azimuth_deg == null) continue;
    const [x, y] = state.case.buildings[site.building_index].point;
    const sx = camera.x + x * scale, sy = camera.y - y * scale;
    const angle = (site.azimuth_deg - 90) * Math.PI / 180;
    const beam = state.case.beamwidth_deg * Math.PI / 360;
    context.beginPath();
    context.moveTo(sx, sy);
    context.arc(sx, sy, 62, angle - beam, angle + beam);
    context.closePath();
    context.fillStyle = "rgba(18,73,92,.22)";
    context.strokeStyle = "#17485b";
    context.lineWidth = 1.2;
    context.fill();
    context.stroke();
  }
  plan?.sites.forEach((site, i) => marker(site.building_index, String(i + 1)));

  const metres = scale * 200 > width / 3 ? 50 : 200;
  const edge = width - 14, y = height - 17, length = metres * scale;
  context.fillStyle = "#fcfdfbeb";
  context.fillRect(edge - length - 9, y - 19, length + 16, 26);
  context.fillStyle = "#253e49";
  context.fillRect(edge - length, y, length, 2);
  context.font = "11px Segoe UI, sans-serif";
  context.textAlign = "right";
  context.textBaseline = "bottom";
  context.fillText(`${metres} м`, edge, y - 3);
}

function selectBuilding(index) {
  state.selected = index;
  const label = $("map-label");
  label.hidden = index === null;
  if (index !== null) {
    const b = state.case.buildings[index];
    const margin = selectedLayout()?.margin_db[Number($("scenario").value)][index];
    const floors = state.case.scenarios[Number($("scenario").value)].unknown_building_floors;
    const estimate = b.floors === null ? `${floors} эт. по сценарию` : `${b.floors} эт. · высота по этажности`;
    label.textContent = `${b.address || b.id} · ${estimate}${margin === undefined ? "" : ` · запас ${format.format(margin)} дБ`}`;
  }
  draw();
}

function renderStations() {
  const list = $("stations");
  list.replaceChildren();
  if (!selectedLayout()) return;
  for (const [index, site] of selectedLayout().sites.entries()) {
    const b = state.case.buildings[site.building_index];
    const button = element("button", `${index + 1}. ${b.address || b.id}`);
    button.type = "button";
    const [lon, lat] = b.coordinates;
    const settings = [`Мачта ${site.mast_m} м`, `азимут ${site.azimuth_deg}°`, `${site.install_cost} у. е.`];
    button.append(element("small", settings.join(" · ")), element("small", `${lat.toFixed(5)}, ${lon.toFixed(5)}`));
    button.addEventListener("click", () => {
      reset();
      selectBuilding(site.building_index);
    });
    const row = element("li");
    row.append(button);
    list.append(row);
  }
}

function renderResult() {
  if (!state.result) return;
  const total = state.case.buildings.length;
  const scenario = Number($("scenario").value);
  const table = element("table");
  table.setAttribute("aria-label", "Сравнение покрытия по сценариям");
  const columns = [["Поиск", state.result.plan], ["Жадный", state.result.baseline]];
  if (state.exact) columns.push(["Точный", state.exact.plan]);
  const head = table.createTHead().insertRow();
  for (const name of ["Сценарий", ...columns.map(item => item[0])]) {
    const cell = element("th", name);
    cell.scope = "col";
    head.append(cell);
  }
  const rows = table.createTBody();
  for (const [index, level] of state.case.scenarios.entries()) {
    const row = rows.insertRow();
    row.classList.toggle("active", index === scenario);
    const cell = element("th", level.label);
    cell.scope = "row";
    row.append(cell);
    for (const [, layout] of columns) row.append(element("td", `${format.format(layout.coverage[index] * 100 / total)}%`));
  }
  const first = state.result.trace[0][1];
  const best = Math.min(...state.result.plan.coverage);
  $("result").replaceChildren(table,
    element("p", `${best} из ${total} зданий в худшем сценарии`, "delta"),
    element("p", `Старт ${first} → итог ${best} · ${state.result.evaluations} оценок`, "trace"),
    element("p", `Поиск ${format.format(state.result.duration_ms)} мс · жадный ${format.format(state.result.baseline_duration_ms)} мс`, "trace"),
    element("p", `Стоимость ${state.result.plan.install_cost} / ${state.result.install_budget} у. е. · жадный ${state.result.baseline.install_cost} у. е.`, "trace"),
  );
}

function renderPlan(result, exact) {
  state.result = result;
  state.exact = exact;
  const layouts = $("layout");
  layouts.replaceChildren(new Option("Мутационный поиск", "plan"), new Option("Жадный выбор", "baseline"));
  if (exact) layouts.append(new Option("Полный перебор", "exact"));
  layouts.disabled = false;
  renderResult();
  renderStations();
  selectBuilding(null);
}

function reset() {
  state.zoom = 1;
  state.x = 0;
  state.y = 0;
  draw();
}

function zoomBy(amount) {
  state.zoom = Math.max(1, Math.min(8, state.zoom * amount));
  if (state.zoom === 1) reset();
  else draw();
}

function updateMinimumBudget() {
  if (!state.case) return;
  const count = Number($("towers").value);
  const minimum = [...state.case.candidate_base_costs].sort((a, b) => a - b).slice(0, count).reduce((a, b) => a + b, 0);
  $("install-budget").min = minimum;
  $("minimum-budget").textContent = `Минимум для выбранного числа вышек · ${minimum} у. е.`;
}

function renderStudy() {
  const {study} = state;
  const pool = study.pools[Number($("study-pool").value)];
  $("study-note").textContent = `${study.towers} вышки · ${study.seeds.length} стартов мутаций · медианы покрытия и времени поиска. Подготовка модели ${format.format(pool.prep_ms)} мс.`;
  const table = element("table");
  const header = table.createTHead().insertRow();
  for (const title of ["Бюджет, у. е.", "Жадный", "Мутации · 1 200 оценок", "Мутации · столько же оценок, сколько у жадного"]) {
    const cell = element("th", title);
    cell.scope = "col";
    header.append(cell);
  }
  const body = table.createTBody();
  const show = (count, ms) => `${format.format(count * 100 / study.buildings)}% · ${format.format(ms)} мс`;
  for (const row of pool.comparisons) {
    const line = body.insertRow();
    line.append(element("td", String(row.install_budget)));
    const baseline = element("td", show(row.greedy.coverage[0], row.greedy.ms_median));
    baseline.append(element("small", `${row.greedy.evaluations} оценок`));
    line.append(baseline);
    for (const budget of [1200, row.greedy.evaluations]) {
      const result = row.evolution.find(group => group.evaluation_budget === budget);
      const cell = element("td", show(result.worst_buildings_median, result.ms_median));
      cell.append(element("small", `Лучше и быстрее · ${result.better_and_faster_runs} из ${study.seeds.length}`));
      const atDeadline = format.format(result.worst_at_greedy_ms_median * 100 / study.buildings);
      cell.append(element("small", `К времени жадного · ${atDeadline}% · лучше в ${result.better_by_greedy_ms_runs} из ${study.seeds.length}`));
      line.append(cell);
    }
  }
  $("study-results").replaceChildren(table);
}

function renderTimedStudy() {
  const study = state.timedStudy;
  const limit = Number($("timed-limit").value);
  $("timed-note").textContent = `${study.roofs} крыш · ${study.towers} вышки · ${study.seeds.length} запусков на метод. Обе фазы гибридов входят в общий лимит. Подготовка модели ${format.format(study.model_prep_ms)} мс отдельно.`;
  const methods = [["greedy", "Жадный"], ["mutation", "Мутации"], ["hybrid", "Гибрид"], ["adaptive", "Адаптивный"]]
    .filter(([method]) => study.comparisons[0]?.methods[method]);
  const table = element("table");
  const header = table.createTHead().insertRow();
  for (const title of ["Бюджет, у. е.", ...methods.map(([, title]) => title)]) {
    const cell = element("th", title);
    cell.scope = "col";
    header.append(cell);
  }
  const body = table.createTBody();
  for (const row of study.comparisons.filter(item => item.time_limit_ms === limit)) {
    const line = body.insertRow();
    line.append(element("td", String(row.install_budget)));
    for (const [method] of methods) {
      const result = row.methods[method];
      const coverage = result.coverage_median === null ? "Не завершён" : `${format.format(result.coverage_median)} из ${study.buildings}`;
      const cell = element("td", coverage);
      cell.append(element("small", `${result.completed} из ${study.seeds.length} с планом · ${format.format(result.elapsed_ms_median)} мс`));
      if (method === "hybrid" && row.hybrid_vs_mutation.pairs) {
        cell.append(element("small", `Побед над мутациями · ${row.hybrid_vs_mutation.wins} из ${row.hybrid_vs_mutation.pairs}`));
      }
      if (method === "adaptive") {
        cell.append(element("small", `Жадный завершён · ${result.greedy_ready}. План принят · ${result.seed_adoptions}.`));
      }
      line.append(cell);
    }
  }
  $("timed-results").replaceChildren(table);
}

$("layout").addEventListener("change", () => { renderStations(); selectBuilding(null); });
$("scenario").addEventListener("change", () => { renderResult(); selectBuilding(state.selected); });
$("towers").addEventListener("change", updateMinimumBudget);
$("study-pool").addEventListener("change", renderStudy);
$("timed-limit").addEventListener("change", renderTimedStudy);
$("zoom-in").addEventListener("click", () => zoomBy(1.4));
$("zoom-out").addEventListener("click", () => zoomBy(1 / 1.4));
$("zoom-fit").addEventListener("click", reset);
canvas.addEventListener("pointerdown", event => {
  drag = { id: event.pointerId, x: event.offsetX, y: event.offsetY, offsetX: state.x, offsetY: state.y };
  canvas.setPointerCapture(event.pointerId);
});
canvas.addEventListener("pointermove", event => {
  if (!drag || drag.id !== event.pointerId) return;
  state.x = drag.offsetX + event.offsetX - drag.x;
  state.y = drag.offsetY + event.offsetY - drag.y;
  draw();
});
canvas.addEventListener("pointerup", event => {
  if (drag && Math.hypot(event.offsetX - drag.x, event.offsetY - drag.y) < 4 && state.case) {
    context.save();
    context.resetTransform();
    const x = (event.offsetX - camera.x) / camera.scale;
    const y = (event.offsetY - camera.y) / camera.scale;
    const index = buildings.findIndex(path => context.isPointInPath(path, x, y, "evenodd"));
    context.restore();
    selectBuilding(index === -1 ? null : index);
  }
  drag = null;
});
canvas.addEventListener("pointercancel", () => { drag = null; });
new ResizeObserver(draw).observe($("map-frame"));
basemap.addEventListener("load", draw);

$("search").addEventListener("submit", async event => {
  event.preventDefault();
  const button = $("submit");
  const towers = Number($("towers").value);
  const install_budget = Number($("install-budget").value);
  button.disabled = true;
  try {
    status("Задание отправляется…");
    const submitted = await read("/v1/tasks", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({
        operation: "radio.plan", input: { case_revision: state.case.revision, towers, install_budget },
        max_evaluations: Number($("budget").value), seed: 42,
      }),
    });
    const path = `/v1/tasks/${encodeURIComponent(submitted.task_id)}`;
    const deadline = Date.now() + 45_000;
    let task = submitted;
    while ((task.status === "queued" || task.status === "running") && Date.now() < deadline) {
      status(task.status === "queued" ? "Ожидает воркера…" : "Оцениваем конфигурации…");
      await new Promise(resolve => setTimeout(resolve, 200));
      task = await read(path);
    }
    if (task.status !== "succeeded") throw new Error(task.error?.message || "Сервис пока не вернул результат.");
    const matchingBenchmark = state.benchmark?.towers === towers && state.benchmark.result.install_budget === install_budget;
    renderPlan(task.result, matchingBenchmark ? state.benchmark.exact : null);
    status(`Расчёт завершён · ${format.format(task.result.duration_ms)} мс поиска`);
  } catch (error) {
    status(error.message, true);
  } finally {
    button.disabled = false;
  }
});

async function initialize() {
  try {
    state.case = await read("/v1/radio/case");
    $("title").textContent = `Радиопокрытие · ${state.case.name}`;
    $("facts").textContent = `${state.case.buildings.length} зданий · ${state.case.candidate_indices.length} крыш-кандидатов · ${state.case.frequency_mhz} МГц`;
    $("source-date").textContent = `Снимок данных ${state.case.retrieved_at.slice(0, 10)} · ${state.case.revision}`;
    for (const [index, scenario] of state.case.scenarios.entries()) $("scenario").append(new Option(scenario.label, index));
    $("scenario").value = "2";
    buildings = state.case.buildings.map(pathsFor);
    $("install-budget").value = state.case.default_install_budget;
    updateMinimumBudget();
    basemap.src = `/v1/radio/basemap?revision=${encodeURIComponent(state.case.revision)}`;
    draw();
    $("submit").disabled = false;
    const reference = await fetch("/v1/radio/reference");
    if (reference.ok && !state.result && !$("submit").disabled) {
      const report = await reference.json();
      if (report.result.case_revision === state.case.revision) {
        state.benchmark = report;
        $("towers").value = String(report.towers);
        $("install-budget").value = report.result.install_budget;
        if ([...$("budget").options].some(option => Number(option.value) === report.budget)) {
          $("budget").value = String(report.budget);
        }
        updateMinimumBudget();
        renderPlan(report.result, report.exact);
        status("Показан сохранённый проверочный прогон");
      }
    }
    const studyResponse = await fetch("/v1/radio/study");
    if (studyResponse.ok) {
      state.study = await studyResponse.json();
      const select = $("study-pool");
      select.replaceChildren(...state.study.pools.map((pool, index) => new Option(String(pool.roofs), index)));
      select.value = String(state.study.pools.length - 1);
      $("study-panel").hidden = false;
      renderStudy();
    }
    const timedResponse = await fetch("/v1/radio/timed-study");
    if (timedResponse.ok) {
      state.timedStudy = await timedResponse.json();
      const limits = [...new Set(state.timedStudy.comparisons.map(row => row.time_limit_ms))];
      $("timed-limit").replaceChildren(...limits.map(limit => new Option(`${limit} мс`, limit)));
      $("timed-limit").value = "100";
      $("timed-study").hidden = false;
      renderTimedStudy();
    }
  } catch (error) {
    status(error.message, true);
  }
}

initialize();
