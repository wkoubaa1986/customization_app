/**
 * Clôture guidée d'une Tache de travail : les photos, puis Completed.
 *
 * Remplace l'ancien hack du modal Caméra (setInterval jQuery qui bloquait le
 * bouton « Valider » sous 3 images) ET l'ancienne section « Prendre des
 * photos » (onglet masqué — les champs liste_photos_* restent le stockage).
 *
 *   - le bouton « 📷 Photos de clôture » apparaît sur les types concernés ;
 *     il est GRIS tant que les photos manquent, VERT quand les exigences sont
 *     remplies (ou dispense par code superviseur) ;
 *   - passer le statut à « Completed » ouvre automatiquement le dialogue si
 *     les photos manquent — on ne découvre pas le blocage au moment du save ;
 *   - l'enregistrement reste bloqué côté SERVEUR tant que les photos (ou le
 *     code) ne sont pas là : cloture_tache.verifier_photos_cloture ;
 *   - « 📍 Ma position » sous le lien Google Map écrit la position GPS réelle
 *     dans le champ (ou la remplace) — la synchro d'adresse ne la touche plus.
 */

const TCT_LABEL_PHOTOS = "📷 Photos de clôture";

// Tout ce que la clôture exige est-il là ? Photos par champ, position Google
// Map, commande liée et rapport d'intervention (règles du doctype). Le code
// superviseur (dispense) ne couvre QUE les preuves — photos et position — pas
// la commande ni le rapport, qui sont des données, pas des preuves.
function tache_exigences_completes(ex) {
    if (ex.commande_requise && !ex.commande) return false;
    // Commande en brouillon/annulée ou BL en brouillon : la clôture est
    // refusée côté serveur QUEL QUE SOIT le code superviseur.
    if (ex.commande_brouillon || ex.commande_annulee) return false;
    if (((ex.commande_infos || {}).bls || []).some((b) => b.brouillon)) return false;
    if (ex.rapport_requis && !ex.rapport) return false;
    // Construction : la transformation (composants → machine) est le stock, pas une preuve — aucun code ne la remplace.
    if (ex.transformation && !ex.transformation.ok) return false;
    if (ex.dispense) return true;
    if (ex.gmap_requis && !ex.gmap) return false;
    return ex.photos.avant >= ex.minima.avant && ex.photos.apres >= ex.minima.apres;
}

frappe.ui.form.on("Tache de travail", {
    refresh(frm) {
        tache_bouton_gps(frm);
        if (frm.is_new() || frm.doc.status === "Cancelled") return;
        tache_maj_bouton_photos(frm);
    },

    status(frm) {
        // Le technicien passe la tâche à « Terminé » : si les photos manquent,
        // le guide s'ouvre TOUT DE SUITE — pas au moment où le save échoue.
        if (frm.is_new() || frm.doc.status !== "Completed") return;
        frappe.call({
            method: "customization_app.cloture_tache.exigences",
            args: { tache: frm.doc.name },
            callback: (r) => {
                const ex = r.message || {};
                if (!ex.concerne || !ex.actif) return;
                if (tache_exigences_completes(ex)) {
                    // Tout est là, mais le client doit encore de l'argent : la question « demande-t-il une facture ? »
                    // n'a de place que dans ce dialogue — il s'ouvre tant qu'elle est sans réponse (facture_demandee).
                    if (!tache_dette_restante(ex)) return;
                    frappe.call({ method: "customization_app.facture_demandee.etat_tache", args: { tache: frm.doc.name } })
                        .then((r2) => {
                            const f = r2.message || {};
                            const manque = f.demandee && (!f.identite || (!f.email && !f.sans_email));
                            if (f.applicable && (!f.repondu || manque)) tache_dialogue_cloture(frm, ex);
                        });
                    return;
                }
                tache_dialogue_cloture(frm, ex);
            },
        });
    },
});

// Un paiement de la commande liée est encore sur le compte des dettes : le client n'a pas tout payé.
function tache_dette_restante(ex) {
    return ((((ex || {}).commande_infos || {}).paiements) || [])
        .some((p) => (p.compte || "").includes("Dettes") && (p.montant || 0) > 0.005);
}

function tache_maj_bouton_photos(frm) {
    frappe.call({
        method: "customization_app.cloture_tache.exigences",
        args: { tache: frm.doc.name },
        callback: (r) => {
            const ex = r.message || {};
            if (!ex.concerne || !ex.actif) return;
            const complet = tache_exigences_completes(ex);
            if (!frm.custom_buttons || !frm.custom_buttons[TCT_LABEL_PHOTOS]) {
                frm.add_custom_button(TCT_LABEL_PHOTOS, () => {
                    frappe.call({
                        method: "customization_app.cloture_tache.exigences",
                        args: { tache: frm.doc.name },
                        callback: (r2) => tache_dialogue_cloture(frm, r2.message || ex),
                    });
                });
            }
            const $btn = frm.custom_buttons[TCT_LABEL_PHOTOS];
            if ($btn) {
                // Vert = tout est là (photos ou code) : on peut enregistrer.
                $btn.toggleClass("btn-success", complet);
                $btn.toggleClass("btn-default", !complet);
                $btn.attr("title", complet
                    ? __("Photos validées — la clôture passera")
                    : __("Photos manquantes — la clôture sera refusée"));
            }
        },
    });
}

