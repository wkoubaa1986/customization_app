// Fiche client : « géré par le partenaire » (exclu de nos relances) — bandeau + bouton. Règles : partenaire_clients.py.
frappe.ui.form.on("Customer", {
  refresh(frm) {
    if (frm.is_new()) return;
    if (frappe.model.can_write("Config Prime")) {
      frm.add_custom_button(__("Accord de paiement"), () => ouvrir_accord_paiement_client(frm));
    }
    frappe.call({ method: "customization_app.partenaire_clients.etat", args: { customer: frm.doc.name } }).then((r) => {
      const e = r.message || {};
      if (!e.champs) return;
      const esc = frappe.utils.escape_html;
      const lien = ` · <a href="/app/clients-partenaire">Clients partenaire</a>`;
      if (e.gere) {
        frm.dashboard.set_headline(`🤝 Client <b>géré par le partenaire</b>${e.partenaire ? " " + esc(e.partenaire) : ""} : exclu de nos relances d’entretien (SMS, e-mail, liste d’appels).${lien}`, "red");
        if (e.peut_modifier) frm.add_custom_button("↩️ Repasser chez nous", () => cp_basculer(frm, 0));
      } else if (e.cree_par_partenaire) {
        frm.dashboard.set_headline(`⚠️ Fiche créée par le compte partenaire mais <b>non marquée</b> : nos relances lui partent. À trancher.${lien}`, "orange");
        if (e.peut_modifier) frm.add_custom_button("🤝 Géré par le partenaire", () => cp_basculer(frm, 1));
      } else if (e.zone) {
        frm.dashboard.set_headline(`📍 Notre client en zone partenaire (${esc(e.zone)}) : relancé par nous, rendez-vous exécutés par le partenaire.${lien}`, "blue");
        if (e.peut_modifier) frm.add_custom_button("🤝 Géré par le partenaire", () => cp_basculer(frm, 1));
      } else if (e.peut_modifier) {
        frm.add_custom_button("🤝 Géré par le partenaire", () => cp_basculer(frm, 1));
      }
    });
  },
});

async function ouvrir_accord_paiement_client(frm) {
  const api = "customization_app.profils_paiement.";
  const customer = frm.doc.name;
  const etat = await frappe.xcall(api + "accord_sur_fiche", {customer});
  if (frm.doc.name !== customer) return;
  const esc = frappe.utils.escape_html;
  const groupe = "groupe";
  const options = [{value:groupe, label:__("Suivre le profil du groupe")}, ...etat.profils.map(p => ({value:p.id, label:p.libelle}))];
  const conserver = etat.avec_accord && (!etat.actif || !etat.profils.some(p => p.id === etat.profil));
  if (conserver) options.unshift({value:"actuel", label:etat.actif ? __("Conserver l’accord actuel") : __("Conserver l’accord expiré")});
  let d;
  d = new frappe.ui.Dialog({
    title: __("Accord de paiement") + " · " + esc(frm.doc.customer_name || customer),
    fields: [
      {fieldtype:"HTML", options:"<p>" + __("Condition actuelle") + " · <b>" + esc(etat.actuel) + "</b></p>"},
      {fieldname:"profil", fieldtype:"Select", label:__("Profil de paiement"), options, reqd:1,
        default:conserver ? "actuel" : etat.actif ? etat.profil : groupe, onchange:apercu},
      {fieldname:"description", fieldtype:"HTML"},
      {fieldname:"remarque", fieldtype:"Small Text", label:__("Ce qui a été convenu"), default:etat.remarque},
      {fieldname:"fin", fieldtype:"Date", label:__("Valable jusqu’au (facultatif)"), default:etat.actif ? etat.fin : null},
      {fieldname:"base", fieldtype:"Int", label:__("Délai de référence du plafond (jours)"), hidden:1},
    ],
    primary_action_label:__("Enregistrer"),
    primary_action: async valeurs => {
      const retirer = valeurs.profil === groupe;
      if (valeurs.profil === "actuel" || (retirer && !etat.avec_accord)) { d.hide(); return; }
      const args = {customer, expected_modified:etat.modified, retour_fiche:1};
      if (!retirer) Object.assign(args, {profil_paiement:valeurs.profil, remarque:valeurs.remarque,
        valable_jusqu_au:valeurs.fin || null, jours_base_plafond:valeurs.base});
      d.get_primary_btn().prop("disabled", true);
      try {
        await frappe.xcall(api + (retirer ? "retirer_client" : "affecter_client"), args);
        d.hide();
        frappe.show_alert({message:retirer ? __("Profil du groupe rétabli") : __("Accord de paiement enregistré"), indicator:"green"});
      } finally { d.get_primary_btn().prop("disabled", false); }
    }
  });
  function apercu() {
    if (!d) return;
    const profil = etat.profils.find(p => p.id === d.get_value("profil"));
    const description = d.get_value("profil") === "actuel" ? etat.actuel : profil?.description || etat.groupe;
    d.fields_dict.description.$wrapper.empty().append($("<i>").text(description));
    for (const champ of ["remarque","fin"]) d.set_df_property(champ, "hidden", !profil);
    d.set_df_property("remarque", "reqd", !!profil);
    d.set_df_property("base", "hidden", !(profil?.type === "tiers" && etat.base_manquante));
  }
  d.show();
  apercu();
}

function cp_basculer(frm, valeur) {
  const q = valeur ? "Marquer ce client « géré par le partenaire » ? Il sortira de nos relances SMS, e-mail et appels."
                   : "Reprendre ce client chez nous ? Il sera de nouveau relancé par notre équipe.";
  frappe.confirm(q, async () => {
    await frappe.call({ method: "customization_app.partenaire_clients.basculer", args: { clients: [frm.doc.name], valeur }, freeze: true });
    frm.reload_doc();
  });
}
