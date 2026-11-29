"use strict";
// Credentials and loaded company data exist only in this document's memory.
const $ = id => document.getElementById(id);
const labels = {general:"Geral / Empresa","sales-billing":"Vendas / Faturamento","purchasing-finance":"Compras / Financeiro","hr-payroll":"RH / Folha",integrations:"Integrações",connectivity:"Conectividade / Banco"};
let token="", company="", group="general", etag="", catalog=[], summaries=[], rights=new Set(), current=null, epoch=0, controller=new AbortController(), historyPage=1, busy=false;
const allowed = permission => rights.has(permission);
function message(text,error=false){$("notice").textContent=text;$("notice").dataset.error=String(error);}
function clearCompany(){epoch++;controller.abort();controller=new AbortController();company="";etag="";current=null;catalog=[];summaries=[];$("fields").replaceChildren();$("history").replaceChildren();$("groups").replaceChildren();$("bootstrap").textContent="";$("settings-form").hidden=true;$("more").hidden=true;$("reason").value="";$("revision").textContent="Sem revisão";$("group-title").textContent="Central de configuração";$("company-strip").textContent="Selecione a empresa para carregar as configurações.";message("");}
async function api(path,options={}){
  const generation=epoch, signal=controller.signal;
  const url=new URL("/api/v1/"+path,location.origin);
  if(!options.global)url.searchParams.set("company_id",company);
  const headers={Authorization:"Bearer "+token,...options.headers};
  if(options.body)headers["Content-Type"]="application/json";
  const response=await fetch(url,{method:options.method||"GET",headers,body:options.body?JSON.stringify(options.body):undefined,cache:"no-store",credentials:"omit",signal});
  const body=await response.json();
  if(generation!==epoch)throw new DOMException("Changed company","AbortError");
  if(!response.ok)throw new Error((body.error?.code||"HTTP_"+response.status)+" · "+(body.error?.message||"Falha na operação"));
  return {body,etag:response.headers.get("ETag")};
}
function action(element,event,callback){element.addEventListener(event,async e=>{e.preventDefault();try{await callback();}catch(error){if(error.name!=="AbortError")message(error.message,true);}});}
function navigation(){const nodes=summaries.map(row=>{const button=document.createElement("button");button.type="button";button.textContent=labels[row.group];button.setAttribute("aria-current",String(row.group===group));const sub=document.createElement("small");sub.textContent="REVISÃO "+String(row.version).padStart(2,"0")+" · "+(row.version?"CENTRAL":"PADRÃO");button.append(sub);action(button,"click",async()=>{group=row.group;await loadGroup();});return button;});$("groups").replaceChildren(...nodes);}
function renderFields(){
  const manage=allowed("settings.configuration.manage")&&(group!=="connectivity"||allowed("settings.connectivity.manage"));
  const definitions=catalog.find(row=>row.group===group).fields;
  $("fields").replaceChildren(...definitions.map(d=>{
    const box=document.createElement("div");box.className="field";const label=document.createElement("label");label.htmlFor="field-"+d.key;label.textContent=d.label;box.append(label);
    const input=d.kind==="choice"?document.createElement("select"):document.createElement("input");input.id="field-"+d.key;input.dataset.key=d.key;input.autocomplete="off";
    if(d.kind==="choice")d.choices.forEach(value=>input.append(new Option(value,value)));
    else input.type=d.kind==="secret"?"password":d.kind==="integer"?"number":d.kind==="boolean"?"checkbox":d.kind==="email"?"email":d.kind==="url"?"url":"text";
    if(d.kind==="integer"){input.min=d.minimum;input.max=d.maximum;}else input.maxLength=d.maximum;
    if(d.kind==="boolean")input.checked=current.values[d.key];else input.value=d.kind==="secret"?"":String(current.values[d.key]??"");
    input.disabled=!manage||!d.editable||(d.kind==="secret"&&!allowed("settings.secret.manage"));box.append(input);
    if(d.kind==="secret"){
      input.maxLength=8192;const state=document.createElement("small");state.className="secret-state";state.textContent=current.secrets[d.key].configured?"Configurado · conteúdo protegido":"Não configurado";box.append(state);
      const clearLabel=document.createElement("label");clearLabel.className="clear";const clear=document.createElement("input");clear.type="checkbox";clear.id="clear-"+d.key;clear.disabled=input.disabled;clearLabel.append(clear,document.createTextNode("Remover segredo explicitamente"));box.append(clearLabel);
      input.placeholder="Em branco: manter o valor atual";
    }
    if(d.description){const help=document.createElement("small");help.textContent=d.description;box.append(help);}
    const code=document.createElement("code");code.textContent=d.key+(d.editable?"":" · gerenciado pelo servidor");box.append(code);return box;
  }));
  $("change-controls").hidden=!manage;$("settings-form").hidden=false;$("group-title").textContent=labels[group];$("revision").textContent="REVISÃO "+String(current.version).padStart(2,"0");$("reason").value="";
  $("group-help").textContent=group==="connectivity"?"Perfil preparado para compatibilidade somente leitura. Salvar não ativa conexão: allowlist e autorização do servidor permanecem obrigatórias. Firebird costuma usar a porta 3050; informe a porta da fonte.":group==="integrations"?"Credenciais são substituídas ou removidas explicitamente. O conteúdo nunca é devolvido ao navegador. Salvar o perfil não ativa o conector.":"Preferências centrais para novos formulários e visualização. Regras e registros históricos permanecem sob a governança dos módulos responsáveis.";
}
async function history(append=false){const result=await api("settings/groups/"+group+"/history?page="+historyPage);if(!append)$("history").replaceChildren();for(const r of result.body.items){const li=document.createElement("li"),strong=document.createElement("strong"),reason=document.createElement("div"),time=document.createElement("time"),keys=document.createElement("small");strong.textContent="Revisão "+String(r.version).padStart(2,"0");reason.textContent=r.reason;time.dateTime=r.created_at;time.textContent=new Date(r.created_at).toLocaleString("pt-BR");keys.textContent=r.changed_keys.join(" · ")+" | ator "+r.actor_id;li.append(strong,reason,time,keys);$("history").append(li);}if(!result.body.items.length&&!append){const li=document.createElement("li");li.textContent="Nenhuma alteração registrada. Valores padrão do catálogo.";$("history").append(li);}$("more").hidden=!result.body.has_more;}
async function loadGroup(){epoch++;controller.abort();controller=new AbortController();$("fields").replaceChildren();$("history").replaceChildren();$("settings-form").hidden=true;$("reason").value="";etag="";current=null;historyPage=1;navigation();const result=await api("settings/groups/"+group);current=result.body;etag=result.etag;renderFields();await history();}
async function refreshBootstrap(){if(allowed("settings.bootstrap.read")){const safe=await api("settings/bootstrap");$("bootstrap").textContent=JSON.stringify(safe.body,null,2);const display=safe.body.groups.general.values.display_name;$("company-strip").textContent=(display||"Empresa de trabalho")+" · "+company+" · parâmetros centrais via API";}else $("company-strip").textContent=company+" · parâmetros centrais via API";}
async function loadCompany(){clearCompany();company=$("company").value.trim();if(!company)throw new Error("Informe uma empresa.");const generation=epoch;const results=await Promise.all([api("settings/catalog"),api("settings/cockpit")]);if(generation!==epoch)return;catalog=results[0].body.groups;summaries=results[1].body.items;await loadGroup();await refreshBootstrap();message("Empresa carregada. Revise o contexto antes de alterar.");}
action($("access"),"submit",async()=>{clearCompany();token=$("token").value;$("token").value="";try{const result=await api("admin/session-context",{global:true});rights=new Set(result.body.permissions);if(!allowed("settings.configuration.read"))throw new Error("PERMISSION_DENIED · Acesso à Central não autorizado.");$("access").hidden=true;$("workspace").hidden=false;if(allowed("admin.company.read")){const rows=await api("admin/companies?page_size=100",{global:true});$("companies").replaceChildren(...rows.body.items.map(c=>new Option(c.trade_name||c.legal_name,c.id)));}message("Sessão conectada. Selecione a empresa.");}catch(error){token="";rights.clear();throw error;}});
action($("load"),"click",loadCompany);
$("company").addEventListener("input",clearCompany);
action($("logout"),"click",async()=>{clearCompany();token="";rights.clear();$("company").value="";$("companies").replaceChildren();$("workspace").hidden=true;$("access").hidden=false;message("Sessão encerrada.");});
window.addEventListener("pagehide",()=>{token="";rights.clear();clearCompany();$("workspace").hidden=true;$("access").hidden=false;$("company").value="";$("companies").replaceChildren();});
action($("reload"),"click",loadGroup);
action($("more"),"click",async()=>{historyPage++;await history(true);});
action($("settings-form"),"submit",async()=>{
  if(busy||!current||!etag)return;const values={},secrets=[];const definitions=catalog.find(row=>row.group===group).fields;
  for(const d of definitions){const input=$("field-"+d.key);if(input.disabled)continue;if(d.kind==="secret"){if($("clear-"+d.key).checked){if(input.value)throw new Error("Escolha substituir ou remover o segredo, sem combinar as ações.");secrets.push({key:d.key,action:"clear"});}else if(input.value)secrets.push({key:d.key,action:"replace",value:input.value});}else{const value=d.kind==="integer"?Number(input.value):d.kind==="boolean"?input.checked:input.value;if(value!==current.values[d.key])values[d.key]=value;}}
  if(!Object.keys(values).length&&!secrets.length)throw new Error("Nenhuma alteração informada.");
  const request={values,secrets,reason:$("reason").value};busy=true;$("save").disabled=true;
  try{const result=await api("settings/groups/"+group,{method:"PATCH",headers:{"If-Match":etag,"Idempotency-Key":crypto.randomUUID()},body:request});const row=summaries.find(r=>r.group===group);row.version=result.body.version;await loadGroup();await refreshBootstrap();message("Revisão salva. Histórico de alterações atualizado.");}finally{request.secrets.forEach(s=>{s.value=undefined;});busy=false;$("save").disabled=false;}
});
