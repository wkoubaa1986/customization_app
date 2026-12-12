(() => {
	const page = frappe.pages.prospection;
	const esc = value => window.carte_appel.esc(value);
	const quand = value => window.carte_appel.quand(value);
	const options = valeurs => valeurs.map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
	const bouton = (action, titre, principal = false) =>
		`<button type="button" class="btn btn-${principal ? "primary" : "default"}" data-pr="${action}">${titre}</button>`;
	const texte = items => items.filter(Boolean).map(esc).join(" · ");
	const appeler = async (methode, args = {}) => (await frappe.call({
		method: "customization_app.prospection." + methode, args, freeze: true
	})).message;

	page.on_page_load = wrapper => {
		frappe.ui.make_app_page({parent: wrapper, title: "Prospection", single_column: true});
		$(wrapper).find(".layout-main-section").html(frappe.render_template("prospection", {}));
		window.carte_appel.style();
		wrapper.prospection = new Prospection(wrapper.querySelector(".aw-prosp"));
	};
	page.on_page_show = wrapper => {
		const tache = frappe.route_options?.tache;
		frappe.route_options = null;
		const clients = window.aw_prospection.selection();
		const vue = wrapper.prospection;
		if (clients) vue.preparer(clients);
		else if (tache) vue.ouvrir(tache);
		else vue.accueil();
	};

	class Prospection {
		constructor(root) {
			this.root = root;
			this.el = sel => root.querySelector(sel);
			this.champ = nom => this.el(`[name="${nom}"]`).value.trim();
			root.addEventListener("click", e => {
				const b = e.target.closest("[data-pr]");
				if (!b || b.disabled) return;
				const action = b.dataset.pr;
				if (action === "ouvrir") this.ouvrir(b.dataset.tache);
				if (action === "accueil") this.accueil();
				if (action === "preparer") this.preparer();
				if (action === "ajouter") this.ajouter();
				if (action === "retirer") b.closest(".pr-manuel").remove();
				if (action === "cocher") this.cocher();
				if (action === "vider") { this.selection.clear(); this.filtrer(); }
				if (action === "apercu") this.apercu();
				if (action === "modifier") this.modifier();
				if (action === "creer") this.creer();
				if (action === "carte") this.carte(Number(b.dataset.index));
				if (action === "choisir") this.choisir(b);
				if (action === "noter") this.noter();
				if (action === "cloturer") this.cloturer();
			});
		}

		async accueil() {
			this.d = this.annuaire = this.selection = this.demande = null;
			const d = await appeler("accueil");
			this.root.innerHTML = `<div class="pr-bar between"><h3>Listes d’appels en cours</h3>
				${d.responsable ? bouton("preparer", "Nouvelle prospection", true) : ""}</div>
				<div class="pr-panel">${d.taches.map(t => `<button class="pr-row" data-pr="ouvrir" data-tache="${esc(t.name)}">
				📞 <span><b>${texte([quand(t.starts_on), t.custom_employé])}</b><small>${texte([t.subject, t.name])}</small></span>
				</button>`).join("") || "Aucune prospection en cours."}</div>`;
		}

		async preparer(clients = []) {
			this.d = this.demande = null;
			const d = await appeler("choix");
			this.annuaire = d.fiches.map((f, index) => ({...f, index}));
			this.groupes = d.groupes;
			this.groupesClients = [...new Set(d.fiches.filter(f => f.ref[0] === "client" && f.groupe).map(f => f.groupe))].sort();
			this.maximum = d.maximum;
			this.selection = new Map(clients.map(nom => [JSON.stringify(["client", nom]), ["client", nom]]));
			const filtres = {secteur: "Secteur", commercial: "Commercial", badge: "Badge de paiement"};
			const rappels = d.fiches.filter(f => f.rappel).length;
			this.root.innerHTML = `
				<div class="pr-bar between"><h3>Préparer une prospection</h3>${bouton("accueil", "Listes en cours")}</div>
				<div class="pr-panel pr-grid">
					<label>Employé<select class="form-control" name="employe"><option value="">Choisir…</option>
						${Object.entries(d.employes).map(([id, nom]) => `<option value="${esc(id)}">${esc(nom)}</option>`).join("")}</select></label>
					<label>Jour<input class="form-control" name="jour" type="date" value="${frappe.datetime.get_today()}"></label>
					<label>Heure<input class="form-control" name="heure" type="time" value="09:00"></label>
					<label>Durée en minutes<input class="form-control" name="duree" type="number" min="1" max="1439"
						placeholder="Selon la liste"></label>
				</div>
				<section class="pr-sources">
					<div class="pr-panel">
						<h4>Clients et prospects</h4>
						<div class="pr-grid pr-filtres">
							<label>Liste<select name="type" class="form-control">
								<option value="client">Clients</option><option value="lead">Prospects</option>
								<option value="lead_rappel">Prospects à rappeler</option>
								<option value="rappel">À rappeler (${rappels})</option><option value="selection">Sélection</option></select></label>
							<label class="pr-wide">Rechercher<input class="form-control" name="recherche" placeholder="Nom, société ou téléphone"></label>
							<label class="pr-groupe">Groupe<select name="filtre_groupe" class="form-control"></select></label>
							${Object.entries(filtres).map(([k, label]) => `<label class="pr-client">${label}
								<select name="${k}" class="form-control"><option value="">Tous</option>
								${options([...new Set(d.fiches.map(f => f[k]).filter(Boolean))].sort())}</select></label>`).join("")}
						</div>
						<div class="pr-bar">${bouton("cocher", "Cocher les résultats")}${bouton("vider", "Tout décocher")}
							<small class="pr-trouves"></small></div>
						<div class="pr-list pr-fiches"></div>
					</div>
					<div class="pr-panel">
						<h4>Nouveaux prospects</h4>
						<label>Groupe par défaut pour la saisie et le fichier
							<select class="form-control" name="groupe_liste"><option value="">Aucun</option>${options(d.groupes)}</select></label>
						<small>Le groupe de la ligne ou de la colonne « Groupe » ou « Type » est prioritaire.
						Les clients conservent leur groupe.</small>
						<div class="pr-saisies"></div>
						<div class="pr-bar">${bouton("ajouter", "+ Saisir une personne")}
							<label>Importer un Excel<input class="form-control" type="file" name="fichier" accept=".xlsx"></label></div>
						<small>Première feuille .xlsx, 2 Mo maximum. Colonnes conseillées — Nom de client, Contact, Mobile, Fixe,
						E-mail, Adresse, Ville, Activité. Pour chaque prospect, indiquez un nom et au moins un numéro tunisien.
						Séparez les numéros par une barre / ou utilisez plusieurs colonnes (Tél 2, Tél 3…). Les mobiles apparaissent en premier.</small>
					</div>
					<div class="pr-bar between pr-submit"><b class="pr-compte"></b>${bouton("apercu", "Vérifier la liste", true)}</div>
				</section><section class="pr-apercu" hidden></section>`;
			this.dureeManuelle = false;
			this.el('[name="duree"]').addEventListener("input", e => {
				this.dureeManuelle = e.target.value !== "";
			});
			if (clients.length) this.el('[name="type"]').value = "selection";
			this.el(".pr-filtres").oninput = () => this.filtrer();
			this.el(".pr-fiches").onchange = e => {
				const f = this.annuaire[e.target.value], cle = JSON.stringify(f.ref);
				if (e.target.checked) this.selection.set(cle, f.ref);
				else this.selection.delete(cle);
				this.compter();
			};
			this.filtrer();
		}

		compter() {
			this.el(".pr-compte").classList.toggle("pr-error", this.selection.size > this.maximum);
			this.el(".pr-compte").textContent = `${this.selection.size} fiche(s) cochée(s) · ${this.maximum} appels maximum`;
		}

		filtrer() {
			const type = this.champ("type"), q = this.champ("recherche").toLowerCase();
			this.el(".pr-groupe").hidden = type === "selection";
			const groupes = type === "client" ? this.groupesClients : this.groupes;
			if (groupes !== this.groupesAffiches) {
				const menu = this.el('[name="filtre_groupe"]');
				const avant = menu.value;
				menu.innerHTML = `<option value="">Tous</option>${options(groupes)}`;
				menu.value = groupes.includes(avant) ? avant : "";
				this.groupesAffiches = groupes;
			}
			const groupe = type === "selection" ? "" : this.champ("filtre_groupe");
			const filtres = Array.from(this.root.querySelectorAll(".pr-client"), label => {
				label.hidden = type !== "client";
				const s = label.querySelector("select");
				return [s.name, s.value];
			});
			this.visibles = this.annuaire.filter(f => {
				if (groupe && f.groupe !== groupe) return false;
				if (type === "selection" && !this.selection.has(JSON.stringify(f.ref))) return false;
				if ((type === "rappel" || type === "lead_rappel") && !f.rappel) return false;
				if (type === "client" && f.ref[0] !== "client") return false;
				if ((type === "lead" || type === "lead_rappel") && f.ref[0] !== "lead") return false;
				if (type === "client" && filtres.some(([k, v]) => v && f[k] !== v)) return false;
				return !q || [f.nom, f.societe, ...f.numeros].join(" ").toLowerCase().includes(q);
			});
			this.el(".pr-trouves").textContent = `${this.visibles.length} résultat(s)`;
			this.el('[data-pr="cocher"]').disabled = !this.visibles.length || this.visibles.length > this.maximum;
			this.el(".pr-fiches").innerHTML = this.visibles.slice(0, this.maximum).map(f =>
				`<label class="pr-row"><input type="checkbox" value="${f.index}"
					${this.selection.has(JSON.stringify(f.ref)) ? "checked" : ""}><span>
					<b>${esc(f.nom)}</b> ${f.rappel ? " · À rappeler " + esc(quand(f.date_rappel)) : ""}
					<small>${texte([f.societe, f.groupe, f.secteur, f.numeros.join(" · ") || "Sans téléphone"])}</small>
				</span></label>`).join("") + (this.visibles.length > this.maximum ? "<small>Affinez la recherche pour voir la suite.</small>" : "");
			this.compter();
		}

		cocher() {
			for (const f of this.visibles) this.selection.set(JSON.stringify(f.ref), f.ref);
			this.filtrer();
		}

		ajouter() {
			const champs = {nom: "Nom du contact", societe: "Client ou société", telephone: "Téléphones",
				email: "E-mail", adresse: "Adresse", ville: "Ville", activite: "Activité"};
			this.el(".pr-saisies").insertAdjacentHTML("beforeend", `<div class="pr-grid pr-manuel">
				${Object.entries(champs).map(([k, label]) => `<label>${label}<input class="form-control" name="${k}"
					type="${k === "telephone" ? "tel" : k === "email" ? "email" : "text"}" maxlength="140"></label>`).join("")}
				<label>Groupe<select class="form-control" name="groupe"><option value="">Par défaut</option>
					${options(this.groupes)}</select></label>
				${bouton("retirer", "Retirer")}</div>`);
			this.el(".pr-manuel:last-child input").focus();
		}

		async apercu() {
			const selection = [...this.selection.values()];
			if (selection.length > this.maximum) return frappe.msgprint(`Sélectionnez au plus ${this.maximum} personnes.`);
			const saisie = Array.from(this.root.querySelectorAll(".pr-manuel"), ligne =>
				Object.fromEntries(Array.from(ligne.querySelectorAll("input, select"), i => [i.name, i.value.trim()])));
			const fichier = this.el('[name="fichier"]').files[0];
			if (fichier && fichier.size > 2 * 1024 * 1024) return frappe.msgprint("Le fichier dépasse 2 Mo.");
			const args = {selection, saisie, groupe: this.champ("groupe_liste")};
			if (fichier) {
				args.fichier = await new Promise((resolve, reject) => {
					const lecteur = new FileReader();
					lecteur.onload = () => resolve(lecteur.result.split(",")[1]);
					lecteur.onerror = () => reject(lecteur.error);
					lecteur.readAsDataURL(fichier);
				});
			}
			const d = await appeler("apercu", args);
			this.demande = {...args, empreinte: d.empreinte, duree: d.duree_estimee};
			if (!this.dureeManuelle) this.el('[name="duree"]').value = d.duree_estimee || "";
			const nombre = d.lignes.length;
			const retenus = nombre === 1 ? "1 appel retenu" : `${nombre} appels retenus`;
			const estimation = nombre
				? `${retenus} · durée estimée ${esc(d.duree_texte)}, environ ${esc(d.minutes_par_appel)} min par appel`
				: "Aucun appel retenu";
			this.el(".pr-sources").hidden = true;
			const zone = this.el(".pr-apercu");
			zone.hidden = false;
			zone.innerHTML = `<div class="pr-panel"><h4>${estimation}</h4>
				${d.duree_estimee > 4 * 60 ? '<p class="alert alert-warning">Liste longue. Pensez à la couper en deux tâches.</p>' : ""}
				<small>${d.refuses.length} refus · Aucune fiche enregistrée pour le moment. Seules les lignes retenues seront ajoutées.</small>
				${d.refuses.length ? `<div class="pr-list pr-error">${d.refuses.map(r => `<div>${texte([r.source, r.motif])}</div>`).join("")}</div>` : ""}
				<div class="pr-list">${d.lignes.map(l => `<div class="pr-row"><span><b>${texte([l.nom, l.societe])}</b>
					· ${texte([l.action, l.groupe || "Sans groupe"])}<small>${texte([l.source, ...l.telephones.split("\n"), l.email, l.adresse, l.ville, l.activite])}</small>
					${l.avertissement ? `<small class="pr-error">${esc(l.avertissement)}</small>` : ""}</span></div>`).join("")}</div></div>
				<div class="pr-bar between pr-submit">${bouton("modifier", "Modifier la liste")}
				${d.lignes.length ? bouton("creer", "Créer la tâche", true) : ""}</div>`;
			this.root.scrollIntoView();
		}

		modifier() {
			if (!this.dureeManuelle) this.el('[name="duree"]').value = "";
			this.el(".pr-sources").hidden = false;
			this.el(".pr-apercu").hidden = true;
			this.demande = null;
		}

		async creer() {
			const employe = this.champ("employe");
			if (!employe) return frappe.msgprint("Choisissez l’employé qui fera les appels.");
			const debut = this.champ("jour") + " " + this.champ("heure");
			const duree = this.el('[name="duree"]');
			if (duree.validity?.badInput) return duree.reportValidity();
			const d = await appeler("creer", {...this.demande, employe, debut, duree: duree.value || this.demande.duree});
			frappe.show_alert({message: "Tâche créée · " + d.nombre + " appel(s)", indicator: "green"});
			this.demande = null;
			await this.ouvrir(d.tache);
		}

		async ouvrir(tache) {
			this.annuaire = this.selection = this.demande = null;
			this.d = await appeler("ouvrir", {tache});
			this.afficher();
		}

		afficher() {
			const d = this.d, b = d.bilan;
			const fini = b.total && b.appeles === b.total;
			this.root.innerHTML = `
				<div class="pr-bar between">
					<div><h3>${texte([d.employe, quand(d.debut)])}</h3>
					<small>${texte([d.tache, d.statut === "Cancelled" ? "Annulée" : d.statut === "Completed" ? "Terminée" :
						d.modifiable ? "En cours" : "Lecture seule"])}</small></div>
					${bouton("accueil", "Listes en cours")}
				</div>
				<div class="pr-meter"><div style="width:${100 * b.appeles / (b.total || 1)}%"></div></div>
				<p class="pr-bilan">${esc(b.texte)}</p>
				${!d.modifiable && d.statut === "Open" ? `<p class="alert alert-info">Lecture seule : seul ${esc(d.employe)} note les appels de cette liste, depuis son compte. Vous suivez ici son avancement.</p>` : ""}
				<div class="pr-carte"></div>
				${fini && d.modifiable ? `<div class="pr-panel">
					<label>Compte rendu<textarea name="rapport" class="form-control" rows="3" maxlength="2000">${esc(b.texte)}</textarea></label>
					<div class="lae-actions">${bouton("cloturer", "Clôturer la prospection", true)}</div></div>` : ""}
				${d.rapport ? `<div class="pr-panel pr-note"><b>Compte rendu</b><br>${esc(d.rapport)}</div>` : ""}
				<div class="pr-panel"><h4>Liste des appels</h4>
					<div class="pr-list">${d.lignes.map((l, i) => `<button type="button" class="pr-row" data-pr="carte" data-index="${i}">
						<span>${l.appele_le ? "✓" : (i + 1)}</span>
						<span>${texte([l.nom, l.societe])}<small>${texte([l.groupe, l.interet || l.joignable || "À appeler", quand(l.date_rappel)])}</small></span>
					</button>`).join("")}</div></div>`;
			const prochain = d.lignes.findIndex(l => !l.appele_le);
			if (prochain !== -1) this.carte(prochain);
			else this.root.scrollIntoView();
		}

		carte(index) {
			const d = this.d, l = d.lignes[index], dernier = l.dernier;
			this.index = index;
			this.root.querySelectorAll('[data-pr="carte"]').forEach((b, i) => b.classList.toggle("active", i === index));
			const choix = (nom, label, valeurs, initial) => `<div class="lae-sec">
				<div class="lae-lab">${label}</div><div class="lae-choix" data-groupe="${nom}">
				${valeurs.map(v => `<button type="button" class="lae-choix-btn${v === initial ? " on" : ""}"
					data-pr="choisir" aria-pressed="${v === initial}">${esc(v)}</button>`).join("")}
				</div></div>`;
			const resultat = l.appele_le ? `<div class="lae-dire pr-note"><b>${texte([quand(l.appele_le), l.joignable, l.interet])}</b><br>${
				texte([l.produits, l.ca_renseigne ? l.ca_possible + " DT/an" : "", l.date_rappel && "Rappel " + quand(l.date_rappel), l.note])}</div>` : "";
			this.el(".pr-carte").innerHTML = `<div class="lae-card">
				<div class="lae-lab">${texte([l.client ? "Client" : "Prospect", l.groupe])} · ${index + 1} sur ${d.lignes.length}</div>
				<div class="lae-nom">${esc(l.nom || l.societe)}</div>
				<div class="lae-lieu">${texte([l.nom && l.societe !== l.nom && l.societe, l.activite])}</div>
				<div class="lae-lieu">${texte([l.adresse, l.ville])}</div>
				${l.email ? `<div class="lae-lieu">${esc(l.email)}</div>` : ""}
				<div class="lae-tels">${window.carte_appel.tels(l.telephones)}</div>
				${l.contacts ? `<div class="lae-lieu pr-note">${esc(l.contacts)}</div>` : ""}
				${dernier ? `<div class="lae-dire pr-note">Dernier appel · ${texte([quand(dernier.appele_le),
					dernier.interet || dernier.joignable, dernier.date_rappel && "Rappel " + quand(dernier.date_rappel), dernier.note])}</div>` : ""}
				${resultat || (!d.modifiable ? "" : `
					${choix("joignable", "Joignable", d.joignable)}
					<div class="pr-qualification" hidden>
						${l.client ? "" : choix("groupe", "Groupe · obligatoire", d.groupes, l.groupe)}
						${choix("interet", "Intérêt", d.interets)}
						<label class="lae-sec pr-rappel" hidden>Date de rappel (facultative)
							<input type="date" name="rappel" class="form-control" min="${frappe.datetime.get_today()}"></label>
						${choix("produits", "Produits · plusieurs choix possibles", d.familles)}
						<label class="lae-sec">Chiffre d’affaires annuel possible en DT
							<input name="ca" class="form-control" inputmode="decimal" placeholder="Montant estimé, si connu"></label>
					</div>
					<label class="lae-sec">Note<textarea name="note" rows="2" class="form-control" maxlength="2000"></textarea></label>
					<div class="lae-actions">${bouton("noter", "Enregistrer et continuer", true)}</div>
				`)}
			</div>`;
			this.root.scrollIntoView();
		}

		valeurs(groupe) {
			return Array.from(this.root.querySelectorAll(`[data-groupe="${groupe}"] .on`), b => b.textContent);
		}

		choisir(b) {
			const groupe = b.parentElement;
			const actif = !b.classList.contains("on");
			for (const autre of Array.from(groupe.children)) {
				if (autre !== b && groupe.dataset.groupe === "produits") continue;
				autre.classList.toggle("on", autre === b && actif);
				autre.setAttribute("aria-pressed", String(autre === b && actif));
			}
			this.el(".pr-qualification").hidden = !this.valeurs("joignable").includes("Oui");
			this.el(".pr-rappel").hidden = !this.valeurs("interet").includes("À rappeler");
		}

		async noter() {
			const d = this.d, l = d.lignes[this.index];
			const joignable = this.valeurs("joignable")[0];
			if (!joignable) return frappe.msgprint("Indiquez si la personne est joignable.");
			const args = {tache: d.tache, appel: l.name, joignable, note: this.champ("note")};
			if (joignable === "Oui") {
				if (!l.client) {
					args.groupe = this.valeurs("groupe")[0];
					if (!args.groupe) return frappe.msgprint("Choisissez le groupe du prospect.");
				}
				args.interet = this.valeurs("interet")[0];
				if (!args.interet) return frappe.msgprint("Précisez l’intérêt.");
				args.ca_possible = this.champ("ca");
				args.produits = this.valeurs("produits");
				if (args.interet === "À rappeler") args.date_rappel = this.champ("rappel");
			}
			const r = await appeler("noter", args);
			Object.assign(l, r.ligne);
			d.bilan = r.bilan;
			this.afficher();
		}

		async cloturer() {
			const r = await appeler("cloturer", {tache: this.d.tache, rapport: this.champ("rapport")});
			Object.assign(this.d, {rapport: r.rapport, statut: "Completed", modifiable: false});
			this.afficher();
			frappe.show_alert({message: "Prospection clôturée", indicator: "green"});
		}
	}
})();
