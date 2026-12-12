// Bloc « Mes appels par priorité » (onglet Appels) — customization_app.tableau_appels.get_priorites.
// `root_element` = la racine du bloc (Frappe l'isole dans un shadow DOM) : tout se cherche à partir d'elle.
const $q = (sel) => root_element.querySelector(sel);
const esc = (s) => frappe.utils.escape_html(String(s == null ? "" : s));
const nb = (v) => (v == null ? "—" : v);
const surDev = Number(frappe.boot?.developer_mode) === 1;
const exemple = surDev && new URLSearchParams(window.location.search).get("exemple_entretiens") === "1";

// Le lien de démonstration ouvre une liste isolée, sans lecture des appels ni écriture de verdict.
function recommencerExemple() {
  const jour = frappe.datetime.get_today();
  const samedi = new Date(jour + "T12:00:00").getDay() === 6;
  const date = frappe.datetime.add_days(jour, samedi ? 2 : 1).slice(0, 10);
  root_element.__entretiens = [
    {client:"Inès M.", type:"Réparation", telephone:"XX XXX 001", date:date + " 14:00", demande:true},
    {client:"Yassine B.", type:"Entretien", telephone:"XX XXX 002", date:date + " 10:00"},
    {client:"Leïla G.", type:"Installation", telephone:"XX XXX 003", date:date + " 16:00", verdict:"Ne répond pas"}
  ];
  afficherExemple();
}

function afficherExemple() {
  $q(".pa-resume").textContent = "Exemple sur le DEV · Clients fictifs, aucune modification enregistrée.";
  $q(".pa-actions").innerHTML =
    `<button class="pa-btn" data-act="entretiens">📞 Rendez-vous à confirmer · ${root_element.__entretiens.length}</button>` +
    '<button class="pa-btn" data-act="recommencer">Recommencer</button>' +
    '<button class="pa-btn" data-act="quitter">Quitter l’exemple</button>';
  if (dialogue) afficherEntretiens();
}

function ouvrir(f) {
  frappe.route_options = Object.assign({}, f.options || {});
  frappe.set_route(...f.route);
}

async function charger() {
  let p;
  try {
    p = (await frappe.call({ method: "customization_app.tableau_appels.get_priorites" })).message;
  } catch (e) {
    $q(".pa-resume").textContent = "Priorités indisponibles.";
    return;
  }
  if (!p) return;
  const suivante = p.files.find((f) => f.suivante);
  $q(".pa-resume").innerHTML =
    `Aujourd’hui : <b>${p.total}</b> action(s) · <b class="rdv">📅 ${p.rdv} rendez-vous pris</b>` +
    (p.rdv_hors ? ` (dont ${p.rdv_hors} hors files)` : "") +
    (suivante ? ` — 👉 à faire maintenant : <b>${esc(suivante.libelle)}</b>` : p.entretiens?.length ? " — des rendez-vous restent à confirmer" : " — ✅ toutes les files sont vides");
  root_element.__entretiens = p.entretiens;
  $q(".pa-actions").innerHTML =
    (p.entretiens ? `<button class="pa-btn" data-act="entretiens">📞 Rendez-vous à confirmer · ${p.entretiens.length}</button>`
      : surDev ? '<button class="pa-btn" data-act="exemple">Exemple · Rendez-vous à confirmer</button>' : "") +
    (p.tableau ? `<button class="pa-btn" data-act="tableau">📊 Tableau des appels</button>` : "") +
    `<button class="pa-btn" data-act="maj">↻ Actualiser</button>`;
  $q(".pa-files").innerHTML = p.files.map((f, i) => `
    <div class="pa-file ${f.suivante ? "suivante" : ""} ${f.reste === 0 ? "vide" : ""}" data-i="${i}">
      <div class="pa-rang">${f.rang}</div>
      <div><div class="pa-nom">${esc(f.libelle)}</div>
        <div class="pa-sous">${f.suivante ? "👉 à faire maintenant" : f.reste === 0 ? "✓ rien en attente" : ""}</div></div>
      <div class="pa-chiffre"><b>${nb(f.reste)}</b><span>reste à faire</span></div>
      <div class="pa-chiffre pa-fait"><b>${f.fait}</b><span>fait aujourd’hui</span></div>
      <div class="pa-chiffre pa-rdv ${f.rdv ? "" : "zero"}"><b>${f.rdv}</b><span>RDV pris</span></div>
      <div class="pa-ouvrir"><button class="pa-btn" data-ouvrir="${i}">Ouvrir ›</button></div>
    </div>`).join("");
  const autres = p.autres.map((a) => `${esc(a.libelle)} <b>${a.fait}</b>`)
    .concat(p.rdv_hors ? [`Rendez-vous hors files <b>${p.rdv_hors}</b>`] : []);
  $q(".pa-autres").innerHTML = autres.length ? "Autres suivis aujourd’hui : " + autres.join(" · ") : "";
  root_element.__files = p.files;
  if (dialogue) afficherEntretiens();
}

