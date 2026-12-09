// Menus de la barre d'outils : la liste comptait neuf boutons côte à côte,
// regroupés ici par intention (ajouter, organiser, produire la cotation…).
const LCI_GRP_AJOUT = "➕ Ajouter";
const LCI_GRP_ORGANISER = "🗂 Organiser";
const LCI_GRP_COTATION = "📄 Cotation";

// Colonnes facultatives de la table : la liste en compte trop pour tenir sur un
// écran, chacun affiche celles qui servent à son étape (préparation, puis
// négociation). Le choix est gardé dans le navigateur, par utilisateur.
const LCI_COLONNES = [
  { cle: "image", label: "Image" },
  { cle: "uom", label: "UDM" },
  { cle: "vol_unit", label: "Vol. unitaire (m³)" },
  { cle: "vol_ligne", label: "Vol. ligne (m³)" },
  { cle: "prix_cible", label: "Prix cible" },
  { cle: "prix_frn", label: "Prix fournisseur" },
  { cle: "qty_frn", label: "Qté fournisseur" },
  { cle: "qty_cible", label: "Qté cible (retenue)" },
  { cle: "prix_neg", label: "Prix cible négocié" },
  { cle: "decision", label: "Décision" },
  { cle: "remarque", label: "Remarque du fournisseur" },
  { cle: "observation", label: "Observation (envoyée)" },
  { cle: "conteneur", label: "Conteneur" },
  { cle: "desc", label: "Description (icônes)" },
];
const LCI_COLS_KEY = "lci_colonnes_visibles";

function lci_cols() {
  let v = {};
  try {
    v = JSON.parse(window.localStorage.getItem(LCI_COLS_KEY) || "{}") || {};
  } catch (e) {
    v = {};   // navigation privée ou stockage bloqué : tout reste visible
  }
  const out = {};
  LCI_COLONNES.forEach((c) => (out[c.cle] = v[c.cle] !== false));
  return out;
}

function lci_cols_dialog(frm) {
  const v = lci_cols();
  const d = new frappe.ui.Dialog({
    title: __("Colonnes affichées"),
    fields: LCI_COLONNES.map((c, i) => [
      ...(i === Math.ceil(LCI_COLONNES.length / 2)
        ? [{ fieldtype: "Column Break" }] : []),
      { fieldtype: "Check", fieldname: c.cle, label: __(c.label), default: v[c.cle] ? 1 : 0 },
    ]).flat(),
    primary_action_label: __("Appliquer"),
    primary_action: (val) => {
      const garde = {};
      LCI_COLONNES.forEach((c) => (garde[c.cle] = !!val[c.cle]));
      try {
        window.localStorage.setItem(LCI_COLS_KEY, JSON.stringify(garde));
      } catch (e) { /* stockage indisponible : l'affichage vaut pour cette session */ }
      d.hide();
      lci_render_table(frm);
    },
    secondary_action_label: __("Tout afficher"),
    secondary_action: () => {
      try {
        window.localStorage.removeItem(LCI_COLS_KEY);
      } catch (e) { /* rien à nettoyer */ }
      d.hide();
      lci_render_table(frm);
    },
  });
  d.show();
}

frappe.ui.form.on("Liste Commande Import", {
  refresh(frm) {
    // le grid natif est remplacé par la table custom (données inchangées)
    frm.get_field("articles").$wrapper.hide();
    lci_render_table(frm);
      lci_charger_marques(frm);
    lci_render_conteneurs(frm);

    frm.add_custom_button(__("Depuis le catalogue"),
      () => lci_add_catalogue(frm), __(LCI_GRP_AJOUT));
    frm.add_custom_button(__("Article libre (hors catalogue)"),
      () => lci_add_libre(frm), __(LCI_GRP_AJOUT));
    frm.add_custom_button(__("Trier par groupe puis code"),
      () => lci_organize(frm), __(LCI_GRP_ORGANISER));
    lci_doublons_bouton(frm);   // « Enlever les doublons », dans le même menu
    frm.add_custom_button(__("Colonnes affichées…"),
      () => lci_cols_dialog(frm), __(LCI_GRP_ORGANISER));

    // la table est plus large que le gabarit centré du formulaire : on rend la
    // page pleine largeur (même mécanique que la vue Kanban).
    if (frm.page && frm.page.container) frm.page.container.addClass("full-width");

    // chemins de groupes (pour en-têtes) — chargés une fois puis re-render
    if (!frm.__lci_paths) {
      frappe.call({ method: "customization_app.liste_commande_import.get_group_paths" })
        .then((r) => { frm.__lci_paths = r.message || {}; lci_render_table(frm); })
        .catch(() => { frm.__lci_paths = {}; });
    }

    if (frm.is_new()) return;

    frm.add_custom_button(__("✨ Améliorer tout"), () => lci_ai(frm, "ai_improve_descriptions", null), __("IA"));
    frm.add_custom_button(__("🌐 Traduire tout vers ") + (frm.doc.langue_cible || "English"),
      () => lci_ai(frm, "ai_translate", null), __("IA"));

    frm.add_custom_button(__("PDF à envoyer"), () => lci_traduire_puis(frm, () => {
      window.open(`/api/method/customization_app.liste_commande_import.download_pdf?docname=${encodeURIComponent(frm.doc.name)}`);
    }), __(LCI_GRP_COTATION));
    frm.add_custom_button(__("Excel à envoyer"), () => lci_traduire_puis(frm, () => {
      window.open(`/api/method/customization_app.liste_commande_import.download_excel?docname=${encodeURIComponent(frm.doc.name)}`);
    }), __(LCI_GRP_COTATION));

    if (frm.doc.fichier_fournisseur) {
      frm.add_custom_button(__("📤 Renvoyer SON fichier annoté"),
        () => lci_traduire_puis(frm, () => lci_export_annote(frm)), __(LCI_GRP_COTATION));
    }

    frm.add_custom_button(__("📄 PDF conteneurs (pour le fournisseur)"), () => lci_pdf_conteneurs(frm), __(LCI_GRP_COTATION));

    frm.add_custom_button(__("🏭 Produits assemblables"), () => lci_estimation_dialog(frm));
    frm.add_custom_button(__("🚢 Répartir en conteneurs"), () => lci_conteneurs_dialog(frm));
    frm.add_custom_button(__("🧾 Commandes d'achat"), () => lci_commandes_achat(frm));
    lci_regler_bouton(frm);   // « 🔧 À régler (N) » : seulement s'il reste un article à créer ou à régler

    frm.add_custom_button(__("📩 Importer la réponse du fournisseur"),
      () => lci_reponse_import(frm), __("💰 Prix"));
    frm.add_custom_button(__("🎯 Proposer des prix cibles"),
      () => lci_prix_cibles(frm), __("💰 Prix"));
    frm.add_custom_button(__("⬆️ Qté retenue = max(fournisseur, retenue)"),
      () => lci_qty_retenue_max(frm), __("💰 Prix"));
    frm.add_custom_button(__("✅ Approbation finale (prix et qtés du fournisseur)"),
      () => lci_approbation(frm), __("💰 Prix"));
    frm.add_custom_button(__("💬 Rédiger les observations"),
      () => lci_observations_ia(frm), __("IA"));
    frm.add_custom_button(__("📐 Estimer les volumes manquants"),
      () => lci_volumes_dialog(frm), __("IA"));
    // Marques d'expédition par article (16/10/2026) : aussi dans le menu IA — l'utilisateur les cherchait là, pas dans la
    // fenêtre du PDF conteneurs (où le bouton reste).
    frm.add_custom_button(__("🏷️ Marques d'expédition par article (shipping marks)"), () => lci_marques_articles(frm, false), __("IA"));
    frm.add_custom_button(__("🏭 Description fournisseur : puces + comparaison"),
      () => lci_comparaison_tout(frm), __("IA"));

    if (frm.doc.volume_total_m3) {
      frm.dashboard.add_indicator(
        __("Volume total : {0} m³", [format_number(frm.doc.volume_total_m3, null, 3)]),
        frm.doc.volume_total_m3 > 60 ? "red" : "blue"
      );
    }
    if (flt(frm.doc.montant_propose)) {
      frm.dashboard.add_indicator(
        __("Proposé : {0}", [format_currency(frm.doc.montant_propose, frm.doc.devise)]), "blue");
    }
    if (flt(frm.doc.montant_retenu)
        && Math.abs(flt(frm.doc.montant_retenu) - flt(frm.doc.montant_propose)) > 0.01) {
      frm.dashboard.add_indicator(
        __("Retenu : {0}", [format_currency(frm.doc.montant_retenu, frm.doc.devise)]), "green");
    }
    if (cint(frm.doc.nb_conteneurs)) {
      frm.dashboard.add_indicator(
        __("{0} conteneur(s)", [cint(frm.doc.nb_conteneurs)]), "purple");
    }
    if (flt(frm.doc.montant_cible) && flt(frm.doc.montant_propose)) {
      const e = flt(frm.doc.ecart_global_pct);
      frm.dashboard.add_indicator(
        __("Écart / cible : {0} %", [format_number(e, null, 1)]),
        e > 10 ? "red" : e > 0 ? "orange" : "green");
    }
  },
  langue_cible(frm) { frm.refresh(); },
});

// ------------------------------------------------------------------ helpers

function lci_rows(frm) { return frm.doc.articles || []; }

function lci_reindex(frm) {
  lci_rows(frm).forEach((r, i) => (r.idx = i + 1));
}

// articles additionnels embarqués dans une ligne pack (JSON sur la ligne)
// Marques d'expédition par article (16/10/2026) : {clé: marque} mémorisées sur la commande (lci_marquage.py).
function lci_marques(frm) {
  if (frm._lci_marques) return frm._lci_marques;                      // effectives (défauts + mémorisées), chargées par lci_charger_marques
  try { return JSON.parse(frm.doc.marques_articles || "{}") || {}; } catch (e) { return {}; }
}
function lci_marque_de(frm, cle) { return (lci_marques(frm)[cle] || ""); }
async function lci_charger_marques(frm) {
  if (frm.is_new()) return;
  try {
    const r = await frappe.call({ method: "customization_app.lci_marquage.defauts", args: { docname: frm.doc.name } });
    frm._lci_marques = r.message || {};
    lci_render_table(frm);
  } catch (e) { /* pas d'accès : pastilles sur la base du champ mémorisé seulement */ }
}

function lci_adds(row) {
  try { return JSON.parse(row.articles_additionnels || "[]") || []; }
  catch (e) { return []; }
}

function lci_add_label(a) {
  const name = a.item_name || a.item_code || "";
  return a.brand ? `${name} (${a.brand})` : name;
}

function lci_set_adds(frm, row, list) {
  frappe.model.set_value(row.doctype, row.name, "articles_additionnels",
    list.length ? JSON.stringify(list) : "");
  frm.dirty();
  lci_recalc(frm);
}

function lci_add_additionnel(frm, row, it, qty_par_pack) {
  const list = lci_adds(row);
  const found = list.find((a) => a.item_code === it.item_code);
  if (found) {
    found.qty_par_pack = flt(qty_par_pack);
  } else {
    list.push({
      item_code: it.item_code,
      item_name: it.item_name || it.item_code,
      brand: it.brand || "",
      qty_par_pack: flt(qty_par_pack),
      uom: it.uom || "Pièce",
      image: it.image || "",
      volume_unitaire_m3: flt(it.volume_unitaire_m3),
    });
  }
  lci_set_adds(frm, row, list);
}

function lci_recalc(frm, render = true) {
  // miroir du controller serveur : volumes, montants et écarts, pour que la
  // saisie inline se voie immédiatement sans aller-retour.
  let total = 0, cible = 0, propose = 0, cotees = 0, base_cmp = 0, cote_cmp = 0;
  let fichier = 0, retenu = 0, divergentes = 0;
  lci_rows(frm).forEach((r) => {
    if (flt(r.qty_par_carton) > 0 && flt(r.volume_carton_m3) > 0) {
      r.volume_unitaire_m3 = flt(r.volume_carton_m3) / flt(r.qty_par_carton);
    }
    r.total_fournisseur = flt(r.qty) * flt(r.prix_fournisseur);
    r.ecart_pct = (flt(r.prix_cible) > 0 && flt(r.prix_fournisseur) > 0)
      ? (flt(r.prix_fournisseur) - flt(r.prix_cible)) / flt(r.prix_cible) * 100 : 0;
    cible += flt(r.qty) * flt(r.prix_cible);
    propose += flt(r.total_fournisseur);
    if (flt(r.prix_fournisseur) > 0) cotees += 1;
    if (flt(r.prix_cible) > 0 && flt(r.prix_fournisseur) > 0) {
      base_cmp += flt(r.qty) * flt(r.prix_cible);
      cote_cmp += flt(r.total_fournisseur);
    }

    if (lci_qty_divergente(r)) divergentes += 1;
    fichier += lci_total_fichier(r);

    // la quantité retenue est celle qui part réellement : elle compte le
    // volume et remplit les conteneurs.
    const q_ret = lci_qty_ret(r);
    r.total_retenu = (r.decision === "Abandonné") ? 0 : q_ret * lci_prix_ret(r);
    retenu += flt(r.total_retenu);

    let vol = q_ret * flt(r.volume_unitaire_m3);
    lci_adds(r).forEach((a) => {  // volume des additionnels embarqués
      vol += q_ret * flt(a.qty_par_pack) * flt(a.volume_unitaire_m3);
    });
    r.volume_ligne_m3 = vol;
    total += vol;
  });
  frm.doc.volume_total_m3 = total;
  frm.doc.nb_articles = lci_rows(frm).length;
  frm.doc.montant_cible = cible;
  frm.doc.montant_propose = propose;
  frm.doc.montant_retenu = retenu;
  frm.doc.nb_lignes_cotees = cotees;
  frm.doc.nb_lignes_divergentes = divergentes;
  if (fichier) frm.doc.montant_fichier = fichier;
  frm.doc.ecart_global_pct = base_cmp ? (cote_cmp - base_cmp) / base_cmp * 100 : 0;
  if (render) lci_render_table(frm);
}

// écart d'une ligne -> couleur : au-dessus de la cible c'est rouge, en dessous
// c'est gagné. Entre les deux (0 à +10 %) la négociation reste ouverte.
function lci_ecart_couleur(e) {
  return e > 10 ? "#a8071a" : e > 0 ? "#ad6800" : "#135200";
}

// valeurs retenues — miroir exact de lci_observation.py côté serveur
function lci_qty_ret(r) { return flt(r.qty_cible) || flt(r.qty); }
function lci_prix_ret(r) { return flt(r.prix_cible_negocie) || flt(r.prix_fournisseur); }

// montant de la ligne TEL QUE LE FOURNISSEUR L'ÉCRIT : sa colonne « Amount »
// quand il en a une, sinon SA quantité × son prix. Jamais la nôtre.
function lci_total_fichier(r) {
  if (flt(r.total_fichier) > 0) return flt(r.total_fichier);
  if (flt(r.prix_fournisseur) <= 0) return 0;
  return (flt(r.qty_fournisseur) || flt(r.qty)) * flt(r.prix_fournisseur);
}

function lci_qty_divergente(r) {
  return flt(r.qty_fournisseur) > 0 && flt(r.qty) > 0
    && Math.abs(flt(r.qty_fournisseur) - flt(r.qty)) > 0.001;
}

function lci_cont_parts(r) {
  let parts;
  try { parts = JSON.parse(r.repartition_conteneurs || "[]") || []; } catch (e) { return []; }
  // alignées sur la quantité retenue, comme lci_conteneurs.parts_alignees : une quantité corrigée après la répartition
  // (99 → 100) se reporte sur le dernier conteneur, ou se retire en partant du dernier
  const q = lci_qty_ret(r), charge = parts.reduce((a, p) => a + flt(p.qty), 0);
  if (!parts.length || Math.abs(charge - q) <= 0.001) return parts;
  parts = parts.map((p) => Object.assign({}, p));
  let delta = q - charge;
  if (delta > 0) {
    parts[parts.length - 1].qty = flt(parts[parts.length - 1].qty) + delta;
    return parts;
  }
  delta = -delta;
  for (let i = parts.length - 1; i >= 0 && delta > 0.001; i--) {
    const pris = Math.min(flt(parts[i].qty), delta);
    parts[i].qty = flt(parts[i].qty) - pris;
    delta -= pris;
  }
  return parts.filter((p) => flt(p.qty) > 0.001);
}

function lci_cont_label(r) {
  const parts = lci_cont_parts(r);
  if (!parts.length) return "";
  if (parts.length === 1) return `C${parts[0].no}`;
  return parts.map((p) => `C${p.no} (${format_number(flt(p.qty), null, 0)})`).join(" + ");
}

// ------------------------------------------------------------------ filtre
// Purement visuel : il ne touche JAMAIS frm.doc.articles. Une ligne masquée
// reste dans le document, sinon un filtre supprimerait des lignes à
// l'enregistrement. Le glisser-déposer est neutralisé tant qu'il est actif :
// réordonner une liste partielle déplacerait les lignes cachées.
function lci_filtre(frm) {
  if (!frm.__lci_filtre) frm.__lci_filtre = { decision: "", etat: "", texte: "" };
  return frm.__lci_filtre;
}

function lci_filtre_actif(frm) {
  const f = lci_filtre(frm);
  return !!(f.decision || f.etat || (f.texte || "").trim());
}

function lci_rows_visibles(frm) {
  const f = lci_filtre(frm);
  const q = (f.texte || "").trim().toLowerCase();
  return lci_rows(frm).filter((r) => {
    if (f.decision === "__vide") { if (r.decision) return false; }
    else if (f.decision && (r.decision || "") !== f.decision) return false;
    if (f.etat === "cotee" && !(flt(r.prix_fournisseur) > 0)) return false;
    if (f.etat === "non_cotee" && flt(r.prix_fournisseur) > 0) return false;
    if (f.etat === "qty_ko" && !lci_qty_divergente(r)) return false;
    if (f.etat === "au_dessus"
        && !(flt(r.prix_cible) > 0 && flt(r.prix_fournisseur) > flt(r.prix_cible))) return false;
    if (f.etat === "sans_conteneur" && lci_cont_parts(r).length) return false;
    if (q) {
      const txt = `${r.item_code || ""} ${r.item_name || ""} ${r.item_name_traduit || ""}`.toLowerCase();
      if (!txt.includes(q)) return false;
    }
    return true;
  });
}

function lci_frn_meta(frm, r) {
  const dev = frm.doc.devise || "USD";
  if (!flt(r.prix_fournisseur)) return "";
  const tot = `<span class="lci-frn-tot">${format_currency(flt(r.total_fournisseur), dev)}</span>`;
  if (!flt(r.prix_cible)) return `<div class="lci-frn-meta">${tot}</div>`;
  const e = flt(r.ecart_pct);
  const badge = `<span class="lci-ecart" style="color:${lci_ecart_couleur(e)};">`
    + `${e > 0 ? "+" : ""}${format_number(e, null, 1)} %</span>`;
  return `<div class="lci-frn-meta">${badge} · ${tot}</div>`;
}

async function lci_add_catalogue(frm) {
  const d = new frappe.ui.Dialog({
    title: __("Ajouter un article du catalogue"),
    fields: [
      { fieldname: "item", label: __("Article"), fieldtype: "Link", options: "Item", reqd: 1,
        get_query: () => ({ filters: { disabled: 0 } }) },
      { fieldname: "qty", label: __("Quantité"), fieldtype: "Float", default: 1 },
    ],
    primary_action_label: __("Ajouter"),
    async primary_action(v) {
      d.hide();
      const r = await frappe.db.get_value("Item", v.item,
        ["item_name", "description", "image", "stock_uom", "custom_volume_m3", "item_group"]);
      const it = r.message || {};
      const row = frm.add_child("articles", {
        item_code: v.item,
        item_name: it.item_name || v.item,
        item_group: it.item_group || "",
        qty: flt(v.qty) || 1,
        uom: it.stock_uom || "Pièce",
        description: it.description || "",
        image: it.image || "",
        volume_unitaire_m3: flt(it.custom_volume_m3),
      });
      frm.dirty();
      lci_recalc(frm);
    },
  });
  d.show();
}

// --- Article libre : popup de création complète (image + nom + description) ---
function lci_add_libre(frm) {
  const d = new frappe.ui.Dialog({
    title: __("Nouvel article libre (hors catalogue)"),
    size: "large",
    fields: [
      { fieldname: "item_name", label: __("Désignation"), fieldtype: "Data", reqd: 1,
        description: __("Nom de l'article tel qu'il apparaîtra dans la cotation") },
      { fieldname: "c1", fieldtype: "Column Break" },
      { fieldname: "image", label: __("Image"), fieldtype: "Attach Image" },
      { fieldname: "s1", fieldtype: "Section Break" },
      { fieldname: "qty", label: __("Quantité"), fieldtype: "Float", default: 1 },
      { fieldname: "c2", fieldtype: "Column Break" },
      { fieldname: "uom", label: __("UDM"), fieldtype: "Data", default: "Pièce" },
      { fieldname: "c3", fieldtype: "Column Break" },
      { fieldname: "volume_unitaire_m3", label: __("Volume unitaire (m³)"), fieldtype: "Float" },
      { fieldname: "s2", fieldtype: "Section Break" },
      { fieldname: "description", label: __("Description technique"), fieldtype: "Text Editor" },
    ],
    primary_action_label: __("Ajouter à la liste"),
    primary_action(v) {
      frm.add_child("articles", {
        item_name: v.item_name,
        qty: flt(v.qty) || 1,
        uom: v.uom || "Pièce",
        volume_unitaire_m3: flt(v.volume_unitaire_m3),
        description: v.description || "",
        image: v.image || "",
      });
      d.hide();
      frm.dirty();
      lci_recalc(frm);
      frappe.show_alert({ message: __("Article libre ajouté — enregistrez le document."), indicator: "green" });
    },
  });
  d.show();
}

// --- Organisation : groupe (chemin hiérarchique complet) puis code article ---
async function lci_organize(frm) {
  if (!frm.__lci_paths) {
    const r = await frappe.call({ method: "customization_app.liste_commande_import.get_group_paths" });
    frm.__lci_paths = r.message || {};
  }
  const paths = frm.__lci_paths;
  // compléter item_group manquant depuis la fiche Article
  const missing = lci_rows(frm).filter((x) => x.item_code && !x.item_group).map((x) => x.item_code);
  if (missing.length) {
    const res = await frappe.call({
      method: "frappe.client.get_list",
      args: { doctype: "Item", filters: { name: ["in", missing] },
              fields: ["name", "item_group"], limit_page_length: 0 },
    });
    const m = {};
    (res.message || []).forEach((i) => (m[i.name] = i.item_group));
    lci_rows(frm).forEach((x) => { if (!x.item_group && m[x.item_code]) x.item_group = m[x.item_code]; });
  }
  frm.doc.articles.sort((a, b) => {
    const pa = (a.item_group && paths[a.item_group]) || "￿"; // articles libres à la fin
    const pb = (b.item_group && paths[b.item_group]) || "￿";
    if (pa !== pb) return pa < pb ? -1 : 1;
    return (a.item_code || a.item_name || "").localeCompare(b.item_code || b.item_name || "");
  });
  frm.doc.articles.forEach((x, i) => (x.idx = i + 1));
  frm.dirty();
  lci_render_table(frm);
  frappe.show_alert({ message: __("Articles organisés par groupe puis code — enregistrez pour figer l'ordre (PDF/Excel suivront)."), indicator: "blue" });
}

// --- Doublons : même article sur plusieurs lignes → une seule ligne, quantités ADDITIONNÉES ---
// Bouton NU dans la barre (pas de groupe : un bouton dans un menu déroulant est un bouton
// introuvable), visible sur tout brouillon y compris jamais enregistré. La règle de fusion est
// au serveur (customization_app.lci_doublons) ; ici on ne fait que compter les codes répétés
// pour colorer le bouton et poser un bandeau — indice d'affichage, pas règle métier.
const LCI_DOUBLONS = "🧹 Enlever les doublons";

// identité d'une ligne : code article, sinon désignation normalisée (miroir de lci_doublons._identite)
function lci_identite(r) {
  const code = (r.item_code || "").trim();
  if (code) return code;
  const nom = (r.item_name || "").trim().split(/\s+/).join(" ").toLowerCase();
  return nom ? `libre:${nom}` : null;
}

function lci_nb_repetes(frm) {
  const vus = new Map();   // Map : un code « constructor » ou « __proto__ » ne heurte aucun prototype
  lci_rows(frm).forEach((r) => {
    const k = lci_identite(r);
    if (k !== null) vus.set(k, (vus.get(k) || 0) + 1);
  });
  let n = 0;
  vus.forEach((c) => { if (c > 1) n += 1; });
  return n;
}

function lci_doublons_bouton(frm) {
  if (frm.doc.docstatus !== 0) return;
  const $b = frm.add_custom_button(__(LCI_DOUBLONS), () => lci_enlever_doublons(frm),
                                   __(LCI_GRP_ORGANISER));
  if ($b) {
    $b.attr("title", __("Regroupe les lignes du même article en une seule : les quantités sont ADDITIONNÉES sur la première ligne. Rien n'est écrit avant que vous enregistriez."));
  }
  lci_doublons_etat(frm);
}

// couleur du bouton + bandeau orange, recalculés à chaque rendu de la table
function lci_doublons_etat(frm) {
  const n = lci_nb_repetes(frm);
  const $b = frm.custom_buttons && frm.custom_buttons[__(LCI_DOUBLONS)];
  if ($b) $b.toggleClass("btn-warning", n > 0);
  // le bouton vit désormais dans un menu fermé la plupart du temps : c'est le
  // bouton du GROUPE qui doit porter l'alerte, sinon le signal reste caché.
  const $grp = frm.page && frm.page.get_inner_group_button
    ? frm.page.get_inner_group_button(__(LCI_GRP_ORGANISER)) : null;
  if ($grp && $grp.length) $grp.find("button").toggleClass("btn-warning", n > 0);

  // show_message EMPILE les blocs et clear_headline viderait aussi ceux de Frappe :
  // on ne retire que le nôtre.
  const $box = frm.layout && frm.layout.message;
  if (!$box) return;
  $box.find(".lci-doublons").closest(".form-message").remove();
  if ($box.children().length === 0) $box.addClass("hidden");
  if (n > 0 && frm.doc.docstatus === 0) {
    const html = `<span class="lci-doublons">${__("{0} article(s) apparaissent sur plusieurs lignes —", [n])}
      <a class="lci-doublons-go" href="#" title="${__("Les quantités sont additionnées sur la première ligne ; rien n'est écrit avant l'enregistrement.")}">${__("enlever les doublons")}</a></span>`;
    frm.layout.show_message(html, "orange", true);
    $box.find(".lci-doublons-go").on("click", (e) => { e.preventDefault(); lci_enlever_doublons(frm); });
  }
}

async function lci_enlever_doublons(frm) {
  const rows = lci_rows(frm).map((r) => ({
    name: r.name, item_code: r.item_code, item_name: r.item_name, uom: r.uom, qty: r.qty,
    articles_additionnels: r.articles_additionnels,
  }));
  if (!rows.length) {
    frappe.msgprint(__("Aucune ligne dans la liste."));
    return;
  }
  const r = await frappe.call({
    method: "customization_app.liste_commande_import.fusionner_lignes",
    args: { articles: JSON.stringify(rows) },
    freeze: true,
    freeze_message: __("Recherche des doublons…"),
  });
  const res = r.message || {};
  const non = res.non_fusionnees || [];
  const non_txt = non.length
    ? "<br><br>" + __("Non fusionnées (à trancher à la main) :") + "<ul>" + non.map((x) =>
        `<li><b>${frappe.utils.escape_html(x.article)}</b> — ${x.lignes} ${__("lignes")}, ${__("motif")} : ${frappe.utils.escape_html(x.motif)}</li>`).join("") + "</ul>"
    : "";

  if (!res.doublons) {
    frappe.msgprint({ title: __("Aucune ligne en double"), indicator: non.length ? "orange" : "blue",
      message: __("Chaque article n'apparaît qu'une fois.") + non_txt });
    return;
  }

  // appliquer À L'ÉCRAN seulement : quantités sommées sur la première ligne, lignes en trop retirées
  const a_supprimer = new Set(res.supprimer || []);
  (res.conserver || []).forEach((c) => {
    if (c.fusionnees > 1) {
      const row = lci_rows(frm).find((x) => x.name === c.name);
      if (row) frappe.model.set_value(row.doctype, row.name, "qty", c.qty);
    }
  });
  frm.doc.articles = lci_rows(frm).filter((x) => !a_supprimer.has(x.name));
  lci_reindex(frm);
  frm.dirty();
  lci_recalc(frm);
  frm.refresh_field("articles");
  frappe.msgprint({ title: __("Doublons enlevés"), indicator: "green",
    message: __("{0} ligne(s) en double retirée(s), quantités additionnées sur la première ligne. Enregistrez pour figer (un rechargement annule).", [res.doublons]) + non_txt });
}

async function lci_ai(frm, method, row_name) {
  if (frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez d'abord le document (Ctrl+S)."));
    return;
  }
  try {
    const r = await frappe.call({
      method: `customization_app.liste_commande_import.${method}`,
      args: { docname: frm.doc.name, row_names: row_name ? JSON.stringify([row_name]) : "" },
      freeze: true,
      freeze_message: __("IA en cours…"),
    });
    const n = (r.message?.updated || []).length;
    frappe.show_alert({ message: __("{0} ligne(s) mise(s) à jour", [n]), indicator: "green" });
    frm.reload_doc();
  } catch (err) {
    console.error(err);
  }
}

// Les lignes qui partent chez le fournisseur sans désignation ni description
// en langue cible : celles ajoutées après « Traduire tout » (variantes,
// assemblables…) ou jamais traduites. L'export les enverrait en français.
function lci_lignes_sans_traduction(doc) {
  if (!doc.langue_cible || doc.langue_cible === "Français") return [];
  const texte = (v) => (v || "").replace(/<[^>]*>/g, "").trim();
  return (doc.articles || []).filter((r) =>
    (texte(r.item_name) && !texte(r.item_name_traduit))
    || (texte(r.description) && !texte(r.description_traduite)));
}

// Avant un export : traduit ce qui manque (même IA que « Traduire tout »),
// recharge, puis lance l'export. Rien à traduire → export immédiat.
async function lci_traduire_puis(frm, exporter) {
  if (frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez d'abord le document (Ctrl+S) : l'export part de la version enregistrée."));
    return;
  }
  const manquantes = lci_lignes_sans_traduction(frm.doc);
  if (!manquantes.length) {
    exporter();
    return;
  }
  try {
    const r = await frappe.call({
      method: "customization_app.liste_commande_import.ai_translate",
      args: { docname: frm.doc.name, row_names: JSON.stringify(manquantes.map((x) => x.name)) },
      freeze: true,
      freeze_message: __("Traduction de {0} ligne(s) sans désignation en {1} avant l'export…",
        [manquantes.length, frm.doc.langue_cible]),
    });
    const n = (r.message?.updated || []).length;
    frappe.show_alert({ message: __("{0} ligne(s) traduite(s) — export en cours", [n]), indicator: "green" });
    await frm.reload_doc();
    exporter();
  } catch (err) {
    console.error(err);
    frappe.msgprint({ title: __("Traduction impossible"), indicator: "red",
      message: __("L'export n'a pas été lancé : les lignes sans traduction partiraient en français. Réessayez, ou lancez « IA › Traduire tout ».") });
  }
}

function lci_upload_image(frm, row, champ = "image") {
  if (frm.is_new()) {
    frappe.msgprint(__("Enregistrez d'abord le document pour joindre des images."));
    return;
  }
  // Uploader Frappe : le recadrage s'ouvre tout de suite (ratio libre) — demande du 03/11/2026,
  // « rogner un peu l'image de référence en l'entrant ». Un seul fichier, public, attaché à la liste.
  new frappe.ui.FileUploader({
    doctype: frm.doc.doctype,
    docname: frm.doc.name,
    allow_multiple: false,
    make_attachments_public: true,
    disable_file_browser: true,
    dialog_title: champ === "image_reference" ? __("Image de référence") : __("Image de l'article"),
    restrictions: { allowed_file_types: ["image/*"], crop_image_aspect_ratio: NaN },
    on_success: (file) => {
      const url = file && file.file_url;
      if (!url) return;
      frappe.model.set_value(row.doctype, row.name, champ, url);
      lci_render_table(frm);
    },
  });
}

function lci_desc_dialog(frm, row) {
  const lang = frm.doc.langue_cible || "…";
  const adds = lci_adds(row);
  const esc = frappe.utils.escape_html;
  const adds_html = !adds.length ? "" : `
    <div style="margin-top:6px;">
      ${adds.map((a) => `
        <div style="color:#a8071a;background:#fff1f0;border:1px solid #ffa39e;border-radius:6px;
                    padding:4px 8px;margin-bottom:4px;font-size:12px;">
          ➕ <b>ADDITIONNEL</b> : ${esc(lci_add_label(a))}
          — ${format_number(flt(a.qty_par_pack), null, 0)}/pack × ${format_number(lci_qty_ret(row), null, 0)}
          = <b>${format_number(flt(a.qty_par_pack) * lci_qty_ret(row), null, 0)} ${esc(a.uom || "")}</b>
        </div>`).join("")}
      <div class="lci-gmeta">${__("Ajoutés automatiquement EN ROUGE dans le PDF de cotation (description + quantité + image). Gestion via le bouton 🧬 de la ligne (✕ pour retirer).")}</div>
    </div>`;
  const d = new frappe.ui.Dialog({
    title: __("Textes — {0}", [row.item_name || row.item_code || ""]),
    size: "extra-large",
    fields: [
      ...(adds.length ? [
        { fieldname: "adds_info", fieldtype: "HTML",
          options: `<div><b style="font-size:12px;">${__("Articles ADDITIONNELS de cette ligne (en plus du pack)")}</b>${adds_html}</div>` },
        { fieldname: "s_texts", fieldtype: "Section Break" },
      ] : []),
      { fieldname: "col_orig", fieldtype: "Column Break", label: __("Original (français)") },
      { fieldname: "item_name", label: __("Désignation"), fieldtype: "Data",
        default: row.item_name || "" },
      { fieldname: "description", label: __("Description technique"), fieldtype: "Text Editor",
        default: row.description || "" },
      { fieldname: "col_trad", fieldtype: "Column Break", label: __("Traduction ({0})", [lang]) },
      { fieldname: "item_name_traduit", label: __("Désignation traduite"), fieldtype: "Data",
        default: row.item_name_traduit || "" },
      { fieldname: "description_traduite", label: __("Description traduite"), fieldtype: "Text",
        default: row.description_traduite || "" },
      { fieldname: "s_preview", fieldtype: "Section Break",
        label: __("👁 Aperçu export (tel que dans l'Excel / PDF)") },
      { fieldname: "preview", fieldtype: "HTML" },
    ],
    primary_action_label: __("Appliquer"),
    primary_action(v) {
      frappe.model.set_value(row.doctype, row.name, "item_name", v.item_name || "");
      frappe.model.set_value(row.doctype, row.name, "description", v.description || "");
      frappe.model.set_value(row.doctype, row.name, "item_name_traduit", v.item_name_traduit || "");
      frappe.model.set_value(row.doctype, row.name, "description_traduite", v.description_traduite || "");
      d.hide();
      lci_render_table(frm);
    },
  });
  d.show();

  // aperçu export : rendu par le MÊME code que l'Excel/PDF (dernière sauvegarde)
  const $p = d.fields_dict.preview.$wrapper;
  if (frm.is_new() || !row.name || row.name.startsWith("new-")) {
    $p.html(`<div class="text-muted">${__("Enregistrez le document pour voir l'aperçu export.")}</div>`);
  } else {
    $p.html(`<div class="text-muted">${__("Chargement…")}</div>`);
    frappe.call({
      method: "customization_app.liste_commande_import.preview_row_export",
      args: { docname: frm.doc.name, row_name: row.name },
    }).then((res) => {
      const p = res.message || {};
      $p.html(`
        <div style="border:1px solid var(--border-color,#d5dae1);border-radius:8px;padding:10px 12px;
                    background:var(--bg-light-gray,#fafbfc);font-size:12px;">
          <div style="font-weight:700;">${esc(p.name || "")}
            <span class="lci-gmeta" style="float:right;">${esc(p.lang || "")} · ${esc(p.qty || "")}</span></div>
          <div style="white-space:pre-wrap;margin-top:6px;">${esc(p.desc || "")}</div>
          ${(p.adds || []).map((l) => `<div style="color:#b00020;font-weight:700;">${esc(l)}</div>`).join("")}
        </div>
        ${frm.is_dirty() ? `<div class="lci-gmeta" style="margin-top:4px;">⚠️ ${__("Modifications non enregistrées : l'aperçu reflète la dernière sauvegarde (Ctrl+S puis rouvrir).")}</div>` : ""}`);
    }).catch(() => $p.html(`<div class="text-danger">${__("Aperçu indisponible.")}</div>`));
  }
}

// ------------------------------------------------------------------ table

// Rapprochement des montants : quatre chiffres qui ne veulent pas dire la même
// chose. Tant qu'ils cohabitent sans être nommés, « la somme ne correspond pas
// à l'Excel » revient à chaque cotation.
function lci_rapprochement(frm) {
  const dev = frm.doc.devise || "USD";
  const fichier = flt(frm.doc.montant_fichier);
  if (!fichier) return "";
  const propose = flt(frm.doc.montant_propose);
  const retenu = flt(frm.doc.montant_retenu);
  const div = cint(frm.doc.nb_lignes_divergentes);
  const ecart = propose - fichier;
  const colle = Math.abs(ecart) < Math.max(0.01, fichier * 0.001);
  const sep = `<span class="lci-rapp-sep">·</span>`;
  return `<div class="lci-rapp${colle ? " ok" : ""}">
    ${colle ? "✅" : "📊"} ${__("Son fichier")} : <b>${format_currency(fichier, dev)}</b>${sep}
    ${__("à nos quantités")} : <b>${format_currency(propose, dev)}</b>${sep}
    ${__("retenu")} : <b>${format_currency(retenu, dev)}</b>
    ${colle ? "" : `<br>${__("Écart de {0} — {1} ligne(s) cotée(s) sur une autre quantité que la nôtre.",
      [`<b>${format_currency(Math.abs(ecart), dev)}</b>`, `<b>${div}</b>`])}
      ${div ? `<a href="#" class="lci-fl-voir">${__("voir ces lignes")}</a>` : ""}`}
  </div>`;
}

