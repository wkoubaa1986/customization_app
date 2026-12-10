// Config Prime — onglet « Construction de machines ».
// - la colonne « 0% après » se remplit toute seule à partir des trois délais de la ligne (le dernier rempli :
//   au-delà, plus de prime) ; la colonne « Conditions », à partir du débit et du mot du nom ;
// - sous le tableau (10/12/2026), l'aperçu : une carte par ligne, dite en clair, avec les machines qu'elle prend
//   (photo, débit lu, stock), les photos de fin de construction, et « ✎ Régler » qui ouvre un dialogue à aperçu
//   en direct (customization_app.construction_machine.apercu_regles — rien n'est écrit avant « Enregistrer »).

const CP_METHODE_APERCU = "customization_app.construction_machine.apercu_regles";
const CP_CHAMPS_LIGNE = ["item_group", "item_code", "seulement_transformee", "jours_100", "jours_50", "jours_20",
	"debit_min", "debit_max", "nom_contient", "photos"];
const CP_MAX_VIGNETTES = 24;

function cp_au_dela(l) {
	const dernier = Math.max(cint(l.jours_100), cint(l.jours_50), cint(l.jours_20));
	return dernier > 0 ? `${dernier} j` : __("jamais");
}

const cp_nombre = (x) => Number(x).toLocaleString("fr-FR", { maximumFractionDigits: 0 });

// Miroir de rapport_prime.texte_conditions.
function cp_conditions(l) {
	const mini = flt(l.debit_min), maxi = flt(l.debit_max), mots = (l.nom_contient || "").trim();
	const morceaux = [];
	if (mini && maxi) morceaux.push(`débit ${cp_nombre(mini)} à ${cp_nombre(maxi)} GPD`);
	else if (mini) morceaux.push(`débit ≥ ${cp_nombre(mini)} GPD`);
	else if (maxi) morceaux.push(`débit ≤ ${cp_nombre(maxi)} GPD`);
	if (mots) morceaux.push("nom : " + mots.split(",").map((m) => m.trim()).filter(Boolean).join(" ou "));
	return morceaux.join(" · ");
}

// « Prime entière jusqu'à 4 j · 50 % jusqu'à 7 j · 20 % jusqu'à 14 j · rien après 14 j » (miroir de part_selon_delai).
function cp_phrase_delais(delais) {
	const parts = [__("entière"), "50 %", "20 %"];
	const paliers = (delais || []).map((j, i) => [cint(j), parts[i]]).filter(([j]) => j > 0);
	if (!paliers.length) return __("Prime entière, quel que soit le délai");
	const morceaux = paliers.map(([j, p], i) => (i === 0 ? __("Prime {0} si finie en {1} j", [p, j]) : __("{0} jusqu’à {1} j", [p, j])));
	return morceaux.join(" · ") + " · " + __("rien après {0} j", [Math.max(...paliers.map(([j]) => j))]);
}

function cp_lignes(frm) {
	return (frm.doc.machines_construites || []).map((l) => {
		const o = { idx: l.idx };
		CP_CHAMPS_LIGNE.forEach((c) => { o[c] = l[c]; });
		return o;
	});
}

