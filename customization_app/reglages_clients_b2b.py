"""Réglages de fiches clients B2B, sauvegardés et versionnés par Frappe.

La génération mensuelle est distincte de l'outil « Facturation Auto ».
Ce module ne lance aucune facturation et n'envoie aucun accès au client.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from html import escape
import json

import frappe
from frappe.utils import cint, getdate, nowdate

from customization_app.clients_b2b import GROUPES_B2B, ROLES, _guard
from customization_app.profils_paiement import PROFILS


CHAMPS = {"facture_mensuelle": "custom_generation_facture_mensuelle",
          "acces_b2b": "custom_autoriser_accès_fiche_client"}
DROITS = {"facture_mensuelle": "peut_modifier_facturation", "acces_b2b": "peut_modifier_acces"}
LIBELLES = {"facture_mensuelle": "Facturation mensuelle", "acces_b2b": "Accès à la fiche B2B"}


def _json(valeur):
    if not isinstance(valeur, str):
        return valeur
    try:
        return json.loads(valeur)
    except (TypeError, ValueError):
        frappe.throw("Paramètres de réglage invalides.")


def _noms(clients, *, lecture=False):
    clients = _json(clients)
    if (not isinstance(clients, (list, tuple)) or (not clients and not lecture)
            or any(not isinstance(n, str) or not n.strip() for n in clients)
            or len(set(clients)) != len(clients)):
        frappe.throw("Sélectionnez chaque client une seule fois.")
    if not lecture and len(clients) > 500:
        frappe.throw("Modifiez au plus 500 clients à la fois.")
    return sorted(clients)


def _valeurs(valeurs):
    valeurs = _json(valeurs)
    if not isinstance(valeurs, dict) or not valeurs or set(valeurs) - set(CHAMPS):
        frappe.throw("Seuls la facturation mensuelle et l’accès B2B peuvent être réglés ici.")
    if any(type(v) not in (bool, int) or v not in (0, 1) for v in valeurs.values()):
        frappe.throw("Choisissez Oui ou Non pour chaque réglage.")
    return {k: bool(v) for k, v in valeurs.items()}


def _champ_accessible(doc, cle, action):
    df = doc.meta.get_field(CHAMPS[cle])
    if not df or (action == "write" and (df.read_only or df.is_virtual)):
        return False
    return bool(doc.has_permlevel_access_to(CHAMPS[cle], df=df, permission_type=action))


def _valeur(doc, cle):
    return doc.get(CHAMPS[cle]) == "Oui" if cle == "facture_mensuelle" else bool(cint(doc.get(CHAMPS[cle])))


def _ligne(doc):
    ligne = {"client": doc.name, "client_modifie_le": str(doc.modified)}
    ecriture = bool(set(frappe.get_roles()) & set(ROLES)
                    and frappe.has_permission("Customer", ptype="write", doc=doc))
    for cle, drapeau in DROITS.items():
        lisible = _champ_accessible(doc, cle, "read")
        ligne[drapeau] = bool(lisible and ecriture and _champ_accessible(doc, cle, "write"))
        if lisible:
            ligne[cle] = _valeur(doc, cle)
    return ligne


def lecture_clients(noms):
    """Valeurs autorisées par client ; aucune valeur de champ illisible n'est exposée."""
    noms = _noms(noms, lecture=True)
    if not noms:
        return {}
    # Cette lecture enrichit aussi les plafonds des vendeurs sur Sales Order.
    # L'absence du rôle B2B ne doit pas rendre ce calcul de crédit inaccessible.
    out = {nom: {"client": nom, "client_modifie_le": None, "facture_mensuelle": None, "acces_b2b": None,
                 "peut_modifier_facturation": False, "peut_modifier_acces": False} for nom in noms}
    if not set(frappe.get_roles()) & set(ROLES):
        return out
    # get_list applique les droits documentaires et les User Permissions avant
    # de charger les fiches ; la lecture de chaque champ est ensuite vérifiée.
    try:
        visibles = frappe.get_list("Customer", filters={"name": ["in", noms], "customer_group": ["in", GROUPES_B2B]},
                                   pluck="name", order_by="name", limit_page_length=0)
    except frappe.PermissionError:
        return out
    for nom in visibles:
        doc = frappe.get_doc("Customer", nom)
        if frappe.has_permission("Customer", ptype="read", doc=doc):
            out[nom].update(_ligne(doc))
    return out