function lci_barre_filtre(frm, rows, vis) {
  const F = lci_filtre(frm);
  const opt = (v, lbl, sel) => `<option value="${v}" ${sel === v ? "selected" : ""}>${lbl}</option>`;
  const actif = lci_filtre_actif(frm);
  return `<div class="lci-filtres">
    <span>🔎</span>
    <select data-fl="decision">
      ${opt("", __("Toutes les décisions"), F.decision)}
      ${opt("__vide", __("— sans décision —"), F.decision)}
      ${["À négocier", "Accepté", "Abandonné"].map((o) => opt(o, __(o), F.decision)).join("")}
    </select>
    <select data-fl="etat">
      ${opt("", __("Toutes les lignes"), F.etat)}
      ${opt("cotee", __("Cotées"), F.etat)}
      ${opt("non_cotee", __("Non cotées"), F.etat)}
      ${opt("qty_ko", __("Quantité divergente"), F.etat)}
      ${opt("au_dessus", __("Au-dessus de la cible"), F.etat)}
      ${opt("sans_conteneur", __("Sans conteneur"), F.etat)}
    </select>
    <input type="search" data-fl="texte" value="${frappe.utils.escape_html(F.texte || "")}"
           placeholder="${__("code ou désignation…")}" style="width:180px;">
    ${actif ? `<button class="btn btn-xs btn-default" data-fl="reset">✕ ${__("Filtre")}</button>` : ""}
    <span class="lci-fl-count${actif ? " lci-fl-on" : ""}">
      ${actif ? __("{0} ligne(s) sur {1}", [vis.length, rows.length])
              : __("{0} ligne(s)", [rows.length])}</span>
    ${actif ? `<span class="lci-fl-count">${__("· réorganisation désactivée sous filtre")}</span>` : ""}
    <span class="lci-sel-bar-slot"></span>
  </div>`;
}

// ─── sélection de lignes : dupliquer / copier vers une autre liste (demande utilisateur 25/09/2026)
function lci_selection(frm) {
  if (!frm._lci_sel) frm._lci_sel = new Set();
  const noms = new Set(lci_rows(frm).map((r) => r.name));
  frm._lci_sel.forEach((n) => { if (!noms.has(n)) frm._lci_sel.delete(n); });   // lignes disparues
  return frm._lci_sel;
}

function lci_sel_barre(frm) {
  // la table vit dans .lci-table-wrap, inséré AVANT le champ HTML (voir lci_render_table)
  const $t = $(frm.wrapper).find(".lci-table-wrap"), sel = lci_selection(frm), n = sel.size;
  const $slot = $t.find(".lci-sel-bar-slot");
  if (!n) { $slot.html(""); return; }
  $slot.html(`<span class="lci-sel-bar"><b>${__("{0} cochée(s)", [n])}</b>
    <button class="btn btn-xs btn-default" data-sel="dup" title="${__("Une copie de chaque ligne cochée, juste en dessous")}">⧉ ${__("Dupliquer")}</button>
    <button class="btn btn-xs btn-default" data-sel="copier" title="${__("Copier ces lignes vers une autre liste (brouillon existant ou nouvelle)")}">📋 ${__("Copier vers une liste…")}</button>
    <button class="btn btn-xs btn-default" data-sel="desc" title="${__("Ajouter la même phrase à la description ou à l'observation de chaque ligne cochée")}">📝 ${__("Ajouter au texte…")}</button>
    <button class="btn btn-xs btn-default" data-sel="aucune" title="${__("Tout décocher")}">✕</button></span>`);
  lci_neutraliser_submit($slot);
  $slot.find('[data-sel="dup"]').on("click", () => lci_dupliquer(frm, lci_rows(frm).filter((r) => sel.has(r.name))));
  $slot.find('[data-sel="copier"]').on("click", () => lci_copier_vers(frm, lci_rows(frm).filter((r) => sel.has(r.name))));
  $slot.find('[data-sel="desc"]').on("click", () => lci_ajouter_texte(frm, lci_rows(frm).filter((r) => sel.has(r.name))));
  $slot.find('[data-sel="aucune"]').on("click", () => { sel.clear(); lci_render_table(frm); });
}

// Un <button> sans type est un bouton de soumission : la colonne Frappe étant un
// <form>, « Entrée » dans n'importe quel champ cliquait le premier de la table.
function lci_neutraliser_submit($zone) {
  $zone.find("button:not([type])").attr("type", "button");
}

// « 12*24 », « 1500 / 3 », « 2x36 », « (10+2)*3 » → nombre ; null si ce n'est pas
// une expression complète et sûre (chiffres, + - * / x × , . et parenthèses).
function lci_eval_num(txt) {
  let s = String(txt ?? "").trim().replace(/[x×X]/g, "*").replace(/,/g, ".").replace(/\s+/g, "");
  if (!s || !/[+\-*/]/.test(s.slice(1))) return null;       // pas d'opérateur : nombre simple
  if (!/^[\d.()+\-*/]+$/.test(s)) return null;
  if (/[+\-*/]$/.test(s) || /\/0(?![\d.])/.test(s)) return null;
  let v;
  try { v = Function(`"use strict"; return (${s});`)(); } catch (e) { return null; }
  if (typeof v !== "number" || !isFinite(v)) return null;
  return Math.round(v * 1e6) / 1e6;
}

// Ajoute une même phrase à la description des lignes cochées (fin ou tête du texte)
// — ou à leur observation, ce qui part au fournisseur dans le fichier renvoyé
// (demande 30/09). Une ligne qui contient déjà la phrase est laissée telle
// quelle : on peut rejouer sans doublon.
function lci_ajouter_texte(frm, rows) {
  if (!rows.length) return;
  const esc = frappe.utils.escape_html;
  const d = new frappe.ui.Dialog({
    title: __("Ajouter au texte de {0} ligne(s)", [rows.length]),
    fields: [
      { fieldname: "texte", label: __("Phrase à ajouter"), fieldtype: "Small Text", reqd: 1,
        description: __("Chaque retour à la ligne devient un paragraphe.") },
      { fieldname: "ou", label: __("Position"), fieldtype: "Select",
        options: ["À la fin", "En tête"].join("\n"), default: "À la fin" },
      { fieldname: "cible", label: __("Dans"), fieldtype: "Select",
        options: ["Description", "Description traduite", "Les deux", "Observation"].join("\n"), default: "Description" },
      { fieldname: "apercu", fieldtype: "HTML",
        options: `<div class="lci-gmeta">${rows.slice(0, 8).map((r) => esc(r.item_name || r.item_code || "?")).join(" · ")}${
          rows.length > 8 ? " …" : ""}</div>` },
    ],
    primary_action_label: __("Ajouter"),
    primary_action(v) {
      const lignes = (v.texte || "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
      if (!lignes.length) return;
      const html = lignes.map((l) => `<p>${esc(l)}</p>`).join("");
      const brut = lignes.join("\n");
      const en_tete = v.ou === "En tête";
      const vers_desc = v.cible === "Description" || v.cible === "Les deux";
      const vers_trad = v.cible === "Description traduite" || v.cible === "Les deux";
      const vers_obs = v.cible === "Observation";
      // texte brut (traduction, observation) : la phrase s'ajoute sur sa propre ligne
      const ajouter_brut = (cur) => (!cur ? brut : en_tete ? brut + "\n" + cur : cur + "\n" + brut);
      let faites = 0, deja = 0;
      rows.forEach((r) => {
        let touche = false;
        if (vers_desc) {
          const cur = r.description || "";
          if (cur.includes(html)) deja += 1;
          else {
            frappe.model.set_value(r.doctype, r.name, "description", en_tete ? html + cur : cur + html);
            touche = true;
          }
        }
        if (vers_trad) {
          const cur = r.description_traduite || "";
          if (!cur.includes(brut)) {
            frappe.model.set_value(r.doctype, r.name, "description_traduite", ajouter_brut(cur));
            touche = true;
          }
        }
        if (vers_obs) {
          const cur = r.observation || "";
          if (cur.includes(brut)) deja += 1;
          else {
            frappe.model.set_value(r.doctype, r.name, "observation", ajouter_brut(cur));
            touche = true;
          }
        }
        if (touche) faites += 1;
      });
      d.hide();
      if (faites) frm.dirty();
      lci_render_table(frm);
      frappe.show_alert({
        message: __("{0} ligne(s) complétée(s){1} — pensez à enregistrer.", [faites, deja ? __(", {0} contenai(en)t déjà la phrase", [deja]) : ""]),
        indicator: faites ? "green" : "orange" });
    },
  });
  d.show();
}

// miroir de lci_copie.CHAMPS_COPIES : ce que nous avons saisi, jamais la réponse du fournisseur
const LCI_CHAMPS_COPIES = ["item_code", "item_name", "item_group", "qty", "uom", "volume_unitaire_m3", "image", "image_reference", "description",
  "item_name_traduit", "description_traduite", "articles_additionnels", "prix_cible", "moq", "qty_par_carton", "volume_carton_m3", "volume_estime"];

function lci_copie_de(row) {
  const c = {};
  LCI_CHAMPS_COPIES.forEach((k) => { if (row[k] !== undefined && row[k] !== null && row[k] !== "") c[k] = row[k]; });
  return c;
}

// Duplique les lignes données, chaque copie juste sous son original ; à enregistrer ensuite.
function lci_dupliquer(frm, rows) {
  if (!rows.length) return;
  const noms = new Set(rows.map((r) => r.name));
  const arr = frm.doc.articles, nouveau = [];
  arr.forEach((r) => {
    nouveau.push(r);
    if (noms.has(r.name)) {
      const copie = frm.add_child("articles", lci_copie_de(r));
      nouveau.push(copie);
    }
  });
  // add_child a ajouté les copies en fin de tableau : on remet l'ordre voulu
  frm.doc.articles = nouveau;
  lci_selection(frm).clear();
  lci_reindex(frm);
  frm.dirty();
  lci_recalc(frm);
  frm.refresh_field("articles");
  frappe.show_alert({ message: __("{0} ligne(s) dupliquée(s). Enregistrez pour figer.", [rows.length]), indicator: "green" });
}

// Copie les lignes vers une autre liste (brouillon existant ou nouvelle) — côté serveur, sur les
// lignes enregistrées : la liste doit être sauvegardée d'abord.
function lci_copier_vers(frm, rows) {
  if (!rows.length) return;
  if (frm.is_dirty() || frm.is_new()) {
    frappe.msgprint(__("Enregistrez d'abord la liste : la copie part des lignes enregistrées."));
    return;
  }
  const d = new frappe.ui.Dialog({
    title: __("Copier {0} ligne(s) vers une liste", [rows.length]),
    fields: [
      { fieldtype: "Link", fieldname: "target", label: __("Liste existante (brouillon)"), options: "Liste Commande Import",
        get_query: () => ({ filters: { statut: "Brouillon", name: ["!=", frm.doc.name] } }),
        description: __("Laissez vide pour créer une nouvelle liste.") },
      { fieldtype: "Data", fieldname: "titre", label: __("Titre de la nouvelle liste"), default: __("Copie de {0}", [frm.doc.titre || frm.doc.name]) },
      { fieldtype: "HTML", options: `<p class="text-muted small">${__("Sont copiés : article, désignation, quantité, unité, volume, image, descriptions et traductions, additionnels, prix cible, MOQ, carton. Pas la réponse du fournisseur (prix, quantités cotées, décisions, remarques, conteneurs).")}</p>` },
    ],
    primary_action_label: __("Copier"),
    primary_action: async (v) => {
      d.hide();
      let r;
      try {
        r = await frappe.call({ method: "customization_app.liste_commande_import.copier_lignes",
          args: { source: frm.doc.name, row_names: rows.map((x) => x.name), target: v.target || null, titre: v.titre || null },
          freeze: true, freeze_message: __("Copie des lignes…") });
      } catch (e) { return; }
      const res = r.message;
      lci_selection(frm).clear(); lci_render_table(frm);
      frappe.msgprint({ title: __("Lignes copiées"), indicator: "green",
        message: `${__("{0} ligne(s) copiée(s) vers", [res.nb])} <a href="/app/liste-commande-import/${encodeURIComponent(res.name)}">${frappe.utils.escape_html(res.titre || res.name)}</a>` +
          `<div style="margin-top:8px"><button class="btn btn-xs btn-primary" onclick="frappe.set_route('Form','Liste Commande Import','${frappe.utils.escape_html(res.name)}')">${__("Ouvrir la liste")}</button></div>` });
    },
  });
  d.show();
}

function lci_render_table(frm) {
  const field = frm.get_field("articles");
  if (!field || !field.$wrapper) return;
  let $t = field.$wrapper.parent().find(".lci-table-wrap");
  if (!$t.length) {
    $t = $('<div class="lci-table-wrap"></div>').insertBefore(field.$wrapper);
  }
  const rows = lci_rows(frm);
  const vis = lci_rows_visibles(frm);      // filtre : affichage seulement
  const filtre_on = lci_filtre_actif(frm);
  const esc = frappe.utils.escape_html;
  const paths = frm.__lci_paths || {};
  const strip = (h) => $("<div>").html((h || "").replace(/<br\s*\/?>/gi, " ")).text();
  const V = lci_cols();          // colonnes retenues par l'utilisateur
  const dev = frm.doc.devise || "USD";
  // #, désignation, qté et actions sont toujours là ; le reste est facultatif
  const nb_cols = 4 + LCI_COLONNES.filter((c) => V[c.cle]).length;

  let body = "";
  let prev_group = null;
  vis.forEach((r) => {
    const i = rows.indexOf(r);   // la position affichée reste la vraie position
    // en-tête de groupe (chemin hiérarchique complet) quand le groupe change
    const g = r.item_group || "";
    if (g !== prev_group) {
      const label = g ? (paths[g] || g) : __("Articles libres / sans groupe");
      const members = vis.filter((x) => (x.item_group || "") === g);
      const vol = members.reduce((s, x) => s + flt(x.volume_ligne_m3), 0);
      const mnt = members.reduce((s2, x) => s2 + flt(x.total_fournisseur), 0);
      body += `<tr class="lci-ghead"><td colspan="${nb_cols}">📁 ${esc(label)}
        <span class="lci-gmeta">· ${members.length} article(s) · ${format_number(vol, null, 3)} m³${
          mnt ? " · " + format_currency(mnt, frm.doc.devise || "USD") : ""}</span></td></tr>`;
      prev_group = g;
    }
    const tr_name = (r.item_name_traduit || "").trim();
    const tr_desc = strip(r.description_traduite);
    const tr_txt = [tr_name, tr_desc].filter(Boolean).join(" — ");
    const dec_cls = r.decision === "Accepté" ? " lci-dec-ok"
      : r.decision === "Abandonné" ? " lci-dec-ko" : "";
    const cells = [];
    cells.push(`<td class="lci-c lci-drag" title="${__("Glisser pour déplacer · double-clic : envoyer à la ligne…")}">
        <div class="lci-dragnum">⠿ ${i + 1}</div>
        <div class="lci-updown"><span data-act="up" title="${__("Monter")}">▲</span><span data-act="down" title="${__("Descendre")}">▼</span></div>
      </td>`);

    if (V.image) {
      const adds_img = lci_adds(r).filter((a) => a.image);
      cells.push(`<td class="lci-c">
        <div class="lci-imgbox" data-act="image" title="${__("Changer l'image")}">
          ${r.image ? `<img src="${esc(r.image)}">` : `<span class="lci-noimg">📦</span>`}
        </div>
        ${r.image_reference
          ? `<div class="lci-refbox" data-act="imgref" title="${__("Image de référence (montrée au fournisseur dans les PDF et exports) — cliquer pour la changer")}">
              <img src="${esc(r.image_reference)}">
              <span class="lci-ref-x" data-act="imgref-del" title="${__("Retirer l'image de référence")}">✕</span>
              <div class="lci-ref-l">📌 ${__("Réf.")}</div></div>`
          : `<div class="lci-ref-add" data-act="imgref" title="${__("Ajouter une image de référence : montrée à côté de la photo au fournisseur (PDF et exports)")}">📌 ${__("Réf.")}</div>`}
        ${adds_img.length ? `<div class="lci-addimgs">${adds_img.map((a) =>
          `<img class="lci-addimg" src="${esc(a.image)}" title="${esc(a.item_name || a.item_code)} (ADDITIONNEL)">`).join("")}</div>` : ""}
      </td>`);
    }

    const d0 = strip(r.description);
    cells.push(`<td>
      ${r.item_code
        ? `<a href="/app/item/${encodeURIComponent(r.item_code)}" target="_blank" class="lci-code">${esc(r.item_code)}</a>`
        : `<span class="lci-libre">${__("libre")}</span>${frm.is_new() ? "" : ` <a class="lci-regler-lien" data-act="regler" title="${__("Rattacher cette ligne à un article du catalogue, ou créer l’article")}">🔗 ${__("Rattacher")} / ➕ ${__("Créer")}</a>`}`}
      <input class="lci-inp lci-name" data-f="item_name" value="${esc(r.item_name || "")}"
             placeholder="${__("Désignation…")}">
      ${d0 ? `<div class="lci-desc0" data-act="desc" title="${esc(d0)}">${esc(d0.slice(0, 100))}${d0.length > 100 ? "…" : ""}</div>` : ""}
      ${tr_txt ? `<div class="lci-tr" data-act="desc" title="${esc(tr_txt)}">🌐 ${esc(tr_txt.slice(0, 90))}${tr_txt.length > 90 ? "…" : ""}</div>` : ""}
      ${r.description_fournisseur ? `<div class="lci-frn-desc" data-frn-desc="${esc(r.name)}" title="${esc(__("Description du fournisseur") + " : " + r.description_fournisseur)}"
          style="font-size:11px;margin-top:2px;padding:1px 6px;border-radius:5px;background:#fff7e6;color:#874d00;cursor:pointer;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;max-width:460px;">🏭 ${esc(r.description_fournisseur.slice(0, 160))}</div>` : ""}
      ${lci_cmp_pastille(r)}
      ${r.controle_description ? `<div title="${esc(__("Contrôle de la description (IA), à l'import de la réponse du fournisseur") + " : " + r.controle_description)}"
          style="font-size:10.5px;margin-top:2px;color:${r.controle_description.startsWith("✓") ? "#237804" : r.controle_description.startsWith("⚠") ? "#a8071a" : "#ad4e00"};${r.controle_description.startsWith("✓") ? "" : "font-weight:700;"}">${esc(r.controle_description.slice(0, 110))}</div>` : ""}
      ${lci_marque_de(frm, r.name) ? `<div class="lci-mark" data-act="marques" title="${__("Shipping mark de cet article (imprimée sur les cartons et dans le PDF du plan de chargement) — cliquer pour modifier")}">🏷️ ${esc(lci_marque_de(frm, r.name))}</div>` : ""}
      ${lci_adds(r).map((a, ai) => `
        <div class="lci-add">➕ <b>ADDITIONNEL</b> : ${esc(lci_add_label(a))}
          — ${format_number(flt(a.qty_par_pack), null, 0)}/pack × ${format_number(lci_qty_ret(r), null, 0)}
          = <b>${format_number(flt(a.qty_par_pack) * lci_qty_ret(r), null, 0)} ${esc(a.uom || "")}</b>
          ${lci_marque_de(frm, "acc:" + (a.item_code || a.item_name || "")) ? `<span class="lci-mark lci-mark-acc" data-act="marques" title="${__("Shipping mark des cartons de cet accessoire")}">🏷️ ${esc(lci_marque_de(frm, "acc:" + (a.item_code || a.item_name || "")))}</span>` : ""}
          <span class="lci-add-x" data-addx="${ai}" title="${__("Retirer cet additionnel")}">✕</span></div>`).join("")}
    </td>`);

    cells.push(`<td><input class="lci-inp lci-num" data-f="qty" type="text" inputmode="decimal" autocomplete="off" value="${r.qty ?? ""}"></td>`);
    if (V.uom) cells.push(`<td><input class="lci-inp lci-uom" data-f="uom" value="${esc(r.uom || "")}"></td>`);
    if (V.vol_unit) {
      cells.push(`<td><input class="lci-inp lci-num${r.volume_estime ? " lci-vol-est" : ""}"
                 data-f="volume_unitaire_m3" type="text" inputmode="decimal" autocomplete="off"
                 value="${r.volume_unitaire_m3 ?? ""}"
                 title="${r.volume_estime ? __("Volume estimé par l'IA — non recopié sur la fiche Article")
                                          : __("Volume unitaire (m³)")}">
        ${r.volume_estime ? `<div class="lci-vol-est-l">≈ ${__("estimé")}</div>` : ""}</td>`);
    }
    if (V.vol_ligne) {
      cells.push(`<td class="lci-c lci-volligne">${format_number(flt(r.volume_ligne_m3), null, 3)}</td>`);
    }
    if (V.prix_cible) {
      cells.push(`<td><input class="lci-inp lci-num lci-cible" data-f="prix_cible" type="text" inputmode="decimal" autocomplete="off"
                 value="${r.prix_cible || ""}" placeholder="${__("cible")}"></td>`);
    }
    if (V.prix_frn) {
      cells.push(`<td>
        <input class="lci-inp lci-num lci-frn" data-f="prix_fournisseur" type="text" inputmode="decimal" autocomplete="off"
               value="${r.prix_fournisseur || ""}" placeholder="${__("fourn.")}">
        ${lci_frn_meta(frm, r)}
        ${r.reponse_source ? `<div class="lci-src" title="${esc(r.reponse_source)}">↩ ${esc(r.reponse_source.slice(0, 26))}</div>` : ""}
      </td>`);
    }
    if (V.qty_frn) {
      // une quantité cotée différente de la nôtre change le prix négocié :
      // elle doit se voir, pas se deviner.
      const ecart_q = flt(r.qty_fournisseur) > 0 && Math.abs(flt(r.qty_fournisseur) - flt(r.qty)) > 0.001;
      cells.push(`<td>
        <input class="lci-inp lci-num${ecart_q ? " lci-qty-ko" : ""}" data-f="qty_fournisseur"
               type="text" inputmode="decimal" autocomplete="off" value="${r.qty_fournisseur || ""}" placeholder="${__("qté")}"
               title="${__("Quantité cotée ou facturée par le fournisseur")}">
        ${ecart_q ? `<div class="lci-qty-note">${__("nous : {0}", [format_number(flt(r.qty), null, 0)])}</div>` : ""}
      </td>`);
    }
    if (V.qty_cible) {
      // ce qu'on retient après arbitrage : vide = on garde notre quantité.
      const q_ret = lci_qty_ret(r);
      const base = flt(r.qty_fournisseur) || flt(r.qty);
      const bouge = flt(r.qty_cible) > 0 && Math.abs(q_ret - base) > 0.001;
      cells.push(`<td>
        <input class="lci-inp lci-num${bouge ? " lci-ret-ko" : ""}" data-f="qty_cible"
               type="text" inputmode="decimal" autocomplete="off" value="${r.qty_cible || ""}"
               placeholder="${format_number(flt(r.qty), null, 0)}"
               title="${__("Quantité retenue pour la contre-proposition (vide = {0})", [format_number(flt(r.qty), null, 0)])}">
      </td>`);
    }
    if (V.prix_neg) {
      const t = flt(r.total_retenu);
      cells.push(`<td>
        <input class="lci-inp lci-num lci-neg" data-f="prix_cible_negocie" type="text" inputmode="decimal" autocomplete="off"
               value="${r.prix_cible_negocie || ""}"
               placeholder="${r.prix_fournisseur ? format_number(flt(r.prix_fournisseur), null, 4) : __("négocié")}"
               title="${__("Prix que nous demandons au second tour (vide = son prix accepté)")}">
        ${t ? `<div class="lci-frn-meta lci-frn-tot">${format_currency(t, dev)}</div>` : ""}
      </td>`);
    }
    if (V.decision) {
      cells.push(`<td>
        <select class="lci-inp lci-dec" data-f="decision">
          ${["", "À négocier", "Accepté", "Abandonné"].map((o) =>
            `<option value="${esc(o)}" ${(r.decision || "") === o ? "selected" : ""}>${esc(o || "—")}</option>`).join("")}
        </select>
      </td>`);
    }
    if (V.remarque) {
      const rq = r.remarque_fournisseur || "";
      cells.push(`<td><input class="lci-inp lci-rq" data-f="remarque_fournisseur"
                 value="${esc(rq)}" title="${esc(rq)}" placeholder="${__("observation…")}"></td>`);
    }
    if (V.observation) {
      const ob = r.observation || "";
      const auto = ob && ob === (r.observation_auto || "");
      cells.push(`<td>
        <textarea class="lci-inp lci-obs${auto ? " lci-obs-auto" : ""}" data-f="observation" rows="2"
          placeholder="${__("écrite seule à l'enregistrement…")}"
          title="${auto ? __("Texte généré : il suit les écarts tant que vous n'y touchez pas.")
                        : __("Texte à vous : l'automatisme ne l'écrasera plus.")}">${esc(ob)}</textarea>
      </td>`);
    }
    if (V.conteneur) {
      const cl = lci_cont_label(r);
      cells.push(`<td class="lci-c">${cl
        ? `<span class="lci-cont">${esc(cl)}</span>`
        : `<span style="opacity:.3;">—</span>`}</td>`);
    }
    if (V.desc) {
      cells.push(`<td class="lci-c lci-desc-state" data-act="desc" title="${__("Voir / éditer la description")}">
        ${r.description ? "📝" : '<span style="opacity:.25;">📝</span>'}${r.description_traduite ? " 🌐" : ""}
      </td>`);
    }
    cells.push(`<td class="lci-actions">
      <button class="btn btn-xs btn-default" data-act="dup" title="${__("Dupliquer cette ligne (copie juste en dessous, sans la réponse du fournisseur)")}">⧉</button>
      ${r.item_code ? `<button class="btn btn-xs btn-default" data-act="fam" title="${__("Variantes / articles apparentés")}">🧬</button>` : ""}
      <button class="btn btn-xs btn-default" data-act="ai" title="${__("Améliorer cette ligne (IA)")}">✨</button>
      <button class="btn btn-xs btn-default" data-act="tr" title="${__("Traduire cette ligne (IA)")}">🌐</button>
      <button class="btn btn-xs btn-default" data-act="del" title="${__("Supprimer")}">🗑</button>
    </td>`);

    const sel = lci_selection(frm);
    cells.unshift(`<td class="lci-c lci-selcell"><input type="checkbox" class="lci-sel" ${sel.has(r.name) ? "checked" : ""} title="${__("Cocher pour dupliquer ou copier plusieurs lignes")}"></td>`);
    body += `<tr data-name="${esc(r.name)}" data-idx="${i}" class="${dec_cls.trim()}${sel.has(r.name) ? " lci-selected" : ""}">${cells.join("")}</tr>`;
  });

  const th = [];
  th.push(`<th style="width:30px;" class="lci-c"><input type="checkbox" class="lci-sel-all" title="${__("Tout cocher / décocher (lignes affichées)")}"></th>`);
  th.push(`<th style="width:46px;">#</th>`);
  if (V.image) th.push(`<th style="width:60px;">${__("Image")}</th>`);
  th.push(`<th>${__("Article / Désignation")}</th>`);
  th.push(`<th style="width:90px;">${__("Qté")}</th>`);
  if (V.uom) th.push(`<th style="width:70px;">${__("UDM")}</th>`);
  if (V.vol_unit) th.push(`<th style="width:90px;">${__("Vol. unit (m³)")}</th>`);
  if (V.vol_ligne) th.push(`<th style="width:80px;">${__("Vol. ligne")}</th>`);
  if (V.prix_cible) th.push(`<th style="width:92px;">${__("Prix cible")} (${esc(dev)})</th>`);
  if (V.prix_frn) th.push(`<th style="width:120px;">${__("Prix fourn.")} (${esc(dev)})</th>`);
  if (V.qty_frn) th.push(`<th style="width:92px;">${__("Qté fourn.")}</th>`);
  if (V.qty_cible) th.push(`<th style="width:92px;">${__("Qté retenue")}</th>`);
  if (V.prix_neg) th.push(`<th style="width:110px;">${__("Prix négocié")} (${esc(dev)})</th>`);
  if (V.decision) th.push(`<th style="width:104px;">${__("Décision")}</th>`);
  if (V.remarque) th.push(`<th style="width:160px;">${__("Remarque fourn.")}</th>`);
  if (V.observation) th.push(`<th style="width:220px;">${__("Observation")}</th>`);
  if (V.conteneur) th.push(`<th style="width:90px;">${__("Conteneur")}</th>`);
  if (V.desc) th.push(`<th style="width:56px;">${__("Desc.")}</th>`);
  th.push(`<th style="width:140px;">${__("Actions")}</th>`);

  $t.html(`
    <style>
      /* La table défile DANS son cadre : c'est ce qui permet de figer la barre de filtre et
         l'en-tête des colonnes. Le débordement horizontal faisait déjà de ce bloc un conteneur
         de défilement — sans hauteur maximale, une position collante n'a rien à quoi se
         raccrocher et l'en-tête part avec la page.
         (Pas d'accent grave dans ce commentaire : il vit dans un gabarit JS.) */
      .lci-table-wrap { overflow: auto; margin-bottom: 8px; max-height: calc(100vh - 210px); }
      table.lci-tbl { width: 100%; border-collapse: collapse; font-size: 12.5px; }
      table.lci-tbl th { background: var(--bg-light-gray,#f6f8fa); color: #6b7280; font-size: 10.5px;
        text-transform: uppercase; padding: 6px 8px; text-align: left; white-space: nowrap;
        border-bottom: 1px solid var(--border-color,#e4e8ee);
        position: sticky; top: 38px; z-index: 5; }
      table.lci-tbl td { padding: 5px 8px; border-bottom: 1px solid var(--border-color,#eef1f5); vertical-align: middle; }
      .lci-c { text-align: center; }
      .lci-imgbox { width: 54px; height: 54px; border-radius: 8px; background: var(--bg-light-gray,#f6f8fa);
        display: inline-flex; align-items: center; justify-content: center; cursor: pointer;
        border: 1px solid var(--border-color,#e4e8ee); overflow: hidden; }
      .lci-imgbox img { max-width: 100%; max-height: 100%; object-fit: contain; }
      .lci-imgbox:hover { box-shadow: 0 0 0 2px #91caff; }
      .lci-noimg { font-size: 22px; color: #c3cad4; }
      .lci-refbox { position: relative; width: 54px; height: 54px; margin-top: 3px; border-radius: 8px; background: #fff;
        display: inline-flex; align-items: center; justify-content: center; cursor: pointer;
        border: 1px solid #91caff; overflow: hidden; }
      .lci-refbox img { max-width: 100%; max-height: 100%; object-fit: contain; }
      .lci-refbox:hover { box-shadow: 0 0 0 2px #91caff; }
      .lci-ref-l { position: absolute; left: 0; right: 0; bottom: 0; font-size: 8.5px; color: #0958d9;
        background: rgba(230,244,255,.92); line-height: 1.25; }
      .lci-ref-x { position: absolute; top: 0; right: 3px; font-size: 10px; font-weight: 700; color: #a8071a;
        cursor: pointer; display: none; }
      .lci-refbox:hover .lci-ref-x { display: block; }
      .lci-ref-add { margin-top: 3px; font-size: 9.5px; color: #8c8c8c; cursor: pointer; border: 1px dashed #d9d9d9;
        border-radius: 6px; padding: 1px 5px; display: inline-block; white-space: nowrap; }
      .lci-ref-add:hover { color: #0958d9; border-color: #91caff; }
      .lci-code { font-weight: 700; font-size: 11px; }
      .lci-libre { font-size: 10px; color: #ad6800; background: #fff7e6; border: 1px solid #ffd591;
        border-radius: 6px; padding: 1px 6px; }
      .lci-inp { border: 1px solid transparent; background: transparent; border-radius: 6px;
        padding: 3px 6px; width: 100%; font-size: 12.5px; }
      .lci-inp:hover { border-color: var(--border-color,#d5dae1); }
      .lci-inp:focus { border-color: #91caff; background: var(--card-bg,#fff); outline: none; }
      .lci-name { font-weight: 600; min-width: 180px; }
      .lci-desc0 { font-size: 11px; color: var(--text-muted,#8a93a0); margin-top: 2px; cursor: pointer;
                   max-width: 420px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .lci-desc0:hover { color: #0958d9; }
      .lci-tr { font-size: 11px; color: #135200; background: #f6ffed; border-radius: 6px; cursor: pointer;
                padding: 2px 6px; margin-top: 2px; max-width: 420px; overflow: hidden;
                text-overflow: ellipsis; white-space: nowrap; }
      tr.lci-ghead > td { background: #e6f4ff; font-weight: 800; font-size: 11.5px;
                          color: #0958d9; padding: 5px 10px; border-top: 2px solid #91caff;
                          position: sticky; top: 64px; z-index: 3; }
      .lci-gmeta { font-weight: 600; color: #6b7280; font-size: 10.5px; }
      .lci-num { width: 84px; text-align: right; }
      .lci-cible { background: #fffbe6; }
      .lci-frn-meta { font-size: 10.5px; margin-top: 2px; text-align: right; white-space: nowrap; }
      .lci-ecart { font-weight: 800; }
      .lci-frn-tot { color: var(--text-muted,#8a93a0); }
      .lci-src { font-size: 9.5px; color: #8a93a0; text-align: right; overflow: hidden;
                 text-overflow: ellipsis; white-space: nowrap; }
      tr.lci-selected > td { background: #fffbe6; }
      .lci-selcell input { width: 14px; height: 14px; margin: 0; cursor: pointer; }
      .lci-sel-bar { display: inline-flex; align-items: center; gap: 6px; margin-left: 8px; padding: 2px 8px;
                     border-radius: 999px; background: #fff7e6; border: 1px solid #ffd591; font-size: 11.5px; }
      .lci-dec { width: 96px; font-size: 11px; padding: 2px 4px;
                 border: 1px solid var(--border-color,#e4e8ee); }
      .lci-qty-ko { color: #ad6800; font-weight: 700; background: #fffbe6; }
      .lci-qty-note { font-size: 9.5px; color: #ad6800; text-align: right; white-space: nowrap; }
      .lci-rq { font-size: 11px; min-width: 120px; }
      tr.lci-dec-ok > td { background: #f6ffed; }
      tr.lci-dec-ko > td { background: #fff1f0; opacity: .6; }
      .lci-uom { width: 64px; }
      .lci-volligne { font-weight: 700; white-space: nowrap; }
      .lci-desc-state { cursor: pointer; font-size: 14px; white-space: nowrap; }
      /* colonne Actions toujours visible (collante à droite) */
      table.lci-tbl th:last-child, table.lci-tbl td.lci-actions {
        position: sticky; right: 0; background: var(--card-bg,#fff);
        box-shadow: -4px 0 6px -4px rgba(0,0,0,.15); }
      /* l'angle haut-droit est collant DANS LES DEUX SENS : il doit passer devant l'en-tête
         (z 5) et devant la colonne Actions des lignes (z 2), sinon il disparaît sous elles */
      table.lci-tbl th:last-child { background: var(--bg-light-gray,#f6f8fa); z-index: 8; }
      table.lci-tbl td.lci-actions { z-index: 2; }
      .lci-actions { white-space: nowrap; }
      .lci-actions .btn { padding: 2px 7px; }
      .lci-drag { cursor: grab; user-select: none; white-space: nowrap; }
      .lci-drag:active { cursor: grabbing; }
      .lci-dragnum { font-weight: 700; color: #8a93a0; font-size: 11px; }
      .lci-posinp { width: 46px; font-size: 11px; font-weight: 700; text-align: center;
                    border: 1px solid #91caff; border-radius: 6px; padding: 1px 2px;
                    background: var(--card-bg,#fff); outline: none; }
      .lci-updown { line-height: 1; margin-top: 2px; }
      .lci-updown span { cursor: pointer; font-size: 9px; color: #b6bec9; padding: 0 2px; }
      .lci-updown span:hover { color: #0958d9; }
      tr.sortable-ghost { opacity: .4; background: #e6f4ff; }
      .lci-mark { display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: .3px; color: #0b3d91; background: #e6f0ff;
        border: 1px solid #adc6ff; border-radius: 5px; padding: 1px 7px; margin-top: 3px; cursor: pointer; }
      .lci-mark-acc { margin: 0 0 0 6px; font-size: 10.5px; }
      .lci-add { font-size: 11px; color: #a8071a; background: #fff1f0; border: 1px solid #ffa39e;
                 border-radius: 6px; padding: 2px 6px; margin-top: 3px; max-width: 460px; }
      .lci-add-x { cursor: pointer; font-weight: 700; color: #a8071a; padding: 0 3px; float: right; }
      .lci-add-x:hover { color: #5c0011; }
      .lci-addimgs { margin-top: 3px; display: flex; gap: 2px; justify-content: center; flex-wrap: wrap; }
      .lci-addimg { width: 22px; height: 22px; object-fit: contain; border: 1px solid #ffa39e;
                    border-radius: 4px; background: #fff; }
      .lci-ret-ko { color: #0958d9; font-weight: 700; background: #e6f4ff; }
      .lci-vol-est { background: #fff7e6; color: #ad6800; }
      .lci-vol-est-l { font-size: 9.5px; color: #ad6800; text-align: right; }
      .lci-neg { background: #f9f0ff; }
      .lci-obs { min-width: 200px; font-size: 11px; resize: vertical; line-height: 1.35; }
      .lci-obs-auto { color: #0958d9; font-style: italic; }
      .lci-cont { font-size: 11px; font-weight: 700; color: #391085; background: #f9f0ff;
                  border: 1px solid #d3adf7; border-radius: 6px; padding: 1px 6px; white-space: nowrap; }
      .lci-filtres { display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
                     margin-bottom: 6px; font-size: 12px;
                     position: sticky; top: 0; z-index: 7; padding: 4px 0 6px;
                     background: var(--card-bg,#fff);
                     border-bottom: 1px solid var(--border-color,#e4e8ee); }
      .lci-filtres select, .lci-filtres input { font-size: 11.5px; padding: 3px 6px; height: 26px;
        border: 1px solid var(--border-color,#e4e8ee); border-radius: 6px; background: var(--card-bg,#fff); }
      .lci-fl-count { font-size: 11px; color: var(--text-muted,#8a93a0); }
      .lci-fl-on { color: #ad6800; font-weight: 700; }
      .lci-rapp { font-size: 11.5px; border-radius: 8px; padding: 6px 10px; margin-bottom: 6px;
                  border: 1px solid #ffe58f; background: #fffbe6; color: #614700; }
      .lci-rapp b { color: #874d00; }
      .lci-rapp.ok { border-color: #b7eb8f; background: #f6ffed; color: #135200; }
      .lci-rapp.ok b { color: #135200; }
      .lci-rapp-sep { color: #d9d9d9; padding: 0 4px; }
    </style>
    ${lci_rapprochement(frm)}
    ${lci_barre_filtre(frm, rows, vis)}
    <table class="lci-tbl">
      <thead><tr>${th.join("")}</tr></thead>
      <tbody>${body}</tbody>
    </table>`);
  lci_neutraliser_submit($t);

  // ------------------------------------------------------------ filtre
  const F = lci_filtre(frm);
  $t.find("[data-fl]").on("change", function () {
    const cle = $(this).data("fl");
    if (cle === "reset") return;
    F[cle] = this.value;
    lci_render_table(frm);
  });
  $t.find('[data-fl="texte"]').on("input", function () {
    F.texte = this.value;
    frm.__lci_focus_filtre = true;
    lci_render_table(frm);
  });
  $t.find(".lci-fl-voir").on("click", (e) => {
    e.preventDefault();
    F.etat = "qty_ko";
    lci_render_table(frm);
  });
  $t.find('[data-fl="reset"]').on("click", () => {
    frm.__lci_filtre = { decision: "", etat: "", texte: "" };
    lci_render_table(frm);
  });
  if (frm.__lci_focus_filtre) {
    frm.__lci_focus_filtre = false;
    const el = $t.find('[data-fl="texte"]').get(0);
    if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
  }

  const row_of = (e) => {
    const name = $(e.currentTarget).closest("tr").data("name");
    return lci_rows(frm).find((r) => r.name === name);
  };

  // édition inline -> modèle EN TEMPS RÉEL (input), sans re-render pour garder
  // le focus. Ainsi Ctrl+S capture toujours la saisie en cours (articles libres).
  $t.find(".lci-inp").on("input change", (e) => {
    const row = row_of(e);
    if (!row) return;
    const f = $(e.currentTarget).data("f");
    const NUM = ["qty", "volume_unitaire_m3", "prix_cible", "prix_fournisseur",
                 "qty_fournisseur", "qty_cible", "prix_cible_negocie"];
    let v = $(e.currentTarget).val();
    if (NUM.includes(f)) {
      // « 12*24 », « 1500/3 », « 2x36 » : le résultat compte, l'expression ne
      // se réécrit qu'à la validation (Entrée / sortie du champ) pour ne pas
      // couper la frappe.
      const calc = lci_eval_num(v);
      v = calc === null ? flt(v) : calc;
      if (e.type === "change" && calc !== null && String(v) !== String($(e.currentTarget).val()).trim()) {
        $(e.currentTarget).val(v);
      }
    }
    if (row[f] === v) return;
    frappe.model.set_value(row.doctype, row.name, f, v);
    if (f === "volume_unitaire_m3" && row.volume_estime) {
      // corrigé à la main : ce n'est plus une estimation, il peut repartir
      // vers la fiche Article.
      frappe.model.set_value(row.doctype, row.name, "volume_estime", 0);
    }
    if (NUM.includes(f)) {
      lci_recalc(frm, false);
      const $tr = $(e.currentTarget).closest("tr");
      $tr.find(".lci-volligne").text(format_number(flt(row.volume_ligne_m3), null, 3));
      $tr.find(".lci-frn-meta").remove();
      $tr.find(".lci-frn").after(lci_frn_meta(frm, row));
    }
    if (f === "decision") {
      const $tr = $(e.currentTarget).closest("tr");
      $tr.removeClass("lci-dec-ok lci-dec-ko")
        .addClass(v === "Accepté" ? "lci-dec-ok" : v === "Abandonné" ? "lci-dec-ko" : "");
    }
  });

  // Entrée dans une cellule : on valide et on descend sur la même colonne
  // (Maj+Entrée : on remonte). Sans cela, le navigateur « soumet » le <form>
  // de la colonne Frappe, ce qui cliquait le premier bouton ⧉ de la table.
  $t.find("input.lci-inp").on("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    e.stopPropagation();
    const $inp = $(e.currentTarget), f = $inp.data("f");
    $inp.trigger("change");
    const $trs = $t.find("tr[data-name]");
    const i = $trs.index($inp.closest("tr"));
    const $next = $trs.eq(i + (e.shiftKey ? -1 : 1)).find(`.lci-inp[data-f="${f}"]`);
    if (i >= 0 && $next.length) { $next.focus(); $next.get(0).select && $next.get(0).select(); }
    else $inp.blur();
  });

  $t.find('[data-act="image"]').on("click", (e) => { const r = row_of(e); r && lci_upload_image(frm, r); });
  $t.find('[data-act="regler"]').on("click", (e) => { e.preventDefault(); e.stopPropagation(); const r = row_of(e); r && lci_regler(frm, { row: r.name }); });
  $t.find('[data-act="imgref"]').on("click", (e) => { const r = row_of(e); r && lci_upload_image(frm, r, "image_reference"); });
  $t.find('[data-act="imgref-del"]').on("click", (e) => {
    e.stopPropagation();
    const r = row_of(e);
    if (r) { frappe.model.set_value(r.doctype, r.name, "image_reference", ""); lci_render_table(frm); }
  });
  $t.find('[data-act="desc"]').on("click", (e) => { const r = row_of(e); r && lci_desc_dialog(frm, r); });
  $t.find('[data-act="marques"]').on("click", (e) => { e.stopPropagation(); lci_marques_articles(frm); });
  // Description du fournisseur (enregistrée à l'application de sa réponse) : en entier, en lecture seule.
  // Notre description face à la sienne (puces + comparaison par l'IA), son texte d'origine en dessous.
  $t.find("[data-frn-desc]").on("click", (e) => {
    const r = row_of(e);
    if (r) lci_frn_dialog(frm, r);
  });
  $t.find('[data-act="ai"]').on("click", (e) => { const r = row_of(e); r && lci_ai(frm, "ai_improve_descriptions", r.name); });
  $t.find('[data-act="tr"]').on("click", (e) => { const r = row_of(e); r && lci_ai(frm, "ai_translate", r.name); });
  $t.find('[data-act="dup"]').on("click", (e) => { const r = row_of(e); r && lci_dupliquer(frm, [r]); });
  $t.find(".lci-sel").on("change", (e) => {
    const row = row_of(e), sel = lci_selection(frm);
    if (!row) return;
    if (e.target.checked) sel.add(row.name); else sel.delete(row.name);
    $(e.target).closest("tr").toggleClass("lci-selected", e.target.checked);
    lci_sel_barre(frm);
  });
  $t.find(".lci-sel-all").on("change", (e) => {
    // sans redessiner la table (le défilement resterait en place et les cases changent sous les yeux)
    const sel = lci_selection(frm), coche = e.target.checked;
    lci_rows_visibles(frm).forEach((r) => { if (coche) sel.add(r.name); else sel.delete(r.name); });
    $t.find("tr[data-name]").each((_i, tr) => {
      const on = sel.has($(tr).data("name"));
      $(tr).toggleClass("lci-selected", on).find(".lci-sel").prop("checked", on);
    });
    lci_sel_barre(frm);
  });
  lci_sel_barre(frm);
  $t.find('[data-act="del"]').on("click", (e) => {
    const row = row_of(e);
    if (!row) return;
    frm.doc.articles = lci_rows(frm).filter((r) => r.name !== row.name);
    lci_reindex(frm);
    frm.dirty();
    lci_recalc(frm);
    frm.refresh_field("articles");
  });
  $t.find('[data-act="fam"]').on("click", (e) => { const r = row_of(e); r && lci_family_dialog(frm, r); });
  $t.find("[data-addx]").on("click", (e) => {
    e.stopPropagation();
    const row = row_of(e);
    if (!row) return;
    const list = lci_adds(row);
    const removed = list.splice(cint($(e.currentTarget).data("addx")), 1);
    lci_set_adds(frm, row, list);
    if (removed.length) frappe.show_alert({ message: __("Additionnel {0} retiré.", [removed[0].item_code]), indicator: "orange" });
  });
  $t.find('[data-act="up"]').on("click", (e) => { e.stopPropagation(); const r = row_of(e); r && lci_move(frm, r, -1); });
  $t.find('[data-act="down"]').on("click", (e) => { e.stopPropagation(); const r = row_of(e); r && lci_move(frm, r, +1); });

  // double-clic sur le n° de ligne → saisie directe de la position cible
  $t.find(".lci-drag").on("dblclick", (e) => {
    e.preventDefault();
    e.stopPropagation();
    const row = row_of(e);
    if (!row) return;
    const $cell = $(e.currentTarget);
    if ($cell.find(".lci-posinp").length) return; // déjà en édition
    const total = lci_rows(frm).length;
    const cur = lci_rows(frm).findIndex((r) => r.name === row.name) + 1;
    const $num = $cell.find(".lci-dragnum");
    const $inp = $(`<input type="number" class="lci-posinp" min="1" max="${total}"
                    value="${cur}" title="${__("Ligne cible (1–{0})", [total])}">`);
    $num.hide();
    $inp.insertAfter($num).focus().select();
    let closed = false;
    const done = (apply) => {
      if (closed) return;
      closed = true;
      const v = cint($inp.val());
      $inp.remove();
      $num.show();
      if (apply && v >= 1 && v !== cur) lci_move_to(frm, row, v - 1);
    };
    $inp.on("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); done(true); }
      else if (ev.key === "Escape") done(false);
      ev.stopPropagation();
    });
    $inp.on("blur", () => done(true));
    $inp.on("mousedown dblclick", (ev) => ev.stopPropagation());
  });

  if (!filtre_on) lci_bind_sortable(frm, $t);   // voir lci_rows_visibles
  lci_doublons_etat(frm);   // couleur du bouton + bandeau suivent chaque rendu (ajout, retrait, fusion)
}