function cp_style() {
	if (document.getElementById("cp-mc-style")) return;
	$(`<style id="cp-mc-style">
		.cp-mc-intro { color: var(--text-muted); margin: 4px 0 10px; }
		.cp-mc { border: 1px solid var(--border-color); border-radius: 10px; padding: 12px 14px; margin-bottom: 12px; background: var(--card-bg); }
		.cp-mc-tete { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
		.cp-mc-num { display: inline-flex; width: 24px; height: 24px; border-radius: 50%; align-items: center; justify-content: center;
			background: var(--gray-200); font-weight: 600; font-size: 12px; }
		.cp-mc-nom { font-weight: 600; font-size: 15px; }
		.cp-mc-cond { background: var(--blue-50); color: var(--blue-700); border-radius: 6px; padding: 1px 8px; font-size: 12px; }
		.cp-mc-badge { border-radius: 6px; padding: 1px 8px; font-size: 12px; background: var(--green-50); color: var(--green-700); }
		.cp-mc-badge.main { background: var(--orange-50); color: var(--orange-700); }
		.cp-mc-tete .btn { margin-left: auto; }
		.cp-mc-ligne { margin-top: 6px; font-size: 13px; }
		.cp-mc-chip { display: inline-block; border: 1px solid var(--border-color); border-radius: 12px; padding: 1px 9px; margin: 2px 4px 2px 0; font-size: 12px; }
		.cp-mc-arts { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
		.cp-mc-art { width: 112px; border: 1px solid var(--border-color); border-radius: 8px; padding: 6px; text-decoration: none !important;
			color: var(--text-color) !important; font-size: 11px; line-height: 1.3; background: var(--bg-color); }
		.cp-mc-art:hover { border-color: var(--primary); }
		.cp-mc-art.hors { opacity: .55; }
		.cp-mc-img { height: 72px; display: flex; align-items: center; justify-content: center; background: var(--gray-50);
			border-radius: 6px; margin-bottom: 4px; overflow: hidden; color: var(--text-muted); font-size: 22px; }
		.cp-mc-img img { max-width: 100%; max-height: 100%; object-fit: contain; }
		.cp-mc-code { font-weight: 600; word-break: break-all; }
		.cp-mc-info { color: var(--text-muted); }
		.cp-mc-alerte { color: var(--orange-700); }
		.cp-mc-vide { color: var(--orange-700); font-size: 13px; margin-top: 8px; }
		.cp-mc-hors { margin-top: 14px; }
	</style>`).appendTo("head");
}

function cp_vignette(a, hors) {
	const img = a.image
		? `<img loading="lazy" src="${frappe.utils.escape_html(a.image.replace(/ /g, "%20"))}" alt="">`
		: "📷";
	const infos = [];
	infos.push(a.debit ? `${cp_nombre(a.debit)} GPD` : `<span class="cp-mc-alerte">${__("débit non lu")}</span>`);
	if (a.stocke) infos.push(__("stock {0}", [cp_nombre(a.stock)]));
	return `<a class="cp-mc-art ${hors ? "hors" : ""}" href="/app/item/${encodeURIComponent(a.item_code)}" target="_blank"
			title="${frappe.utils.escape_html(a.item_name || a.item_code)}">
		<div class="cp-mc-img">${img}</div>
		<div class="cp-mc-code">${frappe.utils.escape_html(a.item_code)}</div>
		<div class="cp-mc-info">${infos.join(" · ")}</div>
		${a.stocke ? "" : `<div class="cp-mc-alerte">${__("non stocké : pas de tâche")}</div>`}
	</a>`;
}

function cp_vignettes(articles, hors) {
	const vus = articles.slice(0, CP_MAX_VIGNETTES).map((a) => cp_vignette(a, hors)).join("");
	const reste = articles.length - CP_MAX_VIGNETTES;
	return `<div class="cp-mc-arts">${vus}${reste > 0 ? `<div class="cp-mc-info" style="align-self:center">+ ${reste} ${__("autres")}</div>` : ""}</div>`;
}

const CP_NUMEROS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳";

function cp_carte(r, data, avec_bouton) {
	const qui = [data.chef, ...(data.renforts || [])].filter(Boolean).join(" + ");
	const badge = r.transformee
		? `<span class="cp-mc-badge main">${__("Si transformée : tâche créée à la main")}</span>`
		: `<span class="cp-mc-badge">${__("Tâche créée à la commande")}${qui ? " · " + frappe.utils.escape_html(qui) : ""}</span>`;
	const photos = (r.photos || []).map((p) => `<span class="cp-mc-chip">📷 ${frappe.utils.escape_html(p)}</span>`).join("");
	const arts = r.articles || [];
	return `<div class="cp-mc">
		<div class="cp-mc-tete">
			<span class="cp-mc-num">${CP_NUMEROS[r.ligne - 1] || r.ligne}</span>
			<span class="cp-mc-nom">${frappe.utils.escape_html(r.nom.split(" · ")[0])}</span>
			${r.conditions ? `<span class="cp-mc-cond">${frappe.utils.escape_html(r.conditions)}</span>` : ""}
			${badge}
			${avec_bouton ? `<button class="btn btn-xs btn-default cp-mc-regler" data-ligne="${r.ligne}">✎ ${__("Régler")}</button>` : ""}
		</div>
		<div class="cp-mc-ligne">⏱ ${cp_phrase_delais(r.delais)}</div>
		<div class="cp-mc-ligne">${__("Photos à la clôture")}${r.photos_defaut ? ` (${__("les habituelles")})` : ""} : ${photos}</div>
		${arts.length
			? `<div class="cp-mc-ligne"><b>${arts.length}</b> ${arts.length > 1 ? __("machines prises") : __("machine prise")} :</div>${cp_vignettes(arts)}`
			: `<div class="cp-mc-vide">${__("Aucun article actif ne correspond à cette ligne.")}</div>`}
	</div>`;
}

