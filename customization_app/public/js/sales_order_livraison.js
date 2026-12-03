// Livraison calculée (customization_app.frais_livraison) : le serveur calcule la ligne Livraison à chaque
// enregistrement du brouillon. Retaper À LA MAIN le prix ou la quantité de la ligne Livraison (ou de la ligne des km
// qu'il a posée) = geste commercial : « Livraison calculée automatiquement » se décoche et le montant tapé est gardé.
// Un prix remis par ERPNext (changement de client ou de liste de prix) ne compte pas : le curseur n'est pas dans la
// grille des articles.
(function () {
	const LIVRAISON = "Liv";
	const KM = "F-km";

	function tape_dans_la_grille() {
		const el = document.activeElement;
		return !!(el && $(el).closest(".grid-row, .grid-row-open, .form-in-grid").length);
	}

	function geste(frm, cdt, cdn) {
		const l = locals[cdt][cdn];
		if (!l || frm.doc.docstatus !== 0 || !cint(frm.doc.custom_livraison_auto)) return;
		if (l.item_code !== LIVRAISON && !(l.item_code === KM && cint(l.custom_ligne_livraison_auto))) return;
		if (!tape_dans_la_grille()) return;
		frm.set_value("custom_livraison_auto", 0);
		frappe.show_alert({
			message: __("Livraison modifiée à la main : ce montant sera gardé. Recochez « Livraison calculée automatiquement » pour revenir au calcul."),
			indicator: "orange",
		}, 8);
	}

	frappe.ui.form.on("Sales Order Item", { rate: geste, qty: geste });
})();
