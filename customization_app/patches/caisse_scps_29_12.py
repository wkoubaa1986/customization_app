"""Expliquer 151 DT déjà comptés et collectés, sans toucher à la remise ni régénérer le PDF d'origine."""
import json

import frappe
from frappe.utils import now_datetime

from customization_app import argent_liquide, caisse_encaissement_dettes as dettes, caisse_sans_client, echeancier
from customization_app.patches.caisse_reprises_29_12 import JOUR, executer, exiger, lire, reception

CAISSE, CLOTURE = "Jamel Aloui", "CLO-2944"
CLIENT, FACTURE = "SCPS.Tn", "ACC-SINV-2026-01784"
DETTE, SANS_CLIENT = 92.665, 58.335
DETTES = {
    "ACC-PAY-2026-07999": ("SAL-ORD-2026-03648", [4.371]),
    "ACC-PAY-2026-07625-1": ("dinars timbre fiscale", [0.193, 0.772]),
    "ACC-PAY-2026-07675": ("SAL-ORD-2026-03647", [87.329]),
}
PRISES = {"ACC-PAY-2026-" + n: m for n, m in (
    ("09247", 1530), ("09246", 95), ("09249", 79.5), ("09229", 376), ("09248", 152))}
SCRIPTS = (("generartion_list dette", "After Save"), ("Traitement des encaissement", "After Submit"))


def cloture_attendue(cl):
    if not (cl.name == CLOTURE and cl.caisse == CAISSE and str(cl.date_cloture) == JOUR
            and cl.docstatus == 1 and cl.statut == "Validée" and not cl.validation_seule
            and (cl.collecte_par or "").startswith("aquaworld.servicing@")
            and str(cl.collecte_le)[:19] == JOUR + " 18:07:50"
            and not cl.solde_ouverture and not cl.apports_especes and not cl.fond_conserve
            and cl.encaissements_especes == 2232.500 and cl.depenses_especes == 48.920
            and cl.solde_theorique == 2183.580 and cl.ecart == 151.020
            and cl.especes_comptees == cl.especes_remises == cl.especes_recues == 2334.600
            and " ".join((cl.note or "").lower().split()) == "151 dt facture scps"):
        return False
    try:
        prises = json.loads(cl.paiements_pris)
    except (ValueError, TypeError):
        return False
    return (isinstance(prises, list) and len(prises) == len(PRISES)
            and all(isinstance(p, dict) and p.get("mode") == "Espèces" for p in prises)
            and {p.get("name"): p.get("montant") for p in prises} == PRISES)


def dette_attendue(pe):
    ref, parts = DETTES[pe.name]
    return (pe.docstatus == 1 and pe.payment_type == "Receive" and pe.party_type == "Customer"
            and pe.party == CLIENT and pe.mode_of_payment == "Dette non payée"
            and pe.paid_to == dettes.COMPTE_DETTES and pe.reference_no == ref
            and not pe.custom_cloture_caisse and not pe.custom_exclu_caisse
            and pe.paid_amount == round(sum(parts), 3) and not pe.unallocated_amount
            and all(r.reference_doctype == "Sales Invoice" and r.reference_name == FACTURE for r in pe.references)
            and sorted(r.allocated_amount for r in pe.references) == parts)


def facture_soldee(f):
    return (f.docstatus == 1 and f.customer == CLIENT and f.status == "Paid" and not f.outstanding_amount
            and str(f.posting_date) == "2026-09-30" and f.grand_total == 151)


def _solde_client():
    solde = frappe.db.sql("""SELECT SUM(debit - credit) FROM `tabGL Entry`
        WHERE is_cancelled=0 AND account='Débiteurs - A&S' AND party_type='Customer' AND party=%s""", (CLIENT,))
    return round(float(solde[0][0] or 0), 3)


def _soldes():
    # L'encaissement peut réémettre des paiements antérieurs. Contrôler leur effet net
    # au grand livre avant de corriger les chiffres figés, y compris les espèces déjà réglées.
    comptes = (argent_liquide.COMPTE_ESPECES, dettes.COMPTE_DETTES, caisse_sans_client.DEFAULT_DEBIT_ACCOUNT)
    par_compte = dict(frappe.db.sql("""SELECT account, SUM(debit - credit) FROM `tabGL Entry`
        WHERE is_cancelled=0 AND account IN %s GROUP BY account""", (comptes,)))
    return tuple(round(float(par_compte.get(c, 0)) * 1000) for c in comptes)