// « 📍 Ma position » sous le lien Google Map : la géolocalisation du navigateur
// écrit un lien maps.google.com/?q=lat,lng dans le champ — ou le remplace.
function tache_bouton_gps(frm) {
    const ctrl = frm.fields_dict && frm.fields_dict.google_map;
    if (!ctrl || !ctrl.$wrapper) return;
    if (ctrl.$wrapper.find(".tct-gps-btn").length) return;
    const $btn = $(
        `<button type="button" class="btn btn-xs btn-default tct-gps-btn"
            style="margin-top:4px">📍 ${__("Ma position actuelle")}</button>`
    ).appendTo(ctrl.$wrapper);
    $btn.on("click", (e) => {
        e.preventDefault();
        if (!navigator.geolocation) {
            frappe.msgprint(__("La géolocalisation n'est pas disponible sur cet appareil."));
            return;
        }
        $btn.prop("disabled", true).text("📍 " + __("Localisation…"));
        tache_position_precise(
            (pos) => {
                const lien = `https://maps.google.com/?q=${pos.coords.latitude},${pos.coords.longitude}`;
                frm.set_value("google_map", lien);
                $btn.prop("disabled", false).text("📍 " + __("Ma position actuelle"));
                frappe.show_alert({
                    message: __("Position enregistrée dans le lien Google Map (à {0} m près) — pensez à sauvegarder.",
                        [Math.round(pos.coords.accuracy || 0)]),
                    indicator: "green",
                });
            },
            (err, meilleure) => {
                $btn.prop("disabled", false).text("📍 " + __("Ma position actuelle"));
                if (meilleure) {
                    // Une position RÉSEAU (antenne / IP), à 1-3 km du client : écrite dans le lien, elle faisait
                    // conclure « clôturée sans passage GPS » (13 tâches sur 16, 15/10/2026). On la refuse.
                    frappe.msgprint({
                        title: __("Position trop imprécise"),
                        indicator: "orange",
                        message: __("Le téléphone ne donne la position qu'à {0} m près (il faut {1} m). Activez la localisation précise (GPS), sortez à l'air libre, puis réessayez — ou collez le lien Google Maps du client.",
                            [Math.round(meilleure.coords.accuracy), TCT_PRECISION_MAX_M]),
                    });
                } else {
                    frappe.msgprint(__("Position introuvable : {0}", [(err && err.message) || ""]));
                }
            }
        );
    });
}

// Précision exigée du bouton « Ma position » : au-delà, ce n'est pas le GPS mais le réseau qui répond.
const TCT_PRECISION_MAX_M = 150;
const TCT_ATTENTE_MS = 20000;

function tache_position_precise(ok, ko) {
    // On écoute les positions pendant TCT_ATTENTE_MS au plus : la première assez précise gagne (le GPS affine
    // en quelques secondes) ; sinon on rend la meilleure vue, pour le message.
    let meilleure = null, fini = false, watch = null;
    const terminer = (fn, ...args) => {
        if (fini) return;
        fini = true;
        if (watch !== null) navigator.geolocation.clearWatch(watch);
        fn(...args);
    };
    const timer = setTimeout(() => terminer(ko, null, meilleure), TCT_ATTENTE_MS);
    watch = navigator.geolocation.watchPosition(
        (pos) => {
            const acc = pos.coords.accuracy;
            if (!meilleure || (acc || Infinity) < (meilleure.coords.accuracy || Infinity)) meilleure = pos;
            if (acc != null && acc <= TCT_PRECISION_MAX_M) { clearTimeout(timer); terminer(ok, pos); }
        },
        (err) => { clearTimeout(timer); terminer(ko, err, meilleure); },
        { enableHighAccuracy: true, timeout: TCT_ATTENTE_MS, maximumAge: 0 }
    );
}

