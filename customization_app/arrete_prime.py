"""Validation explicite des primes : calcul et preuves conservés, versements toujours actualisés.

Aucune clôture automatique et aucune écriture de paiement. Une période validée reste
stable jusqu'à sa réouverture motivée ; la comparaison au calcul courant reste visible.
"""
import copy
import hashlib
import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime, nowdate

DOCTYPE = "Arrete Prime"
PERIODES = ("Q1", "Q2", "Q3", "Q4", "Annuelle")
CHAMPS_TRIMESTRE = (
    "brut", "coefficient", "calcule", "calcule_vente", "calcule_mo",
    "calcule_construction", "calcule_objectifs", "commandes", "taches", "machines",
    "coefficient_remarque", "appreciation", "deduction_pertes", "calcule_avant_pertes",
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))


def empreinte(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def fin_periode(annee, periode):
    annee = cint(annee)
    if annee < 2000 or annee > 2200 or periode not in PERIODES:
        frappe.throw(_("Année ou période de prime invalide."))
    return f"{annee}-{dict(Q1='03-31', Q2='06-30', Q3='09-30', Q4='12-31', Annuelle='12-31')[periode]}"


def _verifier_droit():
    from customization_app.rapport_prime import _verifier_acces
    _verifier_acces()
    if not frappe.has_permission(DOCTYPE, "create"):
        frappe.throw(_("Vous ne pouvez pas valider les primes."), frappe.PermissionError)


def _actifs(employee, annee):
    if not frappe.db.table_exists(DOCTYPE):
        return []
    return frappe.get_all(DOCTYPE, filters={"employee": employee, "annee": cint(annee), "statut": "Validé"},
                          fields=["name", "periode", "calcul_json", "valide_le", "valide_par", "montant"],
                          order_by="creation asc")


def _validation(row, courant):
    return {"name": row["name"], "date": str(row["valide_le"]), "par": row["valide_par"],
            "montant": flt(row["montant"], 3), "calcul_actuel": flt(courant, 3),
            "ecart": flt(flt(courant) - flt(row["montant"]), 3)}


def appliquer_arretes(synthese, arretes):
    """PURE : conserve les droits approuvés mais jamais un ancien solde de versements."""
    s = copy.deepcopy(synthese)
    par_periode = {r["periode"]: r for r in arretes}
    for t in s.get("trimestres", []):
        row = par_periode.get(t["code"])
        if not row:
            continue
        data = json.loads(row["calcul_json"])
        t["validation"] = _validation(row, t["calcule"])
        t.update(data["montants"])
        t["deduction_pertes"] = flt(data["montants"].get("deduction_pertes"), 3)
        t["reste"] = flt(flt(t["calcule"]) - flt(t["verse"]), 3)
    cumul = verse = brut = 0.0
    for t in s.get("trimestres", []):
        if t["ouvert"]:
            cumul += flt(t["calcule"])
            verse += flt(t["verse"])
            brut += flt(t["brut"])
        t.update(cumul_calcule=flt(cumul, 3), cumul_verse=flt(verse, 3), cumul_reste=flt(cumul - verse, 3))
    s.update(total_calcule=flt(cumul, 3), total_brut=flt(brut, 3), reste=flt(cumul - flt(s["total_verse"]), 3))
    s["total_deduction_pertes"] = flt(sum(flt(t.get("deduction_pertes")) for t in s.get("trimestres", []) if t["ouvert"]), 3)
    for total, champ in (("total_vente", "calcule_vente"), ("total_mo", "calcule_mo"),
                         ("total_construction", "calcule_construction"), ("total_objectifs", "calcule_objectifs")):
        s[total] = flt(sum(flt(t.get(champ)) for t in s.get("trimestres", []) if t["ouvert"]), 3)
    row = par_periode.get("Annuelle")
    if row:
        from customization_app.rapport_prime import suivre_echeancier
        courant = flt(s.get("total_annuelle"))
        controle_actuel = (s.get("annuelle") or {}).get("controle") or s.get("controle") or {}
        annuelle = json.loads(row["calcul_json"])["montants"]
        annuelle["controle"] = controle_actuel
        annuelle["validation"] = _validation(row, courant)
        annuelle["verse"] = flt(s.get("annuelle_verse"), 3)
        annuelle["reste"] = flt(annuelle["montant"] - annuelle["verse"], 3)
        annuelle["echeancier"] = suivre_echeancier(annuelle.get("echeancier") or [], annuelle["verse"])
        s.update(annuelle=annuelle, total_annuelle=annuelle["montant"], annuelle_reste=annuelle["reste"])
    return s


def appliquer(employee, annee, synthese):
    rows = _actifs(employee, annee)
    s = appliquer_arretes(synthese, rows) if rows else synthese
    s["peut_valider"] = bool(frappe.db.table_exists(DOCTYPE) and frappe.has_permission(DOCTYPE, "create"))
    return s


def _capture(detail, annee, periode, regles):
    if periode == "Annuelle":
        a = detail.get("annuelle")
        if not a:
            frappe.throw(_("Aucune prime annuelle n'est définie pour cet employé."))
        montants = {k: v for k, v in a.items() if k not in ("verse", "reste", "validation")}
        montants["echeancier"] = [{k: v for k, v in e.items() if k not in ("verse", "reste")}
                                  for e in a.get("echeancier") or []]
        controle = detail.get("controle") or {}
    else:
        t = next(t for t in detail["trimestres"] if t["code"] == periode)
        montants = {k: t.get(k) for k in CHAMPS_TRIMESTRE}
        controle = t.get("controle") or {}
    preuves = {k: sorted([l for l in detail.get(k) or [] if l.get("trimestre") and
                    (periode == "Annuelle" or l.get("trimestre") == periode)], key=_json)
               for k in ("lignes", "taches", "machines")}
    return {"version": 1, "employee": detail["employee"], "employee_name": detail["employee_name"],
            "annee": cint(annee), "periode": periode, "mode": detail.get("mode"),
            "montants": montants, "controle": controle, "preuves": preuves, "regles": regles}


def _preparer(employee, annee, periode):
    from customization_app import rapport_prime as p
    fin = fin_periode(annee, periode)
    detail = p._detail_employe(cint(annee), employee)
    if not detail or detail["employee"] != employee:
        frappe.throw(_("Employé introuvable dans le calcul."))
    snapshot = _capture(detail, annee, periode, p._regles(p._config()))
    snapshot["currency"] = frappe.get_cached_value("Company", frappe.defaults.get_global_default("company"),
                                                   "default_currency") or "TND"
    blocages = []
    stock = snapshot["montants"].get("ecarts_stock")
    if periode == "Annuelle" and stock and stock.get("montant") is None:
        blocages.append(stock["attente"])
    if getdate(fin) >= getdate(nowdate()):
        blocages.append("La période doit être terminée avant sa validation.")
    if cint(snapshot["controle"].get("nb_a_verifier")):
        blocages.append("Des livraisons ou règlements restent à vérifier pour cette période.")
    if detail.get("configuration_a_verifier") or detail.get("droits_non_configures") or detail.get("mode") == p.MODE_EXCLU:
        blocages.append("Le mode de prime de cet employé doit être vérifié avant validation.")
    active = next((r for r in _actifs(employee, annee) if r["periode"] == periode), None)
    if active:
        blocages.append("Cette période est déjà validée. Réouvrez-la pour réviser son montant.")
    montant = snapshot["montants"].get("montant" if periode == "Annuelle" else "calcule")
    return {"employee": employee, "annee": cint(annee), "periode": periode, "fin": fin,
            "manques_a_confirmer": flt(stock.get("manques"), 3) if stock and stock.get("precision_stock") else 0,
            "montant": flt(montant, 3), "empreinte": empreinte(snapshot), "bloquants": blocages,
            "peut_valider": not blocages, "validation": _validation(active, montant) if active else None}, snapshot


@frappe.whitelist()
def preparer(employee, annee, periode):
    _verifier_droit()
    return _preparer(employee, cint(annee), periode)[0]


def _verrouiller(employee):
    # Même verrou pour validation et réouverture : deux validations concurrentes ne coexistent pas.
    if not frappe.db.sql("SELECT name FROM `tabEmployee` WHERE name=%s FOR UPDATE", employee):
        frappe.throw(_("Employé introuvable."))


def _enregistrer(doc, action):
    # Garde serveur : un JSON de document reçu par REST ne peut pas fabriquer cette autorisation.
    precedent = getattr(frappe.local, "action_arrete_prime", None)
    frappe.local.action_arrete_prime = action
    try:
        return doc.insert() if action == "valider" else doc.save()
    finally:
        frappe.local.action_arrete_prime = precedent


@frappe.whitelist(methods=["POST"])
def valider(employee, annee, periode, empreinte=None, commentaire=None, manques_confirmes=0):
    _verifier_droit()
    _verrouiller(employee)
    # Lecture courante, même si les contrôles d'accès ont déjà ouvert une vue
    # REPEATABLE READ avant d'attendre le verrou de l'employé.
    actifs = frappe.db.sql("""SELECT name FROM `tabArrete Prime`
                            WHERE employee=%s AND annee=%s AND periode=%s AND statut='Validé'
                            FOR UPDATE""", (employee, cint(annee), periode))
    if actifs:
        frappe.throw(_("Cette période est déjà validée. Actualisez son état."))
    preview, snapshot = _preparer(employee, cint(annee), periode)
    if preview["bloquants"]:
        frappe.throw(" ".join(preview["bloquants"]))
    if not empreinte or empreinte != preview["empreinte"]:
        frappe.throw(_("Le calcul a changé. Actualisez l'aperçu avant de valider."))
    if preview.get("manques_a_confirmer") and not cint(manques_confirmes):
        frappe.throw(_("Confirmez les manques retenus après vérification des BL et des transferts."))
    doc = frappe.get_doc({"doctype": DOCTYPE, "employee": employee, "employee_name": snapshot["employee_name"],
                          "annee": cint(annee), "periode": periode, "statut": "Validé",
                          "montant": preview["montant"], "empreinte": preview["empreinte"],
                          "calcul_json": _json(snapshot), "valide_le": now_datetime(),
                          "valide_par": frappe.session.user, "commentaire": commentaire or ""})
    _enregistrer(doc, "valider")
    return _validation(doc.as_dict(), doc.montant)


@frappe.whitelist(methods=["POST"])
def reouvrir(name, motif):
    _verifier_droit()
    if not (motif or "").strip():
        frappe.throw(_("Indiquez le motif de réouverture."))
    employee = frappe.db.get_value(DOCTYPE, name, "employee")
    if not employee:
        frappe.throw(_("Validation introuvable."))
    _verrouiller(employee)
    doc = frappe.get_doc(DOCTYPE, name, for_update=True)
    if doc.statut != "Validé":
        frappe.throw(_("Cette période a déjà été réouverte."))
    doc.update({"statut": "Réouvert", "reouvert_le": now_datetime(), "reouvert_par": frappe.session.user,
                "motif_reouverture": motif.strip()})
    _enregistrer(doc, "reouvrir")
    return {"name": doc.name, "statut": doc.statut}
