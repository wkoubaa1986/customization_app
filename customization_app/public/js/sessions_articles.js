/* Écran authentifié : aucune donnée de revue injectée comme HTML. */
frappe.ready(() => {
  const $ = (id) => document.getElementById(id);
  const method = "customization_app.sessions_articles.service.";
  const states = {Preparation: "Préparation", Approuvee: "Approuvée", Publiee: "Publiée", Abandonnee: "Abandonnée", Publication: "Publication en cours"};
  let selected = new URLSearchParams(location.search).get("session"), timer, busy = false;
  const show = (message) => { $("as-message").textContent = message || ""; };
  const text = (value) => value == null ? "—" : typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
  async function call(name, args = {}) {
    const result = await frappe.call({method: method + name, args});
    if (result.exc) throw new Error("Opération refusée. Consulter le message ERPNext.");
    return result.message;
  }
  function button(label, action, primary = false) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn " + (primary ? "btn-primary" : "btn-default"); b.textContent = label;
    b.onclick = async () => {
      if (busy) return;
      busy = true; b.disabled = true; show("Traitement en cours…");
      try { await action(); show(""); await refresh(); }
      catch (e) { show(e.message || "L'opération a échoué."); }
      finally { busy = false; b.disabled = false; }
    };
    $("as-actions").append(b);
    return b;
  }
  function row(values, status) {
    const tr = document.createElement("tr");
    const cell = tr.insertCell();
    if (typeof status === "string") cell.textContent = status;
    else cell.append(status);
    values.forEach(value => {
      const td = document.createElement("td"); td.textContent = text(value);
      td.style.whiteSpace = "pre-wrap"; td.style.maxWidth = "350px"; td.style.overflowWrap = "anywhere"; tr.append(td);
    });
    $("as-diff").querySelector("tbody").append(tr);
  }
  function renderUnit(unit, inverse) {
    $("as-unit").hidden = !unit;
    if (!unit) return;
    function decimal(value, minimum = 0) {
      if (value == null) return "—";
      const [whole, fraction = ""] = String(value).split(".");
      const digits = fraction.padEnd(minimum, "0");
      return digits ? whole + "," + digits : whole;
    }
    const intent = unit.facteur === "1"
      ? `${unit.ancienne_unite} → ${unit.nouvelle_unite} à quantités, prix et coûts constants`
      : `1 ${unit.nouvelle_unite} = ${decimal(unit.facteur)} ${unit.ancienne_unite}`;
    const historicalLines = Object.entries(unit.historique_equivalent || {}).map(([uom, count]) => {
      const lines = count === 1 ? "1 ligne historique" : `${count} lignes historiques`;
      if (inverse) return `${lines} ${count === 1 ? "retrouvera son unité" : "retrouveront leur unité"} d’origine (${uom}).`;
      return `${lines} en ${uom} (équivalente 1:1) ${count === 1 ? "sera aussi convertie" : "seront aussi converties"}.`;
    });
    $("as-unit-intent").textContent = [`${unit.article} · ${intent}.`, ...historicalLines, "Ce changement se valide en entier."].join(" ");
    $("as-unit-reason").textContent = unit.motif;
    const data = $("as-unit-data"), alerts = $("as-unit-alerts");
    data.replaceChildren(); alerts.replaceChildren();
    function table(caption, headings, rows) {
      if (!rows.length) return;
      const t = document.createElement("table");
      t.className = "table table-bordered";
      t.createCaption().textContent = caption;
      const header = t.createTHead().insertRow();
      for (const heading of headings) {
        const th = document.createElement("th");
        th.scope = "col"; th.textContent = heading; header.append(th);
      }
      const body = t.createTBody();
      for (const values of rows) {
        const tr = body.insertRow();
        for (const value of values) tr.insertCell().textContent = text(value);
      }
      data.append(t);
    }
    const before = unit.ancienne_unite, after = unit.nouvelle_unite;
    table("Stock par entrepôt", ["Entrepôt", "Quantité en " + before, "Quantité en " + after,
      "Coût par " + before, "Coût par " + after, "Valeur conservée"],
      unit.stock.map(r => [r.entrepot, decimal(r.avant), decimal(r.apres), decimal(r.taux_avant, 2), decimal(r.taux_apres, 2), decimal(r.valeur, 3)]));
    table("Tarifs", ["Liste", "Devise", "Prix par " + before, "Prix par " + after],
      unit.prix.map(r => [r.liste, r.devise, decimal(r.avant, 2), decimal(r.apres, 2)]));
    table("Documents concernés", ["Type", "Lignes modifiées"], Object.entries(unit.lignes));
    for (const message of [...unit.refus, ...unit.alertes]) {
      const li = document.createElement("li"); li.textContent = message; alerts.append(li);
    }
  }
  function render(session) {
    $("as-detail").hidden = false;
    $("as-title").textContent = session.titre;
    $("as-status").textContent = `${states[session.etat] || session.etat} · Révision ${session.revision || 0}`;
    $("as-source").textContent = session.annulation_de ? `Annulation de ${session.annulation_de} · ${session.source}` : `Source : ${session.source} · Copie du ${session.copie_du || "en préparation"} UTC`;
    $("as-error").textContent = session.message || "";
    $("as-approval").textContent = session.valide_par ? `Lot validé par ${session.valide_par}.` : "La publication exige la validation de ce lot par un responsable connecté.";
    $("as-actions").replaceChildren();
    if (session.peut_purger) button("Purger maintenant", async () => {
      if (confirm("Supprimer la base et les fichiers de cette copie ? La session et son reçu seront conservés.")) {
        await frappe.call({method: "customization_app.sessions_articles.purge.maintenant", args: {session: session.session}});
      }
    });
    if (session.url_dev) {
      const a = document.createElement("a"); a.textContent = "Ouvrir la copie ERPNext"; a.href = session.url_dev;
      a.target = "_blank"; a.rel = "noopener"; a.className = "btn btn-default"; $("as-actions").append(a);
    }
    const unit = session.revue?.plan?.unite;
    renderUnit(unit, session.annulation_de);
    const hasCatalogue = !unit || Boolean(session.changements?.length || session.revue?.excluded?.length || session.revue?.obstacles?.length);
    $("as-catalogue").hidden = !hasCatalogue;
    const editable = hasCatalogue && session.etat === "En revue" && (!session.annulation_de || session.peut_valider);
    let save, approve;
    const boxes = [];
    if (session.etat === "Ouverte") button("Préparer la revue", () => call("preparer_revue_articles", {session: session.session}), true);
    if (editable) {
      save = button("Enregistrer la sélection", () => call("selectionner", {
        session: session.session, empreinte: session.review_hash,
        garder: JSON.stringify(boxes.filter(b => b.checked).map(b => b.value))
      }));
      save.disabled = true;
    }
    if (session.etat === "En revue" && session.peut_valider) approve = button("Valider ce lot", async () => {
      if (!confirm("Valider exactement les changements gardés ?")) return;
      await call("approuver", {session: session.session, empreinte: session.review_hash});
    }, true);
    if (session.etat === "Publiee" && session.peut_valider && !session.annulation_de) {
      button("Préparer l’annulation", async () => {
        const inverse = await call("preparer_annulation_publication", {session: session.session});
        selected = inverse.session;
        history.replaceState(null, "", "?session=" + encodeURIComponent(selected));
      });
    }
    if (["Approuvee", "Publication"].includes(session.etat)) button(session.etat === "Publication" ? "Vérifier / reprendre la publication" : "Publier les changements validés", async () => {
      if (!confirm(`Appliquer le lot validé sur ${session.source} ? Les conflits bloqueront la publication.`)) return;
      await call("publier_session_articles", {session: session.session, empreinte: session.review_hash});
    }, true);
    if (!session.annulation_de && ["En revue", "Approuvee"].includes(session.etat)) button("Reprendre les modifications", () => call("reprendre_session_articles", {session: session.session}));
    if (!["Publication", "Publiee", "Abandonnee"].includes(session.etat)) button("Abandonner", async () => {
      if (confirm("Fermer cette session sans publier ?")) await call("abandonner_session_articles", {session: session.session});
    });
    if (session.peut_partager && ["Ouverte", "En revue", "Approuvee"].includes(session.etat)) button("Partager la session", async () => {
      const utilisateur = prompt("Adresse du compte ERPNext à ajouter à la session :");
      if (utilisateur) await call("partager", {session: session.session, utilisateur});
    });
    $("as-diff").querySelector("tbody").replaceChildren();
    const labels = {rename: "Renommage du code", create: "Création", delete: "Suppression", order: "Ordre"};
    function change(line, kept) {
      const doc = `${line.doctype} · ${line.name}`;
      const label = [labels[line.kind], line.field, line.row].filter(Boolean).join(" · ");
      let status = kept ? "Gardé" : "Écarté";
      if (editable) {
        const box = document.createElement("input");
        box.type = "checkbox"; box.checked = box.defaultChecked = kept; box.value = line.id;
        box.setAttribute("aria-label", `Garder ${doc} · ${label}`);
        box.onchange = () => {
          const dirty = boxes.some(b => b.checked !== b.defaultChecked);
          save.disabled = !dirty;
          if (approve) approve.disabled = dirty;
        };
        boxes.push(box); status = box;
      }
      row([doc, label, line.before, line.after], status);
    }
    (session.changements || []).forEach(line => change(line, true));
    (session.revue?.excluded || []).forEach(line => change(line, false));
    for (const obstacle of session.revue?.obstacles || []) {
      row([obstacle.doctype + " · " + obstacle.name, "Suppression bloquée", obstacle.motif, "Conservé"], "Écarté");
    }
    $("as-files").hidden = !hasCatalogue;
    $("as-files").textContent = session.revue ? `${session.revue.files?.length || 0} fichier(s) vérifiés dans le lot.` : "Préparez la revue pour afficher les différences.";
    if (session.revue?.files?.length) {
      const fichiers = document.createElement("ul");
      for (const {url, size} of session.revue.files) {
        const ligne = document.createElement("li");
        ligne.textContent = `${url} · ${size.toLocaleString("fr-FR")} octets`;
        fichiers.append(ligne);
      }
      $("as-files").append(fichiers);
    }
    clearTimeout(timer);
    if (["Preparation", "Publication"].includes(session.etat)) timer = setTimeout(refresh, 6000);
  }
  async function refresh() {
    if (!selected) return;
    const id = selected;
    try {
      const result = await call("voir_session_articles", {session: id});
      if (selected === id) render(result);
    }
    catch (e) { show(e.message || "Lecture impossible."); }
  }
  $("as-create").onsubmit = async (event) => {
    event.preventDefault(); if (busy) return;
    busy = true; show("Ouverture de la session…");
    const form = event.currentTarget;
    // Conserver la même clé tant que la réponse n'est pas reçue, même après une erreur réseau.
    const demande = form.dataset.request || (form.dataset.request = crypto.randomUUID());
    try {
      const session = await call("ouvrir_session_articles", {titre: new FormData(form).get("titre"), demande});
      delete form.dataset.request; selected = session.session;
      history.replaceState(null, "", "?session=" + encodeURIComponent(selected)); show(""); await refresh();
    } catch (e) { show(e.message || "Création impossible."); }
    finally { busy = false; }
  };
  const orphans = $("as-orphans");
  if (orphans) orphans.ontoggle = async () => {
    if (!orphans.open) return;
    const list = orphans.querySelector("ul");
    try {
      const result = await frappe.call({method: "customization_app.sessions_articles.purge.orphelines"});
      list.replaceChildren();
      for (const copy of result.message) {
        const li = document.createElement("li");
        const base = copy.octets_base_estimes == null ? "taille de base indisponible" :
          `base estimée à ${copy.octets_base_estimes.toLocaleString("fr-FR")} octets`;
        li.textContent = `${copy.site} · ${copy.date} UTC · fichiers ${copy.octets_fichiers.toLocaleString("fr-FR")} octets · ${base}`;
        list.append(li);
      }
      if (!result.message.length) list.textContent = "Aucune copie sans session connue.";
    } catch { list.textContent = "Lecture de l’inventaire impossible."; }
  };
  call("mes_sessions_articles").then(sessions => {
    const select = document.createElement("select"); select.className = "form-control";
    const empty = document.createElement("option"); empty.textContent = "Choisir une session existante"; empty.value = ""; select.append(empty);
    sessions.forEach(session => {
      const option = document.createElement("option"); option.value = session.session;
      option.textContent = `${session.titre} — ${states[session.etat] || session.etat}`; option.selected = session.session === selected; select.append(option);
    });
    select.onchange = () => { selected = select.value; if (selected) { history.replaceState(null, "", "?session=" + encodeURIComponent(selected)); refresh(); } };
    $("as-list").append(select);
  }).catch(() => show("Impossible de charger les sessions."));
  refresh();
});
