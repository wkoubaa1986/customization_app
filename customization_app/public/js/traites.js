// Le fond d'essai reste local. Seule la photo choisie pour la lecture du RIB est envoyée à l'IA.
(() => {
  const API = "customization_app.traites.";
  const ROLES = ["System Manager", "Accounts Manager", "Accounts User", "Sales Manager", "Sales User"];
  const CLE_PAPIER = "aw.traites.format_papier";
  const PAPIERS = {
    vertical: {
      largeur: 210, hauteur: 297, calage: "aw.traites.decalage.mm.a4-portrait",
      titre: "A4 portrait · insertion verticale",
      conseil: "Glissez la traite à droite du bac, face à imprimer vers le haut, côté des deux montants en premier.",
    },
    a4: {
      largeur: 297, hauteur: 210, calage: "aw.traites.decalage.mm.a4-paysage",
      titre: "A4 paysage · traite en haut à droite",
      conseil: "Sur un essai A4 blanc, superposez la traite en alignant les bords supérieur et droit.",
    },
    traite: {
      largeur: 175, hauteur: 115, calage: "aw.traites.decalage.mm.175x115",
      titre: "Format personnalisé · 175 × 115 mm paysage",
      conseil: "Faites un essai sur papier blanc au format de la traite.",
    },
  };
  const dt = montant => Number(montant).toLocaleString("fr-FR", {minimumFractionDigits: 3, maximumFractionDigits: 3}) + " DT";
  const millimes = lignes => lignes.reduce((s, l) => s + Math.round(1000 * Number(l.montant || 0)), 0);
  const bouton = (texte, classe) => $('<button type="button" class="btn btn-sm btn-default">').addClass(classe).text(texte);

  function ouvrir(source, saisie) {
    frappe.call({
      method: API + "preparer", args: {source: JSON.stringify(source)}, freeze: true,
      callback({message}) {
        if (message) afficher(source, message, saisie);
      },
    });
  }

  function fournisseur(nom, paiements, creation) {
    // Une copie minimale. Ni la photo de la pièce, ni le code de dispense, ni les autres modes.
    const traites = paiements.filter(p => p.mode === "Traite bancaire");
    const lignes = traites.map(p => ({
      montant: p.montant, echeance: p.echeance, numero: p.n_piece || p.n_cheque || "",
    }));
    if (!lignes.length || lignes.some(l => !(l.montant > 0) || !l.echeance)) {
      return frappe.msgprint(__("Renseignez le montant et l’échéance de chaque traite avant l’impression."));
    }
    const banque = traites[0].banque_paiement;
    if (!banque || traites.some(t => t.banque_paiement !== banque)) {
      return frappe.msgprint(__("Choisissez la banque de chaque traite. Imprimez une seule banque par série."));
    }
    ouvrir({type: "fournisseur", nom: nom || "", banque}, {lignes, creation});
  }

  function client(nom, paiements, selection, total) {
    // Jamais de référence aux lignes de caisse dans l’éditeur du PDF.
    const traites = paiements.filter(p => p.mode === "Traite bancaire");
    const lignes = traites.filter(p => p.saisi && p.montant > 0)
      .map(p => ({montant: p.montant, echeance: p.echeance || ""}));
    if (!lignes.length) {
      const montant = selection.length ? millimes(selection) / 1000 : total;
      lignes.push({montant: montant > 0 ? montant : "", echeance: traites.find(p => p.echeance)?.echeance || ""});
    }
    ouvrir({type: "client", nom}, {lignes});
  }

  function lectureRib(zone, args, champs, remplir) {
    const bloc = zone.find(".aw-lecture-rib");
    const fichier = bloc.find("input");
    const etat = bloc.find('[role="status"]');
    let demande = 0;
    function annuler() {
      demande++;
      etat.empty();
    }
    // Toute saisie pendant la lecture prime sur une réponse tardive.
    zone.on("input change", ".aw-parties input, .aw-parties select", annuler);
    bloc.find("button").on("click", () => fichier.trigger("click"));
    fichier.on("change", e => {
      const photo = e.target.files[0];
      if (!photo) return;
      fichier.val("");
      annuler();
      const numero = demande;
      if (!["image/jpeg", "image/png", "image/webp"].includes(photo.type) || photo.size > 10 * 1024 * 1024) {
        return etat.text("Choisissez une photo JPEG, PNG ou WebP de 10 Mo maximum.");
      }
      etat.text("Lecture du RIB en cours…");
      const erreur = () => {
        if (numero === demande) etat.text("Lecture indisponible. Vous pouvez saisir les coordonnées à la main.");
      };
      const lecteur = new FileReader();
      lecteur.onerror = erreur;
      lecteur.onload = () => {
        if (numero !== demande) return;
        frappe.call({
          method: API + "lire_rib", args: {...args, photo: lecteur.result}, error: erreur,
          callback: ({message: lu}) => {
            if (numero !== demande) return;
            if (!lu?.rib) return etat.text(lu?.erreur || "RIB illisible. Saisissez-le à la main.");
            const appliquer = () => {
              if (numero !== demande) return;
              remplir(lu);
              etat.text("Vérifiez la banque, l’agence et les 20 chiffres sur le document avant d’imprimer.");
            };
            if (!champs.rib.val() && !champs.agence.val() && !champs.banque.val()) return appliquer();
            etat.text([lu.banque, lu.agence, "RIB finissant par " + lu.rib.slice(-4)].filter(Boolean).join(" · ") + " ");
            bouton("Remplacer les coordonnées affichées", "aw-utiliser-rib").appendTo(etat).on("click", appliquer);
          },
        });
      };
      lecteur.readAsDataURL(photo);
    });
    return annuler;
  }

  function afficher(source, infos, saisie) {
    const client = !!infos.client;
    const emises = source.type === "ordres";
    const lignes = saisie ? saisie.lignes : infos.lignes;
    const proposition = client && millimes(lignes) / 1000;
    const args = {source: JSON.stringify(source)};
    let lien, fond, annulerLecture, version = 0;
    const d = new frappe.ui.Dialog({
      title: client ? __("Créer une traite client") : __("Imprimer les traites émises"),
      size: "large",
      fields: [{fieldtype: "HTML", fieldname: "papier"}],
      primary_action_label: __("Préparer le PDF"),
      primary_action: produire,
      onhide() {
        annulerLecture?.();
        invalider();
        if (fond) URL.revokeObjectURL(fond);
        zone.empty();
      },
    });
    const zone = d.fields_dict.papier.$wrapper;
    zone.html(`<section class="aw-traites">
      <style>
        .aw-traites .aw-grille {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,225px),1fr));gap:7px 12px}
        .aw-traites label {display:block;margin:0;font-size:12px}
        .aw-traites input, .aw-traites .aw-grille select {margin-top:3px;min-width:0}
        .aw-traites .aw-grille select {appearance:auto;cursor:pointer}
        .aw-traites .aw-memoire:not(:empty) {display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:8px}
        .aw-traites .aw-memoire a {text-decoration:underline}
        .aw-traites .aw-lecture-rib {margin:8px 0}
        .aw-traites .aw-lecture-rib [role=status]:not(:empty) {margin-top:5px}
        .aw-traites .aw-ligne {display:flex;align-items:end;gap:6px;flex-wrap:wrap;margin:6px 0}
        .aw-traites .aw-ligne label {flex:1 1 105px;min-width:0}
        .aw-traites summary {cursor:pointer;font-weight:600;margin:12px 0 6px}
        .aw-traites .aw-papier {appearance:auto;cursor:pointer;margin-top:3px}
        .aw-traites .aw-pdf {scroll-margin-top:84px}
        .aw-traites .aw-position {display:flex;align-items:center;gap:12px;margin:12px 0}
        .aw-traites .aw-feuille {flex:none;width:84px;aspect-ratio:297 / 210;border:1px solid #8794a0;background:#fff}
        .aw-traites .aw-feuille::after {content:"";display:block;width:58.92%;height:54.76%;margin-left:auto;
          background:#d5eeff;border:1px solid #2079ad}
        .aw-traites .aw-feuille.aw-vertical {width:44px;aspect-ratio:210 / 297;position:relative}
        .aw-traites .aw-feuille.aw-vertical::before {content:"PDF";position:absolute;bottom:2px;right:5px;
          color:#465767;font-size:10px;font-weight:600}
        .aw-traites .aw-feuille.aw-vertical::after {width:54.76%;height:58.92%;margin-left:0;border-top-width:3px}
        .aw-traites .aw-apercu {position:relative;aspect-ratio:175 / 115;overflow:hidden;background:white;
          margin-top:5px;outline:1px solid var(--border-color)}
        .aw-traites .aw-apercu img {position:absolute;top:0;left:0;width:100%;height:100%;max-height:none}
        .aw-traites .aw-fond {opacity:.48}
        @media print {.aw-traites {display:none!important}}
      </style>
        <p class="text-muted">${client ? "À faire signer par le client. Encaissez la traite à son retour en caisse."
          : emises ? "Vérifiez les numéros préimprimés et l’ordre des feuilles avant de lancer la série."
            : "Après impression, revenez en caisse pour saisir chaque numéro préimprimé et sa photo."}</p>
        ${client ? `<div class="aw-lecture-rib">
          <button type="button" class="btn btn-default btn-sm">Lire la photo du RIB par IA</button>
          <input type="file" accept="image/jpeg,image/png,image/webp" hidden>
          <span class="text-muted small">La photo choisie sera envoyée à OpenAI pour lecture.</span>
          <div role="status" class="small"></div>
        </div>` : ""}
        <div class="aw-grille aw-parties"></div>
        <div class="aw-memoire"></div>
        <div class="aw-echeances"></div>
        <div class="aw-ligne aw-actions"><strong class="aw-total" aria-live="polite"></strong></div>
        <details><summary>Impression · <span class="aw-mode"></span></summary>
          <label>Papier réglé sur l’imprimante
            <select class="form-control aw-papier" data-champ="format_papier"></select>
          </label>
          <div class="aw-grille aw-reglages"></div>
          <p class="text-muted">Corrigez dans le sens de lecture de la traite. Une valeur négative déplace vers la gauche ou le haut.
            Les réglages sont conservés par format sur ce poste.</p>
          <label>Scan de la traite recadré aux quatre bords (PNG ou JPEG, local uniquement)
            <input type="file" class="aw-scan" accept="image/png,image/jpeg">
          </label>
          <div class="aw-avis-scan text-warning" role="status"></div>
        </details>
        <div class="aw-resultat" hidden>
          <div class="aw-ligne">
            <a class="btn btn-primary aw-pdf" target="_blank" rel="noopener">Ouvrir le PDF pour imprimer</a>
            <select class="form-control aw-select" aria-label="Page de l’aperçu" style="width:auto;max-width:100%"></select>
          </div>
          <div class="aw-position">
            <div class="aw-feuille" aria-hidden="true"></div>
            <div><strong class="aw-format"></strong> · Taille réelle (100 %), sans ajustement.
              <span class="aw-essai"></span></div>
          </div>
          <div class="small text-muted">Aperçu de la traite · 175 × 115 mm · Le fond ne s’imprime pas.</div>
          <div class="aw-apercu"><img class="aw-fond" alt="" hidden><img class="aw-page" alt="Aperçu de la traite"></div>
        </div>
      </section>`);
    const trouver = nom => zone.find(".aw-" + nom);
    const champs = {};
    function champ(nom, titre, valeur, type = "text", fixe = false, parent = trouver("parties")) {
      const label = $("<label>").text(titre).appendTo(parent);
      const input = $('<input class="form-control" autocomplete="off">').attr({type, maxlength: 140})
        .val(valeur ?? "").prop("readOnly", fixe).appendTo(label);
      if (nom) champs[nom] = input.attr("data-champ", nom);
      return input;
    }

    champ("tire", "Tiré · qui paie", infos.tire);
    champ("beneficiaire", "À l’ordre de", infos.beneficiaire, "text", client || (emises && !!infos.beneficiaire));
    champ("adresse", "Adresse du tiré (facultative)", infos.adresse);
    champ("lieu", "Lieu de création", infos.lieu);
    if (!emises) champ("creation", "Date de création", saisie?.creation || infos.creation, "date");
    let domiciliation = infos;
    let choisirBanque = banque => champs.banque.val(banque);
    if (client && infos.banques?.length) {
      const label = $("<label>").text("Banque du tiré").appendTo(trouver("parties"));
      const choix = $('<select class="form-control" data-champ="banque">').appendTo(label);
      $("<option>").val("").text("Choisir une banque").appendTo(choix);
      const manuel = "__saisie_manuelle__";
      $("<option>").val(manuel).text("Autre banque · saisie manuelle").appendTo(choix);
      for (const nom of infos.banques) $("<option>").val(nom).text(nom).appendTo(choix);
      // Une ancienne domiciliation peut déjà contenir l’agence. La garder intacte pour ce client seul.
      if (infos.banque && !infos.banques.includes(infos.banque)) {
        $("<option>").val(infos.banque).text(infos.banque + " (fiche client)").appendTo(choix);
      }
      champs.banque = choix.val(infos.banque || "");
      const libre = champ(null, "Nom de la banque", "").addClass("aw-banque-libre");
      libre.parent().prop("hidden", true);
      let precedente = choix.val();
      function montrerSaisie() {
        const autre = choix.val() === manuel;
        libre.parent().prop("hidden", !autre);
        champs.banque = autre ? libre : choix;
        precedente = choix.val();
      }
      choisirBanque = banque => {
        const autre = banque && !infos.banques.includes(banque) && banque !== infos.banque;
        choix.val(autre ? manuel : banque);
        libre.val(autre ? banque : "");
        montrerSaisie();
      };
      choix.on("change", () => {
        if (choix.val() === manuel) libre.val(precedente);
        // Ne pas associer les coordonnées d’une banque à une autre sur le papier.
        const retour = choix.val() && choix.val() === domiciliation.banque;
        if (choix.val() !== manuel && precedente !== choix.val() && (precedente || retour)) {
          champs.agence.val(retour ? domiciliation.agence || "" : "");
          champs.rib.val(retour ? domiciliation.rib || "" : "");
        }
        montrerSaisie();
      });
    } else {
      champ("banque", client ? "Banque du tiré" : "Payé depuis " + infos.banque + " · nom à imprimer",
        infos.banque, "text", !client && !!infos.rib);
    }
    champ("agence", client ? "Agence du tiré (facultative)" : "Agence", infos.agence,
      "text", !client && !!infos.rib && !!infos.agence);
    champ("rib", "RIB du tiré · 20 chiffres", infos.rib, "text", !client && !!infos.rib)
      .attr({inputmode: "numeric", maxlength: 30, dir: "ltr"});
    let saisieManuelle = false;
    function proposerSaisieManuelle() {
      const rib = champs.rib.val(), agence = champs.agence.val();
      bouton("Saisie manuelle pour cette impression", "aw-saisie-compte").appendTo(trouver("memoire"))
        .on("click", function () {
          saisieManuelle = !saisieManuelle;
          if (!saisieManuelle) {
            champs.banque.val(infos.banque);
            champs.rib.val(rib);
            champs.agence.val(agence);
          }
          champs.banque.prop("readOnly", !saisieManuelle);
          champs.rib.prop("readOnly", !saisieManuelle);
          champs.agence.prop("readOnly", !saisieManuelle && !!agence);
          $(this).text(saisieManuelle ? "Reprendre les coordonnées du compte" : "Saisie manuelle pour cette impression");
          invalider();
        });
    }
    if (client) {
      annulerLecture = lectureRib(zone, {...args, client: infos.client}, champs, lu => {
        choisirBanque(lu.banque || "");
        champs.agence.val(lu.agence || "");
        champs.rib.val(lu.rib);
        invalider();
      });
    } else if (infos.rib) {
      proposerSaisieManuelle();
    }
    if (!client && !infos.rib) {
      const zoneCompte = trouver("memoire");
      $("<p>").addClass("text-warning").text(`RIB absent ou invalide sur le compte ${infos.banque}. Saisissez-le pour ce tirage.`).appendTo(zoneCompte);
      if (infos.peut_retenir) {
        bouton("Retenir sur le compte bancaire", "aw-retenir-compte").appendTo(zoneCompte)
          .on("click", () => frappe.call({
            method: API + "retenir_compte", freeze: true,
            args: {...args, banque: champs.banque.val(), rib: champs.rib.val(), agence: champs.agence.val()},
            callback({message}) {
              if (!message) return;
              champs.banque.prop("readOnly", true);
              champs.rib.val(champs.rib.val().replace(/[\s-]/g, "")).prop("readOnly", true);
              champs.agence.prop("readOnly", true);
              zoneCompte.empty().text("Coordonnées retenues sur le compte bancaire.");
              proposerSaisieManuelle();
            },
          }));
      }
    }
    if (client && infos.peut_retenir) {
      bouton("Retenir le RIB et la banque sur la fiche client", "aw-retenir").appendTo(trouver("memoire"))
        .on("click", () => {
          const coordonnees = {rib: champs.rib.val(), banque: champs.banque.val(), agence: champs.agence.val()};
          frappe.call({
            method: API + "retenir", freeze: true, args: {...args, client: infos.client, ...coordonnees},
            callback: r => {
              if (!r.message) return;
              domiciliation = coordonnees;
              frappe.show_alert({message: __("Coordonnées bancaires retenues."), indicator: "green"});
            },
          });
        });
    }
    if (client && frappe.model.can_write("Config Caisse")) {
      $('<a class="btn btn-link btn-sm" href="/app/config-caisse#banques_traites_clients" target="_blank" rel="noopener">')
        .text("Modifier la liste des banques").attr("title", "Config Caisse → Traites clients")
        .appendTo(trouver("memoire"));
    }

    function bilan() {
      const total = millimes(lignes) / 1000;
      const depassement = proposition && total > proposition;
      trouver("total").text(`${lignes.length} traite(s) · ${dt(total)}` +
        (proposition ? " / reste proposé " + dt(proposition) : client ? " · vérifiez le reste dû" : "") +
        (depassement ? " · dépassement de " + dt(total - proposition) : ""))
        .toggleClass("text-warning", !!depassement);
    }
    function rendre() {
      const liste = trouver("echeances").empty();
      lignes.forEach((l, i) => {
        const ligne = $('<div class="aw-ligne">').appendTo(liste);
        if (l.numero) $("<b>").text("N° " + l.numero).appendTo(ligne);
        if (emises) champ(null, "Création", l.creation, "date", false, ligne)
          .on("input change", e => { l.creation = e.target.value; });
        champ(null, "Montant (DT)", l.montant, "number", !client, ligne)
          .attr({min: "0.001", step: "0.001"}).on("input", e => { l.montant = e.target.value; bilan(); });
        champ(null, "Échéance", l.echeance, "date", !client, ligne)
          .on("input change", e => { l.echeance = e.target.value; });
        if (client && lignes.length > 1) {
          bouton("×", "aw-retirer").attr("aria-label", "Retirer la traite " + (i + 1)).appendTo(ligne)
            .on("click", () => { lignes.splice(i, 1); rendre(); });
        }
      });
      trouver("ajout").prop("disabled", lignes.length >= infos.max_pages);
      bilan();
      invalider();
    }
    if (client) {
      bouton("+ Échéance", "aw-ajout").prependTo(trouver("actions")).on("click", () => {
        const debut = lignes[0].echeance;
        const reste = Math.round(1000 * proposition) - millimes(lignes);
        lignes.push({montant: reste > 0 ? reste / 1000 : "",
          echeance: debut ? frappe.datetime.add_months(debut, lignes.length).slice(0, 10) : ""});
        rendre();
      });
    }
    let papier = "vertical";
    const calages = {};
    for (const [format, reglage] of Object.entries(PAPIERS)) {
      $("<option>").val(format).text(reglage.titre).appendTo(trouver("papier"));
      try {
        if (localStorage.getItem(CLE_PAPIER) === format) papier = format;
        calages[format] = JSON.parse(localStorage.getItem(reglage.calage) || "null");
      } catch (_) { /* stockage indisponible ou réglage illisible */ }
    }
    trouver("mode").text(PAPIERS[papier].titre);
    for (const [axe, label] of [["x", "Droite (mm)"], ["y", "Bas (mm)"]]) {
      champ(axe, label, Number(calages[papier]?.[axe]) || 0, "number", false, trouver("reglages"))
        .attr({min: -20, max: 20, step: 0.1});
    }
    champs.format_papier = trouver("papier").val(papier).on("change", function () {
      calages[papier] = {x: champs.x.val(), y: champs.y.val()};
      papier = $(this).val();
      trouver("mode").text(PAPIERS[papier].titre);
      for (const axe of ["x", "y"]) champs[axe].val(Number(calages[papier]?.[axe]) || 0);
    });
    trouver("fond").on("load", function () {
      // Ne pas étirer un scan de la feuille entière sur les cases du carnet.
      const conforme = Math.abs(this.naturalWidth / this.naturalHeight / (175 / 115) - 1) < 0.02;
      this.hidden = !conforme;
      trouver("avis-scan").text(conforme ? "" : "Recadrez le scan sur la traite de 175 × 115 mm en paysage.");
    }).on("error", () => trouver("avis-scan").text("Scan illisible. Choisissez une image PNG ou JPEG."));
    trouver("scan").on("change", e => {
      if (fond) URL.revokeObjectURL(fond);
      const fichier = e.target.files[0];
      fond = fichier && ["image/jpeg", "image/png"].includes(fichier.type) ? URL.createObjectURL(fichier) : null;
      trouver("avis-scan").text("");
      trouver("fond").prop("hidden", true).attr("src", fond);
    });
    zone.on("input change", "input:not([type=file]), select[data-champ]", invalider);
    function invalider() {
      version++;
      if (lien) URL.revokeObjectURL(lien);
      lien = null;
      trouver("pdf").removeAttr("href");
      trouver("page").removeAttr("src");
      trouver("select").off("change").empty();
      trouver("resultat").prop("hidden", true);
    }
    function produire() {
      annulerLecture?.();
      invalider();
      const demande = version;
      const donnees = {client: infos.client, lignes};
      if (saisieManuelle) donnees.saisie_manuelle = true;
      for (const [nom, input] of Object.entries(champs)) donnees[nom] = input.val().trim();
      if (!client && donnees.banque !== infos.banque) {
        donnees.nom_banque_imprime = donnees.banque;
        donnees.banque = infos.banque;
      }
      frappe.call({
        method: API + "imprimer", freeze: true, args: {...args, donnees: JSON.stringify(donnees)},
        callback({message}) {
          if (!message || demande !== version) return;
          const {x, y, format_papier} = donnees;
          const reglage = PAPIERS[format_papier];
          if (message.largeur_mm !== reglage.largeur || message.hauteur_mm !== reglage.hauteur) {
            return frappe.msgprint(__("Le format du PDF ne correspond pas au papier choisi. Actualisez la page."));
          }
          try {
            localStorage.setItem(CLE_PAPIER, format_papier);
            localStorage.setItem(reglage.calage, JSON.stringify({x, y}));
          } catch (_) { /* navigateur privé */ }
          const pdf = Uint8Array.from(atob(message.pdf), c => c.charCodeAt(0));
          lien = URL.createObjectURL(new Blob([pdf], {type: "application/pdf"}));
          trouver("pdf").attr("href", lien);
          trouver("format").text(reglage.titre);
          trouver("feuille").prop("hidden", format_papier === "traite").toggleClass("aw-vertical", format_papier === "vertical");
          trouver("essai").text(reglage.conseil);
          const choix = trouver("select");
          lignes.forEach((l, i) => $("<option>").val(i).text(`Page ${i + 1} · ${l.numero ? "n° " + l.numero + " · " : ""}${dt(l.montant)}`).appendTo(choix));
          choix.on("change", () => trouver("page").attr("src", "data:image/png;base64," + message.apercus[choix.val()]));
          choix.trigger("change");
          trouver("resultat").prop("hidden", false);
          trouver("pdf")[0].scrollIntoView({block: "start"});
        },
      });
    }
    rendre();
    d.show();
  }

  window.aw_traites = {client, fournisseur, ordres: ordres => ouvrir({type: "ordres", ordres})};
  for (const type of ["Sales Order", "Sales Invoice"]) {
    frappe.ui.form.on(type, {refresh(frm) {
      const titre = __("Créer une traite");
      frm.remove_custom_button(titre);
      if (!ROLES.some(role => frappe.user_roles.includes(role)) || frm.is_new() || !frm.doc.customer ||
          frm.doc.docstatus === 2 || frm.doc.is_return || frm.doc.currency !== "TND") return;
      frm.add_custom_button(titre, () => {
        if (frm.is_dirty()) return frappe.msgprint(__("Enregistrez la vente avant de préparer la traite."));
        ouvrir({type, nom: frm.doc.name});
      });
    }});
  }
})();
