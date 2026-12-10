/** Plafond sur dette livrée : état actuel et hypothèse de nouvelle livraison à crédit. */
(function () {
  const API = "customization_app.plafond_commandes.etat_commande";
  const CLASS = "so-plafond-livre";
  const esc = (x) => frappe.utils.escape_html(x == null ? "" : String(x));
  const montant = (x) => format_currency(Number(x) || 0, "TND", 3);
  let styleConditions;

  function chargerStyleConditions() {
    if (!styleConditions) {
      styleConditions = new Promise((resolve) => {
        const lien = document.createElement("link");
        lien.rel = "stylesheet";
        lien.href = "/assets/customization_app/css/sales_order_payment_terms.css?v=profils-20261210";
        lien.onload = () => resolve(true);
        lien.onerror = () => { lien.remove(); styleConditions = null; resolve(false); };
        document.head.appendChild(lien);
      });
    }
    return styleConditions;
  }

  function choixCondition(frm, disponibles, heritee) {
    const nom = "custom_condition_paiement_commande";
    const field = frm.fields_dict[nom], $input = field?.$input;
    if (!$input?.length) return;
    const $zone = $input.parent();
    const ancien = $zone.children(".so-choix-condition");
    if (!disponibles || frm.doc.docstatus !== 0 || $input.prop("disabled") || field.get_status() !== "Write") {
      ancien.remove();
      $zone.removeClass("so-choix-actif");
      return;
    }
    const choix = [{nom:"", description:heritee || "Appliquer l’accord du client."}, ...disponibles];
    const valeur = frm.doc[nom] || "";
    const cle = JSON.stringify([frm.doc.customer, valeur, choix]);
    if (ancien.data("cle") === cle) return;
    ancien.remove();
    const courant = choix.find(p => p.nom === valeur);
    const menu = $('<details class="so-choix-condition" hidden></details>').data("cle", cle).appendTo($zone);
    const titre = $('<summary></summary>').attr("aria-label", "Condition particulière à cette commande").appendTo(menu);
    $("<span>").text(courant?.libelle || valeur || "Utiliser l’accord du client").appendTo(titre);
    $("<small>").append($("<em>").text(courant?.description || "")).appendTo(titre);
    const liste = $('<div class="so-choix-options" role="group" aria-label="Conditions disponibles"></div>').appendTo(menu);
    choix.forEach(p => {
      const bouton = $('<button type="button"></button>').attr("aria-pressed", p.nom === valeur ? "true" : "false").appendTo(liste);
      $("<span>").text(p.libelle || p.nom || "Utiliser l’accord du client").appendTo(bouton);
      $("<small>").append($("<em>").text(p.description)).appendTo(bouton);
      bouton.on("click", () => {
        menu.prop("open", false);
        titre.trigger("focus");
        frm.set_value(nom, p.nom);
        titre.children("span").text(p.libelle || p.nom || "Utiliser l’accord du client");
        titre.find("small em").text(p.description);
      });
    });
    menu.on("focusout", e => {
      if (!menu[0].contains(e.relatedTarget)) menu.prop("open", false);
    }).on("keydown", e => {
      if (e.key === "Escape") { menu.prop("open", false); titre.trigger("focus"); e.preventDefault(); }
      if (!["ArrowDown", "ArrowUp"].includes(e.key)) return;
      e.preventDefault();
      menu.prop("open", true);
      const boutons = liste.children("button");
      const i = boutons.index(e.target);
      boutons.eq(i < 0 ? (e.key === "ArrowDown" ? 0 : -1) : (i + (e.key === "ArrowDown" ? 1 : -1) + boutons.length) % boutons.length).trigger("focus");
    });
    // Le script peut être actualisé avant les styles d'un onglet déjà ouvert.
    // Garder le sélecteur natif tant que la liste enrichie ne peut pas être mise en forme.
    chargerStyleConditions().then(charge => {
      if (!menu[0].isConnected) return;
      if (!charge) { menu.remove(); $zone.removeClass("so-choix-actif"); return; }
      menu.prop("hidden", false);
      $zone.addClass("so-choix-actif");
    });
  }

  function panneau(frm) {
    let $p = frm.layout.wrapper.find("." + CLASS);
    if ($p.length) return $p;
    $p = $(`<div class="${CLASS} frappe-control" aria-live="polite" style="display:none;margin:12px 0;padding:12px;border:1px solid var(--border-color);border-radius:8px"></div>`);
    const field = frm.fields_dict.custom_condition_paiement_commande || frm.fields_dict.payment_terms_template;
    if (field && field.wrapper) $p.insertAfter(field.wrapper);
    else frm.layout.wrapper.prepend($p);
    return $p;
  }

  function estAramex(frm) {
    return frm.doc.payment_terms_template === "Livraison Aramex" || frm.__conditions_aramex;
  }

  async function chargerConditions(frm, seq) {
    if (frm.doc.docstatus !== 0 || estAramex(frm)) { choixCondition(frm, null); return; }
    const client = frm.doc.customer || "";
    let catalogue = frm.__catalogue_conditions;
    if (!catalogue || catalogue.client !== client) {
      catalogue = {client, promesse: frappe.call({
        method: "customization_app.profils_paiement.conditions_vente", args: {customer: client}, freeze: false,
      }).then(r => {
        if (!Array.isArray(r.message)) throw new Error("Profils indisponibles");
        return r.message;
      })};
      frm.__catalogue_conditions = catalogue;
    }
    try {
      const profils = await catalogue.promesse;
      if (seq !== frm.__plafond_seq || client !== (frm.doc.customer || "")) return;
      choixCondition(frm, estAramex(frm) ? null : profils, frm.__condition_heritee);
    } catch {
      if (frm.__catalogue_conditions === catalogue) delete frm.__catalogue_conditions;
      // Le champ natif reste disponible si la lecture du catalogue échoue.
    }
  }

  async function actualiser(frm) {
    const $p = panneau(frm);
    const seq = (frm.__plafond_seq || 0) + 1;
    frm.__plafond_seq = seq;
    const client = frm.doc.customer;
    if (frm.__conditions_client !== client) frm.__condition_heritee = "";
    if (frm.__conditions_modele !== frm.doc.payment_terms_template) frm.__conditions_aramex = false;
    frm.__conditions_modele = frm.doc.payment_terms_template;
    if (frm.fields_dict.custom_condition_paiement_commande) {
      frm.toggle_display("custom_condition_paiement_commande", !estAramex(frm));
    }
    if (frm.__conditions_client !== client || frm.doc.docstatus !== 0) choixCondition(frm, null);
    frm.__conditions_client = client;
    const conditionsChargees = chargerConditions(frm, seq);
    if (!client || Number(frm.doc.docstatus || 0) === 2) { $p.hide().empty(); return conditionsChargees; }
    $p.show().html('<span class="text-muted">Vérification du plafond de dette livrée…</span>');
    try {
      const args = { customer: client, montant_commande: frm.doc.docstatus === 1 ? 0 : Math.max(0, Number(frm.doc.base_grand_total) || 0) };
      args.condition = frm.doc.custom_condition_paiement_commande || "";
      args.modele = frm.doc.payment_terms_template || "";
      if (!frm.is_new()) args.commande = frm.doc.name;
      const response = await frappe.call({ method: API, args, freeze: false });
      if (seq !== frm.__plafond_seq || client !== frm.doc.customer) return;
      const r = response.message || {};
      const aramex = r.aramex || frm.doc.payment_terms_template === "Livraison Aramex";
      frm.__conditions_aramex = aramex;
      frm.__condition_heritee = r.condition_paiement;
      if (aramex || Array.isArray(r.conditions_disponibles)) {
        choixCondition(frm, aramex ? null : r.conditions_disponibles, r.condition_paiement);
      } else chargerConditions(frm, seq);
      if (frm.fields_dict.custom_condition_paiement_commande) frm.toggle_display("custom_condition_paiement_commande", !aramex);
      const conditionCommande = aramex ? "Contre-remboursement Aramex à la livraison" : (r.condition_appliquee || r.condition_paiement);
      const accord = `<div class="so-badge-paiement">Badge de paiement · <span></span></div><div>${esc(r.source_condition)} · <b>${esc(r.condition_paiement)}</b></div>
        ${conditionCommande ? `<div>Condition de cette commande · <b>${esc(conditionCommande)}</b></div>` : ""}
        ${aramex ? "<div>Le client règle à réception du colis. Le reversement est suivi dans Livraisons Aramex.</div>" : ""}`;
      if (!r.concerne) {
        $p.html(`${accord}<div>Dette comptable actuelle · <b>${esc(montant(r.dette_comptable))}</b></div>
          <div>${r.comptant ? "Dette autorisée pour cette commande · <b>0 DT</b>" : "Délai accordé pour cette vente · aucun plafond B2B en dinars pour ce groupe."}</div>`);
        afficherBadge(frm);
        return;
      }
      const couleur = r.niveau === "red" ? "var(--red-600,#c53030)" : r.niveau === "orange" ? "var(--orange-600,#ad5d00)" : "var(--text-color)";
      $p.html(`<div style="font-weight:600">Dette et accord de paiement</div>
        ${accord}${r.comptant ? "<div>Dette autorisée pour cette commande · <b>0 DT</b></div>" : ""}<div>Plafond de dette du client : <b>${esc(montant(r.plafond_effectif))}</b> · Dette sur commandes livrées : <b>${esc(montant(r.dette_livree))}</b> · Disponible : <b>${esc(montant(r.marge))}</b></div>
        ${Number(r.dette_livree_non_datee) > 0.001 ? `<div class="text-muted" style="font-size:12px;margin-top:5px">Dont affecté aux commandes : <b>${esc(montant(r.dette_livree_non_datee))}</b>, sans rattachement à un bon de livraison daté.</div>` : ""}
        ${r.instruction ? `<div style="margin-top:7px;color:${couleur}">${esc(r.instruction)}</div>` : ""}
        ${Number(r.a_rapprocher) > 0.001 || Number(r.dette_livree_non_datee) > 0.001 ? '<div style="margin-top:8px"><button type="button" class="btn btn-sm btn-primary so-plafond-rapprochement">Voir le détail du rapprochement</button></div>' : ""}
        ${Number(r.montant_commande) > 0 ? `<div class="text-muted" style="font-size:12px;margin-top:5px">Si cette commande est entièrement livrée à crédit : ${esc(montant(r.encours_si_livree_a_credit))} d’encours. Le montant de cette commande n’est pas encore ajouté à la dette livrée.</div>` : ""}
        <button type="button" class="btn btn-xs btn-default so-plafond-revoir" style="margin-top:6px">Actualiser après un règlement</button>`);
      $p.find(".so-plafond-rapprochement").on("click", async function () {
        if (client !== frm.doc.customer) return actualiser(frm);
        const bouton = $(this).prop("disabled", true);
        try {
          if (typeof window.customization_app?.rapprochement_credit?.ouvrir !== "function") {
            await $.ajax({url: "/assets/customization_app/js/rapprochement_credit.js",
              dataType: "script", cache: false, timeout: 10000});
          }
          if (client !== frm.doc.customer) return actualiser(frm);
          // Le bandeau porte sur toute la dette du client, même sur une nouvelle commande.
          window.customization_app.rapprochement_credit.ouvrir({customer: client});
        } catch {
          frappe.msgprint("Le détail du rapprochement n’a pas pu être ouvert. Rechargez la page puis réessayez.");
        } finally {
          bouton.prop("disabled", false);
        }
      });
      $p.find(".so-plafond-revoir").on("click", () => {
        // Le script de ristourne relit aussi sa disponibilité et sa suspension.
        frm.trigger("refresh");
      });
      afficherBadge(frm);
    } catch (e) {
      if (seq !== frm.__plafond_seq || client !== frm.doc.customer) return;
      $p.show().html('<span class="text-warning">Le plafond n’a pas pu être vérifié. Réessayer avant une nouvelle livraison à crédit.</span>');
    }
  }

  function afficherBadge(frm) {
    const b = frm.__badge_client_commande;
    const $valeur = frm.layout.wrapper.find(".so-badge-paiement > span");
    if (!b || b.client !== frm.doc.customer) { $valeur.text("Lecture…"); return; }
    if (!b.paiement) { $valeur.text("Indisponible"); return; }
    const badges = [b.paiement, b.retour_aramex].filter(x => x?.badge);
    $valeur.html(badges.map(x => window.aw_badges?.pastille(x.badge, x.detail) || esc(x.badge)).join(" ") || "Badge à actualiser");
  }

  function planifier(frm) {
    clearTimeout(frm.__plafond_timer);
    frm.__plafond_timer = setTimeout(() => actualiser(frm), 300);
  }
  frappe.ui.form.on("Sales Order", {
    refresh(frm) {
      frm.layout.wrapper.off("badge-paiement-lu.plafond").on("badge-paiement-lu.plafond", () => afficherBadge(frm));
      return actualiser(frm);
    },
    customer(frm) {
      choixCondition(frm, null);
      if (frm.doc.docstatus === 0 && frm.doc.custom_condition_paiement_commande) {
        frm.set_value("custom_condition_paiement_commande", "");
      }
      planifier(frm);
    },
    payment_terms_template: planifier,
    custom_condition_paiement_commande: planifier,
    base_grand_total: planifier,
    grand_total: planifier,
    after_save: actualiser,
  });
})();