function tache_dialogue_cloture(frm, exigences) {
    // Un bouton « Ouvrir » vers un document qu'on n'a pas le droit de LIRE est
    // un piège : il n'affiche qu'une erreur, encore et encore. Le partenaire
    // n'a pas le rôle qui donne accès aux commandes ni aux bons de livraison
    // (constaté 31/08 : « Pas d'autorisation pour Bon de livraison »).
    // ⚠️ `boot.user.can_read` répond « oui » là où le contrôle de RÔLE refuse :
    // la réponse vient donc du SERVEUR (`exigences().peut_lire`).
    // `ex` et non `exigences` : le dialogue se rafraîchit, la valeur doit suivre.
    const peut_lire = (dt) => !!((ex || {}).peut_lire || {})[dt];
    const esc = frappe.utils.escape_html;
    let ex = exigences;

    // Commande liée et rapport d'intervention : les règles du DOCTYPE les
    // exigent au save — le dialogue les rend remplissables SUR PLACE plutôt
    // que de laisser le save échouer sur « champ obligatoire ».
    const champs = [{ fieldtype: "HTML", fieldname: "zone" }];
    if (ex.commande_requise && !ex.commande) {
        champs.push({
            fieldtype: "Link", fieldname: "commande", options: "Sales Order",
            label: __("Commande client liée"), reqd: 1,
            // only_select : le « Créer une nouvelle commande » NATIF du champ
            // naviguerait hors de la tâche — notre bouton ➕ ouvre en popup.
            only_select: 1,
            get_query: () => ({
                filters: ex.client
                    ? { status: ["!=", "Cancelled"], customer: ex.client }
                    : { status: ["!=", "Cancelled"] },
            }),
        });
    }
    if (ex.rapport_requis) {
        champs.push({
            fieldtype: "Small Text", fieldname: "rapport",
            // Formation : « Produit présenté ou points abordés » (cloture_tache.exigences → rapport_label).
            label: ex.rapport_label || __("Rapport d'intervention"), reqd: ex.rapport ? 0 : 1,
            default: ex.rapport_texte || "",
        });
    }
    // Sous le rapport : paiements reçus de la commande + bons de livraison.
    champs.push({ fieldtype: "HTML", fieldname: "zone_infos" });
    // 🧾 « Le client demande une facture ? » — entretien et réparation (facture_demandee, 11/12/2026).
    champs.push({ fieldtype: "HTML", fieldname: "zone_facture" });
    champs.push(
        { fieldtype: "Section Break", label: __("Clôture sans photos") },
        {
            fieldtype: "Password", fieldname: "code",
            label: __("Code superviseur"),
            description: __("Dispense des photos et de la position — jamais de la commande ni du rapport."),
        }
    );

    const d = new frappe.ui.Dialog({
        title: __("Clôture — {0}", [ex.type || ""]),
        fields: champs,
        primary_action_label: __("✅ Clôturer la tâche"),
        primary_action: (v) => {
            const commande_ok = !ex.commande_requise || ex.commande || v.commande;
            const rapport_ok = !ex.rapport_requis || ex.rapport
                || !!(v.rapport || "").trim();
            if (!commande_ok || !rapport_ok) {
                frappe.msgprint(__("La commande liée et le rapport d'intervention sont obligatoires pour ce type de tâche — le code superviseur ne les remplace pas."));
                return;
            }
            if (ex.commande_brouillon || ex.commande_annulee) {
                frappe.msgprint(__("La commande liée {0} est {1} — validez-la (bouton « Ouvrir ») avant de clôturer. Le code superviseur ne couvre pas l'état des pièces.",
                    [ex.commande, ex.commande_annulee ? __("annulée") : __("en brouillon")]));
                return;
            }
            const bls_brouillon = ((ex.commande_infos || {}).bls || []).filter((b) => b.brouillon);
            if (bls_brouillon.length) {
                frappe.msgprint(__("Bon(s) de livraison en brouillon : {0} — validez-le(s) (« Ouvrir pour valider ») avant de clôturer.",
                    [bls_brouillon.map((b) => b.bl).join(", ")]));
                return;
            }
            if (ex.transformation && !ex.transformation.ok) {
                frappe.msgprint(__("La transformation de la machine est obligatoire ({0}) : {1} la fait avec le bouton « 🔄 Faire la transformation ». Le code superviseur ne la remplace pas.",
                    [ex.transformation.message || __("à faire"), ex.transformation.qui || __("le magasinier")]));
                return;
            }
            // Une dette reste chez le client : il faut savoir s'il attend une facture pour payer.
            if (fd && fd.applicable && !fd_repondu && facture_dette_restante()) {
                frappe.msgprint(__("Le client n'a pas tout payé : dites s'il demande une facture (Oui ou Non), juste au-dessus."));
                return;
            }
            const facture_a_noter = facture_manque();
            if (facture_a_noter.length) {
                frappe.msgprint(__("Le client n'a pas tout payé et demande une facture : notez {0} juste au-dessus, puis touchez « Enregistrer ».",
                    [facture_a_noter.join(__(" et "))]));
                return;
            }
            const complet = tache_exigences_completes({
                ...ex,
                commande: ex.commande || v.commande,
                rapport: ex.rapport || !!(v.rapport || "").trim(),
            });
            const code = d.get_value("code");
            // ⚠️ RELIRE AVANT DE SAUVER. Photos, commande et rapport sont posés
            // en base par db_set : le formulaire, lui, garde les champs chargés
            // à l'ouverture — sauver tel quel renverrait les valeurs périmées.
            const cloturer = () => {
                if (window.flotte_position_capturer) window.flotte_position_capturer("clôture", "Tache de travail", frm.docname);
                const enregistrer =
                    v.commande || (v.rapport || "").trim()
                        ? frappe.call({
                              method: "customization_app.cloture_tache.completer_champs",
                              args: { tache: frm.docname, commande: v.commande, rapport: v.rapport },
                          })
                        : Promise.resolve();
                enregistrer.then(() => {
                    d.hide();
                    // Promise.resolve : un formulaire rend une promesse, la façade de « Ma journée » pouvait ne rien rendre.
                    Promise.resolve(frm.reload_doc()).then(() => {
                        frm.set_value("status", "Completed");
                        frm.save();
                    });
                });
            };
            if (complet) return cloturer();
            if (!code) {
                frappe.msgprint(
                    __("Il manque des photos — ajoutez-les, ou saisissez le code superviseur.")
                );
                return;
            }
            frappe.call({
                method: "customization_app.cloture_tache.deverrouiller",
                args: { tache: frm.doc.name, code },
                callback: () => {
                    frappe.show_alert({
                        message: __("Clôture déverrouillée (trace posée sur la tâche)"),
                        indicator: "orange",
                    });
                    cloturer();
                },
            });
        },
    });

    // 🧾 Facture demandée par le client (11/12/2026). Le technicien répond Oui ou Non ; sur Oui, la facture part
    // toute seule le lendemain si la fiche du client porte un matricule fiscal. Ce qui manque (matricule, e-mail) se
    // demande au client SUR PLACE. AVEC UNE DETTE (décision du 11/12/2026) : la réponse est obligatoire et, sur « Oui »,
    // le matricule fiscal ou le CIN (une seule case) et l'e-mail aussi — sauf « Le client n'a pas d'e-mail ». Sans
    // dette, rien n'est obligatoire. Une panne du serveur ici ne doit jamais empêcher de clôturer (fd reste null).
    let fd = null;              // l'état rendu par le serveur ; null tant qu'il n'a pas répondu
    let fd_repondu = false;     // Oui ou Non a été touché (ou une demande existe déjà)
    const FD = "customization_app.facture_demandee.";
    const facture_commande = () => ex.commande || (d.fields_dict.commande ? d.get_value("commande") : "") || "";
    const facture_dette_restante = () => tache_dette_restante(ex);
    const facture_manque = () => {
        if (!fd || !fd.applicable || !fd.demandee || !facture_dette_restante()) return [];
        const manque = [];
        if (!fd.identite) manque.push(__("le matricule fiscal ou le CIN"));
        if (!fd.email && !fd.sans_email) manque.push(__("l'e-mail du client"));
        return manque;
    };

    function charger_facture() {
        if (!d.fields_dict.zone_facture) return;
        frappe.call({ method: FD + "etat_tache", args: { tache: frm.docname, commande: facture_commande() } })
            .then((r) => {
                fd = r.message || { applicable: false };
                if (fd.repondu) fd_repondu = true;
                rendre_facture();
            })
            .catch(() => { fd = null; rendre_facture(); });
    }

    function repondre_facture(oui, extra) {
        const z = d.fields_dict.zone_facture.$wrapper;
        z.find("button").prop("disabled", true);
        frappe.call({
            method: FD + "demander", type: "POST",
            args: Object.assign({ tache: frm.docname, commande: facture_commande(), demandee: oui ? 1 : 0,
                                  dette: facture_dette_restante() ? 1 : 0 }, extra || {}),
        }).then((r) => {
            fd = r.message || fd;
            fd_repondu = true;
            fd.demandee = !!oui && fd.demandee;
            rendre_facture();
            if (extra) frappe.show_alert({ message: __("C'est noté."), indicator: "green" }, 4);
        }).catch(() => rendre_facture());
    }

    function rendre_facture() {
        const zf = d.fields_dict.zone_facture;
        if (!zf) return;
        if (!fd || !fd.applicable) { zf.$wrapper.html(""); return; }
        const oui = !!fd.demandee, non = fd_repondu && !fd.demandee;
        const bouton = (quoi, actif, couleur) => `<button type="button" class="btn btn-sm" data-facture="${quoi}"
            style="min-width:76px;font-weight:700;border:2px solid ${actif ? couleur : "var(--border-color,#d1d8dd)"};
                   background:${actif ? couleur : "#fff"};color:${actif ? "#fff" : "inherit"}">${quoi === "oui" ? __("Oui") : __("Non")}</button>`;
        let suite = "";
        if (oui) {
            const lignes = [];
            const oblige = facture_dette_restante();
            const etoile = oblige ? ` <span style="color:#dc2626">* ${__("obligatoire")}</span>` : ` <span style="color:#94a3b8">${__("(facultatif)")}</span>`;
            const titre = (t, avec) => `<div style="margin-top:6px;font-weight:600">${t}${avec ? etoile : ""}</div>`;
            if (fd.matricule) {
                lignes.push(`<div style="color:#166534">✅ ${fd.email
                    ? __("La facture part demain par e-mail.")
                    : fd.sans_email ? __("La facture sera prête demain : le bureau la remet au client.")
                    : fd.mobile ? __("La facture part demain. Sans e-mail, le client reçoit un SMS pour le donner.")
                    : __("La facture sera prête demain, mais la fiche n'a ni e-mail ni mobile.")}</div>`);
            } else if (fd.identite) {
                lignes.push(`<div style="color:#475569">🪪 ${__("CIN noté sur la fiche : le bureau prépare la facture.")}</div>`);
            } else {
                lignes.push(`${titre(__("Matricule fiscal ou CIN"), true)}
                    <input type="text" class="form-control input-sm" data-facture-matricule maxlength="60" style="margin-top:2px"
                        placeholder="${__("Matricule, ou CIN à 8 chiffres")}" value="${esc(fd.matricule_note || "")}">`);
            }
            if (!fd.email) {
                lignes.push(`${titre(__("E-mail du client"), true)}
                    <input type="email" class="form-control input-sm" data-facture-email maxlength="140" style="margin-top:2px"
                        placeholder="${__("nom@exemple.tn")}" value="${esc(fd.email_note || "")}" ${fd.sans_email ? "disabled" : ""}>
                    <label style="display:flex;align-items:center;gap:6px;margin:6px 0 0;font-weight:400">
                        <input type="checkbox" data-facture-sans-email ${fd.sans_email ? "checked" : ""} style="margin:0">
                        ${__("Le client n'a pas d'e-mail")}</label>`);
            }
            if (!fd.identite || !fd.email) {
                lignes.push(`<button type="button" class="btn btn-sm ${facture_manque().length ? "btn-primary" : "btn-default"}" data-facture-noter
                    style="margin-top:8px">${__("Enregistrer")}</button>`);
            }
            suite = `<div style="margin-top:6px;font-size:12.5px">${lignes.join("")}</div>`;
        }
        zf.$wrapper.html(`<div style="margin-top:8px;padding:8px 10px;border-radius:8px;border:1px solid var(--border-color,#e5e7eb);
                background:${(!fd_repondu && facture_dette_restante()) || facture_manque().length ? "#fffbeb" : "var(--fg-color,#fff)"}">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                <span style="flex:1;font-weight:600">🧾 ${__("Le client demande une facture ?")}</span>
                ${bouton("oui", oui, "#16a34a")}${bouton("non", non, "#64748b")}
            </div>${suite}</div>`);
        zf.$wrapper.find("[data-facture]").on("click", function () {
            repondre_facture($(this).attr("data-facture") === "oui");
        });
        zf.$wrapper.find("[data-facture-sans-email]").on("change", function () {
            zf.$wrapper.find("[data-facture-email]").prop("disabled", this.checked);
        });
        zf.$wrapper.find("[data-facture-noter]").on("click", function () {
            const sans_email = zf.$wrapper.find("[data-facture-sans-email]").is(":checked");
            const email = sans_email ? "" : (zf.$wrapper.find("[data-facture-email]").val() || "").trim();
            const matricule = (zf.$wrapper.find("[data-facture-matricule]").val() || "").trim();
            if (email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
                frappe.msgprint(__("Cette adresse e-mail ne semble pas complète."));
                return;
            }
            if (facture_dette_restante()) {
                if (!fd.identite && !matricule) {
                    frappe.msgprint(__("Demandez au client son matricule fiscal (société) ou son CIN (particulier)."));
                    return;
                }
                if (!fd.email && !email && !sans_email) {
                    frappe.msgprint(__("Demandez au client son e-mail. S'il n'en a pas, cochez « Le client n'a pas d'e-mail »."));
                    return;
                }
            }
            // Ce qui est tapé reste à l'écran si le serveur refuse (matricule ou CIN mal écrit).
            fd.matricule_note = matricule || fd.matricule_note;
            fd.email_note = email || fd.email_note;
            repondre_facture(true, { email, matricule, sans_email: sans_email ? 1 : 0 });
        });
    }

    // Le serveur compte des photos par champ, pas des sujets : les coches se
    // distribuent donc DANS L'ORDRE des prises d'un même champ — 1 photo
    // « après » sur 2 coche la première ligne, la seconde reste à faire.
    function rendre() {
        const rang = { avant: 0, apres: 0 };
        const lignes = (ex.slots || [])
            .map((s, i) => {
                const n = ex.photos[s.champ] || 0;
                const ok = n > rang[s.champ]++;
                return `<div style="display:flex;align-items:center;gap:8px;padding:6px 0;
                        border-bottom:1px solid var(--border-color,#eee)">
                    <span style="font-size:16px">${ok ? "✅" : "📷"}</span>
                    <span style="flex:1">${esc(s.label)}</span>
                    <button class="btn btn-xs ${ok ? "btn-default" : "btn-primary"}"
                        data-slot="${i}">${__("Ajouter")}</button>
                </div>`;
            })
            .join("");
        // La position Google Map fait partie de la clôture : sa ligne vit dans
        // le même guide, avec la capture GPS en un geste.
        const ligne_gmap = ex.gmap_requis
            ? `<div style="display:flex;align-items:center;gap:8px;padding:6px 0;
                    border-bottom:1px solid var(--border-color,#eee)">
                <span style="font-size:16px">${ex.gmap ? "✅" : "📍"}</span>
                <span style="flex:1">${__("Position Google Map")}</span>
                <button class="btn btn-xs ${ex.gmap ? "btn-default" : "btn-primary"}"
                    data-gps="1">${__("📍 Ma position")}</button>
            </div>
            <!-- Saisie MANUELLE : le bouton exige la géolocalisation du
                 navigateur, refusée ou indisponible sur certains téléphones.
                 Coller un lien Maps doit toujours rester possible. -->
            <div style="display:flex;align-items:center;gap:8px;padding:0 0 8px 26px;
                    border-bottom:1px solid var(--border-color,#eee)">
                <input type="text" class="form-control input-xs" data-gmap-champ="1"
                    style="flex:1;height:28px;font-size:12px"
                    placeholder="${__("…ou collez le lien Google Maps ici")}"
                    value="${esc(ex.gmap || "")}">
                <button class="btn btn-xs btn-default" data-gmap-valider="1"
                    >${__("Enregistrer")}</button>
            </div>`
            : "";
        // Commande DÉJÀ liée : affichée avec un bouton « Ouvrir » — la fiche
        // s'ouvre en popup (fenêtre partagée) pour ajuster les articles,
        // saisir un paiement, valider… sans quitter la clôture.
        const etat_commande = ex.commande_annulee
            ? ` · <span style="color:#dc2626;font-weight:600">${__("Annulée !")}</span>`
            : ex.commande_brouillon
                ? ` · <span style="color:#b45309;font-weight:600">${__("Brouillon — à valider")}</span>`
                : ` · <span style="color:#16a34a">${__("Validée")}</span>`;
        const ligne_commande = ex.commande
            ? `<div style="display:flex;align-items:center;gap:8px;padding:6px 0;
                    border-bottom:1px solid var(--border-color,#eee)">
                <span style="font-size:16px">${ex.commande_brouillon || ex.commande_annulee ? "📋" : "✅"}</span>
                <span style="flex:1">${__("Commande liée")} :
                    <b>${esc(ex.commande)}</b>${etat_commande}</span>
                ${peut_lire("Sales Order") ? `<button class="btn btn-xs ${
                      ex.commande_brouillon ? "btn-primary" : "btn-default"}"
                    data-ouvrir-commande="1">
                    ${ex.commande_brouillon ? __("Ouvrir pour valider") : __("Ouvrir")}</button>` : ""}
                ${ex.commande_brouillon
                    ? `<button class="btn btn-xs btn-primary" data-valider-docs="1"
                        title="${__("Valide la commande et le bon de livraison sans ouvrir les fiches")}"
                        >${__("✅ Valider")}</button>` : ""}
            </div>`
            : "";
        const etat = `<div style="margin-top:8px;font-size:12px;color:var(--text-muted)">
            ${__("Photos avant : {0} / {1} — après : {2} / {3}", [
                ex.photos.avant, ex.minima.avant, ex.photos.apres, ex.minima.apres,
            ])}${ex.dispense ? " · 🔓 " + __("dispense active") : ""}</div>`;
        // Construction : la transformation faite par celui en renfort (Hedi), avec le bouton qui ouvre la page pré-remplie.
        const tr = ex.transformation;
        const ligne_transformation = tr
            ? `<div style="display:flex;align-items:center;gap:8px;padding:6px 0;
                    border-bottom:1px solid var(--border-color,#eee)">
                <span style="font-size:16px">${tr.ok ? "✅" : "🔄"}</span>
                <span style="flex:1">${__("Transformation")}${tr.qui ? ` (${esc(tr.qui)})` : ""} :
                    ${tr.nom ? `<b>${esc(tr.nom)}</b>` : ""}
                    ${tr.ok ? `<span style="color:#16a34a">${tr.par ? __("faite par {0}", [esc(tr.par)]) : __("faite")}</span>`
                            : `<span style="color:#b45309;font-weight:600">${esc(tr.message || __("à faire"))}</span>`}
                    ${tr.attendues ? `<div style="font-size:11px;color:var(--text-muted)">${esc(tr.attendues).replace(/\n/g, " · ")}</div>` : ""}</span>
                ${tr.ok ? "" : `<button class="btn btn-xs btn-primary" data-transformation="1"
                    >${__("🔄 Faire la transformation")}</button>`}
            </div>`
            : "";
        d.fields_dict.zone.$wrapper.html(lignes + ligne_gmap + ligne_commande + ligne_transformation + etat);

        d.fields_dict.zone.$wrapper.find("[data-transformation]").on("click", function () {
            d.hide();
            frappe.route_options = { tache: frm.docname };
            frappe.set_route("transformation-articles");
        });

        d.fields_dict.zone.$wrapper.find("[data-ouvrir-commande]").on("click", function () {
            frappe
                .require("/assets/customization_app/js/ouvrir_document.js")
                .then(() =>
                    customization_app.ouvrir_document("Sales Order", ex.commande, {
                        a_la_fermeture: rafraichir,
                    })
                );
        });

        // ⚠️ Les boutons « Ajouter » (photos) et « 📍 Ma position » se branchent
        // ICI, dans rendre() : ils vivent dans `zone`, pas dans `zone_infos`.
        // Les brancher dans rendre_infos() les tuait dès qu'aucune commande
        // n'était liée — son `return` anticipé (pas de commande_infos) sortait
        // AVANT les .on("click"), et tout le dialogue restait inerte
        // (régression v5.18.3, constatée sur les Entretiens en prod).
        brancher_boutons_zone();

        rendre_infos();
        charger_facture();
    }

    // Relire les exigences et repeindre tout le dialogue — après chaque popup
    // (commande, BL) : paiements, BL validé, bordereau… tout peut avoir bougé.
    function rafraichir() {
        return frappe
            .call({
                method: "customization_app.cloture_tache.exigences",
                args: { tache: frm.docname },
            })
            .then((r) => {
                ex = r.message || ex;
                rendre();
                tache_maj_bouton_photos(frm);
            });
    }

    // Validation CÔTÉ SERVEUR de la commande PUIS du bon de livraison.
    // « Ouvrir pour valider » suppose le droit de LIRE le document, que le
    // partenaire n'a pas : ce bouton fait le même travail sans l'ouvrir, et le
    // serveur revérifie que la tâche est bien la sienne.
    // ⚠️ UNE SEULE FONCTION POUR LES DEUX ZONES. Le bouton « ✅ Valider » existe
    // sur la ligne COMMANDE (`zone`) et sur la ligne BL (`zone_infos`) ; il n'a
    // longtemps été branché que dans rendre_infos(), donc uniquement sur les
    // BL. Or tant que la commande est en brouillon il n'y a PAS de BL (c'est la
    // validation qui le crée) : le partenaire ne voyait qu'un bouton inerte
    // (régression v5.51.2, constatée en prod).
    function valider_documents() {
        frappe.call({
            method: "customization_app.cloture_partenaire.valider_documents",
            args: { tache: frm.docname },
            freeze: true,
            freeze_message: __("Validation en cours…"),
            callback: (r) => {
                frappe.msgprint({
                    title: __("Documents validés"), indicator: "green",
                    message: ((r.message || {}).etapes || []).map((x) =>
                        `<div><b>${esc(x.quoi)}</b> : ${esc(x.doc)} — ${esc(x.etat)}</div>`
                    ).join(""),
                });
                rafraichir();
            },
        });
    }

    // 💰 Paiements reçus + 🚛 bons de livraison de la commande liée, sous le
    // rapport. Un BL en BROUILLON s'ouvre en popup pour être validé avant la
    // clôture — c'est la pièce qui dit ce qui est réellement parti.
    function rendre_infos() {
        const zi = d.fields_dict.zone_infos;
        if (!zi) return;
        const ci = ex.commande_infos;
        if (!ci) {
            zi.$wrapper.html("");
            return;
        }
        const dt = (v) => format_currency(v, "TND");
        let html = "";
        if ((ci.paiements || []).length) {
            const solde = ci.total_paye >= ci.total - 0.005;
            // ⚠️ Un paiement encore sur DETTES est de l'argent que le client
            // doit toujours : il se signale en avertissement. L'attente sur
            // Livraison Aramex, elle, est NORMALE — c'est le transporteur qui
            // versera, pas le client.
            const est_dette = (p) => (p.compte || "").includes("Dettes");
            const est_aramex = (p) => (p.compte || "").includes("Livraison Aramex");
            const total_dettes = ci.paiements
                .filter(est_dette)
                .reduce((s, p) => s + (p.montant || 0), 0);
            html += `<div style="font-weight:600;margin-top:6px">💰 ${__("Paiements reçus")} —
                ${dt(ci.total_paye)} / ${dt(ci.total)} ${solde ? "✅" : `<span style="color:#b45309">(${__("reste")} ${dt(ci.total - ci.total_paye)})</span>`}</div>`;
            if (total_dettes > 0.005) {
                html += `<div style="margin:2px 0;padding:4px 8px;border-radius:6px;
                        background:#fef3c7;color:#92400e;font-weight:600">
                    ⚠️ ${__("{0} encore en dette — à encaisser auprès du client", [dt(total_dettes)])}</div>`;
            }
            html += ci.paiements
                .map((p) => {
                    const dette = est_dette(p);
                    return `<div style="font-size:12px;padding:2px 0 2px 18px;${
                        dette ? "color:#92400e;font-weight:600" : "color:var(--text-muted)"}">
                    ${esc(p.paiement)} · ${frappe.datetime.str_to_user(p.date)} · ${esc(p.mode || "")}
                    · <b>${dt(p.montant)}</b>${
                        est_aramex(p) ? " · 🚚 " + __("en attente Aramex")
                        : dette ? " · ⚠️ " + __("DETTE non encaissée") : ""}</div>`;
                })
                .join("");
        } else {
            html += `<div style="margin-top:6px;color:#b45309">💰 ${__("Aucun paiement reçu")} —
                ${__("total commande")} ${dt(ci.total)}</div>`;
        }
        (ci.bls || []).forEach((b) => {
            html += `<div style="display:flex;align-items:center;gap:8px;padding:4px 0;
                    border-top:1px solid var(--border-color,#eee);margin-top:4px">
                <span style="font-size:16px">🚛</span>
                <span style="flex:1">${esc(b.bl)} · ${dt(b.total)} ·
                    ${b.brouillon
                        ? `<span style="color:#b45309;font-weight:600">${__("Brouillon — à valider")}</span>`
                        : `<span style="color:#16a34a">${__("Validé")}</span>`}</span>
                <button class="btn btn-xs ${b.brouillon ? "btn-primary" : "btn-default"}"
                    data-ouvrir-bl="${esc(b.bl)}"
                    ${peut_lire("Delivery Note") ? "" : "style=\"display:none\""}
                    >${b.brouillon ? __("Ouvrir pour valider") : __("Ouvrir")}</button>
                  ${b.brouillon ? `<button type="button" class="btn btn-xs btn-primary"
                      style="margin-left:4px" data-valider-docs="1"
                      title="${__("Valide la commande et le bon de livraison sans les ouvrir")}"
                      >${__("✅ Valider")}</button>` : ""}
            </div>`;
        });
        zi.$wrapper.html(html);
        // Le « ✅ Valider » de la ligne BL — même geste que celui de la ligne
        // commande, branché sur la MÊME fonction (une zone, un branchement :
        // les deux boutons vivent dans deux wrappers distincts, un clic ne
        // déclenche donc qu'un seul appel serveur).
        zi.$wrapper.find("[data-valider-docs]").on("click", valider_documents);

        zi.$wrapper.find("[data-ouvrir-bl]").on("click", function () {
            const bl = $(this).attr("data-ouvrir-bl");
            frappe
                .require("/assets/customization_app/js/ouvrir_document.js")
                .then(() =>
                    customization_app.ouvrir_document("Delivery Note", bl, {
                        a_la_fermeture: rafraichir,
                    })
                );
        });
    }

    function brancher_boutons_zone() {
        // Le « ✅ Valider » de la ligne COMMANDE : sans ce branchement, il ne
        // se passait rien au clic tant qu'aucun BL n'existait (voir
        // valider_documents).
        d.fields_dict.zone.$wrapper.find("[data-valider-docs]").on("click", valider_documents);

        // Enregistrement du lien saisi à la main.
        const enregistrer_gmap = () => {
            const champ = d.fields_dict.zone.$wrapper.find("[data-gmap-champ]");
            const lien = (champ.val() || "").trim();
            if (!lien) {
                frappe.msgprint(__("Collez d'abord un lien Google Maps."));
                return;
            }
            frappe.db.set_value(frm.doctype, frm.docname, "google_map", lien)
                .then(() => {
                    frm.reload_doc && frm.reload_doc();
                    frappe.show_alert({ message: __("Position enregistrée."),
                                        indicator: "green" }, 5);
                    rafraichir();
                });
        };
        d.fields_dict.zone.$wrapper.find("[data-gmap-valider]").on("click", enregistrer_gmap);
        d.fields_dict.zone.$wrapper.find("[data-gmap-champ]").on("keydown", (e) => {
            if (e.key === "Enter") { e.preventDefault(); enregistrer_gmap(); }
        });

        d.fields_dict.zone.$wrapper.find("[data-gps]").on("click", function () {
            const $b = $(this);
            if (!navigator.geolocation) {
                frappe.msgprint(__("La géolocalisation n'est pas disponible sur cet appareil."));
                return;
            }
            $b.prop("disabled", true).text(__("Localisation…"));
            navigator.geolocation.getCurrentPosition(
                (pos) => {
                    const lien = `https://maps.google.com/?q=${pos.coords.latitude},${pos.coords.longitude}`;
                    // Écrit en base tout de suite : cloturer() relit le doc
                    // avant de sauver, la valeur du formulaire suivra.
                    frappe.db
                        .set_value(frm.doctype, frm.docname, "google_map", lien)
                        .then(() => {
                            ex.gmap = true;
                            rendre();
                            frm.reload_doc();
                            tache_maj_bouton_photos(frm);
                        });
                },
                (err) => {
                    $b.prop("disabled", false).text(__("📍 Ma position"));
                    frappe.msgprint(__("Position introuvable : {0}", [err.message || ""]));
                },
                { enableHighAccuracy: true, timeout: 15000 }
            );
        });

        d.fields_dict.zone.$wrapper.find("[data-slot]").on("click", function () {
            const slot = ex.slots[Number($(this).attr("data-slot"))];
            new frappe.ui.FileUploader({
                doctype: frm.doctype,
                docname: frm.docname,
                folder: "Home/Attachments",
                allow_multiple: !!slot.multiple,
                restrictions: { allowed_file_types: ["image/*"] },
                on_success: (file) => {
                    const fichiers = Array.isArray(file) ? file : [file];
                    if (window.flotte_position_capturer) window.flotte_position_capturer("photo", "Tache de travail", frm.docname);
                    Promise.all(
                        fichiers.map((f) =>
                            frappe.call({
                                method: "customization_app.cloture_tache.enregistrer_photo",
                                args: {
                                    tache: frm.docname,
                                    champ: slot.champ,
                                    file_url: f.file_url,
                                },
                            }).then((r) => {
                                if ((r.message || {}).deja) {
                                    frappe.show_alert({
                                        message: __("Cette photo est déjà enregistrée — chaque prise doit être une photo différente."),
                                        indicator: "orange",
                                    }, 6);
                                }
                            })
                        )
                    ).then(() =>
                        frappe
                            .call({
                                method: "customization_app.cloture_tache.exigences",
                                args: { tache: frm.docname },
                            })
                            .then((r) => {
                                ex = r.message || ex;
                                rendre();
                                // Garder le formulaire en phase avec la base :
                                // ses listes de photos viennent d'y changer.
                                frm.reload_doc();
                                tache_maj_bouton_photos(frm);
                            })
                    );
                },
            });
        });
    }

    rendre();
    d.show();
    tache_bouton_nouvelle_commande(d, ex, frm.docname || (frm.doc && frm.doc.name));
}

