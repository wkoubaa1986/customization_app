/**
 * « 🗓️ Ma journée » — une FENÊTRE, pas une page (demande 02/09/2026).
 *
 * Le technicien s'en sert sur son TÉLÉPHONE, entre deux interventions : ouvrir
 * un onglet, perdre le calendrier, revenir — c'est trois gestes de trop. La
 * fenêtre s'ouvre par-dessus, se ferme, et le calendrier est toujours là.
 *
 * MOBILE D'ABORD. Sous 768 px, la fenêtre prend tout l'écran, les libellés
 * passent au-dessus des valeurs et les boutons deviennent des cibles de doigt
 * (44 px). Au-dessus, c'est une fenêtre ordinaire.
 *
 * Toute la décision est CÔTÉ SERVEUR (customization_app.planning_employe) :
 * l'écran n'invente ni les droits, ni les règles de clôture, ni la validité
 * d'un bordereau. Il collecte, il affiche, il demande.
 */

frappe.provide("frappe.views");

(function () {
    const LIBELLE = "🗓️ Ma journée";
    const ICONES = {
        "Entretien": "🔧", "Réparation": "🧰", "Installation": "🔨",
        "Livraison": "🚚", "Visite": "👋", "Autre": "☕",
        "Formation": "🎓", "Construction": "🔧", "Prospection": "📞",
    };

    /**
     * Heure fixe = heure promise au client (case « Heure fixe » de la tâche). Où en est-on ? Pure.
     * - tâche clôturée, ou jour autre qu'aujourd'hui (pas d'heure du site) : rien à signaler ;
     * - plus de `avant` minutes devant soi : rien ;
     * - sinon « dans 20 min », puis « maintenant », puis « en retard de 10 min » tant que la tâche est à faire.
     * Renvoie null ou { genre: "proche" | "retard", texte }.
     */
    // mj_heure_fixe_etat:debut
    function mj_heure_fixe_etat(debutMin, maintenantMin, ouverte, avant) {
        if (!ouverte || debutMin === null || debutMin === undefined
            || maintenantMin === null || maintenantMin === undefined) return null;
        const reste = debutMin - maintenantMin;
        if (reste > avant) return null;
        const duree = (n) => (n < 60 ? n + " min" : Math.floor(n / 60) + " h " + String(n % 60).padStart(2, "0"));
        if (reste > 0) return { genre: "proche", texte: "dans " + duree(reste) };
        if (reste === 0) return { genre: "proche", texte: "maintenant" };
        return { genre: "retard", texte: "en retard de " + duree(-reste) };
    }
    // mj_heure_fixe_etat:fin
    window.mj_heure_fixe_etat = mj_heure_fixe_etat;

    function poser_css() {
        if (document.getElementById("mj-css")) return;
        const style = document.createElement("style");
        style.id = "mj-css";
        style.textContent = `
        .mj-bar { display:flex; flex-wrap:wrap; gap:6px; align-items:center;
                  margin-bottom:10px; }
        .mj-bar .form-control { height:34px; font-size:13px; width:auto; min-width:130px; }
        .mj-bar .btn { height:34px; }
        .mj-compte { width:100%; font-size:12.5px; color:var(--text-muted,#6b7280); }
        .mj-carte { border:1px solid var(--border-color,#e4e8ee); border-radius:12px;
                    background:var(--card-bg,#fff); margin-bottom:10px; overflow:hidden; }
        /* Terminée = VERT (demande 02/09/2026). Le gris pâle d'avant se lisait
           comme « désactivée » : on ne voyait pas ce qui était FAIT. */
        .mj-carte.faite { border-color:#86efac; background:#f0fdf4; }
        .mj-carte.faite .mj-tete { border-bottom-color:#bbf7d0; }
        .mj-carte.faite .mj-heure { color:#166534; }
        /* Machine reprise à l'atelier : ni terminée (vert) ni à faire — orange, avec l'état du dossier. */
        .mj-carte.reprise { border-color:#fdba74; background:#fff7ed; }
        .mj-carte.reprise .mj-tete { border-bottom-color:#fed7aa; }
        .mj-carte.reprise .mj-heure { color:#9a3412; }
        .mj-badge.rep { background:#ffedd5; color:#9a3412; }
        /* Le bouton « Machine reprise » : le même orange que la tuile du calendrier (sa demande du 23/11/2026). */
        .mj-actions .btn.mj-btn-reprise, .mj-actions .btn.mj-btn-reprise:focus { background:#ea580c; border-color:#ea580c; color:#fff; }
        .mj-actions .btn.mj-btn-reprise:hover, .mj-actions .btn.mj-btn-reprise:active { background:#c2410c; border-color:#c2410c; color:#fff; }
        /* Nouvelle depuis 8h30 : rouge clair. Heure ou type modifié depuis 8h30 : orange clair. */
        .mj-carte.mj-nouvelle { background:#fef2f2; border-color:#fca5a5; }
        .mj-carte.mj-modifiee { background:#fff7ed; border-color:#fdba74; }
        .mj-alerte { display:flex; flex-wrap:wrap; align-items:center; gap:6px 10px; padding:7px 11px; font-size:12.5px; }
        .mj-alerte.nouvelle { background:#fee2e2; color:#991b1b; }
        .mj-alerte.modifiee { background:#ffedd5; color:#9a3412; }
        .mj-alerte .pastille { font-weight:800; border-radius:999px; padding:2px 10px; background:#fff; }
        .mj-alerte .quand { opacity:.85; }
        /* L'intervention cliquée dans « Mon agenda » : en gris, pour la retrouver d'un coup d'œil. */
        .mj-carte.mj-cible, .mj-carte.faite.mj-cible { background:#e9ecf0; border-color:#6b7280; box-shadow:0 0 0 2px rgba(107,114,128,.35); }
        .mj-carte.mj-cible .mj-tete { border-bottom-color:#cbd0d8; }
        .mj-tete { display:flex; align-items:center; gap:7px; padding:9px 11px;
                   border-bottom:1px solid var(--border-color,#eef1f5); flex-wrap:wrap; }
        .mj-heure { font-weight:700; font-size:15px; }
        /* Heure fixe = heure promise au client (23/11/2026) : pastille pleine bleu foncé, une couleur qu'aucun autre
           état n'utilise ; rouge quand l'heure approche ou est dépassée ; verte une fois la tâche faite. */
        .mj-heure.mj-fixe, .mj-carte.faite .mj-heure.mj-fixe, .mj-carte.reprise .mj-heure.mj-fixe {
            display:inline-flex; align-items:center; flex-wrap:wrap; gap:3px 7px; color:#fff; background:#1e3a8a;
            border-radius:999px; padding:3px 12px; }
        .mj-carte.faite .mj-heure.mj-fixe { background:#166534; }
        .mj-carte.reprise .mj-heure.mj-fixe { background:#9a3412; }
        .mj-heure.mj-fixe.proche, .mj-heure.mj-fixe.retard { background:#dc2626; }
        .mj-fixe-lib { font-size:11px; font-weight:600; opacity:.92; }
        .mj-fixe-etat { font-size:12px; font-weight:800; background:#fff; color:#b91c1c; border-radius:999px; padding:0 8px; }
        .mj-fixe-etat:empty { display:none; }
        /* Le rappel en haut de la journée. */
        .mj-fixes { border:1px solid #1e3a8a; background:#eff6ff; border-radius:12px; padding:9px 12px; margin:0 0 10px; }
        .mj-fixes .t { font-weight:700; color:#1e3a8a; }
        .mj-fixes a { display:inline-block; margin:6px 8px 0 0; padding:5px 12px; border-radius:14px; line-height:1.3;
                      background:#fff; border:1px solid #bfdbfe; color:#1e3a8a; font-size:13px; font-weight:600; text-decoration:none; }
        .mj-fixes a.faite { color:#166534; border-color:#bbf7d0; font-weight:500; }
        .mj-fixes a.proche, .mj-fixes a.retard { background:#dc2626; border-color:#dc2626; color:#fff; }
        .mj-fixes a .e:empty { display:none; }
        .mj-client { font-weight:600; }
        .mj-corps { padding:9px 11px; display:grid; gap:8px; }
        .mj-l { display:flex; gap:8px; align-items:flex-start; font-size:13px; }
        .mj-l .k { color:var(--text-muted,#6b7280); min-width:78px; font-weight:600;
                   font-size:10.5px; text-transform:uppercase; letter-spacing:.3px;
                   padding-top:3px; }
        .mj-badge { display:inline-block; padding:1px 7px; border-radius:999px;
                    font-size:10.5px; font-weight:700; white-space:nowrap; }
        .mj-badge.ok { background:#dcfce7; color:#166534; }
        .mj-badge.ko { background:#fee2e2; color:#b02a37; }
        .mj-badge.att { background:#fef3c7; color:#92400e; }
        .mj-badge.inf { background:#e0f2fe; color:#075985; }
        .mj-badge.mj-bon { background:#dcfce7; color:#14532d; border:1px solid #86efac; font-weight:700; }
        .mj-badge.mj-bon.mj-bon-attente { background:#ffedd5; color:#7c2d12; border-color:#fdba74; }
        /* 🏷 badge Paiement du client (badges_client) : une ligne en tête de carte, lisible sur téléphone */
        .mj-paie { margin:0 0 6px; font-size:12.5px; line-height:1.35; }
        .mj-badge.gris { background:#eef2f7; color:#64748b; }
        .mj-tel { display:inline-block; margin:0 8px 4px 0; font-size:14px;
                  font-weight:600; }
        .mj-hist { font-size:11px; color:var(--text-muted,#6b7280); margin-top:3px; }
        .mj-art { display:flex; gap:8px; align-items:flex-start; padding:3px 0; }
        .mj-art img { width:44px; height:44px; object-fit:cover; border-radius:8px;
                      border:1px solid var(--border-color,#e4e8ee); background:#fff; }
        .mj-art .mj-art-vide { width:44px; height:44px; display:inline-flex;
                      align-items:center; justify-content:center; border-radius:8px;
                      background:var(--bg-light-gray,#f1f5f9); font-size:19px; }
        .mj-conf { font-size:11.5px; color:var(--text-muted,#6b7280); margin-top:1px; }
        .mj-liens { display:flex; gap:12px; flex-wrap:wrap; margin-top:5px;
                    font-size:12px; }
        .mj-ref { font-size:11px; font-family:monospace; opacity:.75; }
        .mj-photos { display:flex; gap:6px; flex-wrap:wrap; }
        .mj-photos img { width:66px; height:66px; object-fit:cover; border-radius:8px;
                         border:1px solid var(--border-color,#e4e8ee); }
        .mj-manque { color:#b02a37; }
        .mj-actions { display:flex; flex-wrap:wrap; gap:6px; padding:9px 11px;
                      border-top:1px solid var(--border-color,#eef1f5);
                      background:var(--bg-light-gray,#f8fafc); }
        .mj-vide { padding:26px; text-align:center; color:var(--text-muted,#6b7280); }
        /* Le doigt, pas la souris. */
        @media (max-width: 767px) {
          .modal.mj-modal .modal-dialog { margin:0; max-width:100%; width:100%; }
          .modal.mj-modal .modal-content { min-height:100vh; border-radius:0; }
          .mj-l { flex-direction:column; gap:2px; }
          .mj-l .k { min-width:0; }
          .mj-actions .btn, .mj-bar .btn { min-height:44px; flex:1 1 46%; }
          .mj-bar .form-control { min-height:44px; flex:1 1 100%; }
          .mj-tel { display:block; font-size:16px; padding:6px 0; }
        }`;
        document.head.appendChild(style);
    }

    class Journee {
        constructor(jour, tache) {
            poser_css();
            this.data = null;
            // Ouverte sur une date (agenda du sous-traitant, 31/10/2026) ou sur aujourd'hui.
            this.jour = (typeof jour === "string" && jour) ? jour : frappe.datetime.get_today();
            // L'intervention cliquée dans l'agenda : sa carte est grisée, et la fenêtre s'y place une fois.
            this.cible = (typeof tache === "string" && tache) ? tache : null;
            this.cible_montree = false;
            this.employe = null;
            this.dialog = new frappe.ui.Dialog({
                title: __("Ma journée"),
                size: "large",
                fields: [{ fieldtype: "HTML", fieldname: "corps" }],
            });
            this.dialog.$wrapper.addClass("mj-modal");
            this.$corps = this.dialog.fields_dict.corps.$wrapper;
            this._bind();
            this.dialog.show();
            this.charger();
            // Heure fixe : la pastille compte les minutes sans recharger la journée.
            this._minuterie = setInterval(() => this._maj_heures_fixes(), 30000);
            this.dialog.$wrapper.on("hidden.bs.modal", () => clearInterval(this._minuterie));
        }

        _bind() {
            const w = this.dialog.$wrapper;
            w.on("change", "[data-jour]", (e) => { this.jour = e.currentTarget.value; this.charger(); });
            w.on("change", "[data-employe]", (e) => { this.employe = e.currentTarget.value; this.charger(); });
            w.on("click", "[data-decaler]", (e) => {
                this.jour = frappe.datetime.add_days(this.jour,
                    parseInt($(e.currentTarget).data("decaler"), 10));
                this.charger();
            });
            w.on("click", "[data-recharger]", () => this.charger());
            // Rappel des heures fixes : un appui descend à la carte.
            w.on("click", "[data-vers-carte]", (e) => {
                e.preventDefault();
                const carte = this.$corps.find(`[data-carte="${$(e.currentTarget).data("vers-carte")}"]`)[0];
                if (carte) carte.scrollIntoView({ behavior: "smooth", block: "start" });
            });
            w.on("click", "[data-caisse]", () => this._caisse());
            // Bordereau de remise photographié au guichet (bank_retenue_sync, bordereaux_relance.js) — 25/11/2026.
            w.on("click", "[data-bordereau-remise]", () => window.brs_bordereau_depot && window.brs_bordereau_depot());
            // Sous-traitant : son stock (page Stock, limitée à SON entrepôt côté serveur).
            w.on("click", "[data-stock]", () => frappe.set_route("stock-entrepots"));
            // Transfert à valider / vérification à traiter : la page Stock ouverte sur la bonne fiche.
            w.on("click", "[data-vers-stock]", (e) => {
                const $b = $(e.currentTarget);
                this._vers_stock({ [$b.attr("data-vers-stock")]: $b.attr("data-nom") });
            });
            w.on("click", "[data-annuler]", (e) => this._annuler($(e.currentTarget).data("annuler")));
            w.on("click", "[data-reprise]", (e) => this._reprise($(e.currentTarget).data("reprise")));
            // Itinéraire de la journée planifiée (optimiser_tournees.js, chargé sur tout le Desk).
            w.on("click", "[data-itineraire]", () => window.tournees_itineraire
                && window.tournees_itineraire(this.jour, (this.data || {}).employe || this.employe).catch(() => {}));
            w.on("click", "[data-prospection]", (e) => {
                this.dialog.hide();
                window.aw_prospection.ouvrir(e.currentTarget.dataset.prospection);
            });
            w.on("click", "[data-appel]", (e) => this._appeler(e.currentTarget));
            w.on("click", "[data-aramex]", (e) => this._aramex(e.currentTarget));
            w.on("click", "[data-generer]", (e) => this._generer(e.currentTarget));
            w.on("click", "[data-manifeste]", () => this._manifeste());
            w.on("click", "[data-bl-aramex]", () => this._pdf_aramex("bl_aramex_pdf"));
            w.on("click", "[data-etiquettes]", () => this._pdf_aramex("etiquettes_aramex_pdf"));
            w.on("click", "[data-bordereau-photo]", (e) =>
                this._photo_bordereau($(e.currentTarget).data("bordereau-photo")));
            w.on("click", "[data-terminer]", (e) => this._terminer(e.currentTarget));
            // 🎓 « Ce que j’ai appris » : le technicien formé le note sur sa ligne (formations.noter_appris).
            w.on("click", "[data-appris]", (e) => this._noter_appris($(e.currentTarget)));
            w.on("click", "[data-fiche]", (e) => {
                e.preventDefault();
                this._fiche($(e.currentTarget).data("fiche"));
            });
        }

        charger() {
            this.$corps.html(`<div class="mj-vide">${__("Chargement…")}</div>`);
            frappe.call({
                method: "customization_app.planning_employe.ma_journee",
                args: { date: this.jour, employe: this.employe },
                callback: (r) => {
                    this.data = r.message || {};
                    // L'heure du SITE (pas celle du téléphone) : on garde l'écart avec l'horloge locale pour avancer seul.
                    const m = this.data.maintenant_min;
                    this.decalage_min = (m === null || m === undefined) ? null : m - this._minutes_locales();
                    this._rendre();
                },
                // ⚠️ ON MONTRE LE MESSAGE DU SERVEUR. Un « indisponible » générique
                // cachait la vraie cause — « aucune fiche employé rattachée » —
                // et laissait chercher un bug qui n'existait pas.
                error: (r) => this.$corps.html(
                    `<div class="mj-vide">${frappe.utils.escape_html(
                        (r && r.message) || __("Journée indisponible."))}</div>`),
            });
        }

        // -------------------------------------------------------------- rendu

        _rendre() {
            const esc = frappe.utils.escape_html;
            const m = this.data;
            const lignes = m.lignes || [];
            const restant = lignes.filter((l) => l.statut === "Open").length;

            const selecteur = (m.supervise && (m.employes || []).length)
                ? `<select class="form-control" data-employe>
                     <option value="">${__("— choisir un employé")}</option>
                     ${(m.employes || []).map((e) =>
                        `<option value="${esc(e.nom)}"${e.nom === m.employe ? " selected" : ""}
                          >${esc(e.libelle || e.nom)}</option>`).join("")}
                   </select>` : "";

            const corps = m.sans_employe
                ? `<div class="mj-vide">${__("Choisissez un employé pour voir sa journée.")}</div>`
                : (lignes.length
                    ? lignes.map((l) => this._carte(l, esc)).join("")
                    : `<div class="mj-vide">${__("Aucune intervention ce jour-là.")}</div>`);

            const transferts = (m.transferts_a_valider || []);
            const bandeau = transferts.length ? `
              <div class="mj-transferts" style="border:1px solid #f59e0b;background:#fffbeb;border-radius:12px;padding:10px 12px;margin:6px 0 10px">
                <div style="font-weight:700;color:#92400e">📥 ${transferts.length} ${__("transfert(s) à valider")}</div>
                ${transferts.map((t) => `<div style="font-size:12.5px;color:#78350f;margin-top:2px">${esc(t.name)} · ${esc(String(t.de || "").replace(/ - [^-]+$/, ""))} → ${esc(String(t.vers || "").replace(/ - [^-]+$/, ""))} · ${t.articles} ${__("article(s)")} · ${esc(t.par)} · ${esc(t.quand)}</div>`).join("")}
                <button type="button" class="btn btn-sm btn-primary" style="margin-top:8px" data-vers-stock="valider" data-nom="${esc(transferts[0].name)}">✅ ${__("Vérifier les quantités et valider")}</button>
              </div>` : "";
            // Vérifications de stock qui attendent SON geste (accepter, recompter, valider) — 24/11/2026.
            const verifs = (m.verifications_a_traiter || []);
            const titre_verif = { accepter: __("à accepter"), recompter: __("à recompter"), valider: __("à valider"), accepter_pour: __("à accepter à sa place") };
            const bouton_verif = { accepter: "🔍 " + __("Voir et accepter"), recompter: "🔁 " + __("Recompter"), valider: "🔍 " + __("Vérifier et valider"), accepter_pour: "🔍 " + __("Voir") };
            const bandeau_verifs = verifs.map((v) => `
              <div class="mj-verifs" style="border:1px solid #dc2626;background:#fef2f2;border-radius:12px;padding:10px 12px;margin:6px 0 10px">
                <div style="font-weight:700;color:#991b1b">🧾 ${__("Vérification")} ${esc(v.libelle)} — ${esc(titre_verif[v.geste] || v.geste)}</div>
                <div style="font-size:12.5px;color:#7f1d1d;margin-top:2px">${esc(v.texte)}</div>
                <button type="button" class="btn btn-sm btn-primary" style="margin-top:8px" data-vers-stock="verif" data-nom="${esc(v.name)}">${bouton_verif[v.geste] || "🔍 " + __("Ouvrir")}</button>
              </div>`).join("");
            // Machines reprises chez un client, pas encore réceptionnées au magasin : sa caisse les attend.
            const machines = (m.machines_a_receptionner || []);
            const bandeau_machines = machines.length ? `
              <div class="mj-machines" style="border:1px solid #ea580c;background:#fff7ed;border-radius:12px;padding:10px 12px;margin:6px 0 10px">
                <div style="font-weight:700;color:#9a3412">🚚 ${machines.length} ${__("machine(s) reprise(s) à réceptionner au magasin")}</div>
                <div style="font-size:12.5px;color:#7c2d12;margin-top:2px">${__("Déposez-la au magasin, collez le post-it et photographiez-la. Votre caisse ne peut pas être comptée avant.")}</div>
                ${machines.map((x) => `<a class="btn btn-sm btn-default" style="margin:8px 6px 0 0" target="_blank"
                    href="/app/reparation-osmoseurs?dossier=${encodeURIComponent(x.machine)}">📷 ${esc(x.machine)} · ${esc(x.client)}</a>`).join("")}
              </div>` : "";
            const cc = m.caisse_collecte || {};
            const bouts_caisse = [];
            if (cc.a_collecter) bouts_caisse.push(`📥 <b>${cc.a_collecter}</b> ${__("caisse(s) à collecter")}`);
            if (cc.passations_a_recevoir) bouts_caisse.push(`🤝 <b>${cc.passations_a_recevoir}</b> ${__("passation(s) à recevoir")}`);
            if (cc.passations_a_remettre) bouts_caisse.push(`🤝 ${__("votre passation est à remettre au responsable")}`);
            (cc.mes_ecarts || []).forEach((e) => bouts_caisse.push(
              `⚠️ ${__("remise contestée")} ${esc(e.caisse)} ${esc(e.date)} : ${__("reçu")} ${e.especes_recues} ${__("au lieu de")} ${e.especes_remises}`));
            (cc.mes_justifs || []).forEach((j) => bouts_caisse.push(
              `📋 ${__("justifications contestées")} ${esc(j.caisse)} ${esc(j.date)} : ${__("à corriger depuis la caisse")}`));
            (cc.mes_passations_ecart || []).forEach((p) => bouts_caisse.push(`⚠️ ${__("passation contestée")} ${esc(p.name)}`));
            const bandeau_caisse = bouts_caisse.length ? `
              <div class="mj-caisse" style="border:1px solid #b45309;background:#fffbeb;border-radius:12px;padding:10px 12px;margin:6px 0 10px">
                <div style="font-weight:700;color:#92400e">💵 ${__("Caisse journalière")}</div>
                ${bouts_caisse.map((b) => `<div style="font-size:12.5px;color:#78350f;margin-top:2px">${b}</div>`).join("")}
                <a class="btn btn-sm btn-primary" style="margin-top:8px" href="/app/caisse-journaliere">${__("Ouvrir la caisse")}</a>
              </div>` : "";
            // Heures fixes : le rappel en haut, pour organiser la tournée autour dès le matin.
            const fixes = m.sans_employe ? [] : lignes.filter((l) => l.heure_fixe && !l.reprise);
            const rappel_fixes = fixes.length ? `
              <div class="mj-fixes">
                <div class="t">🕘 ${fixes.length} ${__("rendez-vous à heure fixe")} — ${__("heure promise au client")}</div>
                ${fixes.map((l) => `<a href="#" data-vers-carte="${esc(l.tache)}" data-fixe-resume="${l.debut_min}"
                    data-ouverte="${l.statut === "Open" ? 1 : 0}" class="${l.statut === "Open" ? "" : "faite"}"
                    >${l.statut === "Open" ? "" : "✓ "}${esc(l.debut)} · ${esc(l.client || "")}<span class="e"></span></a>`).join("")}
              </div>` : "";
            // 🎓 Formations déjà commencées où il n’a pas encore dit ce qu’il a appris (12/12/2026).
            const appris = (m.appris_en_attente || []);
            const bandeau_appris = appris.length ? `
              <div class="mj-appris" style="border:1px solid #7c3aed;background:#f5f3ff;border-radius:12px;padding:10px 12px;margin:6px 0 10px">
                <div style="font-weight:700;color:#5b21b6">🎓 ${__("Dites ce que vous avez appris")}</div>
                ${appris.map((a) => `<div style="font-size:12.5px;color:#4c1d95;margin-top:6px">${esc(a.icone)} ${esc(frappe.datetime.str_to_user(a.date))} · ${esc(a.sujet || a.type)}
                  <button type="button" class="btn btn-xs btn-primary" style="margin-left:6px" data-appris="${esc(a.tache)}" data-sujet="${esc(a.sujet || a.type)}">✍️ ${__("Ce que j’ai appris")}</button></div>`).join("")}
              </div>` : "";
            this.$corps.html(`
              ${bandeau_appris}${bandeau_verifs}${bandeau}${bandeau_machines}${bandeau_caisse}
              <div class="mj-en-main"></div>
              <div class="mj-bar">
                <input type="date" class="form-control" data-jour value="${esc(this.jour)}">
                ${selecteur}
                <button class="btn btn-sm btn-default" data-decaler="-1">◀</button>
                <button class="btn btn-sm btn-default" data-decaler="1">▶</button>
                <button class="btn btn-sm btn-primary" data-recharger>🔄 ${__("Actualiser")}</button>
                <button class="btn btn-sm btn-default" data-caisse>🧾 ${__("Caisse du jour")}</button>
                ${window.brs_bordereau_depot && frappe.model.can_create("BRS Bordereau Remise") ? `
                <button class="btn btn-sm btn-default" data-bordereau-remise
                    title="${__("Au guichet, juste après la remise : la photo du bordereau (chèques, traites, espèces)")}"
                    >🏦 ${__("Bordereau de remise")}</button>` : ""}
                ${m.sous_traitant ? `<button class="btn btn-sm btn-default" data-stock>📦 ${__("Mon stock")}</button>` : ""}
                <button class="btn btn-sm btn-default" data-itineraire title="${__("Le trajet de la journée : départ, chaque client, retour — km et temps de route mesurés par Google")}">🗺️ ${__("Itinéraire")}</button>
                ${m.nb_aramex ? `
                <button class="btn btn-sm btn-default" data-bl-aramex
                    title="${__("Un PDF avec le BL de chaque livraison Aramex du jour")}"
                    >🖨️ ${__("BL Aramex")} (${m.nb_aramex})</button>
                <button class="btn btn-sm btn-default" data-etiquettes
                    title="${__("Un PDF avec l étiquette de chaque colis Aramex du jour")}"
                    >🏷️ ${__("Bordereaux")}</button>
                <button class="btn btn-sm btn-default" data-manifeste
                    title="${__("Sélection des colis à remettre au coursier, livraisons faites pré-cochées")}"
                    >🧾 ${__("Manifeste du jour")}${(m.a_manifester || []).length ? ` (${m.a_manifester.length})` : ""}</button>` : ""}
                <span class="mj-compte">${m.sans_employe ? ""
                    : `<b>${esc(m.employe_nom || "")}</b> · ${lignes.length} ${
                        __("intervention(s)")}, ${restant} ${__("à faire")}`}</span>
              </div>
              ${rappel_fixes}
              ${corps}`);
            // Toujours la session connectée, même si on consulte la tournée d'un collègue.
            window.aw_ma_caisse?.journee(this.$corps.find(".mj-en-main"), this.dialog);
            // « 🔧 À proposer » des clients de la journée, en un appel (historique_client.js).
            if (window.historique_remplir_pieces) window.historique_remplir_pieces(this.$corps);
            this._maj_heures_fixes();
            this._montrer_cible();
        }

        _minutes_locales() {
            const d = new Date();
            return d.getHours() * 60 + d.getMinutes();
        }

        /** Heure fixe : « dans 20 min » / « en retard de 10 min » sur la pastille de la carte et dans le rappel du haut.
         *  Rejoué toutes les 30 secondes ; rien un autre jour qu'aujourd'hui (pas d'heure du site). */
        _maj_heures_fixes() {
            if (!this.$corps || !this.data) return;
            const maintenant = (this.decalage_min === null || this.decalage_min === undefined)
                ? null : this._minutes_locales() + this.decalage_min;
            const avant = this.data.heure_fixe_avant || 30;
            this.$corps.find("[data-fixe], [data-fixe-resume]").each((i, el) => {
                const $el = $(el);
                const debut = parseInt($el.attr("data-fixe") || $el.attr("data-fixe-resume"), 10);
                const etat = mj_heure_fixe_etat(isNaN(debut) ? null : debut, maintenant, $el.attr("data-ouverte") === "1", avant);
                $el.removeClass("proche retard").addClass(etat ? etat.genre : "");
                $el.find(".mj-fixe-etat, .e").text(etat ? ($el.is("[data-fixe-resume]") ? " · " : "") + etat.texte : "");
            });
        }

        /** L'intervention cliquée dans « Mon agenda » : la fenêtre s'y place, UNE fois (un rechargement après
         *  une action ne doit pas faire sauter l'écran) ; sa carte reste grisée tant que la fenêtre est ouverte. */
        _montrer_cible() {
            if (!this.cible || this.cible_montree) return;
            const carte = this.$corps.find(".mj-carte.mj-cible").get(0);
            if (!carte) return;
            this.cible_montree = true;
            // après l'ouverture de la fenêtre et le remplissage des « pièces à proposer », qui déplacent les cartes
            [150, 700].forEach((delai) => setTimeout(() => {
                try { carte.scrollIntoView({ block: "center", behavior: delai > 200 ? "auto" : "smooth" }); } catch (e) { carte.scrollIntoView(); }
            }, delai));
            // Le gris sert à trouver la tâche à l'ouverture : dès qu'il fait défiler lui-même, il s'enlève
            // (demande du 18/11/2026). Écoute posée après le placement automatique, qui est aussi un défilement.
            setTimeout(() => {
                const racine = this.dialog.$wrapper.get(0);
                const oter = () => {
                    ["wheel", "touchmove", "scroll"].forEach((ev) => racine.removeEventListener(ev, oter, true));
                    this.cible = null;
                    this.$corps.find(".mj-carte.mj-cible").removeClass("mj-cible");
                };
                ["wheel", "touchmove", "scroll"].forEach((ev) => racine.addEventListener(ev, oter, { capture: true, passive: true }));
            }, 1500);
        }

        _carte(l, esc) {
            const faite = l.statut !== "Open";
            // Machine reprise à l'atelier (23/11/2026) : l'intervention est fermée sans être faite, la machine suit
            // son dossier dans Réparation osmoseurs — la carte reste dans la journée et dit où en est le dossier.
            const reprise = l.reprise || null;
            const st = reprise ? ["rep", "🔧 " + __("machine reprise")]
                : { "Open": ["att", __("à faire")],
                    "Completed": ["ok", __("terminée")] }[l.statut] || ["gris", l.statut];
            // Créée, confiée ou modifiée le jour même après 8h30 (18/11/2026) : rouge clair « nouvelle tâche à faire »,
            // orange clair avec ce qui a changé. Décidé par le serveur (tache_changement.alerte).
            const al = l.alerte || null;
            const bandeau = al ? `<div class="mj-alerte ${al.genre === "nouvelle" ? "nouvelle" : "modifiee"}">
                <span class="pastille">${al.genre === "nouvelle" ? "🆕" : "✏️"} ${esc(al.texte)}</span>
                ${al.detail ? `<span class="quand">${esc(al.detail)}</span>` : ""}</div>` : "";
            return `<div class="mj-carte ${reprise ? "reprise" : faite ? "faite" : ""} ${al ? "mj-" + (al.genre === "nouvelle" ? "nouvelle" : "modifiee") : ""} ${
                this.cible && this.cible === l.tache ? "mj-cible" : ""}" data-carte="${esc(l.tache)}">
              ${bandeau}
              ${l.paiement?.badge ? `<div class="mj-paie">${window.aw_badges.lignes({paiement: l.paiement}, false, l.client_id, l.client)}</div>` : ""}
              <div class="mj-tete">
                ${l.heure_fixe
                    ? `<span class="mj-heure mj-fixe" data-fixe="${l.debut_min}" data-ouverte="${l.statut === "Open" ? 1 : 0}"
                         title="${__("Heure fixe : cette heure a été promise au client")}">🕘 ${esc(l.debut)}
                         <span class="mj-fixe-lib">${__("heure promise au client")}</span><span class="mj-fixe-etat"></span></span>`
                    : `<span class="mj-heure">${esc(l.debut)}</span>`}
                <span class="mj-badge inf">${ICONES[l.type] || "📌"} ${esc(l.type || "?")}</span>
                <span class="mj-client">${esc(l.client || "")}</span>
                ${l.equipe ? `<span class="mj-badge inf" title="${esc(__("Plusieurs techniciens sur cette intervention : n'importe qui de l'équipe peut la clôturer."))}">🤝 ${
                    l.equipe.moi_chef ? esc(__("avec {0} en renfort", [l.equipe.renforts.join(", ")]))
                                      : esc(__("en renfort avec {0}", [[l.equipe.chef].concat(l.equipe.renforts).join(", ")]))}</span>` : ""}
                ${l.bon && l.bon.attente && !l.bon.deduit ? `<span class="mj-badge mj-bon mj-bon-attente" title="${esc(l.bon.attente)}">🎁 ${esc(__("Bon en attente : dette à régler"))}</span>` : ""}
                ${l.bon && !(l.bon.attente && !l.bon.deduit) ? `<span class="mj-badge mj-bon" title="${esc(__("Bon de réduction {0} : il se déduit tout seul de la main d’œuvre d’entretien, sur la commande.", [l.bon.code]))}">🎁 ${
                    l.bon.deduit ? esc(__("Bon déduit : − {0}", [Number(l.bon.montant || 0).toFixed(3).replace(".", ",")]))
                                 : esc(__("Bon : {0}", [l.bon.reduction]))}</span>` : ""}
                ${window.historique_bouton_html && l.client_id ? window.historique_bouton_html(l.client_id) : ""}
                ${l.secteur ? `<span class="mj-badge gris">📍 ${esc(l.secteur)}</span>` : ""}
                <a href="#" class="mj-ref" data-fiche="${esc(l.tache)}"
                   title="${__("Ouvrir la fiche sans quitter cet écran")}">${esc(l.tache)}</a>
                <span class="mj-badge ${st[0]}" style="margin-left:auto">${esc(st[1])}</span>
              </div>
              <div class="mj-corps">
                ${window.historique_pieces_html && l.client_id ? window.historique_pieces_html(l.client_id) : ""}
                ${["Formation", "Prospection"].includes(l.type) ? "" : this._tel(l, esc)}${this._adresse(l, esc)}${this._articles(l, esc)}
                ${l.note ? `<div class="mj-l"><span class="k">${__("Note")}</span>
                    <span>${esc(l.note)}</span></div>` : ""}
                ${reprise ? `<div class="mj-l"><span class="k">${__("Atelier")}</span><span>
                    <a href="/app/reparation-osmoseurs?dossier=${encodeURIComponent(reprise.dossier)}" target="_blank"><b>${esc(reprise.dossier)}</b></a>
                    · ${esc(reprise.etat || "")}</span></div>` : ""}
                ${l.verification ? `<div class="mj-l"><span class="k">${__("Vérification")}</span><span>
                    <span class="mj-badge att">⏳ ${esc(l.verification.etape || "")}</span>
                    <div class="mj-conf">${__("La tâche passe au vert toute seule quand les deux ont accepté les quantités.")}</div></span></div>` : ""}
                ${this._aramex_bloc(l, esc)}${this._cloture(l, esc)}${this._reglement(l, esc)}
                ${this._appris(l, esc)}
                ${this._photos(l, esc)}
              </div>
              ${faite ? "" : this._actions(l, esc)}
            </div>`;
        }

        _tel(l, esc) {
            if (!(l.telephones || []).length) {
                return `<div class="mj-l"><span class="k">${__("Client")}</span>
                    <span class="mj-manque">${__("aucun numéro au dossier")}</span></div>`;
            }
            // Combien de fois CE numéro a déjà été composé, affiché devant lui :
            // c'est ce qui distingue « on n'a pas encore essayé » de « on a
            // essayé trois fois », et donc décide d'annuler ou de rappeler.
            const compte = {};
            (l.appels || []).forEach((a) => {
                if (a.numero) compte[a.numero] = (compte[a.numero] || 0) + 1;
            });
            const liens = (l.telephones || []).map((t) => {
                const n = compte[t] || 0;
                return `<a class="mj-tel" href="tel:${esc(t)}" data-appel="${esc(t)}"
                   data-tache="${esc(l.tache)}">${n ? `<span class="mj-badge ${
                     n >= 2 ? "att" : "gris"}">${n}×</span> ` : ""}📞 ${esc(t)}</a>`;
            }).join("");
            const hist = (l.appels || []).length
                ? `<div class="mj-hist">${(l.appels || []).slice(0, 3).map((a) =>
                     `${esc(a.quand)} — ${esc(a.texte.replace("📞 Appel ", ""))}`).join("<br>")}</div>`
                : "";
            return `<div class="mj-l"><span class="k">${__("Appeler")}</span>
                <span>${liens}${hist}</span></div>`;
        }

        _adresse(l, esc) {
            if (!l.adresse && !l.google_map) return "";
            // Sans lien enregistré, on en fabrique un : mieux vaut une recherche
            // Maps que rien du tout devant une porte cochère.
            const url = l.google_map || (l.adresse
                ? "https://www.google.com/maps/search/?api=1&query="
                  + encodeURIComponent(l.adresse) : "");
            return `<div class="mj-l"><span class="k">${__("Adresse")}</span><span>
                ${esc(l.adresse || "")}
                ${url ? `<div><a href="${esc(url)}" target="_blank" rel="noopener"
                    >🗺️ ${l.google_map ? __("Ouvrir dans Maps") : __("Chercher dans Maps")}</a></div>`
                  : ""}</span></div>`;
        }

        _articles(l, esc) {
            if (!(l.articles || []).length) return "";
            // La PHOTO d'abord : un osmoseur se reconnaît à son image, pas à son
            // code. Et sous une VARIANTE, sa configuration — sans elle, deux
            // variantes du même modèle sont indiscernables sur l'écran.
            const arts = (l.articles || []).map((a) => `
              <div class="mj-art">
                ${a.image ? `<img src="${esc(a.image)}" alt="" loading="lazy">`
                          : `<span class="mj-art-vide">📦</span>`}
                <div>
                  <div><b>${a.qte}×</b> ${esc(a.article)}</div>
                  ${(a.configuration || []).length
                    ? `<div class="mj-conf">${(a.configuration || []).map((c) =>
                        `${esc(c.attribut)} : <b>${esc(c.valeur)}</b>`).join("<br>")}</div>`
                    : ""}
                </div>
              </div>`).join("");
            const liens = l.commande ? `<div class="mj-liens">
                <a href="/app/sales-order/${encodeURIComponent(l.commande)}"
                   target="_blank">${esc(l.commande)} ↗</a>
                <a href="/api/method/frappe.utils.print_format.download_pdf?doctype=Sales%20Order&name=${
                   encodeURIComponent(l.commande)}" target="_blank" rel="noopener"
                  >📄 ${__("Commande en PDF")}</a></div>` : "";
            return `<div class="mj-l"><span class="k">${__("À poser")}</span>
                <span>${arts}${liens}</span></div>`;
        }

        /** Le bordereau d une LIVRAISON Aramex — et son absence, en ROUGE.
         *
         *  Un colis parti sans bordereau ne se suit plus : ni nous, ni le
         *  client, ni la réclamation. C est la seule chose de cette carte qui
         *  DOIT être faite avant de partir, d où le rouge et non l orange.
         *
         *  Le bloc n apparaît que sur une Livraison : sur une Installation,
         *  l échéancier Aramex est un reste de la création web et ne décrit
         *  rien — le serveur l a déjà neutralisé.
         */
        _aramex_bloc(l, esc) {
            if (!l.aramex) return "";
            const manque = !l.bordereau;
            const colis = l.colis || {};
            return `<div class="mj-l"><span class="k">Aramex</span><span>
                ${manque ? `<span class="mj-badge ko">⚠️ ${__("bordereau manquant")}</span>`
                         : `<span class="mj-badge ok">📦 ${esc(l.bordereau)}</span>`}
                ${l.etiquette ? ` <a href="${esc(l.etiquette)}" target="_blank">📄 ${__("Étiquette")}</a>` : ""}
                ${colis.manifeste ? ` <a href="/manifeste-aramex?manifeste=${encodeURIComponent(colis.manifeste)}"
                      target="_blank">🧾 ${esc(colis.manifeste)}</a>` : ""}
                ${l.creation_api && l.statut === "Open" ? `<div style="margin-top:5px">
                    <button class="btn btn-sm btn-primary" data-generer="${esc(l.tache)}"
                      >🚚 ${__("Générer le bordereau Aramex")}</button>
                    <div class="mj-conf">${
                      __("Demande le bordereau à Aramex pour cette commande : numéro, étiquette PDF et paiement d attente posés d un coup. Ou saisissez un numéro ci-dessous.")
                    }</div></div>` : ""}
                ${l.statut === "Open" ? `<div style="display:flex;gap:5px;margin-top:5px;
                      flex-wrap:wrap">
                    <input type="text" class="form-control" inputmode="numeric"
                      placeholder="${__("N° de bordereau")}" data-champ="${esc(l.tache)}"
                      value="${esc(l.bordereau || "")}">
                    <button class="btn btn-sm btn-default"
                      data-bordereau-photo="${esc(l.tache)}"
                      >📷 ${__("Photo")}</button>
                    <button class="btn btn-sm ${manque ? "btn-danger" : "btn-default"}"
                      data-aramex="${esc(l.tache)}"
                      >${manque ? __("Enregistrer") : __("Vérifier")}</button></div>
                    <div class="mj-conf">${
                      __("Enregistré aussitôt sur la commande. S il y a une photo du bordereau, le numéro y est relu et tout écart est signalé.")
                    }</div>` : ""}
              </span></div>`;
        }

        /** 🎓 Il vient apprendre sur cette tâche : ce qu’il a noté, et le bouton pour le noter ou le corriger.
         *  Visible même une fois la tâche terminée : c’est souvent après qu’il l’écrit. */
        _appris(l, esc) {
            const a = l.apprentissage;
            if (!a) return "";
            return `<div class="mj-l"><span class="k">🎓 ${__("Appris")}</span><span>
                ${a.appris ? `<span>${esc(a.appris)}</span> ` : `<span class="mj-manque">${__("à noter après la séance")}</span> `}
                <button type="button" class="btn btn-xs ${a.appris ? "btn-default" : "btn-primary"}" data-appris="${esc(l.tache)}"
                  data-sujet="${esc(l.note || l.type || "")}" data-texte="${esc(a.appris || "")}"
                  >✍️ ${a.appris ? __("Corriger") : __("Ce que j’ai appris")}</button></span></div>`;
        }

        _noter_appris($b) {
            const tache = $b.attr("data-appris");
            const d = new frappe.ui.Dialog({
                title: __("🎓 Ce que j’ai appris"),
                fields: [
                    { fieldtype: "HTML", fieldname: "sujet",
                      options: `<div class="text-muted small" style="margin-bottom:6px">${frappe.utils.escape_html($b.attr("data-sujet") || "")}</div>` },
                    { fieldtype: "Small Text", fieldname: "texte", reqd: 1, default: $b.attr("data-texte") || "",
                      label: __("En une ou deux phrases : ce que vous savez faire maintenant") },
                ],
                primary_action_label: __("Enregistrer"),
                primary_action: (v) => frappe.call({
                    method: "customization_app.formations.noter_appris",
                    args: { tache, texte: v.texte, employe: (this.data || {}).employe || null },
                    freeze: true,
                    callback: () => {
                        d.hide();
                        frappe.show_alert({ message: __("C’est noté"), indicator: "green" }, 4);
                        this.charger();
                    },
                }),
            });
            d.show();
        }

        /** Ce qu'il reste à faire — dit AVANT que « Terminer » n'échoue. */
        _cloture(l, esc) {
            if (l.statut !== "Open" || l.verification || l.type === "Prospection") return "";
            // Formation : c’est le formateur qui clôt (points abordés) ; le technicien formé note ce qu’il a appris.
            if (l.type === "Formation" && l.apprentissage) return "";
            const e = l.exigences || {};
            // Le VERDICT vient de la fiche (`tache_exigences_completes`) : deux
            // juges pour une même clôture finiraient par se contredire.
            if (typeof tache_exigences_completes === "function"
                    && tache_exigences_completes(e)) {
                return `<div class="mj-l"><span class="k">${__("Clôture")}</span>
                    <span class="mj-badge ok">${__("prête")}</span></div>`;
            }
            const manque = [];
            if (!e.dispense && e.concerne) {
                const min = e.minima || {}, ph = e.photos || {};
                if ((min.avant || 0) > (ph.avant || 0))
                    manque.push(__("{0} photo(s) avant", [(min.avant || 0) - (ph.avant || 0)]));
                if ((min.apres || 0) > (ph.apres || 0))
                    manque.push(__("{0} photo(s) après", [(min.apres || 0) - (ph.apres || 0)]));
                if (e.gmap_requis && !e.gmap) manque.push(__("position GPS"));
            }
            if (e.commande_requise && !e.commande) manque.push(__("commande liée"));
            if (e.rapport_requis && !e.rapport) manque.push(l.type === "Formation" ? __("produit ou points abordés") : __("compte rendu"));
            // Construction : la transformation, faite par celui en renfort (Hedi) — jamais levée par un code.
            if (e.transformation && !e.transformation.ok)
                manque.push(e.transformation.qui
                    ? __("transformation ({0})", [e.transformation.qui]) : __("transformation"));
            return `<div class="mj-l"><span class="k">${__("Clôture")}</span><span>${
                manque.length
                    ? `<span class="mj-manque">${__("Il manque")} : ${manque.map(esc).join(" · ")}</span>`
                    : `<span class="mj-badge ok">${__("prête")}</span>`}</span></div>`;
        }

        /** ⚠️ UN SEUL CHEMIN DE CLÔTURE, celui de la fiche.
         *
         *  J'avais posé ici des boutons « Avant / Après » de mon cru : c'est
         *  faux. Les photos ne se rangent pas en deux tas — chaque type
         *  d'intervention a ses CRÉNEAUX (le compteur d'eau, l'appareil posé,
         *  le bordereau…), et le dialogue de `tache_photos_cloture` les guide
         *  un par un, avec la position GPS, le compte rendu, le code
         *  superviseur et l'état de la commande et du BL.
         *
         *  Refaire ce dialogue en plus petit, c'était garantir qu'un jour
         *  « Ma journée » accepterait une clôture que la fiche refuse.
         */
        /** Le total de la commande et ce qui a DÉJÀ été encaissé, sous la ligne
         *  de clôture (demande 02/09/2026).
         *
         *  C'est la question qui vient juste après « c'est fini » : reste-t-il
         *  quelque chose à encaisser chez ce client ? La poser à l'écran évite
         *  de repartir sans avoir demandé, et de devoir revenir.
         *
         *  Les chiffres viennent de `cloture_tache.exigences` — la même lecture
         *  que le dialogue de la fiche, paiements alloués à la commande OU à
         *  ses factures.
         */
        _reglement(l, esc) {
            const r = l.reglement;
            if (!r) return "";
            const detail = (r.paiements || []).map((p) =>
                `<div class="mj-conf">${esc(p.date)} · ${esc(p.mode || "—")} · <b>${
                    format_currency(p.montant, "TND")}</b></div>`).join("");
            // ⚠️ « PAYÉ » N'EST PAS « ENCAISSÉ ». Une commande peut porter un
            // paiement de mode « Dette non payée » : la pièce existe, l'argent
            // non. Annoncer « soldée » en vert sur 651 DT que personne n'a
            // touchés envoyait le technicien repartir les mains vides.
            // La dette ARAMEX est l'exception : le transporteur encaisse à la
            // remise, il n'y a rien à réclamer sur place.
            let verdict;
            if (r.reste > 0.005) {
                verdict = `<span class="mj-badge ko">${__("reste")} ${
                    format_currency(r.reste, "TND")}</span>`;
            } else if (r.dette > 0.005) {
                verdict = `<span class="mj-badge att">⚠️ ${__("dette non payée")} — ${
                    __("à encaisser")} ${format_currency(r.dette, "TND")}</span>`;
            } else if (r.dette_aramex > 0.005) {
                verdict = `<span class="mj-badge inf">📦 ${
                    __("encaissé par Aramex à la remise")}</span>`;
            } else {
                verdict = `<span class="mj-badge ok">${__("soldée")}</span>`;
            }
            return `<div class="mj-l"><span class="k">${__("Règlement")}</span><span>
                ${__("Total")} <b>${format_currency(r.total, "TND")}</b>
                ${verdict}${detail}</span></div>`;
        }

        /** Les photos prises pendant l'intervention, une fois celle-ci terminée.
         *
         *  C'est la seule preuve visible de ce qui a été fait : les montrer sur
         *  la carte évite d'ouvrir la fiche pour vérifier qu'on a bien
         *  photographié — et de découvrir le lendemain qu'on ne l'avait pas
         *  fait. Un clic agrandit.
         */
        _photos(l, esc) {
            if (l.statut !== "Completed" || !(l.photos || []).length) return "";
            return `<div class="mj-l"><span class="k">${__("Photos")}</span><span>
                <div class="mj-photos">${(l.photos || []).map((u) =>
                  `<a href="${esc(u)}" target="_blank" rel="noopener">
                     <img src="${esc(u)}" alt="" loading="lazy"></a>`).join("")}</div>
              </span></div>`;
        }

        /** Ouvre la page Stock sur un transfert (`valider`) ou une vérification (`verif`). Un simple lien
         *  « /app/stock-entrepots?valider=… » ne faisait RIEN quand la page Stock était déjà affichée derrière la
         *  fenêtre (le routeur de Frappe ignore un lien vers le même chemin) : fenêtre restée ouverte, aucun
         *  transfert ouvert — signalé le 24/11/2026 sur la journée de Radhouan. */
        _vers_stock(opts) {
            this.dialog.hide();
            frappe.route_options = opts;
            const p = frappe.pages["stock-entrepots"];
            if (frappe.get_route()[0] === "stock-entrepots" && p && p.on_page_show) p.on_page_show(p);
            else frappe.set_route("stock-entrepots");
        }

        _actions(l, esc) {
            // Sous-traitant : pas de fiche à ouvrir — il annule l'intervention depuis la carte (31/10/2026).
            const ouvrir = (this.data || {}).sous_traitant
                ? `<button class="btn btn-sm btn-danger" data-annuler="${esc(l.tache)}">❌ ${__("Annuler")}</button>`
                : `<a class="btn btn-sm btn-default" target="_blank"
                 href="/app/tache-de-travail/${encodeURIComponent(l.tache)}"
                >${__("Ouvrir la fiche")}</a>`;
            if (l.type === "Prospection") {
                return `<div class="mj-actions">
                  <button type="button" class="btn btn-primary" data-prospection="${esc(l.tache)}">📞 Ouvrir la liste d’appels</button>
                </div>`;
            }
            // Vérification de stock : pas de clôture à la main — le geste se fait dans Stock › Vérification.
            if (l.verification) {
                return `<div class="mj-actions">
                  ${ouvrir}
                  <button type="button" class="btn btn-sm btn-primary" data-vers-stock="verif" data-nom="${esc(l.verification.verification)}"
                    >🧾 ${__("Ouvrir la vérification")}</button>
                </div>`;
            }
            // Il n'a pas pu finir et repart avec la machine : troisième sortie, à côté de la clôture.
            const reprise = l.reprise_possible
                ? `<button class="btn btn-sm mj-btn-reprise" data-reprise="${esc(l.tache)}"
                     title="${__("Vous ne pouvez pas finir sur place et vous repartez avec la machine : un dossier de réparation est créé")}"
                    >🔧 ${__("Machine reprise")}</button>` : "";
            // Formation suivie comme technicien formé : pas de clôture pour lui (le formateur la fait).
            if (l.type === "Formation" && l.apprentissage) return `<div class="mj-actions">${ouvrir}</div>`;
            return `<div class="mj-actions">
              ${ouvrir}
              ${reprise}
              <button class="btn btn-sm btn-primary" data-terminer="${esc(l.tache)}"
                >✅ ${__("Clôturer")}</button>
            </div>`;
        }

        // ------------------------------------------------------------ actions

        /** La caisse journalière de l'employé affiché, en fenêtre.
         *
         *  Le technicien finit sa tournée et veut voir ce qu'il a encaissé :
         *  l'envoyer sur une autre page lui ferait perdre sa journée. Le
         *  rapport gère déjà ses propres droits — il s'ouvre sur la caisse de
         *  l'utilisateur CONNECTÉ, et seuls ceux qui supervisent peuvent en
         *  choisir une autre. On ne lui ajoute donc aucun pouvoir.
         *
         *  On présélectionne quand même l'employé regardé, pour le superviseur
         *  qui consulte la journée d'un autre : sans cela il ouvrirait la
         *  caisse de tout le monde et devrait re-choisir. La liste du filtre
         *  arrive après un aller-retour serveur, d'où la petite attente — et si
         *  elle n'arrive pas, la page reste simplement sur son défaut.
         */
        _caisse() {
            const nom = (this.data || {}).employe_nom || "";
            frappe.require("/assets/customization_app/js/ouvrir_document.js", () => {
                customization_app.ouvrir_document("Page", "caisse-journaliere", {
                    // ⚠️ LE JOUR DANS LE TITRE. « Aucun encaissement » sans date
                    // se lit comme une panne : on a cherché un bug là où le
                    // technicien n'avait simplement rien encaissé CE jour-là
                    // (02/09/2026 — Jamel Aloui avait 3 101 DT la veille).
                    titre: __("Caisse journalière — {0} · {1}",
                              [nom || __("moi"), frappe.datetime.str_to_user(this.jour)]),
                    url: "/app/caisse-journaliere",
                    au_chargement: (fenetre) =>
                        this._preselectionner_caisse(fenetre, nom, this.jour),
                });
            });
        }

        /** Cale la caisse sur l'employé ET LE JOUR affichés.
         *
         *  ⚠️ LE JOUR COMPTE AUTANT QUE LE NOM. Le rapport s'ouvre sur
         *  aujourd'hui ; en consultant la journée d'hier, on tombait sur
         *  « Aucun encaissement » alors que l'employé avait encaissé 6 029 DT
         *  la veille (constaté 02/09/2026). Ce n'était pas une erreur du
         *  rapport — c'était la mauvaise date, et rien ne le disait.
         */
        _preselectionner_caisse(fenetre, nom, jour) {
            if (!nom && !jour) return;
            let restant = 20;
            const essayer = () => {
                let doc;
                try { doc = fenetre.document; } catch (e) { return; }   // refusé
                const sel = doc.getElementById("rcj-employe");
                const d1 = doc.getElementById("rcj-d1");
                const d2 = doc.getElementById("rcj-d2");
                const pret = sel && (!nom || Array.from(sel.options)
                                              .some((o) => o.value === nom));
                if (pret && d1 && d2) {
                    if (jour) { d1.value = jour; d2.value = jour; }
                    if (nom) { sel.value = nom; }
                    // Un seul `change` : chaque événement relance une requête.
                    sel.dispatchEvent(new fenetre.Event("change", { bubbles: true }));
                    return;
                }
                if (--restant > 0) setTimeout(essayer, 300);
            };
            setTimeout(essayer, 500);
        }

        /** La fiche de la tâche, en fenêtre par-dessus la journée.
         *
         *  On réutilise `customization_app.ouvrir_document` — déjà partagé par
         *  les autres tableaux de bord, et déjà corrigé deux fois (la barre
         *  ENREGISTRER, le bandeau Raven). Une copie ici serait une occasion de
         *  n'en corriger qu'une la prochaine fois.
         */
        _fiche(tache) {
            frappe.require("/assets/customization_app/js/ouvrir_document.js", () => {
                customization_app.ouvrir_document("Tache de travail", tache, {
                    titre: __("Intervention {0}", [tache]),
                    a_la_fermeture: () => this.charger(),
                });
            });
        }

        _ligne(tache) {
            return (this.data.lignes || []).find((x) => x.tache === tache) || {};
        }

        /** Le clic APPELLE, et rien d'autre.
         *
         *  Le lien `tel:` part vers le composeur du téléphone ; on ne
         *  l'intercepte pas. La trace est posée en arrière-plan — demander
         *  « alors, ça a répondu ? » au retour d'appel s'interposait entre le
         *  technicien et son geste (constaté à l'usage 02/09/2026).
         *
         *  Le compteur devant le numéro compte donc les APPELS PASSÉS, pas les
         *  résultats : c'est déjà ce qui distingue « pas encore essayé » de
         *  « essayé trois fois ».
         */
        _appeler(el) {
            const tache = $(el).data("tache");
            const numero = String($(el).data("appel"));
            const ligne = this._ligne(tache);
            (ligne.appels = ligne.appels || []).unshift(
                { numero, quand: frappe.datetime.now_datetime().slice(0, 16),
                  texte: __("Appel au {0}", [numero]) });

            // ⚠️ ON NE REDESSINE PAS LA LISTE ICI. Redessiner pendant le clic
            // remplace le <a> qu'on vient de toucher ; un lien retiré du DOM au
            // milieu de son propre événement empêche le navigateur de suivre le
            // `tel:` — le composeur ne s'ouvrirait pas. On incrémente donc la
            // pastille SUR PLACE, et l'action par défaut suit son cours intacte.
            const n = (ligne.appels || []).filter((a) => a.numero === numero).length;
            const $lien = $(el);
            let $p = $lien.find(".mj-badge").first();
            if (!$p.length) {
                $p = $(`<span class="mj-badge gris"></span> `).prependTo($lien);
            }
            $p.text(n + "×").attr("class", "mj-badge " + (n >= 2 ? "att" : "gris"));

            frappe.call({
                method: "customization_app.planning_employe.tracer_appel",
                args: { tache, numero },
            });
            if (window.flotte_position_capturer) window.flotte_position_capturer("appel", "Tache de travail", tache);
        }

        /** La photo du bordereau, prise DEPUIS le bloc Aramex.
         *
         *  Le numéro ne peut être enregistré qu'une fois la photo prise — c'est
         *  la règle voulue. Mais obliger à passer par le guide de clôture pour
         *  la prendre, puis revenir ici, coupait le geste en deux : le
         *  technicien tient le colis, il photographie et il saisit, dans le
         *  même mouvement.
         *
         *  Elle va dans « photos après », le créneau que la clôture réserve au
         *  bordereau — la même photo sert donc aux deux, et la clôture avance.
         *  Et si un numéro est déjà tapé, la vérification s'enchaîne toute
         *  seule : c'est la suite évidente.
         */
        _photo_bordereau(tache) {
            if (window.flotte_position_capturer) window.flotte_position_capturer("photo", "Tache de travail", tache);
            new frappe.ui.FileUploader({
                doctype: "Tache de travail", docname: tache, folder: "Home/Attachments",
                allow_multiple: false,
                restrictions: { allowed_file_types: ["image/*"] },
                on_success: (file) => frappe.call({
                    method: "customization_app.cloture_tache.enregistrer_photo",
                    args: { tache, champ: "liste_photos_apres", file_url: file.file_url },
                    callback: () => {
                        const $champ = this.dialog.$wrapper.find(`[data-champ="${tache}"]`);
                        const numero = ($champ.val() || "").trim();
                        frappe.show_alert({ message: __("Photo du bordereau enregistrée"),
                                            indicator: "green" }, 3);
                        if (numero) {
                            this._verifier(tache, numero);
                        } else {
                            this.charger();
                        }
                    },
                }),
            });
        }

        _aramex(el) {
            const tache = $(el).data("aramex");
            this._verifier(tache, this.dialog.$wrapper.find(`[data-champ="${tache}"]`).val());
        }

        /** Le bordereau demandé à Aramex (API) pour la commande de la livraison — le MÊME
         *  dialogue que sur la fiche commande (aramex_dialogue.js), avec les méthodes de
         *  Ma journée (le droit se lit sur la tâche, pas sur la commande). */
        _generer(el) {
            const tache = $(el).data("generer");
            const l = ((this.data || {}).lignes || []).find((x) => x.tache === tache) || {};
            if (typeof window.aramex_dialogue_creation !== "function") {
                frappe.msgprint(__("Le dialogue Aramex n est pas chargé — rechargez la page."));
                return;
            }
            window.aramex_dialogue_creation({
                titre: `${l.commande || ""} · ${l.client || ""}`,
                preparer: { method: "customization_app.planning_employe.preparer_bordereau", args: { tache } },
                creer: { method: "customization_app.planning_employe.generer_bordereau", args: { tache } },
                on_success: () => this.charger(),
            });
        }

        /** Le manifeste du jour : l'écran de sélection, les livraisons faites pré-cochées. */
        _manifeste() {
            const pre = ((this.data || {}).a_manifester || []).join(",");
            window.open("/manifeste-aramex" + (pre ? "?preselection=" + encodeURIComponent(pre) : ""), "_blank");
        }

        _pdf_aramex(methode) {
            const q = "date=" + encodeURIComponent(this.jour)
                + (this.employe ? "&employe=" + encodeURIComponent(this.employe) : "");
            window.open("/api/method/customization_app.aramex_journee." + methode + "?" + q, "_blank");
        }

        _verifier(tache, numero) {
            frappe.call({
                method: "customization_app.planning_employe.verifier_bordereau",
                args: { tache, numero },
                freeze: true,
                freeze_message: __("Enregistrement du bordereau…"),
                callback: (r) => {
                    const m = r.message || {};
                    // Le numéro est enregistré dans TOUS les cas : l'avertissement
                    // porte sur la vérification, jamais sur l'enregistrement.
                    if (m.avertissement) {
                        frappe.msgprint({ title: __("Bordereau {0} enregistré", [m.bordereau]),
                                          indicator: "orange", message: m.avertissement });
                    } else {
                        frappe.show_alert({ indicator: "green",
                            message: __("Bordereau {0} enregistré et vérifié sur la photo",
                                        [m.bordereau]) }, 5);
                    }
                    this.charger();
                },
            });
        }

        /** Sous-traitant : annuler SON intervention — même chemin que le bureau (taches_groupe.annuler), avec la
         *  raison de la fiche et un commentaire ; le client n'est pas prévenu d'ici, c'est le bureau qui décide. */
        _annuler(tache) {
            const l = this._ligne(tache);
            frappe.model.with_doctype("Tache de travail", () => {
                const champ = (frappe.get_meta("Tache de travail").fields || []).find((f) => f.fieldname === "raison_annulation");
                const raisons = ((champ && champ.options) || "Autre").split("\n").filter(Boolean);
                const d = new frappe.ui.Dialog({
                    title: __("Annuler l'intervention {0}", [tache]),
                    fields: [
                        { fieldtype: "HTML", fieldname: "qui", options: `<div style="margin-bottom:8px"><b>${frappe.utils.escape_html(l.client || "")}</b> · ${frappe.utils.escape_html(l.type || "")} · ${frappe.utils.escape_html(l.debut || "")}</div>` },
                        { fieldtype: "Select", fieldname: "raison", label: __("Raison"), options: raisons.join("\n"), reqd: 1 },
                        { fieldtype: "Small Text", fieldname: "commentaire", label: __("Commentaire") },
                    ],
                    primary_action_label: __("❌ Annuler l'intervention"),
                    primary_action: (v) => {
                        if (!v.raison) { frappe.msgprint(__("Choisissez la raison.")); return; }
                        frappe.confirm(__("Annuler cette intervention ? Le bureau sera informé par la fiche ; le client n'est pas prévenu d'ici."), () => {
                            frappe.call({
                                method: "customization_app.sous_traitant.annuler_intervention",
                                args: { tache, raison: v.raison, commentaire: v.commentaire || null },
                                freeze: true, freeze_message: __("Annulation…"),
                                callback: () => { d.hide(); frappe.show_alert({ message: __("Intervention annulée."), indicator: "orange" }); this.charger(); },
                            });
                        });
                    },
                });
                d.show();
            });
        }

        /** Le technicien n'a pas pu finir et repart avec la machine (23/11/2026) : le dialogue commun à la fiche de
         *  la tâche (public/js/tache_machine_reprise.js) — une phrase, puis la photo, dont le dépôt fait tout. */
        _reprise(tache) {
            const l = this._ligne(tache) || {};
            if (typeof window.machine_reprise_dialogue !== "function") {
                frappe.msgprint(__("Le dialogue de reprise n est pas chargé — rechargez la page."));
                return;
            }
            window.machine_reprise_dialogue({ tache, client: l.client, type: l.type, debut: l.debut, apres: () => this.charger() });
        }

        _terminer(el) {
            const tache = $(el).data("terminer");
            // Sous-traitant : clôture mobile — articles de son stock + règlement + photos
            // (cloture_sous_traitant.js), qui crée la commande, le BL et ferme la tâche.
            if ((this.data || {}).sous_traitant && typeof window.cloture_sous_traitant === "function") {
                window.cloture_sous_traitant(tache, () => this.charger());
                return;
            }
            if (typeof tache_dialogue_cloture !== "function") {
                frappe.msgprint(__("Le guide de clôture n est pas chargé — rechargez la page."));
                return;
            }
            frappe.call({
                method: "customization_app.cloture_tache.exigences",
                args: { tache },
                callback: (r) => tache_dialogue_cloture(this._facade(tache), r.message || {}),
            });
        }

        /** Ce que le dialogue de la fiche attend d un formulaire — rien de plus.
         *
         *  Il n utilise que `docname`, `doctype`, `doc.name`, `reload_doc`, et
         *  le couple `set_value("status","Completed")` + `save()`. La façade
         *  redirige ce couple vers `planning_employe.cloturer`, qui fait le
         *  MÊME enregistrement : les contrôles serveur s appliquent donc à
         *  l identique, sans que la fenêtre ait à charger le formulaire. */
        _facade(tache) {
            const moi = this;
            const attente = {};
            return {
                doctype: "Tache de travail",
                docname: tache,
                doc: { name: tache },
                // Le dialogue de clôture ENCHAÎNE sur le rechargement (`reload_doc().then(…)`) : il lui faut une
                // promesse, comme celle d'un vrai formulaire. Sans elle l'enchaînement cassait en silence et la
                // tâche restait ouverte (constaté le 18/11/2026 sur une tâche « Autre » : rapport saisi, rien ne
                // se passait).
                reload_doc: () => Promise.resolve(moi.charger()),
                set_value: (champ, valeur) => { attente[champ] = valeur; },
                save: () => {
                    if (window.flotte_position_capturer) window.flotte_position_capturer("clôture", "Tache de travail", tache);
                    return frappe.call({
                    method: "customization_app.planning_employe.cloturer",
                    args: { tache, rapport_visite: attente.rapport_visite || null },
                    freeze: true,
                    callback: () => {
                        frappe.show_alert({ message: __("Intervention terminée"),
                                            indicator: "green" }, 4);
                        moi.charger();
                    },
                });
                },
            };
        }
    }

    // Ouvrable depuis n'importe où (bouton de liste, calendrier, fiche).
    // `tache` (facultatif) : l'intervention sur laquelle centrer la fenêtre — clic dans « Mon agenda » (18/11/2026).
    window.maJournee_ouvrir = (jour, tache) => new Journee(jour, tache);

    /* ── Le bouton, sur la liste ET le calendrier des tâches ─────────────────
     * ⚠️ PAR LE PROTOTYPE, PAS PAR `frappe.listview_settings` : d'autres
     * fichiers réassignent cet objet en entier et sont concaténés après le
     * nôtre — la déclaration serait silencieusement écrasée. Même raison que
     * `sales_order_rdv.js`. */
    const _after_render = frappe.views.ListView.prototype.after_render;
    frappe.views.ListView.prototype.after_render = function () {
        _after_render.apply(this, arguments);
        if (this.doctype !== "Tache de travail" || this._mj_bouton) return;
        try {
            this._mj_bouton = true;
            this.page.add_inner_button(__(LIBELLE), window.maJournee_ouvrir);
            if (window.aw_prospection?.responsable()) {
                this.page.add_inner_button("📞 Prospection", () => window.aw_prospection.preparer());
            }
        } catch (e) {
            this._mj_bouton = false;
            console.error("Bouton Ma journée :", e);
        }
    };

    /* ⚠️ SUR LE CALENDRIER, UN VRAI BOUTON DANS LA BARRE — PAS UN BOUTON FRAPPE.
     *
     * `add_inner_button` replie ses boutons dans un menu dès que l'écran est
     * étroit : sur téléphone, « Ma journée » était simplement INVISIBLE (essai
     * du 02/09/2026). Or c'est là qu'il sert le plus.
     *
     * « 🚚 Générer BL » règle le problème depuis longtemps en s'injectant dans
     * la barre d'outils du calendrier, à côté d'« Aujourd'hui ». On se place au
     * même endroit, par le même moyen — le calendrier est le seul écran dont la
     * barre reste entière sur un petit écran.
     *
     * Pas d'exclusion d'utilisateur ici, contrairement à Générer BL : chacun
     * ouvre SA journée, y compris le partenaire. */
    function poser_bouton_calendrier(essais) {
        if (document.getElementById("btn-ma-journee")) return;
        const barre = document.querySelector(
            ".fc-header-toolbar .fc-left, .fc-toolbar .fc-left, .fc-toolbar-chunk")
            || document.querySelector(".fc-toolbar");
        if (!barre) {
            if ((essais || 0) < 12) setTimeout(() => poser_bouton_calendrier((essais || 0) + 1), 600);
            return;
        }
        const btn = document.createElement("button");
        btn.id = "btn-ma-journee";
        btn.innerHTML = LIBELLE;
        btn.style.cssText = "background:#2490ef;color:#fff;border:none;border-radius:6px;"
            + "padding:6px 14px;font-weight:700;font-size:13px;cursor:pointer;"
            + "margin-left:10px;box-shadow:0 1px 3px rgba(0,0,0,.2)";
        btn.onclick = window.maJournee_ouvrir;
        const bl = document.getElementById("btn-generer-bl");
        const aujourdhui = document.querySelector(".fc-today-button");
        // Juste après « Générer BL » quand il est là, sinon après « Aujourd'hui ».
        const ancre = bl || aujourdhui;
        if (ancre && ancre.parentNode) ancre.parentNode.insertBefore(btn, ancre.nextSibling);
        else barre.appendChild(btn);
        if (window.aw_prospection?.responsable()) {
            const prospection = document.createElement("button");
            prospection.type = "button";
            prospection.className = "btn btn-default btn-sm";
            prospection.textContent = "📞 Prospection";
            prospection.onclick = () => window.aw_prospection.preparer();
            btn.after(prospection);
        }
    }

    const _cal = frappe.views.CalendarView && frappe.views.CalendarView.prototype;
    if (_cal && _cal.render) {
        const _render = _cal.render;
        _cal.render = function () {
            const out = _render.apply(this, arguments);
            try {
                if (this.doctype === "Tache de travail") {
                    // Un peu après « Générer BL » (150 ms) pour se ranger à sa droite.
                    setTimeout(() => poser_bouton_calendrier(0), 300);
                }
            } catch (e) { /* le calendrier n'est pas encore là */ }
            return out;
        };
    }
})();
