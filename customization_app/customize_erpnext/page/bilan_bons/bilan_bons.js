// Bilan des bons de réduction (04/12/2026) — customization_app.bons_bilan.
// En haut : l’essai du 3e SMS de relance d’entretien (groupe « avec bon » à côté du groupe « sans bon », un verdict par
// type de client). En dessous : les bons par motif, puis les bons offerts à la main par personne.
// Pas de gabarit .html : une apostrophe droite y casse la page, tout est construit ici.

frappe.pages["bilan-bons"].on_page_load = function (wrapper) {
	frappe.ui.make_app_page({ parent: wrapper, title: __("Bilan des bons"), single_column: true });
	frappe.breadcrumbs.add({ type: "Custom", label: __("Relances, partenaires et réglages"),
		route: "/app/" + frappe.router.slug("Relances, partenaires et réglages") });
	bb_style();
	// AJOUTER, jamais .html() sur .layout-main-section : Frappe y range la barre des filtres.
	const $main = $('<div class="bb-wrap">').appendTo($(wrapper).find(".layout-main-section"));
	wrapper.page.set_secondary_action(__("Recharger"), () => bb_charger($main));
	wrapper.page.add_inner_button(__("Réglage des bons"), () => frappe.set_route("Form", "Config Bons Reduction"));
	wrapper.page.add_inner_button(__("Liste des bons"), () => frappe.set_route("List", "Bon de reduction"));
	bb_charger($main);
};

frappe.pages["bilan-bons"].on_page_show = function (wrapper) {
	const $main = $(wrapper).find(".bb-wrap");
	if ($main.data("charge")) bb_charger($main);
};

const bb_e = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
const bb_n = (v, d) => Number(v || 0).toLocaleString("fr-FR", { minimumFractionDigits: d || 0, maximumFractionDigits: d == null ? 3 : d });

function bb_style() {
	if (document.getElementById("bb-style")) return;
	$(`<style id="bb-style">
		.bb-wrap { max-width: 1060px; margin: 0 auto; padding-bottom: 40px; }
		.bb-bloc { background: var(--card-bg, #fff); border: 1px solid var(--border-color, #e5e7eb); border-radius: 12px; padding: 16px 18px; margin: 14px 0; }
		.bb-bloc h3 { font-size: 16px; font-weight: 700; margin: 0 0 4px; }
		.bb-sous { color: var(--text-muted); font-size: 13px; margin-bottom: 12px; }
		.bb-etat { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12.5px; font-weight: 700; }
		.bb-etat.on { background: #dcfce7; color: #14532d; } .bb-etat.off { background: #fee2e2; color: #7f1d1d; }
		.bb-seg { border-top: 1px solid var(--border-color, #e5e7eb); padding-top: 12px; margin-top: 12px; }
		.bb-seg h4 { font-size: 14.5px; font-weight: 700; margin: 0 0 8px; }
		.bb-duo { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
		.bb-grp { border: 1px solid var(--border-color, #e5e7eb); border-radius: 10px; padding: 10px 12px; }
		.bb-grp.avec { border-color: #86efac; background: #f0fdf4; }
		.bb-grp b.t { display: block; font-size: 13px; margin-bottom: 6px; }
		.bb-grp .gros { font-size: 26px; font-weight: 800; line-height: 1.1; }
		.bb-grp .lg { display: flex; justify-content: space-between; font-size: 13px; padding: 2px 0; }
		.bb-verdict { margin-top: 10px; padding: 9px 12px; border-radius: 10px; font-size: 13.5px; font-weight: 600; }
		.bb-verdict.attente { background: #f1f5f9; color: #334155; } .bb-verdict.neutre { background: #fef9c3; color: #713f12; }
		.bb-verdict.bon { background: #dcfce7; color: #14532d; } .bb-verdict.mauvais { background: #fee2e2; color: #7f1d1d; }
		.bb-table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
		.bb-table th { text-align: right; font-weight: 600; color: var(--text-muted); padding: 6px 8px; border-bottom: 1px solid var(--border-color, #e5e7eb); }
		.bb-table th:first-child, .bb-table td:first-child { text-align: left; }
		.bb-table td { text-align: right; padding: 7px 8px; border-bottom: 1px solid var(--border-color, #f1f5f9); }
		.bb-vide { color: var(--text-muted); font-size: 13.5px; padding: 6px 0; }
		.bb-apercu { margin-top: 12px; }
		.bb-sms { background: var(--bg-light-gray, #f4f5f6); border-radius: 8px; padding: 8px 10px; margin: 6px 0; font-size: 12.5px; white-space: pre-wrap; }
		.bb-sms .q { font-weight: 700; display: block; margin-bottom: 3px; white-space: normal; }
		@media (max-width: 640px) { .bb-duo { grid-template-columns: 1fr; } }
	</style>`).appendTo(document.head);
}

