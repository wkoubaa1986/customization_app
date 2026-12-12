frappe.ui.form.on("Config Portail RDV", {
    refresh(frm) {
        frm.add_custom_button(__("Aperçu de la collecte GPS"), async () => {
            const { message: r } = await frappe.call({
                method: "customization_app.collecte_position.apercu",
                args: { jours: frm.doc.collecte_position_jours || 2 },
                freeze: true,
            });
            const esc = frappe.utils.escape_html;
            const eligibles = r.lignes.filter(l => !l.motif).length;
            const aRelire = r.lignes.filter(l => l.a_relire).length;
            const lignes = r.lignes.map(l => `<tr>
                <td><a href="/app/tache-de-travail/${encodeURIComponent(l.tache)}" target="_blank" rel="noopener">${esc(l.tache)}</a></td>
                <td>${esc(l.source)}</td><td>${esc(l.motif || (l.a_relire ? "Lien Maps à relire avant envoi" : "Éligible"))}</td></tr>`).join("");
            frappe.msgprint({
                title: __("Collecte du point d’intervention"),
                message: `<p>Calendrier du <b>${esc(r.jour)}</b> · Tous les employés · ${r.ouvertes} tâches ouvertes</p>
                  <p>Sans position · <b>${r.sans_position}</b> &nbsp; Position approximative · <b>${r.lignes.length - r.sans_position}</b></p>
                  <p>${eligibles} SMS au maximum. Aucun envoi depuis cet aperçu.</p>
                  ${aRelire ? `<p>Liens courts à relire avant envoi · <b>${aRelire}</b>. Un repère précis et cohérent avec le secteur évite le SMS. Cet aperçu ne contacte pas Google.</p>` : ""}
                  ${r.dev ? '<p><b>DEV · Envoi bloqué</b> · <a target="_blank" rel="noopener" href="/position#essai">Essayer la page client</a></p>' : ""}
                  ${r.erreurs ? `<p class="text-danger">${r.erreurs} visite(s) à vérifier manuellement.</p>` : ""}
                  ${lignes ? `<table class="table table-bordered"><thead><tr><th>Tâche</th><th>Position</th><th>Décision</th></tr></thead><tbody>${lignes}</tbody></table>` : "<p>Aucun point à demander.</p>"}`,
            });
        });
    },
});
