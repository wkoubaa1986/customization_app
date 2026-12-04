// Prix des services (03/12/2026) : l’équivalent dans ERPNext de la page de saisie qu’il a remplie le 03/12/2026, pour
// réviser plus tard. Main d’œuvre par machine, autres services, livraison, classement des appareils (avec photo).
// Chaque case s’enregistre quand on la quitte, là où la valeur vit déjà (customization_app.prix_services_page) : prix
// « Vente standard » (les autres listes suivent), réglages de livraison / d’installation, classe de l’article.
// Pas de gabarit .html : une apostrophe droite y casse la page, tout est construit ici.

frappe.pages["prix-des-services"].on_page_load = function (wrapper) {
	frappe.ui.make_app_page({ parent: wrapper, title: __("Prix des services"), single_column: true });
	frappe.breadcrumbs.add({ type: "Custom", label: __("Relances, partenaires et réglages"),
		route: "/app/" + frappe.router.slug("Relances, partenaires et réglages") });
	ps_style();
	// AJOUTER, jamais .html() sur .layout-main-section : Frappe y range la barre des filtres.
	const $main = $('<div class="ps-wrap">').appendTo($(wrapper).find(".layout-main-section"));
	wrapper.page.set_secondary_action(__("Recharger"), () => ps_charger($main));
	ps_charger($main);
};

frappe.pages["prix-des-services"].on_page_show = function (wrapper) {
	const $main = $(wrapper).find(".ps-wrap");
	if ($main.data("charge")) ps_charger($main);
};

const PS_M = "customization_app.prix_services_page.";
const ps_e = (s) => frappe.utils.escape_html(s == null ? "" : String(s));

function ps_fmt(v) {
	if (v === null || v === undefined || v === "") return "";
	return Number(v).toLocaleString("fr-FR", { maximumFractionDigits: 3 });
}

function ps_num(s) {
	const t = String(s == null ? "" : s).replace(/[\s  ]/g, "").replace(",", ".");
	if (t === "") return NaN;
	const n = Number(t);
	return Number.isFinite(n) && n >= 0 ? n : NaN;
}

function ps_charger($main) {
	$main.html(`<p class="text-muted">${__("Chargement…")}</p>`);
	frappe.call(PS_M + "donnees").then((r) => {
		$main.data("charge", 1);
		ps_rendre($main, r.message || {});
	});
}

function ps_cellule(libelle, a, annee, unite) {
	if (!a) return `<div class="ps-cell ps-vide"><label>${ps_e(libelle)}</label><div class="ps-now">${__("Pas d’article de main d’œuvre")}</div></div>`;
	const stat = a.n ? `${annee} : ${a.n} ligne${a.n > 1 ? "s" : ""}${a.mediane !== null ? `, médiane ${ps_fmt(a.mediane)}` : ""}` : `${annee} : jamais facturé`;
	return `<div class="ps-cell${a.prix === null || a.prix === undefined ? " ps-a-remplir" : ""}">
		<label>${ps_e(libelle)} <a class="ps-code" href="/app/item/${encodeURIComponent(a.code)}">${ps_e(a.code)}</a></label>
		<div class="ps-row"><input class="form-control ps-in" inputmode="decimal" autocomplete="off" data-kind="prix"
			data-code="${ps_e(a.code)}" data-orig="${ps_e(a.prix ?? "")}" value="${ps_e(ps_fmt(a.prix))}" placeholder="${__("à remplir")}">
			<span class="ps-u">${ps_e(unite || "DT")}</span><span class="ps-ok"></span></div>
		<div class="ps-now">${ps_e(stat)}</div></div>`;
}

function ps_reglage(g) {
	return `<div class="ps-cell"><label>${ps_e(g.libelle)}</label>
		<div class="ps-row"><input class="form-control ps-in" inputmode="decimal" autocomplete="off" data-kind="reglage"
			data-doctype="${ps_e(g.doctype)}" data-champ="${ps_e(g.champ)}" data-orig="${ps_e(g.valeur)}" value="${ps_e(ps_fmt(g.valeur))}">
			<span class="ps-u">${ps_e(g.unite)}</span><span class="ps-ok"></span></div>
		${g.aide ? `<div class="ps-now">${ps_e(g.aide)}</div>` : ""}</div>`;
}

