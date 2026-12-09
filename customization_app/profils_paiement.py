"""Catalogue et affectations de crédit, séparés des règlements de payment_schedule.

Config Prime reste l'unique source des affectations groupe/client. Un profil en
tiers conserve les jours de dette existants utilisés par le plafond automatique.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import re

import frappe
from frappe.utils import cint, getdate, nowdate

from customization_app import clients_b2b, relance_responsable

PROFILS = {
    "30_100": {"nom": "Remise à 30 jours · banque à 100 jours", "type": "simple", "depart": "livraison", "jours_remise": 30, "jours_banque": 100, "delais": []},
    "15_100": {"nom": "Remise à 15 jours · banque à 100 jours", "type": "simple", "depart": "livraison", "jours_remise": 15, "jours_banque": 100, "delais": []},
    "15_45": {"nom": "Remise à 15 jours · banque à 45 jours", "type": "simple", "depart": "livraison", "jours_remise": 15, "jours_banque": 45, "delais": []},
    "15_60": {"nom": "Remise à 15 jours · banque à 60 jours", "type": "simple", "depart": "livraison", "jours_remise": 15, "jours_banque": 60, "delais": []},
    "tiers_livraison": {"nom": "Trois tiers à 30/60/90 jours après livraison", "type": "tiers", "depart": "livraison", "jours_remise": None, "jours_banque": None, "delais": [30, 60, 90]},
    "tiers_fin_mois": {"nom": "Trois tiers à 30/60/90 jours après fin du mois de livraison", "type": "tiers", "depart": "fin_mois", "jours_remise": None, "jours_banque": None, "delais": [30, 60, 90]},
}
CHILDREN = ("Config Prime Politique Paiement", "Config Prime Accord Paiement")


def catalogue():
    """PURE : une copie, afin qu'un appelant ne modifie pas le catalogue partagé."""
    return [dict(deepcopy(profil), id=identifiant) for identifiant, profil in PROFILS.items()]


def appliquer_profil(regle):
    """PURE. Enrichit une copie ; sans profil, les anciennes règles restent valides."""
    if regle is None:
        return None
    copie = deepcopy(dict(regle))
    identifiant = copie.get("profil_paiement")
    if not identifiant:
        return copie
    if not isinstance(identifiant, str) or identifiant not in PROFILS:
        raise ValueError("Profil de paiement inconnu.")
    profil = PROFILS[identifiant]
    copie.update(profil=identifiant, type_profil=profil["type"], depart_delai=profil["depart"],
                 delais_tranches=list(profil["delais"]), libelle_profil=profil["nom"])
    if profil["type"] == "simple":
        copie.update(jours_dette=profil["jours_remise"], jours_echeance=profil["jours_banque"])
    return copie


def _lecture():
    if not relance_responsable.peut_affecter():
        clients_b2b._guard()


def _ecriture():
    if not relance_responsable.peut_affecter():
        frappe.throw("Les profils de paiement se règlent par la direction ou le rôle Banque.", frappe.PermissionError)
    if not all(frappe.get_meta(dt).has_field("profil_paiement") for dt in CHILDREN):
        frappe.throw("Les champs des profils de paiement doivent être installés avant l'affectation.")


def _profil(identifiant):
    if not isinstance(identifiant, str) or identifiant not in PROFILS:
        frappe.throw("Choisissez un profil de paiement du catalogue.")
    return PROFILS[identifiant]


def _regle(ligne):
    if ligne is None:
        return None
    return appliquer_profil({"profil_paiement": ligne.get("profil_paiement") or None,
                            "jours_dette": cint(ligne.get("jours_dette")),
                            "jours_echeance": cint(ligne.get("jours_echeance"))})


def _regle_groupe(cfg, groupe):
    defaut = None
    for ligne in cfg.get("politique_paiement") or []:
        if ligne.customer_group == groupe:
            return _regle(ligne)
        if not ligne.customer_group:
            defaut = _regle(ligne)
    return defaut


