// Config Prime — onglet « Construction de machines » : la colonne « 0% après » se remplit toute seule
// à partir des trois délais de la ligne (le dernier rempli : au-delà, plus de prime).

function cp_au_dela(l) {
	const dernier = Math.max(cint(l.jours_100), cint(l.jours_50), cint(l.jours_20));
	return dernier > 0 ? `${dernier} j` : __("jamais");
}

frappe.ui.form.on("Config Prime", {
	refresh(frm) {
		// Lignes enregistrées avant l'arrivée de la colonne : on l'affiche sans marquer le document « modifié ».
		(frm.doc.machines_construites || []).forEach((l) => { l.au_dela = cp_au_dela(l); });
		frm.refresh_field("machines_construites");
	},
});

const cp_maj_au_dela = (frm, cdt, cdn) => {
	const l = locals[cdt][cdn];
	frappe.model.set_value(cdt, cdn, "au_dela", cp_au_dela(l));
};

frappe.ui.form.on("Config Prime Machine", {
	jours_100: cp_maj_au_dela,
	jours_50: cp_maj_au_dela,
	jours_20: cp_maj_au_dela,
	machines_construites_add: cp_maj_au_dela,
});
