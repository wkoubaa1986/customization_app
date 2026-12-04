// Livraison calculée (customization_app.frais_livraison) : le serveur calcule la ligne Livraison à chaque
// enregistrement du brouillon. Retaper À LA MAIN le prix ou la quantité de la ligne Livraison (ou de la ligne des km
// qu'il a posée) = geste commercial : « Livraison calculée automatiquement » se décoche et le montant tapé est gardé.
// Un prix remis par ERPNext (changement de client ou de liste de prix) ne compte pas : le curseur n'est pas dans la
// grille des articles.
(function () {
	const LIVRAISON = "Liv";
	const KM = "F-km";

	// Le curseur est DANS la case modifiée (prix ou quantité) d'une ligne de la grille : une frappe de l'utilisateur.
	// Un prix posé par ERPNext au choix de l'article arrive pendant que le curseur est dans la case Article : ignoré.
	function tape_dans(champ) {
		const el = document.activeElement;
		return !!(el && $(el).closest(".grid-row, .grid-row-open, .form-in-grid").length
			&& $(el).closest(`[data-fieldname="${champ}"]`).length);
	}

	function geste(frm, cdt, cdn, champ) {
		const l = locals[cdt][cdn];
		if (!l || frm.doc.docstatus !== 0 || !cint(frm.doc.custom_livraison_auto)) return;
		if (l.item_code !== LIVRAISON && !(l.item_code === KM && cint(l.custom_ligne_livraison_auto))) return;
		if (!tape_dans(champ)) return;
		frm.set_value("custom_livraison_auto", 0);
		frappe.show_alert({
			message: __("Livraison modifiée à la main : ce montant sera gardé. Recochez « Livraison calculée automatiquement » pour revenir au calcul."),
			indicator: "orange",
		}, 8);
	}

	// Installation calculée (customization_app.installation_commande, 03/12/2026) : même geste sur une ligne de main
	// d'œuvre d'installation ou sur les km hors zone qu'elle a posés → « Calcul automatique de l'installation » se décoche.
	function geste_installation(frm, cdt, cdn, champ) {
		const l = locals[cdt][cdn];
		if (!l || frm.doc.docstatus !== 0 || !cint(frm.doc.custom_installation_auto)) return;
		const installation = (l.item_code || "").startsWith("M-I-") || cint(l.custom_ligne_installation_auto);
		if (!installation || !tape_dans(champ)) return;
		frm.set_value("custom_installation_auto", 0);
		frappe.show_alert({
			message: __("Installation modifiée à la main : cette saisie sera gardée. Recochez « Calcul automatique de l’installation » pour revenir au calcul."),
			indicator: "orange",
		}, 8);
	}

	// Commande ET devis (le devis suit le même calcul depuis le 04/12/2026).
	["Sales Order Item", "Quotation Item"].forEach((dt) => frappe.ui.form.on(dt, {
		rate(frm, cdt, cdn) { geste(frm, cdt, cdn, "rate"); geste_installation(frm, cdt, cdn, "rate"); },
		qty(frm, cdt, cdn) { geste(frm, cdt, cdn, "qty"); geste_installation(frm, cdt, cdn, "qty"); },
	}));
})();
