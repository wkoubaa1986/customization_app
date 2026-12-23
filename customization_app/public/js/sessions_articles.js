/* Écran authentifié : aucune donnée de revue injectée comme HTML. */
frappe.ready(() => {
  const $ = (id) => document.getElementById(id);
  const method = "customization_app.sessions_articles.service.";
  const states = {Preparation: "Préparation", Approuvee: "Approuvée", Publiee: "Publiée", Abandonnee: "Abandonnée", Publication: "Publication en cours"};
  let selected = new URLSearchParams(location.search).get("session"), timer, busy = false;
  let generation = 0, rendered;
  const select = document.createElement("select");
  select.className = "form-control";
  select.setAttribute("aria-label", "Session à consulter");
  $("as-list").append(select);
  const show = (message) => { $("as-message").textContent = message || ""; };
  const text = (value) => value == null ? "—" : typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
  async function call(name, args = {}) {
    const result = await frappe.call({method: method + name, args});
    if (result.exc) throw new Error("Opération refusée. Consulter le message ERPNext.");
    return result.message;
  }
  async function run(action) {
    if (busy) return;
    busy = true;
    ++generation;
    clearTimeout(timer);
    select.disabled = true;
    $("as-actions").hidden = true;
    show("Traitement en cours…");
    let error = "";
    try { await action(); }
    catch (e) { error = e?.message || "L’opération a échoué."; }
    finally {
      busy = false;
      await refresh(error);
    }
  }
  function button(label, action, primary = false) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn " + (primary ? "btn-primary" : "btn-default"); b.textContent = label;
    b.onclick = () => run(action);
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
  function renderUnit(unit, inverse, expanded) {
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
    const block = document.createElement("details"), summary = document.createElement("summary");
    block.open = expanded;
    block.style.marginBottom = "1rem";
    const warnings = [...unit.refus, ...unit.alertes];
    summary.textContent = [unit.article, intent, ...historicalLines,
      warnings.length ? warnings.length + " point(s) à vérifier" : ""].filter(Boolean).join(" · ");
    const reason = document.createElement("p"), data = document.createElement("div"), alerts = document.createElement("ul");
    reason.textContent = unit.motif;
    data.style.overflow = "auto";
    block.append(summary, reason, alerts, data);
    $("as-unit-data").append(block);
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
    for (const message of warnings) {
      const li = document.createElement("li"); li.textContent = message; alerts.append(li);
    }
  }
  function render(session) {
    $("as-detail").hidden = false;
    $("as-title").textContent = session.titre;
    const account = session.compte_partage ? " · Compte partagé" : "";
    $("as-status").textContent = `${states[session.etat] || session.etat} · Révision ${session.revision || 0}${account}`;
    $("as-source").textContent = session.annulation_de ? `Annulation de ${session.annulation_de} · ${session.source}` : `Source : ${session.source} · Copie du ${session.copie_du || "en préparation"} UTC`;
    $("as-error").textContent = session.message || "";
    $("as-approval").textContent = session.valide_par ? `Lot validé par ${session.valide_par}.` : "";
    if (session.etat === "En revue") {
      $("as-approval").textContent = session.peut_valider
        ? "Vous pouvez valider ce lot avec votre compte ERPNext, quel que soit l’auteur de la session."
        : "Un validateur doit ouvrir cette revue avec son propre compte ERPNext.";
    }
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
    const plan = session.revue?.plan;
    const units = plan?.unites || (plan?.unite ? [plan.unite] : []);
    $("as-unit").hidden = !units.length;
    $("as-unit-data").replaceChildren();
    units.forEach(unit => renderUnit(unit, session.annulation_de, units.length <= 2));
    const hasCatalogue = !units.length || Boolean(session.changements?.length || session.revue?.excluded?.length || session.revue?.obstacles?.length);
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
        choose(inverse.session);
      });
    }
    if (["Approuvee", "Publication"].includes(session.etat)) button(session.etat === "Publication" ? "Vérifier / reprendre la publication" : "Publier les changements validés", async () => {
      const current = await call("voir_session_articles", {session: session.session});
      if (current.etat !== session.etat || current.review_hash !== session.review_hash) {
        throw new Error("La session a changé. Relisez son état avant de continuer.");
      }
      if (!confirm(`Appliquer le lot validé sur ${session.source} ? Les conflits bloqueront la publication.`)) return;
      await call("publier_session_articles", {session: session.session, empreinte: session.review_hash});
    }, true);
    if (session.peut_reprendre) button("Reprendre les modifications", () => call("reprendre_session_articles", {session: session.session}));
    if (session.peut_abandonner) button("Abandonner", async () => {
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
  }
  function choose(id) {
    selected = id;
    history.replaceState(null, "", id ? "?session=" + encodeURIComponent(id) : location.pathname);
    rendered = null;
    $("as-detail").hidden = true;
  }
  function renderList(sessions, current) {
    select.replaceChildren(new Option("Choisir une session existante", ""));
    // Une ancienne session ouverte par lien peut être absente des cent plus récentes.
    if (current && !sessions.some(s => s.session === current.session)) sessions.unshift(current);
    for (const row of sessions) {
      const session = row.session === current?.session ? current : row;
      const account = session.compte_partage ? "Compte partagé · " : "";
      select.append(new Option(`${account}${session.titre} — ${states[session.etat] || session.etat}`, session.session));
    }
    select.value = selected || "";
  }
  async function refresh(error = "") {
    if (busy) return;
    clearTimeout(timer);
    const request = ++generation;
    const id = selected;
    $("as-actions").inert = true;
    let delay = 15000;
    try {
      const [list, detail] = await Promise.allSettled([
        call("mes_sessions_articles"), id ? call("voir_session_articles", {session: id}) : null
      ]);
      if (generation !== request) return;
      if (list.status === "fulfilled") renderList(list.value, detail.value);
      else {
        select.replaceChildren();
        error = [error, "Impossible de charger les sessions."].filter(Boolean).join(" ");
      }
      if (detail.status === "rejected") throw detail.reason;
      const session = detail.value;
      if (id && session?.session !== id) throw new Error("État de la session indisponible.");
      if (session) {
        // Préserver les cases non enregistrées et les blocs dépliés sur une revue inchangée.
        const signature = JSON.stringify(session);
        if (signature !== rendered) {
          render(session);
          rendered = signature;
        }
        $("as-actions").hidden = false;
        if (["Preparation", "Publication"].includes(session.etat)) delay = 6000;
        if (["Publiee", "Abandonnee"].includes(session.etat) && list.status === "fulfilled") delay = 0;
      }
      show(error);
    } catch (e) {
      $("as-detail").hidden = true;
      $("as-actions").replaceChildren();
      rendered = null;
      show([error, e?.message || "État de la session indisponible."].filter(Boolean).join(" "));
    } finally {
      if (generation === request) {
        $("as-actions").inert = false;
        select.disabled = false;
        if (delay && !document.hidden) timer = setTimeout(refresh, delay);
      }
    }
  }
  function onReturn() {
    if (busy) return;
    clearTimeout(timer);
    ++generation;
    $("as-actions").hidden = true;
    if (!document.hidden) refresh();
  }
  document.addEventListener("visibilitychange", onReturn);
  window.addEventListener("focus", onReturn);
  select.onchange = () => { choose(select.value); refresh(); };
  $("as-create").onsubmit = (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    run(async () => {
      // Conserver la même clé tant que la réponse n'est pas reçue, même après une erreur réseau.
      const demande = form.dataset.request || (form.dataset.request = crypto.randomUUID());
      const session = await call("ouvrir_session_articles", {titre: new FormData(form).get("titre"), demande});
      delete form.dataset.request;
      choose(session.session);
    });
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
  refresh();
});