// ------------------------------------------------------------ réorganisation

function lci_move(frm, row, delta) {
  const arr = frm.doc.articles;
  const pos = arr.findIndex((r) => r.name === row.name);
  const target = pos + delta;
  if (pos < 0 || target < 0 || target >= arr.length) return;
  arr.splice(target, 0, arr.splice(pos, 1)[0]);
  lci_reindex(frm);
  frm.dirty();
  lci_render_table(frm);
}

// déplace la ligne à une position absolue (index 0-based), bornée aux limites
function lci_move_to(frm, row, target) {
  const arr = frm.doc.articles;
  const pos = arr.findIndex((r) => r.name === row.name);
  if (pos < 0) return;
  target = Math.max(0, Math.min(arr.length - 1, cint(target)));
  if (target === pos) return;
  arr.splice(target, 0, arr.splice(pos, 1)[0]);
  lci_reindex(frm);
  frm.dirty();
  lci_render_table(frm);
  frappe.show_alert({ message: __("Ligne déplacée en position {0}.", [target + 1]), indicator: "green" });
}

function lci_bind_sortable(frm, $t) {
  const tbody = $t.find("table.lci-tbl tbody").get(0);
  if (!tbody || typeof Sortable === "undefined") return;
  new Sortable(tbody, {
    handle: ".lci-drag",
    draggable: "tr[data-name]",
    filter: ".lci-ghead",
    animation: 150,
    onStart: () => $t.find("tr.lci-ghead").hide(),
    onEnd: () => {
      const order = $t.find("tbody tr[data-name]").map((_, el) => $(el).data("name")).get();
      frm.doc.articles.sort((a, b) => order.indexOf(a.name) - order.indexOf(b.name));
      lci_reindex(frm);
      frm.dirty();
      lci_render_table(frm); // re-render → en-têtes de groupe recalculés
    },
  });
}

// --------------------------------------------- variantes / apparentés (LCI)

function lci_replace_item(frm, row, it, keep_texts) {
  const sets = {
    item_code: it.item_code,
    item_group: it.item_group || "",
    uom: it.uom || row.uom || "Pièce",
    volume_unitaire_m3: flt(it.volume_unitaire_m3),
    image: it.image || "",
    item_name_traduit: "",       // traduction invalidée par le changement d'article
    description_traduite: "",
  };
  if (!keep_texts) {
    sets.item_name = it.item_name || it.item_code;
    sets.description = it.description || "";
  }
  Object.entries(sets).forEach(([f, v]) => frappe.model.set_value(row.doctype, row.name, f, v));
  frm.dirty();
  lci_recalc(frm);
}

function lci_insert_after(frm, after_row, values) {
  const row = frm.add_child("articles", values);
  const arr = frm.doc.articles;
  arr.pop(); // add_child a mis la ligne en fin — on la repositionne
  const pos = after_row ? arr.findIndex((r) => r.name === after_row.name) : arr.length - 1;
  arr.splice(pos + 1, 0, row);
  lci_reindex(frm);
  frm.dirty();
  lci_recalc(frm);
  return row;
}

async function lci_item_details(codes) {
  if (!codes.length) return {};
  const res = await frappe.call({
    method: "frappe.client.get_list",
    args: { doctype: "Item", filters: { name: ["in", codes] },
            fields: ["name", "item_name", "item_group", "image", "stock_uom",
                     "custom_volume_m3", "description", "brand"],
            limit_page_length: 0 },
  });
  const out = {};
  (res.message || []).forEach((i) => (out[i.name] = i));
  return out;
}

async function lci_family_dialog(frm, row) {
  let data;
  try {
    const r = await frappe.call({
      method: "customization_app.liste_commande_import.get_related_items",
      args: { item_code: row.item_code },
      freeze: true, freeze_message: __("Recherche des articles apparentés…"),
    });
    data = r.message || {};
  } catch (err) { console.error(err); return; }

  const esc = frappe.utils.escape_html;
  const by_code = {};
  [...(data.variants || []), ...(data.siblings || [])].forEach((it) => (by_code[it.item_code] = it));

  const item_rows = (items) => items.map((it) => `
    <tr>
      <td class="lci-c">${it.image ? `<div class="lci-imgbox" style="width:36px;height:36px;"><img src="${esc(it.image)}"></div>` : ""}</td>
      <td><a href="/app/item/${encodeURIComponent(it.item_code)}" target="_blank" class="lci-code">${esc(it.item_code)}</a>
          ${it.is_template ? `<span class="lci-libre">${__("modèle")}</span>` : ""}
          <div class="lci-fam-name">${esc(it.attributes || it.item_name || "")}${it.brand ? ` · <b>${esc(it.brand)}</b>` : ""}</div></td>
      <td class="lci-c">${format_number(flt(it.stock), null, 0)}</td>
      <td class="lci-c">${it.volume_unitaire_m3 ? format_number(it.volume_unitaire_m3, null, 4) : "—"}</td>
      <td class="lci-c" style="white-space:nowrap;">
        <button class="btn btn-xs btn-primary" data-rep="${esc(it.item_code)}">${__("Remplacer")}</button>
        <button class="btn btn-xs btn-default" data-add="${esc(it.item_code)}">${__("+ Ajouter")}</button>
      </td>
    </tr>`).join("");

  const section = (title, items) => !items.length ? "" : `
    <div class="lci-fam-sec">
      <div class="lci-fam-title">${title} <span class="lci-gmeta">· ${items.length}</span></div>
      <div class="lci-fam-scroll"><table class="lci-tbl">
        <thead><tr><th style="width:44px;"></th><th>${__("Article")}</th>
        <th style="width:70px;">${__("Stock")}</th><th style="width:80px;">${__("Vol. m³")}</th>
        <th style="width:150px;"></th></tr></thead>
        <tbody>${item_rows(items)}</tbody></table></div>
    </div>`;

  const present = () => new Set(lci_rows(frm).filter((r) => r.item_code).map((r) => r.item_code));
  const bundle_rows = (data.bundles || []).map((b, i) => {
    const p = present();
    const comps = b.components.map((c) => {
      const ok = p.has(c.item_code);
      return `<span class="lci-bcomp ${ok ? "lci-bok" : "lci-bmiss"}" title="${esc(c.item_name)}">
        ${ok ? "✅" : "⚠️"} ${esc(c.item_code)} ×${c.qty}</span>`;
    }).join(" ");
    return `
    <div class="lci-bundle">
      <div><a href="/app/item/${encodeURIComponent(b.item_code)}" target="_blank" class="lci-code">${esc(b.item_code)}</a>
        <span class="lci-fam-name">${esc(b.attributes || b.item_name || "")}</span></div>
      <div class="lci-bcomps">${comps}</div>
      <div class="lci-bact">
        <input type="number" class="lci-inp lci-num" style="width:64px;border-color:var(--border-color,#d5dae1);" data-bqty="${i}" value="1" min="1" step="1">
        <button class="btn btn-xs btn-default" data-bundle-add="${i}">${__("➕ Ajouter les composants manquants")}</button>
      </div>
    </div>`;
  }).join("");

  const compo = data.composition || null;
  const compo_rows = !compo ? "" : compo.map((c, i) => `
    <tr>
      <td class="lci-c">${c.image ? `<div class="lci-imgbox" style="width:36px;height:36px;"><img src="${esc(c.image)}"></div>` : ""}</td>
      <td><a href="/app/item/${encodeURIComponent(c.item_code)}" target="_blank" class="lci-code">${esc(c.item_code)}</a>
          <div class="lci-fam-name">${esc(c.attributes || c.item_name || "")}${c.brand ? ` · <b>${esc(c.brand)}</b>` : ""}</div></td>
      <td class="lci-c">${format_number(c.qty_per_pack, null, 0)}</td>
      <td class="lci-c">${format_number(flt(c.stock), null, 0)}</td>
      <td class="lci-c" style="white-space:nowrap;">
        <input type="number" class="lci-inp lci-num" style="width:56px;border-color:var(--border-color,#d5dae1);"
               data-cqty="${i}" value="1" min="0" step="any" title="${__("Quantité additionnelle PAR PACK")}">
        <span class="lci-gmeta">/pack</span>
        <button class="btn btn-xs btn-warning" data-compo-add="${i}">${__("➕ Additionnel")}</button>
      </td>
    </tr>`).join("");

  const d = new frappe.ui.Dialog({
    title: __("🧬 {0} — articles apparentés", [row.item_code]),
    size: "extra-large",
    fields: [
      { fieldname: "keep_texts", fieldtype: "Check", default: 0,
        label: __("Conserver la désignation et la description actuelles lors d'un remplacement") },
      { fieldname: "html", fieldtype: "HTML" },
      { fieldname: "s_add", fieldtype: "Section Break",
        label: __("➕ Ajouter un autre article du catalogue (même hors pack)") },
      { fieldname: "add_item", fieldtype: "Link", options: "Item", label: __("Article"),
        get_query: () => ({ filters: { disabled: 0 } }) },
      { fieldname: "c_add1", fieldtype: "Column Break" },
      { fieldname: "add_qty", fieldtype: "Float", default: 1,
        label: __("Quantité (par pack si ADDITIONNEL, sinon totale)") },
      { fieldname: "c_add2", fieldtype: "Column Break" },
      { fieldname: "add_mark", fieldtype: "Check", default: compo ? 1 : 0,
        label: __("ADDITIONNEL : intégré à la ligne du pack (total = qté × packs)") },
      { fieldname: "c_add3", fieldtype: "Column Break" },
      { fieldname: "add_btn", fieldtype: "Button", label: __("➕ Ajouter"),
        click: async () => {
          const code = d.get_value("add_item");
          if (!code) {
            frappe.show_alert({ message: __("Choisissez d'abord un article."), indicator: "orange" });
            return;
          }
          const q = flt(d.get_value("add_qty")) || 1;
          const mark = d.get_value("add_mark");
          const det = await lci_item_details([code]);
          const it = det[code] || {};
          if (mark) {
            lci_add_additionnel(frm, row, {
              item_code: code, item_name: it.item_name || code,
              brand: it.brand || "",
              uom: it.stock_uom || "Pièce", image: it.image || "",
              volume_unitaire_m3: flt(it.custom_volume_m3),
            }, q);
            d.hide();
            frappe.show_alert({
              message: __("ADDITIONNEL : +{0}/pack × {1} = {2} intégré à la ligne du pack.",
                [q, code, format_number(q * flt(row.qty), null, 0)]),
              indicator: "green",
            });
            return;
          }
          lci_insert_after(frm, row, {
            item_code: code, item_name: it.item_name || code,
            item_group: it.item_group || "", qty: q, uom: it.stock_uom || "Pièce",
            description: it.description || "", image: it.image || "",
            volume_unitaire_m3: flt(it.custom_volume_m3),
          });
          d.hide();
          frappe.show_alert({ message: __("{0} × {1} ajouté sous la ligne.", [q, code]), indicator: "green" });
        } },
    ],
  });
  d.fields_dict.html.$wrapper.html(`
    <style>
      .lci-fam-sec { margin-bottom: 14px; }
      .lci-fam-title { font-weight: 800; font-size: 12px; color: #0958d9; margin-bottom: 4px; }
      .lci-fam-scroll { max-height: 260px; overflow-y: auto; border: 1px solid var(--border-color,#e4e8ee); border-radius: 8px; }
      .lci-fam-name { font-size: 11px; color: var(--text-muted,#8a93a0); }
      .lci-bundle { border: 1px solid var(--border-color,#e4e8ee); border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; }
      .lci-bcomps { margin: 6px 0; line-height: 2; }
      .lci-bcomp { font-size: 11px; border-radius: 6px; padding: 2px 6px; margin-right: 4px; white-space: nowrap; }
      .lci-bok { background: #f6ffed; border: 1px solid #b7eb8f; }
      .lci-bmiss { background: #fff7e6; border: 1px solid #ffd591; }
      .lci-bact { display: flex; gap: 6px; align-items: center; }
      .lci-bundles-scroll { max-height: 340px; overflow-y: auto; }
    </style>
    ${compo ? `
      <div class="lci-fam-sec">
        <div class="lci-fam-title">📦 ${__("Composition de ce pack")} <span class="lci-gmeta">· ${compo.length} ${__("composant(s)")} · ${__("qté préremplie = {0} pack(s)", [flt(row.qty) || 1])}</span></div>
        <div class="lci-fam-scroll"><table class="lci-tbl">
          <thead><tr><th style="width:44px;"></th><th>${__("Composant")}</th>
          <th style="width:70px;">${__("Qté / pack")}</th><th style="width:70px;">${__("Stock")}</th>
          <th style="width:190px;">${__("Ajouter en plus du pack")}</th></tr></thead>
          <tbody>${compo_rows}</tbody></table></div>
        <div class="lci-gmeta">${__("La ligne ajoutée est marquée « ADDITIONNEL » dans sa désignation et sa description (repris tel quel dans la cotation et la traduction).")}</div>
      </div>` : ""}
    ${section(__("Variantes du même modèle"), data.variants || [])}
    ${section(__("Frères par code ({0}-…)", [esc((row.item_code || "").split("-").slice(0, -1).join("-"))]), data.siblings || [])}
    ${(data.bundles || []).length ? `
      <div class="lci-fam-sec">
        <div class="lci-fam-title">${__("Utilisé dans (produits finis)")} <span class="lci-gmeta">· ${data.bundles.length}</span></div>
        <div class="lci-bundles-scroll">${bundle_rows}</div>
        <div class="lci-gmeta">${__("Les composants déjà présents dans la liste ne sont pas modifiés.")}</div>
      </div>` : ""}
    ${!(data.variants || []).length && !(data.siblings || []).length && !(data.bundles || []).length && !compo
      ? `<div class="text-muted">${__("Aucun article apparenté trouvé.")}</div>` : ""}
  `);

  const $w = d.fields_dict.html.$wrapper;
  $w.find("[data-rep]").on("click", (e) => {
    const it = by_code[$(e.currentTarget).data("rep")];
    if (!it) return;
    lci_replace_item(frm, row, it, d.get_value("keep_texts"));
    d.hide();
    frappe.show_alert({ message: __("Ligne remplacée par {0} (quantité conservée).", [it.item_code]), indicator: "green" });
  });
  $w.find("[data-add]").on("click", (e) => {
    const it = by_code[$(e.currentTarget).data("add")];
    if (!it) return;
    lci_insert_after(frm, row, {
      item_code: it.item_code, item_name: it.item_name || it.item_code,
      item_group: it.item_group || "", qty: 1, uom: it.uom || "Pièce",
      description: it.description || "", image: it.image || "",
      volume_unitaire_m3: flt(it.volume_unitaire_m3),
    });
    d.hide();
    frappe.show_alert({ message: __("{0} ajouté sous la ligne.", [it.item_code]), indicator: "green" });
  });
  $w.find("[data-compo-add]").on("click", (e) => {
    const i = cint($(e.currentTarget).data("compo-add"));
    const c = (compo || [])[i];
    if (!c) return;
    const q = flt($w.find(`[data-cqty="${i}"]`).val());
    if (!q) { frappe.show_alert({ message: __("Quantité vide."), indicator: "orange" }); return; }
    lci_add_additionnel(frm, row, c, q);
    d.hide();
    frappe.show_alert({
      message: __("ADDITIONNEL : +{0}/pack × {1} = {2} {3} intégré à la ligne du pack.",
        [q, c.item_code, format_number(q * flt(row.qty), null, 0), c.uom || ""]),
      indicator: "green",
    });
  });
  $w.find("[data-bundle-add]").on("click", async (e) => {
    const i = cint($(e.currentTarget).data("bundle-add"));
    const b = (data.bundles || [])[i];
    if (!b) return;
    const n = flt($w.find(`[data-bqty="${i}"]`).val()) || 1;
    const p = present();
    const missing = b.components.filter((c) => !p.has(c.item_code));
    if (!missing.length) {
      frappe.show_alert({ message: __("Tous les composants sont déjà dans la liste."), indicator: "blue" });
      return;
    }
    const det = await lci_item_details(missing.map((c) => c.item_code));
    let after = row;
    missing.forEach((c) => {
      const it = det[c.item_code] || {};
      after = lci_insert_after(frm, after, {
        item_code: c.item_code, item_name: it.item_name || c.item_name,
        item_group: it.item_group || "", qty: flt(c.qty) * n,
        uom: it.stock_uom || "Pièce", description: it.description || "",
        image: it.image || "", volume_unitaire_m3: flt(it.custom_volume_m3),
      });
    });
    d.hide();
    frappe.show_alert({ message: __("{0} composant(s) de {1} ajouté(s) ×{2}.", [missing.length, b.item_code, n]), indicator: "green" });
  });
  d.show();
}

// ------------------------------------------------- estimation produits finis

function lci_estimation_dialog(frm) {
  if (frm.is_dirty() || frm.is_new()) {
    frappe.msgprint(__("Enregistrez d'abord le document (Ctrl+S) — l'estimation lit les quantités sauvegardées."));
    return;
  }
  const esc = frappe.utils.escape_html;
  const state = { manual: [], data: null };

  const d = new frappe.ui.Dialog({
    title: __("🏭 Produits finis assemblables"),
    size: "extra-large",
    fields: [
      { fieldname: "include_stock", fieldtype: "Check", default: 1,
        label: __("Inclure le stock actuel"), onchange: () => load() },
      { fieldname: "c1", fieldtype: "Column Break" },
      { fieldname: "hide_zero", fieldtype: "Check", default: 1,
        label: __("Masquer les non assemblables (0)"), onchange: () => render() },
      { fieldname: "c2", fieldtype: "Column Break" },
      { fieldname: "add_bundle", fieldtype: "Link", options: "Item",
        label: __("Ajouter un produit fini précis"),
        get_query: () => ({ filters: { disabled: 0 } }),
        onchange: function () {
          const v = this.get_value();
          if (v && !state.manual.includes(v)) {
            state.manual.push(v);
            this.set_value("");
            load();
          }
        } },
      { fieldname: "s1", fieldtype: "Section Break" },
      { fieldname: "html", fieldtype: "HTML" },
    ],
  });

  const $w = () => d.fields_dict.html.$wrapper;

  async function load() {
    $w().html(`<div class="text-muted">${__("Calcul…")}</div>`);
    try {
      const r = await frappe.call({
        method: "customization_app.liste_commande_import.estimate_finished_products",
        args: { docname: frm.doc.name,
                include_stock: d.get_value("include_stock") ? 1 : 0,
                bundle_codes: JSON.stringify(state.manual) },
      });
      state.data = r.message || { bundles: [] };
      render();
    } catch (err) {
      console.error(err);
      $w().html(`<div class="text-danger">${__("Erreur de calcul.")}</div>`);
    }
  }

  function render() {
    const data = state.data;
    if (!data) return;
    const hide_zero = d.get_value("hide_zero");
    const bundles = (data.bundles || []).filter((b) => !hide_zero || b.buildable > 0 || b.manual);
    const with_stock = !!data.include_stock;

    const rows = bundles.map((b, i) => {
      const lim = new Set(b.limiting || []);
      const detail = b.components.map((c) => `
        <tr class="${lim.has(c.item_code) ? "lci-est-lim" : ""}">
          <td>${esc(c.item_code)} <span class="lci-fam-name">${esc(c.item_name || "")}</span></td>
          <td class="lci-c">${format_number(c.per_unit, null, 0)}</td>
          <td class="lci-c">${format_number(c.ordered, null, 0)}</td>
          ${with_stock ? `<td class="lci-c">${format_number(c.stock, null, 0)}</td>` : ""}
          <td class="lci-c"><b>${format_number(c.available, null, 0)}</b></td>
          <td class="lci-c">${c.buildable === null ? "—" : format_number(c.buildable, null, 0)}</td>
          <td class="lci-c">${flt(c.leftover) > 0 ? `<b style="color:#135200;">+${format_number(c.leftover, null, 0)}</b>` : "—"}</td>
        </tr>`).join("");
      return `
      <tr class="lci-est-row" data-est="${i}">
        <td class="lci-c" style="width:24px;">▸</td>
        <td><a href="/app/item/${encodeURIComponent(b.item_code)}" target="_blank" class="lci-code">${esc(b.item_code)}</a>
          ${b.manual ? `<span class="lci-libre">${__("manuel")}</span>` : ""}
          <div class="lci-fam-name">${esc(b.attributes || b.item_name || "")}</div></td>
        <td class="lci-c"><span class="lci-est-n ${b.buildable > 0 ? "lci-est-pos" : "lci-est-zero"}">${format_number(b.buildable, null, 0)}</span>
          ${flt(b.direct_qty) > 0 ? `<div class="lci-fam-name">${__("dont {0} pack(s) complet(s) commandé(s)", [format_number(b.direct_qty, null, 0)])}</div>` : ""}</td>
        <td>${(b.limiting || []).map((l) => `<span class="lci-bcomp lci-blim">${esc(l)}</span>`).join(" ")}</td>
      </tr>
      <tr class="lci-est-detail" data-detail="${i}" style="display:none;">
        <td></td>
        <td colspan="3"><table class="lci-tbl" style="margin:4px 0;">
          <thead><tr><th>${__("Composant")}</th><th class="lci-c">${__("Requis / unité")}</th>
          <th class="lci-c">${__("Commandé")}</th>${with_stock ? `<th class="lci-c">${__("Stock")}</th>` : ""}
          <th class="lci-c">${__("Disponible")}</th><th class="lci-c">${__("→ Assemblables")}</th>
          <th class="lci-c">${__("Reste (rechange)")}</th></tr></thead>
          <tbody>${detail}</tbody></table></td>
      </tr>`;
    }).join("");

    $w().html(`
      <style>
        .lci-est-row { cursor: pointer; }
        .lci-est-row:hover td { background: var(--bg-light-gray,#f6f8fa); }
        .lci-est-n { font-weight: 800; font-size: 15px; border-radius: 8px; padding: 2px 10px; }
        .lci-est-pos { background: #f6ffed; color: #135200; border: 1px solid #b7eb8f; }
        .lci-est-zero { background: #fff1f0; color: #a8071a; border: 1px solid #ffa39e; }
        .lci-blim { background: #fff1f0; border: 1px solid #ffa39e; }
        .lci-est-lim td { background: #fff1f0; }
        .lci-est-wrap { max-height: 420px; overflow-y: auto; }
      </style>
      <div class="lci-est-wrap"><table class="lci-tbl">
        <thead><tr><th style="width:24px;"></th><th>${__("Produit fini")}</th>
        <th class="lci-c" style="width:120px;">${__("Assemblables")}</th>
        <th>${__("Composant(s) limitant(s)")}</th></tr></thead>
        <tbody>${rows || `<tr><td colspan="4" class="text-muted">${__("Aucun produit fini assemblable avec ces articles.")}</td></tr>`}</tbody>
      </table></div>
      <div class="lci-gmeta" style="margin-top:8px;">
        ${esc(data.note || "")} · ${__("Les lignes qui sont elles-mêmes des packs sont décomposées en composants dans « Commandé ».")}
        ${data.total > data.shown ? " · " + __("{0} produits candidats, {1} affichés (les mieux couverts).", [data.total, data.shown]) : ""}
        ${hide_zero ? " · " + __("{0} produit(s) à zéro masqué(s).", [(data.bundles || []).length - bundles.length]) : ""}
      </div>`);

    $w().find(".lci-est-row").on("click", (e) => {
      const i = $(e.currentTarget).data("est");
      const $det = $w().find(`[data-detail="${i}"]`);
      $det.toggle();
      $(e.currentTarget).find("td:first").text($det.is(":visible") ? "▾" : "▸");
    });
  }

  d.show();
  load();
}

// ==================================================================
// Réponse du fournisseur : import du classeur chiffré et appariement
// ==================================================================

// Valeurs qu'une ligne du fichier fournisseur propose d'écrire dans la LCI.
// Le volume au carton prime : c'est la mesure que le fournisseur maîtrise.
function lci_valeurs_source(src) {
  const v = {};
  if (!src) return v;
  if (src.prix_unitaire != null) v.prix_fournisseur = src.prix_unitaire;
  if (src.total != null) v.total_fichier = src.total;   // SON addition, pour le rapprochement
  if (src.qty != null) v.qty_fournisseur = src.qty;
  if (src.moq != null) v.moq = src.moq;
  if (src.pcs_carton != null) v.qty_par_carton = src.pcs_carton;
  if (src.volume_carton_m3 != null) v.volume_carton_m3 = src.volume_carton_m3;
  else if (src.volume_unitaire_m3 != null) v.volume_unitaire_m3 = src.volume_unitaire_m3;
  if (src.remarque) v.remarque_fournisseur = src.remarque;
  return v;
}

// Le texte complet de SA ligne, enregistré à l'application (description_fournisseur) : n° de ligne, code, désignation,
// variante, remarque — de quoi relire après coup ce qu'il a coté, sans rouvrir son fichier.
function lci_src_description(src) {
  if (!src) return "";
  return [`L${src.ligne}`, src.code, (src.designation || "").replace(/\s+/g, " ").trim(),
          src.variante ? `(${src.variante})` : "", src.remarque ? `— ${src.remarque}` : ""].filter(Boolean).join(" · ");
}

function lci_src_label(src) {
  if (!src) return "";
  return `L${src.ligne} · ${src.code || ""} ${src.designation || ""}`.trim().slice(0, 140);
}

// Libellé court pour la liste déroulante : une description de catalogue fait 300 caractères,
// le menu natif débordait de l'écran et devenait inutilisable.
function lci_src_court(src) {
  if (!src) return "";
  const base = (src.designation_base || src.designation || "").replace(/\s+/g, " ");
  const desc = base.length > 42 ? base.slice(0, 40) + "…" : base;
  return `L${src.ligne} · ${src.code || ""}${src.variante ? " — " + src.variante : ""}${desc ? " · " + desc : ""}`;
}

async function lci_reponse_import(frm) {
  if (frm.is_new()) {
    frappe.msgprint(__("Enregistrez d'abord le document."));
    return;
  }
  if (frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez vos modifications en cours (Ctrl+S) avant d'importer la réponse."));
    return;
  }
  // Un ou PLUSIEURS fichiers (Excel ou PDF de listes de prix), et le choix de l'appariement :
  // cascade (n° de ligne, code, désignation, IA texte) ou IA ligne par ligne d'après la photo et
  // les caractéristiques (demande utilisateur 25/09/2026).
  const d = new frappe.ui.Dialog({
    title: __("Importer la cotation / liste de prix du fournisseur"),
    fields: [
      { fieldtype: "HTML", fieldname: "fichiers", options: `<label class="control-label">${__("Fichiers du fournisseur")}</label>
        <input type="file" class="form-control lci-rep-files" multiple accept=".xlsx,.xlsm,.xls,.pdf,application/pdf,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet">
        <p class="text-muted small" style="margin-top:6px">${__("Excel (.xlsx, .xls) ou PDF. Un PDF est lu dans son texte, sinon chaque page est transcrite par l'IA. Plusieurs fichiers = une seule analyse, chaque ligne garde son fichier d'origine.")}</p>` },
      { fieldtype: "Check", fieldname: "ia_images", label: __("Identifier chaque ligne par IA d'après la photo et les caractéristiques"), default: 1,
        description: __("Chaque article de la liste (photo, désignation, description) est présenté à l'IA avec les entrées du fournisseur ; elle désigne celle qui est le même produit. Plus sûr sur des catalogues sans nos codes ; ≈ 1 à 2 centimes et 3 à 5 s par ligne. Décoché : appariement par numéro de ligne, code, désignation, puis IA texte.") },
      { fieldtype: "HTML", options: `<p class="text-muted small">${__("Rien n'est écrit avant votre validation dans l'aperçu.")}</p>` },
    ],
    primary_action_label: __("Analyser"),
    primary_action: async () => {
      const input = d.$wrapper.find(".lci-rep-files")[0];
      const files = Array.from((input && input.files) || []);
      if (!files.length) { frappe.msgprint(__("Choisissez au moins un fichier.")); return; }
      const mode = d.get_value("ia_images") ? "images" : "cascade";
      d.hide();
      const urls = [];
      frappe.dom.freeze(__("Envoi de {0} fichier(s)…", [files.length]));
      for (const file of files) {
        const fd = new FormData();
        fd.append("file", file, file.name);
        fd.append("is_private", "1");   // une grille de prix fournisseur reste privée
        fd.append("doctype", frm.doc.doctype);
        fd.append("docname", frm.doc.name);
        try {
          const res = await fetch("/api/method/upload_file", { method: "POST", headers: { "X-Frappe-CSRF-Token": frappe.csrf_token }, body: fd });
          const url = (await res.json()).message?.file_url;
          if (url) urls.push(url);
        } catch (e) { /* signalé ci-dessous */ }
      }
      frappe.dom.unfreeze();   // fin de l'envoi (chaque freeze a son unfreeze, sinon le voile reste)
      if (urls.length !== files.length) {
        frappe.msgprint(__("Échec de l'envoi d'un fichier."));
        return;
      }
      // l'analyse tourne en tâche de fond (des dizaines d'appels IA) : on l'interroge toutes les 2 s
      frappe.dom.freeze(__("Lecture des fichiers…"));
      try {
        const r = await frappe.call({
          method: "customization_app.lci_reponse.lancer_analyse",
          args: { docname: frm.doc.name, file_urls: urls, mode },
        });
        const res = await lci_attendre_analyse(r.message && r.message.cle);
        frappe.dom.unfreeze();
        if (res) lci_reponse_dialog(frm, res, files.map((f) => f.name).join(" ; "));
      } catch (e) {
        frappe.dom.unfreeze();
      }
    },
  });
  d.show();
}

// Suit une analyse lancée en tâche de fond ; rend son résultat, ou null après un échec (signalé).
async function lci_attendre_analyse(cle, delai_max_ms = 40 * 60 * 1000) {
  if (!cle) return null;
  const debut = Date.now();
  const message = (e) => {
    if (e.etat === "en attente") return __("En attente d'un worker…");
    if (e.etape === "preselection") return __("Présélection des candidats par l'IA dans toute la liste ({0} lignes)…", [e.total]);
    if (e.etape === "identification") return __("Identification par IA d'après les photos : {0} / {1} lignes…", [e.fait, e.total]);
    if (e.etape === "comparaison") return __("Comparaison des descriptions par l'IA : lot {0} / {1}…", [e.fait, e.total]);
    return __("Lecture des fichiers…");
  };
  while (Date.now() - debut < delai_max_ms) {
    await new Promise((ok) => setTimeout(ok, 2000));
    const r = await frappe.call({ method: "customization_app.lci_reponse.etat_analyse", args: { cle } });
    const e = r.message || {};
    if (e.etat === "termine") return e.resultat;
    if (e.etat === "echec" || e.etat === "inconnu") {
      frappe.msgprint({ title: __("Analyse impossible"), indicator: "red",
                        message: e.erreur || __("L'analyse a été perdue (worker redémarré ?). Relancez-la.") });
      return null;
    }
    $("#freeze .freeze-message p").text(message(e));
  }
  frappe.msgprint(__("L'analyse n'a pas répondu à temps."));
  return null;
}

