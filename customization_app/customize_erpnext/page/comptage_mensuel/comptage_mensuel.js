frappe.pages["comptage-mensuel"].on_page_load = function (wrapper) {
  const page = frappe.ui.make_app_page({parent: wrapper, title: "Comptage du stock", single_column: true});
  const root = $('<div class="cm-stock">').appendTo(page.main);
  const api = async (method, args = {}, freeze = true) => (await frappe.call({
    method: "customization_app.comptage_mensuel." + method, args, freeze,
  })).message;
  const dt = v => Number(v).toLocaleString("fr-FR", {maximumFractionDigits: 3});
  const jour = v => frappe.datetime.str_to_user(v);
  const instant = v => v ? jour(v.slice(0, 10)) + " à " + v.slice(11, 19) : "heure inconnue";
  const mois = v => new Date(v.slice(0, 7) + "-02T12:00:00").toLocaleDateString("fr-FR", {month:"long", year:"numeric"});
  const zone = v => v === "__sans__" ? "Non rangé" : v.replace(/^(Magasin|Hall) - /, "");
  const el = (tag, cls, txt) => $(document.createElement(tag)).addClass(cls).text(txt ?? "");
  const btn = (label, fn, parent, primary = false) => el("button", "btn btn-sm " + (primary ? "btn-primary" : "btn-default"), label)
    .attr("type", "button").on("click", fn).appendTo(parent);
  const badge = text => el("span", "cm-badge", text);
  let enAttente = () => false;
  window.addEventListener("beforeunload", e => {
    if (enAttente()) {
      e.preventDefault();
      e.returnValue = "";
    }
  });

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
    const revue = Array.isArray(f.suivi_articles);
    const cleArticle = l => JSON.stringify([l.entrepot, l.code]);
    const mouvements = new Map((f.suivi_articles || []).map(s => [cleArticle(s), s]));
    const filtreMouvements = "Mouvements ou inventaires";
    const brouillons = new Map(), file = [], champs = new Map();
    let traitement = null, echec = false, actionEnCours = false;
    enAttente = () => brouillons.size > 0;
    const valeurCase = i => {
      const b = brouillons.get("q" + i);
      return b ? (b.erreur ? "" : b.valeur) : (f.lignes[i].compte ?? "");
    };
    const total = f.lignes.length;
    const depotDe = l => l.defectueux ? "Défectueux" : (l.entrepot === f.entrepot_hall ? "Hall" : "Magasin");
    const depotsNegatifs = new Set(f.lignes.filter(l => l.negatif?.depot < 0).map(l => JSON.stringify([l.entrepot, l.code])));
    const negatifs = new Set(f.lignes.filter(l => l.negatif).map(l => JSON.stringify([l.entrepot, l.code])));
    root.empty();
    btn("‹ Tous les contrôles", () => apresSaisies(liste), root);
    if (revue) btn("Actualiser les mouvements", () => fiche(name, vue), root);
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
    const mag = f.valeur == null
      ? carte("Magasin", f.magasin.length + " zones", annuel ? "Inventaire complet" : "Objectif " + f.objectif + " %")
      : carte("Magasin", annuel ? "100 %" : dt(100 * f.couverture / f.valeur) + " %",
        (annuel ? "Inventaire complet" : "Objectif " + f.objectif + " %") + " · " + dt(f.couverture) + " sur " + dt(f.valeur) + " DT");
    details(mag, "Voir les " + f.magasin.length + " zones", [f.magasin.map(zone).sort((a,b) => a.localeCompare(b,"fr",{numeric:true}))]);
    const hall = carte("Hall", f.hall.length + " zones", annuel ? "Tous les articles et emplacements" : f.accessoires.length + " références accessoires tirées au sort");
    details(hall, annuel ? "Voir les emplacements" : "Voir le tirage", annuel ? [f.hall.map(zone)] : [f.hall.map(zone), f.accessoires]);
    const neg = carte("Stocks négatifs", String(negatifs.size), f.droits.compteur && f.statut !== "Validé"
      ? "Observation sur place facultative" : depotsNegatifs.size + " au niveau du dépôt · " +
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
      const n = f.lignes.filter((l, i) => valeurCase(i) !== "").length;
      progression.text(n + " / " + total + " emplacements saisis");
      const v = f.avancement_valeur;
      if (revue && v) {
        const valeur = v.pourcentage == null ? "Aucune valeur attendue" :
          dt(v.pourcentage) + " % de la valeur (" + dt(Math.round(v.saisie)) + " sur " + dt(Math.round(v.total)) + " DT)";
        el("span", "", " · " + valeur).attr("title", "Valeur attendue des emplacements saisis, hors défectueux").appendTo(progression);
      }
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
        ({validateur}) => apresSaisies(async () => {await api("designer",{name,validateur}); await fiche(name,vue);}), "Désigner le validateur","Enregistrer"), valid);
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
    const bilan = el("span", "cm-bilan").attr("role", "status");
    const reprise = saisie && btn("Réessayer", reessayer, actions).hide();
    function etats(cleModifiee) {
      const invalide = [...brouillons.values()].some(b => b.erreur);
      bilan.toggleClass("cm-erreur", echec || invalide).text(echec ? "Non enregistré · envois en attente"
        : invalide ? "Une quantité reste à corriger" : file.length ? "Enregistrement…" : "");
      reprise.toggle(echec);
      for (const [cle, {etat, retry, ligne, note}] of champs) {
        if (cleModifiee && cle !== cleModifiee) continue;
        const b = brouillons.get(cle), le = note ? ligne.observation_le : ligne.compte_le;
        const erreur = b && (b.erreur || echec);
        etat.toggleClass("cm-erreur", !!erreur).text(b
          ? b.erreur || (echec ? "Non enregistré" : b.id ? "Enregistrement…" : "En cours de saisie")
          : le ? "Enregistré à " + le.slice(11, 16) : "");
        retry.toggle(!!b && echec && !b.erreur);
      }
    }

    // Garder chaque sortie de case dans l'ordre, y compris deux corrections de la même case
    // avant la première réponse. Un échec conserve la file et le même identifiant de réessai.
    async function viderFile() {
      while (file.length) {
        const b = file[0], ligne = f.lignes[b.i];
        let res;
        try {
          res = await api("enregistrer", {name, version:f.version, id_envoi:b.id,
            quantites:b.note ? {} : {[b.i]:b.valeur}, observations:b.note ? {[b.i]:b.valeur} : {}}, false);
          if (!res?.version || !res.le || (!b.note && res.quantites?.[b.i] === undefined)) {
            throw Error("Confirmation manquante");
          }
        } catch {
          echec = true;
          etats();
          return;
        }
        f.version = res.version;
        file.shift();
        if (b.note) {
          ligne.observation = b.valeur.trim();
          ligne.observation_le = res.le;
        } else {
          ligne.compte = res.quantites[b.i];
          ligne.compte_le = res.le;
        }
        if (brouillons.get(b.cle) === b) {
          brouillons.delete(b.cle);
          // Afficher l'arrondi du serveur sans écraser une correction déjà commencée.
          if (!b.note && b.valeur !== "" && Number(b.valeur) !== ligne.compte) {
            const visible = champs.get(b.cle);
            visible?.input.val(ligne.compte);
            visible?.actualiser();
          }
        }
        etats();
      }
    }
    function envoyer() {
      etats();
      if (!traitement && !echec && file.length) {
        traitement = viderFile().finally(() => { traitement = null; });
      }
    }
    function reessayer() {
      echec = false;
      envoyer();
    }
    function champ(input, parent, i, note, actualiser) {
      const cle = (note ? "n" : "q") + i, ligne = f.lignes[i];
      input.val(brouillons.get(cle)?.brut ?? (note ? ligne.observation : ligne.compte) ?? "").appendTo(parent);
      const etat = el("small", "cm-etat").attr("role", "status").appendTo(parent);
      const retry = btn("Réessayer", reessayer, parent).hide();
      champs.set(cle, {etat, retry, ligne, note, input, actualiser});
      input.on("input", function () {
        const brut = this.value, valeur = note ? brut : brut.trim().replace(",", ".");
        let erreur = "";
        if (!note && valeur) {
          if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(valeur) || Math.abs(Number(valeur)) > 1e12) {
            erreur = "Quantité invalide";
          } else if (ligne.defectueux && Number(valeur) < 0) erreur = "Zéro ou plus";
        }
        brouillons.set(cle, {i, cle, note, brut, valeur, erreur});
        etats(cle);
        if (actualiser) actualiser();
      }).on("keydown", function (e) {
        if (e.key === "Enter" && !e.isComposing && !(note && e.shiftKey)) {
          e.preventDefault();
          this.blur();
        }
      }).on("blur", function () {
        const b = brouillons.get(cle);
        if (!b || b.id || b.erreur) return;
        b.id = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
        file.push(b);
        envoyer();
      });
    }
    async function apresSaisies(action) {
      if (actionEnCours) return;
      actionEnCours = true;
      try {
        document.activeElement?.blur();
        root.prop("inert", true);
        await traitement;
        if (enAttente()) return frappe.msgprint("Corrigez ou réessayez les saisies non enregistrées avant de continuer.");
        await action();
      } finally {
        root.prop("inert", false);
        actionEnCours = false;
      }
    }
    function enregistrer(soumettre, articleDefectueux) {
      return apresSaisies(async () => {
        const res = await api("enregistrer", {name, version:f.version, quantites:{}, soumettre, article_defectueux:articleDefectueux});
        if (soumettre && res.statut === "À compter") frappe.msgprint("De nouveaux emplacements sont à compter avant de soumettre.");
        await fiche(name,vue);
      });
    }
    if (saisie) {
      btn("Soumettre pour validation", () => enregistrer(1), actions, true);
      actions.append(bilan, reprise);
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
    if (revue) criteres.push(filtreMouvements);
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
        const valeur = valeurCase(i);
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
      const n = cases.filter(i => valeurCase(i) !== "").length;
      return n + " / " + cases.length + " saisis";
    }

    function explication(l) {
      if (l.negatif === true) {
        const bloc = el("div", "cm-observation");
        if (saisie) {
          champ($('<textarea maxlength="500" rows="2" class="form-control" placeholder="Observation sur place (facultatif)" aria-label="Observation sur place">'),
            bloc, l.index, true);
        } else if (l.observation) el("p", "", "Observation · " + l.observation).appendTo(bloc);
        return bloc;
      }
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
      if (l.observation) el("p","", "Observation · " + l.observation).appendTo(d);
      if (l.observations?.length > 1) {
        for (const o of l.observations) {
          el("small", "cm-muted", instant(o.le) + " · " + (o.observation || "Observation effacée")).appendTo(d);
        }
      }
      return d;
    }
    const signe = n => (n > 0 ? "+" : "") + qte.format(n);
    const aBouge = s => s && (s.mouvements.length || s.pendant.length || s.inventaires?.length);
    function historique(item, l) {
      if (!l.saisies?.length) return;
      const valeur = s => s.compte == null ? "Effacé" : qte.format(s.compte);
      if (l.saisies.length === 1) {
        el("small", "cm-muted", (l.compte == null ? "Effacé le " : "Compté le ") + instant(l.compte_le)).appendTo(item);
        return;
      }
      const d = el("details", "cm-historique").appendTo(item);
      el("summary", "", l.saisies.map(s => valeur(s) + " · " + instant(s.le)).join(" → ")).appendTo(d);
      for (const s of l.saisies) {
        el("div", "", valeur(s) + " · " + instant(s.le) + " · " + (s.par || "Auteur non renseigné")).appendTo(d);
      }
    }
    function piece(parent, m, unite) {
      const ligne = el("div", "cm-piece").appendTo(parent);
      el("span", "cm-muted", instant(m.le)).appendTo(ligne);
      el("a", "", (m.libelle || m.type) + " · " + m.numero)
        .attr("href", frappe.utils.get_form_link(m.type, m.numero)).appendTo(ligne);
      el("strong", "", signe(m.quantite) + " " + unite).appendTo(ligne);
      return ligne;
    }
    function comptageZone(parent, l, unite) {
      const ligne = el("div", "cm-piece cm-compte").appendTo(parent);
      el("span", "cm-muted", instant(l.compte_le)).appendTo(ligne);
      el("span", "", "Comptage · " + zone(l.zone)).appendTo(ligne);
      el("strong", "", qte.format(l.compte) + " " + unite).appendTo(ligne);
    }
    // Les comptages de zones et les pièces, dans l'ordre où ils se sont passés.
    function deroulement(parent, s, unite, indices) {
      // Un mouvement passé ENTRE deux comptages de zones est la ligne qui pose question : elle sort en rouge
      // (Wassim, 29/12/2026 : « la ligne après le comptage doit être en rouge »).
      const etapes = [...s.pendant.map(m => ({le:m.le, m, pendant:true})), ...s.mouvements.map(m => ({le:m.le, m}))];
      for (const i of indices) {
        const l = f.lignes[i];
        if (l.compte != null && l.compte_le) etapes.push({le:l.compte_le, l});
      }
      etapes.sort((x, y) => x.le < y.le ? -1 : x.le > y.le ? 1 : 0);
      for (const e of etapes) {
        if (e.m) piece(parent, e.m, unite).toggleClass("cm-pendant", !!e.pendant);
        else comptageZone(parent, e.l, unite);
      }
    }
    // UN chiffre (Wassim, 29/12/2026 : « donne la somme par rapport aux mouvements et ce qu’il a écrit, tout
    // simplement ») : ce qui a été compté, plus ou moins TOUS les mouvements passés depuis le premier comptage
    // de zone. Un mouvement passé entre deux zones est donc retiré (ou ajouté) comme les autres — on suppose
    // qu’il a touché une zone déjà comptée. Il reste signalé en rouge, et la fourchette n’est plus affichée.
    function aTrouver(s) {
      if (s.a_trouver == null) return null;
      return Math.round((s.a_trouver + s.pendant.reduce((t, m) => t + m.quantite, 0)) * 1e6) / 1e6;
    }
    function pendantComptage(parent, s, unite) {
      if (s.a_trouver == null) return;
      const bloc = el("div", "cm-lecture").appendTo(parent);
      const sorties = s.pendant.every(m => m.quantite < 0), entrees = s.pendant.every(m => m.quantite > 0);
      if (!sorties && !entrees) {
        el("strong", "cm-attention", "Entrées et sorties passées pendant le comptage").appendTo(bloc);
        return;
      }
      const noms = cle => [...new Set(s.pendant.flatMap(m => m[cle] || []))].map(zone);
      const avant = noms("zones_avant"), apres = noms("zones_apres");
      const nets = avant.length && apres.length && !avant.some(z => apres.includes(z));
      const somme = qte.format(Math.abs(s.pendant.reduce((t, m) => t + m.quantite, 0))) + " " + unite;
      el("strong", "cm-attention", somme + (sorties ? " sorties du dépôt " : " entrées au dépôt ") + (nets
        ? "après le comptage de " + avant.join(", ") + " et avant celui de " + apres.join(", ")
        : "entre les comptages de deux zones")).appendTo(bloc);
    }
    // « 112 comptés − 25 − 2 − 12 = 73 Pièce » : le calcul, écrit comme on le ferait à la main.
    function calculEcrit(parent, s, unite) {
      const total = aTrouver(s);
      if (total == null) return;
      const mouvements = [...s.pendant, ...s.mouvements].sort((x, y) => x.le < y.le ? -1 : x.le > y.le ? 1 : 0);
      if (!mouvements.length) return;
      const terme = n => (n < 0 ? " − " : " + ") + qte.format(Math.abs(n));
      const detail = mouvements.length <= 8 ? mouvements.map(m => terme(m.quantite)).join("")
        : terme(mouvements.reduce((t, m) => t + m.quantite, 0)) + " (" + mouvements.length + " mouvements)";
      el("div", "cm-somme", qte.format(s.total) + (s.total > 1 ? " comptés" : " compté") + detail + " = " +
        qte.format(total) + " " + unite).appendTo(parent);
    }
    function quantitePrevue(s, unite) {
      const valeur = s.minimum !== s.maximum ? "entre " + qte.format(s.minimum) + " et " +
        qte.format(s.maximum) : qte.format(s.minimum ?? s.a_trouver);
      return valeur + " " + unite;
    }
    function correctionStock(bloc, inv, unite) {
      const d = el("details", "cm-inventaire").appendTo(bloc);
      const quand = inv.pendant ? "pendant" : "après";
      const fixe = inv.apres == null ? "quantité indisponible" : "stock du système fixé à " + qte.format(inv.apres);
      const avant = inv.avant == null ? "" : " (il était à " + qte.format(inv.avant) + ")";
      const alerte = inv.concorde === false;
      el("summary", alerte ? "cm-attention" : "",
        "Inventaire " + quand + " le comptage · " + fixe + avant + (alerte ? " · À vérifier" : "")).appendTo(d);
      const ligne = el("div", "cm-piece").appendTo(d);
      el("a", "", "Inventaire " + inv.numero).attr("href",
        frappe.utils.get_form_link("Stock Reconciliation", inv.numero)).appendTo(ligne);
      el("span", "cm-muted", instant(inv.le) + (inv.par ? " · par " + inv.par : "")).appendTo(ligne);
      if (inv.inventaire) {
        const label = "Inventaire Magasin " + inv.inventaire + (inv.recomptage ? " · Recomptage des écarts" : "");
        if (f.acces_inventaires) btn(label, () => frappe.set_route("stock-entrepots", {inventaire:inv.inventaire}), d);
        else el("div", "", label).appendTo(d);
      }
      let bilan;
      if (inv.minimum == null || inv.apres == null) {
        bilan = inv.minimum == null ? "Comparaison impossible, comptage incomplet ou non daté." : "Quantité à vérifier sur la pièce.";
      } else if (inv.concorde == null) {
        bilan = "Le stock corrigé est dans la fourchette à cet instant (" + quantitePrevue(inv, unite) +
          "). Vérifiez les zones concernées.";
      } else {
        const accord = inv.concorde ? "concorde" : "ne concorde pas";
        bilan = "Le stock corrigé " + accord + " avec le comptage ajusté des mouvements à cet instant (" +
          quantitePrevue(inv, unite) + ").";
      }
      el("div", "", bilan + " L’inventaire seul ne change pas la quantité à trouver.").appendTo(d);
    }
    function suiviDepot(parent, s, unite, indices) {
      const bloc = el("div", "cm-mouvements").toggleClass("cm-bouge", !!aBouge(s)).appendTo(parent);
      const complet = s.total != null;
      const date = complet ? "Fin du comptage de l’article" : "Dernière saisie de l’article";
      el("small", "cm-muted", s.entrepot + " · " + date + " le " + instant(s.depuis)).appendTo(bloc);
      if (s.mouvements.length || s.pendant.length) {
        const calcul = el("details", "cm-calcul").appendTo(bloc);
        const n = s.mouvements.length + s.pendant.length;
        const reserve = !s.pendant.length ? "" : s.pendant.length === n ? " pendant le comptage" :
          " dont " + s.pendant.length + " pendant le comptage";
        el("summary", "", (complet ? "Compté " + qte.format(s.total) + " " + unite + " · " : "") +
          n + (n > 1 ? " mouvements" : " mouvement") + reserve).appendTo(calcul);
        deroulement(calcul, s, unite, indices);
        if (s.pendant.length) pendantComptage(calcul, s, unite);
        calculEcrit(calcul, s, unite);
      }
      if (s.a_trouver == null) {
        el("span", "", "Total indisponible · comptage incomplet ou non daté").appendTo(bloc);
      } else {
        el("strong", "cm-verdict", "= À trouver maintenant au dépôt · " + qte.format(aTrouver(s)) + " " + unite).appendTo(bloc);
      }
      for (const inv of s.inventaires || []) correctionStock(bloc, inv, unite);
      return bloc;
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
            (vue.filtre === filtreMouvements && !aBouge(mouvements.get(cleArticle(l)))) ||
            (vue.filtre === "À saisir" && valeurCase(i) !== "")) return false;
        return [l.entrepot,zone(l.zone),l.libelle,l.code].join(" ").toLocaleLowerCase().includes(mot);
      });
      const taille = 30, derniere = Math.max(0, Math.ceil(lignes.length / taille)-1);
      vue.page = Math.min(vue.page,derniere);
      champs.clear();
      listeArticles.empty(); pages.empty();
      let groupe;
      const compteurs = new Map();
      const repartitions = new Map();
      const suivisAffiches = new Map();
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
          const input = $('<input type="text" inputmode="decimal" autocomplete="off" placeholder="À compter" class="form-control">')
            .attr("aria-label","Quantité comptée · " + l.libelle + " · " + zone(l.zone));
          champ(input, q, i, false, () => {
            avancement();
            for (const bloc of repartitions.get(cleRef) || []) repartitionArticle(bloc, emplacements);
            if (magasin) compteurs.get(l.zone).text(progressionZone(l.zone));
          });
        } else q.append(el("strong","",l.compte == null ? "À compter" : qte.format(l.compte)));
        q.append(el("small","cm-muted",l.unite));
        if (f.statut === "Validé") q.append(el("small","","Écart · " + dt(l.ecart)));
        if (revue) {
          historique(item, l);
          const s = mouvements.get(cleRef);
          if (s && !suivisAffiches.has(cleRef)) {
            suivisAffiches.set(cleRef, suiviDepot(aBouge(s) ? row : item, s, l.unite, emplacements));
          } else if (s) {
            btn("Voir le total et les mouvements du dépôt", () =>
              suivisAffiches.get(cleRef)[0].scrollIntoView({block:"center"}), item);
          }
        }
      }
      if (saisie) etats();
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
    // Le Desk masque la page avant de la réafficher. Garder les saisies non confirmées.
    if (enAttente()) return;
    const cible = new URLSearchParams(window.location.search).get("fiche") || (frappe.route_options || {}).fiche;
    if (frappe.route_options) delete frappe.route_options.fiche;
    return cible ? fiche(cible) : liste();
  };
};
frappe.pages["comptage-mensuel"].on_page_show = wrapper => wrapper.afficher_comptages();