function ps_carte(titre, sous, corps) {
	return `<div class="ps-card"><h4>${ps_e(titre)}</h4>${sous ? `<p class="ps-sub">${ps_e(sous)}</p>` : ""}<div class="ps-cells">${corps}</div></div>`;
}

function ps_machine(m, annee) {
	const classes = { Domestique: __("domestique"), Commercial: __("commercial"), Industriel: __("industriel") };
	let sous = m.classes.length ? __("Aussi : les appareils classés « {0} » (classement plus bas).", [m.classes.map((c) => classes[c] || c).join(", ")]) : "";
	if (m.secteurs) sous += (sous ? " " : "") + __("Installation seulement en {0}.", [m.secteurs.replace(/\n/g, ", ")]);
	if (m.mode === "Selon l'appareil")
		return ps_carte(m.libelle, "", `<p class="ps-sub">${__("Pas de prix à elle : chaque appareil prend celui de l’osmoseur domestique, commercial ou industriel selon sa classe (plus bas).")}</p>`);
	if (m.mode !== "Installation")
		return ps_carte(m.libelle, "", `<p class="ps-sub">${ps_e(m.mode)}</p>`);
	return ps_carte(m.libelle, sous, m.services.map((s) => ps_cellule(s.libelle, s.article, annee)).join(""));
}

function ps_appareil(g, a) {
	const img = a.image ? `<button type="button" class="ps-ph" title="${__("Agrandir")}"><img src="${ps_e(a.image)}" alt="" loading="lazy"></button>` : `<div class="ps-ph ps-ph-vide"></div>`;
	return `<div class="ps-app${a.a_classer ? " ps-need" : ""}" data-code="${ps_e(a.code)}">${img}
		<div class="ps-nm">${ps_e(a.nom)} <a class="ps-code" href="/app/item/${encodeURIComponent(a.code)}">${ps_e(a.code)}</a>
			${a.variantes ? `<span class="ps-code">· ${__("et ses {0} variantes", [a.variantes])}</span>` : ""}</div>
		<div class="ps-seg">${g.choix.map((c) => `<button type="button" class="ps-choix" data-code="${ps_e(a.code)}" data-classe="${ps_e(c.classe)}"
			aria-pressed="${(a.classe || "") === c.classe ? "true" : "false"}">${ps_e(c.bouton)}<small>${ps_e(c.aide)}</small></button>`).join("")}</div>
		<div class="ps-now ps-paie">${__("Aujourd’hui")} : ${ps_e(a.paie)}</div></div>`;
}

