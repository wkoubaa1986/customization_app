frappe.provide("customization_app.sourcing");

(() => {
  const api = "customization_app.demandes_sourcing.";
  const esc = value => frappe.utils.escape_html(String(value ?? ""));
  const date = value => frappe.datetime.str_to_user(String(value).slice(0, 10));
  const photoFormats = /\.(png|jpe?g|gif|webp|avif|heic|heif|bmp|tiff?)$/i;
  const call = (action, args) => frappe.xcall(api + action, args);
  const pieceURL = value => {
    if (!value) return "";
    try {
      const url = new URL(value, location.origin);
      return ["https:", "http:"].includes(url.protocol) ? esc(url.href) : "";
    } catch { return ""; }
  };

  function bouton(texte, action) {
    return $('<button type="button" class="btn btn-default btn-sm">').text(texte).on("click", action);
  }

  async function pendantEnvoi(dialog, action) {
    const bouton = dialog.get_primary_btn();
    if (bouton.prop("disabled")) return;
    bouton.prop("disabled", true);
    try { await action(); } finally { bouton.prop("disabled", false); }
  }

  function vignette(url) {
    const src = pieceURL(url);
    return src ? `<a href="${src}" target="_blank" rel="noopener"><img src="${src}" width="46" height="46" loading="lazy" style="object-fit:contain" alt="Photo de l’article"></a>` : "";
  }

  // Les pièces restent sur l'appareil jusqu'à l'envoi. Un nouvel essai réutilise le fichier déjà envoyé.
  async function televerser(piece) {
    if (piece.url) return piece.url;
    const body = new FormData();
    body.append("file", piece.file, piece.file.name);
    body.append("is_private", "1");
    const reponse = await fetch("/api/method/upload_file", {
      method:"POST", body, credentials:"same-origin", headers:{"X-Frappe-CSRF-Token":frappe.csrf_token}
    });
    if (!reponse.ok) frappe.throw("Le fichier n’a pas pu être envoyé. Vérifiez sa taille et réessayez.");
    const fichier = (await reponse.json()).message;
    if (!fichier?.is_private || !fichier.file_url) frappe.throw("Le fichier privé n’a pas été enregistré.");
    piece.url = fichier.file_url;
    return piece.url;
  }

  function photoLocale(piece) {
    const url = URL.createObjectURL(piece.file);
    return $('<img alt="Photo choisie">').one("load error", function (e) {
      URL.revokeObjectURL(url);
      if (e.type === "error") this.hidden = true;
    }).attr("src", url);
  }

  function champFichier(zone, cibleCollage, images, initial, apresChoix) {
    let piece;
    const label = $("<label class='control-label d-block'>").text(images ? "Photo (obligatoire)" : "Devis reçu (PDF ou photo)").appendTo(zone);
    const input = $(`<input type="file" accept="${images ? "image/*" : "application/pdf,image/*"}">`).appendTo(label);
    if (images) {
      input.addClass("sr-only");
      $("<span class='btn btn-default btn-sm sourcing-choix-photo'>").text("Choisir une photo").appendTo(label);
    } else {
      input.addClass("form-control");
    }
    const nom = $("<small class='text-muted d-block'>").text("Vous pouvez aussi coller une image.").appendTo(zone);
    let apercu;
    function afficherPiece(valeur) {
      piece = valeur;
      nom.text(piece.file.name);
      if (images) {
        apercu?.remove();
        apercu = photoLocale(piece).addClass("sourcing-apercu").appendTo(zone);
      }
    }
    if (initial) afficherPiece(initial);
    function choisir(file) {
      if (!file) return;
      if (!photoFormats.test(file.name) && (images || !/\.pdf$/i.test(file.name))) {
        frappe.msgprint(images ? "Choisissez une photo." : "Choisissez un PDF ou une photo.");
        input.val(""); return;
      }
      afficherPiece({file});
      apresChoix?.(piece);
    }
    input.on("change", () => choisir(input[0].files[0]));
    cibleCollage.on("paste", event => {
      if (!zone.is(":visible")) return;
      const fichier = event.originalEvent.clipboardData?.files?.[0];
      if (fichier) { event.preventDefault(); choisir(fichier); }
    });
    return () => piece;
  }

  function ficheHorsCatalogue(article, enregistrer) {
    const dialog = new frappe.ui.Dialog({
      title:"Article hors catalogue", no_focus:true, fields:[{fieldtype:"HTML", fieldname:"fiche"}],
      secondary_action_label:"Annuler", secondary_action:() => dialog.hide(),
      primary_action_label:article.fichier ? "Enregistrer les modifications" : "Ajouter à la demande",
      primary_action:valider
    });
    dialog.$wrapper.addClass("sourcing-saisie");
    const zone = dialog.fields_dict.fiche.$wrapper;
    const form = $(`<form class="sourcing-fiche-article">
      <label>Désignation<input name="designation" class="form-control" maxlength="140" required></label>
      <label>Description technique (obligatoire)<textarea name="description_technique" class="form-control" rows="2" required></textarea></label>
      <div class="sourcing-photo"></div>
      <label>Marque (facultative)<input name="marque" class="form-control" maxlength="140"></label>
      <div class="sourcing-mesure">
        <label>Quantité<input name="quantite" class="form-control" type="number" step="any" min="0.000001" inputmode="decimal" required></label>
        <label>Unité<input name="unite" class="form-control" maxlength="140" required></label>
      </div>
      <div class="text-danger" role="alert"></div>
    </form>`).appendTo(zone);
    const champs = form[0].elements;
    champs.designation.value = article.designation;
    champs.description_technique.value = article.description_technique || "";
    champs.marque.value = article.marque || "";
    champs.quantite.value = article.quantite ?? 1;
    champs.unite.value = article.unite;
    const erreur = form.find("[role=alert]");
    const piece = champFichier(form.find(".sourcing-photo"), dialog.$wrapper, true, article.fichier,
      () => erreur.empty());
    function valider() {
      for (const nom of ["designation", "description_technique", "unite"]) {
        champs[nom].value = champs[nom].value.trim();
      }
      if (!form[0].reportValidity()) return;
      if (!piece()) {
        erreur.text("Ajoutez une photo de l’article pour continuer.");
        form.find("input[type=file]").trigger("focus");
        return;
      }
      dialog.get_primary_btn().prop("disabled", true);
      dialog.hide();
      enregistrer({article:"", designation:champs.designation.value, description_technique:champs.description_technique.value,
        marque:champs.marque.value.trim(), quantite:champs.quantite.valueAsNumber, unite:champs.unite.value, fichier:piece()});
    }
    form.on("submit", e => { e.preventDefault(); valider(); });
    dialog.$wrapper.one("hidden.bs.modal", () => dialog.$wrapper.remove());
    dialog.show();
  }

  function rechercheCatalogue(form, ajouter) {
    const id = "sourcing-" + frappe.utils.get_random(12);
    const zone = $(`<div class="sourcing-recherche">
      <label for="${id}">Rechercher un article</label>
      <input id="${id}" type="text" class="form-control" role="combobox" aria-autocomplete="list"
        aria-controls="${id}-choix" aria-expanded="false" autocomplete="off" enterkeyhint="enter" placeholder="Nom ou code du catalogue">
      <small class="text-muted">Entrée ajoute la sélection et passe à la ligne suivante.</small>
      <div id="${id}-choix" role="listbox" aria-label="Résultats du catalogue" hidden></div>
      <div class="sourcing-message" role="status" aria-live="polite"></div></div>`).appendTo(form);
    const input = zone.find("input"), liste = zone.find("[role=listbox]"), message = zone.find("[role=status]");
    let recherche, minuterie, actif = 0;
    const texte = () => input.val().trim();

    function fermer() {
      clearTimeout(minuterie);
      recherche = null;
      liste.empty().prop("hidden", true);
      input.attr("aria-expanded", "false").removeAttr("aria-activedescendant");
      message.empty();
    }
    function surligner(index) {
      const options = liste.find("[role=option]");
      if (!options.length) return;
      actif = Math.max(0, Math.min(index, options.length - 1));
      options.attr("aria-selected", "false").eq(actif).attr("aria-selected", "true");
      input.attr("aria-activedescendant", options[actif].id);
    }
    function choisir(article, miniature) {
      ajouter(article, miniature);
      input.val("");
      fermer();
      input.trigger("focus");
    }
    function chercher() {
      const terme = texte();
      if (!terme) return Promise.resolve(false);
      if (recherche?.terme === terme) return recherche.promesse;
      const requete = {terme};
      recherche = requete;
      message.text("Recherche…");
      requete.promesse = call("rechercher_catalogue", {texte:terme}).then(articles => {
        if (recherche !== requete || texte() !== terme) return false;
        liste.empty();
        const resultats = $('<div class="sourcing-resultats" role="presentation">').appendTo(liste);
        articles.forEach((a, i) => {
          const option = $('<button type="button" class="sourcing-article" role="option" tabindex="-1">')
            .attr("id", id + "-" + i).appendTo(resultats);
          const photo = $('<span class="sourcing-miniature" aria-hidden="true">').appendTo(option);
          photo.html(frappe.utils.icon("es-line-image", "sm"));
          const src = pieceURL(a.image);
          if (src) {
            const titre = a.image_source === "modele" ? "Photo du modèle " + a.image_source_item : "Photo de " + a.item_name;
            $(`<img alt="" width="44" height="44" loading="lazy" decoding="async" referrerpolicy="no-referrer" src="${src}">`)
              .attr("title", titre).on("error", function () { $(this).remove(); }).appendTo(photo);
          }
          const libelle = $("<span>").appendTo(option);
          $("<strong>").text(a.item_name).appendTo(libelle);
          $("<small>").text(a.name + " · " + a.stock_uom).appendTo(libelle);
          option.on("click", () => choisir({article:a.name, designation:a.item_name, unite:a.stock_uom}, photo));
        });
        const horsCatalogue = $('<button type="button" class="sourcing-hors-catalogue" role="option" tabindex="-1">')
          .attr("id", id + "-" + articles.length).appendTo(liste);
        $("<strong>").text("+ Ajouter un article hors catalogue").appendTo(horsCatalogue);
        $("<small>").text(terme + " · Pour cette demande uniquement").appendTo(horsCatalogue);
        horsCatalogue.on("click", () => ficheHorsCatalogue({designation:terme, unite:"Pièce"}, choisir));
        message.text(articles.length ? "" : "Aucun article trouvé dans le catalogue.");
        liste.prop("hidden", false);
        input.attr("aria-expanded", "true");
        surligner(0);
        return true;
      }).catch(() => {
        if (recherche === requete) {
          fermer();
          message.text("Recherche indisponible. Appuyez sur Entrée pour réessayer.");
        }
        return false;
      });
      return requete.promesse;
    }

    input.on("input", () => {
      fermer();
      if (texte()) minuterie = setTimeout(chercher, 160);
    });
    input.on("keydown", async e => {
      if (e.originalEvent?.isComposing) return;
      if (e.key === "Escape" && recherche) {
        e.preventDefault(); e.stopPropagation(); fermer(); return;
      }
      if (!["Enter", "ArrowDown", "ArrowUp"].includes(e.key)) return;
      e.preventDefault(); e.stopPropagation();
      if (e.repeat || !texte()) return;
      clearTimeout(minuterie);
      const terme = texte();
      if (!await chercher() || texte() !== terme) return;
      if (e.key === "Enter") liste.find("[role=option]").eq(actif).trigger("click");
      else {
        surligner(actif + (e.key === "ArrowDown" ? 1 : -1));
        liste.find("[role=option]")[actif]?.scrollIntoView({block:"nearest"});
      }
    });
    return {input, texte, fermer, message};
  }

  function afficherDescription(parent, article) {
    if (!article.description_technique?.trim()) return;
    const bloc = $("<dl class='my-1'>").appendTo(parent);
    $("<dt class='small text-muted'>").text(article.article ? "Précision pour Hedi" : "Description technique").appendTo(bloc);
    $("<dd class='mb-0 text-break'>").css("white-space", "pre-wrap").text(article.description_technique).appendTo(bloc);
  }

  function confirmerDemande(articles, identifiant, apres) {
    const dialog = new frappe.ui.Dialog({
      title:"Valider la demande d’achat", no_focus:true, fields:[{fieldtype:"HTML",fieldname:"lignes"}],
      secondary_action_label:"Retour à la liste", secondary_action:() => dialog.hide(),
      primary_action_label:"Envoyer au magasinier", primary_action:envoyer
    });
    dialog.$wrapper.addClass("sourcing-saisie");
    const zone = dialog.fields_dict.lignes.$wrapper;
    const lignes = articles.map(a => {
      const ligne = $('<fieldset class="sourcing-confirmation">').appendTo(zone);
      $("<legend>").text(a.designation).appendTo(ligne);
      if (!a.article) afficherDescription(ligne, a);
      $("<small class='text-muted'>").text([a.article || "Hors catalogue", a.quantite + " " + a.unite].join(" · ")).appendTo(ligne);
      if (a.article) {
        const note = $("<details class='sourcing-note'><summary>Précision pour Hedi</summary></details>").appendTo(ligne);
        $("<textarea class='form-control' rows='2' aria-label='Précision pour Hedi'>").val(a.description_technique)
          .on("input", function () { a.description_technique = this.value; }).appendTo(note);
        note.prop("open", Boolean(a.description_technique));
      } else {
        if (a.marque) $("<div>").text("Marque · " + a.marque).appendTo(ligne);
        photoLocale(a.fichier).addClass("sourcing-apercu").appendTo(ligne);
      }
      return ligne;
    });
    async function envoyer() {
      await pendantEnvoi(dialog, async () => {
        dialog.get_secondary_btn().prop("disabled", true);
        lignes.forEach(l => l.prop("disabled", true));
        dialog.$wrapper.on("hide.bs.modal.envoi", e => e.preventDefault());
        try {
          const payload = [];
          for (const {fichier, ...article} of articles) payload.push({...article, photo:fichier ? await televerser(fichier) : null});
          const nom = await call("envoyer", {articles:payload, identifiant});
          dialog.$wrapper.off(".envoi");
          dialog.hide();
          apres(nom);
        } finally {
          dialog.$wrapper.off(".envoi");
          dialog.get_secondary_btn().prop("disabled", false);
          lignes.forEach(l => l.prop("disabled", false));
        }
      });
    }
    dialog.show();
  }

  function caisse() {
    let identifiant = frappe.utils.get_random(32);
    const articles = [];
    const dialog = new frappe.ui.Dialog({
      title:"Demandes d’achat", no_focus:true, fields:[{fieldtype:"HTML", fieldname:"contenu"}],
      primary_action_label:"Valider", primary_action:valider, on_page_show:() => recherche.input.trigger("focus")
    });
    dialog.$wrapper.addClass("sourcing-saisie");
    const zone = dialog.fields_dict.contenu.$wrapper;
    const nav = $('<div class="sourcing-nav" role="group" aria-label="Demandes d’achat">').appendTo(zone);
    const saisie = bouton("Nouvelle demande", () => changerVue(false)).appendTo(nav);
    const suivi = bouton("Mes demandes", () => changerVue(true)).appendTo(nav);
    const form = $('<div class="sourcing-form">').appendTo(zone);
    const liste = $("<div class='sourcing-liste'>").appendTo(form);
    const recherche = rechercheCatalogue(form, ajouter);
    const historique = $("<div hidden>").appendTo(zone);

    function ajouter(article, miniature) {
      const a = {quantite:1, description_technique:"", fichier:null, ...article};
      articles.push(a);
      const row = $('<div class="sourcing-ligne">').appendTo(liste);
      const libelle = $("<div class='sourcing-libelle'>").appendTo(row);
      if (miniature) miniature.appendTo(libelle);
      const texte = $("<div>").appendTo(libelle);
      const nom = $("<strong>").appendTo(texte);
      const info = $("<small class='text-muted'>").appendTo(texte);
      const quantite = $("<label>Quantité<input type='number' class='form-control' min='0' step='any' inputmode='decimal'></label>").appendTo(row).find("input");
      const photo = a.article ? null : $("<span class='sourcing-miniature' aria-hidden='true'>").prependTo(libelle);
      function afficherArticle() {
        nom.text(a.designation);
        info.text([a.article || "Hors catalogue", a.marque].filter(Boolean).join(" · "));
        quantite.val(a.quantite);
        if (photo) photo.empty().append(photoLocale(a.fichier));
      }
      afficherArticle();
      if (!a.article) {
        bouton("Modifier la fiche", () => ficheHorsCatalogue(a, valeurs => {
          Object.assign(a, valeurs);
          afficherArticle();
          retirer.attr("aria-label", "Retirer " + a.designation);
        })).appendTo(texte);
      }
      quantite.on("input", () => { a.quantite = quantite[0].valueAsNumber; });
      quantite.on("keydown", e => {
        if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); recherche.input.trigger("focus"); }
      });
      const retirer = bouton("Retirer", () => {
        articles.splice(articles.indexOf(a), 1);
        row.remove();
        recherche.input.trigger("focus");
      }).attr("aria-label", "Retirer " + a.designation).appendTo(row);
    }
    function changerVue(voirHistorique) {
      recherche.fermer();
      saisie.attr("aria-pressed", String(!voirHistorique));
      suivi.attr("aria-pressed", String(voirHistorique));
      form.prop("hidden", voirHistorique);
      historique.prop("hidden", !voirHistorique);
      dialog.footer.toggle(!voirHistorique);
      if (voirHistorique) afficher(historique, false);
      else {
        recherche.input.trigger("focus");
        if (recherche.texte()) recherche.input.trigger("input");
      }
    }
    function valider() {
      if (form.prop("hidden")) return;
      if (!articles.length || recherche.texte()) {
        recherche.input.trigger("focus");
        recherche.message.text(recherche.texte() ? "Choisissez un résultat pour ajouter la ligne, ou effacez votre recherche." : "Ajoutez un article à la demande.");
        return;
      }
      const invalide = articles.findIndex(a => !Number.isFinite(a.quantite) || a.quantite <= 0);
      if (invalide !== -1) {
        liste.find("input").eq(invalide).trigger("focus");
        recherche.message.text("La quantité doit être supérieure à zéro.");
        return;
      }
      confirmerDemande(articles, identifiant, nom => {
        articles.length = 0;
        liste.empty();
        identifiant = frappe.utils.get_random(32);
        frappe.show_alert({message:"Demande " + esc(nom) + " envoyée au magasinier.", indicator:"green"});
        changerVue(true);
      });
    }
    changerVue(false);
    dialog.show();
  }


  const autre = "Autre fournisseur";

  function champsFournisseur(fournisseur) {
    return [
      {fieldname:"origine", fieldtype:"Select", label:"Fournisseur", options:["Fournisseur du système", autre]},
      {fieldname:"fournisseur", fieldtype:"Link", options:"Supplier", label:"Choisir le fournisseur", default:fournisseur, depends_on:d => d.origine !== autre,
        get_query:() => ({filters:{disabled:0}})},
      {fieldname:"autre", fieldtype:"Data", label:"Nom du fournisseur", depends_on:d => d.origine === autre}
    ];
  }

  function lireFournisseur(v) {
    const fournisseur = v.origine === autre ? "" : (v.fournisseur || "");
    const autre_fournisseur = v.origine === autre ? (v.autre || "").trim() : "";
    if (!(fournisseur || autre_fournisseur)) frappe.throw("Indiquez le fournisseur.");
    return {fournisseur, autre_fournisseur};
  }

  function joindreDevis(demande, apres, ligne, fournisseur) {
    const dialog = new frappe.ui.Dialog({title:"Joindre un devis", fields:[
      ...champsFournisseur(fournisseur),
      {fieldname:"lignes", fieldtype:"MultiCheck", label:"Articles couverts par ce devis", columns:1, sort_options:false,
        options:demande.articles.map((a,i) => ({label:esc((i+1) + ". " + a.designation + " · " + a.quantite + " " + a.unite),
          value:a.id, checked:a.id === ligne || demande.articles.length === 1}))},
      {fieldname:"piece", fieldtype:"HTML"}
    ], primary_action_label:"Enregistrer le devis", async primary_action(v) {
      const source = lireFournisseur(v);
      if (!v.lignes?.length || !fichier()) return frappe.msgprint("Sélectionnez les articles couverts et joignez le devis.");
      await pendantEnvoi(dialog, async () => {
        await call("deposer_devis", {demande:demande.name, ...source, lignes:v.lignes, piece:await televerser(fichier())});
        dialog.hide(); await apres();
      });
    }});
    const fichier = champFichier(dialog.fields_dict.piece.$wrapper, dialog.$wrapper, false);
    dialog.show();
  }

  function noterRetour(demande, article, apres) {
    const identifiant = frappe.utils.get_random(24);
    const dialog = new frappe.ui.Dialog({title:"Noter un retour fournisseur", fields:[
      {fieldname:"article", fieldtype:"Data", label:"Article demandé", default:article.designation, read_only:1},
      ...champsFournisseur(),
      {fieldname:"texte", fieldtype:"HTML"}
    ], primary_action_label:"Enregistrer le retour", async primary_action(v) {
      const source = lireFournisseur(v);
      if (!texte.val().trim()) {
        texte.trigger("focus");
        return frappe.msgprint("Indiquez la réponse du fournisseur.");
      }
      await pendantEnvoi(dialog, async () => {
        await call("noter_retour", {demande:demande.name, ligne:article.id, texte:texte.val().trim(), identifiant, ...source});
        dialog.hide(); await apres();
      });
    }});
    const label = $("<label class='d-block'>").text("Réponse du fournisseur").appendTo(dialog.fields_dict.texte.$wrapper);
    const texte = $("<textarea class='form-control' rows='3' required>").attr("placeholder","Indisponibilité, délai annoncé, référence proposée…").appendTo(label);
    dialog.show();
  }

  function afficherArticle(parent, a, couvert) {
    const row = $('<div class="d-flex align-items-start">').appendTo(parent);
    if (a.photo) $('<span class="mr-2">').html(vignette(a.photo)).appendTo(row);
    const infos = $("<div>").appendTo(row);
    $("<strong>").text(a.designation + " · " + a.quantite + " " + a.unite).appendTo(infos);
    afficherDescription(infos, a);
    $("<div class='small text-muted'>").text([a.article || "Hors catalogue", a.marque, couvert ? "Devis reçu" : "À sourcer"].filter(Boolean).join(" · ")).appendTo(infos);
  }

  function afficherRetours(parent, d, article) {
    for (const r of d.retours.filter(r => r.ligne === article.id)) {
      const note = $("<div class='mt-2'>").appendTo(parent);
      $("<strong class='small'>").text("Retour de " + r.fournisseur + " · " + date(r.date)).appendTo(note);
      $("<div class='text-break'>").css("white-space","pre-wrap").text(r.texte).appendTo(note);
    }
  }

  async function ouvrir(nom, apres) {
    const dialog = new frappe.ui.Dialog({title:nom, size:"large",fields:[{fieldtype:"HTML", fieldname:"contenu"}]});
    const zone = dialog.fields_dict.contenu.$wrapper;
    async function charger() {
      const d = await call("detail",{demande:nom});
      zone.empty();
      $("<p>").text(d.demandeur + " · " + d.statut).appendTo(zone);
      const titres = new Map(d.articles.map(a => [a.id, a.designation]));
      const couverts = new Set(d.devis.flatMap(q => q.lignes));
      d.articles.forEach(a => {
        const row = $('<div class="border-bottom py-2">').appendTo(zone);
        afficherArticle(row, a, couverts.has(a.id));
        afficherRetours(row, d, a);
      });
      $("<h5 class='mt-3'>").text("Devis reçus (" + d.devis.length + ")").appendTo(zone);
      for (const q of d.devis) {
        const bloc = $('<div class="border-bottom py-2">').appendTo(zone);
        $("<a target='_blank' rel='noopener'>").attr("href",q.piece).text(q.fournisseur + " · Ouvrir le devis").appendTo(bloc);
        $("<div class='small'>").text(date(q.date) + " · " + q.lignes.map(id => titres.get(id)).join(", ")).appendTo(bloc);
      }
      if (d.peut_deposer) dialog.set_primary_action("Joindre un devis", () => joindreDevis(d, async () => { await charger(); await apres(); }));
    }
    await charger(); dialog.show();
  }

  function demandeDepliable(zone, demande) {
    const bloc = $('<details class="sourcing-demande">').appendTo(zone);
    const titre = $("<summary>").appendTo(bloc);
    $("<strong>").text(demande.articles.join(", ")).appendTo(titre);
    const etat = $("<small>").appendTo(titre);
    const contenu = $("<div class='sourcing-detail'>").appendTo(bloc);
    let version = 0;
    function statut(valeur) {
      etat.text([demande.name, date(demande.creation), demande.demandeur, valeur].join(" · "));
    }
    statut(demande.statut);
    async function charger() {
      const requete = ++version;
      contenu.text("Chargement des articles…");
      try {
        const d = await call("detail", {demande:demande.name, pilotage:1});
        if (requete !== version) return;
        contenu.empty();
        statut(d.statut);
        if (!d.peut_deposer) {
          $("<p class='small text-muted mb-2'>").text("Hedi ajoute les devis depuis son compte avec le bouton « Joindre un devis » sur chaque article. Les devis reçus sont consultables ici.").appendTo(contenu);
        }
        d.articles.forEach(a => {
          const article = $("<section class='sourcing-article-demande'>").appendTo(contenu);
          const devis = d.devis.filter(q => q.lignes.includes(a.id));
          const entete = $("<div class='sourcing-entete-article'>").appendTo(article);
          afficherArticle(entete, a, devis.length > 0);
          if (d.peut_deposer) {
            bouton("Joindre un devis", () => joindreDevis(d, charger, a.id))
              .removeClass("btn-default").addClass("btn-primary").appendTo(entete);
          }
          const sources = $("<div class='sourcing-sources'>").appendTo(article);
          $("<strong class='small'>").text("Fournisseurs locaux possibles").appendTo(sources);
          if (a.suggestions.length) {
            const liste = $("<ul>").appendTo(sources);
            for (const s of a.suggestions) {
              const li = $("<li>").appendTo(liste);
              $("<a>").attr("href", frappe.utils.get_form_link("Supplier", s.id)).text(s.nom).appendTo(li);
              $("<span class='small text-muted'>").text(s.motif + (s.date ? " · " + date(s.date) : "")).appendTo(li);
              if (d.peut_deposer) bouton("Joindre son devis", () => joindreDevis(d, charger, a.id, s.id)).appendTo(li);
            }
          } else {
            $("<div class='small text-muted'>").text("Aucun fournisseur identifié dans les fiches et les achats locaux.").appendTo(sources);
          }
          for (const q of devis) {
            const offre = $("<div class='mt-2'>").appendTo(article);
            $("<a target='_blank' rel='noopener'>").attr("href", q.piece).text("Ouvrir le devis · " + q.fournisseur).appendTo(offre);
            $("<small class='text-muted ml-2'>").text(date(q.date)).appendTo(offre);
          }
          afficherRetours(article, d, a);
          if (d.peut_deposer) {
            const actions = $("<div class='sourcing-actions'>").appendTo(article);
            bouton("Noter un retour fournisseur", () => noterRetour(d, a, charger)).appendTo(actions);
          }
        });
      } catch {
        if (requete !== version) return;
        contenu.text("Impossible de charger les articles. ");
        bouton("Réessayer", charger).appendTo(contenu);
      }
    }
    bloc.on("toggle", () => { if (bloc.prop("open")) charger(); });
  }

  async function afficher(zone, pilotage) {
    const jeton = {};
    zone.data("sourcing-load", jeton).text("Chargement des demandes…");
    const recharger = () => afficher(zone, pilotage);
    try {
      const demandes = await call("lister", {pilotage:pilotage ? 1 : 0});
      if (zone.data("sourcing-load") !== jeton) return;
      zone.empty();
      if (pilotage) $("<h3>").text("Demandes de sourcing").appendTo(zone);
      if (!demandes.length) $("<p class='text-muted'>").text(pilotage ? "Aucune demande de sourcing reçue." : "Vous n’avez pas encore envoyé de demande.").appendTo(zone);
      for (const d of demandes) {
        if (pilotage) {
          demandeDepliable(zone, d);
          continue;
        }
        const row = $('<div class="d-flex flex-wrap align-items-center border-bottom py-2">').appendTo(zone);
        const infos = $("<div class='flex-grow-1 mr-2'>").appendTo(row);
        $("<strong>").text(d.articles.join(", ")).appendTo(infos);
        $("<div class='small text-muted'>").text([d.name, date(d.creation), d.statut].join(" · ")).appendTo(infos);
        bouton("Ouvrir", () => ouvrir(d.name, recharger)).appendTo(row);
      }
    } catch {
      if (zone.data("sourcing-load") !== jeton) return;
      zone.text("Les demandes n’ont pas pu être chargées. ");
      bouton("Réessayer", recharger).appendTo(zone);
    }
  }

  Object.assign(customization_app.sourcing, {afficher, caisse});
})();
