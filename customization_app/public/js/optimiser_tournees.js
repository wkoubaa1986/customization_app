/**
 * « 🗺️ Optimiser la journée » — calendrier des tâches (demande du 02/10/2026).
 *
 * Pour le jour affiché, réordonne les tournées des employés du portail RDV.
 * Les techniciens échangent des visites. Le portail désigne les remplaçants en cas d’atelier.
 * La proposition se lit d'abord — par employé, avant / après, tâches déplacées ou décalées, itinéraire
 * Google Maps — et ne s'écrit qu'au bouton « Appliquer ».
 *
 * Même injection que « Ma journée » : un vrai bouton dans la barre du calendrier (les boutons Frappe se
 * replient dans un menu sur téléphone).
 */
(() => {
  const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
  const ROLES = ["System Manager", "Responsable magasin", "Appels"];   // même liste que tournee_optimisation.ROLES
  const API = "customization_app.tournee_optimisation.";
  const auPlafond = e => e.plafond_interventions > 0 && e.visites >= e.plafond_interventions;
  function compteurInterventions(e) {
    if (!e.plafond_interventions) return "";
    const n = e.visites_apres ?? e.visites;
    const avant = n === e.visites ? "" : `${esc(e.visites)} → `;
    return `<span data-opt-plafond class="${n >= e.plafond_interventions ? "text-warning" : "text-muted"}"
      style="font-size:12px;white-space:nowrap" title="Plafond quotidien du portail RDV, visites fixes et renforts chez les clients compris. Formations et constructions exclues.">${avant}<b>${esc(n)} / ${esc(e.plafond_interventions)} ${e.plafond_interventions === 1 && n <= 1 ? "intervention" : "interventions"}</b></span>`;
  }
  const remplacant = e => Object.keys(e.remplacement || {}).length > 0;
  function modeTechnicien(e) {
    if (remplacant(e)) {
      const periodes = Object.entries(e.remplacement).map(([demi, noms]) =>
        `${esc(demi)} · ${noms.map(esc).join(", ")}`).join(" / ");
      const role = auPlafond(e) ? "Plafond atteint, aucune visite supplémentaire"
        : "Peut recevoir les visites pendant la formation ou la construction";
      return `Remplaçant du jour · ${role}<br>${periodes}`;
    }
    if (!e.technicien || e.absent) return "Parcours individuel";
    if (e.atelier_jour_entier) return "Atelier toute la journée · peut céder des visites, n’en reçoit aucune";
    if (!auPlafond(e)) return "Technicien · redistribution possible";
    return e.visites > e.plafond_interventions ? "Plafond dépassé · peut céder, ne reçoit rien" : "Plafond atteint · aucune visite supplémentaire";
  }
  const positionEstimee = source => ["secteur", "grossière", "Google Maps estimé", "texte estimé"].includes(source);
  // Rendez-vous de l'app RDV dont l'heure n'est pas encore annoncée : toute leur demi-journée (12/12/2026).
  const libresDemiJournee = p => (p.employes || []).reduce((n, e) => n + e.apres.arrets.filter(a => a.demi_journee_libre).length, 0);
  const positionsConservees = p => (p.conservees_sans_position || []).length ? `<div class="alert alert-warning" data-opt-conservees>
    <b>Tâches conservées dans leur planning actuel</b><p>Une position reste introuvable dans leur tournée. Aucun nouvel arrêt n’y est ajouté.</p>
    ${(p.conservees_sans_position || []).map(a => `<div>${lienTache(a.tache, esc(a.client || a.tache))}</div>`).join("")}</div>` : "";
  if (!document.getElementById("optimisation-dialogue-style")) {
    const style = document.createElement("style");
    style.id = "optimisation-dialogue-style";
    style.textContent = `.opt-dialogue .modal-dialog { width:calc(100% - 32px);max-width:1320px;margin:16px auto; }
      .opt-dialogue .modal-content { max-height:calc(100vh - 32px);max-height:calc(100dvh - 32px);display:flex; }
      .opt-dialogue .modal-header,.opt-dialogue .modal-footer { flex-shrink:0; }
      .opt-dialogue .modal-body { overflow-y:auto;min-height:0; }
      .opt-dialogue .opt-positions { display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:14px; }
      .opt-dialogue .opt-position { border:1px solid var(--border-color,#e2e8f0);border-radius:9px;padding:14px;background:var(--fg-color,#fff); }
      .opt-dialogue .opt-actions-position { display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px; }
      .opt-dialogue [data-emp] { flex-wrap:wrap; }
      @media(max-width:760px) { .opt-dialogue .opt-positions { grid-template-columns:1fr; }
        .opt-dialogue .modal-dialog { width:calc(100% - 16px);margin:8px auto; }
        .opt-dialogue .modal-content { max-height:calc(100dvh - 16px); }
        .opt-dialogue [data-emp] label { min-width:0!important;flex-basis:100%; } }`;
    document.head.appendChild(style);
  }

  function dateAffichee() {
    try {
      const cal = window.cur_list && cur_list.calendar;
      if (cal && cal.getDate) return frappe.datetime.obj_to_str(cal.getDate());
      const $cal = window.cur_list && cur_list.$cal;
      if ($cal && $cal.fullCalendar) return $cal.fullCalendar("getDate").format("YYYY-MM-DD");
    } catch (e) { /* calendrier pas prêt */ }
    return frappe.datetime.get_today();
  }

  // Le trajet dans Google Maps. Google liste les étapes DANS L'ORDRE (ligne 1 = départ, ligne 2 = 1er client…) et les
  // nomme lui-même d'après le lieu le plus proche — on ne peut pas lui donner les noms des clients (un nom serait CHERCHÉ
  // comme un lieu). Chaque client de la page porte donc son NUMÉRO d'ordre : 1 = 1er client après le départ. Un lien
  // accepte 9 étapes au plus : au-delà, plusieurs liens qui s'enchaînent (le suivant part du dernier client du précédent).
  // → { liens: [{url, de, a}], numeros: { tache: n } }.
  const ETAPES_MAX = 9;
  function itineraires(depot, arrets) {
    const pts = arrets.filter((a) => a.lat && a.lng);
    if (!pts.length) return { liens: [], numeros: {} };
    const numeros = {};
    pts.forEach((x, i) => { if (!(x.tache in numeros)) numeros[x.tache] = i + 1; });
    const suite = [{ lat: depot[0], lng: depot[1], n: 0 }, ...pts.map((x, i) => ({ lat: x.lat, lng: x.lng, n: i + 1 })), { lat: depot[0], lng: depot[1], n: 0 }];
    const liens = [];
    for (let i = 0; i < suite.length - 1; i += ETAPES_MAX + 1) {
      const m = suite.slice(i, i + ETAPES_MAX + 2), o = m[0], dst = m[m.length - 1];
      const etapes = m.slice(1, -1).map((x) => `${x.lat},${x.lng}`);
      const clients = m.filter((x) => x.n).map((x) => x.n);
      liens.push({ de: Math.min(...clients), a: Math.max(...clients),
        url: `https://www.google.com/maps/dir/?api=1&travelmode=driving&origin=${o.lat},${o.lng}&destination=${dst.lat},${dst.lng}`
          + (etapes.length ? `&waypoints=${encodeURIComponent(etapes.join("|"))}` : "") });
    }
    return { liens, numeros };
  }

  const pastille = (lettre, couleur) => lettre ? `<span title="${esc(lettre)}e client de l’itinéraire Google Maps (ligne ${esc(+lettre + 1)} de sa liste)" style="display:inline-block;min-width:18px;padding:0 4px;border-radius:9px;background:${couleur};color:#fff;font-size:10.5px;font-weight:700;text-align:center;margin-right:4px">${esc(lettre)}</span>` : "";
  const COULEURS = ["#2563eb", "#16a34a", "#d97706", "#9333ea", "#dc2626", "#0891b2", "#be185d", "#4d7c0f"];

  // ── La carte de la journée (OpenStreetMap, Leaflet déjà chargé par le Desk) ─────────────────────────────
  // Une couleur par employé ; chaque étape porte sa lettre Google et le nom du client ; ≈ = position approchée
  // (contour en pointillés) ; un clic ouvre la tâche. Les traits sont droits : le vrai chemin est dans le lien Google.
  let carte = null;                          // la carte du résultat de l'optimisation
  // Une tâche sans client : la première ligne de son titre (« 🧾 Vérification stock »), sinon son type.
  const nomEtape = (a) => a.client || a.libelle || `${a.type || "Tâche"} · ${a.tache}`;
  // Une étape sans adresse est comptée AU MAGASIN (tournee_itineraire) : on le dit, sinon le trajet affiché depuis le
  // domicile fait croire à un déplacement chez un client inconnu (22/11/2026).
  const lieuEtape = (a) => (a.position === "dépôt" ? ` <span class="text-muted">— au Magasin</span>` : "");
  function dessinerCarte(p, el, ancienne) {
    if (ancienne) { try { ancienne.remove(); } catch (e) { /* ancienne carte déjà retirée de la page */ } }
    if ((p.employes || []).some(e => (e.apres?.arrets || []).some(a => (a.position || "").startsWith("Google Maps")))) {
      el.innerHTML = `<div style="padding:20px"><b>Google Maps</b><p>Consultez les parcours avec les positions retenues pour le calcul :</p>
        ${(p.employes || []).map(e => `<p>${esc(e.nom || e.employe)} : ${itineraires(e.depart_point || p.depot, e.apres?.arrets || []).liens.map(l =>
          `<a target="_blank" rel="noopener" href="${esc(l.url)}">Ouvrir le parcours ${esc(l.de)}–${esc(l.a)}</a>`).join(" · ")}</p>`).join("")}</div>`;
      return null;
    }
    let carte = null;
    if (!document.getElementById("opt-carte-style")) {
      const st = document.createElement("style");
      st.id = "opt-carte-style";
      st.textContent = ".opt-etiquette { font-size: 11px; padding: 1px 5px; border-radius: 6px; box-shadow: none; }";
      document.head.appendChild(st);
    }
    if (!window.L) { el.innerHTML = `<div class="text-muted" style="padding:12px">Carte indisponible (bibliothèque Leaflet absente).</div>`; return null; }
    carte = L.map(el, { scrollWheelZoom: true });
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© OpenStreetMap" }).addTo(carte);
    const bornes = [];
    const point = (lat, lng) => { bornes.push([lat, lng]); return [lat, lng]; };
    const depots = new Set();
    p.employes.forEach((e, i) => {
      const c = COULEURS[i % COULEURS.length], dep = e.depart_point || p.depot, it = itineraires(dep, e.apres.arrets);
      const cle = `${dep[0]},${dep[1]}`;
      if (!depots.has(cle)) {
        depots.add(cle);
        L.marker(point(dep[0], dep[1]), { icon: L.divIcon({ className: "", html: `<div style="font-size:20px;line-height:20px">${e.depart === "domicile" ? "🏠" : "🏬"}</div>`, iconSize: [22, 22], iconAnchor: [11, 11] }) })
          .bindTooltip(`${e.depart === "domicile" ? "Domicile de " + esc(e.nom) : "Magasin"}`, { direction: "top" }).addTo(carte);
      }
      const trace = [[dep[0], dep[1]]];
      e.apres.arrets.forEach((a) => {
        if (!(a.lat && a.lng)) return;
        trace.push(point(a.lat, a.lng));
        const approx = positionEstimee(a.position), lettre = it.numeros[a.tache] || "";
        L.marker([a.lat, a.lng], { icon: L.divIcon({ className: "", iconSize: [24, 24], iconAnchor: [12, 12],
          html: `<div style="width:24px;height:24px;border-radius:12px;background:${c};color:#fff;font-weight:700;font-size:11px;display:flex;align-items:center;justify-content:center;border:2px ${approx ? "dashed" : "solid"} #fff;box-shadow:0 0 0 1px ${c}">${esc(lettre)}</div>` }) })
          .bindTooltip(`${esc(lettre)} · ${esc(nomEtape(a))} <span style="color:#64748b">${esc(a.debut)}</span>${approx ? " ≈" : ""}`, { permanent: true, direction: "right", offset: [12, 0], className: "opt-etiquette" })
          .bindPopup(`<b>${esc(lettre)} · ${esc(nomEtape(a))}</b><br>${esc(e.nom)} · ${esc(a.debut)}–${esc(a.fin)} · ${esc(a.type)}${approx ? "<br>≈ position approchée" : ""}<br>`
            + `<a href="/app/tache-de-travail/${encodeURIComponent(a.tache)}" data-ouvrir-tache="${esc(a.tache)}">ouvrir la tâche</a>`)
          .addTo(carte);
      });
      trace.push([dep[0], dep[1]]);
      L.polyline(trace, { color: c, weight: 3, opacity: 0.75, dashArray: "6 6" }).addTo(carte);
    });
    if (bornes.length) carte.fitBounds(bornes, { padding: [30, 30] });
    setTimeout(() => carte && carte.invalidateSize(), 50);
    return carte;
  }

  // « +1 h 30 » / « −45 min » : de combien l'heure d'une tâche bouge par rapport à l'actuel.
  const decalage = (mn) => {
    const a = Math.abs(mn), h = Math.floor(a / 60), m = a % 60;
    return (mn < 0 ? "−" : "+") + (h ? `${h} h${m ? " " + String(m).padStart(2, "0") : ""}` : `${m} min`);
  };

  // « 📨 Clients à prévenir » : qui recevra quoi si on applique — le texte exact, avec la plage horaire.
  function blocNotifications(p) {
    const pv = p.prevenir || {}, actif = pv.sms || pv.email, n = (p.notifications || []).length;
    const canaux = [pv.sms ? "SMS" : "", pv.email ? "e-mail" : ""].filter(Boolean).join(" + ");
    if (!actif) return `<div class="text-muted" style="font-size:12px;margin-bottom:8px;padding:6px 10px;background:#f8fafc;border-radius:6px">📨 Les clients ne sont pas prévenus des changements d’heure (à activer dans <a href="/app/config-optimisation-tournees" target="_blank">⚙️ Réglages → Prévenir les clients</a>).</div>`;
    if (!n) return `<div class="text-muted" style="font-size:12px;margin-bottom:8px">📨 Aucun client à prévenir (aucune heure ne bouge de ${pv.seuil} min ou plus).</div>`;
    const sansNum = pv.sms ? p.notifications.filter((x) => !x.numeros.length).length : 0, sansMail = pv.email ? p.notifications.filter((x) => !x.emails.length).length : 0;
    const sans = [sansNum ? `${sansNum} sans numéro` : "", sansMail ? `${sansMail} sans e-mail` : ""].filter(Boolean).join(", ");
    return `<div style="border:1px solid #bfdbfe;background:#eff6ff;border-radius:8px;padding:8px 12px;margin-bottom:10px;font-size:12.5px">
      <label style="margin:0;display:flex;align-items:center;gap:8px"><input type="checkbox" id="opt-prevenir" checked> <b>📨 Prévenir ${n} client(s) par ${canaux}</b>
        <span class="text-muted" style="font-size:11.5px">plage de ${pv.plage} min centrée sur la nouvelle heure · envoyé à l’application, trace sur chaque tâche${sans ? ` · ⚠️ ${sans}` : ""}</span>
        <a href="#" id="opt-voir-messages" style="margin-left:auto;font-size:11.5px">▸ voir les messages</a></label>
      <div id="opt-messages" style="display:none;margin-top:8px">${p.notifications.map((x) => `
        <div style="border-top:1px solid #dbeafe;padding:6px 0">
          <div><b>${esc(x.client)}</b> · ${esc(x.ancienne_heure)} → ${esc(x.heure)} (${esc(x.demi)} entre ${esc(x.plage)})
            <span class="text-muted" style="font-size:11.5px"> · 📱 ${x.numeros.length ? esc(x.numeros.join(", ")) : "<span style=\"color:#b91c1c\">aucun numéro</span>"} · ✉️ ${x.emails.length ? esc(x.emails.join(", ")) : "<span style=\"color:#b91c1c\">aucun e-mail</span>"}</span></div>
          <pre style="white-space:pre-wrap;font-family:inherit;font-size:12px;margin:4px 0 0;color:#334155;background:#fff;border-radius:6px;padding:6px 8px">${esc(x.sms)}</pre>
          ${pv.email && x.email !== x.sms ? `<pre style="white-space:pre-wrap;font-family:inherit;font-size:12px;margin:4px 0 0;color:#334155;background:#fff;border-radius:6px;padding:6px 8px">✉️ ${esc(x.email)}</pre>` : ""}
        </div>`).join("")}</div></div>`;
  }

  // D'où viennent les heures proposées : Google (trafic habituel, trajet par trajet) ou, à défaut, OSRM corrigé.
  function blocRecalage(p) {
    const r = p.recalage || {};
    const appels = `${r.nouveaux_appels || 0} nouvel(s) appel(s) Google · ${r.appels_du_jour || 0}/${r.plafond || 0} aujourd’hui`;
    const base = p.source === "osrm" ? `OSRM × ${p.coef}` : "estimation à vol d’oiseau";
    if (r.source === "google") return `<span style="font-size:12px;color:#15803d">🚗 <b>Heures calculées avec Google</b> (trafic habituel à l’heure de chaque trajet) · ${r.trajets_google} trajets · ${appels} · ordre choisi sur ${base}</span>`;
    if (r.source === "mixte") return `<span style="font-size:12px;color:#b45309">🚗 Google pour ${r.trajets_google} trajet(s) · ${base} pour ${r.trajets_osrm || r.trajets_estimes} · ${esc(r.raison || "")} · ${appels}</span>`;
    return `<span style="font-size:12px;color:#b45309">≈ <b>Heures calculées sans Google</b> (${esc(r.raison || "")}) · ${base} et heures de pointe.</span>`;
  }

  function rendre(p) {
    if (!p.employes.length) return `<div class="text-muted" style="padding:16px">${esc(p.message || "Rien à optimiser.")}</div>${positionsConservees(p)}`;
    const t = p.total, gain = t.avant_min - t.apres_min;
    const depassePermis = (e) => e.horaires && e.horaires.depassement_autorise && e.horaires.depassement_min <= e.horaires.depassement_autorise;
    // 📌 rien ne bouge (deux cases, type ou statut non déplaçable) ; ⏸ pas de place dans la tournée, gardée telle quelle ;
    // 🕘 heure fixe seule ; 👤 employé fixe seul.
    // Les épingles sont dites en toutes lettres (18/10/2026 : une horloge seule passait inaperçue sur Noura Elouaer).
    const pastille = (texte, titre, couleur, fond) => ` <span title="${esc(titre)}" style="font-size:10.5px;font-weight:600;color:${couleur};background:${fond};border-radius:9px;padding:0 6px;white-space:nowrap">${texte}</span>`;
    const epingles = (a) => (a.non_place ? pastille("⏸ pas de place", "Pas de place dans la tournée optimisée : gardée telle quelle (même employé, même heure)", "#b91c1c", "#fee2e2")
      : a.heure_fixe && a.employe_fixe ? pastille("📌 heure et employé fixes", "Les deux cases sont cochées sur la tâche : elle ne bouge pas", "#475569", "#e2e8f0")
      : a.fixe ? pastille("📌 fixe", "Type non déplaçable, réparation au local ou tâche terminée : elle ne bouge pas", "#475569", "#e2e8f0")
      : a.heure_fixe ? pastille("🕘 heure fixe", "L’heure promise est gardée. Un technicien ou le remplaçant du jour peut reprendre la visite.", "#9a3412", "#ffedd5")
      : a.employe_fixe ? pastille("👤 employé fixe", "« Employé fixe » coché sur la tâche : le technicien est gardé, l’heure peut bouger", "#1e40af", "#dbeafe") : "");
    const libelleArret = (a, gras) => {
      const nom = esc(a.client || a.type || a.tache);
      return lienTache(a.tache, gras ? `<b>${nom}</b>` : nom) + (a.client ? ` <span class="text-muted">${esc(a.type)}</span>` : "");
    };
    const ligneAvant = (a) => `<div style="font-size:12.5px;padding:2px 0;${a.fixe ? "color:#64748b" : ""}">${esc(a.debut)}–${esc(a.fin)} · ${libelleArret(a, false)}${epingles(a)}</div>`;
    // Le trajet qui MÈNE à l'arrêt (🚗 Google, ≈ OSRM corrigé), puis ce qui cloche : retard sur une heure fixe, attente.
    const trajetAvant = (a) => a.trajet == null ? "" : `<span class="text-muted" style="font-size:11px">${a.trajet_source === "sur place" ? "📍 sur place" : `${a.trajet_source === "google" ? "🚗" : "≈"} ${duree(a.trajet)}${a.trajet_km ? ` · ${a.trajet_km} km` : ""}`} → </span>`;
    const heureTenue = (a) => (a.non_place ? `l’heure gardée (${esc(a.ancien_debut || a.debut)})` : a.heure_fixe ? "l’heure fixe" : "l’heure du rendez-vous");
    const marques = (a) => (a.retard ? `<span style="color:#b91c1c;font-size:11px;font-weight:600"> ⚠️ arrivée ${a.retard} min après ${heureTenue(a)}</span>` : "")
      + (a.hors_fenetre ? `<span style="color:#b91c1c;font-size:11px;font-weight:600"> ⚠️ hors de sa fenêtre</span>` : "")
      + (a.attente >= 15 ? `<span class="text-muted" style="font-size:11px"> ⏳ ${duree(a.attente)} d’attente avant</span>` : "");
    const ligneApres = (a, lettre = "") => `<div style="font-size:12.5px;padding:2px 0;${a.deplace ? "background:#fef3c7;border-radius:4px" : a.decale ? "background:#eff6ff;border-radius:4px" : ""}${a.fixe ? ";color:#64748b" : ""}">
        ${lettre}${trajetAvant(a)}${esc(a.debut)}–${esc(a.fin)} · ${libelleArret(a, true)}${epingles(a)}${marques(a)}
        ${a.deplace ? `<span style="color:#b45309;font-size:11px"> ↔ venait de ${esc(a.de_nom)}</span>` : ""}${a.decale ? `<span style="color:#1d4ed8;font-size:11px"> ⏱ était à ${esc(a.ancien_debut)} (${decalage(a.ecart_min)})</span>` : ""}${a.non_place ? `<span style="color:#b91c1c;font-size:11px"> ⏸ pas de place dans la tournée : gardée telle quelle (même employé, même heure)</span>` : ""}${a.renfort_de ? `<span style="color:#7c3aed;font-size:11px"> 🤝 en renfort de ${esc(a.renfort_de)} : créneau gardé</span>` : ""}
        ${positionEstimee(a.position) ? `<span style="color:#b91c1c;font-size:11px"> ≈ position estimée</span>` : ""}</div>`;
    const cartes = p.employes.map((e, i) => { const it = itineraires(e.depart_point || p.depot, e.apres.arrets), coul = COULEURS[i % COULEURS.length]; return `<div style="border:1px solid #e2e8f0;border-radius:10px;padding:10px 12px;margin-bottom:10px">
        <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px">
          <b>👤 ${esc(e.nom)}</b> <span class="text-muted" data-opt-mode style="font-size:11.5px">${remplacant(e) || e.atelier_jour_entier ? modeTechnicien(e) : e.technicien ? (e.equilibrage_charge ? "Technicien · équilibrage de charge" : "Technicien") : "Parcours individuel · tâches conservées"}</span>
          ${compteurInterventions(e)}
          <span class="text-muted" style="font-size:11.5px">départ ${esc(e.depart)} · journée ${esc((e.journee || [])[0] || "")}–${esc((e.journee || [])[1] || "")}</span>
          <span style="font-size:12.5px">${e.avant.km} km · ${e.avant.minutes} min → <b>${e.apres.km} km · ${e.apres.minutes} min</b>
            ${it.liens.map((l, n) => ` · <a href="${l.url}" target="_blank" rel="noopener" title="Dans Google Maps, les clients apparaissent dans l’ordre des numéros de la page">🗺️ itinéraire${it.liens.length > 1 ? ` ${n + 1}/${it.liens.length} (clients ${l.de} à ${l.a})` : ""}</a>`).join("")}</span>
          ${e.avant.fin ? `<span class="text-muted" style="font-size:11.5px;flex-basis:100%">⏱ interventions ${e.avant.interventions} min · fin ${esc(e.avant.fin)} → <b>interventions ${e.apres.interventions} min · fin ${esc(e.apres.fin)}</b></span>` : ""}
          ${e.apres.charge ? `<div data-opt-charge style="font-size:12px;flex-basis:100%"><b>Charge de travail : ${duree(e.avant.charge.total)} → ${duree(e.apres.charge.total)}</b>
            <span class="text-muted"> · interventions ${duree(e.apres.charge.interventions)} + trajets ${duree(e.apres.charge.trajets)} + stationnement ${duree(e.apres.charge.stationnement)} + rangement ${duree(e.apres.charge.rangement)}</span></div>` : ""}
        </div>
        ${e.horaires && e.horaires.depart ? `<div style="font-size:12.5px;margin-top:6px;padding:6px 10px;border-radius:8px;background:${(e.horaires.depasse && !depassePermis(e)) || e.horaires.retards ? "#fef2f2" : e.horaires.depasse ? "#fff7ed" : "#f0fdf4"}">
          🕘 <b>Départ ${esc(e.depart)} ${esc(e.horaires.depart)}</b> → <b>retour ${esc(e.horaires.retour)}</b>${!e.horaires.depasse ? ""
            : depassePermis(e) ? ` <b style="color:#c2410c">(⏱ ${duree(e.horaires.depassement_min)} après la fin de journée ${esc(e.horaires.fin_journee)} — dépassement permis jusqu’à ${duree(e.horaires.depassement_autorise)})</b>`
            : ` <b style="color:#b91c1c">(après la fin de journée ${esc(e.horaires.fin_journee)}${e.horaires.depassement_autorise ? `, au-delà du dépassement permis de ${duree(e.horaires.depassement_autorise)}` : ""})</b>`}
          · trajets ${duree(e.horaires.trajets)} · ${e.horaires.km} km${e.horaires.retour_trajet != null ? ` <span class="text-muted">(dont retour ${duree(e.horaires.retour_trajet)})</span>` : ""}
          ${e.horaires.retards ? ` · <b style="color:#b91c1c">⚠️ ${e.horaires.retards} arrivée(s) en retard ou hors fenêtre</b>` : ""}</div>` : ""}
        <div class="row" style="margin-top:6px">
          <div class="col-sm-6"><div class="text-muted" style="font-size:11px;text-transform:uppercase">Actuel (${e.avant.arrets.length})</div>${e.avant.arrets.map(ligneAvant).join("") || `<div class="text-muted" style="font-size:12px">—</div>`}</div>
          <div class="col-sm-6"><div class="text-muted" style="font-size:11px;text-transform:uppercase">Proposé (${e.apres.arrets.length})</div>${e.apres.arrets.map((a) => ligneApres(a, pastille(it.numeros[a.tache], coul))).join("") || `<div class="text-muted" style="font-size:12px">—</div>`}</div>
        </div></div>`; }).join("");
    return `${(p.positions_estimees || []).length ? `<div class="alert alert-info" data-opt-estimations>
        <b>Calcul automatique terminé</b> · ${p.positions_estimees.length} position(s) estimée(s) utilisée(s).
        <div>${p.positions_estimees.map(a => esc(a.client || a.tache)).join(" · ")}</div>
        <small>Les distances et les temps de trajet vers ces positions sont approximatifs.</small>
      </div>` : ""}${positionsConservees(p)}<div style="font-size:13px;margin-bottom:8px">
        <b>${t.avant_km} km · ${t.avant_min} min</b> de route aujourd’hui → <b>${t.apres_km} km · ${t.apres_min} min</b>
        <span style="color:${gain > 0 ? "#15803d" : "#b45309"};font-weight:700"> (${gain > 0 ? "−" : "+"}${Math.abs(gain)} min)</span>
        · ${p.deplacees} tâche(s) changent d’employé · ${p.decalees} changent d’heure · départ ${esc(p.journee[0])}, visites de ${esc(p.premiere)} à ${esc(p.fin_visites)}, fin de journée ${esc(p.journee[1])}${p.pause ? `, pause ${esc(p.pause[0])}–${esc(p.pause[1])}` : ""} · stationnement ${p.marge} min + rangement ${p.rangement} min par arrêt${(p.pointes || []).length ? ` · pointes ${p.pointes.map(esc).join(", ")}` : ""} · ${p.fenetre ? `déplacement maximal ± ${p.fenetre} min (strict)` : "heures libres"}${p.fenetre && libresDemiJournee(p) ? `, sauf ${libresDemiJournee(p)} rendez-vous de l’app RDV sans heure annoncée : toute leur demi-journée` : ""} · ${p.depassement ? `dépassement prévu pour les retours avec horaire particulier jusqu’à ${duree(p.depassement)}` : "aucun dépassement de retour demandé"} (<a href="/app/config-optimisation-tournees">réglages</a>)
        · distances : ${esc(p.source)}</div>
      <div style="margin-bottom:8px;display:flex;align-items:center;gap:10px;flex-wrap:wrap">
        ${blocRecalage(p)}
        <button type="button" class="btn btn-xs btn-default" id="opt-carte-btn" title="Les tournées proposées sur une carte : une couleur par employé, chaque étape avec sa lettre Google et le nom du client">🗺️ Carte de la journée</button></div>
      <div id="opt-carte" style="display:none;height:460px;border-radius:10px;margin:0 0 10px;border:1px solid #e2e8f0"></div>
      ${p.non_places.length ? `<div style="color:#b91c1c;font-size:12.5px;margin-bottom:6px">⏸ ${p.non_places.length} tâche(s) n’ont pas de place dans la tournée : elles restent à leur heure et chez leur employé (marquées ⏸), et leur créneau est réservé (rien d’autre dessus). Causes possibles : journée trop chargée pour les employés cochés, deux rendez-vous à la même heure${p.fenetre ? `, fenêtre ± ${p.fenetre} min trop étroite` : ""}. Essayez : cocher un employé de plus, vérifier le départ et les plages du portail RDV${p.fenetre ? ", élargir la fenêtre" : ""}.</div>` : ""}
      ${p.applicable === false && (p.non_applicable || []).length ? `<div style="color:#b91c1c;font-size:12.5px;font-weight:600;margin-bottom:6px">⛔ Proposition non applicable : le bouton « Appliquer » est retiré.</div>` : ""}
      ${p.rien ? `<div style="background:#f1f5f9;border-radius:8px;padding:8px 10px;font-size:12.5px;margin-bottom:6px">✅ ${esc(p.rien)}</div>` : ""}
      ${p.avertissements.length ? `<div style="color:#b45309;font-size:12px;margin-bottom:6px">${p.avertissements.map(esc).join("<br>")}</div>` : ""}
      <div class="text-muted" style="font-size:11.5px;margin-bottom:8px">📌 fixe (heure et employé fixes, type non déplaçable, réparation au local, terminée) · ⏸ pas de place, gardée telle quelle · 🕘 heure fixe · 👤 employé fixe · 🟨 change d’employé · 🟦 change d’heure · ≈ position approchée</div>
      ${blocNotifications(p)}
      ${cartes}`;
  }

  // Lien vers une tâche : un clic l'ouvre PAR-DESSUS l'optimisation (ouvrirTache), Ctrl/Cmd + clic dans un onglet.
  const lienTache = (tache, html) => tache
    ? `<a href="/app/tache-de-travail/${encodeURIComponent(tache)}" data-ouvrir-tache="${esc(tache)}" style="color:inherit">${html}</a>` : html;

  // La fiche complète de la tâche (modifiable, avec ses boutons) dans une fenêtre au-dessus de l'optimisation, sans la
  // barre du Desk (demande du 05/10/2026). `siModifiee` est appelé à la fermeture si la tâche a été enregistrée.
  async function ouvrirTache(tache, siModifiee) {
    const avant = (await frappe.db.get_value("Tache de travail", tache, "modified")).message?.modified;
    const p = new frappe.ui.Dialog({ title: `🗂️ ${tache}`, size: "extra-large", fields: [{ fieldtype: "HTML", fieldname: "fiche" }] });
    p.fields_dict.fiche.$wrapper.html(`<div class="text-muted" data-chargement style="padding:12px">Chargement de la tâche…</div>
      <iframe src="/app/tache-de-travail/${encodeURIComponent(tache)}" style="width:100%;height:78vh;border:0;display:block;visibility:hidden"></iframe>`);
    const $if = p.fields_dict.fiche.$wrapper.find("iframe");
    $if.on("load", () => {
      try {
        const doc = $if[0].contentDocument, st = doc.createElement("style");
        st.textContent = ":root { --navbar-height: 0px !important; } header.navbar, .navbar { display: none !important; }"
          + " .layout-side-section, .raven-chat { display: none !important; } body { padding-top: 0 !important; } .page-head { top: 0 !important; }";
        doc.head.appendChild(st);
      } catch (e) { /* fiche affichée telle quelle */ }
      p.fields_dict.fiche.$wrapper.find("[data-chargement]").remove();
      $if.css("visibility", "visible");
    });
    p.onhide = async () => {
      const apres = (await frappe.db.get_value("Tache de travail", tache, "modified")).message?.modified;
      if (apres && apres !== avant && siModifiee) siModifiee();
    };
    p.show();
  }

  // « 1 h 52 » / « 45 min ».
  const duree = (mn) => (mn >= 60 ? `${Math.floor(mn / 60)} h ${String(mn % 60).padStart(2, "0")}` : `${mn} min`);

  function ouvrir() {
    let proposition = null;
    let revision = 0, calculEnCours = false, chargementEnCours = true, chargementId = 0, ferme = false, parametresTouches = false;
    const masquerApplication = () => d.get_secondary_btn().addClass("hide").prop("disabled", true).off("click");
    const horsCalcul = e => e.hors_rdv || e.exclu;
    const actualiserBouton = () => d.get_primary_btn().prop("disabled", calculEnCours || chargementEnCours || !d.get_value("date")
      || !d.fields_dict.employes.$wrapper.find("input[type=checkbox]:enabled").length)
      .text(calculEnCours ? "Calcul en cours…" : chargementEnCours ? "Chargement…" : !d.get_value("date") ? "Choisir une date" : "Calculer");
    const invalider = (message = "Paramètres modifiés. Cliquez sur Calculer pour actualiser la proposition.") => {
      revision += 1;
      proposition = null;
      masquerApplication();
      d.fields_dict.resultat.$wrapper.html(`<div class="text-muted" data-opt-attente style="padding:12px 0">${esc(message)}</div>`);
    };
    const d = new frappe.ui.Dialog({
      title: "🗺️ Optimiser la journée",
      size: "extra-large",
      fields: [
        { fieldtype: "Date", fieldname: "date", label: "Jour", default: dateAffichee(), reqd: 1 },
        { fieldtype: "Check", fieldname: "proche", label: "Limiter le déplacement des rendez-vous", default: 1,
          description: "Chaque rendez-vous peut avancer ou reculer de la durée ci-dessous au maximum. Même sans limite, il reste dans la demi-journée promise au client. Un rendez-vous de l’app RDV dont l’heure n’est pas encore annoncée (rappel de la veille, 20 h) peut se placer partout dans sa demi-journée." },
        { fieldtype: "Int", fieldname: "fenetre", label: "Déplacement maximal (± minutes)", default: 60 },
        { fieldtype: "Int", fieldname: "depassement", label: "Dépassement autorisé de la fin de journée (min)", default: 60,
          description: "Concerne les retours avec un horaire particulier. La fin saisie pour un seul calcul reste stricte. Les visites restent dans les plages du portail RDV." },
        { fieldtype: "Column Break" },
        { fieldtype: "HTML", fieldname: "aide", options: `<div style="margin-top:26px;display:flex;gap:12px;align-items:flex-start">
          <div class="text-muted" style="font-size:12px;flex:1">Seuls les calendriers du portail RDV participent, sauf les partenaires et les employés exclus. Les créneaux en équipe restent réservés, même si le chef est hors calcul. Les techniciens présents peuvent échanger des tâches. Le remplaçant garde ses horaires et ses tâches. Il peut reprendre les visites qui chevauchent un atelier sur la demi-journée indiquée. L’équilibrage tient compte des interventions, des trajets, du stationnement et du rangement. Les heures et employés fixes sont respectés. Le planning change uniquement après « Appliquer ».</div>
          <a class="btn btn-default btn-xs" href="/app/config-optimisation-tournees" target="_blank" title="Magasin, heures, pause, stationnement, heures de pointe, types, exclus, domiciles" style="white-space:nowrap">⚙️ Réglages</a></div>` },
        { fieldtype: "Section Break", label: "Employés du jour" },
        { fieldtype: "HTML", fieldname: "employes" },
        { fieldtype: "Section Break" },
        { fieldtype: "HTML", fieldname: "resultat" },
      ],
      primary_action_label: "Calculer",
      primary_action: async (v) => {
        if (calculEnCours || chargementEnCours) return;
        // Une réponse tardive des réglages par défaut ne doit pas changer les paramètres de ce calcul.
        parametresTouches = true;
        masquerApplication();
        const choix = [];
        d.fields_dict.employes.$wrapper.find("[data-emp]").each((_, el) => {
          const $e = $(el);
          // Les heures ne sont envoyées que si vous les avez touchées : saisies, elles sont VOULUES (la journée
          // s'arrête là, le reste va ailleurs) ; sinon la journée s'étend au travail déjà planifié.
          if ($e.find("input[type=checkbox]").is(":enabled:checked")) choix.push({ employe: $e.attr("data-emp"), depart: $e.find("select").val(),
            debut: $e.find("input[data-debut]").attr("data-modifie") ? $e.find("input[data-debut]").val() || null : null,
            fin: $e.find("input[data-fin]").attr("data-modifie") ? $e.find("input[data-fin]").val() || null : null });
        });
        if (!choix.length) { frappe.msgprint("Cochez au moins un employé."); return; }
        const demande = ++revision;
        proposition = null;
        calculEnCours = true;
        actualiserBouton();
        d.fields_dict.resultat.$wrapper.html(`<div class="text-muted" style="padding:16px">Calcul des distances et des tournées…</div>`);
        try {
        const reponse = (await frappe.call({ method: API + "proposer", args: { date: v.date, fenetre: v.proche ? (v.fenetre ?? 60) : 0, employes: choix,
          depassement: v.depassement == null ? null : v.depassement } })).message;
        if (ferme || demande !== revision) return;
        proposition = reponse;
        if ((proposition.sans_domicile || []).length) frappe.show_alert({ message: `Pas de domicile réglé pour ${esc(proposition.sans_domicile.join(", "))} : départ du Magasin. (Réglages → Points de départ particuliers)`, indicator: "orange" }, 8);
        d.fields_dict.resultat.$wrapper.html(rendre(proposition));
        d.fields_dict.resultat.$wrapper.find("#opt-carte-btn").on("click", (ev) => {
          const el = d.fields_dict.resultat.$wrapper.find("#opt-carte")[0], ouvrir = !$(el).is(":visible");
          $(el).toggle(ouvrir);
          $(ev.currentTarget).text(ouvrir ? "🗺️ Masquer la carte" : "🗺️ Carte de la journée");
          if (ouvrir) carte = dessinerCarte(proposition, el, carte);
        });
        d.fields_dict.resultat.$wrapper.find("#opt-voir-messages").on("click", (ev) => {
          ev.preventDefault();
          const $m = d.fields_dict.resultat.$wrapper.find("#opt-messages"); $m.toggle();
          $(ev.currentTarget).text($m.is(":visible") ? "▾ masquer les messages" : "▸ voir les messages");
        });
        const n = proposition.deplacees + proposition.decalees;
        if (n && proposition.applicable !== false) {
          d.set_secondary_action_label(`✅ Appliquer (${n} tâche(s))`);
          d.get_secondary_btn().prop("disabled", false);
          d.set_secondary_action(() => {
            if (demande !== revision || proposition !== reponse) return;
            const plan = [], notifs = new Set((proposition.notifications || []).map((x) => x.tache));
            const prevenir = d.fields_dict.resultat.$wrapper.find("#opt-prevenir").is(":checked") ? 1 : 0;
            proposition.employes.forEach((e) => e.apres.arrets.forEach((a) => { if (a.deplace || a.decale) plan.push({ tache: a.tache, employe: a.employe, starts_on: a.starts_on, ends_on: a.ends_on, prevenir: notifs.has(a.tache) ? 1 : 0 }); }));
            const nb = prevenir ? notifs.size : 0;
            frappe.confirm(`Appliquer la proposition : <b>${proposition.deplacees}</b> tâche(s) changent d’employé, <b>${proposition.decalees}</b> changent d’heure ?<br>Un commentaire sera posé sur chaque tâche modifiée.${nb ? `<br><b>📨 ${nb} client(s)</b> recevront le message de changement d’horaire.` : ""}`, async () => {
              if (demande !== revision || proposition !== reponse) { frappe.msgprint("La proposition a changé. Relancez le calcul."); return; }
              const { date, fenetre, calcule_le, version_journee } = proposition;
              const r = (await frappe.call({ method: API + "appliquer", args: { date, plan, prevenir, fenetre, calcule_le, version_journee }, freeze: true, freeze_message: "Application…" })).message;
              d.hide();
              frappe.show_alert({ message: `🗺️ ${r.modifiees.length} tâche(s) mise(s) à jour${r.prevenus ? ` · 📨 ${r.prevenus} client(s) prévenus en arrière-plan` : ""}`, indicator: "green" }, 6);
              if (window.cur_list && cur_list.refresh) cur_list.refresh();
            });
          });
        }
        d.fields_dict.resultat.$wrapper[0].scrollIntoView({behavior: "smooth", block: "nearest"});
        } catch (_) {
          if (!ferme && demande === revision) {
            proposition = null;
            masquerApplication();
            d.fields_dict.resultat.$wrapper.html('<div class="alert alert-danger">Le calcul n’a pas abouti. Vous pouvez réessayer avec les paramètres conservés.</div>');
          }
        } finally {
          calculEnCours = false;
          if (!ferme) actualiserBouton();
        }
      },
    });
    d.$wrapper.addClass("opt-dialogue");
    masquerApplication();
    d.onhide = () => { ferme = true; revision += 1; };
    // Les tâches d'un employé sous sa ligne : heure, type, client, adresse ; grisée si elle ne peut pas bouger (et pourquoi).
    const ligneTaches = (liste) => liste.length ? `<table style="width:100%;font-size:12px;border-collapse:collapse">${liste.map((t) => `
        <tr style="${t.mobile ? "" : "color:#94a3b8"}">
          <td style="padding:1px 8px 1px 0;white-space:nowrap">${esc(t.debut)}${t.fin ? "–" + esc(t.fin) : ""}</td>
          <td style="padding:1px 8px 1px 0;white-space:nowrap">${lienTache(t.tache, esc(t.type))}${t.confirmation ? " · " + esc(t.confirmation) : ""}</td>
          <td style="padding:1px 8px 1px 0">${lienTache(t.tache, `<b>${esc(t.client)}</b>`)}</td>
          <td style="padding:1px 8px 1px 0">${esc(t.adresse)}${t.secteur ? ` <span class="text-muted">· ${esc(t.secteur)}</span>` : ""}${positionEstimee(t.position) ? ' <span title="Position estimée automatiquement">≈</span>' : ""}</td>
          <td style="padding:1px 0;white-space:nowrap;text-align:right">${t.mobile ? (t.contrainte ? esc(t.contrainte) : "🔀 déplaçable") : esc(t.motif)}</td>
        </tr>`).join("")}</table>` : `<span class="text-muted">Aucune tâche.</span>`;
    const chargerEmployes = async () => {
      const date = d.get_value("date");
      if (!date) {
        chargementId += 1;
        chargementEnCours = false;
        d.fields_dict.employes.$wrapper.empty();
        d.get_primary_btn().prop("disabled", true).text("Choisir une date");
        return;
      }
      const demande = ++chargementId;
      chargementEnCours = true;
      actualiserBouton();
      // L'ancienne liste ne doit pas rester affichée pendant le chargement du nouveau jour.
      d.fields_dict.employes.$wrapper.html(`<div class="text-muted" style="font-size:12px;padding:6px 0">⏳ Chargement des tâches du ${esc(frappe.datetime.str_to_user(date))}…</div>`);
      try {
      const liste = (await frappe.call({ method: API + "employes_du_jour", args: { date } })).message || [];
      if (ferme || demande !== chargementId || d.get_value("date") !== date) return;
      const disponible = liste.some(e => !horsCalcul(e));
      if (!disponible) invalider("Aucune tournée à optimiser pour les employés du portail RDV ce jour-là.");
      d.fields_dict.employes.$wrapper.html(liste.length ? `<div class="text-muted" style="font-size:12px;margin-bottom:4px">${disponible ? "Cochez les employés à inclure et choisissez leur point de départ. Un employé décoché garde toutes ses tâches aux mêmes heures." : "Tous les calendriers du jour sont hors calcul."}</div>
        ${liste.map((e) => `<div data-emp="${esc(e.employe)}" style="display:flex;align-items:center;gap:10px;padding:4px 0;border-bottom:1px solid #f1f5f9">
          ${horsCalcul(e) ? `<label class="text-muted" style="margin:0;display:flex;align-items:center;gap:6px"><input type="checkbox" disabled> <b>${esc(e.nom)}</b>
            <span>${e.taches} tâche(s)${e.hors_rdv ? " · hors app RDV" : ""}${e.exclu ? " · exclu par le réglage" : ""}</span></label>` : `
          <label style="margin:0;display:flex;align-items:center;gap:6px;min-width:220px"><input type="checkbox" ${e.absent || (e.sans_tache && !remplacant(e)) ? "" : "checked"}> <b>${esc(e.nom)}</b> <span class="text-muted" style="font-size:11.5px">${e.sans_tache ? (remplacant(e) || auPlafond(e) || e.atelier_jour_entier ? "aucune tâche à son nom" : "aucune tâche à son nom — cochez pour lui en confier") : `${e.taches} tâche(s), ${e.mobiles} déplaçable(s)`}${e.absent ? " · 🏖️ noté absent (congé ou récupération) — cochez s’il travaille quand même, il garde ses tâches et n’en reçoit aucune" : ""}</span></label>
          ${compteurInterventions(e)}
          <span class="text-muted" style="font-size:11.5px">${modeTechnicien(e)}</span>
          <select class="form-control input-xs" style="width:auto;height:26px;padding:0 6px;font-size:12px">
            <option value="magasin">🏬 Départ et retour : Magasin</option>
            <option value="domicile" ${e.domicile ? "" : "disabled"}>🏠 Départ et retour : domicile${e.domicile ? "" : " (non réglé)"}</option>
          </select>
          <span style="font-size:11.5px;white-space:nowrap" title="Départ au plus tôt et retour au plus tard. Sans horaire particulier, le retour est calculé après la dernière visite.">🕘 <input type="time" aria-label="Départ au plus tôt" data-debut value="${esc(e.debut)}" style="height:26px;font-size:12px;width:92px"> → <input type="time" aria-label="Heure limite de retour" data-fin value="${esc(e.fin)}" style="height:26px;font-size:12px;width:92px"></span>
          ${e.alerte_horaire ? `<span class="text-warning" role="alert">⚠ ${esc(e.alerte_horaire)}</span>` : ""}
          <a href="#" data-memoriser="${esc(e.employe)}" data-nom="${esc(e.nom)}" title="Enregistrer ces heures comme horaires habituels de cet employé" style="font-size:11.5px;white-space:nowrap">${e.horaire_propre ? "💾 horaires mémorisés" : "💾 mémoriser"}</a>
          <a href="#" data-regler="${esc(e.employe)}" data-nom="${esc(e.nom)}" style="font-size:11.5px;white-space:nowrap">${e.domicile ? "📍 changer le domicile" : "📍 régler le domicile"}</a>`}
          <a href="#" data-plier style="font-size:11.5px;white-space:nowrap;margin-left:auto" title="Voir les tâches de la journée">▸ tâches</a></div>
          <div data-taches style="display:none;padding:2px 0 6px 28px;border-bottom:1px solid #f1f5f9">${ligneTaches(e.liste || [])}</div>`).join("")}
        ${disponible ? `<div class="text-muted" style="font-size:11.5px;margin-top:4px">🕘 Sans horaire particulier, les visites finissent au plus tard à ${esc(liste.find(e => !horsCalcul(e)).fin_visites)} et le retour est calculé après le rangement (champ de fin vide). Une heure de retour saisie pour ce calcul est stricte. Cliquez sur « 💾 mémoriser » pour conserver les deux horaires. <a href="/app/config-optimisation-tournees" target="_blank">⚙️ Tous les réglages</a>.</div>` : ""}` : `<div class="text-muted" style="font-size:12px">Aucun employé n’a de tâche ce jour-là.</div>`);
      d.fields_dict.employes.$wrapper.find("[data-plier]").on("click", (ev) => {
        ev.preventDefault();
        const $a = $(ev.currentTarget), $bloc = $a.closest("[data-emp]").next("[data-taches]");
        $bloc.toggle();
        $a.text($bloc.is(":visible") ? "▾ tâches" : "▸ tâches");
      });
      d.fields_dict.employes.$wrapper.find("input[data-debut], input[data-fin]").on("change", (ev) => $(ev.currentTarget).attr("data-modifie", "1"));
      d.fields_dict.employes.$wrapper.find("[data-memoriser]").on("click", async (ev) => {
        ev.preventDefault();
        const $row = $(ev.currentTarget).closest("[data-emp]"), emp = $row.attr("data-emp"), nom = $(ev.currentTarget).attr("data-nom");
        const debut = $row.find("input[data-debut]").val(), fin = $row.find("input[data-fin]").val();
        if (!debut || !fin) { frappe.msgprint("Renseignez le début et la fin."); return; }
        await frappe.call({ method: API + "definir_horaires", args: { employe: emp, debut, fin }, freeze: true });
        frappe.show_alert({ message: `Horaires de ${esc(nom)} mémorisés : ${debut} → ${fin}`, indicator: "green" }, 4);
        $(ev.currentTarget).text("💾 horaires mémorisés");
      });
      d.fields_dict.employes.$wrapper.find("[data-regler]").on("click", (ev) => {
        ev.preventDefault();
        const emp = $(ev.currentTarget).attr("data-regler"), nom = $(ev.currentTarget).attr("data-nom");
        frappe.prompt([
          { fieldtype: "HTML", options: `<div class="text-muted" style="font-size:12px;margin-bottom:6px">Ouvrez Google Maps sur le domicile de <b>${esc(nom)}</b> → Partager → copiez le lien, collez-le ici. Vide = il repart du Magasin.</div>` },
          { fieldtype: "Data", fieldname: "lien", label: "Lien Google Maps du domicile" },
        ], async (v) => {
          const r = (await frappe.call({ method: API + "definir_depart", args: { employe: emp, lien: v.lien || "" }, freeze: true })).message;
          frappe.show_alert({ message: r.domicile ? `Domicile de ${esc(nom)} enregistré` : `${esc(nom)} repart du Magasin`, indicator: "green" }, 4);
          await chargerEmployes();
          if (r.domicile) d.fields_dict.employes.$wrapper.find(`[data-emp="${CSS.escape(emp)}"] select`).val("domicile");
          invalider("Point de départ modifié. Relancez le calcul.");
        }, `📍 Domicile de ${nom}`, "Enregistrer");
      });
      } catch (_) {
        if (!ferme && demande === chargementId) d.fields_dict.employes.$wrapper.html('<div class="alert alert-danger">Impossible de charger les employés de cette date. Sélectionnez à nouveau la date pour réessayer.</div>');
      } finally {
        if (demande === chargementId) { chargementEnCours = false; if (!ferme) actualiserBouton(); }
      }
    };
    d.fields_dict.date.$input.on("change", () => {
      invalider("Nouvelle date sélectionnée. Cliquez sur Calculer pour vérifier cette journée.");
      chargementEnCours = true;
      actualiserBouton();
      setTimeout(chargerEmployes, 0);
    });
    ["proche", "fenetre", "depassement"].forEach(nom => d.fields_dict[nom].$input.on("change", () => {
      parametresTouches = true;
      invalider();
    }));
    d.fields_dict.employes.$wrapper.on("change", "input,select", () => invalider());
    d.$wrapper.on("click", "[data-ouvrir-tache]", (ev) => {
      if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button === 1) return;        // nouvel onglet, comme avant
      // Le routeur de Frappe (router.js, sur body) suit sinon le lien /app/… et quitte la page.
      ev.preventDefault();
      ev.stopPropagation();
      ouvrirTache($(ev.currentTarget).attr("data-ouvrir-tache"), () => {
        invalider("Tâche modifiée. Relancez le calcul pour actualiser la proposition.");
        chargerEmployes();
      });
    });
    d.show();
    d.set_value("proche", 1);        // le `default` d'une case à cocher n'est pas appliqué par le dialogue
    // Les valeurs du réglage, pas des constantes : la fenêtre restait à ± 60 quand le réglage disait ± 120 (12/10/2026).
    frappe.call({ method: API + "reglages_calcul" }).then((r) => {
      if (!r.message || ferme || parametresTouches || calculEnCours) return;
      d.set_value("fenetre", r.message.fenetre ?? 60);
      d.set_value("depassement", r.message.depassement);
    }).catch(() => {});
    invalider("Choisissez les employés et les paramètres, puis cliquez sur Calculer.");
    chargerEmployes();
  }

  window.optimiserTournees_ouvrir = ouvrir;

  // ── « 🗺️ Itinéraire » d'une journée TELLE QU'ELLE EST PLANIFIÉE (Ma journée, Générer les BL) ─────────────
  // Même calcul que la fin de l'optimisation (customization_app.tournee_itineraire) : trajets mesurés par Google à leur
  // heure, départ et retour, km, temps de route, retards ; numéros = ordre dans le lien Google Maps ; carte.
  const resumeJournee = (e) => {
    const h = (e && e.horaires) || {};
    if (!h.depart) return "";
    // Il garde la voiture chez lui mais passe par le Magasin matin et soir (22/11/2026). Ce qui compte pour l'entreprise
    // — et pour choisir le véhicule — c'est la tournée de Magasin à Magasin : c'est elle qu'on annonce d'abord, en gras
    // (« montre ça magasin to magasin ici, route et distance »). Le domicile vient ensuite, en plus petit, avec le total.
    if (h.magasin && h.magasin.km != null) {
      const m = h.magasin;
      return `🏬 Magasin <b>${esc(m.depart)}</b> → <b>${esc(m.retour)}</b> · route <b>${duree(m.trajets || 0)}</b> · <b>${m.km} km</b>`
        + (h.retards ? ` · <b style="color:#b91c1c">⚠️ ${h.retards} arrivée(s) en retard</b>` : "")
        + (h.depasse ? ` <b style="color:#b91c1c">(après la fin de journée ${esc(h.fin_journee)})</b>` : "")
        + ` <span class="text-muted">— 🏠 avec le domicile : départ ${esc(h.depart)}, retour ${esc(h.retour)}, ${duree(h.trajets)} et ${h.km} km au total</span>`;
    }
    return `🕘 Départ ${esc(e.depart)} <b>${esc(h.depart)}</b> → retour <b>${esc(h.retour)}</b> · route <b>${duree(h.trajets)}</b> · <b>${h.km} km</b>`
      + (h.retards ? ` · <b style="color:#b91c1c">⚠️ ${h.retards} arrivée(s) en retard</b>` : "")
      + (h.depasse ? ` <b style="color:#b91c1c">(après la fin de journée ${esc(h.fin_journee)})</b>` : "");
  };
  const sourceTemps = (r) => {
    const x = (r && r.recalage) || {};
    return x.source === "google" ? "🚗 trajets mesurés par Google (trafic habituel à l’heure de chaque trajet)"
      : x.source === "mixte" ? "🚗 trajets mesurés par Google, ≈ OSRM corrigé pour les trajets déjà passés ou au-delà du plafond"
      : `≈ trajets estimés sans Google (${esc(x.raison || "")}) : OSRM × ${esc(r.coef)}`;
  };

  async function itineraireJournee(date, employe) {
    const r = (await frappe.call({ method: "customization_app.tournee_itineraire.itineraire_employe", args: { date, employe },
      freeze: true, freeze_message: "Itinéraire : trajets mesurés par Google…" })).message || {};
    const e = (r.employes || [])[0];
    const d = new frappe.ui.Dialog({ title: `🗺️ Itinéraire${e ? " — " + e.nom : ""} — ${frappe.datetime.str_to_user(date)}`, size: "large",
      fields: [{ fieldtype: "HTML", fieldname: "corps" }] });
    let carteIti = null;
    if (!e) {
      d.fields_dict.corps.$wrapper.html(`<div class="text-muted" style="padding:12px">${esc(r.message || "Aucune tâche à conduire ce jour-là.")}
        ${(r.positions_a_verifier || []).length ? `<ul>${r.positions_a_verifier.map(a => `<li>${lienTache(a.tache, esc(a.client || a.tache))}
          ${a.motif ? ` — ${esc(a.motif)}` : ""}
          ${a.adresse ? ` — <a href="/app/address/${encodeURIComponent(a.adresse)}" target="_blank" rel="noopener">Vérifier l’adresse</a>` : ""}</li>`).join("")}</ul>` : ""}</div>`);
      d.show();
      return;
    }
    const it = itineraires(e.depart_point || r.depot, e.apres.arrets), h = e.horaires || {}, coul = COULEURS[0];
    // Passage par le Magasin d'un employé qui part de chez lui (h.magasin) : une ligne avant les étapes, une après.
    const mg = h.magasin, ligneMagasin = (texte) => `<div style="font-size:13px;padding:5px 0;border-bottom:1px solid #f1f5f9;background:#f8fafc">${texte}</div>`;
    const matin = mg ? ligneMagasin(`🏬 <span class="text-muted" style="font-size:11.5px">${mg.source === "google" ? "🚗" : "≈"} ${duree(mg.aller_min || 0)}${mg.aller_km ? ` · ${mg.aller_km} km` : ""} → </span><b>${esc(mg.arrivee)}</b> · <b>Magasin</b>`
      + (mg.sur_place_matin ? ` <span class="text-muted">${mg.sur_place_matin} min sur place, départ ${esc(mg.depart)}</span>` : ` <span class="text-muted">la première tâche s’y passe</span>`)) : "";
    const soir = mg ? ligneMagasin(`🏬 <span class="text-muted" style="font-size:11.5px">${mg.retour_source === "google" ? "🚗" : "≈"} ${duree(mg.retour_trajet || 0)} → </span><b>${esc(mg.retour)}</b> · <b>Magasin</b>`
      + (mg.sur_place_soir ? ` <span class="text-muted">${mg.sur_place_soir} min sur place, départ ${esc(mg.fin)}</span>` : "")) : "";
    const lignes = e.apres.arrets.map((a) => `<div style="font-size:13px;padding:5px 0;border-bottom:1px solid #f1f5f9">
        ${pastille(it.numeros[a.tache], coul)}${a.trajet != null ? `<span class="text-muted" style="font-size:11.5px">${a.trajet_source === "sur place" ? "📍 sur place" : `${a.trajet_source === "google" ? "🚗" : "≈"} ${duree(a.trajet)}${a.trajet_km ? ` · ${a.trajet_km} km` : ""}`} → </span>` : ""}
        <b>${esc(a.debut)}</b>–${esc(a.fin)} · ${lienTache(a.tache, `<b>${esc(nomEtape(a))}</b>`)}${lieuEtape(a)} <span class="text-muted">${esc(a.type)}</span>${positionEstimee(a.position) ? ` <span style="color:#b91c1c;font-size:11px">≈ position approchée</span>` : ""}
        ${a.retard ? `<div style="color:#b91c1c;font-size:11.5px;font-weight:600;margin-left:24px">⚠️ arrivée prévue ${a.retard} min après l’heure du rendez-vous</div>` : ""}</div>`).join("");
    d.fields_dict.corps.$wrapper.html(`
      <div style="font-size:13px;padding:8px 12px;border-radius:8px;background:${h.retards || h.depasse ? "#fef2f2" : "#f0fdf4"}">${resumeJournee(e)}</div>
      <div class="text-muted" style="font-size:11.5px;margin:4px 2px 8px">${sourceTemps(r)} · stationnement ${esc(r.marge)} min + rangement ${esc(r.rangement)} min par arrêt</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:6px">${it.liens.map((l, n) => `<a class="btn btn-sm btn-primary" href="${l.url}" target="_blank" rel="noopener">🗺️ Ouvrir dans Google Maps${it.liens.length > 1 ? ` ${n + 1}/${it.liens.length} (clients ${l.de} à ${l.a})` : ""}</a>`).join("")}</div>
      <div class="text-muted" style="font-size:11.5px;margin-bottom:6px">Dans Google Maps, les clients sont dans l’ordre des numéros ci-dessous (Google les nomme d’après le lieu le plus proche).</div>
      ${matin}${lignes}${soir}
      ${h.retour ? `<div style="font-size:13px;padding:5px 0"><span class="text-muted" style="font-size:11.5px">${h.retour_source === "google" ? "🚗" : "≈"} ${duree(h.retour_trajet || 0)}${mg && mg.rentree_km ? ` · ${mg.rentree_km} km` : ""} → </span><b>${esc(h.retour)}</b> · retour ${esc(e.depart)}</div>` : ""}
      ${(e.hors_itineraire || []).length ? `<div class="text-muted" style="font-size:12px;margin-top:6px">Hors itinéraire : ${e.hors_itineraire.map((x) => `${esc(x.client || x.tache)} (${esc(x.motif)})`).join(" · ")}</div>` : ""}
      <div data-carte-iti style="height:320px;border-radius:10px;margin-top:10px;border:1px solid #e2e8f0"></div>`);
    d.$wrapper.on("click", "[data-ouvrir-tache]", (ev) => {
      if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button === 1) return;
      ev.preventDefault();
      ev.stopPropagation();          // sinon le routeur de Frappe suit le lien /app/… et quitte la page
      ouvrirTache($(ev.currentTarget).attr("data-ouvrir-tache"));
    });
    d.onhide = () => { if (carteIti) { try { carteIti.remove(); } catch (x) { /* déjà retirée */ } carteIti = null; } };
    d.show();
    setTimeout(() => { carteIti = dessinerCarte({ employes: [e], depot: r.depot }, d.$wrapper.find("[data-carte-iti]")[0]); }, 250);
  }

  window.tournees_itineraire = itineraireJournee;
  window.tournees_resume = resumeJournee;

  frappe.realtime.on("envoi_taches_termine", (m) => {
    if (!m || !document.getElementById("btn-optimiser-tournees")) return;
    frappe.show_alert({ message: `📨 Messages clients : ${m.sms_envoyes} SMS, ${m.emails_envoyes} e-mail(s)${m.echecs ? `, ${m.echecs} échec(s)` : ""}${m.simulation ? " (simulés en dev)" : ""} — détail en commentaire sur chaque tâche`, indicator: m.echecs ? "orange" : "green" }, 10);
  });

  function poser_bouton(essais) {
    if (document.getElementById("btn-optimiser-tournees")) return;
    if (!frappe.user.has_role(ROLES)) return;
    const barre = document.querySelector(".fc-header-toolbar .fc-left, .fc-toolbar .fc-left, .fc-toolbar-chunk") || document.querySelector(".fc-toolbar");
    if (!barre) { if ((essais || 0) < 12) setTimeout(() => poser_bouton((essais || 0) + 1), 600); return; }
    const btn = document.createElement("button");
    btn.id = "btn-optimiser-tournees";
    btn.innerHTML = "🗺️ Optimiser";
    btn.title = "Optimiser les tournées des employés du portail RDV pour réduire les trajets";
    btn.style.cssText = "background:#059669;color:#fff;border:none;border-radius:6px;padding:6px 14px;font-weight:700;font-size:13px;cursor:pointer;margin-left:10px;box-shadow:0 1px 3px rgba(0,0,0,.2)";
    btn.onclick = ouvrir;
    const ancre = document.getElementById("btn-ma-journee") || document.getElementById("btn-generer-bl") || document.querySelector(".fc-today-button");
    if (ancre && ancre.parentNode) ancre.parentNode.insertBefore(btn, ancre.nextSibling); else barre.appendChild(btn);
  }

  const _cal = frappe.views.CalendarView && frappe.views.CalendarView.prototype;
  if (_cal && _cal.render) {
    const _render = _cal.render;
    _cal.render = function () {
      const out = _render.apply(this, arguments);
      try { if (this.doctype === "Tache de travail") setTimeout(() => poser_bouton(0), 500); } catch (e) { /* jamais bloquant */ }
      return out;
    };
  }
})();