function ps_rendre($main, d) {
	const annee = d.annee;
	const sections = [
		["ps-machines", __("Main d’œuvre par machine"), __("Installation, entretien et réparation : la main d’œuvre seule, pièces non comprises."),
			d.machines.map((m) => ps_machine(m, annee)).join("")],
		["ps-autres", __("Autres services"), "",
			ps_carte(__("Installation générale"), __("Prix fixe de certaines combinaisons (Règles d’installation) ; plafond des autres."), ps_cellule(__("Installation générale"), d.generale, annee)) +
			ps_carte(__("Plusieurs machines"), "", d.reglages.multi.map(ps_reglage).join("")) +
			ps_carte(__("Autres services"), "", d.autres.map((a) => ps_cellule(a.nom, a, annee)).join(""))],
		["ps-livraison", __("Livraison et déplacements"), __("Règles calculées sur les commandes (et envoyées au site quand l’envoi sera activé)."),
			ps_carte(__("Commande normale"), __("Selon le total TTC des articles, livraison exclue."), d.reglages.normal.map(ps_reglage).join("")) +
			ps_carte(__("Article lourd"), __("Par article lourd ; les autres articles de la commande ne paient rien."), d.reglages.lourd.map(ps_reglage).join("")) +
			ps_carte(__("Volumineux et km"), __("Volumineux : forfait + km aller simple. Installation hors zone : km aller-retour."),
				d.reglages.volumineux.map(ps_reglage).join("") + ps_cellule(__("Prix du km"), d.km, annee, "DT/km")) +
			ps_carte(__("Clients pros"), __("Compte Pro, Technicien, Quincaillerie, Pro Grand Rayon — commandes et devis ERPNext, quel que soit le contenu. Lourd par Aramex : tarif lourd, ou notre équipe si elle coûte moins cher."),
				(d.reglages.pro || []).map(ps_reglage).join(""))],
		["ps-classes", __("Classement des appareils"), __("Leur main d’œuvre (installation, entretien, réparation) suit leur classe. Une variante suit son modèle. Un point rouge : à classer."),
			d.appareils.map((g) => g.replie
				? `<details class="ps-card ps-card-large"><summary><b>${ps_e(g.groupe)}</b> <span class="ps-code">${__("{0} articles", [g.appareils.length])}${g.pieces ? " · " + __("{0} pièce(s)", [g.pieces]) : ""} — ${__("une pièce n’a pas de main d’œuvre")}</span></summary>${g.appareils.map((a) => ps_appareil(g, a)).join("")}</details>`
				: `<div class="ps-card ps-card-large"><h4>${ps_e(g.groupe)}</h4>${g.appareils.map((a) => ps_appareil(g, a)).join("")}</div>`).join("")],
	];
	const liens = `<div class="ps-liens">
		<button class="btn btn-xs btn-default" data-route="cout-du-km">${__("Calculatrice du coût du km")}</button>
		<button class="btn btn-xs btn-default" data-form="Regles Installation">${__("Règles d’installation (machines, combinaisons, site)")}</button>
		<button class="btn btn-xs btn-default" data-form="Regles Livraison">${__("Règles de livraison (villes, envoi au site)")}</button></div>`;
	$main.html(`<p class="ps-intro">${__("Prix « {0} », en DT TTC : les autres listes de vente prennent le même prix. Une case s’enregistre quand tu la quittes.", [ps_e(d.liste)])}</p>
		<div class="ps-nav">${sections.map((s) => `<button class="btn btn-xs btn-default" data-aller="${s[0]}">${ps_e(s[1])}</button>`).join("")}</div>
		${sections.map((s) => `<section id="${s[0]}"><h3>${ps_e(s[1])}</h3>${s[2] ? `<p class="ps-sub">${ps_e(s[2])}</p>` : ""}<div class="ps-grid">${s[3]}</div></section>`).join("")}
		${liens}`);
	ps_brancher($main);
}

function ps_marque($in, ok, texte) {
	const $ok = $in.siblings(".ps-ok");
	$ok.text(texte).toggleClass("ps-err", !ok);
	clearTimeout($in.data("t"));
	if (ok) $in.data("t", setTimeout(() => $ok.text(""), 2500));
}

function ps_brancher($main) {
	$main.off(".ps");
	$main.on("click.ps", "[data-aller]", (e) => document.getElementById(e.currentTarget.dataset.aller).scrollIntoView({ behavior: "smooth" }));
	$main.on("click.ps", "[data-route]", (e) => frappe.set_route(e.currentTarget.dataset.route));
	$main.on("click.ps", "[data-form]", (e) => frappe.set_route("Form", e.currentTarget.dataset.form));
	$main.on("click.ps", ".ps-ph", (e) => $(e.currentTarget).closest(".ps-app").toggleClass("ps-big"));
	$main.on("change.ps", ".ps-in", (e) => {
		const $in = $(e.currentTarget), d = e.currentTarget.dataset, v = ps_num($in.val());
		if (Number.isNaN(v)) { ps_marque($in, false, __("illisible")); return; }
		if (d.orig !== "" && Math.abs(Number(d.orig) - v) < 0.0005) { $in.val(ps_fmt(v)); ps_marque($in, true, ""); return; }
		const args = d.kind === "prix" ? { item_code: d.code, prix: v } : { doctype: d.doctype, champ: d.champ, valeur: v };
		ps_marque($in, true, "…");
		frappe.call({ method: PS_M + (d.kind === "prix" ? "enregistrer_prix" : "enregistrer_reglage"), type: "POST", args })
			.then(() => { d.orig = String(v); $in.val(ps_fmt(v)); $in.closest(".ps-cell").removeClass("ps-a-remplir"); ps_marque($in, true, "✓"); })
			.catch(() => { $in.val(ps_fmt(d.orig)); ps_marque($in, false, __("pas enregistré")); });
	});
	$main.on("click.ps", ".ps-choix", (e) => {
		const b = e.currentTarget, $app = $(b).closest(".ps-app");
		if (b.getAttribute("aria-pressed") === "true") return;
		frappe.call({ method: PS_M + "enregistrer_classe", type: "POST", args: { item_code: b.dataset.code, classe: b.dataset.classe } })
			.then((r) => {
				$app.find(".ps-choix").attr("aria-pressed", "false");
				b.setAttribute("aria-pressed", "true");
				$app.toggleClass("ps-need", (r.message || {}).paie === __("à classer")).find(".ps-paie").text(__("Aujourd’hui") + " : " + ((r.message || {}).paie || ""));
				frappe.show_alert({ message: __("{0} : {1}", [b.dataset.code, b.dataset.classe]), indicator: "green" });
			});
	});
}

