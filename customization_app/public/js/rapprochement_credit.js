/** Lecture des liens retrouvés entre les commandes, factures, livraisons et règlements. */
(function () {
  const API = "customization_app.rapprochement_credit.analyser_client";
  const BOUTON = "Rapprochement des pièces";
  const GROUPE = "Consulter";
  const esc = value => frappe.utils.escape_html(value == null ? "" : String(value));
  const routes = {
    "Customer": "customer", "Sales Order": "sales-order", "Sales Invoice": "sales-invoice",
    "Delivery Note": "delivery-note", "Payment Entry": "payment-entry", "Journal Entry": "journal-entry",
  };
  const noms = {
    "Customer": "Client", "Sales Order": "Commande", "Sales Invoice": "Facture",
    "Delivery Note": "Bon de livraison", "Payment Entry": "Règlement", "Journal Entry": "Écriture",
  };
  const champs = {
    sales_order: "Commande retrouvée", so_detail: "Ligne de commande retrouvée",
    delivery_note: "Bon de livraison retrouvé", dn_detail: "Ligne de livraison retrouvée",
    against_sales_order: "Commande retrouvée", reference_name: "Pièce liée retrouvée",
  };

  function montant(value) {
    if (value == null || value === "" || !Number.isFinite(Number(value))) return "Non déterminé";
    return Number(value).toLocaleString("fr-FR", {minimumFractionDigits: 3, maximumFractionDigits: 3}) + " DT";
  }

  function lien(document) {
    if (!document || !document.name) return "";
    const type = document.doctype;
    const titre = document.label || ((noms[type] ? noms[type] + " " : "") + document.name);
    if (!routes[type]) return `<span>${esc(titre)}</span>`;
    return `<a href="/app/${routes[type]}/${encodeURIComponent(document.name)}">${esc(titre)}</a>`;
  }

  function documents(rows, compact = false) {
    const vus = new Set();
    const liens = (Array.isArray(rows) ? rows : []).filter(row => {
      if (!row?.name) return false;
      const key = row.doctype + "\n" + row.name;
      if (vus.has(key)) return false;
      vus.add(key); return true;
    }).map(lien).filter(Boolean);
    if (compact && liens.length > 4) {
      return `<details class="rc-documents"><summary>Voir les ${liens.length} pièces liées</summary>
        <ul>${liens.map(html => `<li>${html}</li>`).join("")}</ul></details>`;
    }
    return liens.join(" · ");
  }

  function raisons(rows) {
    return (Array.isArray(rows) ? rows : []).filter(Boolean)
      .map(value => `<li>${esc(value)}</li>`).join("");
  }

  function preuve(row) {
    const pieces = documents(row?.documents, true);
    return `<li>${esc(row?.description || "Lien établi à partir des pièces liées.")}
      ${pieces ? `<div class="rc-pieces">${pieces}</div>` : ""}</li>`;
  }

  function affectationCommande(row, pieces) {
    const commande = row?.commande ? lien({doctype: "Sales Order", name: row.commande}) : "la commande concernée";
    const piece = (Array.isArray(pieces) ? pieces : []).find(document => document.name === row?.piece);
    return `<li><strong>${esc(montant(row?.montant))}</strong> affectés à ${commande}.
      ${row?.piece ? `<div class="rc-pieces">${piece ? lien(piece) : "Pièce " + esc(row.piece)}</div>` : ""}
      ${row?.preuve ? `<p>${esc(row.preuve)}</p>` : ""}</li>`;
  }

  function commande(row) {
    const pieces = documents(row.documents, true);
    const motifs = raisons(row.motifs);
    const listePreuves = Array.isArray(row.preuves) ? row.preuves : [];
    const preuves = listePreuves.map(preuve).join("");
    const affectations = (Array.isArray(row.affectations_commandes) ? row.affectations_commandes : []).filter(Boolean);
    const explication = affectations.find(item => item.preuve)?.preuve || listePreuves.find(item => item?.description)?.description;
    const restant = Number(row.a_rapprocher);
    const connu = row.a_rapprocher != null && Number.isFinite(restant);
    const titre = row.commande ? lien({doctype: "Sales Order", name: row.commande}) : "Commande non consultable";
    const nonDatee = Number(row.livree_non_datee) > 0.001;
    const statut = !connu ? "Montant à vérifier" : restant > 0.001 ? "Affectation à vérifier"
      : nonDatee ? "Affecté à la commande" : "Affectation identifiée";
    return `<article class="rc-commande">
      <div class="rc-commande-tete"><strong>${titre}</strong>
        <span class="rc-statut ${!connu || restant > 0.001 ? "rc-attention" : ""}">${statut}</span></div>
      <dl class="rc-montants">
        <div><dt>Solde</dt><dd><bdi>${esc(montant(row.total))}</bdi></dd></div>
        <div><dt>Dette sur commandes livrées</dt><dd><bdi>${esc(montant(row.livree))}</bdi></dd></div>
        ${nonDatee ? `<div><dt>Dont affecté à la commande</dt><dd><bdi>${esc(montant(row.livree_non_datee))}</bdi></dd></div>` : ""}
        <div><dt>Non livré</dt><dd><bdi>${esc(montant(row.non_livree))}</bdi></dd></div>
        <div><dt>À rapprocher</dt><dd><bdi>${esc(montant(row.a_rapprocher))}</bdi></dd></div>
        ${row.frais_identifies != null && Number(row.frais_identifies) > 0 ? `<div><dt>Dont frais identifiés</dt><dd><bdi>${esc(montant(row.frais_identifies))}</bdi></dd></div>` : ""}
      </dl>
      ${nonDatee ? '<p class="rc-note rc-non-datee">La part affectée à la commande est comprise dans la dette sur commandes livrées, sans rattachement à un bon de livraison daté.</p>' : ""}
      ${explication ? `<p class="rc-explication">${esc(explication)}</p>` : ""}
      ${affectations.length ? `<details class="rc-affectations"><summary>Affectations aux commandes impayées (${affectations.length})</summary>
        <ul>${affectations.map(affectation => affectationCommande(affectation, row.documents)).join("")}</ul></details>` : ""}
      ${pieces ? `<div class="rc-pieces">${pieces}</div>` : ""}
      ${motifs ? `<details class="rc-motifs"><summary>Points à vérifier (${row.motifs.filter(Boolean).length})</summary><ul>${motifs}</ul></details>` : ""}
      ${preuves ? `<details><summary>Voir les preuves de rattachement</summary><ul class="rc-preuves">${preuves}</ul></details>` : ""}
    </article>`;
  }

  function cheminLisible(row) {
    const etapes = {"Sales Invoice Item": "ligne de facture", "Sales Order Item": "ligne de commande",
      "Delivery Note Item": "ligne de livraison", "Sales Invoice": "facture",
      "Sales Order": "commande", "Delivery Note": "bon de livraison"};
    return (Array.isArray(row.chemin) ? row.chemin : []).map(etape =>
      etapes[String(etape).split(":")[0]]).filter(Boolean).filter((etape, i, liste) => i === 0 || etape !== liste[i - 1]);
  }

  function lienRetrouve(row, nombre = 1) {
    const titre = champs[row.champ] || "Lien entre les pièces retrouvé";
    const facture = row.facture ? lien({doctype: "Sales Invoice", name: row.facture}) : "Facture non consultable";
    let destination = "";
    if (row.apres && ["sales_order", "against_sales_order"].includes(row.champ)) {
      destination = lien({doctype: "Sales Order", name: row.apres});
    } else if (row.apres && row.champ === "delivery_note") {
      destination = lien({doctype: "Delivery Note", name: row.apres});
    }
    const chemin = cheminLisible(row);
    // Les identifiants internes des lignes restent dans la preuve serveur.
    return `<li><strong>${esc(titre)}</strong><div class="rc-pieces">${facture}${destination ? " · " + destination : ""}</div>
      ${nombre > 1 ? `<div>${nombre} lignes de facture concernées.</div>` : ""}
      ${row.motif ? `<p class="rc-note">${esc(row.motif)}</p>` : ""}
      ${chemin.length > 1 ? `<div class="rc-note">Chemin retrouvé : ${esc(chemin.join(" → "))}.</div>` : ""}</li>`;
  }

  function liensRetrouves(rows) {
    const groupes = new Map();
    (Array.isArray(rows) ? rows : []).forEach(row => {
      const cle = JSON.stringify([row.facture, row.champ, row.avant, row.apres, row.motif, cheminLisible(row)]);
      if (!groupes.has(cle)) groupes.set(cle, {row, nombre: 0});
      groupes.get(cle).nombre++;
    });
    return Array.from(groupes.values()).map(({row, nombre}) => lienRetrouve(row, nombre)).join("");
  }

  function planApplicable(data) {
    const plan = data?.plan_liens;
    return plan?.peut_appliquer === true && typeof plan.empreinte === "string" && plan.empreinte
      && Array.isArray(plan.propositions) && plan.propositions.length
      && Array.isArray(plan.factures) && plan.factures.length && plan.factures.every(nom => typeof nom === "string" && nom)
      ? plan : null;
  }

  function planHtml(data) {
    const plan = planApplicable(data);
    if (!plan) return "";
    const statuts = (Array.isArray(plan.statuts_a_actualiser) ? plan.statuts_a_actualiser : [])
      .filter(piece => piece?.nom).map(piece => lien({doctype: piece.doctype, name: piece.nom}));
    return `<div class="rc-plan">
      <strong>Références manquantes pouvant être complétées</strong>
      <p>${plan.propositions.length} référence${plan.propositions.length === 1 ? " vide" : "s vides"} sur ${plan.factures.length} facture${plan.factures.length === 1 ? "" : "s"}. Les pièces liées permettent de les identifier.</p>
      <details><summary>Vérifier les références à compléter</summary>
        <p class="rc-note">Pour chaque référence ci-dessous, le champ est actuellement vide.</p>
        <ul>${liensRetrouves(plan.propositions)}</ul></details>
      ${statuts.length ? `<details><summary>Pièces dont le statut de facturation sera actualisé (${statuts.length})</summary>
        <ul>${statuts.map(piece => `<li>${piece}</li>`).join("")}</ul></details>` : ""}
      <p class="rc-information-application">${esc(plan.information_application || "Les montants ne changent pas.")}</p>
      <button type="button" class="btn btn-primary btn-sm rc-appliquer">Compléter les liens prouvés (${plan.propositions.length})</button>
      <div class="rc-application-message" role="status" aria-live="polite"></div>
    </div>`;
  }

  const style = `<style>
    .rc-rapport { color:var(--text-color); font-size:13px; overflow-wrap:anywhere; }
    .rc-rapport p { margin:0 0 12px; }
    .rc-meta,.rc-note { color:var(--text-muted); }
    .rc-resume { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin:14px 0; }
    .rc-kpi,.rc-commande { border:1px solid var(--border-color); border-radius:8px; padding:12px; min-width:0; }
    .rc-kpi strong { display:block; font-size:17px; margin-top:5px; }
    .rc-kpi span { color:var(--text-muted); }
    .rc-rapport h4 { font-size:15px; margin:18px 0 10px; }
    .rc-commande { margin-bottom:12px; }
    .rc-commande-tete { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px; }
    .rc-statut { border-radius:5px; padding:3px 7px; background:var(--control-bg); font-size:12px; }
    .rc-attention { color:var(--orange-700,#925a14); background:var(--orange-50,#fff8eb); }
    .rc-montants { display:flex; flex-wrap:wrap; gap:10px 24px; margin:12px 0; }
    .rc-montants dt { font-weight:400; color:var(--text-muted); }
    .rc-montants dd { margin:2px 0 0; font-weight:600; }
    .rc-pieces { line-height:1.7; margin-top:4px; }
    .rc-explication { border-left:3px solid var(--border-color); padding-left:10px; }
    .rc-motifs { margin:12px 0; }
    .rc-rapport ul { margin:7px 0; padding-left:20px; }
    .rc-rapport li { margin-bottom:7px; }
    .rc-rapport summary { cursor:pointer; padding:6px 0; font-weight:600; }
    .rc-erreur { padding:14px; border:1px solid var(--border-color); border-radius:8px; }
    .rc-plan { padding:12px; margin:14px 0; border:1px solid var(--border-color); border-radius:8px; background:var(--control-bg); }
    .rc-plan p { margin:6px 0; }
    .rc-plan .btn { margin-top:8px; white-space:normal; }
    .rc-application-message,.rc-notification { margin-top:8px; }
    .rc-notification { padding:10px; border:1px solid var(--border-color); border-radius:6px; }
    @media(max-width:600px) {
      .rc-resume { grid-template-columns:repeat(2,minmax(0,1fr)); }
      .rc-kpi { padding:9px; }
      .rc-kpi strong { font-size:15px; }
      .rc-montants { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px; }
    }
  </style>`;

  function rendre(data) {
    const s = data.resume;
    const mesures = [["Solde comptable", s.total], ["Dette sur commandes livrées", s.livree]];
    if (s.livree_non_datee != null) mesures.push(["Dont affecté à la commande", s.livree_non_datee]);
    mesures.push(["Non livré", s.non_livree], ["À rapprocher", s.a_rapprocher], ["Dont frais identifiés", s.frais_identifies]);
    const kpis = mesures.map(([nom, valeur]) => `<div class="rc-kpi"><span>${nom}</span><strong><bdi>${esc(montant(valeur))}</bdi></strong></div>`).join("");
    const anomalies = raisons(data.anomalies_client);
    const retrouves = liensRetrouves(data.liens_retrouves);
    const lectureSeule = Array.isArray(data.plan_liens?.liens_lecture_seule) ? data.plan_liens.liens_lecture_seule : [];
    return `${style}<section class="rc-rapport">
      <p class="rc-meta"><strong>${esc(data.nom || data.client)}</strong>${data.date ? " · Analyse du " + esc(frappe.datetime.str_to_user(data.date)) : ""}</p>
      <p>Le rapport distingue les dettes rattachées à un bon de livraison et celles affectées à une commande entièrement livrée.</p>
      <p class="rc-note">L’analyse ne modifie aucun document.${planApplicable(data) ? " Seuls les liens prouvés peuvent être complétés avec le bouton prévu." : ""}</p>
      <div class="rc-resume">${kpis}</div>
      ${Number(s.livree_non_datee) > 0.001 ? '<p class="rc-note rc-non-datee">La part affectée à la commande est déjà comprise dans la dette sur commandes livrées. Elle n’est pas attribuée à un bon de livraison daté.</p>' : ""}
      <p class="rc-note">Les frais identifiés font partie du solde de dette ; ils ne s’y ajoutent pas.</p>
      ${anomalies ? `<div class="rc-motifs"><strong>Points à vérifier sur le compte client</strong><ul>${anomalies}</ul></div>` : ""}
      ${retrouves ? `<details class="rc-liens"><summary>Liens retrouvés dans les pièces (${data.liens_retrouves.length})</summary><ul>${retrouves}</ul></details>` : ""}
      ${lectureSeule.length ? `<details class="rc-lecture-seule"><summary>Liens consultables uniquement (${lectureSeule.length})</summary>
        <ul>${liensRetrouves(lectureSeule)}</ul></details>` : ""}
      ${planHtml(data)}
      <h4>Commandes et pièces concernées</h4>
      ${data.commandes.length ? data.commandes.map(commande).join("") : '<p class="rc-note">Aucune commande détaillée dans ce périmètre.</p>'}
      <p class="rc-note">Cette consultation conserve les montants des écritures comptables.</p>
    </section>`;
  }

  function ouvrir(args) {
    const contexte = {...args};
    if (!contexte.customer) return;
    let sequence = 0, donnees = null, application = false, confirmation = false;
    const dialogue = new frappe.ui.Dialog({
      title: BOUTON, size: "extra-large",
      fields: [{fieldtype: "HTML", fieldname: "rapport"}],
      primary_action_label: "Actualiser", primary_action: () => charger(),
      secondary_action_label: "Fermer", secondary_action: () => dialogue.hide(),
      onhide: () => { sequence += 1; },
    });
    const zone = dialogue.fields_dict.rapport.$wrapper;
    zone.on("click", ".rc-appliquer", () => {
      const plan = planApplicable(donnees);
      if (!plan || application || confirmation) return;
      confirmation = true;
      const question = frappe.confirm(
        `Compléter ${plan.propositions.length} référence${plan.propositions.length === 1 ? " manquante" : "s manquantes"} sur ${plan.factures.length} facture${plan.factures.length === 1 ? "" : "s"} ?<br><br>${esc(plan.information_application || "Les montants ne changent pas.")}`,
        () => { confirmation = false; appliquer(plan); },
        () => { confirmation = false; }, "Compléter", "Annuler"
      );
      question.set_title("Confirmer le rapprochement");
    });
    async function charger(notification = "") {
      if (application) return;
      const courant = ++sequence;
      donnees = null;
      zone.attr("aria-live", "polite").attr("aria-busy", "true").html('<p role="status">Recherche des liens entre les pièces…</p>');
      dialogue.get_primary_btn().prop("disabled", true);
      try {
        const {message} = await frappe.call({method: API, args: contexte, type: "GET", freeze: false});
        if (courant !== sequence) return;
        if (!message || !message.resume || !Array.isArray(message.commandes)
            || (message.liens_retrouves != null && !Array.isArray(message.liens_retrouves))) {
          throw new Error("Rapport indisponible");
        }
        donnees = message;
        zone.html(rendre(message));
        if (notification) $("<p class=\"rc-notification\" role=\"status\">").text(notification).prependTo(zone.find(".rc-rapport"));
      } catch {
        if (courant !== sequence) return;
        zone.html('<div class="rc-erreur" role="alert">Le rapprochement n’a pas pu être consulté. Vérifiez votre accès aux pièces, puis cliquez sur « Actualiser » pour réessayer.</div>');
        if (notification) $("<p class=\"rc-notification\" role=\"status\">").text(notification).prependTo(zone);
      } finally {
        if (courant === sequence) {
          zone.attr("aria-busy", "false");
          dialogue.get_primary_btn().prop("disabled", false);
        }
      }
    }
    async function appliquer(plan) {
      if (application || !dialogue.display || plan !== planApplicable(donnees)) return;
      application = true;
      const courant = ++sequence;
      const cible = zone.find(".rc-application-message");
      cible.text("Complétion des références prouvées…");
      dialogue.get_primary_btn().prop("disabled", true);
      zone.find(".rc-appliquer").prop("disabled", true);
      try {
        const {message} = await frappe.call({method: "customization_app.rapprochement_application.appliquer_liens", type: "POST",
          args: {customer: contexte.customer, empreinte: plan.empreinte, factures: JSON.stringify(plan.factures)}, freeze: false});
        if (!message || !Number.isInteger(message.champs_completes) || message.champs_completes < 0
            || !Array.isArray(message.factures_modifiees)) throw new Error("Résultat non confirmé");
        if (courant !== sequence) return;
        application = false;
        await charger(`${message.champs_completes} référence${message.champs_completes === 1 ? " complétée" : "s complétées"} sur ${message.factures_modifiees.length} facture${message.factures_modifiees.length === 1 ? "" : "s"}. Les montants sont inchangés.`);
      } catch {
        if (courant !== sequence) return;
        donnees = null;
        cible.attr("role", "alert").text("La complétion n’a pas pu être confirmée. Les pièces ont peut-être changé : cliquez sur « Actualiser » pour vérifier les références avant de réessayer.");
      } finally {
        application = false;
        if (courant === sequence) dialogue.get_primary_btn().prop("disabled", false);
      }
    }
    dialogue.show();
    charger();
    return dialogue;
  }

  function attacher(frm) {
    frm.remove_custom_button(BOUTON, GROUPE);
    const client = frm.doctype === "Customer" ? (!frm.is_new() && frm.doc.name) : frm.doc.customer;
    if (!client) return;
    frm.add_custom_button(BOUTON, () => {
      const customer = frm.doctype === "Customer" ? frm.doc.name : frm.doc.customer;
      const args = {customer};
      if (!frm.is_new() && frm.doctype === "Sales Order") args.commande = frm.doc.name;
      if (!frm.is_new() && frm.doctype === "Sales Invoice") args.facture = frm.doc.name;
      ouvrir(args);
    }, GROUPE);
  }

  frappe.provide("customization_app.rapprochement_credit");
  customization_app.rapprochement_credit.ouvrir = ouvrir;
  frappe.ui.form.on("Customer", {refresh: attacher});
  frappe.ui.form.on("Sales Order", {refresh: attacher, customer: attacher});
  frappe.ui.form.on("Sales Invoice", {refresh: attacher, customer: attacher});
})();