def _profil_mensuel(regle):
    return bool(PROFILS.get((regle or {}).get("profil_paiement"), {}).get("mensuel"))


def _verifier_desactivation(doc, config):
    """Un réglage client ne réécrit jamais ses accords ni ses ventes validées."""
    aujourd_hui = getdate(nowdate())
    accords = {r.customer: r for r in config.get("accords_paiement") or []}
    accord = accords.get(doc.name)
    actif = accord and (not accord.get("valable_jusqu_au") or getdate(accord.valable_jusqu_au) >= aujourd_hui)
    groupes = {r.customer_group or "": r for r in config.get("politique_paiement") or []}
    regle = accord if actif else groupes.get(doc.customer_group, groupes.get(""))
    if _profil_mensuel(regle):
        frappe.throw(f"{doc.name} : son accord de paiement actuel exige la facturation mensuelle. "
                     "Choisissez d’abord un accord compatible depuis les conditions de paiement.")

    from customization_app.accord_commande import CHAMP, FIGE
    # Lectures courantes sous verrou, avec les mêmes versions de commandes pour
    # toute cette opération. Les commandes déjà entièrement facturées ne gênent pas.
    ventes = frappe.db.sql(f"""SELECT name, payment_terms_template, `{CHAMP}`, `{FIGE}`
        FROM `tabSales Order` WHERE customer=%s AND docstatus=1
          AND status NOT IN ('Closed','Cancelled') AND per_billed<99.999
        ORDER BY name FOR UPDATE""", (doc.name,), as_dict=True)
    noms_mensuels = {p["nom"] for p in PROFILS.values() if p.get("mensuel")}
    for vente in ventes:
        if vente.get(FIGE):
            try:
                fige = json.loads(vente[FIGE])
            except (TypeError, ValueError):
                fige = None
            if not isinstance(fige, dict):
                frappe.throw(f"{doc.name} : l’accord d’une commande à facturer est illisible. "
                             "Vérifiez ses commandes avant de désactiver la facturation mensuelle.")
            mensuel = not fige.get("aramex") and _profil_mensuel(fige)
        else:
            mensuel = vente.get(CHAMP) in noms_mensuels or vente.payment_terms_template in noms_mensuels
        if mensuel:
            frappe.throw(f"{doc.name} : une commande validée encore à facturer conserve un accord mensuel. "
                         "Terminez sa facturation avant de désactiver ce réglage ; son accord reste inchangé.")


def _instantane(doc):
    """Champs persistants, tables comprises ; seuls les horodatages natifs sont exclus."""
    def valeurs(ligne):
        return {k: deepcopy(v) for k, v in ligne.get_valid_dict(ignore_virtual=True).items()
                if k not in ("modified", "modified_by")}
    resultat = valeurs(doc)
    for df in doc.meta.get_table_fields():
        resultat[df.fieldname] = [valeurs(ligne) for ligne in doc.get(df.fieldname) or []]
    return resultat


def _verifier_champs_preserves(doc, avant, autorises):
    apres = _instantane(doc)
    modifies = sorted(k for k in set(avant) | set(apres) if k not in autorises and avant.get(k) != apres.get(k))
    if modifies:
        labels = [str((doc.meta.get_field(k) or frappe._dict()).get("label") or k) for k in modifies]
        frappe.throw(f"{doc.name} : les validations de sa fiche modifieraient aussi « " + " », « ".join(labels)
                     + " ». Corrigez ces champs depuis la fiche client, puis réessayez. Aucun réglage du lot n’a été enregistré.")


