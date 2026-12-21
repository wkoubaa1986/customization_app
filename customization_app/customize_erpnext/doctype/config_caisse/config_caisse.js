// Config Caisse : la colonne « Caisse » de « Date de départ par caisse » propose les noms exacts
// du sélecteur du rapport (Autocomplete), pour ne pas taper un nom qui ne correspond à personne.
frappe.ui.form.on("Config Caisse", {
    refresh(frm) {
        frappe.call({
            method: "customization_app.caisse_collecte.noms_caisses",
            callback: (r) => {
                const noms = r.message || [];
                const grid = frm.fields_dict.departs && frm.fields_dict.departs.grid;
                if (grid) grid.update_docfield_property("caisse", "options", noms);
            },
        });
    },
    copier_banques_caisse(frm) {
        return frappe.call({
            method: "customization_app.caisse_encaissement_dettes.banques",
            callback: ({message}) => {
                if (!frm.doc.banques_traites_clients && message?.length) {
                    frm.set_value("banques_traites_clients", message.join("\n"));
                }
            },
        });
    },
});
