"use strict";
const $ = (selector) => document.querySelector(selector);
const all = (selector) => [...document.querySelectorAll(selector)];
const page = document.body.dataset.page;
const csrf = () => $('[name="csrfmiddlewaretoken"]')?.value || "";
const node = (tag, text, cls) => { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; if (cls) el.className = cls; return el; };
const date = (value) => value ? new Date(value).toLocaleString("ru-RU") : "—";
const reasons = {FORMAT_MISMATCH: "Фактический формат не совпадает с заявленным", UNKNOWN: "Формат не распознан", EMPTY: "Файл пуст", AMBIGUOUS: "Формат неоднозначен", MALFORMED_JSON: "Повреждённый JSON", MALFORMED_XML: "Повреждённый или запрещённый XML", JSON_SCHEMA_INVALID: "JSON не соответствует схеме", STRUCTURE_INVALID: "Структура не соответствует правилам", SCHEMA_VALID: "Структура соответствует правилам", FORMAT_FORBIDDEN: "Формат запрещён", BINARY_OR_CONTROL: "Недопустимые бинарные данные или управляющие символы", INVALID_ENCODING: "Недопустимая кодировка", CSV_COLUMNS_INVALID: "Столбцы CSV не соответствуют схеме", VALIDATOR_UNAVAILABLE: "Валидатор или последующая обработка недоступны", AUDIT_UNAVAILABLE: "Аудит недоступен", QUARANTINE_UNAVAILABLE: "Карантинное хранение не подтверждено"};
const reasonText = value => value ? (reasons[value] ? `${reasons[value]} (${value})` : value) : "Нет подтверждённого ответа";
const pill = (text, state = "neutral") => node("span", text, `pill ${state}`);
const state = (value) => ["MATCH", "VALID", "STORED", "MAIN"].includes(value) ? "good" : ["BLOCK", "INVALID", "QUARANTINE"].includes(value) ? "bad" : "neutral";
function notice(message = "") { const el = $("#notice"); if (!el) return; el.textContent = message; el.hidden = !message; }
async function request(path, options = {}, allowError = false) {
  const headers = {"X-CSRFToken": csrf(), ...(options.headers || {})};
  let response;
  try { response = await fetch(path, {...options, headers, credentials: "same-origin"}); }
  catch { throw new Error("Нет связи с веб-сервером. Успешная обработка не подтверждена."); }
  if (response.redirected) throw new Error("Сессия завершена. Войдите в систему заново.");
  let data;
  try { data = await response.json(); } catch { throw new Error("Сервер не подтвердил результат. Обновите страницу."); }
  if (!response.ok && !allowError) throw new Error(data.error || "Не удалось получить подтверждённые данные.");
  return data;
}
function empty(body, columns, message) { body.replaceChildren(); const row = node("tr"); const cell = node("td", message, "empty"); cell.colSpan = columns; row.append(cell); body.append(row); }
function accepted(item) { const r = item.result || {}; return item.http_status === 200 && r.decision === "STORED" && r.destination === "MAIN" && r.verdict?.format_result === "MATCH" && r.validation_result === "VALID"; }
function outcome(item) { return accepted(item) ? ["Сохранён", "good"] : item.http_status === 200 && item.result?.destination === "QUARANTINE" ? ["Заблокирован", "bad"] : ["Нет подтверждения", "neutral"]; }
async function history() {
  const body = $("#recent-body");
  try {
    const data = await request("/ui-api/submissions/"); body.replaceChildren();
    if (!data.items.length) return empty(body, 4, "Проверок пока нет. Загрузите файл или запустите сценарий.");
    for (const item of data.items) {
      const row = node("tr"), file = node("td"), link = node("a", item.filename, "filename");
      link.href = `/checks/?id=${encodeURIComponent(item.id)}`;
      if (page === "checks") link.addEventListener("click", (event) => { event.preventDefault(); showSaved(item.id); });
      file.append(link, node("span", item.object_id || "UUID не получен", "secondary-line mono"));
      const decision = node("td"); decision.append(pill(...outcome(item)));
      row.append(file, node("td", item.declared_format), decision, node("td", date(item.created_at))); body.append(row);
    }
  } catch (error) { empty(body, 4, error.message); }
}
async function refreshHealth() {
  const el = $("#services");
  try {
    const data = await request("/ui-api/health/"); el.replaceChildren();
    data.services.forEach((service, index) => {
      const row = node("div", undefined, `service-row ${service.name === "Format Guard" ? "guard-service" : ""}`);
      const name = node("span", undefined, "service-name"); name.append(node("span", String(index + 1).padStart(2, "0"), "service-icon"), node("span", service.name));
      row.append(name, pill(service.available ? "Доступен" : "Недоступен", service.available ? "good" : "bad")); el.append(row);
    });
  } catch (error) { el.replaceChildren(node("p", error.message, "muted")); }
}
async function refreshStats() {
  try {
    const data = await request("/ui-api/dashboard/");
    $("#stat-total").textContent = data.stats.total; $("#stat-accepted").textContent = data.stats.accepted;
    $("#stat-blocked").textContent = data.stats.blocked; $("#stat-percent").textContent = `${data.stats.blocked_percent.toLocaleString("ru-RU")} %`;
    $("#stats-note").textContent = `По журналу Audit & Alert. ${data.scope === "own" ? "Только ваши объекты." : "Все объекты приложения."} Без окончательного подтверждения: ${data.stats.unconfirmed}. Обновлено ${new Date().toLocaleTimeString("ru-RU")}.`;
  } catch (error) { for (const key of ["total", "accepted", "blocked", "percent"]) $("#stat-" + key).textContent = "—"; $("#stats-note").textContent = error.message; }
}
function stage(name, status, message) { const el = $(`[data-stage="${name}"]`); el.classList.remove("good", "bad"); if (status !== "neutral") el.classList.add(status); el.querySelector(".stage-result").textContent = message; }
function resetStages() { for (const key of ["ingestion", "guard", "validator", "router"]) stage(key, "neutral", "Не подтверждён"); }
function renderAudit(events = [], error = "") {
  const el = $("#result-events"); el.replaceChildren();
  if (error) el.append(node("p", error, "muted"));
  if (!events.length) { el.append(node("p", "Нет доступных событий этой проверки.", "muted")); return; }
  for (const row of events) {
    const p = row.payload, line = node("div", undefined, "audit-item");
    line.append(node("time", date(p.timestamp)), node("span", `${p.service} · ${p.event} · ${p.result} · ${p.reason}`)); el.append(line);
  }
}
function renderResult(item) {
  const r = item.result || {}, v = r.verdict || {}, success = accepted(item), confirmed = item.http_status === 200 && r.destination === "QUARANTINE";
  $("#result-panel").hidden = false; resetStages();
  $("#result-heading").textContent = success ? "Объект принят в основное хранилище" : confirmed ? "Объект заблокирован и изолирован" : "Успешная запись не подтверждена";
  const [label, color] = outcome(item); $("#result-badge").textContent = label; $("#result-badge").className = `pill ${color}`;
  $("#result-description").textContent = r.error || (success ? "Формат и структура прошли проверку. Storage Router подтвердил сохранение." : confirmed ? "Объект направлен в карантин. Основное хранилище не использовано." : "Проверьте доступность компонентов. Отсутствие ответа не доказывает отсутствие завершившейся операции.");
  if (item.object_id) stage("ingestion", "good", "UUID присвоен");
  if (v.format_result) stage("guard", state(v.format_result), v.format_result);
  if (["VALID", "INVALID"].includes(r.validation_result)) stage("validator", state(r.validation_result), r.validation_result);
  else stage("validator", "neutral", v.format_result === "BLOCK" ? "Не выполнялся" : "Не подтверждён");
  if (success) stage("router", "good", "Сохранён в MAIN");
  else if (confirmed) stage("router", "bad", "Изолирован в QUARANTINE");
  const details = $("#result-details"); details.replaceChildren();
  for (const [title, value] of [["Идентификатор запроса", item.object_id || "Не получен"], ["Файл", item.filename], ["Заявленный формат", item.declared_format], ["Фактический формат", v.actual_format || "Не определён"], ["Решение / хранилище", `${r.decision || "Не подтверждено"} / ${r.destination || "NONE"}`], ["Причина", reasonText(r.processing_reason || v.reason)]]) {
    const cell = node("div"); cell.append(node("dt", title), node("dd", value)); details.append(cell);
  }
  renderAudit(item.events, item.audit_error);
}
async function showSaved(id) { try { const data = await request(`/ui-api/submissions/${encodeURIComponent(id)}/`); renderResult(data); $("#result-panel").scrollIntoView({behavior: "smooth", block: "start"}); } catch (error) { notice(error.message); } }
function busy(value) { all("#upload-form button, [data-scenario]").forEach(button => button.disabled = value); }
async function send(path, options) {
  notice(); busy(true); $("#result-panel").hidden = false; resetStages(); $("#result-details").replaceChildren(); $("#result-events").replaceChildren();
  $("#result-heading").textContent = "Ожидаем ответ цепочки"; $("#result-description").textContent = "Этапы появятся после подтверждения сервисами.";
  $("#result-badge").textContent = "Запрос выполняется"; $("#result-badge").className = "pill neutral";
  try {
    const data = await request(path, {method: "POST", ...options}, true);
    if (data.scenario === "TC-05") {
      $("#result-heading").textContent = data.denied ? "Изменение правил запрещено" : "Ожидаемый отказ не подтверждён";
      $("#result-badge").textContent = `HTTP ${data.upstream_status}`; $("#result-badge").className = "pill " + (data.denied ? "good" : "bad");
      $("#result-description").textContent = "Реальный запрос изменения правил отправлен с ограниченной ролью. Файл в этом сценарии не загружается.";
      $("#result-events").append(node("p", data.audit_delivered ? "Audit & Alert подтвердил регистрацию запрещённой попытки. Полный журнал доступен администратору." : "Доставка события в аудит не подтверждена.", "muted"));
    } else if (data.id) { renderResult(data); await showSaved(data.id); }
    else { throw new Error(data.error || "Сервис не подтвердил результат."); }
  } catch (error) { notice(error.message); $("#result-heading").textContent = "Проверка не подтверждена"; $("#result-badge").textContent = "Нет подтверждения"; }
  finally { busy(false); await history(); }
}
function setupChecks() {
  const input = $("#file-input"), drop = $("#drop-zone");
  const filename = () => $("#file-label").textContent = input.files[0]?.name || "Выберите или перетащите файл";
  input.addEventListener("change", filename);
  drop.addEventListener("dragover", event => { event.preventDefault(); drop.classList.add("dragging"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("dragging"));
  drop.addEventListener("drop", event => { event.preventDefault(); drop.classList.remove("dragging"); if (event.dataTransfer.files.length === 1) { input.files = event.dataTransfer.files; filename(); } else notice("Загружайте по одному файлу."); });
  $("#upload-form").addEventListener("submit", event => { event.preventDefault(); send("/ui-api/upload/", {body: new FormData(event.currentTarget)}); });
  all("[data-scenario]").forEach(button => button.addEventListener("click", () => send(`/ui-api/demo/${button.dataset.scenario}/`)));
  $("#refresh-history").addEventListener("click", history); history();
  const id = new URLSearchParams(location.search).get("id"); if (id) showSaved(id);
}
function setupEvents() {
  let after = 0;
  async function load() {
    notice(); const form = $("#events-filter"), params = new URLSearchParams(new FormData(form));
    for (const key of ["start", "end"]) if (params.get(key)) params.set(key, new Date(params.get(key)).toISOString());
    params.set("after", after); const body = $("#events-body");
    try {
      const data = await request("/ui-api/events/?" + params); body.replaceChildren();
      $("#events-count").textContent = `${data.items.length} событий`; $("#events-next").hidden = !data.has_more; after = data.next_after;
      if (!data.items.length) return empty(body, 5, data.has_more ? "На этой странице совпадений нет. Перейдите к следующей." : "По заданным фильтрам событий нет.");
      for (const item of data.items) {
        const p = item.payload, row = node("tr"), service = node("td", p.service), result = node("td");
        service.append(node("span", p.event, "secondary-line")); result.append(pill(p.result, state(p.result)), node("span", p.reason, "secondary-line"));
        row.append(node("td", date(p.timestamp)), service, node("td", p.object_id || "—", "mono"), node("td", `${p.declared_format || "—"} → ${p.actual_format || "—"}`), result); body.append(row);
      }
    } catch (error) { empty(body, 5, error.message); $("#events-next").hidden = true; notice(error.message); }
  }
  $("#events-filter").addEventListener("submit", event => { event.preventDefault(); after = 0; load(); }); $("#events-next").addEventListener("click", load); load();
}
function setupStorage() {
  let destination = new URLSearchParams(location.search).get("destination") === "QUARANTINE" ? "QUARANTINE" : "MAIN", offset = 0;
  async function load() {
    all("[data-destination]").forEach(el => el.classList.toggle("active", el.dataset.destination === destination)); const body = $("#objects-body"); notice();
    try {
      const data = await request(`/ui-api/objects/?destination=${destination}&offset=${offset}`); body.replaceChildren(); $("#objects-next").hidden = !data.has_more; offset = data.next_offset;
      if (!data.items.length) return empty(body, 4, data.has_more ? "На этой странице нет доступных объектов. Перейдите к следующей." : "Объектов для отображения нет.");
      for (const item of data.items) {
        const row = node("tr"), obj = node("td", item.object_id, "mono"), validation = node("td"), bucket = node("td");
        obj.append(node("span", item.sha256, "secondary-line mono")); validation.append(pill(item.receipt.validation_result, state(item.receipt.validation_result))); bucket.append(pill(item.receipt.destination, state(item.receipt.destination)));
        row.append(obj, validation, bucket, node("td", date(item.created_at))); body.append(row);
      }
    } catch (error) { empty(body, 4, error.message); $("#objects-next").hidden = true; notice(error.message); }
  }
  all("[data-destination]").forEach(button => button.addEventListener("click", () => { destination = button.dataset.destination; offset = 0; load(); }));
  $("#storage-refresh").addEventListener("click", () => { offset = 0; load(); }); $("#objects-next").addEventListener("click", load); load();
}
function setupRules() {
  const update = data => { $("#max-value").value = data.max_value; $("#txt-lines").value = data.txt_max_lines; $("#rules-version").textContent = `Версия ${data.version}`; };
  request("/ui-api/rules/").then(update).catch(error => notice(error.message));
  $("#rules-form").addEventListener("submit", async event => {
    event.preventDefault(); notice(); const button = event.currentTarget.querySelector("button"); button.disabled = true;
    try { const data = await request("/ui-api/rules/", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({max_value: Number($("#max-value").value), txt_max_lines: Number($("#txt-lines").value)})}); update(data); $("#rules-feedback").textContent = "Изменение подтверждено. Новая версия зарегистрирована в журнале."; }
    catch (error) { $("#rules-feedback").textContent = "Изменение не подтверждено. Обновите страницу перед повтором."; notice(error.message); }
    finally { button.disabled = false; }
  });
}
if (page === "dashboard") { const refresh = () => { refreshHealth(); refreshStats(); history(); }; $("#refresh-dashboard").addEventListener("click", refresh); refresh(); }
if (page === "checks") setupChecks();
if (page === "events") setupEvents();
if (page === "storage") setupStorage();
if (page === "rules") setupRules();