def _actif(ligne, jour):
    return not ligne.get("valable_jusqu_au") or getdate(ligne.valable_jusqu_au) >= getdate(jour)


def _regle_actuelle(cfg, client, groupe, jour):
    accord = next((l for l in cfg.get("accords_paiement") or [] if l.customer == client and _actif(l, jour)), None)
    return _regle(accord) if accord else _regle_groupe(cfg, groupe)


def _verrouiller(expected_modified):
    if not expected_modified:
        frappe.throw("Rafraîchissez les profils de paiement avant d'enregistrer.", frappe.TimestampMismatchError)
    # Singleton : ses lignes tabSingles constituent un verrou commun à toutes les
    # affectations, y compris deux clients ou deux groupes modifiés simultanément.
    frappe.db.sql("SELECT field FROM tabSingles WHERE doctype=%s FOR UPDATE", ("Config Prime",))
    cfg = frappe.get_doc("Config Prime")
    if str(cfg.modified) != str(expected_modified):
        frappe.throw("Les profils ont changé depuis votre lecture. Rafraîchissez avant d'enregistrer.", frappe.TimestampMismatchError)
    return cfg


def _jours_base(regle, profil, valeur=None):
    if profil["type"] == "simple":
        return profil["jours_remise"]
    if regle is not None:
        # Un changement de profil en tiers ne recalcule pas l'horizon du plafond.
        actuel = cint(regle["jours_dette"])
        if valeur not in (None, "") and _entier(valeur) != actuel:
            frappe.throw("Le profil en tiers conserve la base actuelle du plafond. Ne modifiez pas ce délai ici.")
        return actuel
    if valeur in (None, ""):
        frappe.throw("Indiquez explicitement la base du plafond en jours : aucune règle actuelle. Zéro signifie paiement comptant.")
    return _entier(valeur)


def _entier(value):
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,4}", str(value).strip()):
        frappe.throw("La base du plafond doit être un nombre entier positif ou nul.")
    return int(value)