def _verifier_dossier(cl):
    exiger(cloture_attendue(cl), "clôture déjà corrigée ou état du comptage ou de la collecte différent")
    liees = frappe.db.sql("""SELECT name, paid_amount FROM `tabPayment Entry`
        WHERE custom_cloture_caisse=%s AND docstatus=1 AND mode_of_payment='Espèces'
          AND IFNULL(custom_exclu_caisse,0)=0 FOR UPDATE""", (CLOTURE,))
    exiger(dict(liees) == PRISES, "les cinq paiements ne sont plus liés au comptage")
    exiger(not [a for a in argent_liquide.apports(JOUR, JOUR) if a["caisse"] == CAISSE],
           "un apport existe déjà ce jour-là")
    exiger(facture_soldee(lire("Sales Invoice", FACTURE)) and _solde_client() == -33,
           "facture ou solde du client différent")
    autres = frappe.db.sql("""SELECT pe.name, SUM(r.allocated_amount)
        FROM `tabPayment Entry Reference` r JOIN `tabPayment Entry` pe ON pe.name=r.parent
        WHERE pe.docstatus=1 AND r.reference_doctype='Sales Invoice' AND r.reference_name=%s
          AND pe.name NOT IN %s GROUP BY pe.name""", (FACTURE, tuple(DETTES)))
    exiger(dict(autres).get("ACC-PAY-2026-08720") == 44.983 and dict(autres).get("ACC-PAY-2026-07997") == 13.317
           and round(sum(m for _, m in autres), 3) == SANS_CLIENT, "les autres règlements ont changé")
    for nom in sorted(DETTES):
        pe = lire("Payment Entry", nom)
        exiger(dette_attendue(pe), f"dette ou allocation différente pour {nom}")
        if pe.reference_no.startswith("SAL-ORD-"):
            commande = lire("Sales Order", pe.reference_no)
            exiger(commande.docstatus == 1 and commande.customer == CLIENT
                   and [l.payment_amount for l in commande.payment_schedule
                        if l.mode_of_payment == "Dette non payée"] == [pe.paid_amount],
                   f"échéancier différent pour {nom}")
    exiger({d.name for d in dettes._dettes(CLIENT)} == set(DETTES), "liste de dettes différente")
    titulaires = frappe.get_all("Employee", filters={"employee_name": CAISSE, "status": "Active",
                                                    "custom_sous_traitant": 0}, pluck="user_id")
    exiger(len(titulaires) == 1 and (titulaires[0] or "").startswith("jimmyks007@")
           and frappe.db.get_value("User", titulaires[0], "enabled"), "titulaire différent")
    return titulaires[0]


def _encaisser():
    scripts = []
    for nom, evenement in SCRIPTS:
        script = lire("Server Script", nom)
        exiger(not script.disabled and script.script_type == "DocType Event"
               and script.reference_doctype == "Encaissement Paiement" and script.doctype_event == evenement,
               f"script {nom} inactif ou différent")
        scripts.append(script)
    lignes = dettes._valider_paiements([{"mode": "Espèces", "montant": DETTE}])
    doc, _, selection, montant = dettes._preparer(CLIENT, lignes, list(DETTES), JOUR)
    exiger(selection == montant == DETTE, "le montant à encaisser a changé")
    # run_server_script_for_doc_event ne lance rien pendant migrate. En recette hors
    # migration les événements Frappe ordinaires les exécutent déjà. Jamais deux passages.
    migration = frappe.flags.in_migrate
    doc.insert(ignore_permissions=True)
    if migration:
        scripts[0].execute_doc(doc)
    doc.flags.ignore_permissions = True
    doc.submit()
    if migration:
        scripts[1].execute_doc(doc)
    return doc.name


def _paiement(enc, titulaire):
    noms = frappe.get_all("Payment Entry", filters={"reference_no": enc, "docstatus": 1}, pluck="name")
    if len(noms) != 1 or dettes._dettes(CLIENT):
        raise ValueError("Paiement unique introuvable ou dette encore présente après l’encaissement.")
    pe = frappe.get_doc("Payment Entry", noms[0], for_update=True)
    # Le script peut recréer la facture en reprenant les échéanciers des deux commandes.
    factures = {r.reference_name for r in pe.references if r.reference_doctype == "Sales Invoice"}
    if (not reception(pe, CLIENT, DETTE, enc, titulaire) or len(factures) != 1
            or round(sum(r.allocated_amount for r in pe.references if r.reference_doctype == "Sales Invoice"), 3) != DETTE
            or not facture_soldee(frappe.get_doc("Sales Invoice", next(iter(factures)))) or _solde_client() != -33):
        raise ValueError("Paiement, imputation à la facture ou solde client incorrect après l’encaissement.")
    return pe.name


