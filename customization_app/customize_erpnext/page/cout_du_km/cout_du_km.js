// Coût du km (03/12/2026) : ce que coûte vraiment un km de la voiture — amortissement, intérêts du crédit, carburant,
// entretien, assurance, et si on le veut le temps du technicien au volant — comparé au prix facturé (article F-km).
// Une estimation : le prix du km reste celui de l’article (sa décision : 0,320 DT). Le calcul se fait ici ; le serveur
// (customization_app.cout_km) garde les valeurs saisies et donne les km des villes (réglage « Règles de livraison »).
// Pas de gabarit .html : une apostrophe droite y casse la page, tout est construit ici.

frappe.pages["cout-du-km"].on_page_load = function (wrapper) {
	frappe.ui.make_app_page({ parent: wrapper, title: __("Coût du km"), single_column: true });
	frappe.breadcrumbs.add({ type: "Custom", label: __("Relances, partenaires et réglages"),
		route: "/app/" + frappe.router.slug("Relances, partenaires et réglages") });
	// AJOUTER, jamais .html() sur .layout-main-section : Frappe y range la barre des filtres.
	const $main = $('<div class="ck-wrap">').appendTo($(wrapper).find(".layout-main-section"));
	cout_du_km($main);
};

// Prix officiels à la pompe (ministère de l’Énergie, inchangés depuis le 24/11/2022).
const CK_CARBURANTS = { essence: 2.525, gasoil: 2.205 };
// [clé, libellé, unité, valeur de départ, aide]
const CK_CHAMPS = [
	["prix", "Prix de la voiture", "DT", 70000],
	["apport", "Apport (payé comptant)", "DT", 0],
	["taux", "Taux du crédit", "% par an", 12],
	["duree", "Durée du crédit", "ans", 5],
	["garde", "Amortie sur", "ans", 5, "durée de vie comptée"],
	["revente", "Revendue à", "% du prix", 0, "0 = amortie entièrement"],
	["kman", "Km par an", "km", 30000],
	["conso", "Consommation", "L/100 km", 9],
	["carbu", "Carburant", "", null],
	["litre", "Prix du litre", "DT", 2.525],
	["entretien", "Entretien, pneus, freins", "DT par an", 2000, "vidanges, pneus, réparations"],
	["assurance", "Assurance, vignette, visite", "DT par an", 3000],
	["salaire", "Technicien au volant (facultatif)", "DT par mois, chargé", 0, "0 = la voiture seule"],
	["heures", "Heures de travail par mois", "h", 208],
	["vitesse", "Vitesse moyenne sur route", "km/h", 80],
];

function ck_num(s) {
	if (s === undefined || s === null) return 0;
	const n = Number(String(s).replace(/\s/g, "").replace(",", "."));
	return Number.isFinite(n) ? n : 0;
}

function ck_fmt(v, dec) {
	return Number(v || 0).toLocaleString("fr-FR", { minimumFractionDigits: dec || 0, maximumFractionDigits: dec || 0 });
}

// Le calcul, sans écran : {parts: [[libellé, DT/km]], total, mensualite, interets}.
function ck_calculer(v) {
	const n = (k) => ck_num(v[k]);
	const prix = n("prix"), emprunt = Math.max(0, prix - n("apport")), r = n("taux") / 1200, mois = Math.round(n("duree") * 12);
	const mensualite = emprunt > 0 && mois > 0 ? (r > 0 ? (emprunt * r) / (1 - Math.pow(1 + r, -mois)) : emprunt / mois) : 0;
	const interets = Math.max(0, mensualite * mois - emprunt);
	const km_total = n("kman") * n("garde"), kman = n("kman");
	const parts = [
		[__("Amortissement de la voiture"), km_total > 0 ? (prix - (prix * n("revente")) / 100) / km_total : 0],
		[__("Intérêts du crédit"), km_total > 0 ? interets / km_total : 0],
		[__("Carburant"), (n("conso") / 100) * n("litre")],
		[__("Entretien, pneus, freins"), kman > 0 ? n("entretien") / kman : 0],
		[__("Assurance, vignette, visite"), kman > 0 ? n("assurance") / kman : 0],
	];
	if (n("salaire") > 0)
		parts.push([__("Temps du technicien au volant"), n("heures") > 0 && n("vitesse") > 0 ? n("salaire") / n("heures") / n("vitesse") : 0]);
	return { parts, total: parts.reduce((a, p) => a + p[1], 0), mensualite, interets };
}