function bb_groupe(titre, g, classe, jours) {
	return `<div class="bb-grp ${classe}">
		<b class="t">${bb_e(titre)}</b>
		<div class="gros">${g.suivis ? bb_n(g.taux, 1) + " %" : "—"}</div>
		<div class="bb-sous" style="margin-bottom:6px">${__("venus dans les {0} jours", [jours])}</div>
		<div class="lg"><span>${__("Clients rappelés")}</span><b>${g.rappeles}</b></div>
		<div class="lg"><span>${__("Suivis depuis {0} jours ou plus", [jours])}</span><b>${g.suivis}</b></div>
		<div class="lg"><span>${__("Venus parmi eux")}</span><b>${g.venus}</b></div>
		<div class="lg"><span>${__("Marge de leurs entretiens")}</span><b>${bb_n(g.marge, 0)} DT</b></div>
		<div class="lg"><span>${__("Marge par client rappelé")}</span><b>${bb_n(g.marge_par_client, 1)} DT</b></div>
		${classe === "avec" ? `<div class="lg"><span>${__("Remise accordée")}</span><b>${bb_n(g.remise, 0)} DT</b></div>` : ""}
		${g.rappeles > g.suivis ? `<div class="bb-sous" style="margin:6px 0 0">${__("{0} rappelés depuis moins de {1} jours, pas encore comptés ({2} déjà venus en tout).", [g.rappeles - g.suivis, jours, g.deja_venus])}</div>` : ""}
	</div>`;
}

function bb_table(lignes, premier) {
	if (!lignes.length) return `<div class="bb-vide">${__("Aucun bon pour l’instant.")}</div>`;
	return `<table class="bb-table"><thead><tr><th>${bb_e(premier)}</th><th>${__("Offerts")}</th><th>${__("En cours")}</th>
		<th>${__("Utilisés")}</th><th>${__("Expirés")}</th><th>${__("Annulés")}</th><th>${__("Utilisés / finis")}</th><th>${__("Remise accordée")}</th></tr></thead><tbody>
		${lignes.map((l) => `<tr><td>${bb_e(l.titre)}</td><td>${l.offerts}</td><td>${l.en_cours}</td><td>${l.utilises}</td><td>${l.expires}</td>
			<td>${l.annules}</td><td>${l.utilises + l.expires ? bb_n(l.taux, 1) + " %" : "—"}</td><td>${bb_n(l.remise, 3)} DT</td></tr>`).join("")}
		</tbody></table>`;
}

