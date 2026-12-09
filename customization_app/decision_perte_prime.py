"""Décisions explicites de la direction sur les pertes affectant une prime.

Chaque choix ajoute un événement conservé. Aucune écriture comptable ni aucun
versement n'est modifié ici ; le moteur de primes applique la dernière décision
uniquement lorsque son empreinte de sources correspond encore aux pertes.
"""
import copy
import hashlib
import hmac
import json
import math

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime

DOCTYPE = "Decision Perte Prime"
CHOIX = ("ht_moins_perte", "annuler_prime", "deduire_perte")
CHAMPS_LECTURE = ("name", "employee", "employee_name", "annee", "commande", "decision",
                  "source_empreinte", "decide_par", "decide_le", "remarque", "demande_empreinte",
                  "remplace_decision", "deduction_montant", "base_annuelle_montant",
                  "prime_cible_montant", "trimestre", "creation")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))


def empreinte(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _memes_empreintes(a, b):
    return bool(a and b and hmac.compare_digest(str(a), str(b)))


def _montant_fini(value, non_negatif=False):
    try:
        montant = float(value)
    except (TypeError, ValueError, OverflowError):
        montant = float("nan")
    if isinstance(value, bool) or not math.isfinite(montant) or (non_negatif and montant < 0):
        frappe.throw(_("Les montants de la décision doivent être finis et respecter le signe autorisé."))
    return flt(montant, 3)


def _verifier_montants_contexte(contexte):
    if contexte.get("trimestre") not in ("Q1", "Q2", "Q3", "Q4"):
        frappe.throw(_("Trimestre de décision invalide."))
    # Les trois choix peuvent modifier les droits annuels. Ce périmètre fait
    # partie de l'aperçu confirmé, y compris si un ancien appelant l'omettait.
    periodes = set(contexte.get("periodes_affectees") or []) | {contexte["trimestre"], "Annuelle"}
    if not periodes <= {"Q1", "Q2", "Q3", "Q4", "Annuelle"}:
        frappe.throw(_("Période de décision invalide."))
    contexte["periodes_affectees"] = sorted(periodes, key=lambda p: (p == "Annuelle", p))
    for choix in contexte.get("choix") or []:
        if choix.get("code") not in CHOIX:
            frappe.throw(_("Les choix de décision doivent être recalculés."))
        choix["deduction"] = _montant_fini(choix.get("deduction"), non_negatif=choix["code"] != "ht_moins_perte")
        choix["base_annuelle"] = _montant_fini(choix.get("base_annuelle"), non_negatif=True)
        if choix["code"] != "ht_moins_perte" and choix["base_annuelle"] != 0:
            frappe.throw(_("Seul le calcul HT moins perte peut conserver une base annuelle."))
        cible = choix.get("prime_cible")
        if choix["code"] == "deduire_perte" and cible is None:
            cible = 0
        choix["prime_cible"] = _montant_fini(cible, non_negatif=True)
        if choix["code"] != "ht_moins_perte" and choix["prime_cible"] != 0:
            frappe.throw(_("Les choix d'annulation doivent ramener la prime de la commande à zéro."))
        if choix["code"] == "deduire_perte":
            prime = _montant_fini(contexte.get("prime_commande"), non_negatif=True)
            perte = _montant_fini((contexte.get("perte") or {}).get("montant"), non_negatif=True)
            if choix["deduction"] != flt(prime + perte, 3):
                frappe.throw(_("Ce choix doit annuler la prime de la commande et déduire toute la perte."))
        choix["montant_avant"] = _montant_fini(choix.get("montant_avant"))
        choix["montant_apres"] = _montant_fini(choix.get("montant_apres"))
        if choix["montant_apres"] != flt(choix["montant_avant"] - choix["deduction"], 3):
            frappe.throw(_("L'effet de la décision doit être recalculé avant confirmation."))


def _verifier_droit():
    from customization_app.rapport_prime import _verifier_acces
    _verifier_acces()
    if not frappe.has_permission(DOCTYPE, "create"):
        frappe.throw(_("Vous ne pouvez pas décider de l'effet d'une perte sur les primes."), frappe.PermissionError)


def _perimetre(employee, annee, commande):
    if not isinstance(employee, str) or not employee.strip() or not isinstance(commande, str) or not commande.strip():
        frappe.throw(_("Précisez l'employé et la commande concernés."))
    valeur = str(annee).strip()
    if not valeur.isdigit() or not 2000 <= int(valeur) <= 2200:
        frappe.throw(_("Année de prime invalide."))
    return employee.strip(), int(valeur), commande.strip()


def lire_decisions(employee, annee):
    """Dernier événement par commande, sans réactiver une ancienne décision.

    Fonction interne : les API publiques et la lecture native du DocType sont
    réservées à la direction. Le rapport contrôle séparément l'employé visible.
    """
    if not frappe.db.table_exists(DOCTYPE):
        return {}
    if getattr(frappe.local, "decision_perte_lecture_courante", False):
        fields = ", ".join(f"`{f}`" for f in CHAMPS_LECTURE)
        rows = frappe.db.sql(f"""SELECT {fields} FROM `tabDecision Perte Prime`
                                WHERE employee=%s AND annee=%s
                                ORDER BY creation DESC, name DESC FOR UPDATE""",
                             (employee, cint(annee)), as_dict=True)
    else:
        rows = frappe.get_all(DOCTYPE, filters={"employee": employee, "annee": cint(annee)},
                              fields=list(CHAMPS_LECTURE), order_by="creation desc, name desc")
    out = {}
    for row in rows:
        out.setdefault(row["commande"], dict(row))
    return out


def _preparer(employee, annee, commande):
    from customization_app.rapport_prime import _contexte_decision_perte
    contexte = copy.deepcopy(_contexte_decision_perte(employee, annee, commande))
    if not isinstance(contexte, dict) or contexte.get("employee") != employee \
            or contexte.get("commande") != commande or cint(contexte.get("annee")) != annee:
        frappe.throw(_("La perte ne correspond pas à l'employé et à la commande demandés."))
    if not contexte.get("source_empreinte") or flt((contexte.get("perte") or {}).get("montant")) <= 0:
        frappe.throw(_("Aucune perte justifiée n'est disponible pour cette décision."))
    codes = [c.get("code") for c in contexte.get("choix") or []]
    if not codes or any(c not in CHOIX for c in codes) or len(codes) != len(set(codes)):
        frappe.throw(_("Les choix de décision doivent être recalculés."))
    _verifier_montants_contexte(contexte)
    contexte.pop("empreinte", None)
    contexte["empreinte"] = empreinte(contexte)
    return contexte


@frappe.whitelist()
def preparer(employee, annee, commande):
    """Aperçu courant, sans création d'une décision."""
    _verifier_droit()
    return _preparer(*_perimetre(employee, annee, commande))


def _verifier_arretes_courants(contexte):
    if contexte.get("periodes_bloquees"):
        frappe.throw(_("Une période concernée est déjà validée. Réouvrez son calcul avant de modifier cette décision."))
    if not frappe.db.table_exists("Arrete Prime"):
        return
    periodes = set(contexte.get("periodes_affectees") or []) | {contexte.get("trimestre"), "Annuelle"}
    rows = frappe.db.sql("""SELECT name, periode FROM `tabArrete Prime`
                             WHERE employee=%s AND annee=%s AND statut='Validé' FOR UPDATE""",
                         (contexte["employee"], contexte["annee"]), as_dict=True)
    if any(r.periode in periodes for r in rows):
        frappe.throw(_("Une période concernée vient d'être validée. Réouvrez son calcul avant de modifier cette décision."))


def _inserer(doc):
    precedent = getattr(frappe.local, "action_decision_perte_prime", None)
    frappe.local.action_decision_perte_prime = "enregistrer"
    try:
        return doc.insert()
    finally:
        frappe.local.action_decision_perte_prime = precedent


def _resultat(doc, idempotent=False):
    return {"name": doc.get("name"), "employee": doc.get("employee"), "annee": doc.get("annee"),
            "commande": doc.get("commande"), "decision": doc.get("decision"),
            "source_empreinte": doc.get("source_empreinte"), "decide_par": doc.get("decide_par"),
            "decide_le": str(doc.get("decide_le") or ""), "remarque": doc.get("remarque") or "",
            "deduction_montant": doc.get("deduction_montant"), "trimestre": doc.get("trimestre"),
            "base_annuelle_montant": doc.get("base_annuelle_montant"),
            "prime_cible_montant": doc.get("prime_cible_montant"),
            "idempotent": idempotent}


@frappe.whitelist(methods=["POST"])
def enregistrer(employee, annee, commande, decision, empreinte=None, remarque=""):
    """Enregistre un choix issu de l'aperçu ; un rejeu identique ne le double pas."""
    _verifier_droit()
    employee, annee, commande = _perimetre(employee, annee, commande)
    if decision not in CHOIX:
        frappe.throw(_("Choix de décision invalide."))
    if not isinstance(remarque, str) or len(remarque) > 4000:
        frappe.throw(_("Le commentaire doit contenir au maximum 4 000 caractères."))
    from customization_app.arrete_prime import _verrouiller
    _verrouiller(employee)
    lecture_precedente = getattr(frappe.local, "decision_perte_lecture_courante", False)
    frappe.local.decision_perte_lecture_courante = True
    try:
        contexte = _preparer(employee, annee, commande)
        actuelle = lire_decisions(employee, annee).get(commande)
        disponible = {c["code"] for c in contexte["choix"]}
        if decision not in disponible:
            frappe.throw(_("Ce choix n'est plus disponible. Actualisez l'aperçu."))
        choix = next(c for c in contexte["choix"] if c["code"] == decision)
        identique = bool(actuelle and actuelle["decision"] == decision and
                         _memes_empreintes(actuelle["source_empreinte"], contexte["source_empreinte"]))
        meme_effet = bool(identique and actuelle.get("deduction_montant") is not None and
                          flt(actuelle["deduction_montant"], 3) == choix["deduction"] and
                          actuelle.get("base_annuelle_montant") is not None and
                          flt(actuelle["base_annuelle_montant"], 3) == choix["base_annuelle"] and
                          actuelle.get("prime_cible_montant") is not None and
                          flt(actuelle["prime_cible_montant"], 3) == choix["prime_cible"] and
                          actuelle.get("trimestre") == contexte["trimestre"])
        # Le rejeu d'une confirmation déjà enregistrée rend le montant historique,
        # même si le calcul a évolué depuis. Un nouvel aperçu peut confirmer un
        # nouveau montant pour le même choix, sans écraser l'ancien événement.
        if identique and (_memes_empreintes(empreinte, actuelle.get("demande_empreinte")) or
                          (meme_effet and _memes_empreintes(empreinte, contexte["empreinte"]))):
            return _resultat(actuelle, idempotent=True)
        _verifier_arretes_courants(contexte)
        if not _memes_empreintes(empreinte, contexte["empreinte"]):
            frappe.throw(_("Le calcul ou la décision a changé. Actualisez l'aperçu avant d'enregistrer."))
        doc = frappe.get_doc({
            "doctype": DOCTYPE, "employee": employee, "employee_name": contexte.get("employee_name"),
            "annee": annee, "commande": commande, "decision": decision,
            "deduction_montant": choix["deduction"], "trimestre": contexte["trimestre"],
            "base_annuelle_montant": choix["base_annuelle"], "prime_cible_montant": choix["prime_cible"],
            "source_empreinte": contexte["source_empreinte"], "demande_empreinte": empreinte,
            "decide_par": frappe.session.user, "decide_le": now_datetime(), "remarque": remarque.strip(),
            "remplace_decision": actuelle["name"] if actuelle else None, "contexte_json": _json(contexte),
        })
        _inserer(doc)
        return _resultat(doc)
    finally:
        frappe.local.decision_perte_lecture_courante = lecture_precedente
