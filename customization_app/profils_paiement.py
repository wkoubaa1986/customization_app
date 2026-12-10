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

CHILDREN = ("Config Prime Politique Paiement", "Config Prime Accord Paiement")


def profil_remise(remise, banque, mensuel=False):
    nom = f"Remise à {remise} jours · banque à {banque} jours"
    return dict(nom=nom + (" après facture mensuelle" if mensuel else ""),
                type="facture" if mensuel else "simple", depart="facture" if mensuel else "livraison",
                jours_remise=remise, jours_banque=banque, mensuel=mensuel, delais=[])


PROFILS = {
    "comptant": dict(nom="Comptant à la livraison", type="simple", depart="livraison",
                     jours_remise=0, jours_banque=0, delais=[]),
    "2_7": dict(profil_remise(2, 7), libelle="Chèque ou traite à la livraison"),
}
for jours in (7, 15, 30):
    PROFILS[f"livraison_{jours}"] = dict(nom=f"Paiement à {jours} jours après livraison", type="simple",
        depart="livraison", jours_remise=jours, jours_banque=jours, paiement_unique=True, delais=[])
for jours in (30, 60, 90):
    PROFILS[f"15_{jours}"] = profil_remise(15, jours)
for identifiant, depart, libelle in (("tiers_livraison", "livraison", "livraison"),
                                     ("tiers_fin_mois", "fin_mois", "fin du mois de livraison")):
    PROFILS[identifiant] = dict(nom=f"Trois tiers à 30/60/90 jours après {libelle}", type="tiers", depart=depart,
                                jours_remise=None, jours_banque=None, delais=[30, 60, 90])
for jours in (30, 60):
    PROFILS[f"facture_{jours}"] = dict(nom=f"En compte à {jours} jours après facture", type="facture",
                                       depart="facture", jours_remise=None, jours_banque=jours, delais=[])
for jours in (30, 60, 90):
    PROFILS[f"facture_15_{jours}"] = profil_remise(15, jours, mensuel=True)

MODELES_FACTURE = {cle: p["nom"] for cle, p in PROFILS.items() if p["type"] == "facture"}


# Les commandes déjà validées continuent à lire leur accord historique.
ANCIENS_PROFILS = {f"{r}_{b}": profil_remise(r, b) for r, b in ((30, 100), (15, 100), (15, 45))}


def base_plafond(regle):
    regle = regle or {}
    return cint(regle.get("jours_base_plafond", regle.get("jours_dette")))


def verifier_client_mensuel(profil, client):
    if profil.get("mensuel") and (not client or frappe.get_cached_value(
            "Customer", client, "custom_generation_facture_mensuelle") != "Oui"):
        frappe.throw("Ce profil nécessite un client avec facturation mensuelle activée.")


def _depart_libelle(profil):
    if profil["depart"] == "fin_mois":
        return "la fin du mois de livraison"
    if profil["depart"] == "facture":
        return "la facture mensuelle" if profil.get("mensuel") else "la facture"
    return "la livraison"


def libelle_court(profil):
    """Titre affiché ; ``nom`` reste la valeur des commandes et modèles existants."""
    if profil.get("libelle"):
        return profil["libelle"]
    banque, depart = profil["jours_banque"], _depart_libelle(profil)
    if banque == 0:
        return "Paiement comptant à la livraison"
    if profil["type"] == "tiers":
        return f"Paiement en 3 fois à 30/60/90 jours après {depart}"
    if profil["jours_remise"] is None or profil.get("paiement_unique"):
        return f"Paiement à {banque} jours après {depart}"
    return f"Chèque ou traite à {banque} jours après {depart}"


def description_courte(profil):
    banque = profil["jours_banque"]
    if banque == 0:
        return "Le client règle la totalité à la livraison : espèces reçues ou argent effectivement crédité en banque."
    if profil["type"] == "tiers":
        depart = "la fin du mois de livraison" if profil["depart"] == "fin_mois" else "chaque livraison"
        return (f"Le client règle un tiers à 30 jours, un tiers à 60 jours et le solde à 90 jours, à compter de {depart}. "
                "Chaque échéance correspond à des espèces reçues ou à de l’argent effectivement crédité en banque.")
    depart = _depart_libelle(profil)
    if profil["jours_remise"] is None or profil.get("paiement_unique"):
        return (f"Le client règle le solde en une fois sous {banque} jours à compter de {depart} : "
                "espèces reçues ou argent effectivement crédité en banque.")
    return (f"Le client remet le chèque ou la traite sous {profil['jours_remise']} jours ; l’argent doit être effectivement "
            f"crédité en banque sous {banque} jours. Les deux délais partent de {depart}.")