async function bb_charger($main) {
	$main.data("charge", 1);
	const r = (await frappe.call({ method: "customization_app.bons_bilan.bilan" })).message || {};
	const rg = r.reglage || {}, jours = r.jours_suivi || 30, fd = r.fidelite || {}, os = r.offre_site || {}, rt = r.retour || {}, hs = r.hors || {}, st = r.suite || {};
	// La remise en service (06/12/2026) : ce que le 3e SMS offre à ceux qui ne font pas d’entretien — tout est réglable.
	const offre_retour = (rt.type === "Montant fixe" ? __("{0} DT de réduction sur la main d’œuvre", [bb_n(rt.montant, 0)]) : __("la main d’œuvre offerte"))
		+ (rt.complet ? " " + __("s’ils changent tous les filtres dus sur leur machine") : "");
	// 📅 le jour de départ des envois automatiques (3e SMS, bon de fidélité, remise en service) : un seul, changé d’ici (07/12/2026)
	const bouton_date = r.peut_regler ? `<button class="btn btn-default btn-sm bb-date">📅 ${__("Changer la date de départ")}</button> ` : "";
	const depart = r.attente ? bb_e(r.attente) : (r.debut ? __("Envois automatiques commencés le {0}.", [frappe.datetime.str_to_user(r.debut)]) : "");
	const hs_at = hs.attente || {}, hs_attend = (!hs.filtres || hs_at.filtres) && (!hs.remise || hs_at.remise);
	const titres_segments = {
		"Premier entretien": __("Premier entretien (n’a jamais payé d’entretien) — remise en service"),
		"Retour": __("Retour (plus d’entretien payé depuis {0} mois) — remise en service", [rt.mois || 12]),
		"Déjà client": __("Déjà client (seulement en retard) — rappel sans bon"),
	};
	const vide = !(r.essai || []).some((s) => s.avec.rappeles + s.sans.rappeles);
	$main.html(`
		<div class="bb-bloc">
			<h3>${__("Le 3e SMS de relance d’entretien")} <span class="bb-etat ${rg.actif && !r.attente ? "on" : "off"}">${!rg.actif ? __("Éteint") : r.attente ? __("En attente") : __("En marche")}</span></h3>
			<div class="bb-sous">${__("{0} jours après le 2e SMS, sans entretien ni rendez-vous : un dernier rappel, {1} clients par jour au plus. Le bon va à ceux qui ne font pas d’entretien — jamais payé, ou plus rien depuis {2} mois : {3} % d’entre eux, tirés au sort, y trouvent {4} (valable {5} jours{6}) ; les autres reçoivent le même rappel sans bon. Un client seulement en retard reçoit le rappel sans bon.",
				[rg.delai, rg.max_par_jour, rt.mois || 12, bb_n(rg.part_bon, 0), offre_retour, rg.validite, rt.une_fois ? __(", une seule fois par client") : ""])}
				${r.attente ? `<br><b>${bb_e(r.attente)} ${__("Aucun 3e SMS avant ce jour. « Offrir un bon » à la main marche déjà.")}</b>` : (depart ? `<br><b>${depart}</b>` : "")}
				${rg.actif ? "" : `<br><b>${__("Rien ne part tant que la case « Envoyer le 3e SMS » du réglage des bons n’est pas cochée.")}</b>`}</div>
			${bouton_date}<button class="btn btn-default btn-sm bb-voir">${__("Qui le recevrait au prochain passage ?")}</button>
			<div class="bb-apercu"></div>
			${vide ? `<div class="bb-vide" style="margin-top:10px">${__("Aucun 3e SMS envoyé pour l’instant : les résultats apparaîtront ici.")}</div>`
				: (r.essai || []).map((s) => `<div class="bb-seg"><h4>${bb_e(titres_segments[s.segment] || s.segment)}</h4>
					<div class="bb-duo">${s.sans_essai ? "" : bb_groupe(__("Avec bon"), s.avec, "avec", jours)}${bb_groupe(s.sans_essai ? __("Rappel sans bon") : __("Sans bon (même rappel)"), s.sans, "", jours)}</div>
					<div class="bb-verdict ${bb_e(s.verdict.ton)}">${bb_e(s.verdict.phrase)}</div></div>`).join("")}
		</div>
		<div class="bb-bloc">
			<h3>${__("Le bon de fidélité des clients « Fiable »")} <span class="bb-etat ${fd.actif && !r.attente ? "on" : "off"}">${!fd.actif ? __("Éteint") : r.attente ? __("En attente") : __("En marche")}</span></h3>
			<div class="bb-sous">${__("Un client au badge « Fiable » qui paie un entretien{0} reçoit le lendemain matin un SMS de remerciement avec un bon de {1} DT sur son prochain entretien, s’il revient à temps : au plus tard {2} mois après cet entretien (un rendez-vous pris avant cette date garde le bon jusqu’au jour du rendez-vous).{3}{4} Gouvernorats : {5}. Pas de bon pour un pro, un client du partenaire, un client qui doit de l’argent ou qui a déjà un bon.",
				[fd.plein_tarif ? " " + __("à plein tarif (sans bon)") : "", bb_n(fd.montant, 0), fd.mois,
					fd.grand ? " " + __("Réservé au grand entretien de l’année (T33, minéral ou alcalin à changer).") : "",
					fd.complet ? " " + __("Le bon ne se retire que si tous les filtres dus sont changés.") : "",
					bb_e((fd.zone || []).join(", ") || __("tous"))])}
				${depart ? `<br><b>${depart}</b>` : ""}</div>
			${bouton_date}<button class="btn btn-default btn-sm bb-fidelite">${r.attente ? __("Qui l’aurait reçu cette semaine ?") : __("Qui le recevrait au prochain passage ?")}</button>
			<div class="bb-apercu-fidelite bb-apercu"></div>
		</div>
		<div class="bb-bloc">
			<h3>${__("L’offre du site des clients hors secteur")} <span class="bb-etat ${os.actif && !os.attente ? "on" : "off"}">${!os.actif ? __("Éteinte") : os.attente ? __("En attente") : __("En marche")}</span></h3>
			<div class="bb-sous">${__("Un client hors secteur dont les filtres sont dus et qui n’a rien commandé {0} jours après le 2e SMS reçoit, par SMS et par e-mail, un code de {1} % à saisir sur le site, valable {2} jours, une seule fois ({3} clients par jour au plus). {4}",
				[rg.delai, bb_n(os.pourcent), os.jours, os.max_par_jour, os.panier_max > 0 ? __("Le code ne vaut que pour un panier de {0} DT au plus.", [bb_n(os.panier_max, 0)]) : __("Le code vaut sur tout le panier.")])}
				${os.fait_seul ? "<br>" + __("Elle va aussi aux clients de nos secteurs au badge « Fait lui-même » (ils achètent leurs cartouches et les changent eux-mêmes).") : ""}
				<br><b>${os.attente ? bb_e(os.attente) : __("Commencée le {0}.", [frappe.datetime.str_to_user(os.debut)])}</b></div>
			${os.peut_regler ? `<button class="btn btn-default btn-sm bb-site-date">📅 ${__("Changer la date de départ")}</button> ` : ""}
			<button class="btn btn-default btn-sm bb-site">${__("Qui la recevrait au prochain passage ?")}</button>
			<div class="bb-apercu-site bb-apercu"></div>
		</div>
		<div class="bb-bloc">
			<h3>${__("Les clients « Hors service »")} <span class="bb-etat ${hs.actif && !hs_attend ? "on" : "off"}">${!hs.actif ? __("Éteint") : hs_attend ? __("En attente") : __("En marche")}</span></h3>
			<div class="bb-sous">${__("Leur fiche dit « Non » à l’entretien et ils n’ont rien payé depuis un an : sans ce passage, ils ne reçoivent plus rien. {0} {1} Rien pour un client qui n’a plus d’appareil, qui refuse les SMS ou qui doit de l’argent. {2} clients par jour au plus, pas deux envois en moins de {3} mois.",
				[hs.filtres ? __("« Fait lui-même » et vrais refus : le code de l’offre du site ({0} % sur une commande), à partir du jour de départ de l’offre du site.", [bb_n(os.pourcent)]) : "",
					hs.remise ? __("Injoignables et réponses jamais triées : un seul SMS « Remise en service » ({0}), puis plus rien.", [offre_retour]) : "",
					hs.max_par_jour, hs.mois])}
				${hs.filtres && hs_at.filtres ? "<br><b>" + __("Codes filtres : {0}", [bb_e(hs_at.filtres)]) + "</b>" : ""}
				${hs.remise && hs_at.remise ? "<br><b>" + __("Remise en service : {0}", [bb_e(hs_at.remise)]) + "</b>" : ""}</div>
			${hs.remise ? bouton_date : ""}<button class="btn btn-default btn-sm bb-hors">${__("Qui recevrait quoi au prochain passage ?")}</button>
			<div class="bb-apercu-hors bb-apercu"></div>
		</div>
		<div class="bb-bloc">
			<h3>${__("Le code filtres après un rappel sans réponse")} <span class="bb-etat ${st.actif && !os.attente ? "on" : "off"}">${!st.actif ? __("Éteint") : os.attente ? __("En attente") : __("En marche")}</span></h3>
			<div class="bb-sous">${__("{0} jours après le 3e SMS ou le SMS de réveil, le client qui n’a ni commandé ni pris rendez-vous reçoit, par SMS et par e-mail, le code de l’offre du site ({1} % sur une commande, valable {2} jours). {3} clients par jour au plus, pas deux codes filtres en moins de {4} mois. Ce client reste dans les listes d’appel. Jamais deux SMS au même client en moins de 7 jours.",
				[st.delai, bb_n(os.pourcent), os.jours, st.max_par_jour, st.mois])}
				<br>${st.reveil_remise ? __("Clients « À requalifier » : le SMS de réveil porte la remise en service ({0}) quand le client y a droit ; les autres reçoivent le réveil simple.", [offre_retour]) : __("Le SMS de réveil des clients « À requalifier » reste un simple rappel (case décochée dans le réglage).")}
				${os.attente ? "<br><b>" + bb_e(os.attente) + " " + __("Le code filtres attend ce jour.") + "</b>" : ""}
				${rg.actif ? "" : "<br><b>" + __("Le code qui suit le 3e SMS ne part que si le 3e SMS part : sa case n’est pas cochée.") + "</b>"}</div>
			<button class="btn btn-default btn-sm bb-suite">${__("Qui recevrait le code au prochain passage ?")}</button>
			<button class="btn btn-default btn-sm bb-reveil">${__("Qui serait réveillé au prochain passage ?")}</button>
			<div class="bb-apercu-suite bb-apercu"></div>
		</div>
		<div class="bb-bloc bb-campagne"><h3>${__("Campagne : les clients qui n’ont jamais commandé")}</h3>
			<div class="bb-sous">${__("Calcul…")}</div></div>
		<div class="bb-bloc bb-avis"><h3>${__("Avis après entretien")}</h3>
			<div class="bb-sous">${__("Calcul…")}</div></div>
		<div class="bb-bloc"><h3>${__("Les bons par motif")}</h3>
			<div class="bb-sous">${__("« Utilisés / finis » : parmi les bons utilisés ou expirés, la part qui a servi.")}</div>${bb_table(r.motifs || [], __("Motif"))}</div>
		<div class="bb-bloc"><h3>${__("Les bons offerts à la main, par personne")}</h3>${bb_table(r.personnes || [], __("Offert par"))}</div>`);

	bb_campagne($main);
	bb_avis($main);

	$main.find(".bb-date").on("click", () => {
		frappe.prompt([{ fieldname: "date", fieldtype: "Date", label: __("Les envois automatiques commencent le"), default: r.debut, reqd: 1,
			description: __("Une seule date pour le 3e SMS, le bon de fidélité et la remise en service (clients « Hors service », SMS de réveil). Avant ce jour, rien ne part. L’offre du site et le SMS d’avis ont chacun leur date, sur leur bloc.") }],
			async (v) => {
				await frappe.call({ method: "customization_app.bons_reduction.changer_la_date", type: "POST", args: { date: v.date } });
				frappe.show_alert({ message: __("Date de départ enregistrée."), indicator: "green" });
				bb_charger($main);
			}, __("Date de départ des envois automatiques"), __("Enregistrer"));
	});

	// 📅 la date de départ de l’offre du site : il la règle lui-même, selon ses arrivages (06/12/2026)
	$main.find(".bb-site-date").on("click", () => {
		frappe.prompt([{ fieldname: "date", fieldtype: "Date", label: __("L’offre du site commence le"), default: os.debut, reqd: 1,
			description: __("Avant ce jour, aucun code ne part. Cette date ne change rien au 3e SMS ni au bon de fidélité.") }],
			async (v) => {
				await frappe.call({ method: "customization_app.offre_site.changer_la_date", type: "POST", args: { date: v.date } });
				frappe.show_alert({ message: __("Date de départ enregistrée."), indicator: "green" });
				bb_charger($main);
			}, __("Date de départ de l’offre du site"), __("Enregistrer"));
	});

	$main.find(".bb-site").on("click", async function () {
		const $b = $(this).prop("disabled", true), texte = $b.text();
		$b.text(__("Calcul…"));
		try {
			const a = (await frappe.call({ method: "customization_app.offre_site.apercu" })).message || {};
			const e = a.ecartes || {};
			const motifs = [["a_commande", __("ont commandé depuis le 2e SMS")], ["zone_partenaire", __("dans le gouvernorat d’un partenaire")], ["hors_relance", __("hors relance (perdu, à requalifier, partenaire, reporté)")],
				["pro", __("pros")], ["refus_sms", __("refusent les SMS")], ["sans_mobile", __("sans numéro de mobile")], ["deja_offert", __("offre déjà reçue depuis un an")],
				["bon_en_cours", __("ont déjà un bon")], ["paiement", __("doivent de l’argent ou à surveiller")]]
				.filter((m) => e[m[0]]).map((m) => `${e[m[0]]} ${m[1]}`).join(" · ");
			$main.find(".bb-apercu-site").html(`<div class="bb-sous" style="margin:0 0 6px"><b>${__("{0} clients au prochain passage", [a.candidats])}</b>
				${e.en_attente ? " — " + __("{0} autres attendent les jours suivants (limite du jour)", [e.en_attente]) : ""}.
				${motifs ? "<br>" + __("Écartés : {0}.", [motifs]) : ""}</div>
				${(a.exemples || []).map((x) => `<div class="bb-sms"><span class="q">${bb_e(x.nom)}${x.gouvernorats ? " — " + bb_e(x.gouvernorats) : ""} (2e SMS le ${bb_e(frappe.datetime.str_to_user(x.sms2_le))})</span>${bb_e(x.sms)}</div>`).join("")}`);
		} finally { $b.prop("disabled", false).text(texte); }
	});

	$main.find(".bb-hors").on("click", async function () {
		const $b = $(this).prop("disabled", true), texte = $b.text();
		$b.text(__("Calcul…"));
		try {
			const a = (await frappe.call({ method: "customization_app.hors_service.apercu" })).message || {};
			const e = a.ecartes || {}, at = a.attente || {};
			const motifs = [["sans_appareil", __("n’ont plus d’appareil")], ["refus_sms", __("refusent les SMS")], ["sans_mobile", __("sans numéro de mobile")],
				["exclu", __("pros ou clients du partenaire")], ["bon_en_cours", __("ont déjà un bon")], ["deja_recu", __("déjà servis")], ["paiement", __("doivent de l’argent ou à surveiller")]]
				.filter((m) => e[m[0]]).map((m) => `${e[m[0]]} ${m[1]}`).join(" · ");
			$main.find(".bb-apercu-hors").html(`<div class="bb-sous" style="margin:0 0 6px"><b>${__("{0} clients à servir en tout : {1} codes filtres, {2} remises en service", [e.total || 0, e.filtres || 0, e.remise || 0])}</b>
				— ${__("{0} au prochain passage", [a.candidats])}.
				${motifs ? "<br>" + __("Écartés : {0}.", [motifs]) : ""}
				${at.filtres ? "<br><b>" + bb_e(at.filtres) + "</b>" : ""}${at.remise ? "<br><b>" + bb_e(at.remise) + "</b>" : ""}</div>
				${(a.exemples || []).map((x) => `<div class="bb-sms"><span class="q">${bb_e(x.nom)} — ${x.envoi === "filtres" ? __("code filtres") : __("remise en service")} — ${bb_e(x.reponse)}</span>${bb_e(x.sms)}</div>`).join("")}`);
		} finally { $b.prop("disabled", false).text(texte); }
	});

	// le rythme des SMS (06/12/2026) : code filtres 30 jours après un rappel, réveil avec remise en service
	$main.find(".bb-suite").on("click", async function () {
		const $b = $(this).prop("disabled", true), texte = $b.text();
		$b.text(__("Calcul…"));
		try {
			const a = (await frappe.call({ method: "customization_app.suite_filtres.apercu" })).message || {};
			const e = a.ecartes || {};
			const motifs = [["revenu", __("ont commandé ou sont revenus depuis le rappel")], ["rendez_vous", __("ont un rendez-vous")],
				["perdu", __("perdus ou « Non » à l’entretien")], ["refus_sms", __("refusent les SMS")], ["sans_mobile", __("sans numéro de mobile")],
				["exclu", __("pros ou clients du partenaire")], ["zone_partenaire", __("dans le gouvernorat d’un partenaire")],
				["sms_recent", __("ont un SMS de relance à moins de 7 jours")], ["bon_en_cours", __("ont encore un bon valable")],
				["deja_recu", __("code filtres déjà reçu")], ["paiement", __("doivent de l’argent ou à surveiller")]]
				.filter((m) => e[m[0]]).map((m) => `${e[m[0]]} ${m[1]}`).join(" · ");
			$main.find(".bb-apercu-suite").html(`<div class="bb-sous" style="margin:0 0 6px"><b>${__("{0} clients au prochain passage", [a.candidats || 0])}</b>${e.en_attente ? " — " + __("{0} autres attendent les jours suivants (limite du jour)", [e.en_attente]) : ""}.
				${motifs ? "<br>" + __("Écartés : {0}.", [motifs]) : ""}
				${a.attente ? "<br><b>" + bb_e(a.attente) + "</b>" : ""}</div>
				${(a.exemples || []).map((x) => `<div class="bb-sms"><span class="q">${bb_e(x.nom)} — ${x.source === "3e SMS" ? __("3e SMS") : __("SMS de réveil")} ${__("le")} ${bb_e(frappe.datetime.str_to_user(x.rappel_le))}</span>${bb_e(x.sms)}</div>`).join("")}`);
		} finally { $b.prop("disabled", false).text(texte); }
	});

	$main.find(".bb-reveil").on("click", async function () {
		const $b = $(this).prop("disabled", true), texte = $b.text();
		$b.text(__("Calcul…"));
		try {
			const a = (await frappe.call({ method: "customization_app.Maintenance.sms_reveil.apercu" })).message || {};
			const e = a.sans_remise || {};
			const motifs = [["pas_commence", __("les envois automatiques n’ont pas commencé")], ["eteint", __("case décochée")],
				["hors_service", __("clients « Hors service » (servis à part)")], ["fait_lui_meme", __("font l’entretien eux-mêmes")],
				["hors_secteur", __("hors secteur")], ["hors_zone", __("hors de nos gouvernorats")], ["main_oeuvre_chere", __("main d’œuvre au-dessus du plafond, ou plusieurs appareils")],
				["entretien_recent", __("entretien payé récemment")], ["deja_remis", __("remise en service déjà reçue")], ["bon_en_cours", __("ont déjà un bon")],
				["exclu", __("pros ou clients du partenaire")], ["paiement", __("doivent de l’argent ou à surveiller")]]
				.filter((m) => e[m[0]]).map((m) => `${e[m[0]]} ${m[1]}`).join(" · ");
			$main.find(".bb-apercu-suite").html(`<div class="bb-sous" style="margin:0 0 6px"><b>${__("{0} clients « À requalifier » au prochain passage, dont {1} avec la remise en service", [a.candidats || 0, a.avec_remise || 0])}</b>
				— ${__("premier réveil {0} jours après le dernier appel, puis un par an ; {1} par jour au plus", [a.jours, a.par_jour])}.
				${motifs ? "<br>" + __("Réveil simple : {0}.", [motifs]) : ""}</div>
				${(a.exemples || []).map((x) => `<div class="bb-sms"><span class="q">${bb_e(x.nom)} — ${x.remise ? __("remise en service") : __("réveil simple")}</span>${bb_e(x.sms)}</div>`).join("")}`);
		} finally { $b.prop("disabled", false).text(texte); }
	});

	$main.find(".bb-fidelite").on("click", async function () {
		const $b = $(this).prop("disabled", true), texte = $b.text();
		$b.text(__("Calcul…"));
		try {
			const a = (await frappe.call({ method: "customization_app.bon_fidelite.apercu" })).message || {};
			const e = a.ecartes || {};
			const motifs = [["pas_fiable", __("n’ont pas le badge « Fiable »")], ["hors_zone", __("hors des gouvernorats concernés")], ["exclu", __("pros ou clients du partenaire")],
				["paiement", __("doivent de l’argent ou à surveiller")], ["bon_en_cours", __("ont déjà un bon")], ["deja_remercie", __("déjà remerciés pour cet entretien")],
				["avec_bon", __("entretien payé avec un bon (pas à plein tarif)")], ["petit_entretien", __("prochain entretien sans filtre annuel à changer")]]
				.filter((m) => e[m[0]]).map((m) => `${e[m[0]]} ${m[1]}`).join(" · ");
			$main.find(".bb-apercu-fidelite").html(`<div class="bb-sous" style="margin:0 0 6px"><b>${__("{0} clients, sur les entretiens payés depuis {1} jours", [a.candidats, a.jours])}</b>.
				${motifs ? "<br>" + __("Écartés : {0}.", [motifs]) : ""}</div>
				${(a.exemples || []).map((x) => `<div class="bb-sms"><span class="q">${bb_e(x.nom)} — ${__("entretien du {0}", [bb_e(frappe.datetime.str_to_user(x.le))])}${x.gouvernorat ? " — " + bb_e(x.gouvernorat) : ""}</span>${bb_e(x.sms || __("(refuse les SMS : bon créé sans SMS)"))}</div>`).join("")}`);
		} finally { $b.prop("disabled", false).text(texte); }
	});

	$main.find(".bb-voir").on("click", async function () {
		const $b = $(this).prop("disabled", true).text(__("Calcul…"));
		try {
			const a = (await frappe.call({ method: "customization_app.relance_bon.apercu" })).message || {};
			const e = a.ecartes || {};
			const motifs = [["paiement", __("doivent de l’argent ou à surveiller")], ["rendez_vous", __("rendez-vous récent ou pris")], ["entretien_fait", __("entretien déjà payé")], ["fait_lui_meme", __("font l’entretien eux-mêmes (réponse à l’appel ou badge)")],
				["hors_relance", __("hors relance (Non, à requalifier, partenaire, reporté)")], ["hors_secteur", __("hors secteur")], ["hors_zone", __("hors des gouvernorats concernés")], ["main_oeuvre_chere", __("main d’œuvre au-dessus du plafond d’un bon")],
				["pro", __("pros")], ["refus_sms", __("refusent les SMS")], ["sans_mobile", __("sans numéro de mobile")], ["deja_rappele", __("3e SMS déjà reçu depuis un an")],
				["bon_en_cours", __("ont déjà un bon")], ["bon_recent", __("bon de relance depuis un an")], ["sms_du_jour", __("SMS 1 ou 2 parti aujourd’hui")]]
				.filter((m) => e[m[0]]).map((m) => `${e[m[0]]} ${m[1]}`).join(" · ");
			$main.find(".bb-apercu").html(`<div class="bb-sous" style="margin:0 0 6px"><b>${__("{0} clients au prochain passage", [a.candidats])}</b>
				${e.en_attente ? " — " + __("{0} autres attendent les jours suivants (limite du jour)", [e.en_attente]) : ""}.
				${motifs ? "<br>" + __("Écartés : {0}.", [motifs]) : ""}<br>${__("Le tirage affiché est un exemple : il est refait au vrai passage.")}</div>
				${(a.exemples || []).slice(0, 6).map((x) => `<div class="bb-sms"><span class="q">${bb_e(x.nom)} — ${bb_e(x.segment)} — ${bb_e(x.groupe)} (2e SMS le ${bb_e(frappe.datetime.str_to_user(x.sms2_le))})</span>${bb_e(x.sms)}</div>`).join("")}`);
		} finally { $b.prop("disabled", false).text(__("Qui le recevrait au prochain passage ?")); }
	});
}