function cp_hors(data, seulement_groupe) {
	return Object.entries(data.hors || {})
		.filter(([g]) => !seulement_groupe || g === seulement_groupe)
		.map(([g, arts]) => `<div class="cp-mc-hors"><div class="cp-mc-ligne">🚫 <b>${frappe.utils.escape_html(g)}</b> — ${
			__("{0} article(s) qu’aucune ligne ne prend (pas de tâche, pas de prime de construction)", [arts.length])} :</div>${cp_vignettes(arts, true)}</div>`)
		.join("");
}

function cp_rendre_apercu(frm, data) {
	const $w = frm.fields_dict.apercu_construction && frm.fields_dict.apercu_construction.$wrapper;
	if (!$w) return;
	cp_style();
	frm.__cp_apercu = data;
	const cartes = (data.regles || []).map((r) => cp_carte(r, data, true)).join("");
	$w.html(`<div class="cp-mc-intro">${__("Chaque carte dit en clair une ligne du tableau ci-dessus : les machines qu’elle prend (cliquez une photo pour ouvrir l’article), la prime selon le délai, les photos que le constructeur prend à la fin. La ligne la plus précise l’emporte : un article précis, puis une ligne de son groupe avec condition, puis le groupe seul.")}</div>
		${cartes || `<div class="cp-mc-vide">${__("Aucune famille de machines réglée.")}</div>`}
		${cp_hors(data)}
		${data.tronque ? `<div class="cp-mc-info">${__("Aperçu limité aux 400 premiers articles.")}</div>` : ""}
		<button class="btn btn-sm btn-default cp-mc-ajouter" style="margin-top:6px">＋ ${__("Ajouter une famille de machines")}</button>`);
	$w.find(".cp-mc-regler").on("click", function () { cp_regler(frm, cint($(this).attr("data-ligne"))); });
	$w.find(".cp-mc-ajouter").on("click", () => cp_regler(frm, null));
}

function cp_actualiser(frm, delai) {
	if (!frm.fields_dict.apercu_construction) return;
	clearTimeout(frm.__cp_minuteur);
	frm.__cp_minuteur = setTimeout(() => {
		frappe.call({ method: CP_METHODE_APERCU, args: { lignes: cp_lignes(frm) } })
			.then((r) => r.message && cp_rendre_apercu(frm, r.message));
	}, delai === undefined ? 400 : delai);
}

