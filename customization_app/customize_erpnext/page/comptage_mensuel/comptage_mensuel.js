frappe.pages["comptage-mensuel"].on_page_load = function (wrapper) {
  const page = frappe.ui.make_app_page({parent: wrapper, title: "Comptage du stock", single_column: true});
  const root = $('<div class="cm-stock">').appendTo(page.main);
  const api = async (method, args = {}) => (await frappe.call({
    method: "customization_app.comptage_mensuel." + method, args, freeze: true,
  })).message;
  const dt = v => Number(v).toLocaleString("fr-FR", {maximumFractionDigits: 3});
  const jour = v => frappe.datetime.str_to_user(v);
  const mois = v => new Date(v.slice(0, 7) + "-02T12:00:00").toLocaleDateString("fr-FR", {month:"long", year:"numeric"});
  const zone = v => v === "__sans__" ? "Non rangé" : v.replace(/^(Magasin|Hall) - /, "");
  const el = (tag, cls, txt) => $(document.createElement(tag)).addClass(cls).text(txt ?? "");
  const btn = (label, fn, parent, primary = false) => el("button", "btn btn-sm " + (primary ? "btn-primary" : "btn-default"), label)
    .attr("type", "button").on("click", fn).appendTo(parent);
  const badge = text => el("span", "cm-badge", text);

  async function liste() {
    let data = await api("liste");
    // Ouvrir les fiches arrivées à échéance aussi sur les sites où le planificateur est en pause.
    if (data.beneficiaires.length) {
      for (const employee of data.beneficiaires) {
        try {
          await api("ouvrir", {employee});
        } catch {
          // Frappe affiche l’erreur. L’historique et le bouton de reprise restent accessibles.
        }
      }
      data = await api("liste");
    }
    root.empty();
    for (const emp of data.beneficiaires) {
      btn("Ouvrir le comptage du mois · " + (data.noms[emp] || emp), async () => fiche(await api("ouvrir", {employee:emp})), root, true);
    }
    for (const f of data.fiches) {
      const row = el("div", "cm-list-item").appendTo(root);
      el("strong", "", data.noms[f.employee] || f.employee).appendTo(row);
      el("span", "cm-muted", f.type_comptage + " · " + mois(f.mois)).appendTo(row);
      row.append(badge(f.statut));
      btn("Consulter", () => fiche(f.name), row);
    }
    if (data.publication_en_attente) el("p", "cm-empty", data.publication_en_attente).appendTo(root);
    else if (!data.fiches.length && !data.beneficiaires.length) el("p", "cm-empty", "Aucun contrôle à afficher.").appendTo(root);
  }

  async function fiche(name, vue = {filtre:"Tout", mot:"", page:0}) {
    const f = await api("consulter", {name});
    const saisie = f.droits.compteur && f.statut === "À compter";
    const modifications = new Map(), notes = new Map();
    const total = f.lignes.length;
    const depotDe = l => l.defectueux ? "Défectueux" : (l.entrepot === f.entrepot_hall ? "Hall" : "Magasin");
    const depotsNegatifs = new Set(f.lignes.filter(l => l.negatif?.depot < 0).map(l => JSON.stringify([l.entrepot, l.code])));
    const negatifs = new Set(f.lignes.filter(l => l.negatif).map(l => JSON.stringify([l.entrepot, l.code])));
    root.empty();
    btn("‹ Tous les contrôles", () => {
      if (!(modifications.size || notes.size) || window.confirm("Quitter sans enregistrer la saisie ?")) liste();
    }, root);
    const titre = el("header", "cm-title").appendTo(root);
    el("h2", "", f.nom).appendTo(titre);
    titre.append(el("span","cm-month", f.type_comptage + " · " + mois(name.slice(-7))), badge(f.statut));

    const cartes = el("div", "cm-cards").appendTo(root);
    function carte(label, valeur, sousTitre) {
      const c = el("section", "cm-card").appendTo(cartes);
      c.append(el("h3", "", label), el("strong", "cm-number", valeur), el("span","cm-muted", sousTitre));
      return c;
    }
    function details(parent, label, listes) {
      const d = el("details", "cm-details").appendTo(parent);
      el("summary", "", label).appendTo(d);
      listes.forEach(items => {
        const chips = el("div","cm-chips").appendTo(d);
        items.forEach(item => el("span", "", item).appendTo(chips));
      });
    }
    const annuel = f.type_comptage === "Annuel";
    const mag = carte("Magasin", annuel ? "100 %" : dt(100 * f.couverture / f.valeur) + " %",
      (annuel ? "Inventaire complet" : "Objectif " + f.objectif + " %") + " · " + dt(f.couverture) + " sur " + dt(f.valeur) + " DT");
    details(mag, "Voir les " + f.magasin.length + " zones", [f.magasin.map(zone).sort((a,b) => a.localeCompare(b,"fr",{numeric:true}))]);
    const hall = carte("Hall", f.hall.length + " zones", annuel ? "Tous les articles et emplacements" : f.accessoires.length + " références accessoires tirées au sort");
    details(hall, annuel ? "Voir les emplacements" : "Voir le tirage", annuel ? [f.hall.map(zone)] : [f.hall.map(zone), f.accessoires]);
    const neg = carte("Stocks négatifs", String(negatifs.size), depotsNegatifs.size + " au niveau du dépôt · " +
      (negatifs.size - depotsNegatifs.size) + " en zone uniquement");
    if (negatifs.size) {
      neg.addClass("cm-alert-card");
      btn("Voir les articles", () => {vue.filtre="Négatifs"; vue.mot=""; recherche.val(""); vue.page=0; afficher();}, neg);
    }
    const suivi = el("section", "cm-suivi").appendTo(root);
    const av = el("div", "cm-progress").appendTo(suivi);
    const progression = el("strong","").appendTo(av);
    const progress = el("progress","").attr({"aria-label":"Avancement du comptage",max:total || 1}).appendTo(av);
    function avancement() {
      let n = f.lignes.filter(l => l.compte != null).length;
      for (const [i, v] of modifications) n += Number(v !== "") - Number(f.lignes[i].compte != null);
      progression.text(n + " / " + total + " emplacements saisis");
      progress.val(n);
    }
    avancement();
    const valid = el("div","cm-valid").appendTo(suivi);
    valid.append(el("strong","", f.valide_par ? "Validé par " + f.valide_par : "Validateur"),
      el("span","cm-muted", f.valide_par ? "Écart net · " + dt(f.ecart_net) + " DT" : f.nom_validateur || "À désigner par la direction"));
    if (f.droits.direction && f.statut !== "Validé") {
      btn("Désigner le validateur", () => frappe.prompt([{fieldname:"validateur", fieldtype:"Link", options:"Employee",
        label:"Employé chargé de valider", reqd:1, default:f.validateur || "",
        get_query:() => ({filters:{status:"Active", name:["!=",f.employee], user_id:["is","set"]}})}],
        async ({validateur}) => {await api("designer",{name,validateur}); await fiche(name,vue);}, "Désigner le validateur","Enregistrer"), valid);
    }
    const actions = el("div","cm-actions").appendTo(root);
    if (f.inventaires?.length) {
      const section = el("section", "cm-suivi").appendTo(root);
      el("h3", "", "Recomptage des articles en écart").appendTo(section);
      for (const inv of f.inventaires) {
        const row = el("div", "cm-list-item").appendTo(section);
        el("strong", "", inv.entrepot).appendTo(row);
        if (inv.attend) {
          el("span", "", "En attente de la clôture de " + inv.attend).appendTo(row);
          btn("Actualiser", () => fiche(name, vue), row);
          continue;
        }
        row.append(badge(inv.statut));
        if (f.acces_inventaires) {
          btn(inv.inventaire, () => frappe.set_route("stock-entrepots", {inventaire: inv.inventaire}), row);
        } else el("span", "", inv.inventaire).appendTo(row);
        const v = inv.variation;
        if (v) el("span", "", "Hausse " + dt(v.hausse) + " DT · Baisse " + dt(v.baisse) +
          " DT · Variation nette " + dt(v.net) + " DT").appendTo(row);
        else if (inv.statut === "Terminé") el("span", "", "Aucune variation comptabilisée").appendTo(row);
        for (const e of inv.ecritures || []) {
          el("a", "", e.name).attr("href", frappe.utils.get_form_link(e.doctype, e.name)).appendTo(row);
        }
      }
    }
    async function enregistrer(soumettre, articleDefectueux) {
      for (const v of modifications.values()) {
        if (!v.trim() || !Number.isFinite(Number(v))) return frappe.msgprint("Renseignez une quantité numérique dans chaque case modifiée.");
      }
      const res = await api("enregistrer", {name, version:f.version, quantites:Object.fromEntries(modifications),
        observations:Object.fromEntries(notes), soumettre, article_defectueux:articleDefectueux});
      if (soumettre && res.statut === "À compter") frappe.msgprint("De nouveaux emplacements sont à compter avant de soumettre.");
      await fiche(name,vue);
    }
    if (saisie) {
      btn("Enregistrer la saisie", () => enregistrer(0), actions, true);
      btn("Soumettre pour validation", () => enregistrer(1), actions);
    }
    if (f.droits.validateur && f.statut === "À valider") {
      const decision = async accepter => {
        const res = await api("verifier",{name,version:f.version,accepter});
        if (accepter && res.statut === "À compter") {
          frappe.msgprint("Une zone reste à compter. La fiche revient au compteur avant le calcul de l’écart.");
        }
        await fiche(name,vue);
      };
      btn("Valider et calculer l’écart", () => decision(1), actions, true);
      btn("Renvoyer au compteur", () => decision(0), actions);
    }

    if (f.peut_creer_perte && Object.values(f.reste_defectueux).some(v => v > 0)) {
      btn("Créer une perte de stock défectueux", () => {
        const d = new frappe.ui.Dialog({title:"Sortir des articles défectueux en perte", size:"large",
          fields:[{fieldname:"selection",fieldtype:"HTML"}], primary_action_label:"Créer la sortie",
          primary_action:() => {
            const quantites = Object.create(null);
            for (const [code, input] of champs) {
              if (!input.val() || Number(input.val()) === 0) continue;
              const q = Number(input.val());
              if (!Number.isFinite(q) || q <= 0 || q > f.reste_defectueux[code]) {
                return frappe.msgprint("Vérifiez les quantités sélectionnées et le maximum validé.");
              }
              quantites[code] = q;
            }
            if (!Object.keys(quantites).length) return frappe.msgprint("Sélectionnez une quantité à sortir.");
            frappe.confirm("Confirmer la sortie définitive des quantités sélectionnées du dépôt défectueux ?", async () => {
              d.disable_primary_action();
              try {
                await frappe.call({method:"customization_app.pertes_stock_defectueux.creer",
                  args:{name,version:f.version,quantites},freeze:true});
                d.hide();
                await fiche(name,vue);
              } finally { d.enable_primary_action(); }
            });
          }});
        const champs = new Map(), panel = d.fields_dict.selection.$wrapper;
        for (const l of f.lignes.filter(l => l.defectueux && f.reste_defectueux[l.code] > 0)) {
          const label = el("label","cm-ligne-perte").appendTo(panel);
          label.append(el("span","",l.libelle + " · " + l.code),el("small","cm-muted","Maximum validé · " + dt(f.reste_defectueux[l.code]) + " " + l.unite));
          champs.set(l.code, $('<input class="form-control" type="number" step="any" min="0" placeholder="0">')
            .attr("max",f.reste_defectueux[l.code]).appendTo(label));
        }
        d.show();
      }, actions, true);
    }
    for (const perte of f.pertes_defectueux || []) {
      el("a","btn btn-default btn-sm","Sortie pour perte · " + perte.piece)
        .attr("href",frappe.utils.get_form_link("Stock Entry",perte.piece)).appendTo(actions);
    }

    const outils = el("div","cm-tools").appendTo(root);
    const filtres = el("div","cm-filters").attr("aria-label","Filtrer les emplacements").appendTo(outils);
    const recherche = $('<input type="search" class="form-control" placeholder="Zone, article ou code…" aria-label="Rechercher un emplacement">')
      .val(vue.mot).on("input", function () {vue.mot=this.value; vue.page=0; afficher();}).appendTo(outils);
    const criteres = ["Tout","Magasin","Hall"];
    if (f.entrepot_defectueux) criteres.push("Défectueux");
    criteres.push("Négatifs","À saisir");
    for (const label of criteres) btn(label, () => {vue.filtre=label; vue.page=0; afficher();}, filtres);
    const ajoutDefectueux = saisie && f.entrepot_defectueux ? btn("Ajouter un article défectueux trouvé", () =>
      frappe.prompt([{fieldname:"code", fieldtype:"Link", options:"Item", label:"Article trouvé", reqd:1,
        get_query:() => ({filters:{is_stock_item:1}})}], ({code}) => enregistrer(0,code)), outils) : null;
    const listeArticles = el("div","cm-articles").appendTo(root);
    const pages = el("div","cm-pages").appendTo(root);
    const tri = new Intl.Collator("fr", {numeric:true, sensitivity:"base"});
    const comparerZones = (a, b) => Number(a === "__sans__") - Number(b === "__sans__") ||
      tri.compare(zone(a), zone(b)) || a.localeCompare(b);
    const parArticle = new Map();
    const cleArticle = l => JSON.stringify([l.entrepot, l.code]);
    const qte = new Intl.NumberFormat("fr-FR", {maximumFractionDigits:6});
    const parZone = new Map();
    f.lignes.forEach((l, i) => {
      const cle = cleArticle(l);
      if (!parArticle.has(cle)) parArticle.set(cle, []);
      parArticle.get(cle).push(i);
      if (depotDe(l) !== "Magasin") return;
      if (!parZone.has(l.zone)) parZone.set(l.zone, []);
      parZone.get(l.zone).push(i);
    });
    const choixZone = $('<select class="form-control cm-zone-select" aria-label="Zone du Magasin">').appendTo(outils);
    choixZone.append(el("option", "", "Toutes les zones du Magasin").val(""));
    for (const z of [...parZone.keys()].sort(comparerZones)) {
      choixZone.append(el("option", "", zone(z)).val(z));
    }
    choixZone.val(vue.zone || "").on("change", function () {
      vue.zone = this.value;
      vue.page = 0;
      afficher();
    });
    const indexes = Array.from(f.lignes.keys()).sort((i, j) => {
      const a = f.lignes[i], b = f.lignes[j];
      const ordreDepot = ["Magasin","Hall","Défectueux"];
      const cmpDepot = ordreDepot.indexOf(depotDe(a)) - ordreDepot.indexOf(depotDe(b));
      if (cmpDepot) return cmpDepot;
      const negatifsEnPremier = Number(!!b.negatif) - Number(!!a.negatif);
      if (depotDe(a) !== "Magasin") return negatifsEnPremier || tri.compare(a.libelle, b.libelle);
      return comparerZones(a.zone, b.zone) || negatifsEnPremier || tri.compare(a.libelle, b.libelle) ||
        tri.compare(a.code, b.code);
    });

    for (const indices of parArticle.values()) {
      indices.sort((a,b) => comparerZones(f.lignes[a].zone, f.lignes[b].zone));
    }

    function repartitionArticle(bloc, indices) {
      bloc.empty();
      const zones = el("div", "cm-repartition-zones").appendTo(bloc);
      let somme = 0, nb = 0;
      for (const i of indices) {
        const l = f.lignes[i];
        const valeur = modifications.get(i) ?? l.compte ?? "";
        if (valeur !== "") {
          somme += Number(valeur);
          nb++;
        }
        el("span", "", zone(l.zone) + " · " + (valeur === "" ? "à compter" : qte.format(valeur))).appendTo(zones);
      }
      const l = f.lignes[indices[0]];
      const depot = depotDe(l);
      const complet = nb === indices.length && f.emplacements_complets;
      const libelle = complet ? "Total compté · " + depot : "Sous-total compté · " + nb + "/" + indices.length + " zones";
      el("strong", "cm-total-article", libelle + " · " + (nb ? qte.format(somme) + " " + l.unite : "—")).appendTo(bloc);
    }

    function progressionZone(z) {
      const cases = parZone.get(z);
      const n = cases.filter(i => (modifications.get(i) ?? f.lignes[i].compte ?? "") !== "").length;
      return n + " / " + cases.length + " saisis";
    }

    function explication(l) {
      const n = l.negatif, p = n.piece;
      const d = el("details","cm-negative");
      el("summary","", (n.depot < 0 ? "Stock du dépôt : " + dt(n.depot) : "Solde de zone : " + dt(n.zone)) + " " + l.unite + " · Pourquoi ?").appendTo(d);
      if (n.depot < 0) {
        el("p","", "Le " + jour(n.le) + ", les sorties enregistrées dépassaient les quantités disponibles dans ce dépôt.").appendTo(d);
        if (p) el("p","", "Dernier passage en négatif · " + jour(p.jour) + " · " + p.numero +
          " · mouvement " + dt(p.mouvement) + " " + l.unite + " · solde de " + dt(p.avant) + " à " + dt(p.apres) + ".").appendTo(d);
        else el("p","", "La pièce à l’origine du passage en négatif n’a pas été identifiée.").appendTo(d);
      } else {
        el("p","", "Au " + jour(n.le) + ", le dépôt totalisait " + dt(n.depot) + " " + l.unite +
          ". La répartition par emplacement attribue les mouvements à la première zone et conserve les derniers comptages des autres zones.").appendTo(d);
      }
      if (saisie) {
        const value = notes.get(l.index) ?? l.observation ?? "";
        $('<textarea maxlength="500" rows="2" class="form-control" placeholder="Observation sur place (facultatif)" aria-label="Observation sur place">')
          .val(value).on("input", function () {
            if (this.value === (l.observation || "")) notes.delete(l.index);
            else notes.set(l.index,this.value);
          }).appendTo(d);
      } else if (l.observation) el("p","", "Observation · " + l.observation).appendTo(d);
      return d;
    }
    function afficher() {
      filtres.children().each(function () {$(this).attr("aria-pressed", String($(this).text() === vue.filtre));});
      if (ajoutDefectueux) ajoutDefectueux.toggle(vue.filtre === "Défectueux");
      choixZone.toggle(vue.filtre === "Magasin");
      const mot = vue.mot.toLocaleLowerCase().trim();
      const lignes = indexes.filter(i => {
        const l = f.lignes[i], depot = depotDe(l);
        if (vue.filtre === "Magasin" && vue.zone && vue.zone !== l.zone) return false;
        if ((["Magasin","Hall","Défectueux"].includes(vue.filtre) && vue.filtre !== depot) ||
            (vue.filtre === "Négatifs" && !l.negatif) ||
            (vue.filtre === "À saisir" && (modifications.get(i) ?? l.compte ?? "") !== "")) return false;
        return [l.entrepot,zone(l.zone),l.libelle,l.code].join(" ").toLocaleLowerCase().includes(mot);
      });
      const taille = 30, derniere = Math.max(0, Math.ceil(lignes.length / taille)-1);
      vue.page = Math.min(vue.page,derniere);
      listeArticles.empty(); pages.empty();
      let groupe;
      const compteurs = new Map();
      const repartitions = new Map();
      for (const i of lignes.slice(vue.page*taille,(vue.page+1)*taille)) {
        const l = f.lignes[i], depot = depotDe(l);
        const magasin = depot === "Magasin";
        const cle = magasin ? l.zone : depot;
        if (cle !== groupe) {
          groupe = cle;
          if (magasin || vue.filtre !== depot) {
            const titreZone = el("h3","cm-zone-heading",magasin ? "Magasin · " + zone(l.zone) : depot).appendTo(listeArticles);
            if (magasin) compteurs.set(cle, el("small","cm-muted",progressionZone(cle)).appendTo(titreZone));
          }
        }
        const row = el("article","cm-row").appendTo(listeArticles);
        const photo = el("div","cm-photo", l.libelle.slice(0,1)).appendTo(row);
        if (l.image && /^(?:\/(?!\/)|https?:\/\/)/i.test(l.image)) {
          $("<img>").attr({loading:"lazy", alt:l.libelle, src:l.image}).on("error", function () {$(this).remove();}).appendTo(photo);
        }
        const item = el("div","cm-item").appendTo(row);
        item.append(el("strong","",l.libelle), el("span","cm-muted",depot === "Hall" ? l.code + " · " + zone(l.zone) : l.code));
        const cleRef = cleArticle(l), emplacements = parArticle.get(cleRef);
        if (emplacements.length > 1) {
          const bloc = el("div", "cm-repartition").appendTo(item);
          if (!repartitions.has(cleRef)) repartitions.set(cleRef, []);
          repartitions.get(cleRef).push(bloc);
          repartitionArticle(bloc, emplacements);
        }
        if (f.accessoires.includes(l.code) && l.entrepot === f.entrepot_hall) item.append(el("small","cm-muted","Accessoire tiré au sort"));
        if (l.negatif) item.append(explication({...l,index:i}));
        const q = el("div","cm-qty").appendTo(row);
        if (saisie) {
          $('<input type="number" step="any" class="form-control">').val(modifications.get(i) ?? l.compte ?? "")
            .attr("aria-label","Quantité comptée · " + l.libelle + " · " + zone(l.zone)).on("input",function () {
              if (this.value === String(l.compte ?? "")) modifications.delete(i);
              else modifications.set(i,this.value);
              avancement();
              for (const bloc of repartitions.get(cleRef) || []) repartitionArticle(bloc, emplacements);
              if (magasin) compteurs.get(l.zone).text(progressionZone(l.zone));
            }).appendTo(q);
        } else q.append(el("strong","",l.compte == null ? "À saisir" : dt(l.compte)));
        q.append(el("small","cm-muted",l.unite));
        if (f.statut === "Validé") q.append(el("small","","Écart · " + dt(l.ecart)));
      }
      if (!lignes.length) listeArticles.append(el("p","cm-empty","Aucun emplacement pour ce filtre."));
      else {
        pages.append(el("span","cm-muted",(vue.page*taille+1)+"–"+Math.min((vue.page+1)*taille,lignes.length)+" sur "+lignes.length));
        if (derniere) {
          btn("Précédent",() => {vue.page--; afficher(); outils[0].scrollIntoView();},pages).prop("disabled",!vue.page);
          btn("Suivant",() => {vue.page++; afficher(); outils[0].scrollIntoView();},pages).prop("disabled",vue.page===derniere);
        }
      }
    }
    afficher();
  }
  wrapper.afficher_comptages = () => {
    const cible = new URLSearchParams(window.location.search).get("fiche") || (frappe.route_options || {}).fiche;
    if (frappe.route_options) delete frappe.route_options.fiche;
    return cible ? fiche(cible) : liste();
  };
};
frappe.pages["comptage-mensuel"].on_page_show = wrapper => wrapper.afficher_comptages();