function lci_reponse_dialog(frm, data, filename) {
  const esc = frappe.utils.escape_html;
  const dev = data.devise || "USD";
  const src_by_id = {};
  (data.sources || []).forEach((s) => (src_by_id[s.id] = s));

  // état modifiable de l'aperçu : source retenue et prix retenu par ligne
  const st = {};
  data.lignes.forEach((l) => {
    const src = l.source ? src_by_id[l.source] : null;
    st[l.row] = {
      source: l.source || "",
      prix: src && src.prix_unitaire != null ? src.prix_unitaire : null,
      apply: !!l.source,
      controle: l.controle || null,          // comparaison des descriptions (IA + valeurs chiffrées)
      controle_de: l.source || "",           // … faite pour CETTE ligne du fournisseur
    };
  });
  // Lignes du fournisseur sans correspondance : à ajouter à la liste (12/10/2026)
  const ajout = {};
  (data.orphelines || []).forEach((id) => {
    const src = src_by_id[id];
    if (src) ajout[id] = { on: false, qty: flt(src.qty) || flt(src.moq) || 1 };
  });

  let tout = false;   // afficher aussi les lignes sans correspondance

  const d = new frappe.ui.Dialog({
    title: __("Réponse du fournisseur"),
    size: "extra-large",
    fields: [{ fieldtype: "HTML", fieldname: "zone" }],
    primary_action_label: __("Appliquer à la liste"),
    primary_action: async () => {
      const lignes = data.lignes
        .filter((l) => st[l.row].apply)
        .map((l) => {
          const src = src_by_id[st[l.row].source];
          const valeurs = lci_valeurs_source(src);
          if (st[l.row].prix != null && st[l.row].prix !== "") {
            valeurs.prix_fournisseur = flt(st[l.row].prix);
            // son montant de ligne ne vaut plus rien si on corrige son prix
            if (src && src.total != null) valeurs.total_fichier = 0;
          }
          const ctrl = st[l.row].controle_de === st[l.row].source ? st[l.row].controle : null;
          return { row: l.row, valeurs, source_label: lci_src_label(src),
                   source_id: st[l.row].source || "", controle: lci_texte_controle(ctrl),
                   description_fournisseur: lci_src_description(src) };
        })
        .filter((x) => Object.keys(x.valeurs).length);
      const ajouts = orphelines_libres().filter((o) => ajout[o.id] && ajout[o.id].on).map((o) => ({
        source_id: o.id, source_label: lci_src_label(o), designation: o.designation || "", code: o.code || "",
        qty: flt(ajout[o.id].qty) || 1, valeurs: lci_valeurs_source(o), photo_b64: o.photo_b64 || "",
        description_fournisseur: lci_src_description(o),
      }));
      if (!lignes.length && !ajouts.length) {
        frappe.msgprint(__("Aucune ligne sélectionnée."));
        return;
      }
      const r = await frappe.call({
        method: "customization_app.lci_reponse.appliquer_reponse",
        args: { docname: frm.doc.name, lignes: JSON.stringify(lignes),
                plan: JSON.stringify(data.plan || null), ajouts: JSON.stringify(ajouts) },
        freeze: true,
        freeze_message: __("Écriture des prix…"),
      });
      d.hide();
      await frm.reload_doc();
      lci_render_table(frm);
      const m = r.message || {};
      frappe.msgprint({
        title: __("Réponse importée"),
        indicator: "green",
        message: __("{0} ligne(s) mise(s) à jour.", [m.maj])
          + (m.ajoutees ? `<br>${__("{0} ligne(s) du fournisseur ajoutée(s) à la liste (article libre)", [m.ajoutees])}` : "")
          + (m.montant_fichier
            ? `<br>${__("Son fichier additionne")} : <b>${format_currency(m.montant_fichier, dev)}</b>`
              + (m.nb_lignes_divergentes
                ? ` <span style="color:#ad6800;">(${__("{0} ligne(s) cotée(s) sur une autre quantité",
                    [m.nb_lignes_divergentes])})</span>` : "")
            : "")
          + `<br>${__("Montant à nos quantités")} : <b>${format_currency(m.montant_propose, dev)}</b>`
          + (m.montant_cible
            ? ` &nbsp;·&nbsp; ${__("cible")} : ${format_currency(m.montant_cible, dev)}`
              + ` &nbsp;·&nbsp; ${__("écart")} : <b style="color:${lci_ecart_couleur(m.ecart_global_pct)};">`
              + `${m.ecart_global_pct > 0 ? "+" : ""}${format_number(m.ecart_global_pct, null, 1)} %</b>`
            : "")
          + `<br>${__("Volume total")} : <b>${format_number(m.volume_total_m3, null, 3)} m³</b>`,
      });
    },
  });

  const $z = d.fields_dict.zone.$wrapper;

  function render() {
    const visibles = data.lignes.filter((l) => tout || st[l.row].source);

    // une même ligne fournisseur servie deux fois est presque toujours une erreur (l'analyse ne le fait jamais :
    // c'est un choix à la main dans une liste déroulante) — on dit aussi SUR QUELLE autre ligne.
    const usage = {}, usagers = {};
    data.lignes.forEach((l) => {
      if (st[l.row].apply && st[l.row].source) {
        usage[st[l.row].source] = (usage[st[l.row].source] || 0) + 1;
        (usagers[st[l.row].source] = usagers[st[l.row].source] || []).push(l);
      }
    });

    const body = visibles.map((l) => {
      const s = st[l.row];
      const src = s.source ? src_by_id[s.source] : null;
      const prix = s.prix != null ? s.prix : "";
      const ecart = (l.prix_cible > 0 && flt(prix) > 0)
        ? (flt(prix) - l.prix_cible) / l.prix_cible * 100 : null;
      const qty_ko = src && src.qty != null && Math.abs(flt(src.qty) - flt(l.qty)) > 0.001;
      const v = lci_valeurs_source(src);
      const extras = [
        v.moq != null ? `MOQ ${format_number(v.moq, null, 0)}` : "",
        v.qty_par_carton != null ? `${format_number(v.qty_par_carton, null, 0)}/ctn` : "",
        v.volume_carton_m3 != null ? `${format_number(v.volume_carton_m3, null, 4)} m³/ctn` : "",
        v.volume_unitaire_m3 != null ? `${format_number(v.volume_unitaire_m3, null, 4)} m³/u` : "",
      ].filter(Boolean).join(" · ");

      // les deux photos côte à côte : c'est ce qui permet de juger l'appariement d'un coup d'œil
      const photo_lci = l.image ? `<img class="lci-rep-photo" data-zoom="${esc(l.image)}" data-zoom-titre="${esc("#" + l.idx + " " + (l.item_code || "") + " " + (l.item_name || ""))}" src="${esc(l.image)}" loading="lazy">` : "";
      const photo_src = src && src.photo_b64
        ? `<img class="lci-rep-photo" data-zoom="data:image/jpeg;base64,${src.photo_b64}" data-zoom-titre="${esc(lci_src_label(src))}" src="data:image/jpeg;base64,${src.photo_b64}">` : "";
      return `<tr data-row="${esc(l.row)}" class="${s.apply ? "" : "lci-rep-off"}">
        <td class="lci-c"><input type="checkbox" data-k="apply" ${s.apply ? "checked" : ""}></td>
        <td class="lci-c">${l.idx}</td>
        <td>
          <div class="lci-rep-fiche">${photo_lci}<div>
            <div><b>${esc(l.item_code || __("libre"))}</b></div>
            <div class="lci-rep-nom">${esc(l.item_name || "")}</div>
          </div></div>
        </td>
        <td class="lci-c">${format_number(l.qty, null, 0)}</td>
        <td class="lci-c${qty_ko ? " lci-rep-qko" : ""}"
            title="${qty_ko ? __("Le fournisseur a coté une quantité différente de la vôtre") : ""}">
          ${src && src.qty != null ? format_number(src.qty, null, 0) : "—"}
        </td>
        <td>
          <div class="lci-rep-fiche">${photo_src}<div style="min-width:0;flex:1;">
          <div class="lci-pk-btn" data-pick="${esc(l.row)}" title="${esc(src ? lci_src_label(src) + " — " + __("cliquer pour changer") : __("Choisir la ligne du fournisseur"))}">
            ${src ? `<span class="lci-pk-l">L${esc(src.ligne)}</span><span class="lci-pk-txt">${esc((src.designation || src.code || "").replace(/\s+/g, " "))}</span>${
              src.prix_unitaire != null ? `<b class="lci-pk-prix">${src.prix_unitaire}</b>` : ""}`
              : `<span class="lci-pk-vide">${__("— choisir une ligne du fournisseur —")}</span>`}
            <span class="lci-pk-chev">▾</span>
          </div>
          </div></div>
          <div class="lci-rep-meta">
            ${l.methode ? `<span class="lci-rep-badge">${esc(l.methode)}${
              l.confiance && l.confiance < 1 ? ` ${Math.round(l.confiance * 100)} %` : ""}</span>` : ""}
            ${usage[s.source] > 1 ? `<span class="lci-rep-warn" title="${__("La même ligne du fournisseur est choisie pour plusieurs de vos articles")}">${__("utilisée {0}×", [usage[s.source]])} — ${__("aussi")} ${
              usagers[s.source].filter((x) => x.row !== l.row).map((x) => `#${x.idx} ${esc(x.item_code || x.item_name || "")}`).join(", ")}</span>` : ""}
          </div>
          ${s.source ? lci_badge_controle(s.controle_de === s.source ? s.controle : null, l.row) : ""}
          ${extras ? `<div class="lci-rep-extra">${esc(extras)}</div>` : ""}
        </td>
        <td class="lci-c">${l.prix_cible ? format_number(l.prix_cible, null, 4) : "—"}</td>
        <td><input type="number" step="any" class="form-control input-xs lci-rep-prix"
                   data-k="prix" value="${prix}"></td>
        <td class="lci-c" style="color:${ecart == null ? "#8a93a0" : lci_ecart_couleur(ecart)};font-weight:700;">
          ${ecart == null ? "—" : `${ecart > 0 ? "+" : ""}${format_number(ecart, null, 1)} %`}
        </td>
      </tr>`;
    }).join("");

    const orphelines = orphelines_libres();
    const sans_source = data.lignes.filter((l) => !(st[l.row].apply && st[l.row].source));
    const nb_sel = data.lignes.filter((l) => st[l.row].apply).length;
    const nb_ajouts = orphelines.filter((o) => ajout[o.id] && ajout[o.id].on).length;
    const total_sel = data.lignes.reduce((acc, l) =>
      acc + (st[l.row].apply ? flt(st[l.row].prix) * flt(l.qty) : 0), 0);
    // même prix, quantités différentes : deux totaux, et l'écart se voit.
    let nb_qty_ko = 0;
    const total_frn = data.lignes.reduce((acc, l) => {
      if (!st[l.row].apply) return acc;
      const src = src_by_id[st[l.row].source];
      const q = src && src.qty != null ? flt(src.qty) : flt(l.qty);
      if (src && src.qty != null && Math.abs(q - flt(l.qty)) > 0.001) nb_qty_ko += 1;
      return acc + flt(st[l.row].prix) * q;
    }, 0);

    $z.html(`
      <style>
        .lci-rep-info { font-size: 11.5px; color: var(--text-muted,#6b7280); margin-bottom: 8px; }
        .lci-rep-info b { color: var(--text-color,#1f272e); }
        table.lci-rep { width: 100%; border-collapse: collapse; font-size: 12px; }
        table.lci-rep th { background: var(--bg-light-gray,#f6f8fa); font-size: 10px;
          text-transform: uppercase; color: #6b7280; padding: 5px 6px; text-align: left;
          position: sticky; top: 0; z-index: 2; }
        table.lci-rep td { padding: 4px 6px; border-bottom: 1px solid var(--border-color,#eef1f5);
          vertical-align: middle; }
        .lci-rep-wrap { max-height: 54vh; overflow: auto; border: 1px solid var(--border-color,#e4e8ee);
          border-radius: 8px; }
        tr.lci-rep-off { opacity: .45; }
        .lci-rep-nom { font-size: 11px; color: var(--text-muted,#8a93a0); max-width: 300px;
          overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .lci-rep-meta { margin-top: 2px; }
        .lci-rep-fiche { display: flex; align-items: center; gap: 6px; }
        .lci-rep-photo { width: 44px; height: 44px; object-fit: contain; border: 1px solid var(--border-color,#e4e8ee);
          border-radius: 5px; background: #fff; flex: none; }
        .lci-rep-badge { font-size: 9.5px; background: #e6f4ff; color: #0958d9; border-radius: 5px;
          padding: 1px 5px; margin-right: 3px; }
        .lci-rep-warn { font-size: 9.5px; background: #fff1f0; color: #a8071a; border-radius: 5px;
          padding: 1px 5px; margin-right: 3px; }
        .lci-rep-extra { font-size: 10px; color: #135200; background: #f6ffed; border-radius: 5px;
          padding: 1px 5px; margin-top: 2px; display: inline-block; }
        .lci-rep-prix { width: 92px; text-align: right; }
        .lci-rep-qko { color: #ad6800; font-weight: 800; background: #fffbe6; }
        .lci-rep-qdiff { font-size: 11.5px; color: #ad6800; margin-top: 3px; }
        .lci-rep-orph { margin-top: 10px; font-size: 11.5px; }
        .lci-rep-orph li { color: #a8071a; }
        .lci-rep-aide { color: #8a93a0; font-size: 11px; }
        .lci-pk-btn { display: flex; align-items: center; gap: 6px; border: 1px solid var(--border-color,#d9dee5); border-radius: 7px;
          padding: 4px 8px; cursor: pointer; background: var(--control-bg,#f7f8fa); min-height: 30px; max-width: 440px; }
        .lci-pk-btn:hover { border-color: #1677ff; background: #f0f7ff; }
        .lci-pk-l { font-weight: 800; color: #1677ff; flex: none; }
        .lci-pk-txt { flex: 1; min-width: 0; overflow: hidden; font-size: 12px; line-height: 1.25;
          display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
        .lci-pk-prix { flex: none; }
        .lci-pk-vide { flex: 1; color: #8a93a0; font-style: italic; }
        .lci-pk-chev { flex: none; color: #8a93a0; }
        table.lci-rep-orph-t { width: 100%; margin-top: 6px; border-collapse: collapse; }
        table.lci-rep-orph-t td { padding: 3px 6px; border-bottom: 1px solid #fde2e2; vertical-align: middle; }
        .lci-rep-orph-d { color: #a8071a; }
        .lci-rep-orph-d .txt { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
        .lci-rep-orph-t select { min-width: 210px; }
        .lci-rep-photo-g { width: 56px !important; height: 56px !important; min-width: 56px; }
        [data-zoom] { cursor: zoom-in; }
        .lci-ctrl { display: inline-block; font-size: 10px; border-radius: 5px; padding: 1px 6px; margin-top: 3px; max-width: 100%; }
        .lci-ctrl-ok { background: #f6ffed; color: #237804; }
        .lci-ctrl-ko { background: #fff1f0; color: #a8071a; font-weight: 700; }
        .lci-ctrl-doute { background: #fff7e6; color: #ad4e00; }
        .lci-ctrl-refaire { color: #1677ff; cursor: pointer; font-size: 10px; }
        .lci-rep-foot { margin-top: 8px; font-size: 12.5px; }
      </style>
      <div class="lci-rep-info">
        📄 <b>${esc(filename || "")}</b> · ${__("feuille")} <b>${esc(data.feuille)}</b>,
        ${__("en-tête ligne")} ${data.ligne_entete} ·
        <b>${(data.sources || []).length}</b> ${__("ligne(s) de cotation lue(s)")}<br>
        ${__("Colonnes reconnues")} : ${Object.entries(data.colonnes || {})
          .map(([k, v]) => `<b>${esc(k)}</b>${v ? ` (${esc(v)})` : ""}`).join(" · ")}
      </div>
      <label style="font-size:12px;">
        <input type="checkbox" id="lci-rep-tout" ${tout ? "checked" : ""}>
        ${__("Afficher aussi les {0} ligne(s) sans correspondance",
             [data.lignes.length - data.lignes.filter((l) => l.source).length])}
      </label>
      <div class="lci-rep-wrap">
        <table class="lci-rep">
          <thead><tr>
            <th style="width:30px;"></th><th style="width:34px;">#</th>
            <th>${__("Ligne de la liste")}</th>
            <th style="width:54px;">${__("Qté")}</th>
            <th style="width:66px;">${__("Qté fourn.")}</th>
            <th style="width:34%;">${__("Ligne du fournisseur")}</th>
            <th style="width:78px;">${__("Cible")}</th>
            <th style="width:100px;">${__("Prix")} (${esc(dev)})</th>
            <th style="width:72px;">${__("Écart")}</th>
          </tr></thead>
          <tbody>${body || `<tr><td colspan="9" style="padding:14px;text-align:center;color:#8a93a0;">${
            __("Aucune correspondance trouvée — cochez « afficher toutes les lignes » pour apparier à la main.")}</td></tr>`}</tbody>
        </table>
      </div>
      <div class="lci-rep-foot">
        <b>${nb_sel}</b> ${__("ligne(s) à écrire")} ·
        ${nb_ajouts ? `<b>${nb_ajouts}</b> ${__("ligne(s) à ajouter")} · ` : ""}
        ${__("total à vos quantités")} <b>${format_currency(total_sel, dev)}</b>
        ${nb_qty_ko ? `<div class="lci-rep-qdiff">⚠️ ${
          __("{0} ligne(s) cotées sur une quantité différente de la vôtre — total aux quantités du fournisseur : {1}",
             [nb_qty_ko, format_currency(total_frn, dev)])}</div>` : ""}
      </div>
      ${orphelines.length ? `<div class="lci-rep-orph">
        ⚠️ <b>${orphelines.length}</b> ${__("ligne(s) du fournisseur ne correspondent à aucun article de la liste")}
        <span class="lci-rep-aide">— ${__("attribuez-la à un de vos articles, ou cochez « ➕ ajouter » pour la mettre dans la liste (article libre, avec ses prix et sa photo)")}</span>
        <table class="lci-rep-orph-t">${orphelines.map((o) => `<tr data-orph="${esc(o.id)}">
          <td style="width:66px;">${o.photo_b64 ? `<img class="lci-rep-photo lci-rep-photo-g" data-zoom="data:image/jpeg;base64,${o.photo_b64}" data-zoom-titre="${esc(lci_src_label(o))}" src="data:image/jpeg;base64,${o.photo_b64}">` : `<div class="lci-rep-photo lci-rep-photo-g" style="display:flex;align-items:center;justify-content:center;color:#cbd5e1">📦</div>`}</td>
          <td class="lci-rep-orph-d" title="${esc(lci_src_label(o))}"><div class="txt">L${o.ligne} — ${esc(o.code || "")} ${esc(o.designation || "")}</div>${
            o.prix_unitaire != null ? `<b>${o.prix_unitaire}</b>` : ""}${o.qty != null ? ` <span class="lci-rep-aide">(${__("qté")} ${format_number(o.qty, null, 0)})</span>` : ""}</td>
          <td style="white-space:nowrap;width:230px;"><select class="form-control input-xs" data-k="attribuer" style="max-width:230px;">
            <option value="">${__("attribuer à…")}</option>
            ${sans_source.map((l) => `<option value="${esc(l.row)}">#${l.idx} ${esc((l.item_code ? l.item_code + " · " : "") + (l.item_name || "")).slice(0, 60)}</option>`).join("")}
          </select></td>
          <td style="white-space:nowrap;"><label style="margin:0;font-size:12px;"><input type="checkbox" data-k="ajouter" ${ajout[o.id] && ajout[o.id].on ? "checked" : ""}> ➕ ${__("ajouter")}</label>
            <input type="number" min="0" step="any" class="form-control input-xs" data-k="qty_ajout" value="${ajout[o.id] ? ajout[o.id].qty : 1}"
                   title="${__("Quantité de la nouvelle ligne")}" style="width:70px;display:inline-block;margin-left:4px;${ajout[o.id] && ajout[o.id].on ? "" : "visibility:hidden;"}"></td>
        </tr>`).join("")}</table>
      </div>` : ""}
    `);

    $z.find("[data-pick]").on("click", function () { choisir_source($(this).attr("data-pick")); });
    $z.find("[data-zoom]").on("click", function (e) { e.stopPropagation(); lci_zoom_photo($(this).attr("data-zoom"), $(this).attr("data-zoom-titre")); });

    $z.find("#lci-rep-tout").on("change", function () {
      tout = this.checked;
      render();
    });
    $z.find('[data-k="apply"]').on("change", function () {
      st[$(this).closest("tr").data("row")].apply = this.checked;
      render();
    });

    $z.find('[data-k="attribuer"]').on("change", function () {
      const id = $(this).closest("tr").data("orph"), row = this.value;
      if (row) attribuer(row, id);
    });
    $z.find('[data-k="ajouter"]').on("change", function () {
      const id = $(this).closest("tr").data("orph");
      ajout[id].on = this.checked;
      render();
    });
    $z.find('[data-k="qty_ajout"]').on("change", function () {
      ajout[$(this).closest("tr").data("orph")].qty = flt(this.value) || 1;
      render();
    });
    $z.find("[data-recomparer]").on("click", function () { recomparer($(this).attr("data-recomparer")); });
    $z.find('[data-k="prix"]').on("change", function () {
      const row = $(this).closest("tr").data("row");
      st[row].prix = this.value === "" ? null : flt(this.value);
      render();
    });
  }

  // Attribue (ou retire, id vide) une ligne du fournisseur à une de vos lignes, puis compare les descriptions.
  function attribuer(row, id) {
    const src = src_by_id[id];
    st[row].source = id || "";
    st[row].prix = src && src.prix_unitaire != null ? src.prix_unitaire : null;
    st[row].apply = !!id;
    if (id && ajout[id]) ajout[id].on = false;
    render();
    if (id) recomparer(row);
  }

  // Sélecteur visuel (12/10/2026) : votre article en référence, une recherche, les suggestions les plus proches puis
  // toutes les lignes du fournisseur en cartes (photo, désignation, prix, quantité, libre ou déjà prise).
  function choisir_source(row) {
    const l = data.lignes.find((x) => x.row === row);
    if (!l) return;
    const prises = {};
    data.lignes.forEach((x) => {
      if (x.row !== row && st[x.row].apply && st[x.row].source) (prises[st[x.row].source] = prises[st[x.row].source] || []).push(x);
    });
    const orph = new Set(data.orphelines || []);
    const sources = data.sources || [];
    const scores = {};
    sources.forEach((src) => (scores[src.id] = lci_score_source(l, src)));
    const suggestions = sources.filter((src) => scores[src.id] > 0.12)
      .sort((a, b) => scores[b.id] - scores[a.id]).slice(0, 8);
    let filtre = "", libres_seul = false;
    const pk = new frappe.ui.Dialog({
      title: __("Ligne du fournisseur pour #{0} {1}", [l.idx, l.item_code || ""]),
      size: "extra-large",
      fields: [{ fieldtype: "HTML", fieldname: "z" }],
      secondary_action_label: st[row].source ? __("✕ Retirer l'attribution") : undefined,
      secondary_action: st[row].source ? () => { pk.hide(); attribuer(row, ""); } : undefined,
    });
    const $p = pk.fields_dict.z.$wrapper;
    const carte = (src) => {
      const deja = prises[src.id], actuelle = st[row].source === src.id;
      const v = lci_valeurs_source(src);
      const infos = [
        src.code ? esc(src.code) : "",
        src.prix_unitaire != null ? `<b>${esc(src.prix_unitaire)} ${esc(dev)}</b>` : `<span style="color:#a8071a">${__("sans prix")}</span>`,
        src.qty != null ? `${__("qté")} ${format_number(src.qty, null, 0)}` : "",
        v.moq != null ? `MOQ ${format_number(v.moq, null, 0)}` : "",
        v.qty_par_carton != null ? `${format_number(v.qty_par_carton, null, 0)}/ctn` : "",
      ].filter(Boolean).join(" · ");
      const etat = actuelle ? `<span class="lci-pk-chip on">${__("choix actuel")}</span>`
        : deja ? `<span class="lci-pk-chip pris" title="${esc(deja.map((x) => "#" + x.idx + " " + (x.item_code || x.item_name || "")).join(", "))}">${__("déjà prise par")} ${deja.map((x) => "#" + x.idx).join(", ")}</span>`
        : orph.has(src.id) ? `<span class="lci-pk-chip libre">${__("libre — sans correspondance")}</span>`
        : `<span class="lci-pk-chip libre">${__("libre")}</span>`;
      return `<div class="lci-pk-carte${actuelle ? " on" : ""}${deja ? " pris" : ""}" data-src="${esc(src.id)}">
        ${src.photo_b64 ? `<img src="data:image/jpeg;base64,${src.photo_b64}">` : `<div class="lci-pk-nophoto">📦</div>`}
        <div class="lci-pk-c">
          <div class="lci-pk-d"><span class="lci-pk-l">L${esc(src.ligne)}</span> ${esc((src.designation || "").replace(/\s+/g, " "))}${src.variante ? ` <i>— ${esc(src.variante)}</i>` : ""}</div>
          <div class="lci-pk-i">${infos}</div>
          ${etat}
        </div></div>`;
    };
    const correspond = (src) => {
      if (libres_seul && prises[src.id]) return false;
      if (!filtre) return true;
      const q = filtre.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim();
      if (/^l?\d+$/.test(q)) return String(src.ligne) === q.replace(/^l/, "");
      const t = `${src.code || ""} ${src.designation || ""} ${src.variante || ""}`.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
      return q.split(/\s+/).every((m) => t.includes(m));
    };
    const peindre = () => {
      const sug = suggestions.filter(correspond), toutes = sources.filter(correspond);
      const actuelle = src_by_id[st[row].source];
      $p.find(".lci-pk-list").html(
        (actuelle && !filtre ? `<div class="lci-pk-titre">${__("Choix actuel")}</div><div class="lci-pk-grille">${carte(actuelle)}</div>` : "")
        + (sug.length && !filtre ? `<div class="lci-pk-titre">⭐ ${__("Suggestions (les plus proches de votre article)")}</div><div class="lci-pk-grille">${sug.map(carte).join("")}</div>` : "")
        + `<div class="lci-pk-titre">${filtre ? __("{0} ligne(s) trouvée(s)", [toutes.length]) : __("Toutes les lignes du fournisseur ({0})", [toutes.length])}</div>`
        + `<div class="lci-pk-grille">${toutes.map(carte).join("") || `<div class="lci-rep-aide">${__("Aucune ligne ne correspond.")}</div>`}</div>`);
    };
    $p.html(`
      <style>
        .lci-pk-ref { display: flex; gap: 10px; align-items: flex-start; background: #f6f8fa; border-radius: 10px; padding: 8px 10px; margin-bottom: 8px; }
        .lci-pk-ref img, .lci-pk-ref .lci-pk-nophoto { width: 70px; height: 70px; }
        .lci-pk-ref .dim { color: #6b7280; font-size: 11.5px; }
        .lci-pk-bar { display: flex; gap: 10px; align-items: center; margin-bottom: 6px; }
        .lci-pk-bar input[type=search] { flex: 1; }
        .lci-pk-list { max-height: 58vh; overflow: auto; }
        .lci-pk-titre { font-weight: 700; font-size: 12px; color: #475569; margin: 8px 0 4px; }
        .lci-pk-grille { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 6px; }
        .lci-pk-carte { display: flex; gap: 8px; border: 1px solid #e4e8ee; border-radius: 9px; padding: 6px; cursor: pointer; background: #fff; }
        .lci-pk-carte:hover { border-color: #1677ff; box-shadow: 0 0 0 2px rgba(22,119,255,.15); }
        .lci-pk-carte.on { border-color: #1677ff; background: #f0f7ff; }
        .lci-pk-carte.pris { opacity: .75; }
        .lci-pk-carte img, .lci-pk-nophoto { width: 64px; height: 64px; object-fit: contain; border: 1px solid #eef1f5; border-radius: 6px; background: #fff; flex: none; }
        .lci-pk-carte img { transition: transform .15s; transform-origin: left center; position: relative; }
        .lci-pk-carte img:hover { transform: scale(3); z-index: 10; box-shadow: 0 6px 24px rgba(0,0,0,.25); }
        .lci-pk-nophoto { display: flex; align-items: center; justify-content: center; color: #cbd5e1; font-size: 24px; }
        .lci-pk-c { min-width: 0; flex: 1; }
        .lci-pk-d { font-size: 12px; line-height: 1.3; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
        .lci-pk-i { font-size: 11px; color: #475569; margin-top: 2px; }
        .lci-pk-chip { display: inline-block; font-size: 10px; border-radius: 5px; padding: 1px 6px; margin-top: 3px; }
        .lci-pk-chip.libre { background: #f6ffed; color: #237804; }
        .lci-pk-chip.pris { background: #fff7e6; color: #ad4e00; }
        .lci-pk-chip.on { background: #e6f4ff; color: #0958d9; font-weight: 700; }
      </style>
      <div class="lci-pk-ref">
        ${l.image ? `<img src="${esc(l.image)}" style="object-fit:contain;border:1px solid #e4e8ee;border-radius:6px;background:#fff">` : `<div class="lci-pk-nophoto">📦</div>`}
        <div style="min-width:0">
          <div><b>#${l.idx} ${esc(l.item_code || __("libre"))}</b> — ${esc(l.item_name || "")} · <b>${__("qté")} ${format_number(l.qty, null, 0)}</b></div>
          ${l.item_name_traduit ? `<div class="dim">🌐 ${esc(l.item_name_traduit)}</div>` : ""}
          ${l.description ? `<div class="dim">${esc(l.description.slice(0, 220))}${l.description.length > 220 ? "…" : ""}</div>` : ""}
        </div>
      </div>
      <div class="lci-pk-bar">
        <input type="search" class="form-control" placeholder="${__("Rechercher : mot, code, « L35 »…")}">
        <label style="margin:0;white-space:nowrap;font-size:12px"><input type="checkbox" data-libres> ${__("libres seulement")}</label>
      </div>
      <div class="lci-pk-list"></div>`);
    let t = null;
    $p.find("input[type=search]").on("input", (e) => { clearTimeout(t); t = setTimeout(() => { filtre = e.target.value; peindre(); }, 150); });
    $p.find("[data-libres]").on("change", (e) => { libres_seul = e.target.checked; peindre(); });
    $p.on("click", ".lci-pk-carte", (e) => {
      const id = $(e.currentTarget).attr("data-src");
      const deja = prises[id];
      const go = () => { pk.hide(); attribuer(row, id); };
      if (deja && st[row].source !== id) {
        frappe.confirm(__("Cette ligne du fournisseur est déjà attribuée à {0}. L'attribuer AUSSI à #{1} ?",
          [deja.map((x) => "#" + x.idx + " " + esc(x.item_code || x.item_name || "")).join(", "), l.idx]), go);
      } else go();
    });
    peindre();
    pk.show();
    setTimeout(() => $p.find("input[type=search]").trigger("focus"), 200);
  }

  // Les lignes du fournisseur qu'aucune de vos lignes n'utilise (parmi celles que l'analyse n'a pas su attribuer).
  function orphelines_libres() {
    const prises = new Set(data.lignes.filter((l) => st[l.row].apply && st[l.row].source).map((l) => st[l.row].source));
    return (data.orphelines || []).map((id) => src_by_id[id]).filter((o) => o && !prises.has(o.id));
  }

  // Après un choix à la main : la comparaison des descriptions est refaite pour CETTE paire.
  async function recomparer(row) {
    const src = src_by_id[st[row].source];
    if (!src) return;
    st[row].controle = { verdict: "en cours" };
    st[row].controle_de = st[row].source;
    render();
    try {
      const r = await frappe.call({ method: "customization_app.lci_reponse.comparer_descriptions",
        args: { docname: frm.doc.name, paires: JSON.stringify([{ row, source: Object.assign({}, src, { photo_b64: undefined }) }]) } });
      if (st[row].controle_de === src.id) st[row].controle = (r.message || {})[row] || null;
    } catch (e) {
      st[row].controle = null;
    }
    render();
  }

  render();
  d.show();
}

// Une photo en grand (lignes du fournisseur découpées dans son PDF : la vignette ne suffit pas pour juger).
function lci_zoom_photo(src, titre) {
  const esc = frappe.utils.escape_html;
  const d = new frappe.ui.Dialog({ title: titre ? titre.slice(0, 90) : __("Photo"), size: "large",
    fields: [{ fieldtype: "HTML", fieldname: "z" }] });
  d.fields_dict.z.$wrapper.html(`<div style="text-align:center"><img src="${esc(src)}"
    style="max-width:100%;max-height:70vh;object-fit:contain;background:#fff;border:1px solid #e4e8ee;border-radius:8px;image-rendering:auto"></div>
    ${titre ? `<div style="margin-top:8px;font-size:12px;color:#475569">${esc(titre)}</div>` : ""}`);
  d.show();
}

// Proximité d'une ligne du fournisseur avec un de vos articles, pour ordonner les suggestions du sélecteur : la part de VOS
// mots et valeurs (code, désignation, traduction anglaise, description) qu'elle reprend — un chiffre (1/4, 300, 75) compte
// double —, une désignation à rallonge légèrement pénalisée. Mesuré sur LCI-2026-00295 (12/10/2026) : la ligne retenue
// est 1re 114 fois sur 129, et toujours dans les 8 suggestions.
const LCI_MOTS_VIDES = new Set(["with", "and", "for", "the", "de", "du", "des", "la", "le", "les", "et", "avec", "sans",
  "pour", "en", "un", "une", "pc", "pcs", "type"]);
function lci_jetons(t) {
  return (String(t || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .match(/\d+\/\d+|\d+(?:[.,]\d+)?|[a-z]{2,}/g) || []).map((x) => x.replace(",", ".")).filter((x) => !LCI_MOTS_VIDES.has(x));
}
function lci_score_source(l, src) {
  const nous = new Set(lci_jetons([l.item_code, l.item_name, l.item_name_traduit, l.description].join(" ")));
  const eux = new Set(lci_jetons([src.code, src.designation, src.variante].join(" ")));
  if (!nous.size || !eux.size) return 0;
  let commun = 0, total = 0;
  nous.forEach((x) => { const w = /\d/.test(x) ? 2 : 1; total += w; if (eux.has(x)) commun += w; });
  return commun / total - 0.002 * eux.size;
}

// Le résultat de la comparaison des descriptions, en badge (ce qu'il cote est-il ce que nous avons demandé ?).
function lci_badge_controle(c, row) {
  const esc = frappe.utils.escape_html;
  if (!c) return `<div><span class="lci-ctrl-refaire" data-recomparer="${esc(row)}">🔎 ${__("comparer les descriptions")}</span></div>`;
  if (c.verdict === "en cours") return `<div><span class="lci-ctrl lci-ctrl-doute">🔎 ${__("comparaison…")}</span></div>`;
  const txt = lci_texte_controle(c);
  const cls = c.verdict === "conforme" ? "lci-ctrl-ok" : c.verdict === "ecart" ? "lci-ctrl-ko" : "lci-ctrl-doute";
  return `<div><span class="lci-ctrl ${cls}" title="${esc(txt + (c.note && c.verdict !== "conforme" ? " — " + c.note : ""))}">${esc(txt)}</span></div>`;
}

function lci_texte_controle(c) {
  if (!c || !c.verdict || c.verdict === "en cours") return "";
  if (c.verdict === "conforme") return "✓ " + __("description conforme") + (c.note ? ` — ${c.note}` : "");
  const ecarts = (c.ecarts || []).filter(Boolean);
  return (c.verdict === "ecart" ? "⚠️ " : "❔ " + __("à vérifier") + " : ") + (ecarts.length ? ecarts.join(" ; ") : (c.note || ""));
}

// ------------------------------------------- quantité retenue = le plus grand

// Le fournisseur cote souvent PLUS que demandé (MOQ, carton entier) : quand on
// l'accepte, il faut reporter sa quantité ligne par ligne. Ce bouton aligne la
// quantité retenue sur la plus grande des deux (la sienne, la nôtre retenue),
// sans jamais la baisser, et n'écrit que là où ça change. Enregistrer fige.
function lci_qty_retenue_max(frm) {
  let n = 0;
  lci_rows(frm).forEach((r) => {
    if (r.decision === "Abandonné") return;
    const frn = flt(r.qty_fournisseur);
    if (frn <= 0) return;
    const ret = lci_qty_ret(r);
    const cible = Math.max(frn, ret);
    if (Math.abs(cible - ret) < 0.001 && flt(r.qty_cible) > 0) return;
    if (Math.abs(cible - ret) < 0.001 && Math.abs(cible - flt(r.qty)) < 0.001) return;
    frappe.model.set_value(r.doctype, r.name, "qty_cible", cible);
    n += 1;
  });
  if (!n) {
    frappe.show_alert({ message: __("Rien à changer : les quantités retenues sont déjà au maximum."),
                        indicator: "blue" });
    return;
  }
  lci_recalc(frm);
  frappe.show_alert({
    message: __("{0} quantité(s) retenue(s) alignée(s) sur le maximum — enregistrez pour figer.", [n]),
    indicator: "green",
  });
}

// ------------------------------------------------- prix cibles suggérés

async function lci_prix_cibles(frm) {
  if (frm.is_new()) {
    frappe.msgprint(__("Enregistrez d'abord le document."));
    return;
  }
  const r = await frappe.call({
    method: "customization_app.lci_reponse.prix_cible_suggere",
    args: { docname: frm.doc.name },
    freeze: true,
    freeze_message: __("Recherche des références de prix…"),
  });
  const lignes = (r.message || {}).lignes || [];
  const dev = (r.message || {}).devise || frm.doc.devise || "USD";
  if (!lignes.length) {
    frappe.msgprint({
      title: __("Aucune référence"),
      indicator: "orange",
      message: __("Aucun prix historique en {0} pour les articles de cette liste. "
        + "Les prix cibles sont à saisir à la main dans la colonne « Prix cible ».", [dev]),
    });
    return;
  }
  const esc = frappe.utils.escape_html;
  const par_nom = {};
  lci_rows(frm).forEach((x) => (par_nom[x.name] = x));
  const choix = {};
  lignes.forEach((l) => (choix[l.row] = true));

  const d = new frappe.ui.Dialog({
    title: __("Prix cibles suggérés ({0})", [dev]),
    size: "large",
    fields: [{ fieldtype: "HTML", fieldname: "zone" }],
    primary_action_label: __("Appliquer aux lignes cochées"),
    primary_action: () => {
      let n = 0;
      lignes.forEach((l) => {
        if (!choix[l.row] || !par_nom[l.row]) return;
        frappe.model.set_value(par_nom[l.row].doctype, l.row, "prix_cible", flt(l.prix));
        n += 1;
      });
      d.hide();
      lci_recalc(frm);
      frappe.show_alert({
        message: __("{0} prix cible(s) proposé(s) — enregistrez pour figer.", [n]),
        indicator: "blue",
      });
    },
  });

  const $z = d.fields_dict.zone.$wrapper;
  $z.html(`
    <div style="font-size:11.5px;color:#6b7280;margin-bottom:8px;">
      ${__("Reprise du dernier prix connu <b>dans la même devise</b> : cotation précédente du même "
        + "fournisseur, sinon d'un autre, sinon dernier achat facturé. Rien n'est écrit tant que "
        + "vous n'avez pas enregistré.")}
    </div>
    <div style="max-height:52vh;overflow:auto;border:1px solid var(--border-color,#e4e8ee);border-radius:8px;">
    <table class="lci-rep" style="width:100%;border-collapse:collapse;font-size:12px;">
      <thead><tr>
        <th style="width:30px;"></th><th>${__("Article")}</th>
        <th style="width:100px;">${__("Cible actuelle")}</th>
        <th style="width:100px;">${__("Proposé")}</th>
        <th style="width:38%;">${__("Source")}</th>
      </tr></thead>
      <tbody>${lignes.map((l) => `
        <tr data-row="${esc(l.row)}">
          <td style="text-align:center;"><input type="checkbox" checked></td>
          <td><b>${esc(l.item_code)}</b><div style="font-size:11px;color:#8a93a0;">${
            esc((par_nom[l.row] || {}).item_name || "")}</div></td>
          <td style="text-align:right;">${
            flt((par_nom[l.row] || {}).prix_cible) ? format_number((par_nom[l.row] || {}).prix_cible, null, 4) : "—"}</td>
          <td style="text-align:right;font-weight:700;">${format_number(l.prix, null, 4)}</td>
          <td style="font-size:11px;color:#6b7280;">${esc(l.source || "")}</td>
        </tr>`).join("")}</tbody>
    </table></div>`);
  $z.find("input[type=checkbox]").on("change", function () {
    choix[$(this).closest("tr").data("row")] = this.checked;
  });
  d.show();
}

// --------------------------------------- renvoi du fichier du fournisseur

function lci_export_annote(frm) {
  if (!frm.doc.fichier_fournisseur) {
    frappe.msgprint({
      title: __("Aucun fichier du fournisseur"),
      indicator: "orange",
      message: __("Importez d'abord sa réponse (💰 Prix → Importer la réponse du fournisseur) : "
        + "c'est le fichier reçu qui sert de base au renvoi."),
    });
    return;
  }
  if (frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez d'abord : le fichier est rempli avec la version enregistrée."));
    return;
  }
  const url = "/api/method/customization_app.lci_export_fournisseur.download_reponse_annotee"
    + `?docname=${encodeURIComponent(frm.doc.name)}`;
  // un .xls (format d'avant 2007) ne se réécrit pas : il est reconstruit en
  // .xlsx, donc ses photos et sa mise en forme ne suivent pas. Autant le dire
  // avant, pas une fois le fichier envoyé au fournisseur.
  if ((frm.doc.fichier_fournisseur || "").toLowerCase().endsWith(".xls")) {
    frappe.confirm(
      __("Son fichier est au vieux format .xls : il sera renvoyé en .xlsx. "
        + "Les valeurs, l'ordre des lignes et ses colonnes sont conservés ; "
        + "ses photos et sa mise en forme, non.<br><br>Continuer ?"),
      () => window.open(url));
    return;
  }
  window.open(url);
}

// ------------------------------------------------ observations rédigées

async function lci_observations_ia(frm) {
  if (frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez d'abord : l'IA part des écarts enregistrés."));
    return;
  }
  const r = await frappe.call({
    method: "customization_app.lci_observation.ai_observations",
    args: { docname: frm.doc.name },
    freeze: true,
    freeze_message: __("Rédaction des observations…"),
  });
  const m = r.message || {};
  await frm.reload_doc();
  lci_render_table(frm);
  frappe.show_alert({
    message: m.maj ? __("{0} observation(s) rédigée(s).", [m.maj])
                   : (m.message || __("Rien à commenter.")),
    indicator: m.maj ? "green" : "blue",
  });
}

// ------------------------------------------------------- conteneurs

// « 2 × 40' HC + 1 × 20' » — la flotte en une ligne (miroir de resume_gabarits).
function lci_ct_flotte(conteneurs) {
  const ordre = [];
  const compte = {};
  (conteneurs || []).forEach((c) => {
    const t = c.type || "40' HC";
    if (!(t in compte)) ordre.push(t);
    compte[t] = (compte[t] || 0) + 1;
  });
  return ordre.map((t) => `${compte[t]} × ${t}`).join(" + ");
}

// Déplace EN BLOC des lignes (repérées par conteneur/position) vers le conteneur `dest`
// (index). On retire du plus grand index au plus petit pour ne rien décaler, et deux
// morceaux d'une même ligne se réunissent à l'arrivée. Rend le nombre de lignes déplacées.
// Pure (pas de DOM) : c'est elle que le menu par ligne ET la sélection multiple appellent.
function lci_ct_deplacer_groupe(conteneurs, items, dest) {
  const cible = conteneurs[dest];
  if (!cible) return 0;
  const vus = new Set();
  const a_bouger = (items || []).filter((it) => {
    const cle = it.ci + ":" + it.li;
    if (vus.has(cle) || it.ci === dest) return false;
    vus.add(cle);
    return conteneurs[it.ci] && conteneurs[it.ci].lignes[it.li];
  }).sort((a, b) => (b.ci - a.ci) || (b.li - a.li));
  const parts = a_bouger.map((it) => conteneurs[it.ci].lignes.splice(it.li, 1)[0]).reverse();
  parts.forEach((part) => {
    const meme = cible.lignes.find((l) => l.row === part.row);
    if (meme) meme.qty = flt(meme.qty) + flt(part.qty);
    else cible.lignes.push(part);
  });
  return parts.length;
}

// Déplace UNE part (src = {ci, li}) devant ou derrière la ligne dst = {ci, li}
// (`apres` = derrière) ; dst.li null = à la fin du conteneur dst.ci. Dans le même
// conteneur, c'est l'ordre de chargement qui change ; vers un autre conteneur,
// la part y entre à cette position, ou fusionne avec un morceau déjà présent de
// la même ligne. Pure (pas de DOM). Rend true si quelque chose a bougé.
function lci_ct_reordonner(conteneurs, src, dst, apres) {
  const de = conteneurs[src.ci];
  const vers = conteneurs[dst.ci];
  if (!de || !vers || !de.lignes[src.li]) return false;
  if (src.ci === dst.ci && src.li === dst.li) return false;
  const [part] = de.lignes.splice(src.li, 1);
  if (src.ci !== dst.ci) {
    const meme = vers.lignes.find((l) => l.row === part.row);
    if (meme) { meme.qty = flt(meme.qty) + flt(part.qty); return true; }
  }
  let idx = dst.li == null ? vers.lignes.length : dst.li + (apres ? 1 : 0);
  if (src.ci === dst.ci && src.li < idx) idx -= 1;
  vers.lignes.splice(Math.min(idx, vers.lignes.length), 0, part);
  return true;
}

async function lci_conteneurs_dialog(frm) {
  if (frm.is_new()) {
    frappe.msgprint(__("Enregistrez d'abord le document."));
    return;
  }
  if (frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez d'abord : la répartition se calcule sur les volumes enregistrés."));
    return;
  }
  const esc = frappe.utils.escape_html;
  const dev = frm.doc.devise || "USD";
  // `type` est le gabarit PAR DÉFAUT (nouveaux conteneurs) ; `types` porte
  // celui de chaque conteneur, ce qui permet de mélanger 20' et 40' HC.
  const etat = { type: "40' HC", taux: 0.9, types: [], dates: [], plan: null, unites: {},
                 coches: new Set() };   // "ci:row" des lignes cochées pour un déplacement groupé
  let dernier_ajout = null;   // conteneur à mettre en évidence après un ajout
  let dernier_coche = null;   // position DOM du dernier clic : Maj+clic coche toute la plage
  let glisse = null;          // {ci, li} de la part en cours de glisser-déposer
  // miroir de TYPES / TAUX dans lci_conteneurs.py (cubage géométrique en m³) — un
  // gabarit inconnu du serveur retombe sur le 40' HC, ici aussi.
  const LCI_TYPES = { "20'": 33, "40'": 67, "40' HC": 76, "45' HC": 86 };
  const LCI_GABARITS = Object.keys(LCI_TYPES);
  const lci_ct_capacite = (type, taux) =>
    Math.round((LCI_TYPES[type] || LCI_TYPES["40' HC"]) * (flt(taux) || 0.9) * 1000) / 1000;
  const lci_cap = (c) => flt(c && c.capacite) || flt((etat.plan || {}).capacite);
  // photo + nom par ligne, lus sur le document : un déplacement ou une scission
  // ne transporte que la référence de ligne, la fiche se retrouve ici.
  const fiches = {};
  lci_rows(frm).forEach((r) => (fiches[r.name] = r));
  const lci_ct_fiche = (l) => {
    const r = fiches[l.row] || {};
    const code = r.item_code || l.libelle || "";
    const nom = r.item_name_traduit || r.item_name || "";
    return `<div class="lci-ct-fiche">
      <div class="lci-ct-img">${r.image ? `<img src="${esc(r.image)}" loading="lazy">` : "📦"}</div>
      <div style="min-width:0;"><b>${esc(code)}</b>${
        nom && nom !== code ? `<div class="lci-ct-nom">${esc(nom)}</div>` : ""}</div>
    </div>`;
  };

  const d = new frappe.ui.Dialog({
    title: __("Répartition en conteneurs"),
    size: "extra-large",
    fields: [{ fieldtype: "HTML", fieldname: "zone" }],
    // « Enregistrer » écrit le plan et laisse le dialogue ouvert : on peut sauver
    // en cours de route sans perdre la main. « Enregistrer et fermer » fait de même
    // puis referme. Dans les deux cas, rouvrir le dialogue repart du plan écrit.
    primary_action_label: __("Enregistrer et fermer"),
    primary_action: () => enregistrer(true),
    secondary_action_label: __("💾 Enregistrer"),
    secondary_action: () => enregistrer(false),
  });
  const $z = d.fields_dict.zone.$wrapper;
  // Packing list du fournisseur (09/12/2026, lci_packing_list.py) : le plan en cours est d'abord enregistré, puis la
  // packing list lue par l'IA l'ajuste ; le dialogue se recharge ensuite sur le plan écrit.
  d.add_custom_action("📦 " + __("Packing list"), async () => {
    if (etat.plan) await enregistrer(false);
    lci_packing_list(frm, async () => {
      await frm.reload_doc();
      lci_render_table(frm);
      lci_render_conteneurs(frm);
      await charger();
    });
  });

  async function enregistrer(fermer) {
    if (!etat.plan) return;
    // conteneurs vidés à la main : on les retire et on renumérote, sinon la
    // liste porterait un « C3 » qui ne contient rien.
    const pleins = etat.plan.conteneurs.filter((c) => (c.lignes || []).length);
    pleins.forEach((c, i) => (c.no = i + 1));
    etat.plan.conteneurs = pleins;
    etat.types = pleins.map((c) => c.type || etat.type);
    etat.dates = pleins.map((c) => c.date || "");
    const r = await frappe.call({
      method: "customization_app.lci_conteneurs.appliquer_plan",
      args: { docname: frm.doc.name, plan: JSON.stringify(etat.plan) },
      freeze: true,
      freeze_message: __("Écriture du plan de chargement…"),
    });
    if (fermer) d.hide();
    await frm.reload_doc();
    lci_render_table(frm);
    lci_render_conteneurs(frm);
    if (!fermer) render();
    const m = r.message || {};
    frappe.show_alert({
      message: __("{0} conteneur(s) enregistré(s) — {1}.",
                  [m.nb_conteneurs, m.gabarits || ""]),
      indicator: "green",
    });
  }

  function recalculer_totaux() {
    etat.plan.conteneurs.forEach((c) => {
      c.volume = 0;
      c.montant = 0;
      (c.lignes || []).forEach((l) => {
        const u = etat.unites[l.row] || { vu: 0, pu: 0 };
        l.volume = flt(l.qty) * u.vu;
        l.montant = flt(l.qty) * u.pu;
        c.volume += l.volume;
        c.montant += l.montant;
      });
    });
  }

  // ---- plan de paiement par conteneur (14/10/2026) : « basé sur le montant de chaque conteneur ».
  // Le % fait foi (montant = % du conteneur, recalculé quand des lignes bougent) ; un montant tapé l'emporte.
  const LIB_PAIE = frm.doc.langue_cible === "Français"
    ? ["Acompte", "Solde avant chargement"] : ["Deposit", "Balance before loading"];
  function paiements_maj(c) {
    // même règle que lci_paiement.calculer : le paiement qui complète 100 % prend le reste (pas de centime en trop),
    // puis le paiement « = reste » prend le conteneur moins tous les autres
    let pct = 0, deja = 0, fixes = 0;
    (c.paiements || []).forEach((p) => {
      if (p.solde) return;
      if (flt(p.pourcentage) > 0) {
        pct += flt(p.pourcentage);
        p.montant = Math.abs(pct - 100) < 1e-6 ? Math.round((flt(c.montant) - deja) * 100) / 100
          : Math.round(flt(c.montant) * flt(p.pourcentage)) / 100;
        deja += p.montant;
      }
      fixes += flt(p.montant);
    });
    (c.paiements || []).filter((p) => p.solde).forEach((p) => {
      p.montant = Math.max(Math.round((flt(c.montant) - fixes) * 100) / 100, 0);
      p.pourcentage = 0;
      fixes += p.montant;
    });
  }
  function paiements_total(c) {
    paiements_maj(c);
    return (c.paiements || []).reduce((a, p) => a + flt(p.montant), 0);
  }
  function paiements_html(c, ci) {
    const ps = c.paiements || [];
    const total = paiements_total(c), reste = flt(c.montant) - total;
    const etat_reste = !ps.length ? "" : Math.abs(reste) < 0.01
      ? `<span style="color:#237804">✓ ${__("100 % planifié")}</span>`
      : `<span style="color:#a8071a">${__("reste")} ${format_currency(reste, dev)}</span>`;
    return `<div class="lci-pay">
      <div class="lci-pay-tete">💳 <b>${__("Paiements C{0}", [c.no])}</b>
        ${ps.length ? `· ${__("planifié")} <b>${format_currency(total, dev)}</b> / ${format_currency(flt(c.montant), dev)} · ${etat_reste}` : ""}
        <button class="btn btn-xs btn-default lci-pay-add" data-ci="${ci}">+ ${__("Paiement")}</button>
        <button class="btn btn-xs btn-default lci-pay-3070" data-ci="${ci}"
                title="${__("Ajoute un acompte de 30 % et un solde de 70 % en TT")}">30 % / 70 %</button>
      </div>
      ${ps.map((p, pi) => `<div class="lci-pay-l">
        <input class="lci-pay-f" data-ci="${ci}" data-pi="${pi}" data-f="libelle" value="${esc(p.libelle || "")}"
               placeholder="${__("Acompte, solde…")}" style="flex:1;min-width:140px;">
        <select class="lci-pay-f" data-ci="${ci}" data-pi="${pi}" data-f="type_paiement" title="${__("TT = virement · LC = lettre de crédit")}">
          ${["TT", "LC"].map((t) => `<option ${p.type_paiement === t ? "selected" : ""}>${t}</option>`).join("")}</select>
        <input type="date" class="lci-pay-f" data-ci="${ci}" data-pi="${pi}" data-f="date_execution"
               value="${esc(p.date_execution || "")}" title="${__("Date d'exécution")}">
        <input class="lci-pay-f lci-pay-n${p.solde ? " lci-pay-auto" : !flt(p.pourcentage) && flt(p.montant) ? " lci-pay-deduit" : ""}"
               data-ci="${ci}" data-pi="${pi}" data-f="pourcentage" inputmode="decimal"
               title="${p.solde || !flt(p.pourcentage) ? __("% calculé depuis le montant — tapez un % pour qu'il fixe le montant") : ""}"
               value="${flt(p.pourcentage) && !p.solde ? p.pourcentage
                        : (flt(p.montant) && flt(c.montant) ? format_number(100 * flt(p.montant) / flt(c.montant), null, 1) : "")}"
               placeholder="%" style="width:58px;"> %
        <button class="btn btn-xs ${p.solde ? "btn-primary" : "btn-default"} lci-pay-solde" data-ci="${ci}" data-pi="${pi}"
                title="${p.solde ? __("Montant calculé : le reste du conteneur après les autres paiements. Tapez un % ou un montant pour le fixer.")
                                 : __("Prendre automatiquement le reste du conteneur après les autres paiements")}">= ${__("reste")}</button>
        <input class="lci-pay-f lci-pay-n${p.solde ? " lci-pay-auto" : ""}" data-ci="${ci}" data-pi="${pi}" data-f="montant" inputmode="decimal"
               value="${flt(p.montant) ? flt(p.montant).toFixed(2) : ""}" placeholder="${__("montant")}" style="width:110px;"> ${esc(dev)}
        <span class="lci-pay-del" data-ci="${ci}" data-pi="${pi}" title="${__("Retirer ce paiement")}">✕</span>
      </div>`).join("")}
    </div>`;
  }

  function adopter(plan) {
    etat.plan = plan || { conteneurs: [], sans_volume: [] };
    etat.coches.clear();
    etat.types = (etat.plan.conteneurs || []).map((c) => c.type || etat.type);
    etat.dates = (etat.plan.conteneurs || []).map((c) => c.date || "");
    // volume et montant à l'unité : tout déplacement manuel s'y réfère
    etat.unites = {};
    (etat.plan.conteneurs || []).forEach((c) => (c.lignes || []).forEach((l) => {
      etat.unites[l.row] = {
        vu: flt(l.qty) ? flt(l.volume) / flt(l.qty) : 0,
        pu: flt(l.qty) ? flt(l.montant) / flt(l.qty) : 0,
        libelle: l.libelle,
      };
    }));
    render();
  }

  async function calculer() {
    const r = await frappe.call({
      method: "customization_app.lci_conteneurs.plan_auto",
      args: { docname: frm.doc.name, type_conteneur: etat.type, taux: etat.taux,
              types: JSON.stringify(etat.types), dates: JSON.stringify(etat.dates) },
      freeze: true,
      freeze_message: __("Calcul du chargement…"),
    });
    // un recalcul refait les conteneurs : leurs paiements restent attachés au même rang (C1 garde ceux de C1)
    const anciens = ((etat.plan || {}).conteneurs || []).map((c) => c.paiements || []);
    ((r.message || {}).conteneurs || []).forEach((c, i) => (c.paiements = anciens[i] || []));
    adopter(r.message);
  }

  // À l'ouverture : le plan ENREGISTRÉ s'il existe, sinon un calcul. Recalculer
  // de zéro effaçait chaque fois les déplacements faits à la main.
  async function charger() {
    const r = await frappe.call({
      method: "customization_app.lci_conteneurs.plan_courant",
      args: { docname: frm.doc.name },
      freeze: true,
      freeze_message: __("Lecture du plan enregistré…"),
    });
    const plan = r.message;
    if (!plan) { await calculer(); return; }
    etat.type = plan.type || etat.type;
    etat.taux = flt(plan.taux) || etat.taux;
    adopter(plan);
    if (plan.ajoutees) {
      frappe.show_alert({
        message: __("{0} ligne(s) ajoutée(s) depuis le dernier plan : placée(s) dans C{1}.",
                    [plan.ajoutees, plan.conteneurs.length]),
        indicator: "orange",
      });
    }
  }

  function lci_ct_ajouter() {
    const c = { no: etat.plan.conteneurs.length + 1, type: etat.type, date: "",
                capacite: lci_ct_capacite(etat.type, etat.taux), volume: 0, montant: 0, lignes: [] };
    etat.plan.conteneurs.push(c);
    etat.types.push(etat.type);
    etat.dates.push("");
    dernier_ajout = c.no;   // sinon il naît tout en bas, hors de l'écran
    return c;
  }

  // Retirer un conteneur ne recalcule plus rien (le recalcul effaçait tout le
  // travail de répartition) : ses lignes rejoignent le conteneur voisin, en bloc.
  function lci_ct_supprimer(ci) {
    const conteneurs = etat.plan.conteneurs;
    if (conteneurs.length <= 1) {
      frappe.show_alert({ message: __("Il faut au moins un conteneur."), indicator: "orange" });
      return;
    }
    const c = conteneurs[ci];
    const retirer = () => {
      conteneurs.splice(ci, 1);
      etat.types.splice(ci, 1);
      etat.dates.splice(ci, 1);
      conteneurs.forEach((x, i) => (x.no = i + 1));
      etat.coches.clear();
      recalculer_totaux();
      render();
    };
    const n = (c.lignes || []).length;
    if (!n) { retirer(); return; }
    const dest = ci > 0 ? ci - 1 : 1;
    frappe.confirm(
      __("C{0} contient {1} ligne(s) : les envoyer dans C{2}, puis retirer C{0} ?", [c.no, n, conteneurs[dest].no]),
      () => {
        lci_ct_deplacer_groupe(conteneurs, c.lignes.map((_l, li) => ({ ci, li })), dest);
        retirer();
      });
  }

  function deplacer_groupe(items, dest) {
    if (!items.length) return;
    if (dest === "__new") {
      lci_ct_ajouter();
      dest = etat.plan.conteneurs.length - 1;
    }
    const n = lci_ct_deplacer_groupe(etat.plan.conteneurs, items, cint(dest));
    etat.coches.clear();
    recalculer_totaux();
    render();
    if (n) {
      frappe.show_alert({ message: __("{0} ligne(s) déplacée(s) vers C{1}.", [n, etat.plan.conteneurs[cint(dest)].no]),
                          indicator: "green" });
    }
  }

  function deplacer(ci, li, dest) {
    deplacer_groupe([{ ci, li }], dest);
  }

  // la barre « N lignes cochées » se met à jour sans tout redessiner
  function maj_bulk() {
    const n = etat.coches.size;
    $z.find("#lci-ct-bulk-n").text(n);
    $z.find("#lci-ct-bulk").css("display", n ? "inline-flex" : "none");
  }

  function scinder(ci, li) {
    const part = etat.plan.conteneurs[ci].lignes[li];
    const options = etat.plan.conteneurs.map((c, i) => ({ label: `C${c.no}`, value: String(i) }))
      .filter((o) => cint(o.value) !== ci);
    options.push({ label: __("nouveau conteneur"), value: "__new" });
    frappe.prompt([
      { fieldname: "qty", label: __("Quantité à déplacer"), fieldtype: "Float",
        default: Math.floor(flt(part.qty) / 2), reqd: 1,
        description: __("sur {0}", [format_number(flt(part.qty), null, 0)]) },
      { fieldname: "dest", label: __("Vers"), fieldtype: "Select",
        options: options.map((o) => o.label).join("\n"), default: options[0].label },
    ], (v) => {
      const q = flt(v.qty);
      if (q <= 0 || q >= flt(part.qty)) {
        frappe.show_alert({ message: __("Quantité à scinder invalide."), indicator: "orange" });
        return;
      }
      part.qty = flt(part.qty) - q;
      part.scinde = true;
      const dest = (options.find((o) => o.label === v.dest) || options[0]).value;
      const copie = { row: part.row, libelle: part.libelle, qty: q, scinde: true };
      if (dest === "__new") {
        lci_ct_ajouter().lignes.push(copie);
      } else {
        const cible = etat.plan.conteneurs[cint(dest)];
        const meme = cible.lignes.find((l) => l.row === copie.row);
        if (meme) meme.qty = flt(meme.qty) + q;
        else cible.lignes.push(copie);
      }
      recalculer_totaux();
      render();
    }, __("Scinder la ligne"), __("Scinder"));
  }

  function render() {
    // Le dialogue est redessiné en entier à chaque geste : sans cela, déplacer
    // une ligne au fond de la liste ramenait la vue tout en haut à chaque fois.
    const defilement = $z.find(".lci-ct-wrap").scrollTop() || 0;
    const plan = etat.plan || { conteneurs: [], sans_volume: [], capacite: 0 };
    const vol_total = plan.conteneurs.reduce((a, c) => a + flt(c.volume), 0);
    const mnt_total = plan.conteneurs.reduce((a, c) => a + flt(c.montant), 0);
    const opts_conteneurs = (ci) => plan.conteneurs
      .map((c, i) => `<option value="${i}" ${i === ci ? "selected" : ""}>C${c.no}</option>`)
      .join("") + `<option value="__new">${__("+ nouveau")}</option>`;

    const blocs = plan.conteneurs.map((c, ci) => {
      const cc = lci_cap(c);
      const pct = cc ? Math.min(100, flt(c.volume) / cc * 100) : 0;
      const plein = flt(c.volume) > cc + 0.0001;
      return `<div class="lci-ct${dernier_ajout === c.no ? " neuf" : ""}" data-no="${c.no}" data-ci="${ci}">
        <div class="lci-ct-head">
          <label class="lci-ct-all-l" title="${__("Cocher toutes les lignes de ce conteneur")}">
            <input type="checkbox" class="lci-ct-all" data-ci="${ci}"
                   ${(c.lignes || []).length && (c.lignes || []).every((l) => etat.coches.has(ci + ":" + l.row)) ? "checked" : ""}></label>
          <b>C${c.no}</b>
          <span class="lci-ct-gab-l">${esc(c.type || etat.type)}</span>
          ${c.date ? `<span class="lci-ct-date-l">🗓 ${esc(frappe.datetime.str_to_user(c.date))}</span>` : ""}
          ${c.packing_list ? `<span class="lci-ct-date-l" title="${__("Chargé d’après la packing list du fournisseur")} (${esc(c.pl_le || "")})">📦 ${esc(c.numero || __("packing list"))}${c.scelle ? ` · ${__("scellé")} ${esc(c.scelle)}` : ""}</span>` : ""}
          <span class="lci-ct-cap">${format_number(cc, null, 2)} m³ ${__("utiles")}</span>
          · ${(c.lignes || []).length} ${__("ligne(s)")}
          <span class="lci-ct-vol${plein ? " ko" : ""}">${format_number(flt(c.volume), null, 3)} /
            ${format_number(cc, null, 2)} m³ (${format_number(pct, null, 0)} %)</span>
          <span class="lci-ct-mnt">${format_currency(flt(c.montant), dev)}</span>
          ${(c.paiements || []).length ? `<span class="lci-pay-badge" title="${__("Part du conteneur planifiée en paiements")}">💳 ${
            format_number(flt(c.montant) ? 100 * paiements_total(c) / flt(c.montant) : 0, null, 0)} %</span>` : ""}
          <button class="btn btn-xs btn-default lci-ct-pdf" data-ci="${ci}" title="${__("Enregistre le plan puis télécharge le PDF de ce conteneur pour le fournisseur")}">📄 PDF</button>
        </div>
        <div class="lci-ct-bar"><div class="lci-ct-fill${plein ? " ko" : ""}" style="width:${pct}%;"></div></div>
        ${paiements_html(c, ci)}
        <table class="lci-ct-tbl"><tbody>
          ${(c.lignes || []).length ? "" : `<tr><td class="lci-ct-vide">${
            __("Conteneur vide — envoyez-y des lignes avec le menu « C{0} » à droite de chaque ligne.",
               [c.no])}</td></tr>`}
          ${(c.lignes || []).map((l, li) => `<tr data-ci="${ci}" data-li="${li}">
            <td class="lci-ct-drag" draggable="true" title="${__("Glisser pour changer l'ordre de chargement, ou déposer dans un autre conteneur")}">⠿</td>
            <td style="width:24px;text-align:center;">
              <input type="checkbox" class="lci-ct-sel" data-ci="${ci}" data-li="${li}" data-row="${esc(l.row)}"
                     ${etat.coches.has(ci + ":" + l.row) ? "checked" : ""}></td>
            <td>${lci_ct_fiche(l)}${l.scinde ? ` <span class="lci-ct-split">${__("scindée")}</span>` : ""}</td>
            <td style="width:80px;text-align:right;">${format_number(flt(l.qty), null, 0)}</td>
            <td style="width:92px;text-align:right;">${format_number(flt(l.volume), null, 3)} m³</td>
            <td style="width:74px;text-align:center;">
              <select class="lci-ct-mv" data-ci="${ci}" data-li="${li}">${opts_conteneurs(ci)}</select></td>
            <td style="width:34px;text-align:center;">
              <button class="btn btn-xs btn-default lci-ct-cut" data-ci="${ci}" data-li="${li}"
                      title="${__("Scinder cette ligne")}">✂</button></td>
          </tr>`).join("")}
        </tbody></table>
      </div>`;
    }).join("");

    $z.html(`
      <style>
        .lci-ct { border: 1px solid var(--border-color,#e4e8ee); border-radius: 8px; margin-bottom: 8px; }
        .lci-ct-head { padding: 6px 10px; font-size: 12px; background: var(--bg-light-gray,#f6f8fa);
          display: flex; gap: 10px; align-items: center; border-radius: 8px 8px 0 0; }
        .lci-ct-vol { margin-left: auto; font-weight: 700; color: #135200; }
        .lci-ct-vol.ko { color: #a8071a; }
        .lci-ct-mnt { color: #6b7280; }
        .lci-ct-cap { font-size: 10.5px; color: #8a93a0; }
        .lci-ct-gab { font-size: 11px; padding: 1px 3px; }
        .lci-ct-gab-l { font-size: 11px; background: #f9f0ff; border: 1px solid #d3adf7;
          border-radius: 6px; padding: 1px 6px; color: #391085; font-weight: 700; }
        .lci-ct-date-l { font-size: 11px; color: #0958d9; }
        .lci-ct-vide { color: #8a93a0; font-style: italic; padding: 8px 10px; }
        .lci-pay { padding: 6px 10px 8px; border-bottom: 1px dashed var(--border-color,#e4e8ee); background: #fcfaff; font-size: 12px; }
        .lci-pay-tete { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
        .lci-pay-l { display: flex; gap: 6px; align-items: center; margin-top: 5px; flex-wrap: wrap; }
        .lci-pay-l input, .lci-pay-l select { font-size: 12px; padding: 2px 5px; border: 1px solid var(--border-color,#d9d9d9);
          border-radius: 5px; background: var(--card-bg,#fff); }
        .lci-pay-n { text-align: right; }
        .lci-pay-l input.lci-pay-auto { background: #f0f5ff; color: #1d39c4; font-weight: 600; }
        .lci-pay-l input.lci-pay-deduit { color: #8a93a0; font-style: italic; }
        .lci-pay-del { cursor: pointer; color: #a8071a; padding: 0 4px; }
        .lci-pay-badge { font-size: 11px; background: #f9f0ff; border: 1px solid #d3adf7; border-radius: 6px; padding: 1px 6px;
          color: #391085; font-weight: 700; }
        .lci-ct-flotte { display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
          margin-bottom: 8px; padding-bottom: 8px; border-bottom: 1px dashed var(--border-color,#e4e8ee); }
        .lci-ct-chip { display: flex; align-items: center; gap: 4px; font-size: 11.5px;
          border: 1px solid var(--border-color,#e4e8ee); border-radius: 8px; padding: 3px 6px;
          background: var(--card-bg,#fff); }
        .lci-ct-chip.neuf, .lci-ct.neuf { box-shadow: 0 0 0 2px #b37feb; }
        .lci-ct-chip .lci-ct-date { font-size: 11px; padding: 1px 4px; border: 1px solid
          var(--border-color,#e4e8ee); border-radius: 6px; }
        .lci-ct-chipvol { font-size: 10.5px; color: #8a93a0; }
        .lci-ct-del { cursor: pointer; color: #a8071a; font-weight: 700; padding: 0 2px; }
        .lci-ct-del:hover { color: #5c0011; }
        .lci-ct-bar { height: 5px; background: #eef1f5; }
        .lci-ct-fill { height: 5px; background: #52c41a; }
        .lci-ct-fill.ko { background: #f5222d; }
        .lci-ct-tbl { width: 100%; border-collapse: collapse; font-size: 11.5px; }
        .lci-ct-tbl td { padding: 3px 8px; border-bottom: 1px solid var(--border-color,#f2f4f7); }
        .lci-ct-split { font-size: 9.5px; color: #391085; background: #f9f0ff; border-radius: 5px;
          padding: 1px 5px; }
        .lci-ct-mv { font-size: 11px; padding: 1px 3px; }
        .lci-ct-fiche { display: inline-flex; align-items: center; gap: 8px; vertical-align: middle; }
        .lci-ct-img { width: 36px; height: 36px; flex: none; border-radius: 6px; display: flex;
          align-items: center; justify-content: center; background: var(--bg-light-gray,#f6f8fa);
          border: 1px solid var(--border-color,#e4e8ee); color: #c3cad4; font-size: 16px; overflow: hidden; }
        .lci-ct-img img { max-width: 100%; max-height: 100%; object-fit: contain; }
        .lci-ct-nom { font-size: 10.5px; color: var(--text-muted,#8a93a0); max-width: 420px;
          overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .lci-ct-bulk { gap: 6px; align-items: center; background: #fff7e6; border: 1px solid #ffd591;
          border-radius: 6px; padding: 2px 8px; font-size: 12px; }
        .lci-ct-all-l { margin: 0; font-weight: 400; display: inline-flex; }
        .lci-ct-astuce { font-size: 10.5px; color: #8a93a0; cursor: help; }
        .lci-ct-drag { width: 18px; text-align: center; color: #c3cad4; cursor: grab; font-size: 14px; }
        .lci-ct-drag:hover { color: #391085; }
        tr.lci-ct-dragging { opacity: .4; }
        tr.lci-ct-over-haut td { box-shadow: inset 0 3px 0 #722ed1; }
        tr.lci-ct-over-bas td { box-shadow: inset 0 -3px 0 #722ed1; }
        .lci-ct-tbl.lci-ct-over-vide { outline: 2px dashed #b37feb; outline-offset: -2px; }
        .lci-ct-tbl, .lci-ct-head { user-select: none; }
        .lci-ct-top { display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
          font-size: 12px; margin-bottom: 8px; }
        .lci-ct-warn { font-size: 11.5px; color: #ad6800; background: #fffbe6; border: 1px solid #ffe58f;
          border-radius: 8px; padding: 6px 10px; margin-bottom: 8px; }
        .lci-ct-wrap { max-height: 56vh; overflow: auto; }
      </style>
      <div class="lci-ct-top">
        <label>${__("Gabarit par défaut")}
          <select id="lci-ct-type">${LCI_GABARITS.map((t) =>
            `<option value="${t}" ${etat.type === t ? "selected" : ""}>${t}</option>`).join("")}</select>
        </label>
        <label>${__("Remplissage")}
          <input type="number" id="lci-ct-taux" step="5" min="50" max="100"
                 value="${Math.round(etat.taux * 100)}" style="width:66px;"> %
        </label>
        <button class="btn btn-xs btn-default" id="lci-ct-calc">${__("Recalculer")}</button>
        <span id="lci-ct-bulk" class="lci-ct-bulk" style="display:${etat.coches.size ? "inline-flex" : "none"};">
          ✔ <b id="lci-ct-bulk-n">${etat.coches.size}</b> ${__("ligne(s) cochée(s)")} →
          <select id="lci-ct-bulk-dest">${plan.conteneurs.map((c, i) =>
            `<option value="${i}">C${c.no}</option>`).join("")}<option value="__new">${__("+ nouveau")}</option></select>
          <button class="btn btn-xs btn-primary" id="lci-ct-bulk-go">${__("Déplacer")}</button>
          <button class="btn btn-xs btn-default" id="lci-ct-bulk-clear" title="${__("Tout décocher")}">✕</button>
        </span>
        <span class="lci-ct-astuce" title="${__("Cochez une ligne, puis Maj+clic sur une autre : toute la plage est cochée.")}">
          ${__("Maj+clic = plage")} · ⠿ ${__("glisser = ordre")}</span>
        <span style="margin-left:auto;">
          <b>${esc(lci_ct_flotte(plan.conteneurs) || __("aucun conteneur"))}</b> ·
          <b>${format_number(vol_total, null, 3)} m³</b> · ${format_currency(mnt_total, dev)}
        </span>
      </div>
      <div class="lci-ct-flotte">
        ${plan.conteneurs.map((c, ci) => `<div class="lci-ct-chip${
          dernier_ajout === c.no ? " neuf" : ""}" data-ci="${ci}" data-no="${c.no}">
          <b>C${c.no}</b>
          <select class="lci-ct-gab" data-ci="${ci}" title="${__("Gabarit")}">
            ${LCI_GABARITS.map((t) =>
              `<option value="${t}" ${(c.type || etat.type) === t ? "selected" : ""}>${t}</option>`).join("")}
          </select>
          <input type="date" class="lci-ct-date" data-ci="${ci}" value="${esc(c.date || "")}"
                 title="${__("Date de départ de ce conteneur")}">
          <span class="lci-ct-chipvol">${format_number(flt(c.volume), null, 1)} m³</span>
          <span class="lci-ct-del" data-ci="${ci}" title="${__("Retirer ce conteneur")}">✕</span>
        </div>`).join("")}
        <button class="btn btn-xs btn-default" id="lci-ct-add">➕ ${__("Conteneur")}</button>
        <button class="btn btn-xs btn-default" id="lci-ct-pdf-tous" title="${__("Enregistre le plan puis télécharge le PDF de tous les conteneurs (récapitulatif + un conteneur par page)")}">📄 ${__("PDF tous")}</button>
      </div>
      ${(plan.sans_volume || []).length ? `<div class="lci-ct-warn">
        ⚠️ ${__("{0} ligne(s) sans volume unitaire ne sont pas réparties — renseignez le volume "
                + "ou le couple qté/carton + CBM/carton :", [plan.sans_volume.length])}
        ${plan.sans_volume.slice(0, 8).map((l) => esc(l.libelle)).join(", ")}
        ${plan.sans_volume.length > 8 ? " …" : ""}
        <button class="btn btn-xs btn-default" id="lci-ct-vol" style="margin-left:6px;">
          📐 ${__("Estimer par IA")}</button></div>` : ""}
      <div class="lci-ct-wrap">${blocs || `<div style="padding:20px;text-align:center;color:#8a93a0;">${
        __("Aucune ligne à charger (lignes abandonnées ou sans quantité).")}</div>`}</div>`);

    // Gabarit par défaut, remplissage, gabarit d'un conteneur : tout se change EN
    // PLACE. Un recalcul effaçait la répartition faite à la main ; un conteneur
    // devenu trop petit se voit (barre rouge), c'est à l'utilisateur de trancher.
    $z.find("#lci-ct-type").on("change", function () {
      etat.type = this.value;                       // ne vaut que pour les prochains conteneurs
      etat.plan.type = etat.type;
      etat.plan.capacite = lci_ct_capacite(etat.type, etat.taux);
    });
    $z.find("#lci-ct-taux").on("change", function () {
      etat.taux = Math.min(1, Math.max(0.5, flt(this.value) / 100));
      etat.plan.taux = etat.taux;
      etat.plan.capacite = lci_ct_capacite(etat.type, etat.taux);
      etat.plan.conteneurs.forEach((c) => (c.capacite = lci_ct_capacite(c.type || etat.type, etat.taux)));
      render();
    });
    $z.find("#lci-ct-calc").on("click", () => {
      const charges = ((etat.plan || {}).conteneurs || []).filter((c) => c.packing_list).map((c) => "C" + c.no);
      frappe.confirm(
        __("Recalculer repart de zéro : la répartition faite à la main est perdue (gabarits et dates sont gardés). Continuer ?")
          + (charges.length ? `<br><b class="text-danger">${__("Y compris le chargement réel lu sur la packing list de {0} : il faudra la réimporter.", [charges.join(", ")])}</b>` : ""),
        calculer);
    });
    $z.find("#lci-ct-add").on("click", () => { lci_ct_ajouter(); render(); });
    const conteneur_de = (el) => etat.plan.conteneurs[cint($(el).data("ci"))];
    $z.find(".lci-pay-add").on("click", function () {
      const c = conteneur_de(this);
      c.paiements = c.paiements || [];
      // la nouvelle ligne prend le reste… sauf s'il y a déjà un « = reste » : elle se saisit alors (acompte, etc.)
      c.paiements.push({ libelle: "", type_paiement: "TT", date_execution: c.date || "", pourcentage: 0, montant: 0,
                         solde: !c.paiements.some((p) => p.solde) });
      render();
    });
    $z.find(".lci-pay-3070").on("click", function () {
      const c = conteneur_de(this);
      (c.paiements = c.paiements || []).push(
        { libelle: LIB_PAIE[0], type_paiement: "TT", date_execution: frappe.datetime.get_today(), pourcentage: 30, montant: 0 },
        { libelle: LIB_PAIE[1], type_paiement: "TT", date_execution: c.date || "", pourcentage: 0, montant: 0, solde: true });
      render();
    });
    $z.find(".lci-pay-f").on("change", function () {
      const c = conteneur_de(this), p = (c.paiements || [])[cint($(this).data("pi"))];
      if (!p) return;
      const f = $(this).data("f");
      let v = $(this).val();
      if (f === "pourcentage" || f === "montant") v = flt(String(v).replace(",", "."));
      if (f === "montant" && flt(p.pourcentage) > 0
          && Math.abs(v - Math.round(flt(c.montant) * flt(p.pourcentage)) / 100) > 0.01) {
        p.pourcentage = 0;   // montant tapé à la main : il l'emporte sur le %
      }
      if ((f === "pourcentage" || f === "montant") && p.solde) {
        p.solde = false;     // une valeur tapée fixe la ligne : elle n'est plus « le reste »
        if (f === "montant") p.pourcentage = 0;
      }
      p[f] = v;
      render();
    });
    $z.find(".lci-pay-solde").on("click", function () {
      const c = conteneur_de(this), p = (c.paiements || [])[cint($(this).data("pi"))];
      if (!p) return;
      p.solde = !p.solde;
      if (p.solde) {
        (c.paiements || []).forEach((x) => { if (x !== p) x.solde = false; });   // un seul « = reste » par conteneur
        p.pourcentage = 0;
      }
      render();
    });
    $z.find(".lci-pay-del").on("click", function () {
      const c = conteneur_de(this);
      (c.paiements || []).splice(cint($(this).data("pi")), 1);
      render();
    });
    // Le PDF lit le plan ENREGISTRÉ : on enregistre d'abord ce qui est à l'écran. Les conteneurs vides
    // disparaissant à l'enregistrement, le numéro est celui du conteneur parmi les non vides.
    $z.find("#lci-ct-pdf-tous").on("click", async () => {
      await enregistrer(false);
      lci_telecharger(lci_pdf_url(frm, null));
    });
    $z.find(".lci-ct-pdf").on("click", async function () {
      const ci = cint($(this).data("ci"));
      const pleins = etat.plan.conteneurs.filter((c) => (c.lignes || []).length);
      const k = pleins.indexOf(etat.plan.conteneurs[ci]);
      if (k < 0) {
        frappe.msgprint(__("Ce conteneur est vide : rien à imprimer."));
        return;
      }
      await enregistrer(false);
      lci_telecharger(lci_pdf_url(frm, k + 1));
    });
    $z.find(".lci-ct-gab").on("change", function () {
      const ci = cint($(this).data("ci"));
      etat.types[ci] = this.value;
      const c = etat.plan.conteneurs[ci];
      c.type = this.value;
      c.capacite = lci_ct_capacite(this.value, etat.taux);
      render();
    });
    $z.find(".lci-ct-date").on("change", function () {
      // la date ne change pas le chargement : on l'inscrit sans tout recalculer
      const ci = cint($(this).data("ci"));
      etat.dates[ci] = this.value || "";
      if (etat.plan.conteneurs[ci]) etat.plan.conteneurs[ci].date = this.value || "";
      render();
    });
    $z.find(".lci-ct-del").on("click", function () { lci_ct_supprimer(cint($(this).data("ci"))); });
    $z.find("#lci-ct-vol").on("click", () => lci_volumes_dialog(frm, calculer));

    $z.find(".lci-ct-wrap").scrollTop(defilement);   // on reste là où on travaillait
    // un conteneur qui vient de naître se voit : on l'amène à l'écran
    if (dernier_ajout) {
      const el = $z.find(`.lci-ct[data-no="${dernier_ajout}"]`).get(0);
      if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
      dernier_ajout = null;
    }
    $z.find(".lci-ct-mv").on("change", function () {
      deplacer(cint($(this).data("ci")), cint($(this).data("li")), this.value);
    });
    // clic = une ligne ; Maj+clic = toute la plage depuis le dernier clic, même
    // à cheval sur plusieurs conteneurs (cocher 30 lignes une à une était la plainte).
    $z.find(".lci-ct-sel").on("click", function (ev) {
      const tous = $z.find(".lci-ct-sel").toArray();
      const i = tous.indexOf(this);
      const on = this.checked;
      let cibles = [this];
      if (ev.shiftKey && dernier_coche !== null && dernier_coche !== i) {
        const [a, b] = dernier_coche < i ? [dernier_coche, i] : [i, dernier_coche];
        cibles = tous.slice(a, b + 1);
      }
      cibles.forEach((el) => {
        el.checked = on;
        const cle = cint($(el).data("ci")) + ":" + $(el).data("row");
        if (on) etat.coches.add(cle); else etat.coches.delete(cle);
      });
      dernier_coche = i;
      maj_bulk();
    });
    $z.find(".lci-ct-all").on("change", function () {
      const ci = cint($(this).data("ci"));
      const on = this.checked;
      $z.find(`.lci-ct-sel[data-ci="${ci}"]`).each(function () {
        this.checked = on;
        const cle = ci + ":" + $(this).data("row");
        if (on) etat.coches.add(cle); else etat.coches.delete(cle);
      });
      maj_bulk();
    });
    $z.find("#lci-ct-bulk-go").on("click", () => {
      const items = [];
      $z.find(".lci-ct-sel:checked").each(function () {
        items.push({ ci: cint($(this).data("ci")), li: cint($(this).data("li")) });
      });
      deplacer_groupe(items, $z.find("#lci-ct-bulk-dest").val());
    });
    $z.find("#lci-ct-bulk-clear").on("click", () => { etat.coches.clear(); render(); });
    $z.find(".lci-ct-cut").on("click", function () {
      scinder(cint($(this).data("ci")), cint($(this).data("li")));
    });

    // Glisser-déposer : la poignée ⠿ prend la ligne, on la dépose sur une autre
    // ligne (moitié haute = devant, moitié basse = derrière) ou sur la zone d'un
    // conteneur (à la fin). C'est l'ordre de chargement, il est enregistré.
    $z.find(".lci-ct-drag").on("dragstart", function (ev) {
      const tr = $(this).closest("tr");
      glisse = { ci: cint(tr.data("ci")), li: cint(tr.data("li")) };
      const dt = ev.originalEvent.dataTransfer;
      dt.effectAllowed = "move";
      dt.setData("text/plain", "");     // sans donnée, Firefox ne démarre pas le glisser
      tr.addClass("lci-ct-dragging");
    }).on("dragend", function () {
      glisse = null;
      $z.find(".lci-ct-dragging, .lci-ct-over-haut, .lci-ct-over-bas").removeClass("lci-ct-dragging lci-ct-over-haut lci-ct-over-bas");
      $z.find(".lci-ct-over-vide").removeClass("lci-ct-over-vide");
    });
    $z.find(".lci-ct-tbl tr[data-ci]").on("dragover", function (ev) {
      if (!glisse) return;
      ev.preventDefault();
      const r = this.getBoundingClientRect();
      const bas = ev.originalEvent.clientY - r.top > r.height / 2;
      $(this).toggleClass("lci-ct-over-haut", !bas).toggleClass("lci-ct-over-bas", bas);
    }).on("dragleave", function () {
      $(this).removeClass("lci-ct-over-haut lci-ct-over-bas");
    }).on("drop", function (ev) {
      if (!glisse) return;
      ev.preventDefault();
      ev.stopPropagation();
      const r = this.getBoundingClientRect();
      const apres = ev.originalEvent.clientY - r.top > r.height / 2;
      const dest = { ci: cint($(this).data("ci")), li: cint($(this).data("li")) };
      if (lci_ct_reordonner(etat.plan.conteneurs, glisse, dest, apres)) {
        glisse = null;
        etat.coches.clear();
        recalculer_totaux();
        render();
      }
    });
    $z.find(".lci-ct-tbl").on("dragover", function (ev) {
      if (!glisse) return;
      ev.preventDefault();
      $(this).addClass("lci-ct-over-vide");
    }).on("dragleave", function () {
      $(this).removeClass("lci-ct-over-vide");
    }).on("drop", function (ev) {
      if (!glisse) return;
      ev.preventDefault();
      const dest = { ci: cint($(this).closest(".lci-ct").data("ci")), li: null };
      if (lci_ct_reordonner(etat.plan.conteneurs, glisse, dest, true)) {
        glisse = null;
        etat.coches.clear();
        recalculer_totaux();
        render();
      }
    });
  }

  d.show();
  await charger();
}