def catalogue():
    """PURE : une copie, afin qu'un appelant ne modifie pas le catalogue partagé."""
    return [dict(deepcopy(profil), id=identifiant, libelle=libelle_court(profil), description=description_courte(profil))
            for identifiant, profil in PROFILS.items()]


@frappe.whitelist()
def conditions_vente(customer=None):
    """Descriptions disponibles dès une commande neuve, sans calculer sa dette."""
    if frappe.session.user == "Guest" or not (
            frappe.has_permission("Sales Order", ptype="create")
            or frappe.has_permission("Sales Order", ptype="read")):
        frappe.throw("Accès aux commandes requis.", frappe.PermissionError)
    mensuel = None
    if customer:
        client = frappe.get_doc("Customer", customer)
        client.check_permission("read")
        mensuel = client.get("custom_generation_facture_mensuelle") == "Oui"
    return [{"nom": p["nom"], "libelle": p["libelle"], "description": p["description"]} for p in catalogue()
            if mensuel is not False or not p.get("mensuel")]


def groupe_comptant(groupe):
    return groupe not in clients_b2b.GROUPES_B2B


def regle_comptant():
    return appliquer_profil({"profil_paiement": "comptant", "jours_dette": 0, "jours_echeance": 0})


def presentation_condition(regle):
    if not regle:
        return {"condition_paiement": "Aucun accord de crédit", "source_condition": "Sans accord"}
    nom = regle.get("libelle_profil")
    if not nom:
        remise, banque = regle["jours_dette"], regle["jours_echeance"]
        nom = next((p["nom"] for p in (*PROFILS.values(), *ANCIENS_PROFILS.values()) if p["type"] == "simple"
                    and (p["jours_remise"], p["jours_banque"]) == (remise, banque)), None)
        if not nom:
            nom = f"Règlement à {remise} jours"
            if banque:
                nom += f" · banque à {banque} jours"
    profil = next((p for p in (*PROFILS.values(), *ANCIENS_PROFILS.values()) if p["nom"] == nom), None)
    return {"condition_paiement": libelle_court(profil) if profil else nom,
            "source_condition": "Accord individuel" if regle.get("accord") else "Règle de groupe"}


def appliquer_profil(regle):
    """PURE. Enrichit une copie ; sans profil, les anciennes règles restent valides."""
    if regle is None:
        return None
    copie = deepcopy(dict(regle))
    identifiant = copie.get("profil_paiement")
    if not identifiant:
        return copie
    profil = (PROFILS.get(identifiant) or ANCIENS_PROFILS.get(identifiant)) if isinstance(identifiant, str) else None
    if not profil:
        raise ValueError("Profil de paiement inconnu.")
    copie["jours_base_plafond"] = base_plafond(copie)
    copie.update(profil=identifiant, type_profil=profil["type"], depart_delai=profil["depart"],
                 delais_tranches=list(profil["delais"]), libelle_profil=profil["nom"])
    if profil["type"] == "simple":
        copie.update(jours_dette=profil["jours_remise"], jours_echeance=profil["jours_banque"])
    elif profil["type"] == "facture":
        copie["jours_echeance"] = profil["jours_banque"]
        if profil.get("mensuel"):
            copie["jours_dette"] = profil["jours_remise"]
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
    if groupe_comptant(groupe):
        return regle_comptant()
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
    if profil["type"] == "facture":
        return base_plafond(regle)
    if profil["type"] == "simple":
        return (base_plafond(regle) or profil["jours_remise"]) if profil["jours_banque"] else 0
    if regle is not None:
        # Un changement de profil en tiers ne recalcule pas l'horizon du plafond.
        actuel = base_plafond(regle)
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


