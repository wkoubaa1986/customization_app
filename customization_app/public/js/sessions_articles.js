/* Écran authentifié : aucune donnée de revue injectée comme HTML. */
frappe.ready(() => {
  const $ = (id) => document.getElementById(id);
  const method = "customization_app.sessions_articles.service.";
  const states = {Preparation: "Préparation", Approuvee: "Approuvée", Publiee: "Publiée", Abandonnee: "Abandonnée", Publication: "Publication en cours"};
  let selected = new URLSearchParams(location.search).get("session"), current, timer, busy = false;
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
  }
  function row(values) {
    const tr = document.createElement("tr");
    values.forEach(value => {
      const td = document.createElement("td"); td.textContent = text(value);
      td.style.whiteSpace = "pre-wrap"; td.style.maxWidth = "350px"; td.style.overflowWrap = "anywhere"; tr.append(td);
    });
    $("as-diff").querySelector("tbody").append(tr);
  }
  function render(session) {
    current = session;
    $("as-detail").hidden = false;
    $("as-title").textContent = session.titre;
    $("as-status").textContent = `${states[session.etat] || session.etat} · Révision ${session.revision || 0}`;
    $("as-source").textContent = `Source : ${session.source} · Copie du ${session.copie_du || "en préparation"} UTC`;
    $("as-error").textContent = session.message || "";
    $("as-approval").textContent = session.valide_par ? `Lot validé par ${session.valide_par}.` : "La publication exige la validation de ce lot par un responsable connecté.";
    $("as-actions").replaceChildren();
    if (session.url_dev) {
      const a = document.createElement("a"); a.textContent = "Ouvrir la copie ERPNext"; a.href = session.url_dev;
      a.target = "_blank"; a.rel = "noopener"; a.className = "btn btn-default"; $("as-actions").append(a);
    }
    if (["Ouverte", "En revue"].includes(session.etat)) button("Préparer la revue", () => call("preparer_revue_articles", {session: selected}), true);
    if (session.etat === "En revue" && session.peut_valider) button("Valider ce lot", async () => {
      if (!confirm("Valider exactement les changements affichés ? La copie restera figée.")) return;
      await call("approuver", {session: selected, empreinte: current.review_hash});
    }, true);
    if (["Approuvee", "Publication"].includes(session.etat)) button(session.etat === "Publication" ? "Vérifier / reprendre la publication" : "Publier les changements validés", async () => {
      if (!confirm(`Appliquer le lot validé sur ${current.source} ? Les conflits bloqueront la publication.`)) return;
      await call("publier_session_articles", {session: selected, empreinte: current.review_hash});
    }, true);
    if (["En revue", "Approuvee"].includes(session.etat)) button("Reprendre les modifications", () => call("reprendre_session_articles", {session: selected}));
    if (!["Publication", "Publiee", "Abandonnee"].includes(session.etat)) button("Abandonner", async () => {
      if (confirm("Fermer cette session sans publier ?")) await call("abandonner_session_articles", {session: selected});
    });
    if (session.peut_partager && ["Ouverte", "En revue", "Approuvee"].includes(session.etat)) button("Partager la session", async () => {
      const utilisateur = prompt("Adresse du compte ERPNext à ajouter à la session :");
      if (utilisateur) await call("partager", {session: selected, utilisateur});
    });
    $("as-diff").querySelector("tbody").replaceChildren();
    for (const rename of session.revue?.plan.renames || []) row(["Article", "Renommage du code", rename.old, rename.new]);
    for (const op of session.revue?.plan.operations || []) {
      const name = `${op.doctype} · ${op.name}`;
      if (op.action === "create") row([name, "Création", "—", op.after]);
      else Object.entries(op.changes).forEach(([field, values]) => row([name, field, values.before, values.after]));
    }
    $("as-files").textContent = session.revue ? `${session.revue.files?.length || 0} fichier(s) vérifiés dans le lot.` : "Préparez la revue pour afficher les différences.";
    clearTimeout(timer);
    if (["Preparation", "Publication"].includes(session.etat)) timer = setTimeout(refresh, 6000);
  }
  async function refresh() {
    if (!selected) return;
    try { render(await call("voir_session_articles", {session: selected})); }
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
