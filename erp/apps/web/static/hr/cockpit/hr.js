const $ = (id) => document.getElementById(id);
let token = "";
let rights = new Set();
let controller = new AbortController();
let page = 1, total = 0, punchPage = 1;
let employees = [], schedules = [], period = null;
let activeRequests = 0;
const month = new Date();
$("competence").value = `${month.getFullYear()}-${String(month.getMonth() + 1).padStart(2, "0")}`;
const competence = () => `${$("competence").value}-01`;
const company = () => $("company").value;
const employee = () => $("employee").value;
const permitted = (value) => rights.has(value);
const selected = () => employees.find((item) => item.employee_id === employee());
const duration = (seconds) => `${seconds < 0 ? "−" : ""}${Math.floor(Math.abs(seconds) / 3600)}h${String(Math.floor(Math.abs(seconds) % 3600 / 60)).padStart(2, "0")}`;
const labels = {
  MISSING_SCHEDULE: "Escala diária ausente", SCHEDULE_CROSSES_DAY_BOUNDARY: "Escala atravessa o limite do dia operacional",
  INCOMPLETE_OR_AMBIGUOUS_MARKS: "Marcações incompletas ou ambíguas", NIGHT_EXTENSION_REVIEW: "Revisar prorrogação noturna",
  TOLERANCE_APPLIED: "Tolerância diária aplicada", OVERTIME_DETECTED: "Jornada acima do previsto", SHORTFALL_DETECTED: "Jornada abaixo do previsto",
  BALANCE_WITHOUT_BANK_AGREEMENT: "Saldo sem acordo de banco de horas", BANK_AGREEMENT_OUT_OF_VALIDITY: "Acordo fora da vigência",
  BANK_DAILY_LIMIT_REVIEW: "Revisar limite diário de banco", BANK_DEBIT_REVIEW: "Revisar débito de banco",
};
const failures = {
  SOD_VIOLATION: "SOD_VIOLATION · O preparador ou autor de ajustes não pode fechar o próprio espelho. Solicite revisão independente.",
  VERSION_CONFLICT: "VERSION_CONFLICT · Outra operação alterou esta revisão. Atualize a competência antes de repetir a ação.",
  HR_CONFLICT: "HR_CONFLICT · Há conflito com os registros ou ocorrências pendentes. Confira a escala, o vínculo e a apuração.",
  PUNCH_CONFLICT: "PUNCH_CONFLICT · O NSR já existe com fatos diferentes. Preserve o AFD e encaminhe a divergência ao responsável.",
};