// ------------------------------------- onglet « Conteneurs » du formulaire

// Le plan appliqué, relu depuis le document (miroir de plan_enregistre côté
// serveur). Rien n'est recalculé : un plan retouché à la main doit rester tel
// qu'il a été appliqué, à l'écran comme dans l'Excel.
function lci_plan_local(frm) {
  let entete = {};
  try { entete = JSON.parse(frm.doc.plan_conteneurs || "{}") || {}; } catch (e) { entete = {}; }
  const conteneurs = (entete.conteneurs || []).map((c) => ({
    no: cint(c.no),
    type: c.type || entete.type || "40' HC",
    date: c.date || "",
    capacite: flt(c.capacite) || flt(entete.capacite),
    volume: 0, montant: 0, lignes: [],
  }));
  const par_no = {};
  conteneurs.forEach((c) => (par_no[c.no] = c));

  const hors_plan = [];
  lci_rows(frm).forEach((r) => {
    const parts = lci_cont_parts(r);
    const q = lci_qty_ret(r);
    if (!parts.length) {
      if (q > 0 && r.decision !== "Abandonné") hors_plan.push(r);
      return;
    }
    const vu = q ? flt(r.volume_ligne_m3) / q : 0;
    const pu = lci_prix_ret(r);
    parts.forEach((p) => {
      const c = par_no[cint(p.no)];
      if (!c) return;
      const qq = flt(p.qty);
      c.lignes.push({
        item_code: r.item_code || "", libelle: r.item_name_traduit || r.item_name || r.item_code || "",
        image: r.image || "",
        qty: qq, uom: r.uom || "", volume: qq * vu, montant: qq * pu,
        scinde: parts.length > 1,
        pos: cint(p.pos) || 1e9,     // rang choisi à la main ; sans rang, ordre de la liste (tri stable)
      });
      c.volume += qq * vu;
      c.montant += qq * pu;
    });
  });
  conteneurs.forEach((c) => c.lignes.sort((a, b) => a.pos - b.pos));
  return { conteneurs, hors_plan, entete };
}