// Le dialogue « Régler » d'une ligne (ou d'une nouvelle) : les mêmes champs que la ligne, l'aperçu en direct.
function cp_regler(frm, ligne) {
	const row = ligne ? (frm.doc.machines_construites || []).find((l) => cint(l.idx) === ligne) : null;
	const data = frm.__cp_apercu || {};
	const defaut = data.photos_defaut || [];
	const photos = (row && row.photos ? row.photos.split("\n") : defaut).map((p) => p.trim()).filter(Boolean);
	const idx = row ? row.idx : (frm.doc.machines_construites || []).length + 1;
	const valeur = (champ, sinon) => (row ? row[champ] : sinon);
	let minuteur = null;
	const relire = () => { clearTimeout(minuteur); minuteur = setTimeout(apercu, 350); };

	const d = new frappe.ui.Dialog({
		title: row ? __("Régler : {0}", [row.item_code || row.item_group]) : __("Nouvelle famille de machines"),
		size: "extra-large",
		fields: [
			{ fieldtype: "Section Break", label: __("Quelles machines") },
			{ fieldname: "item_group", fieldtype: "Link", options: "Item Group", label: __("Groupe d’articles"),
				default: valeur("item_group"), onchange: relire },
			{ fieldname: "item_code", fieldtype: "Link", options: "Item", label: __("ou un article précis"),
				default: valeur("item_code"), onchange: relire,
				description: __("Un article précis l’emporte sur toutes les lignes de son groupe ; il n’a pas de condition.") },
			{ fieldtype: "Column Break" },
			{ fieldname: "debit_min", fieldtype: "Int", label: __("Débit à partir de (GPD)"),
				default: valeur("debit_min"), onchange: relire,
				description: __("Lu dans le code ou le nom : « 6000GPD », « 6 000 GPD », « 3 m³/h ».") },
			{ fieldname: "debit_max", fieldtype: "Int", label: __("Débit jusqu’à (GPD)"),
				default: valeur("debit_max"), onchange: relire },
			{ fieldtype: "Column Break" },
			{ fieldname: "nom_contient", fieldtype: "Data", label: __("Le code ou le nom contient"),
				default: valeur("nom_contient"), onchange: relire,
				description: __("Plusieurs mots séparés par des virgules : l’un d’eux suffit (ex. « Vontron, Dow »).") },
			{ fieldtype: "Section Break" },
			{ fieldname: "apercu", fieldtype: "HTML" },
			{ fieldtype: "Section Break", label: __("La prime et la tâche") },
			{ fieldname: "seulement_transformee", fieldtype: "Check", default: valeur("seulement_transformee", 0), onchange: relire,
				label: __("Machine achetée prête que l’on modifie parfois (ne compte que si transformée ; tâche créée à la main)") },
			{ fieldtype: "Column Break" },
			{ fieldname: "jours_100", fieldtype: "Int", label: __("Prime entière si finie en (jours)"), default: valeur("jours_100", 4), onchange: relire },
			{ fieldtype: "Column Break" },
			{ fieldname: "jours_50", fieldtype: "Int", label: __("50 % jusqu’à (jours)"), default: valeur("jours_50", 7), onchange: relire },
			{ fieldtype: "Column Break" },
			{ fieldname: "jours_20", fieldtype: "Int", label: __("20 % jusqu’à (jours) — après : rien"), default: valeur("jours_20", 14), onchange: relire },
			{ fieldtype: "Section Break", label: __("Photos que {0} prend à la fin de la construction", [data.chef || __("le constructeur")]) },
			{ fieldname: "photos", fieldtype: "Table", label: __("Photos demandées"), in_place_edit: true, cannot_add_rows: false,
				data: photos.map((p) => ({ label: p })),
				fields: [{ fieldname: "label", fieldtype: "Data", label: __("Photo à prendre"), in_list_view: 1, columns: 10 }] },
			{ fieldname: "photos_aide", fieldtype: "HTML", options: `<p class="text-muted small">${
				__("Une ligne par photo. Le délai de la prime s’arrête à la clôture de la tâche : il faut ces photos ET la transformation. Remettez les 3 habituelles en vidant le tableau.")}</p>` },
		],
		primary_action_label: __("Enregistrer"),
		primary_action: (v) => enregistrer(v),
		secondary_action_label: row ? __("Supprimer cette famille") : undefined,
		secondary_action: row ? () => supprimer() : undefined,
	});

	function valeurs_ligne() {
		const v = d.get_values(true) || {};
		const labels = (d.fields_dict.photos.grid.get_data() || []).map((p) => (p.label || "").trim()).filter(Boolean);
		const identiques = labels.length === defaut.length && labels.every((p, i) => p === defaut[i]);
		return {
			idx, item_group: v.item_code ? null : v.item_group || null, item_code: v.item_code || null,
			seulement_transformee: cint(v.seulement_transformee), jours_100: cint(v.jours_100), jours_50: cint(v.jours_50),
			jours_20: cint(v.jours_20), debit_min: v.item_code ? null : cint(v.debit_min) || null,
			debit_max: v.item_code ? null : cint(v.debit_max) || null,
			nom_contient: v.item_code ? null : (v.nom_contient || "").trim() || null,
			photos: identiques ? null : labels.join("\n") || null,
		};
	}

	function apercu() {
		const l = valeurs_ligne();
		const $a = d.fields_dict.apercu.$wrapper;
		if (!l.item_group && !l.item_code) {
			$a.html(`<div class="cp-mc-info">${__("Choisissez un groupe d’articles ou un article : les machines prises s’affichent ici.")}</div>`);
			return;
		}
		const lignes = cp_lignes(frm).filter((x) => cint(x.idx) !== idx).concat([l]);
		frappe.call({ method: CP_METHODE_APERCU, args: { lignes } }).then((r) => {
			const res = r.message || {};
			const la_mienne = (res.regles || []).find((x) => x.ligne === idx);
			const groupe = l.item_group;
			const ailleurs = (res.regles || []).filter((x) => x.ligne !== idx)
				.map((x) => [x, (x.articles || []).filter((a) => a.item_group === groupe)]).filter(([, a]) => groupe && a.length);
			cp_style();
			$a.html((la_mienne ? cp_carte(la_mienne, res, false) : "")
				+ ailleurs.map(([x, a]) => `<div class="cp-mc-hors"><div class="cp-mc-ligne">↪ ${
					__("Pris par la ligne {0} ({1}) :", [x.ligne, frappe.utils.escape_html(x.nom)])}</div>${cp_vignettes(a, true)}</div>`).join("")
				+ (groupe ? cp_hors(res, groupe) : ""));
		});
	}

	function enregistrer() {
		const l = valeurs_ligne();
		if (!l.item_group && !l.item_code) {
			frappe.msgprint(__("Choisissez un groupe d’articles ou un article précis."));
			return;
		}
		const cible = row || frm.add_child("machines_construites");
		CP_CHAMPS_LIGNE.forEach((c) => { cible[c] = l[c]; });
		cible.au_dela = cp_au_dela(cible);
		cible.conditions = cp_conditions(cible);
		frm.dirty();
		frm.refresh_field("machines_construites");
		d.hide();
		frm.save();
	}

	function supprimer() {
		frappe.confirm(__("Retirer la famille « {0} » des machines construites chez nous ?", [row.item_code || row.item_group]), () => {
			frm.fields_dict.machines_construites.grid.get_row(row.name).remove();
			d.hide();
			frm.save();
		});
	}

	d.show();
	apercu();
}

