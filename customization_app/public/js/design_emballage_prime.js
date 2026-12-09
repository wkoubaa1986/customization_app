// Prime du design d'emballage (prime_relation_client, sa règle du 09/12/2026) : 50 DT par design validé par la
// direction ; 100 % remis dans les 3 jours après la demande, 50 % de 3 à 7 jours, rien au-delà. Le délai court de la
// demande jusqu'à l'envoi à la validation. Trois gestes : « 📤 Envoyer à la validation » (la graphiste),
// « ✅ Valider » / « ↩ À reprendre » (la direction) ; « ⚙️ Régler la prime » corrige la date de demande ou le montant.
frappe.ui.form.on("Design Emballage", {
	refresh(frm) {
		if (frm.is_new()) return;
		frappe.call({
			method: "customization_app.prime_relation_client.etat_design",
			args: { name: frm.doc.name },
		}).then((r) => {
			const e = r.message;
			if (!e) return;
			frm.set_intro(frappe.utils.escape_html(e.message), e.couleur);
			const grp = __("Prime du design");
			const appeler = (methode, args) =>
				frappe.call({
					method: "customization_app.prime_relation_client." + methode,
					args: Object.assign({ name: frm.doc.name }, args || {}),
					freeze: true,
				}).then(() => frm.reload_doc());
			if (e.peut_envoyer) {
				frm.add_custom_button(__("📤 Envoyer à la validation"), () => {
					frappe.confirm(__("Envoyer ce design à la direction pour validation ?"), () => appeler("envoyer_design"));
				}, grp);
			}
			if (e.peut_valider) {
				frm.add_custom_button(__("✅ Valider"), () => appeler("valider_design"), grp);
				frm.add_custom_button(__("↩ À reprendre"), () => {
					frappe.prompt(
						{ fieldname: "motif", fieldtype: "Small Text", label: __("Ce qu'il faut reprendre"), reqd: 1 },
						(v) => appeler("reprendre_design", { motif: v.motif }),
						__("Design à reprendre"),
						__("Renvoyer")
					);
				}, grp);
			}
			if (e.peut_regler) {
				frm.add_custom_button(__("⚙️ Régler la prime"), () => {
					frappe.prompt(
						[
							{ fieldname: "demande_le", fieldtype: "Date", label: __("Demandé le"), default: e.demande_le, reqd: 1 },
							{ fieldname: "montant", fieldtype: "Currency", label: __("Prime prévue (DT)"), default: e.montant },
						],
						(v) => appeler("regler_design", v),
						__("Prime du design"),
						__("Enregistrer")
					);
				}, grp);
			}
		});
	},
});