function notice(message, error = false) {
  $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
}
function resetRequests() { controller.abort(); controller = new AbortController(); }
async function api(path, { method = "GET", body, version, missing = false } = {}) {
  const headers = { Authorization: `Bearer ${token}` };
  if (body && !(body instanceof FormData)) headers["Content-Type"] = "application/json";
  if (version) headers["If-Match"] = `"${version}"`;
  const signal = controller.signal;
  const response = await fetch(`/api/v1/${path}`, {
    method, headers, body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined,
    signal, cache: "no-store", credentials: "omit",
  });
  const value = await response.json();
  if (signal.aborted) throw new DOMException("Contexto alterado", "AbortError");
  if (missing && response.status === 404) return null;
  if (!response.ok) {
    const error = new Error(failures[value.error?.code] || `${value.error?.code || response.status} · ${value.error?.message || "Operação não concluída."}`);
    error.status = response.status;
    throw error;
  }
  return value;
}
const hr = (path) => `hr/${path}${path.includes("?") ? "&" : "?"}company_id=${encodeURIComponent(company())}`;
const employeePath = () => `employees/${encodeURIComponent(employee())}`;
const periodPath = () => `${employeePath()}/periods/${competence()}`;
function requireEmployee() { if (!employee()) throw new Error("Selecione um colaborador."); }
function cell(value) { const td = document.createElement("td"); td.textContent = value; return td; }
function row(values) { const tr = document.createElement("tr"); tr.append(...values.map(cell)); return tr; }
function options(id, values, key, label) {
  $(id).replaceChildren(...values.map((value) => { const option = document.createElement("option"); option.value = value[key]; option.textContent = label(value); return option; }));
}
function permissionViews() {
  document.querySelectorAll("[data-permission]").forEach((element) => { element.hidden = !permitted(element.dataset.permission); });
}
function wipe() {
  employees = []; schedules = []; period = null; total = 0; page = 1; punchPage = 1;
  for (const id of ["employee", "days", "occurrences", "bank-entries", "punches", "schedules", "profile"]) $(id).replaceChildren();
  $("bank-total").textContent = "—"; $("close").disabled = true;
  $("period-status").textContent = "Selecione um colaborador";
  $("period-info").textContent = "A apuração mantém as marcações originais e explica as diferenças.";
  $("period-empty").hidden = false;
  for (const id of ["edit-name", "terminated-on", "import-result", "punch-page", "page-info"]) $(id).value !== undefined ? $(id).value = "" : $(id).textContent = "";
  for (const id of ["metric-employees", "metric-assessed", "metric-blocks", "metric-closed"]) $(id).textContent = "—";
}
function disconnect() {
  resetRequests(); token = ""; rights.clear(); wipe();
  document.querySelectorAll("form").forEach((form) => form.reset());
  $("token").value = ""; $("workspace").hidden = true; $("denied").hidden = true; $("access").hidden = false;
}
async function action(callback, element) {
  if (element) element.disabled = true;
  activeRequests += 1;
  try { await callback(); }
  catch (error) { if (error.name !== "AbortError") { notice(error.message, true); if (error.status === 401) disconnect(); } }
  finally { activeRequests -= 1; if (element) element.disabled = false; if (period?.closed_by) { $("close").disabled = true; $("assess-form").querySelector("button").disabled = true; } }
}
async function overview() {
  const value = await api(hr(`cockpit?competence=${competence()}`));
  for (const [id, key] of [["employees", "employees"], ["assessed", "assessed"], ["blocks", "blocking_occurrences"], ["closed", "closed"]]) $("metric-" + id).textContent = value[key];
}
async function loadEmployees() {
  const previous = employee();
  const value = await api(hr(`employees?page=${page}&page_size=25&search=${encodeURIComponent($("search").value)}`));
  employees = value.items; total = value.total;
  options("employee", employees, "employee_id", (item) => `${item.registration_number} · ${item.legal_name}`);
  if (employees.some((item) => item.employee_id === previous)) $("employee").value = previous;
  $("page-info").textContent = `${page} / ${Math.max(1, Math.ceil(total / 25))} · ${total} vínculos`;
  $("prev").disabled = page === 1; $("next").disabled = page * 25 >= total;
  await loadEmployee();
}
function bounds() {
  const [year, monthNumber] = $("competence").value.split("-").map(Number);
  const end = new Date(Date.UTC(year, monthNumber, 0)).toISOString().slice(0, 10);
  const next = new Date(Date.UTC(year, monthNumber, 1)).toISOString();
  return { start: competence(), end, next };
}
async function loadEmployee() {
  period = null; schedules = []; punchPage = 1;
  for (const id of ["days", "occurrences", "bank-entries", "punches", "schedules"]) $(id).replaceChildren();
  $("period-empty").hidden = false; $("close").disabled = true; $("bank-total").textContent = "—";
  if (!employee()) { $("period-status").textContent = "Nenhum colaborador"; return; }
  const value = selected();
  $("edit-name").value = value.legal_name; $("terminated-on").value = value.terminated_on || "";
  const range = bounds();
  const scheduleList = await api(hr(`${employeePath()}/schedules?start=${range.start}&end=${range.end}`));
  schedules = scheduleList.items;
  $("schedules").replaceChildren(...schedules.map((item) => row([item.work_date, `${item.intervals.length} intervalos`, `v${item.version}`])));
  period = await api(hr(periodPath()), { missing: true });
  renderPeriod();
  const bank = await api(hr(`${employeePath()}/time-bank`));
  $("bank-total").textContent = duration(bank.items.reduce((sum, item) => sum + item.seconds, 0));
  $("bank-entries").replaceChildren(...bank.items.map((item) => { const li = document.createElement("li"); li.textContent = `${item.work_date} · ${duration(item.seconds)} · vence ${item.expires_on}`; return li; }));
}
function renderPeriod() {
  $("period-status").textContent = !period ? "Aguardando apuração" : period.closed_by ? "Fechado" : `Em conferência · v${period.version}`;
  $("period-status").classList.toggle("closed", Boolean(period?.closed_by));
  $("period-info").textContent = !period ? "Cadastre as escalas e importe as marcações antes de apurar." : `Preparado por ${period.prepared_by.slice(0, 8)} · ${period.closed_by ? "Fechamento imutável" : "Aguardando revisão independente"}`;
  const assessment = period?.assessment;
  const days = assessment?.days || [];
  $("period-empty").hidden = days.length > 0;
  const items = assessment?.occurrences || [];
  $("days").replaceChildren(...days.map((day) => {
    const tr = row([day.work_date.slice(8), duration(day.worked_seconds), duration(day.credited_seconds), duration(day.balance_seconds), duration(day.night_seconds)]);
    tr.classList.toggle("attention", items.some((item) => item.work_date === day.work_date && item.blocking)); return tr;
  }));
  $("occurrences").replaceChildren(...items.map((item) => { const li = document.createElement("li"); li.classList.toggle("blocking", item.blocking); li.textContent = `${item.work_date} · ${labels[item.code] || item.code} · ${item.blocking ? "Bloqueia fechamento" : "Informativa"}`; return li; }));
  if (!items.length && period) { const li = document.createElement("li"); li.textContent = "Sem ocorrências na apuração atual."; $("occurrences").append(li); }
  $("close").disabled = !period || Boolean(period.closed_by) || items.some((item) => item.blocking);
  $("assess-form").querySelector("button").disabled = Boolean(period?.closed_by);
}
async function loadProfiles() {
  if (!permitted("hr.time_punch.ingest")) return;
  const value = await api(hr("rep-profiles"));
  options("profile", value.items, "id", (item) => `${item.id} · ${item.rep_serial}`);
  $("profile-empty").hidden = value.items.length > 0;
}
async function refresh() { await overview(); await loadEmployees(); await loadProfiles(); }
$("access-form").addEventListener("submit", async (event) => {
  event.preventDefault(); token = $("token").value.trim(); $("token").value = ""; $("access-error").textContent = "";
  resetRequests();
  try {
    const context = await api("admin/session-context"); rights = new Set(context.permissions);
    if (!["hr.employee.read", "hr.time_period.read"].every(permitted)) { token = ""; $("access").hidden = true; $("denied").hidden = false; return; }
    const value = await api("admin/companies?status=ACTIVE");
    options("company", value.items, "id", (item) => item.trade_name || item.legal_name);
    permissionViews(); $("access").hidden = true; $("workspace").hidden = false;
    if (!company()) { notice("Nenhuma empresa corporativa disponível para este perfil.", true); return; }
    await refresh();
  } catch (error) { token = ""; $("access-error").textContent = error.message; $("workspace").hidden = true; $("access").hidden = false; }
});
$("logout").addEventListener("click", disconnect); $("back").addEventListener("click", disconnect);
for (const id of ["company", "competence"]) $(id).addEventListener("change", () => {
  resetRequests(); wipe(); notice("");
  if (id === "company") for (const formId of ["employee-form", "employee-patch-form", "schedule-form", "assess-form", "upload-form", "sync-form", "binding-form", "search-form"]) $(formId).reset();
  action(refresh);
});
$("employee").addEventListener("change", () => { resetRequests(); notice(""); action(loadEmployee); });
document.querySelectorAll("[data-tab]").forEach((button) => button.addEventListener("click", () => {
  document.querySelectorAll(".tab-panel").forEach((panel) => { panel.hidden = panel.id !== button.dataset.tab; });
  document.querySelectorAll("[data-tab]").forEach((tab) => tab.setAttribute("aria-pressed", String(tab === button)));
}));
$("search-form").addEventListener("submit", (event) => { event.preventDefault(); page = 1; resetRequests(); action(loadEmployees); });
$("prev").addEventListener("click", () => { if (page > 1) { page -= 1; resetRequests(); action(loadEmployees); } });
$("next").addEventListener("click", () => { if (page * 25 < total) { page += 1; resetRequests(); action(loadEmployees); } });
function onForm(id, callback) { $(id).addEventListener("submit", (event) => { event.preventDefault(); if (!activeRequests) action(callback, event.submitter); }); }
onForm("employee-form", async () => {
  await api(hr("employees"), { method: "POST", body: { person_id: $("person-id").value, legal_name: $("legal-name").value, registration_number: $("registration").value, hired_on: $("hired-on").value } });
  $("employee-form").reset(); await overview(); await loadEmployees(); notice("Colaborador cadastrado com auditoria.");
});
onForm("employee-patch-form", async () => {
  requireEmployee(); await api(hr(employeePath()), { method: "PATCH", version: selected().version, body: { legal_name: $("edit-name").value, terminated_on: $("terminated-on").value || null } });
  await loadEmployees(); notice("Vínculo atualizado.");
});
$("work-date").addEventListener("change", () => {
  const current = schedules.find((item) => item.work_date === $("work-date").value);
  $("rest-day").checked = current ? current.intervals.length === 0 : false;
  for (const index of [1, 2]) for (const side of ["start", "end"]) $(side + "-" + index).value = "";
  if (current) { $("schedule-zone").value = current.zone.key || "America/Sao_Paulo"; }
});
onForm("schedule-form", async () => {
  requireEmployee(); const current = schedules.find((item) => item.work_date === $("work-date").value);
  const intervals = [];
  if (!$("rest-day").checked) for (const index of [1, 2]) {
    const start = $("start-" + index).value, end = $("end-" + index).value;
    if (start || end) { if (!start || !end) throw new Error("Informe entrada e saída de cada intervalo."); intervals.push({ start: start + ":00" + $("schedule-offset").value, end: end + ":00" + $("schedule-offset").value }); }
  }
  if (!$("rest-day").checked && !intervals.length) throw new Error("Informe ao menos um intervalo ou marque dia de descanso.");
  await api(hr(`${employeePath()}/schedules`), { method: current ? "PATCH" : "POST", version: current?.version, body: { work_date: $("work-date").value, zone: $("schedule-zone").value, intervals } });
  await loadEmployee(); notice("Escala salva. Uma apuração existente precisa ser refeita.");
});
onForm("assess-form", async () => {
  requireEmployee(); const body = { reference: $("policy-reference").value, zone: $("policy-zone").value, day_boundary: $("boundary").value, night_extension: $("night").value, night_justification: $("night-reason").value };
  if ($("bank-reference").value) body.bank = { reference: $("bank-reference").value, kind: $("bank-kind").value, valid_from: $("bank-from").value, valid_until: $("bank-until").value, compensation_months: Number($("bank-months").value), allow_debits: $("bank-debits").checked };
  await api(hr(periodPath() + "/assess"), { method: "POST", version: period?.version, body });
  await loadEmployee(); await overview(); notice("Apuração registrada. Confira as ocorrências antes do fechamento.");
});
$("close").addEventListener("click", () => action(async () => { requireEmployee(); await api(hr(periodPath() + "/close"), { method: "POST", version: period?.version }); await loadEmployee(); await overview(); notice("Competência fechada por revisão independente. Banco de horas registrado."); }, $("close")));
onForm("binding-form", async () => {
  requireEmployee(); await api(hr(`${employeePath()}/rep-bindings`), { method: "POST", body: { profile_id: $("profile").value, worker_id: $("worker-id").value, valid_from: $("binding-from").value, valid_until: $("binding-until").value || null } });
  $("worker-id").value = ""; notice("De/para do REP registrado com vigência.");
});
function importResult(value) { $("import-result").textContent = `${value.inserted} marcações incluídas · ${value.replayed} replays · SHA-256 ${value.sha256} · assinatura: ${value.signature_verification}${value.late_employee_ids.length ? " · Atenção: marcações recebidas após fechamento." : ""}`; }
onForm("upload-form", async () => {
  const file = $("afd").files[0]; if (!file || file.size > 16 * 1024 * 1024) throw new Error("Selecione um AFD de até 16 MiB.");
  const body = new FormData(); body.append("profile_id", $("profile").value); body.append("file", file);
  importResult(await api(hr("punches/afd"), { method: "POST", body })); $("afd").value = ""; notice("Importação concluída. As marcações originais foram preservadas.");
});
onForm("sync-form", async () => { importResult(await api(hr("punches/control-id/sync"), { method: "POST", body: { profile_id: $("profile").value, initial_nsr: Number($("initial-nsr").value) } })); notice("Sincronização concluída."); });
async function loadPunches() {
  requireEmployee(); const range = bounds();
  const value = await api(hr(`punches?employee_id=${employee()}&start=${range.start}T00:00:00Z&end=${range.next}&page=${punchPage}&page_size=25`));
  $("punches").replaceChildren(...value.items.map((item) => row([item.occurred_at, item.rep_serial, item.nsr])));
  $("punch-page").textContent = `${punchPage} / ${Math.max(1, Math.ceil(value.total / 25))} · ${value.total} marcações`;
  $("punch-prev").disabled = punchPage === 1; $("punch-next").disabled = punchPage * 25 >= value.total;
}
$("load-punches").addEventListener("click", () => { punchPage = 1; action(loadPunches); });
$("punch-prev").addEventListener("click", () => { if (punchPage > 1) { punchPage -= 1; action(loadPunches); } });
$("punch-next").addEventListener("click", () => { punchPage += 1; action(loadPunches); });