frappe.ui.form.on("Config Prime", {
	refresh(frm) {
		// Lignes enregistrées avant l'arrivée des colonnes : on les affiche sans marquer le document « modifié ».
		(frm.doc.machines_construites || []).forEach((l) => {
			l.au_dela = cp_au_dela(l);
			l.conditions = cp_conditions(l);
		});
		frm.refresh_field("machines_construites");
		cp_actualiser(frm, 0);
	},
});

const cp_maj_ligne = (frm, cdt, cdn) => {
	const l = locals[cdt][cdn];
	frappe.model.set_value(cdt, cdn, "au_dela", cp_au_dela(l));
	frappe.model.set_value(cdt, cdn, "conditions", cp_conditions(l));
	cp_actualiser(frm);
};

const cp_relire = (frm) => cp_actualiser(frm);

frappe.ui.form.on("Config Prime Machine", {
	jours_100: cp_maj_ligne,
	jours_50: cp_maj_ligne,
	jours_20: cp_maj_ligne,
	debit_min: cp_maj_ligne,
	debit_max: cp_maj_ligne,
	nom_contient: cp_maj_ligne,
	machines_construites_add: cp_maj_ligne,
	machines_construites_remove: cp_relire,
	item_group: cp_relire,
	item_code: cp_relire,
	seulement_transformee: cp_relire,
	photos: cp_relire,
});
