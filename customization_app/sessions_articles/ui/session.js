import {App} from "@modelcontextprotocol/ext-apps";

const app = new App({name: "Session Articles Aqua World", version: "1.0.0"});
let session;
const states = {Preparation: "Préparation", Approuvee: "Approuvée", Publiee: "Publiée", Abandonnee: "Abandonnée", Publication: "Publication en cours"};
const root = document.createElement("main");
root.style.cssText = "font:14px system-ui;color:var(--color-text-primary,#172d2a);padding:18px;line-height:1.5";
const title = document.createElement("h2"), status = document.createElement("p"), source = document.createElement("p");
const details = document.createElement("p"), links = document.createElement("nav"), error = document.createElement("p");
links.style.cssText = "display:flex;gap:14px;flex-wrap:wrap;margin:14px 0";
const changes = document.createElement("ul"), refresh = document.createElement("button");
refresh.textContent = "Actualiser la session"; refresh.disabled = true;
refresh.style.cssText = "background:#17685d;color:white;border:0;border-radius:8px;padding:9px 14px;cursor:pointer";
title.textContent = "Session Articles"; status.textContent = "Chargement de la session…";
root.append(title, status, source, details, links, changes, refresh, error); document.body.append(root);

function link(label, href) {
  if (typeof href !== "string" || !/^https?:\/\//.test(href)) return;
  const a = document.createElement("a"); a.textContent = label; a.href = href; a.target = "_blank"; a.rel = "noopener";
  a.onclick = async event => { event.preventDefault(); await app.openLink({url: href}); };
  links.append(a);
}
function render(result) {
  if (!result?.session) return;
  session = result.session;
  title.textContent = result.titre || "Session Articles";
  status.textContent = `${states[result.etat] || result.etat} · Révision ${result.revision || 0}`;
  source.textContent = result.annulation_de ? `Annulation de ${result.annulation_de} · ${result.source}` : `Source : ${result.source} · Copie : ${result.copie_du || "en préparation"} UTC`;
  details.textContent = `${result.nombre_modifications || 0} modification(s) dans la revue. ${result.valide_par ? "Validée par " + result.valide_par : "Tout validateur peut ouvrir la revue avec son propre compte ERPNext, même si un autre compte a ouvert la session."}`;
  links.replaceChildren(); link("Voir la revue et valider", result.url_revue); link("Ouvrir la copie ERPNext", result.url_dev);
  changes.replaceChildren();
  const actions = {create: "création", delete: "suppression"};
  const rows = [...(result.revue?.plan.renames || []).map(r => `${r.old} → ${r.new}`),
    ...(result.revue?.plan.operations || []).map(o => `${o.doctype} ${o.name} : ${actions[o.action] || Object.keys(o.changes || {}).join(", ")}`)];
  const plan = result.revue?.plan;
  const units = plan?.unites || (plan?.unite ? [plan.unite] : []);
  rows.unshift(...units.map(u => `Changement d’unité · ${u.article} · 1 ${u.nouvelle_unite} = ${u.facteur} ${u.ancienne_unite}`));
  for (const value of rows.slice(0, 30)) { const li = document.createElement("li"); li.textContent = value; changes.append(li); }
  if (rows.length > 30) { const li = document.createElement("li"); li.textContent = `${rows.length - 30} autres modifications dans la revue complète.`; changes.append(li); }
  error.textContent = result.message || ""; refresh.disabled = false;
}
app.ontoolresult = result => render(result.structuredContent);
refresh.onclick = async () => {
  refresh.disabled = true; error.textContent = "";
  try {
    const result = await app.callServerTool({name: "voir_session_articles", arguments: {session}});
    if (result.isError) throw new Error(result.content?.find(c => c.type === "text")?.text || "Lecture refusée.");
    render(result.structuredContent);
  } catch (e) { error.textContent = e.message || "Actualisation impossible."; }
  finally { refresh.disabled = false; }
};
await app.connect();