def _fin(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        frappe.throw("La date de fin doit respecter le format AAAA-MM-JJ.")
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError()
        jour = date.fromisoformat(value)
    except ValueError:
        frappe.throw("La date de fin doit respecter le format AAAA-MM-JJ.")
    if jour < getdate(nowdate()):
        frappe.throw("La date de fin ne peut pas être antérieure à aujourd'hui.")
    return str(jour)


def _sauver(cfg):
    cfg.save()  # Permissions et validations habituelles, sans ignore_permissions.
    frappe.clear_document_cache("Config Prime", "Config Prime")
    for key in list(frappe.flags):
        if key.startswith("_plafonds_b2b_") or key in ("_prime_dettes", "_prime_dettes_pieces"):
            frappe.flags.pop(key, None)
    return tableau()


@frappe.whitelist(methods=["POST"])
def tableau():
    """Lecture de réglages uniquement : aucun recalcul de plafond ni de dette."""
    _lecture()
    cfg = frappe.get_doc("Config Prime")
    jour = nowdate()
    clients = frappe.get_all("Customer", fields=["name", "customer_name", "customer_group"],
                             order_by="customer_name,name", limit_page_length=0)
    fiches = {c.name: c for c in clients}
    regles = {l.customer_group or "": l for l in cfg.get("politique_paiement") or []}
    noms = set(frappe.get_all("Customer Group", filters={"is_group": 0}, pluck="name", limit_page_length=0))
    noms.update(k for k in regles if k)
    groupes = []
    for nom in sorted(noms) + [""]:
        ligne = regles.get(nom)
        regle = _regle(ligne) or _regle_groupe(cfg, nom)
        groupes.append({"customer_group": nom, "profil_paiement": (ligne.get("profil_paiement") or None) if ligne else None,
                        "regle": regle, "jours_base_plafond": regle["jours_dette"] if regle else None})
    accords = []
    for ligne in cfg.get("accords_paiement") or []:
        fiche = fiches.get(ligne.customer) or {}
        regle = _regle(ligne)
        accords.append({"customer": ligne.customer, "customer_name": fiche.get("customer_name") or ligne.customer,
                        "customer_group": fiche.get("customer_group"),
                        "profil_paiement": ligne.get("profil_paiement") or None, "regle": regle,
                        "jours_base_plafond": regle["jours_dette"],
                        "valable_jusqu_au": str(ligne.valable_jusqu_au) if ligne.valable_jusqu_au else None,
                        "remarque": ligne.remarque or "", "actif": _actif(ligne, jour)})
    return {"modified": str(cfg.modified), "peut_modifier": relance_responsable.peut_affecter(),
            "profils": catalogue(), "groupes": groupes, "clients": clients, "accords": accords}


@frappe.whitelist(methods=["POST"])
def affecter_groupe(customer_group, profil_paiement, expected_modified, jours_base_plafond=None):
    _ecriture()
    profil = _profil(profil_paiement)
    groupe = customer_group or ""
    if not isinstance(groupe, str) or (groupe and not frappe.db.exists("Customer Group", groupe)):
        frappe.throw("Groupe de clients introuvable.")
    cfg = _verrouiller(expected_modified)
    ligne = next((l for l in cfg.get("politique_paiement") or [] if (l.customer_group or "") == groupe), None)
    actuelle = _regle(ligne) or _regle_groupe(cfg, groupe)
    base = _jours_base(actuelle, profil, jours_base_plafond)
    ligne = ligne or cfg.append("politique_paiement", {"customer_group": groupe or None})
    ligne.profil_paiement = profil_paiement
    ligne.jours_dette = base
    # Pour les tiers, zéro signale l'absence de délai bancaire unique si aucune
    # règle ne préexistait. Le moteur lit delais_tranches, jamais ce zéro comme J0.
    ligne.jours_echeance = profil["jours_banque"] if profil["type"] == "simple" else cint((actuelle or {}).get("jours_echeance"))
    return _sauver(cfg)


@frappe.whitelist(methods=["POST"])
def affecter_client(customer, profil_paiement, expected_modified, valable_jusqu_au=None, remarque=None, jours_base_plafond=None):
    _ecriture()
    profil = _profil(profil_paiement)
    if not isinstance(customer, str) or not frappe.db.exists("Customer", customer):
        frappe.throw("Client introuvable.")
    if not isinstance(remarque, str) or not remarque.strip() or len(remarque.strip()) > 1000:
        frappe.throw("Décrivez l'accord client en 1 à 1 000 caractères.")
    fin = _fin(valable_jusqu_au)
    cfg = _verrouiller(expected_modified)
    groupe = frappe.db.get_value("Customer", customer, "customer_group")
    actuelle = _regle_actuelle(cfg, customer, groupe, nowdate())
    base = _jours_base(actuelle, profil, jours_base_plafond)
    ligne = next((l for l in cfg.get("accords_paiement") or [] if l.customer == customer), None)
    ligne = ligne or cfg.append("accords_paiement", {"customer": customer})
    ligne.profil_paiement = profil_paiement
    ligne.jours_dette = base
    ligne.jours_echeance = profil["jours_banque"] if profil["type"] == "simple" else cint((actuelle or {}).get("jours_echeance"))
    ligne.valable_jusqu_au, ligne.remarque = fin, remarque.strip()
    ligne.accorde_par, ligne.accorde_le = frappe.utils.get_fullname(frappe.session.user), nowdate()
    return _sauver(cfg)


@frappe.whitelist(methods=["POST"])
def retirer_client(customer, expected_modified):
    _ecriture()
    if not isinstance(customer, str) or not frappe.db.exists("Customer", customer):
        frappe.throw("Client introuvable.")
    cfg = _verrouiller(expected_modified)
    accords = list(cfg.get("accords_paiement") or [])
    restants = [l for l in accords if l.customer != customer]
    if len(restants) == len(accords):
        return tableau()
    cfg.set("accords_paiement", restants)
    return _sauver(cfg)