let dialogue = null;
function afficherEntretiens() {
  const lignes = root_element.__entretiens || [];
  const verdicts = ["Confirmé", "À déplacer", "Annule", "Ne répond pas"];
  const zone = dialogue.fields_dict.liste.$wrapper;
  window.carte_appel?.style();
  const numeros = tel => !exemple && tel && window.carte_appel ? window.carte_appel.tels(tel)
    : `<strong style="font-size:21px;white-space:pre-line">${esc(tel || "Téléphone manquant")}</strong>`;
  const carte = (l, i) => `<article style="border-top:1px solid var(--border-color);padding:14px 0">
    ${l.demande ? '<strong class="text-warning">Le client demande à changer la date</strong><br>' : ""}
    <div class="lae-tels">${numeros(l.telephone)}</div>
    <div>${esc(l.client)} · <b>${esc(l.type || "Entretien")}</b> · ${esc(frappe.datetime.str_to_user(l.date.slice(0,10)))} à ${esc(l.date.slice(11))}
      ${exemple ? "" : `· <a target="_blank" rel="noopener" href="/app/tache-de-travail/${encodeURIComponent(l.tache)}">Ouvrir la tâche ↗</a>`}</div>
    <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px">${verdicts.map(v =>
      `<button type="button" class="btn btn-sm ${v === l.verdict ? "btn-primary" : "btn-default"}"
        data-ligne="${i}" data-verdict="${v}" aria-pressed="${v === l.verdict}">${v === l.verdict ? "✓ " : ""}${v}</button>`).join("")}</div>
    ${!exemple && ["Annule","À déplacer"].includes(l.verdict) ? "<small>Ouvrez la tâche pour modifier ou annuler ce rendez-vous.</small>" : ""}
  </article>`;
  const notice = exemple ? '<div class="alert alert-info"><b>Exemple sur le DEV</b> · Clients fictifs. Aucun appel, SMS ou enregistrement.</div>' : "";
  zone.html(notice + (lignes.length ? `<p>Un résultat par appel. Seul « Confirmé » retire la ligne. Les rendez-vous restent au calendrier.</p>${lignes.map(carte).join("")}`
    : "<p>Aucun rendez-vous à confirmer aujourd’hui.</p>"));
  zone.find("[data-verdict]").on("click", async function () {
    const l = lignes[Number(this.dataset.ligne)];
    if (exemple) {
      l.verdict = this.dataset.verdict;
      if (l.verdict === "Confirmé") lignes.splice(Number(this.dataset.ligne), 1);
      afficherExemple();
      return;
    }
    zone.find("button").prop("disabled", true);
    try {
      await frappe.call({ method: "customization_app.confirmation_entretien.noter_appel", freeze: true,
        args: {tache:l.tache, version:l.version, verdict:this.dataset.verdict} });
    } finally { await charger(); zone.find("button").prop("disabled", false); }
  });
}

function ouvrirEntretiens() {
  dialogue = new frappe.ui.Dialog({ title:exemple ? "Rendez-vous à confirmer" : "Appels de confirmation du jour",
    fields:[{fieldtype:"HTML",fieldname:"liste"}], onhide:() => { dialogue=null; } });
  if (exemple) {
    dialogue.set_secondary_action(recommencerExemple);
    dialogue.set_secondary_action_label("Recommencer");
  }
  afficherEntretiens();
  dialogue.show();
  if (!exemple) charger();
}

root_element.addEventListener("click", (ev) => {
  const b = ev.target.closest("button");
  if (!b) return;
  if (b.dataset.ouvrir !== undefined) ouvrir(root_element.__files[+b.dataset.ouvrir]);
  else if (b.dataset.act === "entretiens") ouvrirEntretiens();
  else if (b.dataset.act === "exemple" && surDev) window.location.assign("/app/appels?exemple_entretiens=1");
  else if (b.dataset.act === "recommencer" && exemple) recommencerExemple();
  else if (b.dataset.act === "quitter" && exemple) window.location.assign("/app/appels");
  else if (b.dataset.act === "maj") charger();
  else if (b.dataset.act === "tableau") frappe.set_route("tableau-appels");
});

if (exemple) {
  recommencerExemple();
  ouvrirEntretiens();
} else {
  charger();
  // Actualisation toutes les 2 minutes tant que le bloc est affiché.
  const minuterie = setInterval(() => {
    if (!root_element.host || !root_element.host.isConnected) return clearInterval(minuterie);
    if (document.visibilityState === "visible") charger();
  }, 120000);
}