function lci_render_conteneurs(frm) {
  const field = frm.get_field("conteneurs_html");
  if (!field || !field.$wrapper) return;
  const esc = frappe.utils.escape_html;
  const dev = frm.doc.devise || "USD";
  const { conteneurs, hors_plan, entete } = lci_plan_local(frm);
  const $w = field.$wrapper;

  const style = `<style>
    .lci-pl { font-size: 12.5px; }
    .lci-pl-top { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 10px; }
    .lci-pl-flotte { font-weight: 800; color: #391085; }
    .lci-pl-note { font-size: 11px; color: var(--text-muted,#8a93a0); }
    .lci-pl-ct { border: 1px solid var(--border-color,#e4e8ee); border-radius: 8px; margin-bottom: 10px; }
    .lci-pl-head { display: flex; gap: 10px; align-items: center; padding: 6px 10px;
      background: #f9f0ff; border-radius: 8px 8px 0 0; font-size: 12px; }
    .lci-pl-no { font-weight: 800; color: #391085; }
    .lci-pl-gab { font-size: 11px; background: #fff; border: 1px solid #d3adf7; border-radius: 6px;
      padding: 1px 6px; color: #391085; }
    .lci-pl-date { font-size: 11px; color: #0958d9; font-weight: 700; }
    .lci-pl-vol { margin-left: auto; font-weight: 700; color: #135200; }
    .lci-pl-vol.ko { color: #a8071a; }
    .lci-pl-bar { height: 5px; background: #eef1f5; }
    .lci-pl-fill { height: 5px; background: #722ed1; }
    .lci-pl-fill.ko { background: #f5222d; }
    .lci-pl-tbl { width: 100%; border-collapse: collapse; font-size: 11.5px; }
    .lci-pl-tbl td { padding: 3px 10px; border-bottom: 1px solid var(--border-color,#f2f4f7); }
    .lci-pl-img { width: 36px; height: 36px; border-radius: 6px; display: flex; align-items: center;
      justify-content: center; background: var(--bg-light-gray,#f6f8fa); color: #c3cad4;
      border: 1px solid var(--border-color,#e4e8ee); font-size: 16px; overflow: hidden; }
    .lci-pl-img img { max-width: 100%; max-height: 100%; object-fit: contain; }
    .lci-pl-split { font-size: 9.5px; color: #391085; background: #f9f0ff; border-radius: 5px; padding: 1px 5px; }
    .lci-pl-vide { padding: 18px; text-align: center; color: #8a93a0; }
    .lci-pl-hors { font-size: 11.5px; color: #ad6800; background: #fffbe6; border: 1px solid #ffe58f;
      border-radius: 8px; padding: 6px 10px; }
  </style>`;

  if (!conteneurs.length) {
    $w.html(`${style}<div class="lci-pl"><div class="lci-pl-vide">
      ${__("Aucun plan de chargement. Le bouton « 🚢 Répartir en conteneurs » calcule la répartition "
        + "à partir des volumes, gabarit par gabarit.")}
      </div><div style="text-align:center;">
      <button class="btn btn-sm btn-primary lci-pl-open">🚢 ${__("Répartir en conteneurs")}</button>
      </div></div>`);
    $w.find(".lci-pl-open").on("click", () => lci_conteneurs_dialog(frm));
    return;
  }

  const vol = conteneurs.reduce((a, c) => a + flt(c.volume), 0);
  const mnt = conteneurs.reduce((a, c) => a + flt(c.montant), 0);

  const blocs = conteneurs.map((c) => {
    const pct = flt(c.capacite) ? Math.min(100, flt(c.volume) / flt(c.capacite) * 100) : 0;
    const ko = flt(c.volume) > flt(c.capacite) + 0.0001;
    return `<div class="lci-pl-ct">
      <div class="lci-pl-head">
        <span class="lci-pl-no">C${c.no}</span>
        <span class="lci-pl-gab">${esc(c.type)}</span>
        ${c.date ? `<span class="lci-pl-date">🗓 ${esc(frappe.datetime.str_to_user(c.date))}</span>` : ""}
        <span class="lci-pl-note">${__("capacité utile")} ${format_number(flt(c.capacite), null, 2)} m³</span>
        <span>· ${c.lignes.length} ${__("ligne(s)")}</span>
        <span class="lci-pl-vol${ko ? " ko" : ""}">${format_number(flt(c.volume), null, 3)} m³
          (${format_number(pct, null, 0)} %)</span>
        <span class="lci-pl-note">${format_currency(flt(c.montant), dev)}</span>
        <button class="btn btn-xs btn-default lci-pl-pdf" data-no="${c.no}" title="${__("PDF de ce conteneur pour le fournisseur")}">📄 PDF</button>
      </div>
      ${lci_pl_paiements(frm, c)}
      <div class="lci-pl-bar"><div class="lci-pl-fill${ko ? " ko" : ""}" style="width:${pct}%;"></div></div>
      <table class="lci-pl-tbl"><tbody>
        ${c.lignes.map((l) => `<tr>
          <td style="width:44px;"><div class="lci-pl-img">${
            l.image ? `<img src="${esc(l.image)}" loading="lazy">` : "📦"}</div></td>
          <td style="width:130px;"><b>${esc(l.item_code)}</b></td>
          <td>${esc(l.libelle)}${l.scinde ? ` <span class="lci-pl-split">${__("scindée")}</span>` : ""}</td>
          <td style="width:90px;text-align:right;">${format_number(flt(l.qty), null, 0)} ${esc(l.uom)}</td>
          <td style="width:96px;text-align:right;">${format_number(flt(l.volume), null, 3)} m³</td>
          <td style="width:104px;text-align:right;">${format_currency(flt(l.montant), dev)}</td>
        </tr>`).join("")}
      </tbody></table>
    </div>`;
  }).join("");

  $w.html(`${style}<div class="lci-pl">
    <div class="lci-pl-top">
      <span class="lci-pl-flotte">${esc(lci_ct_flotte(conteneurs))}</span>
      <span>· <b>${format_number(vol, null, 3)} m³</b> · <b>${format_currency(mnt, dev)}</b></span>
      <span class="lci-pl-note">· ${__("remplissage")} ${format_number(flt(entete.taux) * 100, null, 0)} %</span>
      ${conteneurs.some((c) => c.date) ? `<span class="lci-pl-note">· ${
        conteneurs.filter((c) => c.date).map((c) =>
          `C${c.no} ${esc(frappe.datetime.str_to_user(c.date))}`).join(" · ")}</span>` : ""}
      <button class="btn btn-xs btn-default lci-pl-open">🚢 ${__("Modifier la répartition")}</button>
      <button class="btn btn-xs btn-default lci-pl-xls">📄 ${__("Excel (onglet Conteneurs)")}</button>
      <button class="btn btn-xs btn-default lci-pl-pdf" data-no="">📄 ${__("PDF tous les conteneurs")}</button>
    </div>
    ${hors_plan.length ? `<div class="lci-pl-hors">⚠️ ${
      __("{0} ligne(s) hors plan (volume unitaire manquant ou ajoutées depuis) : {1}",
         [hors_plan.length, esc(hors_plan.slice(0, 10).map((r) => r.item_code || r.item_name).join(", "))])}
      ${hors_plan.length > 10 ? " …" : ""}</div>` : ""}
    <div style="margin-top:10px;">${blocs}</div>
    <div class="lci-pl-note">${__("Ce plan part dans un onglet « Conteneurs » des deux exports Excel "
      + "— notre cotation comme le fichier du fournisseur renvoyé annoté.")}</div>
  </div>`);

  $w.find(".lci-pl-open").on("click", () => lci_conteneurs_dialog(frm));
  $w.find(".lci-pl-pdf").on("click", function () {
    if (frm.is_dirty()) {
      frappe.msgprint(__("Enregistrez d'abord le document (Ctrl+S) : le PDF lit le plan enregistré."));
      return;
    }
    lci_telecharger(lci_pdf_url(frm, cint($(this).data("no")) || null));
  });
  $w.find(".lci-pl-xls").on("click", () => {
    window.open("/api/method/customization_app.liste_commande_import.download_excel"
      + `?docname=${encodeURIComponent(frm.doc.name)}`);
  });
}

// ------------------------------------ volumes manquants estimés par l'IA

async function lci_volumes_dialog(frm, apres) {
  if (frm.is_new() || frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez d'abord : l'estimation part des lignes enregistrées."));
    return;
  }
  const r = await frappe.call({
    method: "customization_app.lci_conteneurs.ai_estimer_volumes",
    args: { docname: frm.doc.name },
    freeze: true,
    freeze_message: __("Estimation des volumes…"),
  });
  const data = r.message || {};
  const lignes = data.lignes || [];
  if (!lignes.length) {
    frappe.msgprint({ title: __("Rien à estimer"), indicator: "blue",
      message: data.message || __("Aucune ligne sans volume.") });
    return;
  }

  const esc = frappe.utils.escape_html;
  // état modifiable : un volume proposé se corrige avant d'entrer dans la liste
  const st = {};
  lignes.forEach((l) => (st[l.row] = {
    vol: flt(l.volume_m3), pcs: flt(l.pcs_carton), vct: flt(l.volume_carton_m3),
    apply: flt(l.volume_m3) > 0,
  }));

  const d = new frappe.ui.Dialog({
    title: __("Volumes manquants — proposition"),
    size: "extra-large",
    fields: [{ fieldtype: "HTML", fieldname: "zone" }],
    primary_action_label: __("Appliquer aux lignes cochées"),
    primary_action: async () => {
      const a_ecrire = lignes.filter((l) => st[l.row].apply && st[l.row].vol > 0)
        .map((l) => ({ row: l.row, volume_m3: st[l.row].vol,
                       pcs_carton: st[l.row].pcs, volume_carton_m3: st[l.row].vct,
                       estime: l.estime }));
      if (!a_ecrire.length) {
        frappe.msgprint(__("Aucune ligne sélectionnée."));
        return;
      }
      const res = await frappe.call({
        method: "customization_app.lci_conteneurs.appliquer_volumes",
        args: { docname: frm.doc.name, lignes: JSON.stringify(a_ecrire) },
        freeze: true,
        freeze_message: __("Écriture des volumes…"),
      });
      d.hide();
      await frm.reload_doc();
      lci_render_table(frm);
      lci_render_conteneurs(frm);
      const m = res.message || {};
      frappe.show_alert({
        message: __("{0} volume(s) écrit(s) — total {1} m³.",
                    [m.maj, format_number(m.volume_total_m3, null, 3)]),
        indicator: "green",
      });
      if (apres) apres();      // rouvre le calcul du chargement, le cas échéant
    },
  });

  const $z = d.fields_dict.zone.$wrapper;
  function render() {
    const retenus = lignes.filter((l) => st[l.row].apply && st[l.row].vol > 0);
    const ajout = retenus.reduce((a, l) => a + st[l.row].vol * flt(l.qty), 0);
    const couleur = (c) => (c >= 0.75 ? "#135200" : c >= 0.5 ? "#ad6800" : "#a8071a");

    $z.html(`
      <style>
        table.lci-vol { width: 100%; border-collapse: collapse; font-size: 12px; }
        table.lci-vol th { background: var(--bg-light-gray,#f6f8fa); font-size: 10px;
          text-transform: uppercase; color: #6b7280; padding: 5px 6px; text-align: left;
          position: sticky; top: 0; z-index: 2; }
        table.lci-vol td { padding: 4px 6px; border-bottom: 1px solid var(--border-color,#eef1f5); }
        .lci-vol-wrap { max-height: 54vh; overflow: auto; border: 1px solid var(--border-color,#e4e8ee);
          border-radius: 8px; }
        .lci-vol-inp { width: 96px; text-align: right; }
        .lci-vol-nom { font-size: 11px; color: var(--text-muted,#8a93a0); max-width: 320px;
          overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .lci-vol-base { font-size: 10.5px; color: #6b7280; }
        .lci-vol-foot { margin-top: 8px; font-size: 12.5px; }
        tr.lci-vol-off { opacity: .45; }
      </style>
      <div style="font-size:11.5px;color:#6b7280;margin-bottom:8px;">
        ${__("Volume d'expédition estimé, emballage compris, calé sur les articles voisins déjà "
          + "mesurés. <b>Rien n'est écrit tant que vous n'avez pas appliqué</b> ; un volume estimé "
          + "sert au chargement mais n'est pas recopié sur la fiche Article.")}
      </div>
      <div class="lci-vol-wrap">
        <table class="lci-vol">
          <thead><tr>
            <th style="width:30px;"></th><th style="width:34px;">#</th>
            <th>${__("Article")}</th>
            <th style="width:80px;">${__("Qté")}</th>
            <th style="width:110px;">${__("Vol. unitaire (m³)")}</th>
            <th style="width:80px;">${__("Pcs/ctn")}</th>
            <th style="width:100px;">${__("CBM/ctn")}</th>
            <th style="width:96px;">${__("Vol. ligne")}</th>
            <th style="width:30%;">${__("Base")}</th>
          </tr></thead>
          <tbody>${lignes.map((l) => {
            const s = st[l.row];
            return `<tr data-row="${esc(l.row)}" class="${s.apply ? "" : "lci-vol-off"}">
              <td style="text-align:center;"><input type="checkbox" data-k="apply" ${
                s.apply ? "checked" : ""} ${s.vol > 0 ? "" : "disabled"}></td>
              <td style="text-align:center;">${l.idx}</td>
              <td><b>${esc(l.item_code || __("libre"))}</b>
                <div class="lci-vol-nom">${esc(l.item_name)}</div></td>
              <td style="text-align:right;">${format_number(flt(l.qty), null, 0)} ${esc(l.uom)}</td>
              <td><input type="number" step="any" class="form-control input-xs lci-vol-inp"
                         data-k="vol" value="${s.vol || ""}"></td>
              <td style="text-align:right;">${s.pcs ? format_number(s.pcs, null, 0) : "—"}</td>
              <td style="text-align:right;">${s.vct ? format_number(s.vct, null, 4) : "—"}</td>
              <td style="text-align:right;font-weight:700;">${
                format_number(s.vol * flt(l.qty), null, 3)} m³</td>
              <td class="lci-vol-base">${esc(l.base || "")}
                ${l.estime ? `<span style="color:${couleur(flt(l.confiance))};font-weight:700;">
                  · ${Math.round(flt(l.confiance) * 100)} %</span>` : ""}</td>
            </tr>`;
          }).join("")}</tbody>
        </table>
      </div>
      <div class="lci-vol-foot">
        <b>${retenus.length}</b> ${__("ligne(s) sur {0}", [lignes.length])} ·
        ${__("volume ajouté")} <b>${format_number(ajout, null, 3)} m³</b> ·
        ${__("total liste")} <b>${format_number(flt(frm.doc.volume_total_m3) + ajout, null, 3)} m³</b>
      </div>`);

    $z.find('[data-k="apply"]').on("change", function () {
      st[$(this).closest("tr").data("row")].apply = this.checked;
      render();
    });
    $z.find('[data-k="vol"]').on("change", function () {
      const row = $(this).closest("tr").data("row");
      st[row].vol = flt(this.value);
      st[row].pcs = 0;        // volume corrigé à la main : le carton ne colle plus
      st[row].vct = 0;
      if (st[row].vol > 0) st[row].apply = true;
      render();
    });
  }
  render();
  d.show();
}

// ------------------------------------------- description du fournisseur : puces + comparaison (14/10/2026)
// L'IA remet SON texte en puces (langue de la liste) et aligne nos puces sur les siennes :
// ✓ identique · ≠ différent · − absent chez lui · + en plus chez lui. Backend : lci_comparaison.py.

const LCI_CMP_STATUTS = {
  identique: { icone: "✓", libelle: __("Identique"), fond: "#f6ffed", couleur: "#237804" },
  different: { icone: "≠", libelle: __("Différent"), fond: "#fff7e6", couleur: "#ad4e00" },
  manquant: { icone: "−", libelle: __("Absent chez lui"), fond: "#fff1f0", couleur: "#a8071a" },
  en_plus: { icone: "+", libelle: __("En plus chez lui"), fond: "#e6f4ff", couleur: "#0958d9" },
};

function lci_cmp_json(r) {
  try { return JSON.parse(r.comparaison_description || "null") || null; } catch (e) { return null; }
}

function lci_cmp_resume(cmp) {
  const n = { identique: 0, different: 0, manquant: 0, en_plus: 0 };
  (cmp || []).forEach((c) => { if (c.statut in n) n[c.statut] += 1; });
  return n;
}

// La pastille sous la ligne : « ✓ 5 ≠ 1 − 1 + 3 », cliquable (ouvre la fenêtre de comparaison).
function lci_cmp_pastille(r) {
  const cmp = lci_cmp_json(r);
  if (!cmp || !r.description_fournisseur) return "";
  const n = lci_cmp_resume(cmp);
  const morceaux = Object.keys(LCI_CMP_STATUTS).filter((k) => n[k]).map((k) => {
    const s = LCI_CMP_STATUTS[k];
    return `<span style="color:${s.couleur};margin-right:6px" title="${frappe.utils.escape_html(s.libelle)}"><b>${s.icone}</b> ${n[k]}</span>`;
  });
  return `<div data-frn-desc="${frappe.utils.escape_html(r.name)}" title="${__("Notre description vs la sienne — cliquer pour comparer")}"
      style="font-size:11px;margin-top:2px;cursor:pointer;">🔍 ${morceaux.join("")}</div>`;
}

// Les prix des deux côtés, sous les en-têtes : notre cible (et contre-proposition) | son prix, sa quantité, son total ;
// puis ce qui est retenu. Demande du 14/10/2026 : « show me his price and mine as well here ».
function lci_cmp_prix(r, dev) {
  const esc = frappe.utils.escape_html;
  const m = (v) => format_currency(flt(v), dev);
  const q = (v) => format_number(flt(v), null, 0);
  const cible = flt(r.prix_cible), neg = flt(r.prix_cible_negocie), frn = flt(r.prix_fournisseur);
  const q_frn = flt(r.qty_fournisseur) || flt(r.qty);
  const total_frn = flt(r.total_fichier) || (frn ? q_frn * frn : 0);
  const ecart = cible && frn ? (frn - cible) / cible * 100 : null;
  const pct = (v) => `<b style="color:${v > 0.05 ? "#a8071a" : v < -0.05 ? "#237804" : "#6b7280"}">${v > 0 ? "+" : ""}${format_number(v, null, 1)} %</b>`;
  const notre = `<div>${__("Prix cible")} : <b>${cible ? m(cible) : "—"}</b>${cible ? "" : ` <span style="color:#9ca3af">(${__("aucun")})</span>`}</div>`
    + (neg ? `<div>${__("Contre-proposé")} : <b style="color:#0958d9">${m(neg)}</b></div>` : "")
    + `<div>${__("Qté demandée")} : <b>${q(r.qty)}</b>${flt(r.qty_cible) && Math.abs(flt(r.qty_cible) - flt(r.qty)) > 0.001 ? ` · ${__("retenue")} <b>${q(r.qty_cible)}</b>` : ""}</div>`
    + (cible ? `<div>${__("Total cible")} : ${m(cible * flt(r.qty))}</div>` : "");
  const sien = `<div>${__("Son prix")} : <b>${frn ? m(frn) : "—"}</b>${ecart != null ? ` (${pct(ecart)} ${__("vs cible")})` : ""}${neg && frn ? ` · ${__("vs contre-proposition")} ${pct((frn - neg) / neg * 100)}` : ""}</div>`
    + `<div>${__("Sa qté")} : <b>${flt(r.qty_fournisseur) ? q(r.qty_fournisseur) : q(r.qty)}</b>${flt(r.qty_fournisseur) && Math.abs(flt(r.qty_fournisseur) - flt(r.qty)) > 0.001 ? ` <span style="color:#ad4e00">(≠ ${q(r.qty)})</span>` : ""}`
    + `${flt(r.moq) ? ` · MOQ ${q(r.moq)}` : ""}</div>`
    + (total_frn ? `<div>${__("Son total")} : <b>${m(total_frn)}</b></div>` : "");
  const q_ret = lci_qty_ret(r), p_ret = lci_prix_ret(r);
  const retenu = r.decision === "Abandonné"
    ? `<b style="color:#a8071a">${__("Abandonné")}</b>`
    : `${__("Retenu")} : <b>${q(q_ret)} × ${m(p_ret)} = ${m(q_ret * p_ret)}</b>`
      + (r.decision ? ` · ${esc(r.decision)}` : "")
      + (p_ret && frn && Math.abs(p_ret - frn) > 0.00001 ? ` <span style="color:#0958d9">(${__("notre contre-proposition")})</span>` : "");
  return `<tr style="background:#fafafa;font-size:12px;vertical-align:top">
      <td></td><td style="padding:6px;border-bottom:1px solid #eee">${notre}</td>
      <td style="padding:6px;border-bottom:1px solid #eee">${sien}</td></tr>
    <tr style="background:#fafafa;font-size:12px"><td></td>
      <td colspan="2" style="padding:4px 6px 8px;border-bottom:2px solid #e5e7eb">${retenu}</td></tr>`;
}

function lci_cmp_html(r, res, dev) {
  const esc = frappe.utils.escape_html;
  dev = dev || "USD";
  const cmp = res ? res.comparaison : lci_cmp_json(r);
  const puces = res ? res.puces : (r.description_fournisseur_puces || "").split("\n").map((l) => l.replace(/^\s*•\s*/, "").trim()).filter(Boolean);
  const nom_notre = r.item_name_traduit || r.item_name || r.item_code || "";
  let html = `<div style="font-size:12.5px">`;
  if (cmp && cmp.length) {
    const n = lci_cmp_resume(cmp);
    html += `<div style="margin-bottom:8px">${Object.keys(LCI_CMP_STATUTS).map((k) => {
      const s = LCI_CMP_STATUTS[k];
      return `<span style="display:inline-block;margin-right:12px;color:${s.couleur}"><b>${s.icone} ${n[k]}</b> ${esc(s.libelle)}</span>`;
    }).join("")}</div>
      <table style="width:100%;border-collapse:collapse">
        <thead><tr style="background:#fafafa">
          <th style="width:26px"></th>
          <th style="text-align:left;padding:6px;border-bottom:1px solid #eee">${__("Notre description")}<div style="font-weight:400;color:#6b7280;font-size:11px">${esc(nom_notre)}</div></th>
          <th style="text-align:left;padding:6px;border-bottom:1px solid #eee">${__("Fournisseur")}<div style="font-weight:400;color:#6b7280;font-size:11px">${esc((r.reponse_source || "").slice(0, 60))}</div></th>
        </tr>${lci_cmp_prix(r, dev)}</thead><tbody>
        ${cmp.map((c) => {
          const s = LCI_CMP_STATUTS[c.statut] || LCI_CMP_STATUTS.different;
          return `<tr style="background:${s.fond}">
            <td style="text-align:center;font-weight:700;color:${s.couleur};padding:5px" title="${esc(s.libelle)}">${s.icone}</td>
            <td style="padding:5px 6px;border-bottom:1px solid #fff">${c.notre ? esc(c.notre) : `<span style="color:#9ca3af">—</span>`}</td>
            <td style="padding:5px 6px;border-bottom:1px solid #fff">${c.fournisseur ? esc(c.fournisseur) : `<span style="color:#9ca3af">${__("non mentionné")}</span>`}
              ${c.note ? `<div style="font-size:11px;color:${s.couleur}">${esc(c.note)}</div>` : ""}</td></tr>`;
        }).join("")}
        </tbody></table>`;
  } else {
    html += `<table style="width:100%;border-collapse:collapse;margin-bottom:8px">
        <thead><tr style="background:#fafafa"><th style="width:26px"></th>
          <th style="text-align:left;padding:6px">${__("Notre prix")}</th><th style="text-align:left;padding:6px">${__("Son prix")}</th></tr>
        ${lci_cmp_prix(r, dev)}</thead></table>`;
    html += `<div style="padding:10px;background:#fafafa;border-radius:6px;color:#6b7280">
      ${__("Pas encore de comparaison : « 🤖 Puces + comparaison » la demande à l'IA pour cette ligne.")}</div>`;
  }
  if (puces && puces.length) {
    html += `<div style="margin-top:12px"><b>${__("Sa description en puces")}</b>
      <ul style="margin:4px 0 0 0;padding-left:18px">${puces.map((p) => `<li>${esc(p)}</li>`).join("")}</ul></div>`;
  }
  html += `<details style="margin-top:12px"${cmp && cmp.length ? "" : " open"}><summary style="cursor:pointer"><b>${__("Son texte d'origine")}</b></summary>
      <div style="white-space:pre-wrap;margin-top:4px;color:#374151">${esc(r.description_fournisseur || "")}</div></details>`;
  if (r.controle_description) {
    html += `<div style="margin-top:10px;font-size:12px"><b>${__("Contrôle à l'import")}</b> : ${esc(r.controle_description)}</div>`;
  }
  return html + `</div>`;
}

function lci_frn_dialog(frm, r) {
  const d = new frappe.ui.Dialog({
    title: __("Notre description vs fournisseur — #{0} {1}", [r.idx, r.item_code || r.item_name || ""]),
    size: "large",
    fields: [{ fieldtype: "HTML", fieldname: "corps" }],
    primary_action_label: lci_cmp_json(r) ? __("🤖 Refaire (IA)") : __("🤖 Puces + comparaison"),
    primary_action: async () => {
      if (frm.is_dirty()) {
        frappe.msgprint(__("Enregistrez d'abord le document (Ctrl+S)."));
        return;
      }
      try {
        const rep = await frappe.call({
          method: "customization_app.lci_comparaison.comparer_ligne",
          args: { docname: frm.doc.name, row_name: r.name },
          freeze: true, freeze_message: __("L'IA compare les deux descriptions…"),
        });
        d.fields_dict.corps.$wrapper.html(lci_cmp_html(r, rep.message, frm.doc.devise));
        d.set_primary_action(__("🤖 Refaire (IA)"), d.primary_action);
        frm.reload_doc();
      } catch (e) {
        console.error(e);
      }
    },
  });
  d.fields_dict.corps.$wrapper.html(lci_cmp_html(r, null, frm.doc.devise));
  d.show();
}

async function lci_comparaison_tout(frm) {
  if (frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez d'abord le document (Ctrl+S)."));
    return;
  }
  const sel = lci_selection(frm);
  const lignes = lci_rows(frm).filter((r) => (r.description_fournisseur || "").trim() && (!sel.size || sel.has(r.name)));
  if (!lignes.length) {
    frappe.msgprint(__("Aucune ligne n'a de description du fournisseur : importez d'abord sa réponse (💰 Prix)."));
    return;
  }
  const deja = lignes.filter((r) => lci_cmp_json(r)).length;
  frappe.confirm(
    __("L'IA va mettre en puces la description du fournisseur et la comparer à la nôtre sur <b>{0}</b> ligne(s){1}. Compter environ 1 minute pour 30 lignes.",
       [lignes.length, sel.size ? " " + __("cochée(s)") : ""])
      + (deja ? "<br>" + __("{0} ligne(s) déjà comparée(s) seront refaites.", [deja]) : ""),
    async () => {
      frappe.dom.freeze(__("Lancement…"));
      try {
        const r = await frappe.call({
          method: "customization_app.lci_comparaison.lancer",
          args: { docname: frm.doc.name, row_names: sel.size ? JSON.stringify(lignes.map((l) => l.name)) : "" },
        });
        const fin = await lci_cmp_attendre(r.message && r.message.cle);
        frappe.dom.unfreeze();
        if (fin) {
          const b = fin.bilan || {};
          frappe.msgprint({ title: __("Descriptions comparées"), indicator: "green",
            message: __("{0} ligne(s) sur {1} : ✓ {2} identiques · ≠ {3} différents · − {4} absents chez lui · + {5} en plus chez lui.",
                        [fin.lignes, fin.demandees, b.identique || 0, b.different || 0, b.manquant || 0, b.en_plus || 0])
              + "<br>" + __("Cliquez la ligne 🔍 d'un article pour voir le détail.") });
          frm.reload_doc();
        }
      } catch (e) {
        frappe.dom.unfreeze();
      }
    });
}

