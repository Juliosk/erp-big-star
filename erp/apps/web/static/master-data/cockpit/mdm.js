const $ = (id) => document.getElementById(id);
const roleLabels = {CUSTOMER: "Cliente", SUPPLIER: "Fornecedor", CARRIER: "Transportadora", REPRESENTATIVE: "Representante", EMPLOYEE: "Colaborador"};
const statusLabels = {ACTIVE: "Ativo", INACTIVE: "Inativo", BLOCKED: "Bloqueado"};
let token = "", rights = new Set(), controller = new AbortController();
let current = null, account = null, bankList = [], page = 1, hasMore = false, busy = 0;
const allowed = (permission) => rights.has(permission);
const company = () => $("company").value;
const endpoint = (path) => `master-data/${path}${path.includes("?") ? "&" : "?"}company_id=${encodeURIComponent(company())}`;
const failures = {
  STEP_UP_REQUIRED: "STEP_UP_REQUIRED · Confirme sua autenticação de nível 3 antes desta operação.",
  VERSION_CONFLICT: "VERSION_CONFLICT · O cadastro foi alterado. Selecione o parceiro novamente para carregar a revisão atual antes de tentar salvar.",
  MDM_CONFLICT: "MDM_CONFLICT · Confira documento, endereço, conta e PIX. Há um vínculo duplicado ou incompatível na empresa.",
  MDM_INVALID_STATE: "MDM_INVALID_STATE · O estado atual impede esta alteração. Confira o bloqueio do parceiro ou a inativação da conta.",
};
function notice(message = "", error = false) { $("notice").textContent = message; $("notice").classList.toggle("error", error); }
function resetRequests() { controller.abort(); controller = new AbortController(); }
function permissionViews() {
  document.querySelectorAll("[data-permission]").forEach((item) => { item.hidden = !allowed(item.dataset.permission); });
  $("new-partner").hidden = !allowed("mdm.partner.create") || !allowed("mdm.partner.role_manage");
}
function wipeDetail() {
  current = null; account = null; bankList = [];
  $("partner-detail").hidden = true; $("selection-empty").hidden = false; $("bank-detail").hidden = true;
  for (const id of ["identity-document", "identity-name", "identity-trade", "identity-status", "identity-version"]) $(id).textContent = "";
  for (const id of ["identity-roles", "address-list", "bank-account", "bank-summary", "pix-list"]) $(id).replaceChildren();
  for (const id of ["master-form", "roles-form", "status-form", "address-form", "bank-form", "pix-form"]) $(id).reset();
  $("conceal").hidden = true;
}
function wipe() {
  wipeDetail(); $("partner-list").replaceChildren(); page = 1; hasMore = false;
  $("page-info").textContent = ""; $("directory-empty").hidden = true; notice();
  $("partner-dialog").close(); document.querySelectorAll("form").forEach((form) => form.reset());
}
function disconnect() {
  resetRequests(); token = ""; rights.clear(); wipe(); $("company").replaceChildren();
  $("workspace").hidden = true; $("denied").hidden = true; $("access").hidden = false;
}
async function api(path, {method = "GET", body, version} = {}) {
  const signal = controller.signal;
  const headers = {Authorization: `Bearer ${token}`};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (version !== undefined) headers["If-Match"] = `"${version}"`;
  const response = await fetch(`/api/v1/${path}`, {method, headers, signal, cache: "no-store", credentials: "omit", body: body === undefined ? undefined : JSON.stringify(body)});
  const value = await response.json();
  if (signal.aborted) throw new DOMException("Empresa ou sessão alterada", "AbortError");
  if (!response.ok) {
    const error = new Error(failures[value.error?.code] || `${value.error?.code || response.status} · ${value.error?.message || "Operação não concluída."}`);
    error.status = response.status; throw error;
  }
  return value;
}
async function action(callback, button) {
  if (button) button.disabled = true;
  busy += 1;
  try { await callback(); }
  catch (error) {
    if (error.name !== "AbortError") {
      if (error.status === 401) { disconnect(); $("access-error").textContent = "Sessão encerrada. Conecte-se novamente."; }
      else { notice(error.message, true); if ($("partner-dialog").open) $("dialog-error").textContent = error.message; }
    }
  } finally { busy -= 1; if (button) button.disabled = false;
    if (account?.status === "INACTIVE") { for (const id of ["deactivate", "clear-pix"]) $(id).disabled = true; $("pix-form").querySelector("button").disabled = true; }
  }
}
function onForm(id, callback) {
  $(id).addEventListener("submit", (event) => { event.preventDefault(); if (!busy) action(callback, event.submitter); });
}
function roleChecks(id, values = []) {
  $(id).replaceChildren(...Object.entries(roleLabels).map(([value, label]) => {
    const input = document.createElement("input"); input.type = "checkbox"; input.value = value; input.checked = values.includes(value);
    const item = document.createElement("label"); item.className = "check"; item.append(input, label); return item;
  }));
}
function selectedRoles(id) { return Array.from($(id).querySelectorAll("input:checked"), (item) => item.value); }
function requirePartner() { if (!current) throw new Error("Selecione um parceiro."); }
function requireAccount() { requirePartner(); if (!account) throw new Error("Selecione uma conta vinculada."); }
function selectTab(id) {
  document.querySelectorAll(".tab-panel").forEach((item) => { item.hidden = item.id !== id; });
  document.querySelectorAll("[data-tab]").forEach((item) => item.setAttribute("aria-pressed", String(item.dataset.tab === id)));
}
async function loadPartners() {
  const query = new URLSearchParams({page: String(page), page_size: "10"});
  if ($("filter-role").value) query.set("role", $("filter-role").value);
  if ($("filter-status").value) query.set("status", $("filter-status").value);
  if ($("filter-document").value.trim()) {
    query.set("document", $("filter-document").value.trim()); query.set("identity_kind", $("filter-kind").value); query.set("country_code", $("filter-country").value.toUpperCase());
  }
  const value = await api(endpoint(`partners?${query}`)); hasMore = value.has_more;
  $("partner-list").replaceChildren(...value.items.map((item) => {
    const button = document.createElement("button"); button.type = "button"; button.dataset.id = item.id;
    button.textContent = item.legal_name; const hint = document.createElement("span");
    hint.textContent = `${item.tax_identity.kind} ${item.tax_identity.value} · ${statusLabels[item.status]}`; button.append(hint);
    button.setAttribute("aria-current", String(item.id === current?.id));
    button.addEventListener("click", () => { resetRequests(); wipeDetail(); notice(); action(() => loadPartner(item.id)); }); return button;
  }));
  $("directory-empty").hidden = value.items.length > 0;
  $("page-info").textContent = `Página ${page} · ${value.items.length} registros`;
  $("prev").disabled = page === 1; $("next").disabled = !hasMore;
}
async function loadPartner(id) {
  const value = await api(endpoint(`partners/${encodeURIComponent(id)}`));
  current = value; renderPartner();
  if (allowed("mdm.banking.read")) await loadBanks();
  selectTab("master");
}
function renderPartner() {
  $("partner-detail").hidden = false; $("selection-empty").hidden = true;
  $("identity-name").textContent = current.legal_name; $("identity-trade").textContent = current.trade_name || "Sem nome fantasia";
  $("identity-document").textContent = `${current.tax_identity.kind} · ${current.tax_identity.country_code} · ${current.tax_identity.value}`;
  $("identity-status").textContent = statusLabels[current.status]; $("identity-status").classList.toggle("blocked", current.status === "BLOCKED");
  $("identity-version").textContent = `Revisão ${current.version} · ${current.addresses.length} endereços vinculados`;
  $("identity-roles").replaceChildren(...current.roles.map((role) => { const item = document.createElement("span"); item.textContent = roleLabels[role]; return item; }));
  $("edit-name").value = current.legal_name; $("edit-trade").value = current.trade_name || ""; $("edit-regime").value = current.tax_regime;
  $("edit-status").value = current.status; roleChecks("edit-roles", current.roles);
  $("partner-list").querySelectorAll("button").forEach((item) => {
    item.setAttribute("aria-current", String(item.dataset.id === current.id));
    if (item.dataset.id === current.id) {
      item.firstChild.nodeValue = current.legal_name;
      item.querySelector("span").textContent = `${current.tax_identity.kind} ${current.tax_identity.value} · ${statusLabels[current.status]}`;
    }
  });
  renderAddresses(); permissionViews();
}
function addressInput(item) { return {id: item.id, code: item.code, use: item.use, address: item.address, is_primary: item.is_primary}; }
function renderAddresses() {
  $("address-list").replaceChildren(...current.addresses.map((item) => {
    const card = document.createElement("article"), title = document.createElement("strong"), line = document.createElement("p"), detail = document.createElement("small");
    title.textContent = `${item.code} · ${item.use}${item.is_primary ? " · Principal" : ""}`;
    line.textContent = `${item.address.street}, ${item.address.number} · ${item.address.district}`;
    detail.textContent = `${item.address.city} / ${item.address.region} · ${item.address.postal_code} · ${item.address.country_code}${item.address.complement ? " · " + item.address.complement : ""}`;
    card.append(title, line, detail);
    if (allowed("mdm.partner.update")) {
      const remove = document.createElement("button"); remove.className = "quiet"; remove.textContent = `Remover endereço ${item.code}`;
      remove.addEventListener("click", () => action(async () => {
        current = await api(endpoint(`partners/${current.id}/addresses`), {method: "PUT", version: current.version, body: {addresses: current.addresses.filter((address) => address.id !== item.id).map(addressInput)}});
        renderPartner(); notice("Endereço desvinculado com auditoria.");
      }, remove)); card.append(remove);
    }
    return card;
  }));
  if (!current.addresses.length) $("address-list").textContent = "Nenhum endereço vinculado.";
}
async function loadBanks(preferred) {
  account = null; $("bank-detail").hidden = true; $("bank-summary").replaceChildren(); $("pix-list").replaceChildren();
  const value = await api(endpoint(`bank-accounts?partner_id=${current.id}&page_size=100`)); bankList = value.items;
  $("bank-account").replaceChildren(...bankList.map((item) => { const option = document.createElement("option"); option.value = item.id; option.textContent = `${item.coordinates.bank_code || item.coordinates.ispb} · ${item.coordinates.account_number} · ${statusLabels[item.status]}`; return option; }));
  if (preferred && bankList.some((item) => item.id === preferred)) $("bank-account").value = preferred;
  if (!bankList.length) { const option = document.createElement("option"); option.textContent = "Nenhuma conta vinculada"; option.value = ""; $("bank-account").append(option); return; }
  account = bankList.find((item) => item.id === $("bank-account").value); renderBank();
}
function renderBank() {
  $("bank-detail").hidden = !account; if (!account) return;
  const fields = [["Instituição", account.coordinates.bank_code || account.coordinates.ispb], ["Agência", `${account.coordinates.branch_number} / ${account.coordinates.branch_digit || "—"}`], ["Conta", `${account.coordinates.account_number} / ${account.coordinates.account_digit || "—"}`], ["Titular", `${account.holder_identity.kind} ${account.holder_identity.value}`], ["Estado e revisão", `${statusLabels[account.status]} · v${account.version}`]];
  $("bank-summary").replaceChildren(...fields.flatMap(([label, value]) => { const dt = document.createElement("dt"), dd = document.createElement("dd"); dt.textContent = label; dd.textContent = value; return [dt, dd]; }));
  $("pix-list").replaceChildren(...account.pix_keys.map((key) => { const item = document.createElement("li"); item.textContent = `${key.kind} · ${key.value}`; return item; }));
  if (!account.pix_keys.length) $("pix-list").textContent = "Nenhuma chave PIX vinculada.";
  $("reveal").hidden = account.sensitive || !allowed("mdm.banking.read_sensitive"); $("conceal").hidden = !account.sensitive;
  for (const id of ["deactivate", "clear-pix"]) $(id).disabled = account.status !== "ACTIVE";
  $("pix-form").querySelector("button").disabled = account.status !== "ACTIVE";
}
roleChecks("new-roles", ["CUSTOMER"]);
$("access-form").addEventListener("submit", async (event) => {
  event.preventDefault(); if (busy) return;
  token = $("token").value.trim(); $("token").value = ""; $("access-error").textContent = ""; resetRequests();
  try {
    const context = await api("admin/session-context"); rights = new Set(context.permissions);
    if (!allowed("mdm.partner.read")) { token = ""; $("access").hidden = true; $("denied").hidden = false; return; }
    const value = await api("admin/companies?status=ACTIVE");
    $("company").replaceChildren(...value.items.map((item) => { const option = document.createElement("option"); option.value = item.id; option.textContent = item.trade_name || item.legal_name; return option; }));
    permissionViews(); $("access").hidden = true; $("workspace").hidden = false;
    if (!company()) { notice("Nenhuma empresa corporativa disponível para este perfil.", true); return; }
    await loadPartners();
  } catch (error) { if (error.name !== "AbortError") { disconnect(); $("access-error").textContent = error.message; } }
});
$("logout").addEventListener("click", disconnect); $("back").addEventListener("click", disconnect);
$("company").addEventListener("change", () => { resetRequests(); wipe(); action(loadPartners); });
$("new-partner").addEventListener("click", () => { $("dialog-error").textContent = ""; $("partner-form").reset(); roleChecks("new-roles", ["CUSTOMER"]); $("partner-dialog").showModal(); });
$("close-dialog").addEventListener("click", () => { $("partner-dialog").close(); $("partner-form").reset(); });
$("new-kind").addEventListener("change", () => { $("new-regime").value = $("new-kind").value === "CNPJ" ? "3" : "NOT_APPLICABLE"; });
document.querySelectorAll("[data-tab]").forEach((button) => button.addEventListener("click", () => selectTab(button.dataset.tab)));
onForm("filter-form", async () => { page = 1; await loadPartners(); });
$("prev").addEventListener("click", () => { if (!busy && page > 1) { page -= 1; action(loadPartners); } });
$("next").addEventListener("click", () => { if (!busy && hasMore) { page += 1; action(loadPartners); } });
onForm("partner-form", async () => {
  const roles = selectedRoles("new-roles"); if (!roles.length) throw new Error("Selecione ao menos um papel.");
  const value = await api(endpoint("partners"), {method: "POST", body: {tax_identity: {kind: $("new-kind").value, value: $("new-document").value, country_code: $("new-country").value}, legal_name: $("new-name").value, trade_name: $("new-trade").value || null, roles, tax_regime: $("new-regime").value}});
  $("partner-dialog").close(); $("partner-form").reset(); await loadPartners(); await loadPartner(value.id); notice("Parceiro cadastrado. Papéis e identidade registrados com auditoria.");
});
onForm("master-form", async () => { requirePartner(); current = await api(endpoint(`partners/${current.id}`), {method: "PATCH", version: current.version, body: {legal_name: $("edit-name").value, trade_name: $("edit-trade").value || null, tax_regime: $("edit-regime").value}}); renderPartner(); await loadPartners(); notice("Dados mestre atualizados."); });
onForm("roles-form", async () => { requirePartner(); current = await api(endpoint(`partners/${current.id}/roles`), {method: "PUT", version: current.version, body: {roles: selectedRoles("edit-roles")}}); renderPartner(); notice("Papéis atualizados com governança."); });
onForm("status-form", async () => { requirePartner(); current = await api(endpoint(`partners/${current.id}/status`), {method: "POST", version: current.version, body: {status: $("edit-status").value}}); renderPartner(); notice("Estado do parceiro atualizado."); });
onForm("address-form", async () => {
  requirePartner(); const address = {code: $("address-code").value, use: $("address-use").value, is_primary: $("address-primary").checked, address: {street: $("street").value, number: $("number").value, district: $("district").value, city: $("city").value, region: $("region").value, postal_code: $("postal-code").value, country_code: $("address-country").value, complement: $("complement").value}};
  current = await api(endpoint(`partners/${current.id}/addresses`), {method: "PUT", version: current.version, body: {addresses: [...current.addresses.map(addressInput), address]}});
  $("address-form").reset(); renderPartner(); notice("Endereço vinculado.");
});
$("bank-account").addEventListener("change", () => { resetRequests(); account = bankList.find((item) => item.id === $("bank-account").value) || null; renderBank(); $("pix-form").reset(); });
onForm("bank-form", async () => {
  requirePartner(); const updating = $("bank-mode").value === "update"; if (updating) requireAccount();
  const body = {coordinates: {bank_code: $("bank-code").value || null, ispb: $("ispb").value || null, branch_number: $("branch").value, branch_digit: $("branch-digit").value, account_number: $("account-number").value, account_digit: $("account-digit").value}, account_type: $("account-type").value};
  if (!updating) body.partner_id = current.id;
  const value = await api(endpoint(updating ? `bank-accounts/${account.id}` : "bank-accounts"), {method: updating ? "PATCH" : "POST", version: updating ? account.version : undefined, body});
  $("bank-form").reset(); await loadBanks(value.id); notice("Vínculo bancário salvo com auditoria. Dados mascarados.");
});
onForm("pix-form", async () => { requireAccount(); const value = await api(endpoint(`bank-accounts/${account.id}/pix-keys`), {method: "POST", version: account.version, body: {kind: $("pix-kind").value, value: $("pix-value").value}}); $("pix-form").reset(); await loadBanks(value.id); notice("Chave PIX vinculada. Titularidade externa não verificada."); });
$("clear-pix").addEventListener("click", () => action(async () => { requireAccount(); const value = await api(endpoint(`bank-accounts/${account.id}/pix-keys`), {method: "PUT", version: account.version, body: {pix_keys: []}}); await loadBanks(value.id); notice("Vínculos PIX removidos com auditoria."); }, $("clear-pix")));
$("deactivate").addEventListener("click", () => action(async () => { requireAccount(); const value = await api(endpoint(`bank-accounts/${account.id}/deactivate`), {method: "POST", version: account.version}); await loadBanks(value.id); notice("Conta desativada. As chaves vinculadas permanecem reservadas na empresa."); }, $("deactivate")));
$("reveal").addEventListener("click", () => action(async () => { requireAccount(); account = await api(endpoint(`bank-accounts/${account.id}?sensitive=true`)); renderBank(); }, $("reveal")));
$("conceal").addEventListener("click", () => action(async () => { requireAccount(); account = await api(endpoint(`bank-accounts/${account.id}`)); renderBank(); }, $("conceal")));
window.addEventListener("pagehide", disconnect);