function cout_du_km($main) {
	const esc = frappe.utils.escape_html;
	let info = { prix_km: 0, plafond: 0, villes: [], article_km: "F-km", liste: "Vente standard" };
	let v = {};
	const defauts = () => {
		const d = { carbu: "essence" };
		CK_CHAMPS.forEach((c) => { if (c[3] !== null) d[c[0]] = ck_fmt(c[3], c[0] === "litre" ? 3 : 0); });
		return d;
	};
	v = defauts();
	let timer = null;

	$main.html(`<style>
		.ck-wrap{max-width:1000px}
		.ck-card{background:var(--card-bg);border:1px solid var(--border-color);border-radius:10px;padding:14px 16px;margin-bottom:14px}
		.ck-card h5{margin:0 0 4px;font-weight:600}
		.ck-intro{color:var(--text-muted);margin:0 0 12px;max-width:760px}
		.ck-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px 14px}
		.ck-grid label{display:block;font-size:12.5px;font-weight:600;margin:0}
		.ck-grid label span{font-weight:400;color:var(--text-muted)}
		.ck-grid .form-control{margin-top:3px;font-size:15px;font-variant-numeric:tabular-nums}
		.ck-grid small{display:block;color:var(--text-muted);font-size:11.5px;margin-top:2px}
		.ck-res{width:100%;max-width:560px;font-variant-numeric:tabular-nums}
		.ck-res td{padding:5px 4px;border-bottom:1px solid var(--border-color)}
		.ck-res td:last-child{text-align:right;white-space:nowrap}
		.ck-res tr.ck-tot td{font-weight:700;font-size:18px;border-bottom:0}
		.ck-note{font-size:13px;color:var(--text-muted);margin-top:6px}
		.ck-big{font-size:15px;margin:8px 0 0}
		.ck-trajet{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end}
		.ck-trajet .form-control{min-width:200px}
		.ck-etat{font-size:12px;color:var(--text-muted);margin-left:8px}
	</style>
	<p class="ck-intro">${__("Ce que coûte vraiment un km de la voiture, comparé au prix du km facturé. Les valeurs de départ sont un exemple : remplace-les par les tiennes, elles sont gardées.")}</p>
	<div class="ck-card"><h5>${__("La voiture")} <span class="ck-etat"></span></h5><div class="ck-grid ck-in"></div>
		<div style="margin-top:10px"><button class="btn btn-default btn-xs ck-defaut">${__("Revenir à l’exemple")}</button></div></div>
	<div class="ck-card"><h5>${__("Coût d’un km")}</h5><table class="ck-res"></table><div class="ck-cmp"></div></div>
	<div class="ck-card"><h5>${__("Un trajet aller-retour")}</h5>
		<p class="ck-note" style="margin:0 0 8px">${__("Km aller simple du Magasin, mesurés pour chaque ville (Règles de livraison) ; l’installation hors zone facture l’aller-retour.")}</p>
		<div class="ck-trajet"><label>${__("Gouvernorat")}<select class="form-control ck-g"></select></label>
		<label>${__("Ville")}<select class="form-control ck-v"></select></label></div><div class="ck-tr"></div></div>`);

	const champ = (c) => {
		if (c[0] === "carbu")
			return `<label>${__("Carburant")}<select class="form-control" data-k="carbu">
				<option value="essence">${__("Essence sans plomb (2,525)")}</option>
				<option value="gasoil">${__("Gasoil (2,205)")}</option>
				<option value="autre">${__("Autre prix")}</option></select></label>`;
		return `<label>${esc(c[1])}${c[2] ? ` <span>(${esc(c[2])})</span>` : ""}
			<input class="form-control" data-k="${c[0]}" inputmode="decimal" autocomplete="off">${c[4] ? `<small>${esc(c[4])}</small>` : ""}</label>`;
	};
	$main.find(".ck-in").html(CK_CHAMPS.map(champ).join(""));

	const remplir = () => {
		$main.find(".ck-in [data-k]").each(function () { $(this).val(v[$(this).data("k")] ?? ""); });
	};

	const afficher = () => {
		const c = ck_calculer(v), d3 = (x) => ck_fmt(x, 3);
		$main.find(".ck-res").html(c.parts.map((p) => `<tr><td>${esc(p[0])}</td><td>${d3(p[1])} DT/km</td></tr>`).join("")
			+ `<tr class="ck-tot"><td>${__("Coût d’un km")}</td><td>${d3(c.total)} DT/km</td></tr>`);
		const prix = Number(info.prix_km || 0);
		$main.find(".ck-cmp").html(
			(c.mensualite > 0 ? `<p class="ck-note">${__("Mensualité du crédit : {0} DT ; intérêts payés : {1} DT.", [ck_fmt(c.mensualite), ck_fmt(c.interets)])}</p>` : "")
			+ `<p class="ck-big">${__("Prix du km facturé : <b>{0} DT</b> (article {1}, liste {2})", [d3(prix), esc(info.article_km), esc(info.liste)])}`
			+ (c.total > 0 && prix > 0 ? __(", soit <b>{0} %</b> du coût réel.", [Math.round((prix / c.total) * 100)]) : ".")
			+ (info.plafond > 0 ? " " + __("Plafond des frais km par commande : {0} DT.", [ck_fmt(info.plafond)]) : "") + "</p>");
		trajet(c.total);
	};

	const trajet = (cout) => {
		const g = $main.find(".ck-g").val(), vi = $main.find(".ck-v").val();
		const l = info.villes.find((x) => x.g === g && x.v === vi);
		const plus_loin = info.villes.reduce((a, x) => (!a || x.km > a.km ? x : a), null);
		const ligne = (x, titre) => {
			const ar = 2 * Math.round(x.km), reel = ar * cout, prix = Number(info.prix_km || 0);
			const facture = info.plafond > 0 ? Math.min(ar * prix, info.plafond) : ar * prix;
			return `<p class="ck-big">${titre} : <b>${ar} km</b> ${__("aller-retour")} — ${__("coûte")} <b>${ck_fmt(reel)} DT</b>, ${__("facturé")} <b>${ck_fmt(facture)} DT</b>${x.s && x.s !== "Hors Secteur" ? ` <span class="ck-note">(${esc(x.s)} : ${__("nos techniciens, pas de km facturés")})</span>` : ""}</p>`;
		};
		$main.find(".ck-tr").html((l ? ligne(l, esc(l.v + " (" + l.g + ")")) : "")
			+ (plus_loin ? ligne(plus_loin, __("Le plus loin, {0} ({1})", [esc(plus_loin.v), esc(plus_loin.g)])) : ""));
	};

	const enregistrer = () => {
		clearTimeout(timer);
		timer = setTimeout(() => {
			$main.find(".ck-etat").text(__("Enregistrement…"));
			frappe.call({ method: "customization_app.cout_km.enregistrer", type: "POST", args: { valeurs: JSON.stringify(v) } })
				.then(() => $main.find(".ck-etat").text(__("Enregistré")))
				.catch(() => $main.find(".ck-etat").text(__("Pas enregistré")));
		}, 800);
	};

	$main.on("input", ".ck-in input[data-k]", function () {
		const k = $(this).data("k");
		v[k] = $(this).val();
		if (k === "litre" && v.carbu !== "autre" && ck_num(v.litre) !== CK_CARBURANTS[v.carbu]) {
			v.carbu = "autre";
			$main.find('[data-k="carbu"]').val("autre");
		}
		afficher();
		enregistrer();
	});
	$main.on("change", '.ck-in select[data-k="carbu"]', function () {
		v.carbu = $(this).val();
		if (CK_CARBURANTS[v.carbu]) {
			v.litre = ck_fmt(CK_CARBURANTS[v.carbu], 3);
			$main.find('[data-k="litre"]').val(v.litre);
		}
		afficher();
		enregistrer();
	});
	$main.on("click", ".ck-defaut", () => { v = defauts(); remplir(); afficher(); enregistrer(); });
	$main.on("change", ".ck-g", () => { villes_du_gouvernorat(); afficher(); });
	$main.on("change", ".ck-v", () => afficher());

	const villes_du_gouvernorat = () => {
		const g = $main.find(".ck-g").val();
		const villes = info.villes.filter((x) => x.g === g);
		$main.find(".ck-v").html(villes.map((x) => `<option value="${esc(x.v)}">${esc(x.v)} — ${ck_fmt(x.km)} km</option>`).join(""));
	};

	remplir();
	afficher();
	frappe.call("customization_app.cout_km.donnees").then((r) => {
		info = r.message || info;
		if (info.valeurs && Object.keys(info.valeurs).length) v = Object.assign(defauts(), info.valeurs);
		const gouvernorats = [...new Set(info.villes.map((x) => x.g))];
		$main.find(".ck-g").html(gouvernorats.map((g) => `<option value="${esc(g)}">${esc(g)}</option>`).join(""));
		if (gouvernorats.includes("Sfax")) $main.find(".ck-g").val("Sfax");
		villes_du_gouvernorat();
		remplir();
		afficher();
	});
}
