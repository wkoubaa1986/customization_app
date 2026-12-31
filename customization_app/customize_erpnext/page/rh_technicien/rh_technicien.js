/**
 * « 🏖️ Mes congés et ma paie » — l'écran RH du technicien sur son téléphone (décision 10/11/2026).
 * Demander un congé (et suivre ses demandes), demander une avance et confirmer l'argent reçu (26/12/2026), ouvrir ses
 * fiches de paie.
 * Tout vient du serveur (customization_app.rh_technicien) ; la barre de navigation de l'écran simplifié reste là.
 */
frappe.pages["rh-technicien"].on_page_load = function (wrapper) {
    const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Mes congés et ma paie"), single_column: true });
    wrapper.rh = new RhTechnicien($(wrapper).find(".layout-main-section"), page);
};
frappe.pages["rh-technicien"].on_page_show = function (wrapper) {
    // Raccourci « Demander un congé » de l'espace HR (24/11/2026) : /app/rh-technicien?demander=1 ouvre la demande
    // dès que la page est chargée.
    // « Demander une avance » (26/12/2026) : ?avance=1, de la même façon.
    const demander = frappe.route_options && frappe.route_options.demander;
    const avance = frappe.route_options && frappe.route_options.avance;
    if (demander || avance) frappe.route_options = null;
    if (wrapper.rh) {
        if (demander) wrapper.rh.ouvrir_demande = true;
        if (avance) wrapper.rh.ouvrir_avance = true;
        wrapper.rh.rafraichir();
    }
};