// ── Campagne « jamais commandé » (05/12/2026, customization_app.offre_site) ──
// Un code de réduction pour leur prochaine commande, à tous les clients non pros qui n’ont jamais commandé. Elle ne part
// que lancée ici (direction), et s’écoule à raison de N clients par jour, au passage du matin.
async function bb_campagne($main, etat) {
	const $bloc = $main.find(".bb-campagne");
	let c = etat;
	try {
		c = c || (await frappe.call({ method: "customization_app.offre_site.etat_campagne" })).message || {};
	} catch (e) {
		$bloc.find(".bb-sous").text(__("La campagne n’a pas pu être lue."));
		return;
	}
	const e = c.ecartes || {};
	const motifs = [["refus_sms", __("refusent les SMS")], ["sans_mobile", __("sans numéro de mobile")], ["partenaire", __("clients du partenaire")],
		["numero_d_un_acheteur", __("même numéro qu’un client qui a déjà commandé")], ["homonyme", __("même nom qu’un client qui a déjà commandé")],
		["numero_en_double", __("fiches en double")], ["fiche_d_essai", __("fiches d’essai")], ["bon_en_cours", __("ont déjà un bon")]]
		.filter((m) => e[m[0]]).map((m) => `${e[m[0]]} ${m[1]}`).join(" · ");
	const jours = c.max_par_jour > 0 ? Math.ceil(c.reste / c.max_par_jour) : 0;
	const direction = frappe.user.has_role("System Manager");
	$bloc.html(`<h3>${__("Campagne : les clients qui n’ont jamais commandé")} <span class="bb-etat ${c.lancee_le ? "on" : "off"}">${c.lancee_le ? __("En marche") : __("Pas lancée")}</span></h3>
		<div class="bb-sous">${__("Tout client non pro qui n’a jamais commandé reçoit, par SMS et par e-mail, un code de {0} % pour sa prochaine commande, valable {1} jours, une seule fois. Le code vaut sur le site (livraison comprise) et sur une commande saisie ici ; jamais sur l’installation. {2} clients par jour au plus, au passage du matin.",
			[bb_n(c.pourcent), c.jours, c.max_par_jour])}
			${c.redite_mois > 0 ? __("À un nouveau lancement, un client qui n’a toujours pas commandé reçoit un nouveau code si le sien a plus de {0} mois.", [c.redite_mois])
				: __("Un client ne reçoit jamais de deuxième code.")}
			<br><b>${__("{0} clients restent à servir", [c.reste])}</b>${jours ? " — " + __("environ {0} jours d’envoi", [jours]) : ""}.
			${c.envoyes ? __("{0} codes déjà envoyés, {1} utilisés.", [c.envoyes, c.utilises]) : ""}
			${c.lancee_le ? "<br>" + __("Lancée le {0}.", [bb_e(frappe.datetime.str_to_user(c.lancee_le))]) : ""}
			${motifs ? "<br>" + __("Écartés : {0}.", [motifs]) : ""}</div>
		${direction ? (c.lancee_le
			? `<button class="btn btn-default btn-sm bb-campagne-arreter">${__("Arrêter la campagne")}</button>`
			: `<button class="btn btn-primary btn-sm bb-campagne-lancer">${__("Lancer la campagne")}</button>`) : ""}
		<div class="bb-apercu" style="margin-top:8px">${(c.exemples || []).slice(0, 3).map((x) => `<div class="bb-sms"><span class="q">${bb_e(x.nom)}</span>${bb_e(x.sms)}</div>`).join("")}</div>`);
	$bloc.find(".bb-campagne-lancer").on("click", () => {
		frappe.confirm(__("Lancer la campagne ? À partir du prochain passage du matin (10 h 15), {0} clients par jour recevront un vrai SMS avec un code de {1} %, jusqu’à ce que les {2} clients soient servis.", [c.max_par_jour, bb_n(c.pourcent), c.reste]),
			async () => bb_campagne($main, (await frappe.call({ method: "customization_app.offre_site.lancer_campagne", type: "POST" })).message));
	});
	$bloc.find(".bb-campagne-arreter").on("click", () => {
		frappe.confirm(__("Arrêter la campagne ? Plus aucun code ne partira ; ceux déjà envoyés restent valables."),
			async () => bb_campagne($main, (await frappe.call({ method: "customization_app.offre_site.arreter_campagne", type: "POST" })).message));
	});
}