def _marquees():
    # Champ texte : la marque vaut « 1 » en base.
    return set(frappe.db.get_all("Sales Order", filters={"custom_outil_de_paiement": "1"}, pluck="name"))


def _demarquer(avant):
    """« Traitement des encaissement » marque les commandes qu'il enregistre (`custom_outil_de_paiement`), et c'est
    le script « re-generate payment after sales order » qui retire la marque à l'enregistrement. En migration ce
    second script ne tourne pas : la marque resterait, et la prochaine modification à la main de ces commandes
    sauterait une fois la régénération de leurs paiements. On fait donc ici ce qu'il fait, rien de plus."""
    for nom in sorted(_marquees() - avant):
        frappe.db.set_value("Sales Order", nom, "custom_outil_de_paiement", 0, update_modified=False)
    if _marquees() - avant:
        raise ValueError("Une commande garde la marque de l’outil de paiement après l’encaissement.")


def correction(cl, enc, paiement, ecriture, quand):
    prises = json.loads(cl.paiements_pris)
    prises.append({"name": paiement, "mode": "Espèces", "montant": DETTE})
    attendu = round(cl.solde_theorique + DETTE + SANS_CLIENT, 3)
    trace = (f"[{quand}] Reprise du 29/12/2026 sur décision de Wassim · {enc} / {paiement} "
             f"+92,665 DT de dettes SCPS, {ecriture} +58,335 DT sans client. "
             "Encaissements 2 232,500 → 2 325,165, apports 0 → 58,335, théorique 2 183,580 → 2 334,580, "
             "écart +151,020 → +0,020 DT. Comptage, remise, collecte et PDF d’origine inchangés.")
    return {"encaissements_especes": round(cl.encaissements_especes + DETTE, 3),
            "apports_especes": SANS_CLIENT, "solde_theorique": attendu, "ecart": round(cl.especes_comptees - attendu, 3),
            "paiements_pris": json.dumps(prises, ensure_ascii=False),
            "echanges": ((cl.echanges or "") + "\n" + trace).strip()}


def _reprendre():
    cl = lire("Cloture Caisse", CLOTURE)
    titulaire = _verifier_dossier(cl)
    avant = _soldes()
    precedent = frappe.session.user
    outil = frappe.flags.get(echeancier.DRAPEAU_OUTIL)
    try:
        frappe.set_user(titulaire)
        marquees = _marquees()
        enc = _encaisser()
        _demarquer(marquees)
        paiement = _paiement(enc, titulaire)
        je = caisse_sans_client.enregistrer(titulaire, JOUR, SANS_CLIENT,
                                             f"Espèces déjà collectées le 29/12/2026 · {CLOTURE} · part sans dette",
                                             cloture=CLOTURE)
    finally:
        frappe.flags[echeancier.DRAPEAU_OUTIL] = outil
        frappe.set_user(precedent)

    # Ne pas rejouer la collecte ni délier un paiement hérité. Seule la nouvelle PE entre
    # dans la liste des prises. L'écriture est déjà un apport, hors des entrées du collecteur.
    if tuple(fin - debut for debut, fin in zip(avant, _soldes())) != (151000, -92665, -58335):
        raise ValueError("Mouvements inattendus des comptes Espèces, Dettes ou temporaire.")
    apports = [a for a in argent_liquide.apports(JOUR, JOUR) if a["caisse"] == CAISSE]
    if [(a["name"], a["montant"]) for a in apports] != [(je, SANS_CLIENT)]:
        raise ValueError("L’apport sans client n’est pas rangé une seule fois dans la caisse attendue.")
    frappe.db.set_value("Payment Entry", paiement, "custom_cloture_caisse", CLOTURE, update_modified=False)
    frappe.db.set_value("Cloture Caisse", CLOTURE, correction(cl, enc, paiement, je, str(now_datetime())[:16]))
    return f"{CLOTURE} corrigée · {enc}, {paiement}, {je} · écart restant +0,020 DT"


def execute():
    executer("scps", _reprendre)