def _sauver(cfg, retour_fiche=False):
    cfg.save()  # Permissions et validations habituelles, sans ignore_permissions.
    frappe.clear_document_cache("Config Prime", "Config Prime")
    for key in list(frappe.flags):
        if key.startswith("_plafonds_b2b_") or key in ("_prime_dettes", "_prime_dettes_pieces"):
            frappe.flags.pop(key, None)
    return {"modified": str(cfg.modified)} if retour_fiche else tableau()


@frappe.whitelist()
def accord_sur_fiche(customer):
    _ecriture()
    client = frappe.get_doc("Customer", customer)
    client.check_permission("read")
    cfg = frappe.get_doc("Config Prime")
    groupe = _regle_groupe(cfg, client.customer_group)
    accord = next((r for r in cfg.get("accords_paiement") or [] if r.customer == customer), None)
    profils = [p for p in catalogue() if not p.get("mensuel") or client.custom_generation_facture_mensuelle == "Oui"]
    actuelle = _regle_actuelle(cfg, customer, client.customer_group, nowdate())
    return dict(modified=str(cfg.modified), profils=profils, avec_accord=bool(accord),
                profil=accord.profil_paiement if accord else None, actif=bool(accord and _actif(accord, nowdate())),
                remarque=accord.remarque if accord else "", fin=accord.valable_jusqu_au if accord else None,
                groupe=presentation_condition(groupe)["condition_paiement"], base_manquante=actuelle is None,
                actuel=presentation_condition(actuelle)["condition_paiement"])


@frappe.whitelist(methods=["POST"])
def tableau():
    """Lecture de réglages uniquement : aucun recalcul de plafond ni de dette."""
    _lecture()
    cfg = frappe.get_doc("Config Prime")
    jour = nowdate()
    clients = frappe.get_all("Customer", fields=["name", "customer_name", "customer_group", "custom_generation_facture_mensuelle"],
                             order_by="customer_name,name", limit_page_length=0)
    fiches = {c.name: c for c in clients}
    regles = {l.customer_group or "": l for l in cfg.get("politique_paiement") or []}
    noms = set(frappe.get_all("Customer Group", filters={"is_group": 0}, pluck="name", limit_page_length=0))
    noms.update(k for k in regles if k)
    groupes = []
    for nom in sorted(noms) + [""]:
        ligne = regles.get(nom)
        # La ligne vide de configuration porte le repli B2B. Une fiche client
        # sans groupe relève, elle, du comptant hors B2B.
        regle = _regle_groupe(cfg, nom) if nom else _regle(ligne)
        groupes.append({"customer_group": nom, "comptant_par_defaut": bool(nom and groupe_comptant(nom)), "profil_paiement": regle.get("profil_paiement") if regle else None,
                        "regle": regle, "jours_base_plafond": base_plafond(regle) if regle else None})
    accords = []
    for ligne in cfg.get("accords_paiement") or []:
        fiche = fiches.get(ligne.customer) or {}
        regle = _regle(ligne)
        accords.append({"customer": ligne.customer, "customer_name": fiche.get("customer_name") or ligne.customer,
                        "customer_group": fiche.get("customer_group"),
                        "profil_paiement": ligne.get("profil_paiement") or None, "regle": regle,
                        "jours_base_plafond": base_plafond(regle),
                        "valable_jusqu_au": str(ligne.valable_jusqu_au) if ligne.valable_jusqu_au else None,
                        "remarque": ligne.remarque or "", "actif": _actif(ligne, jour)})
    modeles = []
    if frappe.has_permission("Payment Terms Template", "read"):
        from customization_app.accord_commande import CHAMP_MODELE_ARAMEX
        modeles = frappe.get_list("Payment Terms Template", fields=["name", CHAMP_MODELE_ARAMEX],
                                  order_by="name", limit_page_length=0)
    return {"modeles_commande": modeles, "modified": str(cfg.modified), "peut_modifier": relance_responsable.peut_affecter(),
            "profils": catalogue(), "groupes": groupes, "clients": clients, "accords": accords}


