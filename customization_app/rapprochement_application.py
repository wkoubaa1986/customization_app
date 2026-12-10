"""Compléter les parents natifs vides dont la ligne source existe déjà.

Les factures restent validées : aucun ``save``/``submit`` financier, aucune
modification de montant, de référence de paiement, de GL ou de stock. Les
références sont écrites par l'API DB native, avec Version et Comment, dans la
transaction de la requête ; un échec annule l'ensemble de cette application.
Seuls les indicateurs de facturation des sources sont ensuite actualisés, par
les méthodes natives et à partir de leurs ``billed_amt`` déjà enregistrés.
"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from html import escape
import json

import frappe
from frappe.utils import now

from customization_app.rapprochement_liens import CHAMPS_LIENS, resoudre_liens_factures


ROLES_APPLICATION = {"System Manager", "Accounts Manager"}
ENTETE = "name, modified, customer, company, currency, docstatus"
LIGNE = "name, parent, parenttype, parentfield, modified, idx, item_code"
CHAMPS = {
    "Sales Invoice": ENTETE + ", is_return",
    "Sales Invoice Item": LIGNE + ", sales_order, so_detail, delivery_note, dn_detail",
    "Sales Order": ENTETE + ", per_billed, billing_status, status, per_delivered, skip_delivery_note",
    "Sales Order Item": LIGNE + ", amount, billed_amt",
    "Delivery Note": ENTETE + ", is_return, per_billed, status, per_returned, grand_total",
    "Delivery Note Item": LIGNE + ", against_sales_order, so_detail, amount, billed_amt, returned_qty, rate",
}
ENFANTS = {"Delivery Note Item": "Delivery Note", "Sales Invoice Item": "Sales Invoice", "Sales Order Item": "Sales Order"}
PARENTS_REDONDANTS = {"sales_order": ("so_detail", "Sales Order Item", "Sales Order"),
                     "delivery_note": ("dn_detail", "Delivery Note Item", "Delivery Note")}
INDICATEURS = {"Sales Order": ("per_billed", "billing_status", "status"),
               "Delivery Note": ("per_billed", "status")}
INFORMATION_APPLICATION = (
    "Les références aux commandes et aux bons de livraison seront complétées lorsque leur ligne est déjà liée. "
    "Leurs pourcentages et statuts de facturation seront actualisés à partir des montants déjà facturés. "
    "Aucun montant, quantité ou règlement ne sera modifié."
)


def _noms(valeur):
    if isinstance(valeur, str):
        valeur = frappe.parse_json(valeur)
    if not isinstance(valeur, (list, tuple)) or any(not isinstance(n, str) or not n.strip() for n in valeur):
        frappe.throw("Sélectionnez les factures figurant dans l’aperçu.")
    if len(valeur) > 500:
        frappe.throw("Sélectionnez au plus 500 factures à la fois.")
    return sorted(set(valeur))


def _client(customer, ecriture=False, verrou=False):
    if frappe.session.user == "Guest":
        frappe.throw("Connexion requise.", frappe.PermissionError)
    if not isinstance(customer, str) or not customer.strip():
        frappe.throw("Choisissez un client.")
    doc = frappe.get_doc("Customer", customer, **({"for_update": True} if verrou else {}))
    doc.check_permission("write" if ecriture else "read")
    if ecriture and not ROLES_APPLICATION.intersection(frappe.get_roles()):
        frappe.throw("La complétion des liens est réservée à la direction et à la comptabilité.", frappe.PermissionError)
    return doc


def _factures(customer, noms=None, ecriture=False, verrou=False):
    if noms is None:
        noms = frappe.get_list("Sales Invoice", filters={"customer": customer, "docstatus": 1, "is_return": 0},
                               pluck="name", order_by="name", limit_page_length=0)
    noms = _noms(noms)
    docs = {}
    for nom in noms:
        doc = frappe.get_doc("Sales Invoice", nom, **({"for_update": True} if verrou else {}))
        doc.check_permission("write" if ecriture else "read")
        if doc.customer != customer:
            frappe.throw("Une facture sélectionnée appartient à un autre client.", frappe.PermissionError)
        if doc.docstatus != 1 or doc.get("is_return"):
            frappe.throw("Seules les factures validées, hors retours, peuvent être complétées.")
        docs[nom] = doc
    return docs


def _lire(doctype, noms=None, parents=None, verrou=False):
    noms, parents = sorted(set(noms or [])), sorted(set(parents or []))
    if not noms and not parents:
        return {}
    clauses, parametres = [], []
    if noms:
        clauses.append("name IN %s")
        parametres.append(tuple(noms))
    if parents:
        clauses.append("parent IN %s")
        parametres.append(tuple(parents))
    rows = frappe.db.sql(f"SELECT {CHAMPS[doctype]} FROM `tab{doctype}` WHERE " + " OR ".join(clauses)
                         + " ORDER BY name" + (" FOR UPDATE" if verrou else ""), tuple(parametres), as_dict=True)
    return {r.name: dict(r) for r in rows}


def _references(rows, champ):
    return {r.get(champ) for r in rows.values() if r.get(champ)}


def _graphe(noms):
    """Graphe fermé sur les parents et toutes leurs lignes, versions comprises."""
    g = {dt: {} for dt in CHAMPS}
    g["Sales Invoice"] = _lire("Sales Invoice", noms=noms)
    g["Sales Invoice Item"] = _lire("Sales Invoice Item", parents=noms)
    lignes = g["Sales Invoice Item"]
    dn_details = _references(lignes, "dn_detail")
    bls = _references(lignes, "delivery_note")
    g["Delivery Note Item"] = _lire("Delivery Note Item", noms=dn_details, parents=bls)
    bls |= _references(g["Delivery Note Item"], "parent")
    g["Delivery Note"] = _lire("Delivery Note", noms=bls)
    g["Delivery Note Item"].update(_lire("Delivery Note Item", parents=bls))
    details = _references(lignes, "so_detail") | _references(g["Delivery Note Item"], "so_detail")
    g["Sales Order Item"] = _lire("Sales Order Item", noms=details)
    commandes = (_references(lignes, "sales_order") | _references(g["Delivery Note Item"], "against_sales_order")
                  | _references(g["Sales Order Item"], "parent"))
    g["Sales Order"] = _lire("Sales Order", noms=commandes)
    g["Sales Order Item"].update(_lire("Sales Order Item", parents=commandes))
    for dt, attendus in (("Sales Invoice", noms), ("Delivery Note", bls), ("Sales Order", commandes)):
        for nom in attendus:
            g[dt].setdefault(nom, {})
    return g


def _verrouiller_graphe(g):
    """Lectures courantes sous verrou, même en isolation REPEATABLE READ.

    Parents puis enfants, tables et noms triés. Les lignes ajoutées ou retirées
    depuis l'aperçu changent le graphe ; elles ne sont jamais ignorées.
    """
    courant = {}
    for dt in sorted(set(CHAMPS) - set(ENFANTS)):
        courant[dt] = _lire(dt, noms=g[dt], verrou=True)
        for nom in g[dt]:
            courant[dt].setdefault(nom, {})
    for dt in sorted(ENFANTS):
        courant[dt] = _lire(dt, noms=g[dt], parents=g[ENFANTS[dt]], verrou=True)
    return courant


def _resoudre(g):
    return resoudre_liens_factures(g["Sales Invoice"], g["Sales Invoice Item"], g["Sales Order"],
                                  g["Sales Order Item"], g["Delivery Note"], g["Delivery Note Item"])


def _verifier_sources(g, verrou=False):
    """Les chemins de preuve ne donnent aucun accès implicite aux pièces source."""
    docs = {}
    for dt in ("Delivery Note", "Sales Order"):
        for nom, entete in sorted(g[dt].items()):
            if entete:
                doc = frappe.get_doc(dt, nom, **({"for_update": True} if verrou else {}))
                doc.check_permission("read")
                docs[dt, nom] = doc
    return docs


def _facture_sure(g, nom, resultat):
    facture = g["Sales Invoice"].get(nom) or {}
    if facture.get("docstatus") != 1 or facture.get("is_return") or not resultat["factures_fiables"].get(nom):
        return False
    for ligne in g["Sales Invoice Item"].values():
        if ligne.get("parent") != nom:
            continue
        if ligne.get("parenttype") != "Sales Invoice" or ligne.get("parentfield") != "items":
            return False
        resolue = resultat["lignes"].get(ligne["name"]) or {}
        if (g["Delivery Note"].get(resolue.get("delivery_note")) or {}).get("is_return"):
            return False
        if any(isinstance(ligne.get(champ), str) and ligne[champ] and not ligne[champ].strip()
               for champ in CHAMPS_LIENS):
            return False
        for champ, dt, parent in (("so_detail", "Sales Order Item", "Sales Order"),
                                  ("dn_detail", "Delivery Note Item", "Delivery Note")):
            lien = resolue.get(champ)
            if not lien:
                continue
            source = g[dt].get(lien) or {}
            if (source.get("parenttype") != parent or source.get("parentfield") != "items"
                    or not ligne.get("item_code") or source.get("item_code") != ligne["item_code"]):
                return False
            if parent == "Delivery Note" and (g[parent].get(source.get("parent")) or {}).get("is_return"):
                return False
    return True


def _plan(customer, g):
    if any((doc or {}).get("customer") != customer for doc in g["Sales Invoice"].values()):
        frappe.throw("Une facture sélectionnée a changé de client ou n’est plus disponible.", frappe.TimestampMismatchError)
    resultat = _resoudre(g)
    fiables = {nom for nom in g["Sales Invoice"] if _facture_sure(g, nom, resultat)}
    propositions, lecture_seule = [], []
    for preuve in resultat["preuves"]:
        ligne = g["Sales Invoice Item"].get(preuve["ligne"]) or {}
        if (preuve["facture"] not in fiables or preuve["champ"] not in CHAMPS_LIENS
                or ligne.get("parent") != preuve["facture"] or ligne.get(preuve["champ"]) not in (None, "")):
            continue
        regle = PARENTS_REDONDANTS.get(preuve["champ"])
        # L'identifiant de ligne doit exister AVANT l'application : un lien
        # déduit dans ce même plan ne suffit jamais à autoriser une écriture.
        if not regle or not ligne.get(regle[0]) or (
                g[regle[1]].get(ligne[regle[0]]) or {}).get("parent") != preuve["apres"]:
            lecture_seule.append(dict(preuve, motif=(
                "Consultation uniquement : compléter ce lien nécessiterait de réaffecter une ligne "
                "et de vérifier ses montants de facturation.")))
            continue
        propositions.append(preuve)
    propositions.sort(key=lambda p: (p["facture"], p["ligne"], p["champ"]))
    lecture_seule.sort(key=lambda p: (p["facture"], p["ligne"], p["champ"]))
    factures = sorted({p["facture"] for p in propositions})
    cibles = sorted({(PARENTS_REDONDANTS[p["champ"]][2], p["apres"]) for p in propositions})
    statuts = [{"doctype": dt, "nom": nom,
               "avant": {champ: g[dt][nom].get(champ) for champ in INDICATEURS[dt]}}
              for dt, nom in cibles]
    contenu = {"version": 2, "customer": customer, "graphe": g, "propositions": propositions,
               "statuts_a_actualiser": statuts}
    empreinte = sha256(json.dumps(contenu, sort_keys=True, ensure_ascii=False,
                                  separators=(",", ":"), default=str).encode()).hexdigest()
    return {"empreinte": empreinte, "propositions": propositions, "factures": factures,
            "liens_lecture_seule": lecture_seule, "statuts_a_actualiser": statuts,
            "information_application": INFORMATION_APPLICATION}


def _autorise(client, factures, sources, statuts):
    if not ROLES_APPLICATION.intersection(frappe.get_roles()):
        return False
    return bool(frappe.has_permission("Customer", ptype="write", doc=client)
                and all(frappe.has_permission("Sales Invoice", ptype="write", doc=d) for d in factures.values())
                and all(frappe.has_permission(s["doctype"], ptype="write", doc=sources[s["doctype"], s["nom"]])
                        for s in statuts))


@frappe.whitelist()
def preparer_liens(customer, noms=None):
    """Préparer tout le lot ; une sélection différente nécessite un nouvel aperçu."""
    client = _client(customer)
    docs = _factures(customer, noms)
    g = _graphe(docs)
    sources = _verifier_sources(g)
    plan = _plan(customer, g)
    lecture_seule = plan["liens_lecture_seule"]
    # L'empreinte porte exactement sur les factures que le bouton appliquera.
    # Les factures sans proposition n'introduisent pas une portée cachée.
    if set(plan["factures"]) != set(docs):
        g = _graphe(plan["factures"])
        plan = _plan(customer, g)
    plan["liens_lecture_seule"] = lecture_seule
    plan["peut_appliquer"] = bool(plan["propositions"] and _autorise(
        client, {n: docs[n] for n in plan["factures"]}, sources, plan["statuts_a_actualiser"]))
    return plan


def _journaliser(doc, preuves, avant, empreinte):
    par_ligne = defaultdict(list)
    for p in preuves:
        par_ligne[p["ligne"]].append([p["champ"], avant[p["ligne"]].get(p["champ"]), p["apres"]])
    version = frappe.get_doc({
        "doctype": "Version", "ref_doctype": "Sales Invoice", "docname": doc.name,
        "data": json.dumps({"changed": [], "added": [], "removed": [],
            "row_changed": [["items", int(avant[ligne].get("idx") or 1) - 1, ligne, changements]
                            for ligne, changements in sorted(par_ligne.items())],
            "rapprochement": {"empreinte": empreinte, "preuves": preuves}}, ensure_ascii=False, default=str),
    }).insert(ignore_permissions=True)
    lignes = "".join("<li>" + escape(f"{p['ligne']} · {p['champ']} : vide → {p['apres']}")
                     + "<br><small>" + escape(" → ".join(p["chemin"])) + "</small></li>" for p in preuves)
    doc.add_comment("Info", "<p>Rapprochement des références : " + str(len(preuves))
                    + " champ(s) vide(s) complété(s) à partir des liens natifs vérifiés. "
                    + "Aucun montant ni règlement modifié.</p><ul>" + lignes + "</ul><p>Version : "
                    + escape(version.name) + "</p>")


def _actualiser_statuts(plan, sources, empreinte):
    """Indicateurs uniquement : ne jamais appeler update_qty/update_billing_status.

    Le parent ciblé est passé explicitement à la méthode native. Aucun autre
    parent présent sur la facture ne peut ainsi être actualisé par accident.
    """
    for cible in plan["statuts_a_actualiser"]:
        dt, nom = cible["doctype"], cible["nom"]
        doc = sources[dt, nom]
        if dt == "Sales Order":
            doc._update_percent_field_in_targets({
                "percent_join_field_parent": "name", "target_dt": "Sales Order Item",
                "target_parent_dt": "Sales Order", "target_parent_field": "per_billed",
                "target_ref_field": "amount", "target_field": "billed_amt",
                "status_field": "billing_status", "keyword": "Billed",
            }, update_modified=True)
        else:
            doc.update_billing_percentage(update_modified=True)
        apres = frappe.db.get_value(dt, nom, list(INDICATEURS[dt]), as_dict=True)
        changements = [[champ, cible["avant"].get(champ), apres.get(champ)] for champ in INDICATEURS[dt]
                       if cible["avant"].get(champ) != apres.get(champ)]
        if changements:
            version = frappe.get_doc({
                "doctype": "Version", "ref_doctype": dt, "docname": nom,
                "data": json.dumps({"changed": changements, "added": [], "removed": [], "row_changed": [],
                    "rapprochement": {"empreinte": empreinte, "factures": plan["factures"],
                                      "origine": "indicateurs_depuis_billed_amt_existant"}},
                    ensure_ascii=False, default=str),
            }).insert(ignore_permissions=True)
            details = "".join("<li>" + escape(f"{champ} : {avant} → {apres}") + "</li>"
                              for champ, avant, apres in changements)
            doc.add_comment("Info", "<p>Indicateurs de facturation actualisés après complétion des références. "
                            "Montants facturés conservés.</p><ul>" + details + "</ul><p>Version : "
                            + escape(version.name) + "</p>")


@frappe.whitelist(methods=["POST"])
def appliquer_liens(customer, empreinte, factures):
    """Application atomique du lot exact aperçu, sans commit interne."""
    _client(customer, ecriture=True, verrou=True)
    noms = _noms(factures)
    docs = _factures(customer, noms, ecriture=True)
    g = _verrouiller_graphe(_graphe(noms))
    # Relecture native courante des droits documentaires après les verrous ;
    # les objets lus avant verrouillage ne décident pas de l'autorisation finale.
    _client(customer, ecriture=True, verrou=True)
    docs = _factures(customer, noms, ecriture=True, verrou=True)
    sources = _verifier_sources(g, verrou=True)
    plan = _plan(customer, g)
    if not isinstance(empreinte, str) or empreinte != plan["empreinte"] or plan["factures"] != noms:
        frappe.throw("Les pièces ont changé depuis l’aperçu. Actualisez le rapprochement avant d’appliquer.",
                     frappe.TimestampMismatchError)
    if not plan["propositions"]:
        return {"champs_completes": 0, "factures_modifiees": []}
    for cible in plan["statuts_a_actualiser"]:
        sources[cible["doctype"], cible["nom"]].check_permission("write")
    par_facture = defaultdict(list)
    for p in plan["propositions"]:
        par_facture[p["facture"]].append(p)
    point = "rapprochement_liens_" + frappe.generate_hash(length=10)
    frappe.db.savepoint(point)
    try:
        horodatage = now()
        for nom, preuves in sorted(par_facture.items()):
            changements = defaultdict(dict)
            for p in preuves:
                changements[p["ligne"]][p["champ"]] = p["apres"]
            for ligne, valeurs in sorted(changements.items()):
                frappe.db.set_value("Sales Invoice Item", ligne, valeurs, update_modified=True)
            frappe.db.set_value("Sales Invoice", nom,
                                {"modified": horodatage, "modified_by": frappe.session.user}, update_modified=False)
            _journaliser(docs[nom], preuves, g["Sales Invoice Item"], empreinte)
        _actualiser_statuts(plan, sources, empreinte)
    except Exception:
        frappe.db.rollback(save_point=point)
        raise
    for nom in par_facture:
        frappe.clear_document_cache("Sales Invoice", nom)
    for cible in plan["statuts_a_actualiser"]:
        frappe.clear_document_cache(cible["doctype"], cible["nom"])
    for cle in list(frappe.flags):
        if cle.startswith("_prime_dettes") or cle.startswith("_plafonds_b2b_"):
            frappe.flags.pop(cle, None)
    return {"champs_completes": len(plan["propositions"]), "factures_modifiees": sorted(par_facture)}