function ps_style() {
	if (document.getElementById("ps-style")) return;
	$("<style id='ps-style'>").text(`
.ps-wrap{padding:4px 0 40px}
.ps-intro{color:var(--text-muted);max-width:820px}
.ps-nav,.ps-liens{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0 4px}
.ps-liens{margin-top:28px}
.ps-wrap section{margin-top:26px}
.ps-wrap h3{font-size:18px;font-weight:700;margin:0 0 4px}
.ps-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,330px),1fr));gap:12px;margin-top:10px}
.ps-card{background:var(--card-bg);border:1px solid var(--border-color);border-radius:10px;padding:12px 14px}
.ps-card-large{grid-column:1/-1}
.ps-card h4{font-size:15px;font-weight:700;margin:0}
.ps-sub{color:var(--text-muted);font-size:12.5px;margin:2px 0 0}
.ps-cells{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:8px;margin-top:10px}
.ps-cell{border:1px solid var(--border-color);border-radius:8px;padding:8px 10px}
.ps-cell.ps-a-remplir{border-color:var(--red-400)}
.ps-cell.ps-vide{border-style:dashed;opacity:.75}
.ps-cell label{display:block;font-weight:600;font-size:12.5px;margin:0}
.ps-code{font-size:11px;color:var(--text-muted);font-weight:400}
.ps-row{display:flex;align-items:center;gap:6px;margin-top:4px}
.ps-in{font-size:16px;font-weight:600;font-variant-numeric:tabular-nums;min-width:0}
.ps-u{font-size:12px;color:var(--text-muted);white-space:nowrap}
.ps-ok{font-size:12px;color:var(--green-600);min-width:14px;white-space:nowrap}
.ps-ok.ps-err{color:var(--red-600)}
.ps-now{font-size:11.5px;color:var(--text-muted);margin-top:4px}
.ps-app{display:grid;grid-template-columns:88px minmax(0,1fr);gap:4px 14px;padding:10px 0;border-top:1px solid var(--border-color)}
.ps-card h4+.ps-app,.ps-card summary+.ps-app{border-top:0}
.ps-card summary{cursor:pointer;min-height:28px}
.ps-app>:not(.ps-ph){grid-column:2}
.ps-ph{grid-row:span 3;width:88px;height:88px;padding:0;border:1px solid var(--border-color);border-radius:8px;background:#fff;overflow:hidden;cursor:zoom-in}
.ps-ph img{width:100%;height:100%;object-fit:contain}
.ps-ph-vide{background:var(--control-bg)}
.ps-app.ps-big .ps-ph{grid-column:1/-1;grid-row:auto;width:100%;max-width:520px;height:auto;cursor:zoom-out}
.ps-app.ps-big>:not(.ps-ph){grid-column:1/-1}
.ps-nm{font-weight:600}
.ps-need .ps-nm::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--red-500);margin-right:8px;vertical-align:middle}
.ps-seg{display:flex;flex-wrap:wrap;gap:6px}
.ps-choix{font-size:12.5px;font-weight:600;padding:5px 10px;border-radius:8px;border:1px solid var(--border-color);background:var(--card-bg);color:var(--text-color);text-align:left;cursor:pointer}
.ps-choix small{display:block;font-weight:400;font-size:11px;color:var(--text-muted)}
.ps-choix[aria-pressed=true]{border-color:var(--primary);background:var(--control-bg);box-shadow:inset 0 0 0 1px var(--primary)}
`).appendTo("head");
}
