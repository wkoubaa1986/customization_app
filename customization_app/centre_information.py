"""Contrat de lecture du centre d’information Aqua World."""
import re

import frappe
from frappe.utils import get_time

from customization_app import frais_livraison, garanties
from customization_app.demandes_site import numero
from customization_app.sessions_articles.plan import digest

CENTRE = "Centre Information"
ROLE = "Lecteur Centre Information"
NUMERO_PERSONNEL = "98511119"
_SEPARATEURS = r"[\W_]*"
_PRIVE = re.compile(r"(?:\(?(?:\+|00)?216" + _SEPARATEURS + r")?" + _SEPARATEURS.join(NUMERO_PERSONNEL))


def sans_numero_prive(valeur):
    """Le paquet historique et les notes libres peuvent eux aussi contenir un téléphone."""
    if isinstance(valeur, dict):
        public = {}
        for cle, v in valeur.items():
            cle = str(cle)
            if _PRIVE.search(cle):
                continue
            if cle in {"phone", "telephone", "whatsapp"} and numero(v) == NUMERO_PERSONNEL:
                public[cle] = None
            else:
                public[cle] = sans_numero_prive(v)
        return public
    if isinstance(valeur, (list, tuple)):
        return [sans_numero_prive(v) for v in valeur]
    if isinstance(valeur, str):
        if _PRIVE.fullmatch(valeur.strip()):
            return None
        return _PRIVE.sub("[numéro privé]", valeur)
    if type(valeur) is int and numero(valeur) == NUMERO_PERSONNEL:
        return None
    return valeur


def contacts_publics(contacts, employes):
    resultat = []
    for ligne in contacts:
        employe = employes.get(ligne.employe) or {}
        telephone = numero(employe.get("cell_number"))
        if telephone == NUMERO_PERSONNEL:
            telephone = ""
        contact = {"service": ligne.service, "telephone": telephone or None,
                   "whatsapp": bool(telephone and ligne.whatsapp)}
        if telephone and ligne.afficher_prenom and employe.get("first_name"):
            contact["prenom"] = employe["first_name"]
        resultat.append(contact)
    return resultat


def assembler(site, centre, employes, regles, resolution=None):
    def champs(ligne, noms):
        return {nom: ligne.get(nom) for nom in noms}

    contenu = {
        "site": site,
        "contacts": contacts_publics(centre.contacts, employes),
        "paiements": [champs(p, ("moyen", "conditions", "public_concerne")) for p in centre.paiements if p.actif],
        "retours": [champs(r, ("portee", "article", "groupe", "delai_jours", "conditions", "frais"))
                   for r in centre.retours if r.actif],
        "horaires": {"plages": [{"jour": h.jour, "ouverture": get_time(h.ouverture).isoformat(),
                                 "fermeture": get_time(h.fermeture).isoformat()} for h in centre.horaires],
                     "note": centre.note_horaires or None},
        "garanties": regles,
    }
    if resolution is not None:
        contenu["garantie_article"] = resolution
    public = sans_numero_prive(contenu)
    # La liste reste bornée par cible, même si les conditions détaillées sont longues.
    # Leur empreinte invalide aussi la version générale quand seule une exclusion change.
    public["garanties"] = [{"cible_type": g["cible_type"], "cible": g["cible"], "duree_mois": g["duree_mois"],
                            "empreinte": digest(g)} for g in public["garanties"]]
    return dict(public, version=digest(public))


@frappe.whitelist(methods=["GET"])
def contenu(article=None):
    if frappe.session.user == "Guest" or not {ROLE, "System Manager"}.intersection(frappe.get_roles()):
        frappe.throw("Le rôle Lecteur Centre Information est requis.", frappe.PermissionError)
    centre = frappe.get_single(CENTRE)
    noms = {c.employe for c in centre.contacts if c.employe}
    employes = frappe.get_all("Employee", filters={"name": ["in", sorted(noms)], "status": "Active"},
                              fields=["name", "first_name", "cell_number"]) if noms else []
    regles = garanties.actives()
    resolution = garanties.pour_article(article, regles) if article is not None else None
    return assembler(frais_livraison.contenu_site(), centre, {e.name: e for e in employes}, regles, resolution)