async function lci_cmp_attendre(cle, delai_max_ms = 30 * 60 * 1000) {
  if (!cle) return null;
  const debut = Date.now();
  while (Date.now() - debut < delai_max_ms) {
    await new Promise((ok) => setTimeout(ok, 2000));
    const r = await frappe.call({ method: "customization_app.lci_comparaison.etat", args: { cle } });
    const e = r.message || {};
    if (e.etat === "termine") return e;
    if (e.etat === "echec" || e.etat === "inconnu") {
      frappe.dom.unfreeze();
      frappe.msgprint({ title: __("Comparaison impossible"), indicator: "red",
                        message: e.erreur || __("La tâche a été perdue (worker redémarré ?). Relancez-la.") });
      return null;
    }
    $("#freeze .freeze-message p").text(e.etat === "en attente" ? __("En attente d'un worker…")
      : __("L'IA compare les descriptions : lot {0} / {1}…", [e.fait || 0, e.total || "?"]));
  }
  frappe.dom.unfreeze();
  frappe.msgprint(__("La comparaison n'a pas répondu à temps."));
  return null;
}

// ------------------------------------------------- approbation finale (14/10/2026)
// Partout où le fournisseur a donné un prix : SON prix et SA quantité, ligne « Accepté » ; sans prix de sa part,
// la ligne reste telle quelle. Aperçu d'abord, rien n'est écrit avant « Approuver ». Backend : lci_approbation.py.

async function lci_approbation(frm) {
  if (frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez d'abord le document (Ctrl+S)."));
    return;
  }
  const r = await frappe.call({ method: "customization_app.lci_approbation.approbation_finale",
                                args: { docname: frm.doc.name, appliquer: 0 } });
  const p = r.message;
  if (!p) return;
  const esc = frappe.utils.escape_html, dev = p.devise || "USD";
  const m = (v) => format_currency(flt(v), dev);
  const prix = p.lignes.filter((c) => "prix_de" in c), qtes = p.lignes.filter((c) => "qty_de" in c);
  const decisions = p.lignes.filter((c) => "decision_de" in c).length;
  const liste = (rows, f) => rows.length ? `<table style="width:100%;font-size:12px;margin-top:4px">${rows.map(f).join("")}</table>` : "";
  const ecart = flt(p.montant_apres) - flt(p.montant_avant);
  const html = `<div style="font-size:13px">
    <p>${__("Sur chaque ligne où le fournisseur a donné un prix, on retient <b>son prix</b> et <b>sa quantité</b>, et la ligne passe « Accepté ». Les lignes sans prix de sa part ne bougent pas. La liste reste ouverte.")}</p>
    <table style="width:100%;margin:8px 0;font-size:13px">
      <tr><td>${__("Montant retenu")}</td><td style="text-align:right">${m(p.montant_avant)} → <b>${m(p.montant_apres)}</b>
        <span style="color:${ecart > 0 ? "#a8071a" : "#237804"}">(${ecart >= 0 ? "+" : ""}${m(ecart)})</span></td></tr>
      <tr><td>${__("Volume")}</td><td style="text-align:right">${format_number(p.volume_avant, null, 3)} → <b>${format_number(p.volume_apres, null, 3)} m³</b></td></tr>
      <tr><td>${__("Lignes qui passent « Accepté »")}</td><td style="text-align:right"><b>${decisions}</b></td></tr>
      <tr><td>${__("Déjà à son prix et sa quantité")}</td><td style="text-align:right">${p.deja_ok}</td></tr>
    </table>
    ${prix.length ? `<div style="margin-top:10px"><b>${__("Vos prix négociés remplacés par les siens")} (${prix.length})</b>
      ${liste(prix, (c) => `<tr><td>#${c.idx} ${esc(c.code)}</td><td style="text-align:right">${m(c.prix_de)} → <b>${m(c.prix_a)}</b></td>
        <td style="text-align:right;color:#a8071a">${m(c.montant_a - c.montant_de)}</td></tr>`)}</div>` : ""}
    ${qtes.length ? `<div style="margin-top:10px"><b>${__("Quantités alignées sur les siennes")} (${qtes.length})</b>
      ${liste(qtes, (c) => `<tr><td>#${c.idx} ${esc(c.code)}</td><td style="text-align:right">${format_number(c.qty_de, null, 0)} → <b>${format_number(c.qty_a, null, 0)}</b></td></tr>`)}</div>` : ""}
    ${p.sans_prix.length ? `<div style="margin-top:10px"><b>${__("Sans prix du fournisseur — laissées telles quelles")} (${p.sans_prix.length})</b>
      ${liste(p.sans_prix, (c) => `<tr><td>#${c.idx} ${esc(c.code)}</td><td style="text-align:right">${format_number(c.qty, null, 0)} × ${m(c.prix)}</td></tr>`)}</div>` : ""}
    ${p.abandonnees ? `<div style="margin-top:8px;color:#6b7280">${__("{0} ligne(s) abandonnée(s) : non concernées.", [p.abandonnees])}</div>` : ""}
  </div>`;
  if (!p.lignes.length) {
    frappe.msgprint({ title: __("Approbation finale"), message: html + `<p style="margin-top:10px"><b>${__("Rien à changer.")}</b></p>` });
    return;
  }
  const d = new frappe.ui.Dialog({
    title: __("✅ Approbation finale — aperçu"),
    size: "large",
    fields: [{ fieldtype: "HTML", fieldname: "corps" }],
    primary_action_label: __("Approuver"),
    primary_action: async () => {
      d.hide();
      try {
        const rep = await frappe.call({
          method: "customization_app.lci_approbation.approbation_finale",
          args: { docname: frm.doc.name, appliquer: 1 },
          freeze: true, freeze_message: __("Approbation…"),
        });
        const a = rep.message || {};
        frappe.show_alert({ message: __("Approuvé : montant retenu {0}", [m(a.montant_retenu)]), indicator: "green" }, 7);
        frm.reload_doc();
      } catch (e) {
        console.error(e);
      }
    },
  });
  d.fields_dict.corps.$wrapper.html(html);
  d.show();
}

// ------------------------------------------------- PDF du plan de chargement (14/10/2026)
// Pour le fournisseur, dans la langue de la liste : sa photo, sa ligne, sa description, qté / volume / prix / montant
// par conteneur, départ et remplissage en tête. Un conteneur (no) ou tous (récapitulatif d'abord).
// Backend : lci_pdf_conteneurs.py — lit le plan ENREGISTRÉ.

function lci_pdf_url(frm, no, opts) {
  opts = opts || {};
  return "/api/method/customization_app.lci_pdf_conteneurs.download?docname="
    + encodeURIComponent(frm.doc.name) + (no ? "&no=" + no : "")
    + "&marquage=" + (opts.marquage === false ? 0 : 1)
    + (opts.marque != null ? "&marque=" + encodeURIComponent(opts.marque) : "")
    + (opts.note ? "&note=" + encodeURIComponent(opts.note) : "");
}

// Téléchargement par un lien cliqué plutôt que window.open : après un await (enregistrement du plan), le
// navigateur bloquerait la fenêtre comme une popup.
function lci_telecharger(url) {
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
  frappe.show_alert({ message: __("PDF en préparation (quelques secondes : photos du fournisseur)…"), indicator: "blue" }, 5);
}

function lci_pdf_conteneurs(frm) {
  if (frm.is_dirty()) {
    frappe.msgprint(__("Enregistrez d'abord le document (Ctrl+S)."));
    return;
  }
  const { conteneurs } = lci_plan_local(frm);
  if (!conteneurs.length) {
    frappe.msgprint(__("Aucun plan de chargement enregistré : « 🚢 Répartir en conteneurs » puis « Enregistrer »."));
    return;
  }
  const d = new frappe.ui.Dialog({
    title: __("📄 PDF du plan de chargement"),
    fields: [{
      fieldtype: "Select", fieldname: "no", label: __("Conteneur"), default: "",
      options: [{ label: __("Tous (récapitulatif + un conteneur par page)"), value: "" }].concat(conteneurs.map((c) => ({
        label: `C${c.no} — ${c.type}${c.date ? " — " + frappe.datetime.str_to_user(c.date) : ""} — ${format_currency(flt(c.montant), frm.doc.devise || "USD")}`,
        value: String(c.no),
      }))),
    }],
    primary_action_label: __("Télécharger"),
    primary_action: (v) => {
      d.hide();
      lci_telecharger(lci_pdf_url(frm, cint(v.no) || null, { marquage: !!cint(v.avec_marquage), marque: v.marque || "", note: v.note_marquage || "" }));
      if ((v.marque || "") !== (frm.doc.marquage_expedition || "")) {
        frm.doc.marquage_expedition = v.marque || "";      // mémorisée côté serveur par le téléchargement
        frm.refresh_field("marquage_expedition");
      }
    },
  });
  // Marquage d'expédition (16/10/2026) : la marque principale se choisit ici, elle est mémorisée sur la commande ;
  // le PDF y ajoute, par conteneur, la marque des cartons d'accessoires (ce que le fournisseur demande pour la LC).
  d.fields_dict.no.df.description = __("Chaque conteneur sur sa page ; sous ses articles, le bloc « Shipping marks ».");
  [
    { fieldtype: "Section Break", fieldname: "sec_marquage", label: __("Marquage d'expédition (shipping marks)") },
    { fieldtype: "Check", fieldname: "avec_marquage", label: __("Inclure les shipping marks (marque principale + cartons d'accessoires)"), default: 1 },
    { fieldtype: "Data", fieldname: "marque", label: __("Marque principale des colis"), default: frm.doc.marquage_expedition || "AQUAWORLD · {ref} · {conteneur}/{total}",
      description: __("Balises : {ref} = n° de commande, {conteneur} = C1, {total} = nombre de conteneurs. Mémorisée sur la commande.") },
    { fieldtype: "Small Text", fieldname: "note_marquage", label: __("Remarque pour le fournisseur (imprimée sous les marques)"),
      description: __("Ex. : accessories in separate cartons, one carton per model — labels in English and Arabic") },
    { fieldtype: "Button", fieldname: "btn_marques", label: __("🏷️ Marques par article (nos codes)"),
      click: () => lci_marques_articles(frm, false) },
    { fieldtype: "HTML", fieldname: "marques_etat", options: `<div class="text-muted small">${frm.doc.marques_articles ? __("Marques par article mémorisées : imprimées sous chaque article et dans le bloc accessoires.") : __("Sans marques par article, le PDF n'imprime que la marque principale et les codes.")}</div>` },
  ].forEach((df) => d.fields.push(df));
  d.refresh();
  d.show();
}

// Marques lisibles par article (16/10/2026) : « ECOPURIUM · MODEL A », « FAUCET DELUXE CHROME »… proposées par l'IA
// (lci_marquage.py), relues ici, mémorisées sur la commande ; le PDF les imprime.
async function lci_marques_articles(frm, ia) {
  const esc = frappe.utils.escape_html;
  let r;
  try {
    r = (await frappe.call({ method: "customization_app.lci_marquage.proposer", args: { docname: frm.doc.name, ia: ia ? 1 : 0 }, freeze: true,
      freeze_message: ia ? __("L'IA propose un nom par article…") : __("Marques = nos codes article…") })).message;
  } catch (e) { frappe.msgprint(String(e.message || e)); return; }
  const lignes = r.lignes || [];
  const d = new frappe.ui.Dialog({
    title: __("🏷️ Marques par article") + (r.source === "ia" ? " — " + __("noms IA") : r.source === "codes" ? " — " + __("nos codes article") : " — " + __("proposition sans IA (clé OpenAI absente ou appel échoué)")),
    size: "large",
    // Pas de noms descriptifs (IA) : les marques restent ABSTRAITES, pour le transporteur comme pour la douane (16/10/2026).
    fields: [{ fieldtype: "HTML", fieldname: "corps" }],
    primary_action_label: __("Enregistrer les marques"),
    primary_action: async () => {
      const marques = {};
      d.$wrapper.find("[data-cle]").each((i, el) => { const v = $(el).val().trim(); if (v) marques[$(el).attr("data-cle")] = v; });
      try {
        await frappe.call({ method: "customization_app.lci_marquage.enregistrer", args: { docname: frm.doc.name, marques }, freeze: true });
        frm.doc.marques_articles = JSON.stringify(marques);
        frappe.show_alert({ message: __("{0} marque(s) mémorisée(s) — elles sortent dans le PDF", [Object.keys(marques).length]), indicator: "green" });
        d.hide();
        frm._lci_marques = null;
        lci_charger_marques(frm);
      } catch (e) { frappe.msgprint(String(e.message || e)); }
    },
  });
  let html = `<div class="text-muted small" style="margin-bottom:6px">${__("La marque = notre code article (AQUAWORLD · code) : abstraite pour le transporteur et la douane, parlante pour vos employés à la réception. Corrigez si besoin, puis enregistrez. Même produit = même marque.")}</div>
    <table class="table table-bordered table-sm"><thead><tr><th>${__("Article")}</th><th>${__("Marque commerciale")}</th><th style="width:34%">${__("Shipping mark")}</th></tr></thead><tbody>`;
  lignes.forEach((l) => {
    html += `<tr><td>${l.genre === "accessoire" ? "🔩 " : ""}<b>${esc(l.code)}</b><div class="text-muted small">${esc(l.nom_traduit || l.nom)}${l.qty ? " · " + l.qty : ""}</div></td>
      <td>${esc(l.marque_commerciale || "")}</td>
      <td><input class="form-control input-sm" data-cle="${esc(l.cle)}" value="${esc(l.marque || "")}" maxlength="28" style="text-transform:uppercase"></td></tr>`;
  });
  html += `</tbody></table>`;
  d.fields_dict.corps.$wrapper.html(html);
  d.show();
}

// ------------------------------------------------- plan de paiement (14/10/2026)
// Échéances TT / LC dans l'onglet Conteneurs : montant saisi, ou % de la commande (montant retenu) — du conteneur
// s'il est indiqué. Le % fait foi ; taper un montant différent l'efface (le montant saisi l'emporte).
// Le serveur refait le même calcul à l'enregistrement (lci_paiement.py) ; ici, on le voit en direct.

function lci_paiement_base(frm, row) {
  const no = cint(row.conteneur);
  if (!no) return flt(frm.doc.montant_retenu);
  const c = lci_plan_local(frm).conteneurs.find((x) => cint(x.no) === no);
  return c ? flt(c.montant) : null;
}

function lci_paiement_totaux(frm) {
  const total = (frm.doc.plan_paiement || []).reduce((a, e) => a + flt(e.montant), 0);
  const cts = lci_plan_local(frm).conteneurs;   // à payer : le plan de chargement, sinon le montant retenu
  const base = cts.length ? cts.reduce((a, c) => a + flt(c.montant), 0) : flt(frm.doc.montant_retenu);
  frm.set_value("total_paiements", total);
  frm.set_value("reste_a_planifier", Math.round((base - total) * 100) / 100);
}

function lci_paiement_calcul(frm, cdt, cdn) {
  const row = locals[cdt][cdn];
  const base = lci_paiement_base(frm, row);
  if (base === null) {
    frappe.show_alert({ message: __("Le conteneur C{0} n'existe pas dans le plan de chargement enregistré.", [row.conteneur]),
                        indicator: "orange" });
  } else if (flt(row.pourcentage) > 0) {
    frappe.model.set_value(cdt, cdn, "montant", Math.round(base * flt(row.pourcentage)) / 100);
  }
  lci_paiement_totaux(frm);
}

frappe.ui.form.on("Liste Commande Import Paiement", {
  solde(frm, cdt, cdn) {
    const row = locals[cdt][cdn];
    if (!row.solde) return lci_paiement_totaux(frm);
    const base = lci_paiement_base(frm, row);
    const autres = (frm.doc.plan_paiement || []).filter((p) => p.name !== row.name && cint(p.conteneur) === cint(row.conteneur))
      .reduce((a, p) => a + flt(p.montant), 0);
    if (base !== null) frappe.model.set_value(cdt, cdn, "montant", Math.max(Math.round((base - autres) * 100) / 100, 0));
    frappe.model.set_value(cdt, cdn, "pourcentage", 0);
    lci_paiement_totaux(frm);
  },
  pourcentage: lci_paiement_calcul,
  conteneur: lci_paiement_calcul,
  montant(frm, cdt, cdn) {
    const row = locals[cdt][cdn];
    const base = lci_paiement_base(frm, row);
    if (flt(row.pourcentage) > 0 && base !== null
        && Math.abs(flt(row.montant) - Math.round(base * flt(row.pourcentage)) / 100) > 0.01) {
      frappe.model.set_value(cdt, cdn, "pourcentage", 0);   // montant tapé à la main : il l'emporte sur le %
    }
    lci_paiement_totaux(frm);
  },
  plan_paiement_remove(frm) { lci_paiement_totaux(frm); },
});

// Les paiements d'un conteneur, en lecture, dans l'onglet Conteneurs (ils se saisissent dans « Répartition en conteneurs »).
function lci_pl_paiements(frm, c) {
  const esc = frappe.utils.escape_html, dev = frm.doc.devise || "USD";
  const ps = (frm.doc.plan_paiement || []).filter((p) => cint(p.conteneur) === cint(c.no))
    .sort((a, b) => String(a.date_execution || "9").localeCompare(String(b.date_execution || "9")));
  if (!ps.length) return "";
  const total = ps.reduce((a, p) => a + flt(p.montant), 0), reste = flt(c.montant) - total;
  return `<div style="padding:4px 10px;font-size:11.5px;background:#fcfaff;border-bottom:1px dashed var(--border-color,#e4e8ee)">💳 ${
    ps.map((p) => `<b>${esc(p.type_paiement || "")}</b> ${esc(p.libelle || "")} ${
      p.date_execution ? esc(frappe.datetime.str_to_user(p.date_execution)) : `<i>${__("à confirmer")}</i>`}${
      flt(p.pourcentage) ? ` · ${format_number(p.pourcentage, null, 1)} %`
        : flt(p.montant) && flt(c.montant) ? ` · ${format_number(100 * flt(p.montant) / flt(c.montant), null, 1)} %` : ""} · <b>${format_currency(flt(p.montant), dev)}</b>`).join(" &nbsp;|&nbsp; ")}
    ${Math.abs(reste) < 0.01 ? `<span style="color:#237804"> · ✓ 100 %</span>`
      : `<span style="color:#a8071a"> · ${__("reste")} ${format_currency(reste, dev)}</span>`}</div>`;
}


// ── Commandes d'achat par conteneur (09/12/2026, reception_conteneur.py) ─────────────────────────────────────────
// « À partir d'une commande, je crée facilement une commande d'achat » : une commande d'achat (brouillon) par conteneur
// du plan de chargement, aux quantités et prix retenus, avec la marque d'expédition et la quantité par carton de chaque
// ligne. La date d'entrée en magasin se pose ensuite dans Stock › Vérif. › 🚢, sur la commande validée.
function lci_commandes_achat(frm) {
  const API = "customization_app.reception_conteneur.";
  const esc = frappe.utils.escape_html;
  const d = new frappe.ui.Dialog({
    title: __("🧾 Commandes d'achat par conteneur"), size: "extra-large",
    fields: [
      { fieldtype: "Float", fieldname: "taux", label: __("Taux"), precision: 4 },
      { fieldtype: "HTML", fieldname: "corps" },
    ],
  });
  const peindre = (r) => {
    const etrangere = r.devise !== r.devise_societe;
    d.fields_dict.taux.df.label = `1 ${r.devise} = … ${r.devise_societe} (taux de la commande, modifiable ensuite)`;
    d.fields_dict.taux.df.hidden = !etrangere;
    d.fields_dict.taux.refresh();
    if (etrangere && !d.get_value("taux") && r.taux_propose) d.set_value("taux", r.taux_propose);
    const fmt = (v) => format_currency(v, r.devise);
    const ligne = (c) => {
      const cde = c.commande;
      let etat;
      if (!cde) {
        const bloque = (c.sans_article || []).length + (c.problemes || []).length;
        // 🔧 Régler (lci_reglage.py) : créer / rattacher les articles, cocher « d'achat », ensembles, prix, cartons
        etat = bloque ? `<button class="btn btn-danger btn-xs" data-regler="${c.no}">🔧 ${__("Régler")} (${bloque})</button> <span class="text-danger small">${__("à régler avant de commander")}</span>`
          : `<button class="btn btn-primary btn-xs" data-creer="${c.no}">${__("Créer la commande d’achat")}</button>
             <button class="btn btn-default btn-xs" data-regler="${c.no}" title="${__("Ensembles, prix, cartons de ce conteneur")}">🔧 ${__("Régler")}</button>`;
      } else {
        const v = cde.custom_verification_conteneur;
        etat = `<a href="/app/purchase-order/${encodeURIComponent(cde.name)}">${esc(cde.name)}</a> · `
          + (cde.docstatus === 0 ? `<b class="text-warning">${__("brouillon : à relire et valider")}</b>`
            : cde.custom_entree_magasin
              ? `${__("entrée en magasin le")} ${frappe.datetime.str_to_user(cde.custom_entree_magasin)}${v ? ` · <a href="/app/stock-entrepots?verif_conteneur=${encodeURIComponent(v)}">${esc(cde.verification_statut || "")}</a>` : ""}`
              : `${__("validée — entrée en magasin à poser dans")} <a href="/app/stock-entrepots">Stock › Vérif. › 🚢</a>`);
        // Frais d'approche (frais_approche.py) : douane, transport, LC… dans le prix de revient du conteneur.
        const fr = cde.frais;
        const etatFrais = fr ? { estimes: __("estimés"), appliques: __("dans le stock"), a_mettre_a_jour: __("stock à mettre à jour") }[fr.statut] : "";
        etat += `<div style="margin-top:4px"><button class="btn btn-default btn-xs" data-frais="${esc(cde.name)}">💰 ${__("Frais d’approche")}</button>
          ${fr ? ` <span class="${fr.statut === "a_mettre_a_jour" ? "text-danger" : "text-muted"} small">${format_currency(fr.total, r.devise_societe, 3)} · ×${format_number(fr.coefficient || 1, null, 3)} · ${etatFrais}</span>`
            : ` <span class="text-warning small">${__("aucun frais posé")}</span>`}</div>`;
      }
      const alertes = [];
      if ((c.sans_article || []).length) alertes.push(`<div class="text-danger">${__("Sans article du catalogue")} : ${c.sans_article.map(esc).join(", ")}</div>`);
      (c.problemes || []).forEach((p) => alertes.push(`<div class="text-danger">${esc(p)}</div>`));
      if ((c.ensembles || []).length) alertes.push(`<details class="text-muted small"><summary>${__("{0} ligne(s) commandées en plusieurs articles (ensembles, cartons avec membrane, robinet…)", [c.ensembles.length])} — ${__("détail et réglage : 🔧 Régler")}</summary>${c.ensembles.map((x) => `<div>${esc(x)}</div>`).join("")}</details>`);
      if (c.sans_prix) alertes.push(`<div class="text-warning small">${c.sans_prix} ${__("ligne(s) sans prix (à 0 sur la commande)")}</div>`);
      if (c.gratuites) alertes.push(`<div class="text-muted small">🎁 ${c.gratuites} ${__("ligne(s) gratuite(s) (à 0 sur la commande)")}</div>`);
      if (c.sans_carton) alertes.push(`<div class="text-muted small">${c.sans_carton} ${__("ligne(s) sans quantité par carton : comptées sans le nombre de cartons attendu")}</div>`);
      return `<tr><td><b>${c.sans_plan ? __("Toute la liste") : `${__("Conteneur")} ${c.no}`}</b>${c.type ? `<div class="text-muted small">${esc(c.type)}</div>` : ""}</td>
        <td>${c.date ? frappe.datetime.str_to_user(c.date) : ""}</td><td class="text-right">${c.nb_lignes}</td>
        <td class="text-right">${fmt(c.montant)}</td><td class="text-right">${c.cartons || ""}</td>
        <td>${etat}${alertes.join("")}</td></tr>`;
    };
    d.fields_dict.corps.$wrapper.html(`
      <div class="text-muted small" style="margin-bottom:8px">${__("Une commande d’achat par conteneur du plan, aux quantités et prix retenus, dans le Magasin. Chaque ligne garde sa marque d’expédition et sa quantité par carton : Hedi comptera par carton. Un osmoseur (ensemble) est commandé comme sa machine — ou avec tous ses composants, au choix dans 🔧 Régler —, un pack en ses cartouches. Pas de TVA sur la commande : elle se paie en douane.")}</div>
      ${(r.hors_plan || []).length ? `<div class="alert alert-warning small">${__("Dans aucun conteneur (refaire « 🚢 Répartir en conteneurs »)")} : ${r.hors_plan.map(esc).join(", ")}</div>` : ""}
      <table class="table table-bordered table-condensed small"><thead><tr><th>${__("Conteneur")}</th><th>${__("Départ prévu")}</th>
        <th class="text-right">${__("Lignes")}</th><th class="text-right">${__("Montant")}</th><th class="text-right">${__("Cartons")}</th><th>${__("Commande d’achat")}</th></tr></thead>
        <tbody>${r.conteneurs.map(ligne).join("")}</tbody></table>`);
    d.fields_dict.corps.$wrapper.find("[data-creer]").on("click", async (e) => {
      const no = $(e.currentTarget).attr("data-creer");
      if (etrangere && !(d.get_value("taux") > 0)) { frappe.msgprint(__("Indiquez le taux de change.")); return; }
      const name = (await frappe.call({ method: API + "creer_commande_achat", args: { liste: frm.doc.name, conteneur: no, taux: d.get_value("taux") },
        freeze: true, freeze_message: __("Création de la commande d’achat…") })).message;
      frappe.show_alert({ message: `${name} ${__("créée (brouillon)")}`, indicator: "green" }, 5);
      // Puis tout de suite ses frais d'approche (proposés d'après le dernier import).
      charger().then(() => { if (window.aw_frais_approche) aw_frais_approche(name, { apres: charger }); });
    });
    d.fields_dict.corps.$wrapper.find("[data-regler]").on("click", (e) => {
      lci_regler(frm, { conteneur: cint($(e.currentTarget).attr("data-regler")), apres: charger });
    });
    d.fields_dict.corps.$wrapper.find("[data-frais]").on("click", (e) => {
      if (window.aw_frais_approche) aw_frais_approche($(e.currentTarget).attr("data-frais"), { apres: charger });
    });
  };
  const charger = () => frappe.call({ method: API + "commandes_de_la_liste", args: { liste: frm.doc.name }, freeze: true })
    .then((r) => { peindre(r.message); d.show(); });
  charger();
}


// ── Packing list du fournisseur → conteneurs (09/12/2026, lci_packing_list.py) ─────────────────────────────────────
// « Dans répartition conteneur, est-ce qu'il y a moyen d'ajuster directement par rapport à la packing list du
// fournisseur ? en utilisant l'IA » — « généralement c'est un PDF ». L'IA lit chaque page ; la marque des cartons est
// notre code article. Aperçu (rien n'est écrit), corrections, puis « Appliquer à la liste ».
function lci_packing_list(frm, apres) {
  const API = "customization_app.lci_packing_list.";
  const d0 = new frappe.ui.Dialog({
    title: __("📦 Packing list du fournisseur"),
    fields: [{ fieldtype: "HTML", fieldname: "f", options: `<label class="control-label">${__("Packing list (PDF ou Excel)")}</label>
      <input type="file" class="form-control lci-pkl-fichier" accept=".pdf,.xlsx,.xlsm,.xls,application/pdf,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet">
      <p class="text-muted small" style="margin-top:6px">${__("L’IA lit chaque page (une dizaine de secondes par page) et retrouve nos lignes par la marque des cartons, sinon par la désignation. Rien n’est écrit avant votre validation dans l’aperçu.")}</p>` }],
    primary_action_label: __("Lire"),
    primary_action: async () => {
      const f = (d0.$wrapper.find(".lci-pkl-fichier")[0] || {}).files;
      const file = f && f[0];
      if (!file) { frappe.msgprint(__("Choisissez le fichier.")); return; }
      d0.hide();
      frappe.dom.freeze(__("Envoi du fichier…"));
      let url = null;
      try {
        const fd = new FormData();
        fd.append("file", file, file.name);
        fd.append("is_private", "1");
        fd.append("doctype", frm.doc.doctype);
        fd.append("docname", frm.doc.name);
        const res = await fetch("/api/method/upload_file", { method: "POST", headers: { "X-Frappe-CSRF-Token": frappe.csrf_token }, body: fd });
        url = ((await res.json()).message || {}).file_url;
      } catch (e) { url = null; }
      if (!url) { frappe.dom.unfreeze(); frappe.msgprint(__("Échec de l’envoi du fichier.")); return; }
      $("#freeze .freeze-message p").text(__("Lecture de la packing list…"));
      try {
        const r = await frappe.call({ method: API + "lancer_lecture", args: { docname: frm.doc.name, file_url: url } });
        const lu = await lci_pl_attendre(r.message && r.message.cle);
        frappe.dom.unfreeze();
        if (lu) lci_pl_apercu(frm, lu, file.name, apres);
      } catch (e) {
        frappe.dom.unfreeze();
      }
    },
  });
  d0.show();
}

async function lci_pl_attendre(cle) {
  if (!cle) return null;
  const debut = Date.now();
  let vu = Date.now();                       // « inconnu » passager (vidage du cache) : 3 min de patience
  while (Date.now() - debut < 30 * 60 * 1000) {
    await new Promise((ok) => setTimeout(ok, 2000));
    const e = (await frappe.call({ method: "customization_app.lci_packing_list.etat_lecture", args: { cle } })).message || {};
    if (e.etat === "termine") return e.resultat;
    if (e.etat !== "inconnu") vu = Date.now();
    if (e.etat === "echec" || (e.etat === "inconnu" && Date.now() - vu > 3 * 60 * 1000)) {
      frappe.msgprint({ title: __("Lecture impossible"), indicator: "red", message: frappe.utils.escape_html(e.erreur || __("La lecture a été perdue (worker redémarré ?). Relancez-la.")) });
      return null;
    }
    const msg = e.etat === "en attente" ? __("En attente d’un worker…")
      : e.etape === "appariement" ? __("Rapprochement de {0} lignes avec la liste…", [e.total])
        : e.total ? __("Lecture par l’IA : page {0} / {1}…", [flt(e.fait) + 1, e.total]) : __("Lecture de la packing list…");
    $("#freeze .freeze-message p").text(msg);
  }
  frappe.msgprint(__("La lecture n’a pas répondu à temps."));
  return null;
}