(function () {
    const API = "customization_app.rh_technicien";
    const esc = (t) => frappe.utils.escape_html(String(t == null ? "" : t));
    const dt = (d) => (d ? frappe.datetime.str_to_user(d) : "");
    const nb = (v) => (v == null ? "—" : (Math.round(v * 10) / 10).toString().replace(".", ","));
    const STATUTS = { Open: ["En attente", "#b45309"], Approved: ["Approuvé", "#15803d"], Rejected: ["Refusé", "#b91c1c"], Cancelled: ["Annulé", "#6b7280"] };
    // Mois et montants en français, quelle que soit la langue du navigateur (« October 2026 », « 1,450.000 د.ت »).
    const MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
    const mois_fr = (iso) => { const [a, m] = String(iso).split("-"); return MOIS[+m - 1] + " " + a; };
    const dinars = (v) => (Math.round((v || 0) * 1000) / 1000).toLocaleString("fr-FR", { minimumFractionDigits: 3, maximumFractionDigits: 3 }) + " DT";
    // Report de l'année passée : son nom complet ne tient pas sur un téléphone.
    const court = (type) => (/^Report\b/.test(type || "") ? __("Report N-1") : type);
    // Un même droit peut servir en plusieurs morceaux : on montre un total par droit.
    const regrouper = (parts) => {
        const m = new Map();
        parts.forEach((p) => m.set(p.leave_type, (m.get(p.leave_type) || 0) + (p.jours == null ? p.total_leave_days : p.jours)));
        return [...m].map(([leave_type, jours]) => ({ leave_type, jours }));
    };
    const partage = (parts) => ((parts || []).some((p) => court(p.leave_type) !== p.leave_type)
        ? regrouper(parts).map((p) => `${nb(p.jours)} ${__("j.")} ${esc(court(p.leave_type))}`).join(" + ") : "");
    const dimanches = (du, au) => {
        let n = 0;
        for (const j = new Date(du + "T12:00:00"), fin = new Date(au + "T12:00:00"); j <= fin && n < 60; j.setDate(j.getDate() + 1)) if (j.getDay() === 0) n++;
        return n;
    };
    const GROUPES = { attente: "En attente", avenir: "À venir", passe: "Passées" };

    function poser_css() {
        if (document.getElementById("rh-css")) return;
        const s = document.createElement("style");
        s.id = "rh-css";
        s.textContent = `
        .rh-bloc { background:#fff; border:1px solid var(--border-color,#e4e8ee); border-radius:14px; padding:12px 14px; margin-bottom:12px; }
        .rh-titre { font-weight:700; font-size:15px; margin-bottom:8px; display:flex; align-items:center; justify-content:space-between; }
        .rh-solde { display:flex; justify-content:space-between; align-items:center; padding:8px 0; border-top:1px solid #f1f3f6; }
        .rh-solde:first-of-type { border-top:none; }
        .rh-solde b { font-size:18px; }
        .rh-ligne { display:flex; justify-content:space-between; align-items:center; gap:8px; padding:10px 0; border-top:1px solid #f1f3f6; }
        .rh-ligne:first-of-type { border-top:none; }
        .rh-pastille { font-size:11.5px; font-weight:700; padding:2px 8px; border-radius:999px; color:#fff; white-space:nowrap; }
        .rh-gros { min-height:48px; font-size:15px; font-weight:700; width:100%; }
        .rh-vide { color:#6b7280; font-size:13px; padding:6px 0; }
        .rh-apercu { background:#f0fdf4; border:1px solid #86efac; border-radius:12px; padding:10px 12px; margin:4px 0 14px; font-size:13.5px; }
        .rh-apercu-non { background:#fef2f2; border-color:#fca5a5; }
        .rh-apercu b { white-space:nowrap; }
        .rh-apercu-non > b { white-space:normal; }
        .rh-apercu-n { font-size:15px; }
        .rh-apercu-pris { margin-top:4px; }
        .rh-apercu-l { display:flex; justify-content:space-between; gap:8px; padding:2px 0; }
        .rh-avance-ok { background:#f0fdfa; border:1px solid #0f766e; border-radius:12px; padding:10px 12px; margin-bottom:10px; }
        @media (max-width:768px) { .rh-bloc { border-radius:12px; } }`;
        document.head.appendChild(s);
    }

    class RhTechnicien {
        constructor($parent, page) {
            poser_css();
            this.page = page;
            this.$el = $('<div class="rh"></div>').appendTo($parent);
            this.apercu = null;      // « Voir comme » : l'employé dont le responsable regarde la page
            // La réponse du gérant s'affiche sans recharger la page.
            ["avance_salaire", "conges_a_valider"].forEach((ev) => frappe.realtime.on(ev, () => { if (frappe.get_route()[0] === "rh-technicien") this.rafraichir(); }));
            this.rafraichir();
        }

        rafraichir() {
            frappe.call({ method: API + ".etat", args: this.apercu ? { employe: this.apercu } : {} }).then((r) => this.peindre(r.message || {}));
        }

        /** Responsable de la paie : « 👁️ Voir comme » un employé — sa page telle qu'il la voit, en lecture seule
         *  (demande du 24/11/2026 : « comment je peux voir ce que les employés voient »). */
        barre_apercu(e) {
            if (!e.employes) return "";
            const options = e.employes.map((x) => `<option value="${esc(x.name)}" ${x.name === this.apercu ? "selected" : ""}>${esc(x.employee_name)}</option>`).join("");
            return `<div class="rh-bloc" style="background:#f8fafc">
                <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                    <b>👁️ ${__("Voir comme")}</b>
                    <select class="form-control input-sm rh-voir" style="max-width:260px">
                        <option value="">${e.sans_employe && !this.apercu ? __("— choisir un employé —") : __("— moi —")}</option>${options}</select>
                </div>
                ${e.apercu ? `<div style="margin-top:8px;font-size:12.5px;color:#92400e">${__("Aperçu en lecture seule : la page telle que la voit {0}. Aucune demande ne peut être faite ni retirée à sa place.", [esc(e.nom)])}</div>` : ""}
            </div>`;
        }

        peindre(e) {
            this.etat = e;
            const peut_demander = !e.apercu && !e.sans_employe;
            // « Demander un congé » aussi en haut de la page, toujours visible (demande du 24/11/2026).
            if (this.page) {
                if (peut_demander) this.page.set_primary_action(__("➕ Demander un congé"), () => this.demander());   // sans icône : sinon, sur téléphone, Frappe n’affiche que « + »
                else this.page.clear_primary_action();
            }
            if (this.ouvrir_demande && peut_demander) {
                this.ouvrir_demande = false;
                setTimeout(() => this.demander(), 0);
            }
            if (this.ouvrir_avance && peut_demander) {
                this.ouvrir_avance = false;
                setTimeout(() => this.demander_avance(), 0);
            }
            const barre = this.barre_apercu(e);
            const lier = () => this.$el.find(".rh-voir").on("change", (ev) => { this.apercu = ev.currentTarget.value || null; this.rafraichir(); });
            if (e.sans_employe) {
                this.$el.html(`${barre}<div class="rh-bloc"><div class="rh-vide">${e.employes
                    ? __("Votre compte n’est lié à aucune fiche employé : choisissez un employé ci-dessus pour voir sa page.")
                    : __("Votre compte n’est lié à aucune fiche employé active : rien à afficher ici.")}</div></div>`);
                lier();
                return;
            }
            const soldes = (e.soldes || []).map((s) => `
                <div class="rh-solde"><span>${esc(s.type)}${s.sans_solde ? ` <span class="text-muted">(${__("sans solde")})</span>` : ""}</span>
                    ${s.sans_solde ? "" : `<span><b>${nb(s.restants)}</b> <span class="text-muted">/ ${nb(s.alloues)} ${__("j.")}${
                        s.en_attente ? ` · ${nb(s.en_attente)} ${__("en attente")}` : ""}</span></span>`}
                </div>`).join("") || `<div class="rh-vide">${__("Aucun droit à congé attribué pour le moment.")}</div>`;
            let groupe_prec = null;
            const demandes = (e.demandes || []).map((d) => {
                const [lib, couleur] = STATUTS[d.status] || [d.status, "#6b7280"];
                const titre = d.groupe && d.groupe !== groupe_prec
                    ? `<div class="text-muted" style="font-size:11.5px;font-weight:700;text-transform:uppercase;margin-top:8px">${__(GROUPES[d.groupe])}</div>` : "";
                groupe_prec = d.groupe;
                return `${titre}<div class="rh-ligne">
                    <div><div><b>${esc(court(d.leave_type))}</b> · ${nb(d.total_leave_days)} ${__("j.")}</div>
                         <div class="text-muted" style="font-size:12px">${dt(d.from_date)}${d.to_date !== d.from_date ? " → " + dt(d.to_date) : ""}${d.half_day ? " · " + __("demi-journée") : ""}</div>${
                         partage(d.parts) ? `<div class="text-muted" style="font-size:12px">${partage(d.parts)}</div>` : ""}</div>
                    <div style="display:flex;gap:6px;align-items:center"><span class="rh-pastille" style="background:${couleur}">${__(lib)}</span>
                        ${d.annulable && !e.apercu ? `<button class="btn btn-xs btn-default rh-annuler" data-name="${esc(d.name)}">✕</button>` : ""}</div>
                </div>`;
            }).join("") || `<div class="rh-vide">${__("Aucune demande.")}</div>`;
            const fiches = (e.fiches || []).map((f) => `
                <a class="rh-ligne" href="${f.pdf}" target="_blank" rel="noopener" style="color:inherit;text-decoration:none">
                    <div><b>${esc(mois_fr(f.start_date))}</b><div class="text-muted" style="font-size:12px">${__("net à payer")} · PDF</div></div>
                    <div><b>${dinars(f.net_pay)}</b> <span class="text-muted">📄</span></div>
                </a>`).join("") || `<div class="rh-vide">${__("Aucune fiche de paie disponible.")}</div>`;
            const avances = this.bloc_avances(e);
            const a_confirmer = (e.avances || []).some((a) => a.statut === "Accordée");
            const feries = (e.feries || []).map((f) => `<span class="text-muted" style="font-size:12px">${dt(f.date)} ${esc(f.libelle)}</span>`).join(" · ");
            this.$el.html(`${barre}${a_confirmer ? avances : ""}
                <div class="rh-bloc">
                    <div class="rh-titre"><span>🏖️ ${__("Mes congés")}</span>${e.approbateur ? `<span class="text-muted" style="font-size:12px;font-weight:400">${__("approuvés par")} ${esc(e.approbateur)}</span>` : ""}</div>
                    ${soldes}
                    ${e.apercu ? "" : `<button class="btn btn-primary rh-gros rh-demander" style="margin-top:10px">➕ ${__("Demander un congé")}</button>`}
                </div>
                ${this.bloc_recup(e)}
                <div class="rh-bloc"><div class="rh-titre"><span>🗂️ ${__("Mes demandes")}</span></div>${demandes}</div>
                ${a_confirmer ? "" : avances}
                <div class="rh-bloc"><div class="rh-titre"><span>💵 ${__("Mes fiches de paie")}</span></div>${fiches}</div>
                ${feries ? `<div class="rh-bloc"><div class="rh-titre"><span>📅 ${__("Prochains jours fériés")}</span></div>${feries}</div>` : ""}`);
            lier();
            this.$el.find(".rh-demander").on("click", () => this.demander());
            this.$el.find(".rh-recup-prendre").on("click", () => this.demander(e.type_recup));
            this.$el.find(".rh-recup-non").on("click", (ev) => this.recup_non_prise($(ev.currentTarget).attr("data-name")));
            this.$el.find(".rh-recup-retirer").on("click", (ev) => this.agir_recup("retirer_annulation", { name: $(ev.currentTarget).attr("data-name") }, __("Demande retirée.")));
            this.$el.find(".rh-annuler").on("click", (ev) => this.annuler($(ev.currentTarget).attr("data-name")));
            this.$el.find(".rh-avance").on("click", () => this.demander_avance());
            this.$el.find(".rh-avance-recue").on("click", (ev) => this.confirmer_avance($(ev.currentTarget).attr("data-name")));
            this.$el.find(".rh-avance-retirer").on("click", (ev) => this.agir_avance("retirer", { name: $(ev.currentTarget).attr("data-name") },
                __("Demande retirée."), __("Retirer cette demande d’avance ?")));
        }

        /** « 🛌 Mes récupérations » : chaque jour passé est pris, sauf si l'employé dit le contraire ; le jour est alors gardé. */
        bloc_recup(e) {
            const r = e.recup || {}, jours = r.jours || [];
            if (!jours.length && !r.gardes) return "";
            const lignes = jours.map((j) => {
                const [lib, couleur] = j.attente ? [__("Annulation demandée"), "#b45309"] : j.passe ? [__("Pris"), "#15803d"] : [__("Prévu"), "#6b7280"];
                const bouton = e.apercu ? "" : j.attente
                    ? `<button class="btn btn-xs btn-default rh-recup-retirer" data-name="${esc(j.name)}" title="${__("Retirer")}">✕</button>`
                    : j.annulable ? `<button class="btn btn-sm btn-default rh-recup-non" data-name="${esc(j.name)}">${j.passe ? __("Je ne l’ai pas pris") : __("Je ne le prends pas")}</button>` : "";
                return `<div class="rh-ligne"><div><b>${dt(j.date)}</b>${j.reponse && !j.attente ? `<div class="text-muted" style="font-size:12px">« ${esc(j.reponse)} »</div>` : ""}</div>
                    <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;justify-content:flex-end"><span class="rh-pastille" style="background:${couleur}">${lib}</span>${bouton}</div></div>`;
            }).join("");
            const garde = r.gardes ? `<div class="rh-avance-ok"><div style="font-size:15px">${__("Jours gardés")} : <b style="font-size:20px">${r.gardes}</b></div>
                ${e.apercu ? "" : `<button class="btn btn-primary rh-gros rh-recup-prendre" style="margin-top:8px">🛌 ${__("Demander un jour gardé")}</button>`}</div>` : "";
            return `<div class="rh-bloc"><div class="rh-titre"><span>🛌 ${__("Mes récupérations")}</span></div>${garde}${lignes}</div>`;
        }

        recup_non_prise(name) {
            const j = ((this.etat.recup || {}).jours || []).find((x) => x.name === name) || {};
            const d = new frappe.ui.Dialog({
                title: __("Récupération du {0}", [dt(j.date)]),
                fields: [{ fieldtype: "HTML", options: `<p>${j.passe ? __("Vous avez travaillé ce jour-là ?") : __("Vous travaillerez ce jour-là ?")} ${__("Après l’accord de votre responsable, le jour est gardé et vous pourrez le demander plus tard.")}</p>` },
                    { fieldtype: "Small Text", fieldname: "motif", label: __("Motif (facultatif)") }],
                primary_action_label: __("Envoyer la demande"),
                primary_action: (v) => this.agir_recup("demander_annulation", { name, motif: v.motif }, __("Demande envoyée : vous serez prévenu de la réponse.")).then(() => d.hide()),
            });
            d.show();
        }

        agir_recup(action, args, message) {
            return frappe.call({ method: "customization_app.recuperation_jours." + action, args, freeze: true }).then(() => {
                frappe.show_alert({ message, indicator: "green" });
                this.rafraichir();
            });
        }

        /** « 💶 Mes avances » : ce que j'ai demandé, ce qu'on m'accorde, et « J'ai reçu l'argent ». */
        bloc_avances(e) {
            const liste = e.avances || [];
            const montant = (v) => (Math.round((v || 0) * 1000) / 1000).toLocaleString("fr-FR", { maximumFractionDigits: 3 }) + " DT";
            const accordee = liste.find((a) => a.statut === "Accordée");
            const en_cours = accordee || liste.find((a) => a.statut === "Demandée");
            const accord = accordee ? `<div class="rh-avance-ok">
                    <div style="font-size:15px">${__("{0} vous accorde", [esc(accordee.valideur)])} <b style="font-size:20px">${montant(accordee.montant)}</b></div>
                    ${accordee.montant !== accordee.montant_demande ? `<div class="text-muted" style="font-size:12.5px">${__("Vous aviez demandé {0}.", [montant(accordee.montant_demande)])}</div>` : ""}
                    ${accordee.reponse ? `<div style="margin-top:4px">« ${esc(accordee.reponse)} »</div>` : ""}
                    ${e.apercu ? "" : `<button class="btn btn-primary rh-gros rh-avance-recue" data-name="${esc(accordee.name)}" style="margin-top:10px">✅ ${__("J’ai reçu l’argent")}</button>`}
                </div>` : "";
            const statut = { "Demandée": [__("En attente"), "#b45309"], "Reçue": [__("Reçue"), "#15803d"], "Refusée": [__("Refusée"), "#b91c1c"] };
            const lignes = liste.filter((a) => a !== accordee).map((a) => {
                const [lib, couleur] = statut[a.statut] || [a.statut, "#6b7280"];
                const detail = [dt(String(a.recue_le || a.creation).slice(0, 10)), a.statut === "Demandée" ? __("réponse de {0}", [esc(a.valideur)]) : "",
                    a.motif ? esc(a.motif) : "", a.statut === "Refusée" && a.reponse ? "« " + esc(a.reponse) + " »" : "",
                    a.par_mois ? (a.reste ? __("{0} par mois sur la fiche · reste {1}", [montant(a.par_mois), montant(a.reste)]) : __("entièrement retirée des fiches")) : "",
                    a.retenue_le ? __("retirée de la fiche de {0}", [esc(mois_fr(a.retenue_le))]) : ""].filter(Boolean).join(" · ");
                return `<div class="rh-ligne"><div><b>${montant(a.statut === "Reçue" ? a.montant : a.montant_demande)}</b>
                        <div class="text-muted" style="font-size:12px">${detail}</div></div>
                    <div style="display:flex;gap:6px;align-items:center"><span class="rh-pastille" style="background:${couleur}">${lib}</span>
                        ${a.statut === "Demandée" && !e.apercu ? `<button class="btn btn-xs btn-default rh-avance-retirer" data-name="${esc(a.name)}" title="${__("Retirer")}">✕</button>` : ""}</div></div>`;
            }).join("");
            return `<div class="rh-bloc"><div class="rh-titre"><span>💶 ${__("Mes avances sur salaire")}</span></div>
                ${accord}${lignes || (accordee ? "" : `<div class="rh-vide">${__("Aucune avance.")}</div>`)}
                ${en_cours || e.apercu ? "" : `<button class="btn btn-default rh-gros rh-avance" style="margin-top:10px">➕ ${__("Demander une avance")}</button>`}</div>`;
        }

        demander_avance() {
            if ((this.etat.avances || []).some((a) => ["Demandée", "Accordée"].includes(a.statut))) {
                frappe.msgprint(__("Vous avez déjà une avance en cours : voyez « Mes avances sur salaire »."));
                return;
            }
            const d = new frappe.ui.Dialog({
                title: __("Demander une avance"),
                fields: [
                    { fieldtype: "Float", fieldname: "montant", label: __("Montant (DT)"), reqd: 1, precision: 3 },
                    { fieldtype: "Small Text", fieldname: "motif", label: __("Motif (facultatif)") },
                ],
                primary_action_label: __("Envoyer la demande"),
                primary_action: (v) => this.agir_avance("demander", v, __("Demande envoyée : vous serez prévenu de la réponse.")).then(() => d.hide()),
            });
            d.show();
        }

        confirmer_avance(name) {
            const a = (this.etat.avances || []).find((x) => x.name === name) || {};
            this.agir_avance("confirmer", { name }, __("Merci, c’est noté."),
                __("Vous avez bien reçu <b>{0}</b> en main propre ?", [dinars(a.montant).replace(",000", "")]));
        }

        agir_avance(action, args, message, question) {
            const faire = () => frappe.call({ method: "customization_app.avance_salaire." + action, args, freeze: true }).then(() => {
                frappe.show_alert({ message, indicator: "green" });
                this.rafraichir();
            });
            return question ? new Promise((ok) => frappe.confirm(question, () => faire().then(ok))) : faire();
        }

        /** La demande (31/12/2026) : les droits sont ceux DU JOUR DEMANDÉ, pas d'aujourd'hui (Salma ne voyait pas son report
         *  pour le 2 janvier), et des vacances prennent d'abord le report N-1. Le serveur calcule, l'écran montre. */
        demander(type) {
            const connus = (this.etat.soldes || []).map((s) => s.type).concat((this.etat.recup || {}).gardes ? [this.etat.type_recup] : []);
            const auj = frappe.datetime.get_today();
            let depart = auj, tour = 0, d = null;
            const arguments_de = (v) => ({ leave_type: v.leave_type, from_date: v.from_date, to_date: v.to_date, half_day: v.half_day ? 1 : 0,
                half_day_date: v.half_day ? (v.half_day_date || v.from_date) : null });
            const envoi = (permis) => d.get_primary_btn().prop("disabled", !permis);
            const peindre = (html) => d.fields_dict.apercu.$wrapper.html(html);
            const calculer = async () => {
                if (!d) return;                                // un champ posé pendant la construction de la fenêtre
                const v = d.get_values(true) || {}, moi = ++tour;
                if (!v.from_date || !v.to_date) { peindre(""); return; }
                envoi(false);
                let a = null;
                try { a = (await frappe.call({ method: API + ".apercu_demande", args: arguments_de(v) })).message; } catch (e) { /* le message du serveur est déjà affiché */ }
                if (moi !== tour) return;                      // une date plus récente est en cours de calcul
                if (!a) { peindre(""); envoi(true); return; }  // sans aperçu, l'envoi reste possible : le serveur vérifie tout
                const types = (a.types || []).map((t) => t.type);
                if (!types.length) { peindre(`<div class="rh-apercu rh-apercu-non">${__("Aucun droit à congé ouvert à cette date : voyez avec votre responsable.")}</div>`); return; }
                const champ = d.fields_dict.leave_type;
                if (JSON.stringify(champ.df.options) !== JSON.stringify(types)) { champ.df.options = types; champ.refresh(); }
                if (!types.includes(v.leave_type)) { d.set_value("leave_type", types[0]); return; }   // recalcule avec ce type
                peindre(RhTechnicien.apercu_html(a, v));
                envoi(!(a.manque > 0));
            };
            d = new frappe.ui.Dialog({
                title: __("Demander un congé"),
                fields: [
                    { fieldtype: "Date", fieldname: "from_date", label: __("Du"), reqd: 1, default: auj, onchange: () => {
                        // « Jusqu'au » suit « Du » tant qu'on ne l'a pas choisi : un seul jour reste un seul jour.
                        if (!d) return;
                        const du = d.get_value("from_date"), au = d.get_value("to_date");
                        const suivre = du && (!au || au === depart || au < du);
                        depart = du || depart;
                        if (suivre && au !== du) d.set_value("to_date", du); else calculer();
                    } },
                    { fieldtype: "Date", fieldname: "to_date", label: __("Jusqu'au"), reqd: 1, default: auj, onchange: () => calculer() },
                    { fieldtype: "Select", fieldname: "leave_type", label: __("Type de congé"), options: connus, default: type || connus[0], reqd: 1, onchange: () => calculer() },
                    { fieldtype: "Check", fieldname: "half_day", label: __("Demi-journée"), onchange: () => calculer() },
                    { fieldtype: "Date", fieldname: "half_day_date", label: __("Date de la demi-journée"), depends_on: "half_day", onchange: () => calculer() },
                    { fieldtype: "HTML", fieldname: "apercu" },
                    { fieldtype: "Small Text", fieldname: "motif", label: __("Motif (facultatif)") },
                ],
                primary_action_label: __("Envoyer la demande"),
                primary_action: (v) => {
                    frappe.call({
                        method: API + ".demander_conge",
                        args: Object.assign(arguments_de(v), { motif: v.motif }),
                        freeze: true,
                        callback: (r) => {
                            d.hide();
                            frappe.show_alert({ message: __("Demande envoyée ({0} jour(s)) : en attente d'approbation.", [nb(r.message.jours)]), indicator: "green" });
                            this.rafraichir();
                        },
                    });
                },
            });
            d.show();
            calculer();
        }

        static apercu_html(a, v) {
            const t = (a.types || []).find((x) => x.type === v.leave_type) || {};
            const droits = (t.detail || []).map((x) => `<div class="rh-apercu-l"><span>${esc(court(x.type))}${
                x.jusqu_au ? ` <span class="text-muted">${__("jusqu’au")} ${dt(x.jusqu_au)}</span>` : ""}</span><b>${nb(x.restants)} ${__("j.")}</b></div>`).join("");
            if (a.manque > 0) return `<div class="rh-apercu rh-apercu-non"><b>${esc(a.message || __("Vos droits ne suffisent pas."))}</b>${droits}</div>`;
            const parts = a.parts || [];
            const dim = dimanches(v.from_date, v.to_date);
            const pris = parts.length && (t.detail || []).length
                ? `<div class="rh-apercu-pris">${__("Seront pris sur")} : ${regrouper(parts).map((p) => `<b>${nb(p.jours)} ${__("j.")}</b> ${esc(court(p.leave_type))}`).join(" + ")}</div>` : "";
            return `<div class="rh-apercu"><div class="rh-apercu-n">${__("Vous demandez")} <b>${nb(a.jours)} ${__("j.")}</b>${
                dim && a.jours > 1 ? ` <span class="text-muted">(${dim > 1 ? __("dont {0} dimanches", [dim]) : __("dont 1 dimanche")})</span>` : ""}</div>${pris}
                ${droits ? `<div class="text-muted" style="font-size:12px;margin-top:6px">${__("Vos droits au")} ${dt(v.from_date)}</div>${droits}` : ""}</div>`;
        }

        annuler(name) {
            frappe.confirm(__("Retirer cette demande ?"), () => {
                frappe.call({ method: API + ".annuler_demande", args: { name }, freeze: true, callback: () => this.rafraichir() });
            });
        }
    }
    window.RhTechnicien = RhTechnicien;
})();