@contextmanager
def _courriels_suspendus():
    present, ancien = "mute_emails" in frappe.flags, frappe.flags.get("mute_emails")
    frappe.flags.mute_emails = True
    try:
        yield
    finally:
        if present:
            frappe.flags.mute_emails = ancien
        else:
            frappe.flags.pop("mute_emails", None)


@frappe.whitelist(methods=["POST"])
def enregistrer(clients, valeurs, versions):
    """Enregistrer un lot exact, atomiquement, sans commit interne ni génération de facture."""
    _guard()
    noms, choix, versions = _noms(clients), _valeurs(valeurs), _json(versions)
    if (not isinstance(versions, dict) or set(versions) != set(noms)
            or any(not isinstance(v, str) or not v for v in versions.values())):
        frappe.throw("Actualisez les fiches sélectionnées avant d’enregistrer leurs réglages.", frappe.TimestampMismatchError)
    point = "reglages_clients_b2b_" + frappe.generate_hash(length=10)
    frappe.db.savepoint(point)
    docs, modifies = {}, []
    try:
        # L'affectation de profils verrouille Config Prime avant de vérifier les
        # clients : même ordre ici pour rendre les deux décisions compatibles.
        config = frappe.get_doc("Config Prime", "Config Prime", for_update=True) if "facture_mensuelle" in choix else None
        for nom in noms:
            doc = frappe.get_doc("Customer", nom, for_update=True)
            doc.check_permission("read")
            doc.check_permission("write")
            if doc.customer_group not in GROUPES_B2B:
                frappe.throw("Ces réglages sont réservés aux clients B2B.", frappe.PermissionError)
            if str(doc.modified) != versions[nom]:
                frappe.throw(f"{nom} a changé depuis l’affichage. Actualisez le tableau avant d’enregistrer.",
                             frappe.TimestampMismatchError)
            for cle in choix:
                if not _champ_accessible(doc, cle, "read") or not _champ_accessible(doc, cle, "write"):
                    frappe.throw(f"{nom} : modification de « {LIBELLES[cle]} » non autorisée.", frappe.PermissionError)
            docs[nom] = doc
        for doc in docs.values():
            if choix.get("facture_mensuelle") is False and _valeur(doc, "facture_mensuelle"):
                _verifier_desactivation(doc, config)
        with _courriels_suspendus():
            for nom, doc in docs.items():
                changements = {k: v for k, v in choix.items() if _valeur(doc, k) != v}
                if not changements:
                    continue
                avant = _instantane(doc)
                for cle, valeur in changements.items():
                    doc.set(CHAMPS[cle], ("Oui" if valeur else "Non") if cle == "facture_mensuelle" else int(valeur))
                # Aucun SMS/email de Notification Customer ; validations,
                # permissions, workflow et Version restent ceux de la fiche.
                doc.flags.notifications = []
                doc.save()
                courant = frappe.get_doc("Customer", nom, for_update=True)
                _verifier_champs_preserves(courant, avant, {CHAMPS[k] for k in changements})
                if any(_valeur(courant, k) != v for k, v in changements.items()):
                    frappe.throw(f"{nom} : une validation de la fiche empêche d’appliquer le réglage demandé.")
                texte = " ; ".join(f"{LIBELLES[k]} : {'Non' if v else 'Oui'} → {'Oui' if v else 'Non'}"
                                   for k, v in changements.items())
                courant.add_comment("Info", "Réglages Clients B2B — " + escape(texte) + ".")
                docs[nom] = courant
                modifies.append(nom)
    except Exception:
        frappe.db.rollback(save_point=point)
        for nom in docs:
            frappe.clear_document_cache("Customer", nom)
        raise
    for nom in modifies:
        frappe.clear_document_cache("Customer", nom)
    for cle in list(frappe.flags):
        if cle.startswith("_plafonds_b2b_"):
            frappe.flags.pop(cle, None)
    return {"modifies": len(modifies), "lignes": [_ligne(docs[nom]) for nom in noms]}