@frappe.whitelist(methods=["POST"])
def affecter_groupe(customer_group, profil_paiement, expected_modified, jours_base_plafond=None):
    _ecriture()
    profil = _profil(profil_paiement)
    groupe = customer_group or ""
    if profil.get("mensuel"):
        frappe.throw("Affectez ce profil individuellement aux clients facturés au mois.")
    if groupe and groupe_comptant(groupe) and profil_paiement != "comptant":
        frappe.throw("Ce groupe paie au comptant. Accordez le délai au client concerné.")
    if not isinstance(groupe, str) or (groupe and not frappe.db.exists("Customer Group", groupe)):
        frappe.throw("Groupe de clients introuvable.")
    cfg = _verrouiller(expected_modified)
    ligne = next((l for l in cfg.get("politique_paiement") or [] if (l.customer_group or "") == groupe), None)
    actuelle = _regle(ligne) or (_regle_groupe(cfg, groupe) if groupe else None)
    base = _jours_base(actuelle, profil, jours_base_plafond)
    ligne = ligne or cfg.append("politique_paiement", {"customer_group": groupe or None})
    ligne.profil_paiement = profil_paiement
    ligne.jours_dette = base
    # Pour les tiers, zéro signale l'absence de délai bancaire unique si aucune
    # règle ne préexistait. Le moteur lit delais_tranches, jamais ce zéro comme J0.
    ligne.jours_echeance = profil["jours_banque"] if profil["jours_banque"] is not None else cint((actuelle or {}).get("jours_echeance"))
    return _sauver(cfg)


@frappe.whitelist(methods=["POST"])
def affecter_client(customer, profil_paiement, expected_modified, valable_jusqu_au=None, remarque=None, jours_base_plafond=None, retour_fiche=False):
    return affecter_clients([customer], profil_paiement, expected_modified, valable_jusqu_au, remarque, jours_base_plafond, retour_fiche)


@frappe.whitelist(methods=["POST"])
def affecter_clients(customers, profil_paiement, expected_modified, valable_jusqu_au=None, remarque=None, jours_base_plafond=None, retour_fiche=False):
    _ecriture()
    profil = _profil(profil_paiement)
    if isinstance(customers, str):
        customers = frappe.parse_json(customers)
    if not isinstance(customers, list) or not customers or any(not isinstance(c, str) or not c.strip() for c in customers):
        frappe.throw("Sélectionnez au moins un client.")
    customers = list(dict.fromkeys(customers))
    if not isinstance(remarque, str) or not remarque.strip() or len(remarque.strip()) > 1000:
        frappe.throw("Décrivez l'accord client en 1 à 1 000 caractères.")
    fin = _fin(valable_jusqu_au)
    cfg = _verrouiller(expected_modified)
    for customer in customers:
        if not frappe.db.exists("Customer", customer):
            frappe.throw("Client introuvable.")
        verifier_client_mensuel(profil, customer)
    for customer in customers:
        _poser_accord(cfg, customer, profil_paiement, profil, jours_base_plafond, fin, remarque.strip(), len(customers) > 1)
    return _sauver(cfg, cint(retour_fiche))


def _poser_accord(cfg, customer, profil_paiement, profil, jours_base_plafond, fin, remarque, lot):
    groupe = frappe.db.get_value("Customer", customer, "customer_group")
    actuelle = _regle_actuelle(cfg, customer, groupe, nowdate())
    base = _jours_base(actuelle, profil, None if lot and actuelle is not None else jours_base_plafond)
    ligne = next((l for l in cfg.get("accords_paiement") or [] if l.customer == customer), None)
    ligne = ligne or cfg.append("accords_paiement", {"customer": customer})
    ligne.profil_paiement = profil_paiement
    ligne.jours_dette = base
    ligne.jours_echeance = profil["jours_banque"] if profil["jours_banque"] is not None else cint((actuelle or {}).get("jours_echeance"))
    ligne.valable_jusqu_au, ligne.remarque = fin, remarque
    ligne.accorde_par, ligne.accorde_le = frappe.utils.get_fullname(frappe.session.user), nowdate()


@frappe.whitelist(methods=["POST"])
def retirer_client(customer, expected_modified, retour_fiche=False):
    _ecriture()
    if not isinstance(customer, str) or not frappe.db.exists("Customer", customer):
        frappe.throw("Client introuvable.")
    cfg = _verrouiller(expected_modified)
    accords = list(cfg.get("accords_paiement") or [])
    restants = [l for l in accords if l.customer != customer]
    if len(restants) == len(accords):
        return {"modified": str(cfg.modified)} if cint(retour_fiche) else tableau()
    cfg.set("accords_paiement", restants)
    return _sauver(cfg, cint(retour_fiche))