// ── Avis après entretien (06/12/2026, customization_app.avis_entretien) ──
// Le lendemain d’un entretien payé, un SMS demande au client s’il est content : « Content » → la fiche Google,
// « Pas content » → les personnes du réglage sont prévenues. Ici : l’état, les réponses par technicien, les mécontents.
async function bb_avis($main, etat) {
	const $bloc = $main.find(".bb-avis");
	let a = etat;
	try {
		a = a || (await frappe.call({ method: "customization_app.avis_entretien.bilan" })).message || {};
	} catch (e) {
		$bloc.find(".bb-sous").text(__("Les avis n’ont pas pu être lus."));
		return;
	}
	const t = (a.resume || {}).total || {}, tech = (a.resume || {}).techniciens || [];
	const ligne = (l) => `<tr><td>${bb_e(l.titre)}</td><td>${l.envoyes}</td><td>${l.reponses}${l.envoyes ? " (" + bb_n(l.taux_reponse, 1) + " %)" : ""}</td>
		<td>${l.contents}</td><td>${l.pas_contents}</td><td>${l.google}</td></tr>`;
	$bloc.html(`<h3>${__("Avis après entretien")} <span class="bb-etat ${a.actif && !a.attente ? "on" : "off"}">${!a.actif ? __("Éteint") : a.attente ? __("En attente") : __("En marche")}</span></h3>
		<div class="bb-sous">${__("{0} après un entretien payé, le client reçoit un SMS court avec un lien : « Content » le mène à notre fiche Google, « Pas content » lui laisse dire pourquoi. Envoyé à : {1}. {2} clients par jour au plus{3}. Jamais à un pro, à un client du partenaire ni à un client qui refuse les SMS. Aucun bon n’est donné contre un avis.",
			[a.delai === 1 ? __("Le lendemain matin") : __("{0} jours", [a.delai]), "<b>" + bb_e(__(a.public)).toLowerCase() + "</b>", a.max_par_jour,
				a.redite > 0 ? __(", pas deux SMS au même client en moins de {0} mois", [a.redite]) : ""])}
			<br>${__("Un client pas content prévient : {0}.", [bb_e((a.prevenus || []).join(", ") || __("personne (à régler)"))])}
			<br><b>${a.attente ? bb_e(a.attente) : __("Commencés le {0}.", [frappe.datetime.str_to_user(a.debut)])}</b>
			${a.lien ? "" : "<br><b>" + __("Le lien de la fiche Google manque : rien ne part.") + "</b>"}</div>
		${a.peut_regler ? `<button class="btn btn-default btn-sm bb-avis-regler">⚙️ ${__("Régler la date, le public, le lien")}</button> ` : ""}
		<button class="btn btn-default btn-sm bb-avis-voir">${a.attente ? __("Qui l’aurait reçu cette semaine ?") : __("Qui le recevrait au prochain passage ?")}</button>
		<div class="bb-apercu bb-apercu-avis"></div>
		${t.envoyes ? `<div class="bb-seg"><table class="bb-table"><thead><tr><th>${__("Technicien")}</th><th>${__("SMS envoyés")}</th><th>${__("Réponses")}</th>
				<th>${__("Contents")}</th><th>${__("Pas contents")}</th><th>${__("Ont ouvert Google")}</th></tr></thead>
				<tbody>${tech.map(ligne).join("")}${tech.length > 1 ? ligne(Object.assign({}, t, { titre: __("Tous") })) : ""}</tbody></table></div>`
			: `<div class="bb-vide" style="margin-top:10px">${__("Aucun SMS d’avis envoyé pour l’instant : les réponses apparaîtront ici.")}</div>`}
		${(a.mecontents || []).length ? `<div class="bb-seg"><h4>${__("Les derniers clients pas contents")}</h4>
			${a.mecontents.map((m) => `<div class="bb-sms"><span class="q">${bb_e(m.nom)} — ${__("entretien du {0}", [bb_e(frappe.datetime.str_to_user(m.le))])}${m.technicien ? " — " + bb_e(m.technicien) : ""}
				— ${m.traite ? "✅ " + __("traité par {0}", [bb_e(m.traite_par)]) : "⏳ " + __("à rappeler")}</span>${bb_e(m.commentaire || __("(il n’a rien écrit)"))}${m.suite ? "\n→ " + bb_e(m.suite) : ""}</div>`).join("")}</div>` : ""}`);

	$bloc.find(".bb-avis-regler").on("click", () => {
		frappe.prompt([
			{ fieldname: "date", fieldtype: "Date", label: __("Les SMS d’avis commencent le"), default: a.debut, reqd: 1,
				description: __("Avant ce jour, aucun SMS d’avis ne part.") },
			{ fieldname: "public", fieldtype: "Select", label: __("À qui"), options: (a.publics || []).join("\n"), default: a.public, reqd: 1,
				description: __("Pour commencer petit : d’abord les clients fiables, puis élargir.") },
			{ fieldname: "lien", fieldtype: "Data", label: __("Lien de notre fiche Google (donner un avis)"), default: a.lien, reqd: 1 }],
			async (v) => {
				const r = (await frappe.call({ method: "customization_app.avis_entretien.regler", type: "POST", args: v })).message;
				frappe.show_alert({ message: __("Réglage enregistré."), indicator: "green" });
				bb_avis($main, r);
			}, __("Régler le SMS d’avis"), __("Enregistrer"));
	});

	$bloc.find(".bb-avis-voir").on("click", async function () {
		const $b = $(this).prop("disabled", true), texte = $b.text();
		$b.text(__("Calcul…"));
		try {
			const x = (await frappe.call({ method: "customization_app.avis_entretien.apercu" })).message || {};
			const e = x.ecartes || {};
			const motifs = [["public", __("hors du public choisi (badge)")], ["deja_demande", __("avis déjà demandé")], ["exclu", __("pros ou clients du partenaire")],
				["refus_sms", __("refusent les SMS")], ["sans_mobile", __("sans numéro de mobile")]]
				.filter((m) => e[m[0]]).map((m) => `${e[m[0]]} ${m[1]}`).join(" · ");
			$bloc.find(".bb-apercu-avis").html(`<div class="bb-sous" style="margin:0 0 6px"><b>${__("{0} clients, sur les entretiens payés depuis {1} jours", [x.candidats, x.jours])}</b>
				${e.en_attente ? " — " + __("{0} autres attendent les jours suivants (limite du jour)", [e.en_attente]) : ""}.
				${motifs ? "<br>" + __("Écartés : {0}.", [motifs]) : ""}</div>
				${(x.exemples || []).map((c) => `<div class="bb-sms"><span class="q">${bb_e(c.nom)} — ${__("entretien du {0}", [bb_e(frappe.datetime.str_to_user(c.le))])}${c.technicien ? " — " + bb_e(c.technicien) : ""}${c.badge ? " — " + bb_e(c.badge) : ""}</span>${bb_e(c.sms)}</div>`).join("")}`);
		} finally { $b.prop("disabled", false).text(texte); }
	});
}
