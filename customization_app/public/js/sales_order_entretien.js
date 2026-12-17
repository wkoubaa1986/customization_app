// Le bureau confirme uniquement les appareils encore indéterminés après livraison.
(() => {
    const api = "customization_app.Maintenance.choix_entretien.";
    const titre = "🔧 Choisir l’appareil entretenu";
    const esc = frappe.utils.escape_html;

    frappe.ui.form.on("Sales Order", {
        refresh(frm) {
            if (frm.doc.docstatus !== 1 || frm.doc.custom_suivi_entretien !== "À contrôler"
                || !frappe.model.can_submit("Liste Appelle Entretien")) return;
            const commande = frm.doc.name;
            frm.add_custom_button(titre, async () => {
                if (frm.is_dirty()) return frappe.msgprint("Enregistrez la commande avant de choisir.");
                const {message} = await frappe.call({method: api + "proposer", args: {commande}});
                if (frm.doc.name === commande && message) ouvrir(frm, commande, message);
            });
        }
    });

    function ouvrir(frm, commande, lignes) {
        const fields = [], unites = [];
        for (const {service, quantite, minimum, options} of lignes) {
            for (let i = 0; i < Math.min(quantite, options.length); i++) {
                const fieldname = "appareil_" + unites.length;
                unites.push({fieldname, service, options});
                fields.push({
                    fieldname, fieldtype: "Select", reqd: i < minimum,
                    label: esc(service) + (quantite > 1 ? " · unité " + (i + 1) : ""),
                    description: i < minimum ? "" : "Laissez vide pour signaler une quantité en trop.",
                    options: ["", ...options.map(({ms, code}, j) => ({
                        value: String(j + 1),
                        label: ms === null ? "Appareil que nous ne suivons pas encore" : esc(code) + " · " + esc(ms)
                    }))]
                });
            }
            if (quantite > options.length) fields.push({
                fieldtype: "HTML",
                options: `<p class="text-warning">${quantite - options.length} unité(s) en trop. Quantité à contrôler.</p>`
            });
        }
        const dialogue = new frappe.ui.Dialog({
            title: titre, fields, primary_action_label: "Confirmer l’entretien",
            async primary_action(valeurs) {
                const choix = {}, vus = new Set();
                for (const {fieldname, service, options} of unites) {
                    if (!valeurs[fieldname]) continue;
                    const {ms, code} = options[Number(valeurs[fieldname]) - 1];
                    const cle = JSON.stringify([ms, code]);
                    if (vus.has(cle)) return frappe.msgprint("Choisissez un appareil différent par unité.");
                    vus.add(cle);
                    (choix[service] ||= []).push([ms, code]);
                }
                const {message} = await frappe.call({
                    method: api + "enregistrer", type: "POST", freeze: true,
                    args: {commande, choix: JSON.stringify(choix)}
                });
                if (!message) return;
                dialogue.hide();
                frappe.show_alert({message, indicator: message === "Entretien soldé" ? "green" : "orange"});
                if (frm.doc.name === commande) await frm.reload_doc();
            }
        });
        dialogue.show();
    }
})();
