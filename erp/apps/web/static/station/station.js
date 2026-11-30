"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  let token = "";
  let epoch = 0;
  let active = null;
  const groups = {general:"Geral / Empresa", "sales-billing":"Vendas / Faturamento", "purchasing-finance":"Compras / Financeiro", "hr-payroll":"RH / Folha"};
  const labels = {display_name:"Empresa",timezone:"Fuso de exibição",locale:"Idioma",date_format:"Formato de data",page_size:"Linhas por página",document_note:"Observação dos documentos",quote_validity_days:"Validade sugerida da cotação (dias)",payment_note:"Referência de pagamento",paystub_footer:"Rodapé do holerite",display_timezone:"Fuso do espelho"};
  const services = {keyring:"Proteção de segredos",postgresql:"Banco principal",rabbitmq:"Mensageria",redis:"Cache",authentication:"Adaptador de identidade"};
  $("server").value = location.origin;
  $("origin-label").textContent = location.host;
  function notice(message, error=false) { $("notice").textContent=message; $("notice").classList.toggle("error",error); }
  function reset() {
    epoch += 1;
    if (active) active.abort();
    active = null;
    token = "";
    $("token").value = "";
    $("token").required = true;
    $("workspace").hidden = true;
    $("logout").hidden = true;
    $("preferences").replaceChildren();
    $("checks").replaceChildren();
    $("company-title").textContent = "Estação conectada";
    $("connect").disabled = false;
    $("diagnose").disabled = false;
  }
  function text(tag, content) { const node=document.createElement(tag); node.textContent=content; return node; }
  async function request(path, signal, authenticated=true) {
    const headers=authenticated ? {Authorization:`Bearer ${token}`} : {};
    const response=await fetch(path,{headers,signal,credentials:"omit",cache:"no-store",redirect:"error"});
    const body=await response.json();
    if (!response.ok) throw new Error(body.error?.code || `HTTP_${response.status}`);
    return body;
  }
  $("connection-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const company=$("company").value.trim();
    const supplied=$("token").value.trim() || token;
    reset();
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(company) || !supplied) {
      notice("Informe a empresa e uma sessão de acesso válida.",true); return;
    }
    token=supplied;
    $("token").required=false;
    const ticket=epoch;
    active=new AbortController();
    const signal=active.signal;
    $("connect").disabled=true;
    notice("Conferindo o apontamento e carregando os parâmetros da empresa…");
    try {
      await request("/health/live",signal,false);
      const body=await request(`/api/v1/settings/bootstrap?company_id=${encodeURIComponent(company)}`,signal);
      if (ticket!==epoch) return;
      if (body.company_id!==company.toLowerCase() || body.contract_version!==1 || body.connection?.mode!=="server_api" || body.connection?.direct_database_access!==false || body.connection?.infrastructure_secrets!==false) throw new Error("BOOTSTRAP_CONTRACT_INVALID");
      const fragment=document.createDocumentFragment();
      for (const [key,title] of Object.entries(groups)) {
        const group=body.groups[key];
        if (!group) continue;
        const article=document.createElement("article");
        article.append(text("h3",title),text("small",`Revisão ${group.version}`));
        const list=document.createElement("dl");
        for (const [field,value] of Object.entries(group.values)) {
          if (!(field in labels)) continue;
          list.append(text("dt",labels[field]),text("dd",value==="" ? "Não definido" : String(value)));
        }
        article.append(list); fragment.append(article);
      }
      $("preferences").replaceChildren(fragment);
      $("company-title").textContent=body.groups.general?.values.display_name || "Estação conectada";
      $("workspace").hidden=false; $("logout").hidden=false;
      notice("Estação conectada. Parâmetros carregados da empresa selecionada.");
    } catch(error) {
      if (ticket!==epoch || error.name==="AbortError") return;
      reset(); notice(`Conexão não concluída: ${error.message}. Confira servidor, empresa e autorização.`,true);
    } finally { if (ticket===epoch) $("connect").disabled=false; }
  });
  $("diagnose").addEventListener("click",async()=>{
    const ticket=epoch;
    const company=$("company").value.trim();
    $("diagnose").disabled=true; $("checks").replaceChildren();
    try {
      const body=await request(`/api/v1/settings/diagnostics?company_id=${encodeURIComponent(company)}`,active.signal);
      if (ticket!==epoch) return;
      if (body.company_id!==company.toLowerCase()) throw new Error("DIAGNOSTICS_SCOPE_INVALID");
      for (const [name,label] of Object.entries(services)) {
        const up=body.checks[name]==="up";
        const item=text("li",`${label}: ${up ? "disponível" : "indisponível"}`);
        item.classList.toggle("down",!up); $("checks").append(item);
      }
      notice(body.status==="ready" ? "Central disponível. Diagnóstico concluído." : "Central indisponível. Encaminhe a ocorrência à administração.",body.status!=="ready");
    } catch(error) {
      if (ticket===epoch && error.name!=="AbortError") notice(`Diagnóstico não autorizado ou indisponível: ${error.message}.`,true);
    } finally { if(ticket===epoch) $("diagnose").disabled=false; }
  });
  $("company").addEventListener("input",()=>{reset(); notice("Empresa alterada. Conecte a sessão no novo contexto.");});
  $("logout").addEventListener("click",()=>{reset(); notice("Sessão da estação encerrada.");});
  window.addEventListener("pagehide",reset);
})();