// « ➕ Créer une nouvelle commande » sous le champ Commande du dialogue :
// la commande s'ouvre en POPUP (fenêtre partagée ouvrir_document, la tâche
// reste derrière), pré-remplie avec le client de la tâche et le MAGASIN de
// l'employé affecté. À la fermeture, la commande créée est reprise dans le
// champ automatiquement.
function tache_bouton_nouvelle_commande(d, ex, tache) {
    const ctrl = d.fields_dict && d.fields_dict.commande;
    if (!ctrl || !ctrl.$wrapper) return;

    const derniere_commande = () =>
        frappe.db
            .get_list("Sales Order", {
                filters: ex.client ? { customer: ex.client } : {},
                order_by: "creation desc",
                limit: 1,
            })
            .then((r) => (r && r.length ? r[0].name : null));

    const $btn = $(
        `<button type="button" class="btn btn-xs btn-default" style="margin-top:4px">
            ➕ ${__("Créer une nouvelle commande")}</button>`
    ).appendTo(ctrl.$wrapper);

    // Technicien en écran simplifié (18/11/2026) : une commande en trois gestes — ses articles, le total, le
    // règlement (commande_technicien.js) — à la place du formulaire complet, qui reste accessible depuis cet écran.
    const simple = frappe.boot && frappe.boot.ecran_simplifie;
    const en_simple = !!(tache && simple && simple.sous_traitant === false && typeof window.commande_technicien === "function");

    $btn.on("click", (e) => {
        e.preventDefault();
        if (en_simple) {
            window.commande_technicien(tache, {
                cree: (nom) => {
                    d.set_value("commande", nom);
                    frappe.show_alert({ message: __("Commande {0} liée à la clôture", [nom]), indicator: "green" });
                },
                formulaire: () => formulaire_complet(),
            });
            return;
        }
        formulaire_complet();
    });

    const formulaire_complet = () => {
        derniere_commande().then((avant) => {
            const qs = new URLSearchParams(ex.nouvelle_commande || {}).toString();
            frappe
                .require("/assets/customization_app/js/ouvrir_document.js")
                .then(() => {
                    const dlg = customization_app.ouvrir_document("Sales Order", "new", {
                        url: `/app/sales-order/new${qs ? "?" + qs : ""}`,
                        titre: __("Nouvelle commande — {0}", [ex.client || ""]),
                        a_la_fermeture: () =>
                            derniere_commande().then((apres) => {
                                if (apres && apres !== avant) {
                                    d.set_value("commande", apres);
                                    frappe.show_alert({
                                        message: __("Commande {0} liée à la clôture", [apres]),
                                        indicator: "green",
                                    });
                                }
                            }),
                    });
                    // Date de livraison : la cascade client du formulaire la
                    // VIDE après les paramètres d'URL. On s'accroche à l'iframe
                    // ICI (fichier versionné — ouvrir_document.js part en
                    // frappe.require SANS suffixe, donc cache navigateur 12 h)
                    // et on REPOSE la date tant qu'elle est vide : la cascade
                    // peut finir après nous, la boucle a le dernier mot.
                    const date = (ex.nouvelle_commande || {}).delivery_date;
                    if (date && dlg && dlg.$body) {
                        dlg.$body.find("iframe").on("load", function () {
                            const win = this.contentWindow;
                            let tics = 0;
                            const minuteur = setInterval(() => {
                                try {
                                    const f = win.cur_frm;
                                    if (f && f.doc && f.is_new() && !f.doc.delivery_date) {
                                        f.set_value("delivery_date", date);
                                    }
                                } catch (e) {
                                    clearInterval(minuteur);
                                }
                                if (++tics > 20) clearInterval(minuteur);
                            }, 600);
                        });
                    }
                });
        });
    };
}
