// Règles de livraison (customization_app.frais_livraison) : mesurer les villes, essayer un panier, voir / envoyer
// ce qui part au site.
frappe.ui.form.on("Regles Livraison", {
	refresh(frm) {
		const sans_km = (frm.doc.villes || []).filter((v) => !v.km).length;
		const a_verifier = (frm.doc.villes || []).filter((v) => (v.source || "").includes("vérifier")).length;
		if (sans_km || a_verifier) {
			frm.dashboard.set_headline(
				__("{0} ville(s) sans km, {1} à vérifier (point trouvé hors de Tunisie).", [sans_km, a_verifier]),
				sans_km ? "orange" : "yellow");
		}
		frm.add_custom_button(__("Essayer un panier"), () => essayer(frm));
		frm.add_custom_button(__("Mesurer les villes sans km"), () =>
			frappe.call("customization_app.frais_livraison.lancer_mesure_villes").then((r) =>
				frappe.show_alert({ message: r.message, indicator: "blue" }, 8)), __("Distances"));
		frm.add_custom_button(__("Tout remesurer"), () =>
			frappe.confirm(__("Remesurer toutes les villes avec Google (sauf celles saisies à la main) ?"), () =>
				frappe.call("customization_app.frais_livraison.lancer_mesure_villes", { refaire: 1 }).then((r) =>
					frappe.show_alert({ message: r.message, indicator: "blue" }, 8))), __("Distances"));
		frm.add_custom_button(__("Voir ce qui part au site"), () =>
			frappe.call("customization_app.frais_livraison.apercu_site").then((r) => {
				const d = new frappe.ui.Dialog({ title: __("Envoi au site (version {0})", [r.message.version]), size: "extra-large" });
				d.$body.html(`<pre style="max-height:70vh;overflow:auto;font-size:12px">${frappe.utils.escape_html(JSON.stringify(r.message, null, 2))}</pre>`);
				d.show();
			}), __("Site"));
		frm.add_custom_button(__("Envoyer maintenant"), () =>
			frappe.call("customization_app.frais_livraison.envoyer_maintenant").then((r) => {
				frappe.msgprint({ message: frappe.utils.escape_html(r.message.message), indicator: r.message.envoye ? "green" : "orange" });
				frm.reload_doc();
			}), __("Site"));
	},
});

function essayer(frm) {
	const villes = {};
	(frm.doc.villes || []).forEach((v) => { villes[`${v.ville} (${v.gouvernorat})`] = v; });
	const d = new frappe.ui.Dialog({
		title: __("Essayer un panier (prix du site)"),
		fields: [
			{ fieldname: "lignes", fieldtype: "Table", label: __("Articles"), in_place_edit: true, data: [],
				fields: [
					{ fieldname: "item_code", fieldtype: "Link", options: "Item", label: __("Article"), in_list_view: 1, columns: 7 },
					{ fieldname: "qty", fieldtype: "Float", label: __("Qté"), default: 1, in_list_view: 1, columns: 2 },
				] },
			{ fieldname: "ville", fieldtype: "Autocomplete", label: __("Ville de livraison"), options: Object.keys(villes).sort() },
			{ fieldname: "resultat", fieldtype: "HTML" },
		],
		primary_action_label: __("Calculer"),
		primary_action(v) {
			const ville = villes[v.ville] || {};
			frappe.call("customization_app.frais_livraison.simuler", {
				lignes: (v.lignes || []).filter((l) => l.item_code), gouvernorat: ville.gouvernorat, ville: ville.ville,
			}).then((r) => {
				const c = r.message;
				d.fields_dict.resultat.$wrapper.html(
					`<div class="alert alert-info" style="margin-top:10px"><b>${format_currency(c.total)}</b> — ${frappe.utils.escape_html(c.detail)}</div>`);
			});
		},
	});
	d.show();
}