function lci_pl_apercu(frm, lu, nom_fichier, apres) {
  const esc = frappe.utils.escape_html;
  const API = "customization_app.lci_packing_list.";
  const n = (v, p = 0) => format_number(flt(v), null, p);
  const q = (v) => format_number(flt(v), null, Math.abs(flt(v) - Math.round(flt(v))) > 1e-6 ? 2 : 0);   // pièces
  const st = { affectation: {}, reliquat: "suivant", maj_cartons: 1, a: null };
  const d = new frappe.ui.Dialog({
    title: `📦 ${__("Packing list")} — ${nom_fichier}`,
    size: "extra-large",
    fields: [{ fieldtype: "HTML", fieldname: "zone" }],
    primary_action_label: __("Appliquer à la liste"),
    primary_action: () => {
      const a = st.a || {};
      const refaites = (a.conteneurs || []).filter((c) => c.commande && c.commande.docstatus === 0).map((c) => c.commande.name);
      frappe.confirm(`${__("Appliquer la packing list à la répartition ?")}${refaites.length ? `<br>${__("Commande(s) en brouillon refaite(s) aux quantités chargées")} : <b>${refaites.map(esc).join(", ")}</b>` : ""}`, async () => {
        const r = await frappe.call({ method: API + "appliquer", freeze: true, freeze_message: __("Écriture…"),
          args: { docname: frm.doc.name, lecture: JSON.stringify(lu), affectation: JSON.stringify(st.affectation), reliquat: st.reliquat, maj_cartons: st.maj_cartons } });
        const m = r.message || {};
        const signales = (m.commandes || []).filter((c) => !c.refaite && ((c.ecarts || []).length || c.erreur));
        frappe.show_alert({ message: __("Packing list appliquée aux conteneurs {0}", [(m.conteneurs || []).map((x) => "C" + x).join(", ")]), indicator: "green" }, 7);
        if (signales.length) {
          frappe.msgprint({ title: __("Commandes à reprendre"), indicator: "orange",
            message: signales.map((c) => `<b>${esc(c.name)}</b> (C${c.no}) : ${c.erreur ? `${__("brouillon non refait")} — ${esc(c.erreur)}`
              : c.ecarts.map((e) => `${esc(e.item_code)} ${q(e.commande)} → ${q(e.chargee)}`).join(", ")}`).join("<br>")
              + `<br><span class="text-muted small">${__("La packing list est appliquée à la liste. Commande validée : rien n’y est modifié, un commentaire y signale les écarts.")}</span>` });
        }
        d.hide();
        if (apres) await apres();
      });
    },
  });
  const $z = d.fields_dict.zone.$wrapper;

  const calculer = async () => {
    const r = await frappe.call({ method: API + "apercu", args: { docname: frm.doc.name, lecture: JSON.stringify(lu),
      affectation: JSON.stringify(st.affectation), reliquat: st.reliquat } });
    st.a = r.message;
    st.affectation = Object.assign({}, st.a.affectation);
    peindre(st.a);
  };

  const options_lignes = (a, choisie) => `<option value="">${__("— ignorer —")}</option>` + (a.lignes_liste || []).map((l) =>
    `<option value="${esc(l.row)}"${l.row === choisie ? " selected" : ""}>${esc(l.item_code || "")} · ${esc((l.item_name || "").slice(0, 50))}</option>`).join("");

  const peindre = (a) => {
    const plan = a.plan || [];
    const tous = Array.from(new Set(plan.concat(Object.values(a.affectation || {})))).sort((x, y) => x - y);
    const prochain = (tous.length ? Math.max(...tous) : 0) + 1;
    const blocs = (a.conteneurs || []).map((c) => {
      const cde = c.commande;
      const choix = tous.concat([prochain]).map((no) => `<option value="${no}"${no === c.no ? " selected" : ""}>C${no}${plan.includes(no) ? "" : " (" + __("nouveau") + ")"}${(a.fixes || []).includes(no) ? " — " + __("déjà chargé") : ""}</option>`).join("");
      const lignes = c.lignes.map((l) => {
        const ec = flt(l.ecart);
        return `<tr${Math.abs(ec) > 1e-6 ? ` style="background:${ec < 0 ? "#fff7e6" : "#e6f4ff"}"` : ""}>
          <td>${esc(l.item_code || "")}<div class="text-muted" style="font-size:11px">${esc(l.item_name || "")}</div>${l.abandonnee ? `<div class="text-danger small">${__("ligne abandonnée dans la liste : elle ne sera pas commandée")}</div>` : ""}</td>
          <td class="text-right">${q(l.prevu)}</td><td class="text-right"><b>${q(l.charge)}</b></td>
          <td class="text-right ${ec < 0 ? "text-warning" : ec > 0 ? "text-primary" : "text-muted"}">${Math.abs(ec) > 1e-6 ? (ec > 0 ? "+" : "") + q(ec) : "="}</td>
          <td class="text-right">${l.cartons ? n(l.cartons) : ""}</td><td class="text-right">${l.cbm ? n(l.cbm, 3) : ""}</td></tr>`;
      }).join("");
      return `<div style="border:1px solid var(--border-color);border-radius:8px;padding:10px;margin-bottom:10px">
        <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:6px">
          <b>📦 ${esc(c.cle)}</b>${c.scelle ? `<span class="text-muted small">${__("scellé")} ${esc(c.scelle)}</span>` : ""}${c.type ? `<span class="text-muted small">${esc(c.type)}</span>` : ""}
          <span>→</span><select class="form-control input-xs lci-pkl-aff" data-cle="${esc(c.cle)}" style="width:auto;display:inline-block">${choix}</select>
          <span class="text-muted small">${c.nb_lignes_pl} ${__("ligne(s) lue(s)")} · ${n(c.cartons)} ${__("cartons")} · ${n(c.cbm, 2)} m³</span>
          ${cde ? (cde.docstatus === 0 ? `<span class="text-warning small">${__("commande")} ${esc(cde.name)} ${__("en brouillon : refaite aux quantités chargées")}</span>`
            : `<span class="${(cde.ecarts || []).length ? "text-danger" : "text-success"} small">${__("commande")} ${esc(cde.name)} ${__("validée")}${(cde.ecarts || []).length ? " : " + __("{0} écart(s), signalés sans la modifier", [cde.ecarts.length]) : " : " + __("conforme")}</span>`) : ""}
        </div>
        <table class="table table-condensed small" style="margin:0"><thead><tr><th>${__("Article")}</th><th class="text-right">${__("Prévu")}</th>
          <th class="text-right">${__("Chargé")}</th><th class="text-right">${__("Écart")}</th><th class="text-right">${__("Cartons")}</th><th class="text-right">m³</th></tr></thead>
          <tbody>${lignes || `<tr><td colspan="6" class="text-muted">${__("Aucune ligne reconnue pour ce conteneur.")}</td></tr>`}</tbody></table></div>`;
    }).join("");
    const liste = (titre, items, rendu, classe = "text-muted") => items && items.length
      ? `<div class="small ${classe}" style="margin:4px 0"><b>${titre}</b> : ${items.map(rendu).join(" · ")}</div>` : "";
    const nonReconnues = (lu.lignes || []).filter((l) => !l.row).length;
    const toutes = (a.conteneurs || []).flatMap((c) => c.lignes);
    const plus = toutes.filter((l) => flt(l.ecart) > 1e-6).length, moins = toutes.filter((l) => flt(l.ecart) < -1e-6).length;
    const vers = Array.from(new Set((a.reliquats || []).map((x) => x.vers))).sort((x, y) => x - y);
    const verdict = [
      `<b>${(a.conteneurs || []).length} ${__("conteneur(s) lu(s)")}</b>`,
      `${(lu.lignes || []).length - nonReconnues} ${__("ligne(s) reconnue(s)")}${nonReconnues ? ` · <span class="text-danger"><b>${nonReconnues} ${__("non reconnue(s)")}</b></span>` : ""}`,
      plus || moins ? `${plus ? `<span class="text-primary">${plus} ${__("en plus")}</span>` : ""}${plus && moins ? " · " : ""}${moins ? `<span class="text-warning">${moins} ${__("en moins")}</span>` : ""}`
        : `<span class="text-success">${__("tout est chargé comme prévu")}</span>`,
      vers.length ? `${__("reste → ")}${vers.map((v) => "C" + v + (v === a.nouveau ? " (" + __("conteneur de plus") + ")" : "")).join(", ")}` : "",
      (a.reductions || []).length ? `<span class="text-warning">${a.reductions.length} ${__("quantité(s) réduite(s)")}</span>` : "",
    ].filter(Boolean).join(" · ");
    const lues = (lu.lignes || []).map((l, i) => `<tr${l.row ? "" : ' style="background:#fff1f0"'}>
        <td class="text-muted">${esc(l.conteneur)}</td><td>${esc(l.marque || "")}</td><td>${esc(l.code || "")}</td>
        <td style="max-width:260px">${esc((l.designation || "").slice(0, 90))}</td><td class="text-right">${q(l.qty)}</td>
        <td><select class="form-control input-xs lci-pkl-ligne" data-i="${i}">${options_lignes(a, l.row)}</select>
          <span class="text-muted" style="font-size:10px">${esc(l.methode || (l.row ? "" : __("non reconnue")))}</span></td></tr>`).join("");
    $z.html(`
      <div style="padding:8px 12px;border-radius:8px;background:var(--subtle-fg);margin-bottom:8px">📦 ${verdict}</div>
      <div class="text-muted small" style="margin-bottom:8px">${__("La packing list fait foi pour ses conteneurs. Les autres conteneurs s’ajustent : une ligne chargée en avance en est retirée ; un reliquat suit le choix ci-dessous. Rien n’est écrit avant « Appliquer à la liste ».")}</div>
      <div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin-bottom:10px" class="small">
        <label>${__("Moins chargé que prévu")} :
          <select class="form-control input-xs lci-pkl-reliquat" style="width:auto;display:inline-block">
            <option value="suivant"${st.reliquat === "suivant" ? " selected" : ""}>${__("le reste part dans le conteneur suivant")}</option>
            <option value="reduire"${st.reliquat === "reduire" ? " selected" : ""}>${__("le fournisseur ne l’enverra pas (quantité réduite)")}</option>
          </select></label>
        <label><input type="checkbox" class="lci-pkl-cartons"${st.maj_cartons ? " checked" : ""}> ${__("reprendre les pièces par carton et le volume du carton")}</label>
      </div>
      ${blocs}
      ${liste(__("Reliquats"), a.reliquats, (x) => `${esc(x.item_code)} ${q(x.qty)} → C${x.vers}${x.vers === a.nouveau ? " (" + __("conteneur de plus") + ")" : ""}`, "text-warning")}
      ${liste(__("Quantités réduites (pas envoyées)"), a.reductions, (x) => `${esc(x.item_code)} ${q(x.qty_retenue)} → ${q(x.chargee)}`, "text-warning")}
      ${liste(__("Chargé en avance, retiré de"), a.retraits, (x) => `${esc(x.item_code)} ${q(x.qty)} ${__("de")} C${x.de}`)}
      ${liste(__("Plus que commandé (quantité retenue portée au chargé)"), a.depassements, (x) => `${esc(x.item_code)} ${q(x.qty_retenue)} → ${q(x.chargee)}`, "text-primary")}
      ${st.maj_cartons ? liste(__("Cartons mis à jour"), a.cartons, (x) => `${esc(x.item_code)} ${n(x.avant[0])} → ${n(x.apres[0])} ${__("pcs")}${flt(x.apres[1]) ? `, ${n(x.apres[1], 4)} m³` : ""}`) : ""}
      <details ${nonReconnues ? "open" : ""} style="margin-top:10px"><summary><b>${__("Lignes lues")}</b> (${(lu.lignes || []).length})${nonReconnues ? ` — <span class="text-danger">${nonReconnues} ${__("non reconnue(s) : choisissez la ligne de la liste, ou ignorez-la")}</span>` : ""}</summary>
        <div style="max-height:320px;overflow:auto"><table class="table table-condensed small"><thead><tr><th>${__("Conteneur")}</th><th>${__("Marque")}</th><th>${__("Code")}</th><th>${__("Désignation")}</th><th class="text-right">${__("Qté")}</th><th>${__("Ligne de la liste")}</th></tr></thead>
        <tbody>${lues}</tbody></table></div></details>`);
    $z.find(".lci-pkl-aff").on("change", (e) => { st.affectation[$(e.target).attr("data-cle")] = cint($(e.target).val()); calculer(); });
    $z.find(".lci-pkl-reliquat").on("change", (e) => { st.reliquat = $(e.target).val(); calculer(); });
    $z.find(".lci-pkl-cartons").on("change", (e) => { st.maj_cartons = e.target.checked ? 1 : 0; peindre(st.a); });
    $z.find(".lci-pkl-ligne").on("change", (e) => {
      const l = lu.lignes[cint($(e.target).attr("data-i"))];
      l.row = $(e.target).val() || null;
      l.methode = l.row ? __("à la main") : null;
      calculer();
    });
  };
  d.show();
  calculer();
}


// ── 🔧 Régler avant les commandes d'achat (09/12/2026, lci_reglage.py) ─────────────────────────────────────────────
// « Est-ce que le réglage avec mon ERPNext je peux le faire directement via une petite UI qui permet d'ajouter de
// nouveaux articles … et matcher un produit, par exemple AP à son bundle, ou autres trucs » — « dans liste commande
// import ? » — « vas-y ». Trois entrées : 🔧 À régler (N) en haut, 🔧 Régler d'un conteneur (🧾 Commandes d'achat),
// 🔗 Rattacher / ➕ Créer sur une ligne libre. Chaque action écrit tout de suite ; la fiche se recharge à la fermeture.
const LCI_REG = "customization_app.lci_reglage.";

function lci_regler_bouton(frm) {
  if (frm.__lci_regler_btn) { frm.__lci_regler_btn.remove(); frm.__lci_regler_btn = null; }
  const nom = frm.doc.name;
  frappe.call({ method: LCI_REG + "compter", args: { docname: nom } }).then((r) => {
    const n = cint(r && r.message);
    if (!n || frm.doc.name !== nom) return;
    frm.__lci_regler_btn = frm.add_custom_button(`🔧 ${__("À régler")} (${n})`, () => lci_regler(frm, {}));
    frm.__lci_regler_btn.removeClass("btn-default").addClass("btn-warning")
      .attr("title", __("Lignes sans article du catalogue ou articles à régler avant les commandes d’achat"));
  }).catch(() => {});
}

async function lci_regler(frm, opts = {}) {
  if (frm.is_dirty()) await frm.save();
  const esc = frappe.utils.escape_html;
  const q = (v) => format_number(flt(v), null, Math.abs(flt(v) - Math.round(flt(v))) > 1e-6 ? 2 : 0);
  const nombre = (v) => flt(String(v || "").replace(/\s/g, "").replace(",", "."));
  const st = { e: null, modifie: false, cartons_ouverts: false, ouvertes: {} };
  const titre = opts.row ? __("une ligne") : opts.conteneur ? `${__("Conteneur")} ${opts.conteneur}` : __("toute la liste");
  const d = new frappe.ui.Dialog({ title: `🔧 ${__("Régler")} — ${titre}`, size: "extra-large",
    fields: [{ fieldtype: "HTML", fieldname: "zone" }] });
  const $z = d.fields_dict.zone.$wrapper;
  d.onhide = async () => {
    if (!st.modifie) return;
    await frm.reload_doc();
    if (opts.apres) opts.apres();
  };

  const charger = async () => {
    const r = await frappe.call({ method: LCI_REG + "a_regler", freeze: true, freeze_message: __("Lecture…"),
      args: { docname: frm.doc.name, conteneur: opts.conteneur || null, row: opts.row || null } });
    st.e = r.message;
    peindre();
  };
  const appel = async (method, args, message) => {
    try {
      await frappe.call({ method: LCI_REG + method, args, freeze: true, freeze_message: message || __("Enregistrement…") });
    } catch (err) { return false; }
    st.modifie = true;
    await charger();
    return true;
  };
  const rattacher = (c, code, nom) => frappe.confirm(
    __("Rattacher la ligne #{0} « {1} » à l’article {2} ?", [c.idx, esc(c.item_name), `<b>${esc(code)}</b> ${esc(nom || "")}`]),
    () => appel("rattacher", { docname: frm.doc.name, row: c.row, item_code: code }, __("Rattachement…")));

  const carte_ligne = (c) => `
    <div class="lci-rg-carte" data-row="${esc(c.row)}">
      <div class="lci-rg-tete">
        ${c.image ? `<img class="lci-rg-img" src="${esc(c.image)}">` : `<div class="lci-rg-img lci-rg-noimg">📦</div>`}
        <div>
          <b>#${c.idx} ${esc(c.item_name)}</b>
          <span class="text-danger small">${c.inconnu ? __("article {0} introuvable", [esc(c.inconnu)]) : __("sans article du catalogue")}</span>
          ${c.item_name_traduit ? `<div class="small text-muted">🌐 ${esc(c.item_name_traduit)}</div>` : ""}
          ${c.fournisseur ? `<div class="small" style="color:#874d00">🏭 ${esc(c.fournisseur.slice(0, 180))}</div>` : ""}
          <div class="small text-muted">${__("qté")} ${q(c.qty)}${c.item_group ? ` · ${esc(c.item_group)}` : ""}</div>
        </div>
      </div>
      <div class="lci-rg-sugg">
        ${c.suggestions.length ? `<span class="small text-muted">${__("Ressemble à (à vous de juger)")} :</span>`
          + c.suggestions.map((s) => `<button class="btn btn-xs btn-default lci-rg-s" data-code="${esc(s.item_code)}" data-nom="${esc(s.item_name || "")}" title="${esc(s.item_group || "")}">
              ${s.image ? `<img src="${esc(s.image)}">` : ""}<b>${esc(s.item_code)}</b> ${esc((s.item_name || "").slice(0, 42))}
              <span class="text-muted">${Math.round(flt(s.score) * 100)} %</span></button>`).join("")
          : `<span class="small text-muted">${__("Aucun article du catalogue ne ressemble à cette ligne : créez-le.")}</span>`}
      </div>
      <div class="lci-rg-ia small"></div>
      <div class="lci-rg-actions">
        <button class="btn btn-xs btn-default" data-ia>✨ ${__("Demander à l’IA")}</button>
        <span class="lci-rg-link"></span>
        <button class="btn btn-xs btn-default" data-autre>🔗 ${__("Rattacher")}</button>
        <span class="text-muted small">${__("ou")}</span>
        <button class="btn btn-xs btn-primary" data-creer>➕ ${__("Créer l’article")}</button>
      </div>
    </div>`;

  const peindre = () => {
    const e = st.e;
    const t = (titre_, corps, n) => n ? `<h6 class="lci-rg-h">${titre_} <span class="text-muted">(${n})</span></h6>${corps}` : "";
    const verdict = e.bloquants
      ? `<div class="lci-rg-verdict ko">⛔ ${__("{0} chose(s) à régler avant de commander", [e.bloquants])}</div>`
      : `<div class="lci-rg-verdict ok">✅ ${__("Rien ne bloque la commande d’achat")}${opts.row ? "" : ` · ${e.nb_lignes} ${__("ligne(s)")}`}</div>`;
    const articles = e.articles.map((a) => `
      <div class="lci-rg-carte">
        <b>${esc(a.article)}</b> ${esc(a.item_name || "")} —
        <span class="text-danger">${a.type === "inconnu" ? __("article inconnu, en plus dans le carton") : a.type === "desactive" ? __("désactivé") : __("« Article d’achat » n’est pas coché")}</span>
        <span class="small text-muted">(${__("pour")} ${a.pour.map(esc).join(", ")})</span>
        ${a.type === "inconnu" ? `<span class="small text-muted">${__("Retirez-le ou remplacez-le : ✏️ Modifier, dans « Ce qu’on commande » ci-dessous.")}</span>`
          : `<button class="btn btn-xs btn-primary" data-article="${esc(a.article)}" data-action="${a.type === "desactive" ? "reactiver" : "achat"}">
          ${a.type === "desactive" ? __("Réactiver l’article") : __("Cocher « Article d’achat »")}</button>`}
      </div>`).join("");
    const prix = e.sans_prix.map((p) => `
      <div class="lci-rg-carte" data-row="${esc(p.row)}">
        <b>#${p.idx} ${esc(p.item_code)}</b> ${esc(p.item_name)} · ${__("qté")} ${q(p.qty)} — <span class="text-warning">${__("sans prix : à 0 sur la commande")}</span>
        ${p.observation ? `<div class="small text-muted">💬 ${esc(p.observation)}</div>` : ""}
        <div class="lci-rg-actions">
          <input type="text" inputmode="decimal" class="form-control input-xs lci-rg-prix" placeholder="${__("prix")} ${esc(frm.doc.devise || "")}">
          <button class="btn btn-xs btn-default" data-prix>${__("Enregistrer le prix")}</button>
          <button class="btn btn-xs btn-default" data-gratuit>🎁 ${__("Gratuite (remplacement, échantillon)")}</button>
          <button class="btn btn-xs btn-default" data-abandon>🗑 ${__("Abandonner la ligne")}</button>
        </div>
      </div>`).join("");
    const ORIG = { machine: __("la machine"), ensemble: __("de l’ensemble"), sur_mesure: __("sur mesure"), article: __("l’article"),
      en_plus: __("en plus dans le carton"), les_deux: __("ensemble + en plus (une seule)") };
    const dev = esc(frm.doc.devise || "");
    const pu = (v) => format_number(flt(v), null, 3);
    const VAL = { "Machine seule": "machine", "Tous les composants": "composants", "Sur mesure": "sur_mesure" };
    const resume = (c) => c.lignes.map((l) => `${Math.abs(flt(l.qty) - 1) > 1e-6 ? q(l.qty) + " × " : ""}${esc(l.item_code)}`).join(" + ");
    const carte_cmd = (c) => {
      const ens = c.ensemble;
      const choix = ens ? `<div class="lci-rg-choix"><span class="text-muted">${__("L’ensemble {0} se commande", [esc(ens.code)])} :</span>
        ${ens.options.map((o) => `<label><input type="radio" name="lci-rg-ens-${esc(c.row)}" data-ens="${esc(ens.code)}" data-cmd-row="${esc(c.row)}" value="${esc(o)}"${ens.effectif === VAL[o] ? " checked" : ""}>
          ${VAL[o] === "machine" ? `${__("la machine seule")} <b>${esc(ens.machine)}</b>` : VAL[o] === "composants" ? __("avec tout l’ensemble") : __("sur mesure")}</label>`).join("")}
        ${ens.choix ? "" : `<span class="text-muted">(${__("par défaut")})</span>`}
        <span class="text-muted small">— ${__("mémorisé sur l’ensemble : toutes les listes")}</span></div>` : "";
      const corps = c.lignes.map((l) => `<tr><td><b>${esc(l.item_code)}</b> <span class="text-muted">${esc((l.item_name || "").slice(0, 50))}</span></td>
          <td class="text-right">${q(l.qty)}</td><td><span class="lci-rg-orig o-${l.origine}">${ORIG[l.origine] || ""}</span></td>
          <td class="text-right">${c.gratuit ? "—" : pu(l.prix)}</td><td class="text-right">${q(l.total)}</td></tr>`).join("");
      const hors = ens && ens.hors_commande.length ? `<div class="small text-muted">📦 ${__("Pas commandés — pris dans le stock quand on vend {0}", [esc(ens.code)])} :
        ${ens.hors_commande.map((x) => `${q(x.qty)} × ${esc(x.item_code)}`).join(" + ")}</div>` : "";
      const poids = c.sans_poids.length ? `<div class="small text-warning">⚠ ${__("Sans prix d’achat connu : {0} — le prix de la ligne est partagé à parts égales.", [c.sans_poids.map(esc).join(", ")])}</div>` : "";
      const alertes = c.alertes.map((a) => `<div class="lci-rg-alerte">⚠ ${a.genre === "double"
        ? __("Deux « {0} » dans le carton : {1} (de l’ensemble) et {2} (en plus). S’il n’y en a qu’une, ✏️ Modifier et retirez l’autre.", [esc(a.groupe), esc(a.ensemble), esc(a.en_plus)])
        : __("Le carton apporte {0}, mais l’ensemble vendu prend {1} dans le stock : si c’est {0} qui va dedans, corrigez l’ensemble {2}.", [esc(a.en_plus), esc(a.ensemble), esc(c.item_code)])}</div>`).join("");
      const ouverte = st.ouvertes[c.row] !== undefined ? st.ouvertes[c.row] : (c.alertes.length > 0 || !!opts.row);
      return `<details class="lci-rg-carte lci-rg-cmdc" data-cmd="${esc(c.row)}"${ouverte ? " open" : ""}>
        <summary><b>#${c.idx} ${esc(c.item_code)}</b> · ${q(c.qty)} ${__("u.")} ${c.alertes.length ? "⚠" : ""}
          <span class="lci-rg-res">= ${resume(c)}</span></summary>
        <div class="small text-muted">${esc((c.item_name || "").slice(0, 120))} · ${c.gratuit ? "🎁 " + __("gratuite") : `${pu(c.rate)} ${dev} ${__("l’unité")}`}
          ${c.qte_par_carton ? ` · ${__("un carton = {0} unités", [q(c.qte_par_carton)])}` : ""}</div>
        ${choix}
        <table class="table table-condensed small lci-rg-cmd"><thead><tr><th>${__("Pour 1 unité, la commande d’achat reçoit")}</th><th class="text-right">${__("qté")}</th>
          <th>${__("d’où")}</th><th class="text-right">${__("prix réparti")} ${dev}</th><th class="text-right">${__("total")}</th></tr></thead><tbody>${corps}</tbody></table>
        ${hors}${poids}${alertes}
        <button class="btn btn-xs btn-default" data-modifier="${esc(c.row)}">✏️ ${__("Modifier ce qu’il y a dans le carton")}</button>
      </details>`;
    };
    const commande = e.commande.length ? `
      <div class="small text-muted" style="margin-bottom:6px">${__("Chaque article ci-dessous devient une ligne de la commande d’achat : mêmes cartons, même marque ; le prix de la ligne de la liste est réparti au prorata de leur dernier prix d’achat. « L’ensemble » vaut pour toutes les listes ; « en plus dans le carton » pour cette liste seulement.")}</div>
      ${e.commande.map(carte_cmd).join("")}` : "";
    const cartons = e.cartons.length && !opts.row ? `
      <details class="lci-rg-cartons"${st.cartons_ouverts ? " open" : ""}><summary><b>${__("Facultatif — pièces par carton")}</b>
        <span class="text-muted">(${e.cartons.length} ${__("ligne(s) sans")})</span></summary>
        <div class="small text-muted" style="margin:4px 0">${__("Sans elles, Hedi compte les pièces sans savoir combien de cartons attendre. La packing list du fournisseur (🚢 Répartir en conteneurs › 📦) les remplit aussi.")}</div>
        <div style="max-height:300px;overflow:auto"><table class="table table-condensed small"><thead><tr><th>#</th><th>${__("Article")}</th>
          <th>${__("Pièces / carton")}</th><th>${__("m³ / carton")}</th></tr></thead><tbody>${e.cartons.map((c) => `
          <tr data-row="${esc(c.row)}"><td>${c.idx}</td><td><b>${esc(c.item_code)}</b> ${esc((c.item_name || "").slice(0, 60))}</td>
            <td><input class="form-control input-xs" data-qpc inputmode="decimal" style="width:90px"></td>
            <td><input class="form-control input-xs" data-vc inputmode="decimal" style="width:90px" value="${c.volume_carton_m3 ? c.volume_carton_m3 : ""}"></td></tr>`).join("")}
        </tbody></table></div>
        <button class="btn btn-xs btn-primary" data-cartons>${__("Enregistrer les cartons saisis")}</button></details>` : "";
    $z.html(`
      <style>
        .lci-rg-verdict { padding:8px 12px; border-radius:8px; margin-bottom:10px; font-weight:600; }
        .lci-rg-verdict.ko { background:#fff1f0; color:#a8071a; } .lci-rg-verdict.ok { background:#f6ffed; color:#237804; }
        .lci-rg-h { margin:14px 0 6px; font-weight:700; }
        .lci-rg-carte { border:1px solid var(--border-color); border-radius:8px; padding:8px 10px; margin-bottom:8px; }
        .lci-rg-tete { display:flex; gap:10px; align-items:flex-start; }
        .lci-rg-img { width:48px; height:48px; object-fit:contain; border-radius:6px; background:#fafafa; flex:none; }
        .lci-rg-noimg { display:flex; align-items:center; justify-content:center; font-size:20px; }
        .lci-rg-sugg { margin:6px 0 2px; display:flex; flex-wrap:wrap; gap:4px; align-items:center; }
        .lci-rg-s img { width:18px; height:18px; object-fit:contain; margin-right:3px; vertical-align:middle; }
        .lci-rg-actions { display:flex; gap:6px; align-items:center; flex-wrap:wrap; margin-top:6px; }
        .lci-rg-link { display:inline-block; width:260px; } .lci-rg-link .form-group { margin:0; }
        .lci-rg-link .control-label { display:none; }
        .lci-rg-prix { width:110px; display:inline-block; }
        .lci-rg-cmdc > summary { cursor:pointer; } .lci-rg-res { color:var(--text-muted); font-size:12px; }
        .lci-rg-choix { margin:6px 0; display:flex; flex-wrap:wrap; gap:4px 14px; align-items:center; font-size:12px; }
        .lci-rg-choix label { margin:0; font-weight:normal; }
        .lci-rg-cmd { margin:6px 0; } .lci-rg-orig { padding:1px 6px; border-radius:8px; background:#f0f0f0; white-space:nowrap; }
        .lci-rg-orig.o-en_plus { background:#e6f4ff; color:#0958d9; } .lci-rg-orig.o-les_deux { background:#f9f0ff; color:#531dab; }
        .lci-rg-orig.o-machine { background:#f6ffed; color:#237804; }
        .lci-rg-alerte { margin:4px 0; padding:4px 8px; border-radius:6px; background:#fffbe6; color:#874d00; font-size:12px; }
      </style>
      ${verdict}
      ${t(__("Lignes sans article du catalogue"), e.sans_article.map(carte_ligne).join(""), e.sans_article.length)}
      ${t(__("Articles à régler"), articles, e.articles.length)}
      ${t(__("Lignes sans prix"), prix, e.sans_prix.length)}
      ${t(__("Ce qu’on commande : ensembles et cartons à plusieurs articles"), commande, e.commande.length)}
      ${cartons}`);

    // lignes sans article
    $z.find(".lci-rg-carte[data-row]").each((_i, el) => {
      const $c = $(el);
      const c = e.sans_article.find((x) => x.row === $c.attr("data-row"));
      if (!c) return;
      const ctl = frappe.ui.form.make_control({
        df: { fieldtype: "Link", options: "Item", fieldname: "autre", placeholder: __("Autre article du catalogue…"),
              get_query: () => ({ filters: { disabled: 0 } }) },
        parent: $c.find(".lci-rg-link"), render_input: true,
      });
      $c.find(".lci-rg-s").on("click", (ev) => rattacher(c, $(ev.currentTarget).attr("data-code"), $(ev.currentTarget).attr("data-nom")));
      $c.find("[data-autre]").on("click", () => {
        const code = ctl.get_value();
        if (!code) { frappe.show_alert({ message: __("Choisissez l’article dans le champ à gauche."), indicator: "orange" }); return; }
        rattacher(c, code, "");
      });
      $c.find("[data-ia]").on("click", async () => {
        const $ia = $c.find(".lci-rg-ia").html(`<span class="text-muted">${__("L’IA compare la ligne au catalogue…")}</span>`);
        try {
          const r = (await frappe.call({ method: LCI_REG + "suggerer_ia", args: { docname: frm.doc.name, row: c.row } })).message || {};
          $ia.html(r.item_code
            ? `🤖 <b>${esc(r.item_code)}</b> ${esc(r.item_name || "")} <span class="text-muted">— ${esc(r.raison || "")}</span>
               <button class="btn btn-xs btn-default" data-ia-ok>${__("Rattacher à celui-ci")}</button>`
            : `🤖 <span class="text-muted">${esc(r.raison || __("Aucun article identique."))}</span>`);
          $ia.find("[data-ia-ok]").on("click", () => rattacher(c, r.item_code, r.item_name));
        } catch (err) { $ia.html(""); }
      });
      $c.find("[data-creer]").on("click", () => lci_regler_creer(frm, c, async () => { st.modifie = true; await charger(); }));
    });
    // articles
    $z.find("[data-article]").on("click", (ev) => {
      const $b = $(ev.currentTarget);
      appel("regler_article", { item_code: $b.attr("data-article"), action: $b.attr("data-action") });
    });
    // prix
    $z.find("[data-prix],[data-gratuit],[data-abandon]").on("click", (ev) => {
      const $b = $(ev.currentTarget), $c = $b.closest(".lci-rg-carte"), row = $c.attr("data-row");
      if ($b.is("[data-prix]")) {
        const p = nombre($c.find(".lci-rg-prix").val());
        if (p <= 0) { frappe.show_alert({ message: __("Indiquez le prix."), indicator: "orange" }); return; }
        appel("regler_prix", { docname: frm.doc.name, row, prix: p });
      } else if ($b.is("[data-gratuit]")) {
        appel("regler_prix", { docname: frm.doc.name, row, gratuit: 1 });
      } else {
        frappe.confirm(__("Abandonner cette ligne ? Elle ne sera pas commandée."), () => appel("regler_prix", { docname: frm.doc.name, row, abandonner: 1 }));
      }
    });
    // ce qu'on commande
    const carte_de = (row) => e.commande.find((x) => x.row === row);
    const modifier = (c, sur_mesure) => lci_regler_carton(frm, c, sur_mesure, async () => { st.modifie = true; await charger(); }, peindre);
    $z.find(".lci-rg-cmdc").on("toggle", (ev) => { st.ouvertes[$(ev.currentTarget).attr("data-cmd")] = ev.currentTarget.open; });
    $z.find("[data-ens]").on("change", (ev) => {
      const $r = $(ev.currentTarget), c = carte_de($r.attr("data-cmd-row"));
      if ($r.val() === "Sur mesure" && !(c.ensemble.sur_mesure || []).length) { modifier(c, true); return; }
      appel("choix_ensemble", { code: $r.attr("data-ens"), choix: $r.val() });
    });
    $z.find("[data-modifier]").on("click", (ev) => modifier(carte_de($(ev.currentTarget).attr("data-modifier")), false));
    // cartons
    $z.find(".lci-rg-cartons").on("toggle", (ev) => { st.cartons_ouverts = ev.currentTarget.open; });
    $z.find("[data-cartons]").on("click", () => {
      const valeurs = [];
      $z.find(".lci-rg-cartons tr[data-row]").each((_i, el) => {
        const $tr = $(el), qpc = nombre($tr.find("[data-qpc]").val()), vc = nombre($tr.find("[data-vc]").val());
        if (qpc > 0) valeurs.push({ row: $tr.attr("data-row"), qty_par_carton: qpc, volume_carton_m3: vc });
      });
      if (!valeurs.length) { frappe.show_alert({ message: __("Aucune quantité par carton saisie."), indicator: "orange" }); return; }
      appel("regler_cartons", { docname: frm.doc.name, valeurs: JSON.stringify(valeurs) });
    });
  };

  d.show();
  await charger();
}

// Ce qu'il y a dans le carton d'une ligne : la composition « sur mesure » de son ensemble (toutes les listes) et ce que
// le fournisseur met en plus (additionnels de la ligne, cette liste) — lci_reglage.modifier_composition.
function lci_regler_carton(frm, c, sur_mesure, fait, annule) {
  const esc = frappe.utils.escape_html;
  const ens = c.ensemble;
  const base = !ens ? [] : ens.effectif === "sur_mesure" ? ens.sur_mesure
    : ens.effectif === "machine" ? [{ item_code: ens.machine, qty: 1 }] : ens.composants;
  const lire = (rows) => (rows || []).filter((x) => x.item_code && flt(x.qty) > 0).map((x) => ({ item_code: x.item_code, qty: flt(x.qty) }));
  const colonnes = [
    { fieldtype: "Link", fieldname: "item_code", label: __("Article"), options: "Item", in_list_view: 1, columns: 7,
      get_query: () => ({ filters: { disabled: 0, is_stock_item: 1 } }) },
    { fieldtype: "Float", fieldname: "qty", label: __("Qté pour 1 unité"), in_list_view: 1, columns: 3 },
  ];
  const fields = [{ fieldtype: "HTML", fieldname: "intro", options: `<div class="small text-muted">${__("Ligne #{0} · {1} unités. Une ligne de la commande d’achat par article, dans les mêmes cartons.", [c.idx, format_number(c.qty, null, 0)])}</div>` }];
  if (ens) {
    fields.push({ fieldtype: "Table", fieldname: "ensemble", label: __("L’ensemble {0} à l’import — vaut pour TOUTES les listes", [ens.code]),
      in_place_edit: true, data: base.map((x) => ({ item_code: x.item_code, qty: flt(x.qty) })), fields: colonnes });
    fields.push({ fieldtype: "HTML", fieldname: "ens_note", options: `<div class="small text-muted" style="margin:-8px 0 10px">${__("Le modifier le passe « sur mesure ». Composition vendue (la fiche de l’ensemble) : {0}. Elle ne change pas.", [ens.composants.map((x) => `${format_number(x.qty, null, 0)} × ${esc(x.item_code)}`).join(" + ")])}</div>` });
  }
  fields.push({ fieldtype: "Table", fieldname: "adds", label: __("En plus dans le carton — cette liste seulement"),
    in_place_edit: true, data: c.adds.map((x) => ({ item_code: x.item_code, qty: flt(x.qty) })), fields: colonnes });
  let enregistre = false;
  const d = new frappe.ui.Dialog({
    title: `✏️ ${c.item_code} — ${__("ce qu’il y a dans le carton")}`, size: "large", fields,
    primary_action_label: __("Enregistrer"),
    primary_action: async (v) => {
      const args = { docname: frm.doc.name, row: c.row };
      if (ens) {
        const voulu = lire(v.ensemble);
        if (sur_mesure || JSON.stringify(voulu) !== JSON.stringify(lire(base))) {
          if (!voulu.length) { frappe.msgprint(__("L’ensemble ne peut pas être vide : mettez au moins la machine.")); return; }
          args.ensemble = JSON.stringify(voulu);
        }
      }
      const adds = lire(v.adds);
      if (JSON.stringify(adds) !== JSON.stringify(lire(c.adds))) args.additionnels = JSON.stringify(adds);
      if (!args.ensemble && !args.additionnels) { d.hide(); return; }
      try {
        await frappe.call({ method: LCI_REG + "modifier_composition", args, freeze: true, freeze_message: __("Enregistrement…") });
      } catch (err) { return; }
      enregistre = true;
      d.hide();
      await fait();
    },
  });
  d.onhide = () => { if (!enregistre && annule) annule(); };
  d.show();
}

// Nouvel article pour une ligne libre : simple (réglages copiés d'un article de référence) ou variante d'un modèle.
function lci_regler_creer(frm, c, fait) {
  const esc = frappe.utils.escape_html;
  let code_auto = "";
  // ligne sans groupe : celui de l'article qui lui ressemble le plus (le code se propose tout de suite)
  const groupe0 = c.item_group || ((c.suggestions || [])[0] || {}).item_group || "";
  const ligne = (frm.doc.articles || []).find((r) => r.name === c.row) || {};
  const d = new frappe.ui.Dialog({
    title: `➕ ${__("Nouvel article pour la ligne")} #${c.idx}`,
    fields: [
      { fieldtype: "Select", fieldname: "sorte", label: __("Sorte"), default: "simple",
        options: [{ label: __("Article simple"), value: "simple" }, { label: __("Variante d’un modèle (osmoseur, adoucisseur…)"), value: "variante" }] },
      { fieldtype: "Data", fieldname: "item_name", label: __("Désignation (français)"), default: c.item_name },
      { fieldtype: "Link", fieldname: "item_group", label: __("Groupe d’article"), options: "Item Group", default: groupe0,
        depends_on: "eval:doc.sorte=='simple'", get_query: () => ({ filters: { is_group: 0 } }), onchange: () => proposer() },
      { fieldtype: "Data", fieldname: "item_code", label: __("Code article"), depends_on: "eval:doc.sorte=='simple'",
        description: __("Proposé dans le style du groupe : corrigez-le si besoin.") },
      { fieldtype: "Column Break" },
      { fieldtype: "Link", fieldname: "stock_uom", label: __("Unité de stock"), options: "UOM", default: c.uom,
        depends_on: "eval:doc.sorte=='simple'" },
      { fieldtype: "Link", fieldname: "reference", label: __("Reprendre la TVA et le magasin de"), options: "Item",
        depends_on: "eval:doc.sorte=='simple'", onchange: () => infos_reference() },
      { fieldtype: "HTML", fieldname: "ref_html", depends_on: "eval:doc.sorte=='simple'" },
      { fieldtype: "Link", fieldname: "modele", label: __("Modèle"), options: "Item", depends_on: "eval:doc.sorte=='variante'",
        get_query: () => ({ filters: { has_variants: 1, disabled: 0 } }), onchange: () => attributs() },
      { fieldtype: "HTML", fieldname: "attrs", depends_on: "eval:doc.sorte=='variante'" },
      { fieldtype: "Section Break" },
      { fieldtype: "Link", fieldname: "brand", label: __("Marque"), options: "Brand" },
      { fieldtype: "Column Break" },
      { fieldtype: "Button", fieldname: "ia_desc", label: `✨ ${__("Rédiger la description avec l’IA")}`, click: () => rediger() },
      { fieldtype: "Section Break" },
      { fieldtype: "Text Editor", fieldname: "description", label: __("Description"), default: ligne.description || "",
        description: __("Celle de la ligne au départ. « ✨ » la rédige comme les fiches du catalogue : la photo lue par l’IA, la fiche technique cherchée sur internet (1 à 2 min).") },
      { fieldtype: "HTML", fieldname: "desc_sources" },
      { fieldtype: "HTML", fieldname: "note", options: `<div class="small text-muted">${__("Repris de la ligne : photo, volume. L’article est « d’achat » et de stock ; il n’est PAS mis sur le site (à cocher sur sa fiche quand elle est prête) — ses textes du site (courte, longue, SEO) seront rédigés par le même outil à la mise en ligne. La ligne est rattachée tout de suite.")}</div>` },
    ],
    primary_action_label: __("Créer et rattacher"),
    primary_action: async (v) => {
      const args = { docname: frm.doc.name, row: c.row, item_name: v.item_name, brand: v.brand || null,
        description: v.description || null };
      if (v.sorte === "variante") {
        if (!v.modele) { frappe.msgprint(__("Choisissez le modèle.")); return; }
        const attrs = {};
        d.fields_dict.attrs.$wrapper.find("[data-attr]").each((_i, el) => { attrs[$(el).attr("data-attr")] = $(el).val(); });
        Object.assign(args, { modele: v.modele, attributs: JSON.stringify(attrs) });
      } else {
        if (!v.item_group || !v.item_code) { frappe.msgprint(__("Indiquez le groupe et le code.")); return; }
        Object.assign(args, { item_code: v.item_code, item_group: v.item_group, stock_uom: v.stock_uom, reference: v.reference });
      }
      try {
        const r = (await frappe.call({ method: LCI_REG + "creer_article", args, freeze: true, freeze_message: __("Création de l’article…") })).message;
        frappe.show_alert({ message: __("Article {0} créé et rattaché à la ligne #{1}", [r.item_code, c.idx]), indicator: "green" }, 6);
        d.hide();
        await fait();
      } catch (err) { /* message du serveur déjà affiché */ }
    },
  });
  async function proposer() {
    const g = d.get_value("item_group");
    if (!g) return;
    const r = (await frappe.call({ method: LCI_REG + "proposer_code", args: { item_group: g, designation: d.get_value("item_name") || c.item_name } })).message || {};
    const actuel = d.get_value("item_code");
    if (r.code && (!actuel || actuel === code_auto)) { code_auto = r.code; d.set_value("item_code", r.code); }
    if (r.reference && !d.get_value("reference")) d.set_value("reference", r.reference);
  }
  async function rediger() {
    const ETAPES = { "en attente": __("En attente d’un worker…"), photo: `📷 ${__("L’IA lit la photo de la ligne…")}`,
      internet: `🌐 ${__("Recherche de la fiche technique sur internet…")}`, redaction: `✍️ ${__("Rédaction de la description…")}` };
    let cle;
    try {
      cle = ((await frappe.call({ method: LCI_REG + "rediger_description", args: { docname: frm.doc.name, row: c.row,
        item_name: d.get_value("item_name"), item_group: d.get_value("item_group") || "", brand: d.get_value("brand") || null,
        reference: d.get_value("reference") || d.get_value("modele") || null } })).message || {}).cle;
    } catch (err) { return; }
    if (!cle) return;
    frappe.dom.freeze(ETAPES["en attente"]);
    let e = {};
    try {
      // « inconnu » : la clé de suivi a pu être effacée un instant (vidage du cache) ; la tâche la réécrit à l'étape
      // suivante — on n'abandonne qu'au bout de 3 min sans nouvelles.
      const debut = Date.now();
      let vu = Date.now();
      while (Date.now() - debut < 10 * 60 * 1000) {
        await new Promise((ok) => setTimeout(ok, 2000));
        e = (await frappe.call({ method: LCI_REG + "etat_description", args: { cle } })).message || {};
        if (["termine", "echec"].includes(e.etat)) break;
        if (e.etat !== "inconnu") vu = Date.now();
        else if (Date.now() - vu > 3 * 60 * 1000) break;
        $("#freeze .freeze-message p").text(ETAPES[e.etape] || ETAPES[e.etat] || ETAPES["en attente"]);
      }
    } finally { frappe.dom.unfreeze(); }
    if (e.etat !== "termine") {
      frappe.msgprint({ title: __("Description non rédigée"), indicator: "red",
        message: esc(e.erreur || __("La rédaction a été perdue ou n’a pas répondu à temps : réessayez.")) });
      return;
    }
    const r = e.resultat || {};
    d.set_value("description", r.description || "");
    if (r.marque && !d.get_value("brand")) d.set_value("brand", r.marque);
    const sources = (r.sources || []).map((u) => { let h = u; try { h = new URL(u).hostname.replace(/^www\./, ""); } catch (x) { /* adresse brute */ }
      return `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(h)}</a>`; }).join(" · ");
    d.fields_dict.desc_sources.$wrapper.html(`<div class="small text-muted" style="margin-top:-8px">
      ${r.photo ? "📷 " + __("photo lue") : "📷 " + __("pas de photo")} · ${r.internet ? "🌐 " + __("fiche trouvée sur internet") : "🌐 " + __("rien trouvé sur internet")}
      ${sources ? `<br>${__("Sources")} : ${sources}` : ""}<br>${__("Relisez : c’est le produit de la ligne qui compte.")}</div>`);
    frappe.show_alert({ message: __("Description rédigée : relisez-la avant de créer l’article."), indicator: "green" });
  }
  async function infos_reference() {
    const code = d.get_value("reference");
    const $h = d.fields_dict.ref_html.$wrapper;
    if (!code) { $h.html(""); return; }
    const r = (await frappe.call({ method: LCI_REG + "reference_infos", args: { item_code: code } })).message;
    $h.html(r ? `<div class="small text-muted" style="margin-top:-6px">${__("TVA")} : <b>${esc(r.tva || "—")}</b> · ${__("magasin")} : <b>${esc(r.magasin || "—")}</b> · ${__("unité")} ${esc(r.stock_uom || "")}</div>` : "");
  }
  async function attributs() {
    const m = d.get_value("modele");
    const $h = d.fields_dict.attrs.$wrapper;
    if (!m) { $h.html(""); return; }
    const r = (await frappe.call({ method: LCI_REG + "attributs_modele", args: { modele: m } })).message;
    $h.html(`<div class="small text-muted" style="margin-bottom:4px">${__("Le code de la variante est donné par ERPNext (comme « Créer une variante » sur la fiche du modèle).")}</div>`
      + r.attributs.map((a) => `<div class="form-group"><label class="control-label">${esc(a.attribute)}</label>
        ${a.numeric ? `<input class="form-control" type="number" data-attr="${esc(a.attribute)}" min="${a.from}" max="${a.to}" step="${a.increment || "any"}">`
          : `<select class="form-control" data-attr="${esc(a.attribute)}"><option value=""></option>${a.valeurs.map((x) => `<option>${esc(x)}</option>`).join("")}</select>`}</div>`).join(""));
  }
  d.show();
  if (groupe0) proposer();
}
