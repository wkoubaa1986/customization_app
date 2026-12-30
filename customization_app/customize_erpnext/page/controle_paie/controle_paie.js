/**
 * « 🧾 Contrôle de la paie » — le mois en un coup d'œil, pour le responsable de la paie (demande du 24/11/2026).
 * Une ligne par employé : brouillon / validée, jours, brut, retenues, net à payer ; le PDF ; sur un brouillon,
 * absences, prime exceptionnelle et avance. Ce qui manque pour qu'un employé ait ses fiches. Tout vient de
 * customization_app.paie (rôle « Responsable paie »).
 * « 💶 Avances sur salaire » (26/12/2026, customization_app.avance_salaire) : le gérant accorde ou refuse, l'employé
 * confirme l'argent reçu, la direction seule décide si l'avance va sur la fiche de paie.
 */
frappe.pages["controle-paie"].on_page_load = function (wrapper) {
    frappe.ui.make_app_page({ parent: wrapper, title: __("Contrôle de la paie"), single_column: true });
    wrapper.cp = new ControlePaie($(wrapper).find(".layout-main-section"));
};
frappe.pages["controle-paie"].on_page_show = function (wrapper) {
    if (wrapper.cp) wrapper.cp.charger();
};

(function () {
    const API = "customization_app.paie";
    const FORMAT = "Aqua World Fiche de paie";
    const esc = (t) => frappe.utils.escape_html(String(t == null ? "" : t));
    const dt = (v) => (v || v === 0 ? (Math.round(v * 1000) / 1000).toLocaleString("fr-FR", { minimumFractionDigits: 3, maximumFractionDigits: 3 }) : "—");
    const court = (v) => (Math.round((v || 0) * 1000) / 1000).toLocaleString("fr-FR", { maximumFractionDigits: 3 });
    const jr = (v) => String(Math.round((v || 0) * 100) / 100).replace(".", ",");
    const MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
    const lib_mois = (iso) => { const [a, m] = iso.split("-"); return MOIS[+m - 1] + " " + a; };
    const pdf = (fiche) => "/api/method/frappe.utils.print_format.download_pdf?doctype=Salary%20Slip&name="
        + encodeURIComponent(fiche) + "&format=" + encodeURIComponent(FORMAT);

    function poser_css() {
        if (document.getElementById("cp-css")) return;
        const s = document.createElement("style");
        s.id = "cp-css";
        s.textContent = `
        .cp-bloc { background:#fff; border:1px solid var(--border-color,#e4e8ee); border-radius:14px; padding:12px 14px; margin-bottom:12px; }
        .cp-titre { font-weight:700; font-size:15px; margin-bottom:8px; }
        .cp-nav { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:12px; }
        .cp-nav select { max-width:220px; }
        .cp-bandeau { border-radius:12px; padding:10px 12px; margin-bottom:12px; font-size:13.5px; display:flex; gap:10px; align-items:center; justify-content:space-between; flex-wrap:wrap; }
        .cp-bandeau.att { background:#fffbeb; border:1px solid #f59e0b; color:#78350f; }
        .cp-bandeau.ok { background:#f0fdf4; border:1px solid #22c55e; color:#14532d; }
        .cp-totaux { display:grid; grid-template-columns:repeat(auto-fit,minmax(120px,1fr)); gap:8px; }
        .cp-totaux div { background:#f8fafc; border-radius:10px; padding:8px 10px; }
        .cp-totaux small { display:block; color:#6b7280; font-size:11.5px; }
        .cp-totaux b { font-size:15px; }
        .cp-table { width:100%; border-collapse:collapse; font-size:13px; }
        .cp-table th { text-align:left; color:#6b7280; font-weight:600; font-size:11.5px; padding:6px 6px; border-bottom:1px solid #e5e7eb; }
        .cp-table td { padding:8px 6px; border-bottom:1px solid #f1f3f6; vertical-align:middle; }
        .cp-table .n { text-align:right; white-space:nowrap; }
        .cp-virement { font-weight:600; overflow-wrap:anywhere; }
        .cp-pastille { font-size:11px; font-weight:700; padding:2px 8px; border-radius:999px; color:#fff; white-space:nowrap; }
        .cp-actions { white-space:nowrap; text-align:right; }
        .cp-actions .btn { margin-left:4px; }
        .cp-petit { color:#6b7280; font-size:12px; }
        .cp-av { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; padding:9px 0; border-top:1px solid #f1f3f6; }
        .cp-av > div:first-child { flex:1 1 220px; }
        .cp-av .btn { margin-left:4px; }
        .cp-sous { font-size:11.5px; font-weight:700; text-transform:uppercase; color:#6b7280; margin-top:10px; }
        .cp-manque { padding:6px 0; border-top:1px solid #f1f3f6; }
        .cp-manque:first-of-type { border-top:none; }
        .cp-ret { display:flex; gap:6px; margin-bottom:6px; }
        .cp-ret-motif { flex:1 1 auto; min-width:0; }
        .cp-ret .cp-ret-montant { flex:0 0 96px; width:96px; text-align:right; }
        .cp-ret-bas { display:flex; justify-content:space-between; align-items:center; margin:2px 0 6px; }
        @media (max-width:768px) {
            .cp-table, .cp-table tbody { display:block; }
            .cp-table thead { display:none; }
            .cp-table tr { display:block; border-bottom:1px solid #e5e7eb; padding:6px 0; }
            .cp-table td { display:flex; flex-wrap:wrap; gap:4px 8px; justify-content:space-between; border:none; padding:3px 2px; }
            .cp-table .cp-virement { flex:1 1 155px; text-align:right; }
            .cp-table td[data-l]::before { content:attr(data-l); color:#6b7280; font-size:12px; }
            .cp-actions { text-align:left; }
        }`;
        document.head.appendChild(s);
    }

    class ControlePaie {
        constructor($parent) {
            poser_css();
            this.mois = null;
            frappe.realtime.on("avance_salaire", () => { if (frappe.get_route()[0] === "controle-paie") this.charger(); });
            this.$el = $('<div class="cp"></div>').appendTo($parent);
            this.charger();
        }

        charger() {
            frappe.call({ method: API + ".controle", args: { mois: this.mois } }).then((r) => this.peindre(r.message || {}));
        }

        peindre(c) {
            this.c = c;
            this.mois = c.mois;
            const i = (c.mois_possibles || []).indexOf(c.mois);
            const options = (c.mois_possibles || []).slice().reverse().map((m) =>
                `<option value="${m}" ${m === c.mois ? "selected" : ""}>${esc(lib_mois(m))}</option>`).join("");
            const reste = frappe.datetime.get_day_diff(c.validation_le, frappe.datetime.get_today());
            const bandeau = c.brouillons
                ? `<div class="cp-bandeau att"><span>📝 <b>${c.brouillons}</b> ${__("fiche(s) en brouillon")} — ${__("validation automatique le")}
                     <b>${esc(frappe.datetime.str_to_user(c.validation_le))}</b>${reste > 0 ? ` (${__("dans")} ${reste} ${__("jour(s)")})` : ""}.
                     ${__("Modifiables jusque-là")} (✏️).</span>
                   <button class="btn btn-sm btn-primary cp-valider">✅ ${__("Valider maintenant")}</button></div>`
                : c.validees
                    ? `<div class="cp-bandeau ok"><span>✅ ${c.validees} ${__("fiche(s) validée(s)")} — ${__("chaque employé voit la sienne dans « Mes congés et ma paie »")}.</span></div>`
                    : "";
            const t = c.totaux || {};
            const avec_retenue = (c.lignes || []).some((l) => l.retenue);     // la colonne n'existe que si elle sert
            const lignes = (c.lignes || []).map((l) => {
                const statut = !l.fiche ? [__("Pas encore de fiche"), "#9ca3af"] : l.docstatus === 1 ? [__("Validée"), "#15803d"] : [__("Brouillon"), "#b45309"];
                // L'avance a sa colonne : mêlée aux retenues, celle de Badis (CIVP, sans impôt) passait pour un impôt (26/12/2026).
                const retenues = (l.cnss || 0) + (l.irpp || 0) + (l.css || 0);
                const details = l.fiche ? [l.absences ? `${jr(l.absences)} ${__("j. d’absence")}` : "", l.prime ? `${__("prime")} ${dt(l.prime)}` : "",
                    ...(l.retenues || []).map((r) => `${r.motif} ${dt(r.montant)}`)].filter(Boolean).join(" · ") : "";
                return `<tr>
                    <td><b>${esc(l.nom)}</b> <span class="cp-petit">${esc(l.profil)}${l.parti ? " · " + __("parti") : ""}</span>
                        ${details ? `<div class="cp-petit">${esc(details)}</div>` : ""}</td>
                    <td class="n" data-l="${__("Jours")}">${l.fiche ? jr(l.jours) : "—"}</td>
                    <td class="n" data-l="${__("Brut")}">${l.fiche ? dt(l.brut) : "—"}</td>
                    <td class="n" data-l="${__("CNSS et impôts")}" title="CNSS ${dt(l.cnss)} · IRPP ${dt(l.irpp)} · CSS ${dt(l.css)}">${l.fiche ? (retenues ? dt(retenues) : __("aucun")) : "—"}</td>
                    <td class="n" data-l="${__("Avance")}">${l.avance ? dt(l.avance) : "—"}</td>
                    ${avec_retenue ? `<td class="n" data-l="${__("Autre retenue")}">${l.retenue ? dt(l.retenue) : "—"}</td>` : ""}
                    <td class="n" data-l="${__("Net à payer")}"><b>${l.fiche ? dt(l.a_payer) : "—"}</b></td>
                    <td data-l="${__("Virement")}"><span class="cp-virement">${esc(l.virement || "—")}</span></td>
                    <td data-l="${__("Statut")}"><span class="cp-pastille" style="background:${statut[1]}">${statut[0]}</span></td>
                    <td class="cp-actions">${l.fiche ? `
                        <a class="btn btn-xs btn-default" href="${pdf(l.fiche)}" target="_blank" rel="noopener" title="${__("PDF")}">📄</a>
                        ${l.docstatus === 0 ? `<button class="btn btn-xs btn-default cp-modifier" data-fiche="${esc(l.fiche)}" title="${__("Absences, prime, avance, autre retenue")}">✏️</button>` : ""}
                        <a class="btn btn-xs btn-default" href="/app/salary-slip/${encodeURIComponent(l.fiche)}" title="${__("Ouvrir la fiche")}">↗</a>` : ""}</td>
                </tr>`;
            }).join("");
            const a_param = (c.a_parametrer || []).map((p) => `<div class="cp-manque">
                    <a href="/app/employee/${encodeURIComponent(p.employe)}"><b>${esc(p.nom)}</b></a> <span class="cp-petit">${esc(p.profil)}</span>
                    <div class="cp-petit">${__("À remplir dans l’onglet « Paie »")} : ${esc(p.manque.join(", "))}</div></div>`).join("");
            const sans = (c.sans_contrat || []).map((s) => `<a href="/app/employee/${encodeURIComponent(s.employe)}">${esc(s.nom)}</a>`).join(", ");
            this.$el.html(`
                <div class="cp-nav">
                    <button class="btn btn-sm btn-default cp-prec" ${i <= 0 ? "disabled" : ""}>◀</button>
                    <select class="form-control input-sm cp-mois">${options}</select>
                    <button class="btn btn-sm btn-default cp-suiv" ${i < 0 || i >= (c.mois_possibles || []).length - 1 ? "disabled" : ""}>▶</button>
                    <button class="btn btn-sm btn-default cp-recalculer" style="margin-left:auto">🔄 ${__("Recalculer maintenant")}</button>
                </div>
                ${this.bloc_avances(c.avances || {})}
                ${bandeau}
                <div class="cp-bloc"><div class="cp-titre">${esc(c.libelle)}</div>
                    <div class="cp-totaux">
                        <div><small>${__("Brut")}</small><b>${dt(t.brut)}</b></div>
                        <div><small>CNSS</small><b>${dt(t.cnss)}</b></div>
                        <div><small>IRPP</small><b>${dt(t.irpp)}</b></div>
                        <div><small>CSS</small><b>${dt(t.css)}</b></div>
                        <div><small>${__("Net à payer (virements)")}</small><b>${dt(t.a_payer)}</b></div>
                    </div></div>
                <div class="cp-bloc"><div class="cp-titre">👥 ${__("Fiches du mois")}</div>
                    ${lignes ? `<table class="cp-table"><thead><tr><th>${__("Employé")}</th><th class="n">${__("Jours")}</th><th class="n">${__("Brut")}</th>
                        <th class="n">${__("CNSS et impôts")}</th><th class="n">${__("Avance")}</th>${avec_retenue ? `<th class="n">${__("Autre retenue")}</th>` : ""}<th class="n">${__("Net à payer")}</th><th>${__("Virement")}</th><th>${__("Statut")}</th><th></th></tr></thead><tbody>${lignes}</tbody></table>`
                        : `<div class="cp-petit">${__("Aucun employé paramétré pour ce mois.")}</div>`}</div>
                ${a_param ? `<div class="cp-bloc"><div class="cp-titre">⚙️ ${__("À compléter pour avoir des fiches")}</div>${a_param}</div>` : ""}
                ${sans ? `<div class="cp-bloc"><div class="cp-titre" style="font-size:13px">${__("Sans contrat de paie (aucune fiche)")}</div><div class="cp-petit">${sans}</div></div>` : ""}
                <div class="cp-petit" style="margin-bottom:12px">${__("Contrat, date de début, salaire, matricule, N° CNSS : fiche Employé, onglet « Paie ». Une fiche validée ne se modifie plus ; elle s’annule depuis la fiche (↗).")}</div>`);
            const aller = (m) => { if (m) { this.mois = m; this.charger(); } };
            const liste = c.mois_possibles || [];
            this.$el.find(".cp-mois").on("change", (e) => aller(e.currentTarget.value));
            this.$el.find(".cp-prec").on("click", () => aller(liste[i - 1]));
            this.$el.find(".cp-suiv").on("click", () => aller(liste[i + 1]));
            this.$el.find(".cp-recalculer").on("click", () => this.recalculer());
            this.$el.find(".cp-valider").on("click", () => this.valider());
            this.$el.find(".cp-modifier").on("click", (e) => this.modifier($(e.currentTarget).attr("data-fiche")));
            this.$el.find("[data-av]").on("click", (e) => {
                const $b = $(e.currentTarget);
                this["avance_" + $b.attr("data-av")]($b.attr("data-name"));
            });
        }

        // ── Avances sur salaire ────────────────────────────────────────────────────────────────────────────────────

        bloc_avances(v) {
            const m = (x) => court(x) + " DT";
            const jour = (d) => esc(frappe.datetime.str_to_user(String(d).slice(0, 10)));
            const bt = (action, name, libelle, principal) => `<button class="btn btn-sm ${principal ? "btn-primary" : "btn-default"}" data-av="${action}" data-name="${esc(name || "")}">${libelle}</button>`;
            const ligne = (texte, detail, boutons) => `<div class="cp-av"><div>${texte}${detail ? `<div class="cp-petit">${detail}</div>` : ""}</div><div>${boutons}</div></div>`;
            const groupe = (titre, lignes) => (lignes.length ? `<div class="cp-sous">${titre}</div>${lignes.join("")}` : "");
            const a_traiter = (v.a_traiter || []).map((a) => ligne(`<b>${esc(a.nom_employe)}</b> ${__("demande")} <b>${m(a.montant_demande)}</b>`,
                [jour(a.creation), a.motif ? "« " + esc(a.motif) + " »" : "", a.net !== null ? __("net du mois : {0}", [m(a.net)]) : "",
                    a.en_cours ? `<b style="color:#b45309">${__("a déjà {0} d’avance non réglée", [m(a.en_cours)])}</b>` : ""].filter(Boolean).join(" · "),
                a.mienne ? `<span class="cp-petit">${__("attend la réponse de {0}", [esc(a.valideur)])}</span>`
                    : bt("accorder", a.name, "✅ " + __("Accorder"), true) + bt("refuser", a.name, __("Refuser"))));
            const a_confirmer = (v.a_confirmer || []).map((a) => ligne(`<b>${esc(a.nom_employe)}</b> : <b>${m(a.montant)}</b> ${__("accordés")}`,
                __("{0} doit confirmer sur son compte dès qu’il a l’argent · caisse de {1}", [esc(a.nom_employe), esc(a.caisse)]),
                a.mienne ? "" : bt("annuler", a.name, "↩ " + __("Annuler l’accord"))));
            const a_decider = (v.a_decider || []).map((a) => ligne(`<b>${esc(a.nom_employe)}</b> ${__("a reçu")} <b>${m(a.montant)}</b> ${__("le")} ${jour(a.recue_le)}`,
                [a.motif ? "« " + esc(a.motif) + " »" : "", a.manuel ? __("{0} d’avance déjà saisis à la main sur sa fiche", [m(a.manuel)]) : ""].filter(Boolean).join(" · "),
                v.decideur ? bt("sur_fiche", a.name, "🧾 " + __("Sur la fiche"), true) + bt("petit", a.name, "📆 " + __("Petit à petit")) + bt("hors_fiche", a.name, "💵 " + __("Hors fiche"))
                    : `<span class="cp-petit">${__("attend la décision de {0}", [esc(v.direction)])}</span>`));
            // Petit à petit : ce qui est fait (✓), ce qui vient, ce qui reste ; au-delà de six mois, seulement la fin.
            const petits = (v.petit_a_petit || []).map((a) => {
                const un = (e) => `<span style="white-space:nowrap${e.faite ? ";color:#15803d" : e.montant ? "" : ";color:#b45309"}">${esc(lib_mois(e.mois))} : ${e.montant ? m(e.montant) : __("sauté")}${e.faite ? " ✓" : ""}</span>`;
                const p = a.plan || [];
                const plan = p.length > 7 ? p.slice(0, 5).map(un).concat("…", un(p[p.length - 1])) : p.map(un);
                return ligne(`<b>${esc(a.nom_employe)}</b> · ${m(a.montant)}, ${__("{0} par mois", [m(a.par_mois)])} · ${a.reste ? __("reste <b>{0}</b>", [m(a.reste)]) : "✅ " + __("terminée")}`,
                    plan.join(" · ") + (a.parti && a.reste ? `<div><b style="color:#b91c1c">${__("A quitté : mettez tout le reste sur sa dernière fiche, ou hors fiche.")}</b></div>` : ""),
                    v.decideur && a.reste ? bt("changer", a.name, "✏️ " + __("Changer")) + (p.some((e) => e.faite) ? "" : bt("remettre", a.name, "↩")) : "");
            });
            const decidees = (v.decidees || []).map((a) => ligne(`<b>${esc(a.nom_employe)}</b> · ${m(a.hors_fiche || a.montant)} · ${a.decision === "Sur la fiche"
                ? __("retirée de la fiche de {0}", [esc(lib_mois(a.mois))]) : __("hors fiche (complément en espèces)")}`, "",
                v.decideur && !a.fiche ? bt("remettre", a.name, "↩") : ""));
            const depenses = (v.depenses || []).map((d) => ligne(`${esc(d.libelle)} · <b>${m(d.montant)}</b>`,
                `${jour(d.date)} · <a href="/app/journal-entry/${encodeURIComponent(d.name)}">${esc(d.name)}</a>`, bt("reprendre", d.name, __("C’est une avance"))));
            const contenu = groupe(__("À accorder"), a_traiter) + groupe(__("L’employé doit confirmer"), a_confirmer)
                + groupe(v.decideur ? __("Sur la fiche de paie ou non ? À vous de décider") : __("Données"), a_decider)
                + groupe(__("Retirées petit à petit"), petits) + groupe(__("Décidées"), decidees)
                + groupe(__("Dépenses de caisse du mois qui ressemblent à une avance"), depenses);
            return `<div class="cp-bloc"><div class="cp-titre" style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
                <span>💶 ${__("Avances sur salaire")}</span>${bt("donner", "", "➕ " + __("Donner une avance"))}</div>
                ${contenu || `<div class="cp-petit">${__("Aucune avance en cours.")}</div>`}</div>`;
        }

        avance(name) {
            const v = this.c.avances || {};
            return [].concat(v.a_traiter || [], v.a_confirmer || [], v.a_decider || [], v.petit_a_petit || [], v.decidees || [], v.depenses || []).find((a) => a.name === name) || {};
        }

        avance_agir(action, args, message) {
            return frappe.call({ method: "customization_app.avance_salaire." + action, args, freeze: true }).then((r) => {
                frappe.show_alert({ message, indicator: "green" });
                this.charger();
                return r.message;
            });
        }

        /** Montant, caisse, message : pour répondre à une demande, ou donner une avance sans demande. */
        avance_accorder(name) {
            const a = name ? this.avance(name) : null;
            frappe.xcall("customization_app.caisse_depenses.caisses_payeuses").then((c) => {
                const actifs = ((this.c.avances || {}).employes || []).filter((e) => e.status === "Active" && e.user_id && e.user_id !== frappe.session.user);
                const d = new frappe.ui.Dialog({
                    title: a ? __("Avance demandée par {0}", [a.nom_employe]) : __("Donner une avance"),
                    fields: [
                        ...(a ? [] : [{ fieldtype: "Select", fieldname: "employe", label: __("Employé"), reqd: 1,
                            options: [{ value: "", label: "" }].concat(actifs.map((e) => ({ value: e.name, label: e.employee_name }))) }]),
                        { fieldtype: "Float", fieldname: "montant", label: __("Montant accordé (DT)"), reqd: 1, precision: 3, default: a ? a.montant_demande : null,
                            description: a ? __("Demandé : {0} DT. Changez le montant si vous accordez autre chose.", [dt(a.montant_demande)]) : "" },
                        { fieldtype: "Select", fieldname: "caisse", label: __("L’argent sort de la caisse de"), options: c.caisses, default: c.moi, reqd: 1 },
                        { fieldtype: "Small Text", fieldname: "texte", label: a ? __("Message (facultatif)") : __("Motif (facultatif)") },
                        { fieldtype: "HTML", options: `<div class="cp-petit">${__("L’argent sort de la caisse quand l’employé confirme qu’il l’a reçu.")}</div>` },
                    ],
                    primary_action_label: __("Accorder"),
                    primary_action: (x) => (a ? this.avance_agir("accorder", { name, montant: x.montant, message: x.texte, caisse: x.caisse }, __("Accordée : {0} est prévenu.", [esc(a.nom_employe)]))
                        : this.avance_agir("saisir_pour", { employe: x.employe, montant: x.montant, motif: x.texte, caisse: x.caisse }, __("Accordée : l’employé est prévenu."))).then(() => d.hide()),
                });
                d.show();
            });
        }

        avance_donner() { this.avance_accorder(null); }

        avance_refuser(name) {
            const a = this.avance(name);
            frappe.prompt([{ fieldtype: "Small Text", fieldname: "message", label: __("Message à {0} (facultatif)", [a.nom_employe]) }],
                (x) => this.avance_agir("refuser", { name, message: x.message }, __("{0} est prévenu.", [esc(a.nom_employe)])),
                __("Refuser l’avance de {0}", [a.nom_employe]), __("Refuser"));
        }

        avance_annuler(name) {
            frappe.confirm(__("Annuler l’accord ? L’argent n’est pas encore compté sorti ; {0} est prévenu.", [esc(this.avance(name).nom_employe)]),
                () => this.avance_agir("refuser", { name }, __("Accord annulé.")));
        }

        avance_sur_fiche(name) {
            const a = this.avance(name);
            const [an, mo] = this.c.mois.split("-").map(Number);
            const suivant = mo === 12 ? `${an + 1}-01-01` : `${an}-${String(mo + 1).padStart(2, "0")}-01`;
            // Une fiche validée ne change plus : elle n'est proposée que si l'avance y est déjà, saisie à la main.
            const mois = (a.fiche_validee && a.manuel < a.montant ? [] : [this.c.mois]).concat([suivant]);
            const d = new frappe.ui.Dialog({
                title: __("{0} : {1} DT sur la fiche de paie", [a.nom_employe, dt(a.montant)]),
                fields: [
                    { fieldtype: "Select", fieldname: "mois", label: __("Fiche de"), reqd: 1, default: mois[0], options: mois.map((m) => ({ value: m, label: lib_mois(m) })) },
                    ...(a.manuel ? [{ fieldtype: "Check", fieldname: "remplace", default: 1, depends_on: `eval:doc.mois=="${this.c.mois}"`,
                        label: __("C’est la même que les {0} DT déjà saisis à la main (ne pas compter deux fois)", [dt(a.manuel)]) }] : []),
                    { fieldtype: "HTML", options: `<div class="cp-petit">${__("L’avance est retirée du net à payer et du virement du salaire de ce mois.")}</div>` },
                ],
                primary_action_label: __("Mettre sur la fiche"),
                primary_action: (x) => this.avance_agir("decider", { name, decision: "Sur la fiche", mois: x.mois, remplace_manuel: x.remplace && x.mois === this.c.mois ? 1 : 0 },
                    __("C’est fait : retirée de la fiche de {0}.", [lib_mois(x.mois)])).then(() => d.hide()),
            });
            d.show();
        }

        /** « 50 DT par mois » : le montant, la première fiche, et tout de suite la liste des mois que ça donne. */
        avance_petit(name) {
            const a = this.avance(name);
            const [an, mo] = this.c.mois.split("-").map(Number);
            const le = (n) => { const i = mo - 1 + n; return `${an + Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, "0")}-01`; };
            const mois = (a.fiche_validee ? [] : [this.c.mois]).concat([le(1), le(2)]);
            const d = new frappe.ui.Dialog({
                title: __("{0} : {1} DT petit à petit", [a.nom_employe, court(a.montant)]),
                fields: [
                    { fieldtype: "Float", fieldname: "par_mois", label: __("Retirer chaque mois (DT)"), reqd: 1, precision: 3, onchange: () => apercu() },
                    { fieldtype: "Select", fieldname: "mois", label: __("À partir de la fiche de"), reqd: 1, default: mois[0], options: mois.map((x) => ({ value: x, label: lib_mois(x) })), onchange: () => apercu() },
                    { fieldtype: "HTML", fieldname: "apercu" },
                ],
                primary_action_label: __("C’est bon"),
                primary_action: (x) => this.avance_agir("decider", { name, decision: "Petit à petit", mois: x.mois, par_mois: x.par_mois },
                    __("C’est fait : {0} DT par mois, à partir de {1}.", [court(x.par_mois), lib_mois(x.mois)])).then(() => d.hide()),
            });
            const apercu = () => {
                const par = flt(d.get_value("par_mois")), debut = mois.indexOf(d.get_value("mois"));
                let texte = __("Le montant est retiré du net et du virement de chaque mois, jusqu’à zéro.");
                if (par > 0 && par <= a.montant) {
                    const n = Math.ceil(Math.round((a.montant / par) * 1e6) / 1e6), dernier = Math.round((a.montant - par * (n - 1)) * 1000) / 1000;
                    const depart = (a.fiche_validee ? 1 : 0) + Math.max(0, debut);
                    texte = n === 1 ? __("En une fois : {0} DT sur {1}.", [court(a.montant), lib_mois(le(depart))])
                        : `<b>${__("{0} mois", [n])}</b> : ${__("de {0} à {1}", [lib_mois(le(depart)), lib_mois(le(depart + n - 1))])}${dernier !== par ? " · " + __("le dernier mois : {0} DT", [court(dernier)]) : ""}`;
                } else if (par > a.montant) texte = __("C’est plus que l’avance ({0} DT).", [court(a.montant)]);
                d.fields_dict.apercu.$wrapper.html(`<div style="padding:8px 0">${texte}</div>`);
            };
            d.show();
            apercu();
        }

        /** Changer le montant de chaque mois, ou d'un seul (0 = sauter) ; ou passer le reste hors fiche. */
        avance_changer(name) {
            const a = this.avance(name);
            const venir = (a.plan || []).filter((e) => !e.faite);
            const d = new frappe.ui.Dialog({
                title: __("{0} : reste {1} DT", [a.nom_employe, court(a.reste)]),
                fields: [
                    { fieldtype: "Float", fieldname: "par_mois", label: __("Chaque mois (DT)"), precision: 3, default: a.par_mois, reqd: 1,
                        description: __("Pour finir en une fois, mettez {0}.", [court(a.reste)]) },
                    { fieldtype: "Section Break", label: __("Un mois différent ? (facultatif)") },
                    { fieldtype: "Select", fieldname: "mois", label: __("Mois"), options: [{ value: "", label: "" }].concat(venir.map((e) => ({ value: e.mois, label: lib_mois(e.mois) + (e.regle ? " (" + (e.montant ? court(e.montant) + " DT" : __("sauté")) + ")" : "") }))) },
                    { fieldtype: "Float", fieldname: "montant", label: __("Retirer ce mois-là (DT)"), precision: 3, default: 0, depends_on: "mois", description: __("0 ou vide = sauter ce mois.") },
                ],
                primary_action_label: __("Enregistrer"),
                primary_action: (x) => this.avance_agir_mois({ name, par_mois: Math.min(x.par_mois, a.reste), mois: x.mois || null, montant: x.montant || 0,
                    normal: x.mois && flt(x.montant) === flt(x.par_mois) ? 1 : 0 }).then(() => d.hide()),
                secondary_action_label: "💵 " + __("Le reste hors fiche"),
                secondary_action: () => { d.hide(); this.avance_hors_fiche(name); },
            });
            d.show();
        }

        avance_agir_mois(args) {
            return frappe.call({ method: "customization_app.avance_mois.regler", args, freeze: true }).then(() => {
                frappe.show_alert({ message: __("C’est enregistré."), indicator: "green" });
                this.charger();
            });
        }

        avance_hors_fiche(name) {
            const a = this.avance(name);
            frappe.confirm(__("Ne pas mettre les <b>{0} DT</b> de {1} sur la fiche de paie ? Le net et le virement ne changent pas ; vous les déduisez du complément payé en espèces.", [dt(a.reste || a.montant), esc(a.nom_employe)]),
                () => this.avance_agir("decider", { name, decision: "Hors fiche" }, __("Noté : hors fiche.")));
        }

        avance_remettre(name) { this.avance_agir("decider", { name, decision: "" }, __("Remise en attente de votre décision.")); }

        /** Une dépense de caisse qui était une avance : pour qui, et combien chacun (« 105 et 100 »). */
        avance_reprendre(name) {
            const dep = this.avance(name);
            const employes = (this.c.avances || {}).employes || [];
            const plat = (t) => String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
            const mots = plat(dep.libelle).split(/[^a-z]+/).filter((x) => x.length > 3);
            const cites = employes.filter((e) => plat(e.employee_name).split(/[^a-z]+/).some((x) => mots.includes(x)));
            const seul = cites.length === 1 ? cites[0] : null;
            const options = [{ value: "", label: "" }].concat(employes.map((e) => ({ value: e.name, label: e.employee_name + (e.status === "Left" ? " (" + __("parti") + ")" : "") })));
            const champs = [{ fieldtype: "HTML", options: `<div style="margin-bottom:8px">${esc(dep.libelle)} · <b>${dt(dep.montant)} DT</b><div class="cp-petit">${__("La caisse ne change pas. Si l’avance est pour plusieurs employés, indiquez la part de chacun.")}</div></div>` }];
            [1, 2, 3].forEach((i) => champs.push(
                { fieldtype: "Section Break", hide_border: 1 },
                { fieldtype: "Select", fieldname: "e" + i, label: __("Employé {0}", [i]), options, reqd: i === 1, default: i === 1 && seul ? seul.name : "" },
                { fieldtype: "Column Break" },
                { fieldtype: "Float", fieldname: "m" + i, label: __("Montant (DT)"), precision: 3, reqd: i === 1, default: i === 1 && seul ? dep.montant : null }));
            const d = new frappe.ui.Dialog({
                title: __("Cette dépense était une avance"), fields: champs, primary_action_label: __("Reprendre comme avance"),
                primary_action: (x) => this.avance_agir("reprendre", { ecriture: name, parts: JSON.stringify([1, 2, 3].filter((i) => x["e" + i]).map((i) => ({ employe: x["e" + i], montant: x["m" + i] }))) },
                    __("Reprise : décidez maintenant si elle va sur la fiche.")).then(() => d.hide()),
            });
            d.show();
        }

        recalculer() {
            frappe.call({ method: API + ".recalculer", freeze: true, freeze_message: __("Calcul des fiches…") }).then((r) => {
                const v = Object.keys(r.message || {}).length;
                frappe.show_alert({ message: v ? __("Fiches à jour ; {0} employé(s) ont eu des fiches validées.", [v]) : __("Fiches à jour."), indicator: "green" });
                this.charger();
            });
        }

        valider() {
            frappe.confirm(__("Valider tout de suite les {0} fiche(s) en brouillon de {1} ? Chaque employé est prévenu et la voit dans son espace ; elles ne se modifient plus.",
                [this.c.brouillons, esc(this.c.libelle)]), () => {
                frappe.call({ method: API + ".valider_mois", args: { mois: this.c.mois }, freeze: true }).then((r) => {
                    frappe.show_alert({ message: __("Validées : {0}", [(r.message || []).map(esc).join(", ")]), indicator: "green" });
                    this.charger();
                });
            });
        }

        modifier(fiche) {
            const l = (this.c.lignes || []).find((x) => x.fiche === fiche) || {};
            const v = this.c.avances || {};
            const manuelle = Math.max(0, Math.round(((l.avance || 0) - (l.avance_decidee || 0)) * 1000) / 1000);
            const d = new frappe.ui.Dialog({
                title: __("{0} — {1}", [l.nom, this.c.libelle]),
                fields: [
                    { fieldtype: "Float", fieldname: "absences", label: __("Jours d’absence non payés (sur 26)"), default: l.absences || 0 },
                    { fieldtype: "Currency", fieldname: "prime", label: __("Prime exceptionnelle (soumise à CNSS et IRPP)"), default: l.prime || 0 },
                    { fieldtype: "Currency", fieldname: "avance", label: __("Avance saisie à la main (retirée du net)"), default: manuelle, read_only: v.decideur ? 0 : 1,
                        description: [l.avance_decidee ? __("S’y ajoutent {0} DT décidés dans « Avances sur salaire ».", [dt(l.avance_decidee)]) : "",
                            v.decideur ? "" : __("Seul {0} met une avance sur la fiche.", [esc(v.direction)])].filter(Boolean).join(" ") },
                    { fieldtype: "HTML", fieldname: "retenues" },
                ],
                primary_action_label: __("Recalculer la fiche"),
                primary_action: (v) => {
                    frappe.call({ method: API + ".modifier_fiche", args: { fiche, absences: v.absences || 0, prime: v.prime || 0, avance: v.avance || 0, retenues: JSON.stringify(retenues()) }, freeze: true })
                        .then((r) => {
                            d.hide();
                            frappe.show_alert({ message: __("Net à payer : {0} DT", [dt((r.message || {}).a_payer)]), indicator: "green" });
                            this.charger();
                        });
                },
            });
            const retenues = this.saisie_retenues(d.get_field("retenues").$wrapper, l.retenues || [], v);
            d.show();
        }

        // Autres retenues : une ligne par motif (sinistre, outil manquant…), sans la grille de Frappe, pénible au téléphone.
        saisie_retenues($w, depart, v) {
            const ligne = (r) => `<div class="cp-ret"><input type="text" class="form-control input-sm cp-ret-motif" maxlength="100" placeholder="${__("Motif (imprimé sur la fiche)")}" value="${esc(r.motif)}">
                <input type="number" class="form-control input-sm cp-ret-montant" min="0" step="0.001" inputmode="decimal" placeholder="DT" value="${r.montant || ""}">
                <button type="button" class="btn btn-sm btn-default cp-ret-oter" title="${__("Enlever cette ligne")}">✕</button></div>`;
            const lire = () => (v.decideur ? $w.find(".cp-ret").get().map((e) => ({ motif: $(e).find(".cp-ret-motif").val().trim(), montant: flt($(e).find(".cp-ret-montant").val()) })) : depart);
            if (!v.decideur) {
                $w.html(`<label class="control-label">${__("Autres retenues (retirées du net)")}</label>
                    ${depart.map((r) => `<div>${esc(r.motif)} : <b>${dt(r.montant)}</b></div>`).join("")}
                    <div class="cp-petit">${__("Seul {0} met une retenue sur la fiche.", [esc(v.direction)])}</div>`);
                return lire;
            }
            $w.html(`<label class="control-label">${__("Autres retenues (retirées du net)")}</label><div class="cp-rets">${depart.map(ligne).join("")}</div>
                <div class="cp-ret-bas"><button type="button" class="btn btn-sm btn-default cp-ret-plus">➕ ${__("Ajouter une retenue")}</button><b class="cp-ret-total"></b></div>
                <div class="cp-petit">${__("Une ligne par motif : outil manquant, sinistre, autre dépense. Pour un sinistre, faites signer un accord avec le montant.")}</div>`);
            const total = () => {
                const t = lire().reduce((s, r) => s + r.montant, 0);
                $w.find(".cp-ret-total").text(t ? `${__("Total")} : ${dt(t)} DT` : "");
            };
            $w.on("click", ".cp-ret-plus", () => { $w.find(".cp-rets").append(ligne({ motif: "", montant: 0 })); $w.find(".cp-ret-motif").last().trigger("focus"); });
            $w.on("click", ".cp-ret-oter", (e) => { $(e.currentTarget).closest(".cp-ret").remove(); total(); });
            $w.on("input", ".cp-ret-montant", total);
            total();
            return lire;
        }
    }
    window.ControlePaie = ControlePaie;
})();
