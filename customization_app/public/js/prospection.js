// Les noms cochés dans Clients Pro restent en mémoire, hors de l’URL.
(() => {
	let selection = null;
	window.aw_prospection = {
		responsable: () => frappe.user_roles.some(role => ["System Manager", "Responsable B2B"].includes(role)),
		preparer(clients = []) {
			selection = clients;
			frappe.set_route("prospection");
		},
		selection() {
			const clients = selection;
			selection = null;
			return clients;
		},
		ouvrir(tache) {
			frappe.set_route("prospection", { tache });
		}
	};

	frappe.ui.form.on("Tache de travail", {
		refresh(frm) {
			if (frm.doc.custom_type_dintervention !== "Prospection") return;
			if (!frm.is_new()) {
				frm.add_custom_button("📞 Liste d’appels", () => window.aw_prospection.ouvrir(frm.doc.name));
			} else if (window.aw_prospection.responsable()) {
				frm.add_custom_button("Préparer la liste d’appels", () => window.aw_prospection.preparer());
			}
		}
	});
})();
