frappe.ui.form.on("Config Portail RDV", {
    refresh(frm) {
        frm.add_custom_button(__("Aperçu des confirmations"), async () => {
            const { message: r } = await frappe.call({
                method: "customization_app.confirmation_entretien.apercu", freeze: true,
                args: { premier: frm.doc.confirmation_premier_jours || 3,
                        second: frm.doc.confirmation_second_jours || 1,
                        appels_actifs: frm.doc.confirmation_appels_active,
                        appels: frm.doc.confirmation_appels_jours || 1 },
            });
            const esc = frappe.utils.escape_html;
            const lien = t => `<a href="/app/tache-de-travail/${encodeURIComponent(t)}" target="_blank" rel="noopener">${esc(t)}</a>`;
            frappe.msgprint({
                title: __("Confirmations des rendez-vous"),
                message: `<p>Simulation du ${esc(r.jour)} si la fonction est active. Aucun envoi ni enregistrement.</p>
                  ${r.dev ? '<p><b>DEV · Envoi bloqué</b> · Essayer la page client · <a target="_blank" rel="noopener" href="/position#essai-entretien">Entretien</a> · <a target="_blank" rel="noopener" href="/position#essai-reparation">Réparation</a> · <a target="_blank" rel="noopener" href="/position#essai-installation">Installation</a></p>' : ""}
                  ${r.appels_actifs ? `<p><b>Appels du jour · ${r.appels.length}</b><br>${r.appels.map(lien).join(" · ")}</p>` : ""}
                  <p><b>SMS avec lien à 20 h · ${r.sms.length}</b></p>
                  ${r.sms.map(l => `<p>${lien(l.tache)}<br><span style="white-space:pre-line">${esc(l.texte)}</span></p>`).join("")}
                  ${r.sautes.map(l => `<div>${lien(l.tache)} · ${esc(l.motif)}</div>`).join("")}
                  ${r.erreurs ? `<p class="text-danger">${r.erreurs} rappel(s) à vérifier.</p>` : ""}`,
            });
        });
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
