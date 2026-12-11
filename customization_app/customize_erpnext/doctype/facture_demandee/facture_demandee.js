// Facture demandée par un client (11/12/2026) : les boutons de celle qui suit les factures.
// « Renvoyer » refait le pas tout de suite (après avoir complété la fiche du client) ; « Pas de facture » retire la ligne.
frappe.ui.form.on("Facture Demandee", {
    refresh(frm) {
        if (frm.is_new()) return;
        const M = "customization_app.facture_demandee.";
        const ouverte = ["À facturer", "E-mail demandé par SMS", "Matricule fiscal manquant", "Coordonnées manquantes", "Échec"]
            .includes(frm.doc.etat);
        if (ouverte || frm.doc.etat === "Facture envoyée") {
            frm.add_custom_button(frm.doc.etat === "Facture envoyée" ? __("📨 Renvoyer la facture") : __("📨 Renvoyer"), () => {
                frappe.call({ method: M + "renvoyer", args: { nom: frm.doc.name }, freeze: true, freeze_message: __("Envoi…") })
                    .then((r) => {
                        const m = r.message || {};
                        frappe.show_alert({ message: `${m.etat || ""} — ${m.action || ""}`, indicator: "blue" }, 8);
                        frm.reload_doc();
                    });
            }).addClass("btn-primary");
        }
        if (ouverte && frm.doc.facture) {
            // Pas d'e-mail : la facture a été donnée autrement (imprimée, WhatsApp) — la ligne se ferme.
            frm.add_custom_button(__("✅ Facture remise"), () => {
                frappe.prompt([{ fieldtype: "Data", fieldname: "comment", label: __("Comment (facultatif)"),
                                 description: __("Exemple : imprimée et remise en main propre, envoyée par WhatsApp.") }],
                    (v) => frappe.call({ method: M + "remise", args: { nom: frm.doc.name, comment: v.comment || "" } })
                        .then(() => frm.reload_doc()),
                    __("La facture a été remise au client"), __("Confirmer"));
            });
        }
        if (ouverte && !frm.doc.facture) {
            frm.add_custom_button(__("🚫 Pas de facture"), () => {
                frappe.prompt([{ fieldtype: "Data", fieldname: "motif", label: __("Pourquoi (facultatif)"),
                                 description: __("Exemple : particulier, demande faite par erreur.") }],
                    (v) => frappe.call({ method: M + "pas_de_facture", args: { nom: frm.doc.name, motif: v.motif || "" } })
                        .then(() => frm.reload_doc()),
                    __("Pas de facture pour cette commande"), __("Confirmer"));
            });
        }
        if (frm.doc.client) {
            frm.add_custom_button(__("👤 Fiche du client"), () => frappe.set_route("Form", "Customer", frm.doc.client));
        }
    },
});
