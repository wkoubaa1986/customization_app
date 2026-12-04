// Calculatrice « Livraison et main d’œuvre » sous le tableau des articles — commande client ET devis
// (customization_app.calculatrice_services, 04/12/2026).
//
// Le calcul est celui de l'enregistrement (installation_commande puis frais_livraison) : il se déclenche dès qu'une ligne
// Liv ou une main d'œuvre d'installation (M-I-…) est là (commande : aussi « Livraison Aramex » / « Livraison par notre
// équipe »). À chaque article ajouté, quantité ou prix changé, adresse changée, le serveur refait le calcul sur une COPIE
// du document tel qu'il est à l'écran ; l'écran pose ce qui change dans le tableau (sans enregistrer) et montre :
//   - le lieu (adresse de livraison du client, sa zone) — « Changer » pour prendre une autre adresse du client, ou la
//     ville quand le document n'a pas d'adresse (devis d'un prospect) ;
//   - la livraison et l'installation, montant et raison en une ligne ;
//   - repliés : les montants des lignes, modifiables (geste commercial : le calcul automatique de cette partie se
//     décoche, le montant tapé est gardé ; « ↺ Revenir au calcul » le remet).
// À l'ouverture d'un document, rien n'est posé : si ses lignes ne suivent plus le calcul, un bouton le propose.
(() => {
	const DOCTYPES = ["Sales Order", "Quotation"];
	const CHAMP = "custom_calculatrice_services";
	const AUTO = { livraison: "custom_livraison_auto", installation: "custom_installation_auto" };
	const GOUV = "custom_chiffrage_gouvernorat", VILLE = "custom_chiffrage_ville";
	const COLIS = "custom_nombre_colis";
	const METHODE = "customization_app.calculatrice_services.";
	const DELAI = 650;
	const etats = {};
	let villes = null;

	const esc = (t) => frappe.utils.escape_html(t == null ? "" : String(t));
	// Comme le détail écrit par le serveur : « 5,000 DT ».
	const argent = (frm, v) => flt(v).toLocaleString("fr-FR", { minimumFractionDigits: 3, maximumFractionDigits: 3 }) + " DT";
	const egal = (a, b) => Math.abs(flt(a) - flt(b)) < 0.0005;

	function etat(frm) {
		const k = frm.doctype + "|" + frm.docname;
		if (!etats[k]) etats[k] = { version: 0, enCours: false, relancer: false, aAppliquer: false, ajouter: null,
			res: null, erreur: null, attente: false, lieuOuvert: false, adresses: null };
		return etats[k];
	}

	function brouillon(frm) { return frm.doc.docstatus === 0 && !frm.doc.woocommerce_id; }
	function aDesArticles(frm) { return (frm.doc.items || []).some((l) => l.item_code); }

	// ------------------------------------------------------------------ calcul

	function demander(frm, opts = {}) {
		if (!frm.fields_dict[CHAMP] || !DOCTYPES.includes(frm.doctype)) return;
		if (!brouillon(frm) || !aDesArticles(frm)) { rendre(frm); return; }
		const st = etat(frm);
		st.version += 1;
		if (opts.appliquer !== false) st.aAppliquer = true;
		if (opts.ajouter) st.ajouter = opts.ajouter;
		clearTimeout(st.minuterie);
		st.minuterie = setTimeout(() => lancer(frm), opts.delai === undefined ? DELAI : opts.delai);
		if (!st.attente) { st.attente = true; rendre(frm); }
	}

	async function lancer(frm) {
		const st = etat(frm);
		if (st.enCours) { st.relancer = true; return; }
		const nom = frm.docname, version = st.version, appliquer = st.aAppliquer, ajouter = st.ajouter;
		st.enCours = true; st.aAppliquer = false; st.ajouter = null;
		let r = null, erreur = null;
		try {
			// Silencieux : une erreur s'affiche dans la calculatrice, pas en fenêtre à chaque frappe.
			r = await new Promise((ok, ko) => frappe.call({
				method: METHODE + "calculer", args: { doc: frm.doc, ajouter }, silent: true, quiet: true,
				callback: (x) => ok(x && x.message), error: (x) => ko(x),
			}));
		} catch (e) {
			let m = null;
			try { m = e && e._server_messages && JSON.parse(JSON.parse(e._server_messages)[0]).message; } catch (x) { /* brut */ }
			erreur = frappe.utils.html2text(m || (e && e.message) || __("réseau"));
		}
		st.enCours = false;
		if (frm.docname !== nom) return;
		if (st.relancer || version !== st.version) {
			// L'écran a changé pendant le calcul : rien n'est posé, on recommence sur le document à jour.
			st.aAppliquer = st.aAppliquer || appliquer; st.ajouter = st.ajouter || ajouter;
			if (st.relancer) { st.relancer = false; lancer(frm); }
			return;
		}
		st.attente = false;
		if (erreur || !r) { st.erreur = erreur || __("pas de réponse"); rendre(frm); return; }
		st.erreur = null; st.res = r;
		st.differe = false;
		if (r.change && (appliquer || ajouter)) poser(frm, r);
		else if (r.change) st.differe = true;
		if (appliquer || ajouter) suivreEquipe(frm, r);
		if (ajouter === "installation" && r.resume && (!r.resume.installation || r.resume.installation.statut !== "ok"))
			frappe.show_alert({ message: (r.resume.installation && r.resume.installation.detail)
				|| __("Aucune machine à installer dans ce document."), indicator: "orange" }, 8);
		rendre(frm);
	}

	/** Pose à l'écran ce que l'enregistrement poserait : lignes Liv / F-km / installation ajoutées, mises à jour,
	 *  retirées ; puis ERPNext refait les totaux (le bloc de paiement suit le total). Aucun déclencheur de champ. */
	function poser(frm, r) {
		const cdt = frm.doctype + " Item";
		const L = r.lignes || {};
		(L.retrait || []).forEach((n) => frappe.model.clear_doc(cdt, n));
		(L.maj || []).forEach((m) => {
			const l = locals[cdt] && locals[cdt][m.name];
			if (l) Object.assign(l, m.champs);
		});
		(L.ajout || []).forEach((a) => Object.assign(frappe.model.add_child(frm.doc, cdt, "items"), a));
		(frm.doc.items || []).forEach((l, i) => { l.idx = i + 1; });
		Object.assign(frm.doc, r.entete || {});
		if (frm.cscript && frm.cscript.calculate_taxes_and_totals) frm.cscript.calculate_taxes_and_totals();
		frm.refresh_field("items");
		frm.dirty();
	}

	/** Le tarif de notre utilitaire est retenu : c'est notre équipe qui livre (04/12/2026). La case « Livraison par notre
	 *  équipe » est cochée ; des termes « Livraison Aramex » passent à « A la livraison » PAR LE CHAMP (l'échéancier et le
	 *  bloc de paiement suivent comme à la main), avec l'avertissement. L'enregistrement fait de même côté serveur. */
	function suivreEquipe(frm, r) {
		const eq = r && r.resume && r.resume.livraison && r.resume.livraison.equipe;
		if (!eq || frm.doc.docstatus !== 0) return;
		if (frm.fields_dict.custom_livraison_equipe && !cint(frm.doc.custom_livraison_equipe)) {
			frm.doc.custom_livraison_equipe = 1;
			frm.refresh_field("custom_livraison_equipe");
			frm.dirty();
		}
		if (eq.termes && frm.doc.payment_terms_template !== eq.termes) {
			frm.set_value("payment_terms_template", eq.termes);
			frappe.msgprint({ title: __("Livraison par notre utilitaire"), indicator: "orange", message: esc(eq.avertissement || "") });
		}
	}

	// ------------------------------------------------------------------ affichage

	function style() {
		if (document.getElementById("calc-services-css")) return;
		const css = `
		.calc-services { border: 1px solid #bfdbfe; border-radius: 10px; padding: 10px 12px; margin: 8px 0 4px;
			background: #eff6ff; font-size: 13px; }
		.calc-services .cs-tete { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 6px; }
		.calc-services .cs-titre { font-weight: 600; }
		.calc-services .cs-total { font-size: 14px; }
		.calc-services .cs-attente { color: var(--text-muted); font-size: 12px; margin-left: 6px; }
		.calc-services .cs-lieu { margin-top: 6px; color: var(--text-color); }
		.calc-services .cs-lieu .cs-zone { color: var(--text-muted); }
		.calc-services a.cs-lien { cursor: pointer; margin-left: 8px; display: inline-block; padding: 1px 8px; border-radius: 6px;
			color: #dc2626; background: #fff; border: 1px solid #fca5a5; font-weight: 600; font-size: 12px; }
		.calc-services a.cs-lien:hover { color: #b91c1c; background: #fef2f2; text-decoration: none; }
		.calc-services .btn.cs-btn { color: #dc2626; background: #fff; border: 1px solid #fca5a5; font-weight: 600; }
		.calc-services .btn.cs-btn:hover { background: #fef2f2; color: #b91c1c; }
		.calc-services .btn.cs-btn-plein { color: #fff; background: #dc2626; border: 1px solid #dc2626; font-weight: 600; }
		.calc-services .btn.cs-btn-plein:hover { background: #b91c1c; }
		.calc-services .cs-essai { color: #b45309; }
		.calc-services .cs-ou { color: var(--text-muted); align-self: center; }
		.calc-services .cs-choix { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
		.calc-services .cs-choix select { max-width: 100%; min-width: 160px; flex: 1 1 200px; }
		.calc-services .cs-carte { margin-top: 8px; padding: 8px 10px; border-radius: 8px; background: #fff; border: 1px solid #dbeafe; }
		.calc-services .cs-ligne1 { display: flex; justify-content: space-between; gap: 8px; align-items: baseline; }
		.calc-services .cs-montant { font-weight: 600; white-space: nowrap; }
		.calc-services .cs-raison { color: var(--text-muted); margin-top: 2px; white-space: pre-line; }
		.calc-services .cs-alerte { color: var(--orange-600, #c2410c); margin-top: 3px; }
		.calc-services .cs-geste { margin-top: 4px; color: var(--orange-600, #c2410c); display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
		.calc-services .cs-boutons { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
		.calc-services .cs-differe { margin-top: 8px; padding: 6px 8px; border-radius: 6px; background: var(--yellow-highlight-color, #fff7d6); }
		.calc-services details { margin-top: 8px; }
		.calc-services summary { cursor: pointer; color: #dc2626; font-weight: 600; }
		.calc-services .cs-prix { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 6px; }
		.calc-services .cs-prix .cs-nom { flex: 1 1 180px; }
		.calc-services .cs-prix input { width: 110px; text-align: right; }
		.calc-services .cs-prix input.cs-qte { width: 80px; }
		.calc-services .cs-pro { margin-top: 3px; color: #1d4ed8; }
		.calc-services select.cs-mode { display: inline-block; width: auto; height: 26px; padding: 0 6px; margin-left: 10px;
			color: #dc2626; background: #fff; border: 1px solid #fca5a5; font-weight: 600; font-size: 12px; vertical-align: middle; }
		.calc-services .cs-mode-texte { margin-top: 5px; font-size: 12px; line-height: 1.45; }
		.calc-services .cs-prix input.cs-colis { width: 80px; text-align: right; }
		.calc-services .cs-erreur { color: var(--red-600, #b91c1c); margin-top: 6px; }`;
		$("<style id='calc-services-css'>").text(css).appendTo("head");
	}

	function texteZone(z) {
		if (!z || !z.statut) return "";
		if (z.statut === "Nos techniciens") return __("Nos techniciens") + (z.secteur ? " (" + z.secteur + ")" : "");
		if (z.statut === "Livraison seulement") return __("Hors zone d’intervention (livraison seulement)");
		return z.statut;
	}

	function partie(l, codes) {
		if (!codes || !l.item_code) return null;
		if (l.item_code === codes.livraison || (l.item_code === codes.km && cint(l.custom_ligne_livraison_auto))) return "livraison";
		if ((codes.installation || []).includes(l.item_code) || (l.item_code === codes.km && cint(l.custom_ligne_installation_auto)))
			return "installation";
		return null;
	}

	function carte(frm, icone, titre, nomPartie, p) {
		const auto = cint(frm.doc[AUTO[nomPartie]] === undefined ? 1 : frm.doc[AUTO[nomPartie]]);
		let h = `<div class="cs-carte"><div class="cs-ligne1"><span>${icone} <b>${esc(titre)}</b></span>`
			+ `<span class="cs-montant">${esc(argent(frm, p.pose))}</span></div>`;
		h += `<div class="cs-raison">${esc(p.detail)}</div>`;
		if (p.pro) h += `<div class="cs-pro">👷 ${esc(__("Client pro ({0}) : {1}", [p.pro.groupe,
			p.pro.aramex ? __("par Aramex, au colis") : (p.pro.grand_tunis ? __("notre équipe, forfait Grand Tunis") : __("notre équipe, forfait hors Grand Tunis"))]))}</div>`;
		if (p.cas === "pro_colis" && frm.fields_dict[COLIS])
			h += `<div class="cs-prix"><span class="cs-nom">📦 ${__("Nombre de colis")}</span>`
				+ `<input type="number" min="1" step="1" class="form-control input-xs cs-colis" value="${cint(frm.doc[COLIS]) || 1}"></div>`;
		(p.alertes || []).forEach((a) => { h += `<div class="cs-alerte">⚠ ${esc(a)}</div>`; });
		if (!auto) {
			h += `<div class="cs-geste">✋ ${__("Montant changé à la main, gardé")}`
				+ (egal(p.calcul, p.pose) ? "" : ` — ${__("calcul")} : <b>${esc(argent(frm, p.calcul))}</b>`)
				+ ` <button class="btn btn-xs cs-btn cs-revenir" data-partie="${nomPartie}">↺ ${__("Revenir au calcul")}</button></div>`;
		}
		return h + `</div>`;
	}

	function blocLieu(frm, st, lieu) {
		let h = `<div class="cs-lieu">📍 `;
		if (lieu && lieu.texte) {
			h += `<b>${esc(lieu.texte)}</b>`;
			const z = texteZone(lieu.zone);
			if (z) h += ` <span class="cs-zone">· ${esc(z)}</span>`;
			if (lieu.choisie && lieu.adresse) h += ` <span class="cs-essai">· ${__("ville choisie, pas l’adresse du client")}</span>`;
		} else {
			h += `<span class="cs-zone">${__("Pas d’adresse : choisissez la ville pour chiffrer")}</span>`;
		}
		if (lieu && lieu.choisie && lieu.adresse) h += `<a class="cs-lien cs-revenir-adresse">${__("Revenir à l’adresse du client")}</a>`;
		h += `<a class="cs-lien cs-changer-lieu">${st.lieuOuvert ? __("Fermer") : __("Changer l’adresse ou la ville")}</a></div>`;
		// Sans adresse, le choix reste ouvert tant que la ville n'est pas choisie.
		if (st.lieuOuvert || !(lieu && (lieu.adresse || lieu.ville))) h += `<div class="cs-choix cs-zone-choix">${choixLieu(frm, st, lieu)}</div>`;
		return h;
	}

	/** Une autre adresse du client, OU un gouvernorat et une ville (qui passent avant l'adresse : tester un lieu). */
	function choixLieu(frm, st, lieu) {
		let h = "";
		const adr = st.adresses && st.adresses.liste;
		if (adr && adr.length) {
			// Ville choisie : aucune adresse n'est marquée, choisir celle du client la remet.
			const actuelle = lieu && lieu.choisie ? "" : (frm.doc.shipping_address_name || frm.doc.customer_address || "");
			h += `<select class="form-control input-xs cs-adresse"><option value="">${__("— Adresse du client —")}</option>`
				+ adr.map((a) => {
					const t = [a.address_line1, a.city, a.custom_state_s || a.state].filter(Boolean).join(", ") || a.name;
					return `<option value="${esc(a.name)}" ${a.name === actuelle ? "selected" : ""}>${esc(t)}</option>`;
				}).join("") + `</select><span class="cs-ou">${__("ou une ville :")}</span>`;
		}
		if (!villes) { chargerVilles(frm); return h + `<span class="cs-zone">${__("Chargement des villes…")}</span>`; }
		const g = frm.doc[GOUV] || "", v = frm.doc[VILLE] || "";
		h += `<select class="form-control input-xs cs-gouv"><option value="">${__("— Gouvernorat —")}</option>`
			+ Object.keys(villes).map((x) => `<option ${x === g ? "selected" : ""}>${esc(x)}</option>`).join("") + `</select>`;
		h += `<select class="form-control input-xs cs-ville" ${g ? "" : "disabled"}><option value="">${__("— Ville —")}</option>`
			+ (villes[g] || []).map((x) => `<option ${x === v ? "selected" : ""}>${esc(x)}</option>`).join("") + `</select>`;
		return h;
	}

	async function chargerVilles(frm) {
		if (chargerVilles.enCours) return;
		chargerVilles.enCours = true;
		try { villes = await frappe.xcall(METHODE + "villes"); } catch (e) { villes = {}; }
		chargerVilles.enCours = false;
		rendre(frm);
	}

	function partieClient(frm) {
		if (frm.doctype === "Quotation") return [frm.doc.quotation_to, frm.doc.party_name];
		return ["Customer", frm.doc.customer];
	}

	async function chargerAdresses(frm) {
		const st = etat(frm), [type, nom] = partieClient(frm), cle = type + "|" + nom;
		if (!nom || (st.adresses && st.adresses.cle === cle)) return;
		st.adresses = { cle, liste: [] };
		try { st.adresses.liste = await frappe.xcall(METHODE + "adresses", { party_type: type, party: nom }) || []; } catch (e) { /* lecture refusée */ }
		rendre(frm);
	}

	function blocMontants(frm, codes) {
		const cdt = frm.doctype + " Item";
		const lignes = (frm.doc.items || []).filter((l) => partie(l, codes));
		if (!lignes.length) return "";
		let h = `<details class="cs-montants"><summary>${__("Modifier les montants (geste commercial)")}</summary>`;
		lignes.forEach((l) => {
			const km = l.item_code === codes.km;
			h += `<div class="cs-prix"><span class="cs-nom">${esc(l.item_name || l.item_code)} <span class="text-muted">(${esc(l.item_code)})</span></span>`
				+ (km ? `<input type="number" min="0" step="1" class="form-control input-xs cs-qte" data-ligne="${esc(l.name)}" value="${flt(l.qty)}"> ${__("km")} ×`
					: `<span>${flt(l.qty)} ×</span>`)
				+ `<input type="number" min="0" step="0.001" class="form-control input-xs cs-pu" data-ligne="${esc(l.name)}" value="${flt(l.rate)}"></div>`;
		});
		return h + `<div class="text-muted" style="margin-top:6px">${__("Un montant changé ici est gardé à l’enregistrement ; « ↺ Revenir au calcul » le remet.")}</div></details>`;
	}

	function rendre(frm) {
		const f = frm.fields_dict[CHAMP];
		if (!f || !DOCTYPES.includes(frm.doctype)) return;
		style();
		const $w = f.$wrapper;
		const ouvert = $w.find("details.cs-montants").prop("open");
		// Validé ou annulé : ce que l'enregistrement a retenu, en lecture.
		if (frm.doc.docstatus !== 0) {
			const t = [["🚚", frm.doc.custom_livraison_calcul], ["🔧", frm.doc.custom_installation_calcul]].filter((x) => x[1]);
			$w.html(t.length ? `<div class="calc-services"><div class="cs-titre">🧮 ${__("Livraison et main d’œuvre")}</div>`
				+ t.map((x) => `<div class="cs-raison">${x[0]} ${esc(x[1])}</div>`).join("") + `</div>` : "");
			return;
		}
		if (frm.doc.woocommerce_id) {
			$w.html(`<div class="calc-services"><span class="cs-raison">🌐 ${__("Commande du site : la livraison est celle calculée par le site.")}</span></div>`);
			return;
		}
		const st = etat(frm), r = st.res;
		if (!aDesArticles(frm)) { $w.html(""); return; }
		if (!r || !r.resume) {
			$w.html(`<div class="calc-services"><span class="cs-titre">🧮 ${__("Livraison et main d’œuvre")}</span>`
				+ `<span class="cs-attente">${st.erreur ? esc(__("Calcul impossible : {0}", [st.erreur])) : __("calcul…")}</span></div>`);
			return;
		}
		const s = r.resume, liv = s.livraison, inst = s.installation;
		const actif = !!(liv || inst || s.livraison_main);
		let total = 0;
		if (liv) total += flt(liv.pose);
		else if (s.livraison_main) total += flt(s.livraison_main);
		if (inst) total += flt(inst.pose);
		const m = s.mode;
		// Qui livre (sa demande du 04/12/2026) : « Livraison Aramex » ou « Notre équipe », les termes de paiement suivent.
		const choix = m ? `<select class="form-control input-xs cs-mode">`
			+ `<option value="aramex"${m.aramex ? " selected" : ""}>📦 ${__("Livraison Aramex")}</option>`
			+ `<option value="equipe"${m.aramex ? "" : " selected"}>👷 ${__("Notre équipe")}</option></select>` : "";
		let h = `<div class="calc-services"><div class="cs-tete"><span><span class="cs-titre">🧮 ${__("Livraison et main d’œuvre")}</span>`
			+ choix + (st.attente ? `<span class="cs-attente">${__("calcul…")}</span>` : "") + `</span>`
			+ (actif ? `<span class="cs-total">${__("Total")} <b>${esc(argent(frm, total))}</b></span>` : "") + `</div>`;
		if (m) h += `<div class="cs-mode-texte">ℹ️ <b>${esc(m.aramex ? m.texte_aramex : m.texte_equipe)}</b>`
			+ ` <span class="cs-zone">${esc(__("Sinon — {0}", [m.aramex ? m.texte_equipe : m.texte_aramex]))}</span></div>`;
		if (actif) h += blocLieu(frm, st, s.lieu);
		if (liv) h += carte(frm, "🚚", __("Livraison"), "livraison", liv);
		else if (s.livraison_main) h += `<div class="cs-carte"><div class="cs-ligne1"><span>🚚 <b>${__("Livraison")}</b></span>`
			+ `<span class="cs-montant">${esc(argent(frm, s.livraison_main))}</span></div>`
			+ `<div class="cs-alerte">⚠ ${__("Ligne de livraison saisie à la main, gardée : l’installation remplace d’habitude la livraison. Supprimez la ligne si elle n’est pas due.")}</div></div>`;
		else if (inst && s.avec_installation) h += `<div class="cs-carte"><span>🚚 <b>${__("Livraison")}</b></span>`
			+ `<div class="cs-raison">${__("Comprise : l’installation remplace la livraison.")}</div></div>`;
		if (inst) h += carte(frm, "🔧", __("Installation"), "installation", inst);
		const boutons = [];
		if (!liv && !s.avec_installation && s.regles.livraison)
			boutons.push(`<button class="btn btn-xs cs-btn cs-ajouter" data-quoi="livraison">🚚 ${__("Ajouter la livraison")}</button>`);
		if (!inst && s.regles.installation && s.installables)
			boutons.push(`<button class="btn btn-xs cs-btn cs-ajouter" data-quoi="installation">🔧 ${__("Ajouter l’installation")}</button>`);
		if (!actif) h += `<div class="cs-raison" style="margin-top:4px">${__("Ni livraison ni installation sur ce document.")}</div>`;
		if (boutons.length) h += `<div class="cs-boutons">${boutons.join("")}</div>`;
		if (st.differe) h += `<div class="cs-differe">⚠ ${__("Les lignes ne suivent plus le calcul (règles ou prix changés depuis).")} `
			+ `<button class="btn btn-xs cs-btn-plein cs-maj">${__("Mettre à jour")}</button> `
			+ `<span class="text-muted">${__("(fait aussi à l’enregistrement)")}</span></div>`;
		if (actif) h += blocMontants(frm, s.codes);
		if (st.erreur) h += `<div class="cs-erreur">${esc(__("Calcul impossible : {0}", [st.erreur]))}</div>`;
		$w.html(h + `</div>`);
		if (ouvert) $w.find("details.cs-montants").prop("open", true);
		if (st.lieuOuvert) chargerAdresses(frm);
		brancher(frm, $w);
	}

	function brancher(frm, $w) {
		const st = etat(frm), cdt = frm.doctype + " Item";
		$w.off(".cs");
		$w.on("click.cs", ".cs-changer-lieu", () => { st.lieuOuvert = !st.lieuOuvert; rendre(frm); });
		$w.on("change.cs", ".cs-adresse", async function () {
			const v = $(this).val();
			if (!v) return;
			await frm.set_value({ [GOUV]: "", [VILLE]: "" });
			if (v !== frm.doc.shipping_address_name) await frm.set_value("shipping_address_name", v);
		});
		$w.on("click.cs", ".cs-revenir-adresse", () => frm.set_value({ [GOUV]: "", [VILLE]: "" }));
		$w.on("change.cs", ".cs-gouv", function () {
			frm.set_value(GOUV, $(this).val() || "");
			frm.set_value(VILLE, "");
			rendre(frm);
		});
		$w.on("change.cs", ".cs-ville", function () { frm.set_value(VILLE, $(this).val() || ""); });
		$w.on("click.cs", ".cs-ajouter", function () { demander(frm, { ajouter: $(this).data("quoi"), delai: 0 }); });
		$w.on("click.cs", ".cs-maj", () => demander(frm, { delai: 0 }));
		$w.on("change.cs", ".cs-mode", function () {
			const m = st.res && st.res.resume && st.res.resume.mode;
			if (!m) return;
			const termes = frm.doc.payment_terms_template;
			if ($(this).val() === "aramex" && termes !== m.termes_aramex) frm.set_value("payment_terms_template", m.termes_aramex);
			else if ($(this).val() === "equipe" && termes === m.termes_aramex) frm.set_value("payment_terms_template", m.termes_equipe);
		});
		// Client pro par Aramex : le nombre de colis (10 DT le colis, réglage) — repris par le bordereau Aramex.
		$w.on("change.cs", ".cs-colis", function () {
			const n = Math.max(1, cint($(this).val()));
			if (n !== cint(frm.doc[COLIS])) frm.set_value(COLIS, n);
		});
		$w.on("click.cs", ".cs-revenir", function () { frm.set_value(AUTO[$(this).data("partie")], 1); });
		// Geste commercial : la partie passe en saisie gardée AVANT le prix, sinon le calcul le remettrait.
		$w.on("change.cs", ".cs-pu, .cs-qte", async function () {
			const nom = $(this).data("ligne"), l = locals[cdt] && locals[cdt][nom];
			if (!l || !st.res) return;
			const p = partie(l, st.res.resume.codes), champ = $(this).hasClass("cs-qte") ? "qty" : "rate";
			const v = flt($(this).val());
			if (!p || egal(v, l[champ])) return;
			if (cint(frm.doc[AUTO[p]])) await frm.set_value(AUTO[p], 0);
			await frappe.model.set_value(cdt, nom, champ, v);
			frappe.show_alert({ message: __("Montant changé à la main : il sera gardé. « ↺ Revenir au calcul » le remet."), indicator: "orange" }, 6);
		});
	}

	// ------------------------------------------------------------------ déclencheurs

	const surDocument = {
		refresh(frm) { etat(frm).lieuOuvert = false; rendre(frm); demander(frm, { appliquer: false, delai: 150 }); },
	};
	["shipping_address_name", "customer_address", "payment_terms_template", "custom_livraison_equipe", "selling_price_list",
		"taxes_and_charges", AUTO.livraison, AUTO.installation, GOUV, VILLE, COLIS].forEach((c) => {
		surDocument[c] = (frm) => demander(frm);
	});
	const nouveauClient = (frm) => { etat(frm).adresses = null; demander(frm); };
	const surLigne = { items_remove: (frm) => demander(frm) };
	["item_code", "qty", "rate", "discount_percentage", "uom"].forEach((c) => { surLigne[c] = (frm) => demander(frm); });

	DOCTYPES.forEach((dt) => {
		frappe.ui.form.on(dt, Object.assign({}, surDocument, dt === "Quotation" ? { party_name: nouveauClient } : { customer: nouveauClient }));
		frappe.ui.form.on(dt + " Item", surLigne);
	});
})();
