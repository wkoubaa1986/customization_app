"""Analyse explicable des liens et des soldes, sans écriture comptable.

La lecture utilise les références natives vérifiées. La complétion persistante
des seuls champs vides se fait séparément, depuis un aperçu signé par empreinte.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.utils import flt, nowdate

from customization_app.dette_livree_lecture import lire_commandes
from customization_app.dette_livree_moteur import ventiler_commande
from customization_app.rapprochement_liens import charger_liens_factures

DOCUMENTS = {"Sales Order", "Sales Invoice", "Delivery Note", "Payment Entry", "Journal Entry"}


def _autoriser(customer, commande=None, facture=None):
    if frappe.session.user == "Guest":
        frappe.throw("Connexion requise.", frappe.PermissionError)
    client = frappe.get_doc("Customer", customer)
    client.check_permission("read")
    if not frappe.has_permission("Payment Entry", ptype="read"):
        frappe.throw("La consultation des règlements est nécessaire pour ce rapprochement.", frappe.PermissionError)
    for doctype, name in (("Sales Order", commande), ("Sales Invoice", facture)):
        if name:
            document = frappe.get_doc(doctype, name)
            document.check_permission("read")
            if document.customer != customer:
                frappe.throw("La pièce ne correspond pas au client demandé.", frappe.PermissionError)
    return client


def _documents_source(source):
    documents = [{"doctype": "Sales Order", "name": source["commande"]}]
    documents += [{"doctype": "Sales Invoice", "name": n} for n in source.get("factures") or []]
    documents += [{"doctype": "Delivery Note", "name": l["bl"]} for l in source.get("livraisons") or []]
    documents += [{"doctype": p.get("piece_type") or "Payment Entry", "name": p["piece"]}
                  for p in source.get("dettes") or [] if p.get("piece") and not p["piece"].startswith("solde:")]
    return documents


def _verifier_documents(documents):
    """Les droits de chaque pièce restent applicables au rapport transversal."""
    par_type = defaultdict(set)
    for document in documents:
        if document.get("doctype") in DOCUMENTS and document.get("name"):
            par_type[document["doctype"]].add(document["name"])
    for doctype, names in par_type.items():
        permis = set(frappe.get_list(doctype, filters={"name": ["in", sorted(names)]},
                                     pluck="name", limit_page_length=0))
        if not names <= permis:
            frappe.throw("Certaines pièces liées ne sont pas consultables avec vos droits.", frappe.PermissionError)


def resumer(sources, jour):
    """PURE. Les frais et reliquats affectés sont déjà compris dans le solde."""
    lignes = []
    for name, source in sources.items():
        ventilation = ventiler_commande(source, jour)
        explication = ventilation["rapprochement"]
        lignes.append({"commande": name, **{k: ventilation[k] for k in ("total", "livree", "non_livree", "a_rapprocher")},
                       "livree_non_datee": ventilation["livree_non_datee"],
                       "affectations_commandes": ventilation["affectations_commandes"],
                       "frais_identifies": explication["frais_identifies"],
                       "reste_a_expliquer": explication["reste_a_expliquer"],
                       "commande_entierement_livree": explication["commande_entierement_livree"],
                       "motifs": explication["motifs"], "preuves": explication["preuves"],
                       "documents": _documents_source(source)})
    lignes.sort(key=lambda l: (-l["a_rapprocher"], -l["total"], l["commande"]))
    resume = {k: float(sum((Decimal(str(l[k])) for l in lignes), Decimal(0)))
              for k in ("total", "livree", "livree_non_datee", "non_livree", "a_rapprocher", "frais_identifies", "reste_a_expliquer")}
    return resume, lignes


@frappe.whitelist(methods=["GET"])
def analyser_client(customer, commande=None, facture=None):
    client = _autoriser(customer, commande, facture)
    jour = nowdate()
    invoices = frappe.get_all("Sales Invoice", filters={"customer": customer, "docstatus": 1},
                              pluck="name", limit_page_length=0)
    if facture:
        invoices = [facture] if facture in invoices else []
    liens = charger_liens_factures(invoices)
    if commande:
        invoices = [n for n in invoices if commande in liens["commandes"].get(n, [])
                    or any(l.get("facture") == n and l.get("sales_order") == commande
                           for l in liens["lignes"].values())]
        liens = charger_liens_factures(invoices)
    orders = frappe.get_all("Sales Order", filters={"customer": customer}, pluck="name", limit_page_length=0)
    if commande:
        orders = [commande]
    elif facture:
        orders = liens["commandes"].get(facture, [])
    sources = lire_commandes(commandes=orders, aujourdhui=jour, inclure_soldees=bool(commande or facture))
    documents = [{"doctype": "Sales Invoice", "name": n} for n in invoices]
    for source in sources.values():
        documents.extend(_documents_source(source))
        documents.extend(source.get("documents_consultes") or [])
        # Les motifs peuvent citer les couvertures : leur lecture est protégée aussi.
        for p in source.get("couvertures") or []:
            documents.append({"doctype": p.get("piece_type") or "Payment Entry", "name": p["piece"]})
    for ligne in liens["lignes"].values():
        for field, doctype in (("sales_order", "Sales Order"), ("delivery_note", "Delivery Note")):
            if ligne.get(field):
                documents.append({"doctype": doctype, "name": ligne[field]})
    _verifier_documents(documents)
    resume, lignes = resumer(sources, jour)
    anomalies = [f"Facture {n} : les références existantes ne suffisent pas à une affectation certaine."
                 for n in invoices if not liens["factures_fiables"].get(n)]
    if not commande and not facture:
        from customization_app.api import _repartition_par_compte
        solde_client = flt(_repartition_par_compte(customer)["total"], 3)
        ecart = flt(solde_client - resume["total"], 3)
        if abs(ecart) > .001:
            anomalies.append(f"Écart de {ecart:.3f} DT entre le solde client et les commandes identifiées : les pièces restent à vérifier.")
        resume["solde_client"] = solde_client
    from customization_app.rapprochement_application import preparer_liens
    candidates = sorted({p["facture"] for p in liens["preuves"]
                         if liens["factures_fiables"].get(p["facture"])})
    if len(candidates) > 500:
        anomalies.append("Plus de 500 factures ont des références à vérifier. Cet aperçu de complétion couvre les 500 premières. Ouvrez une facture pour la traiter séparément.")
        candidates = candidates[:500]
    ordinaires = frappe.get_all("Sales Invoice", filters={"name": ["in", candidates], "is_return": 0},
                                pluck="name", limit_page_length=0) if candidates else []
    plan = preparer_liens(customer, noms=ordinaires)
    resume["liens_retrouves"] = len(liens["preuves"])
    return {"client": customer, "nom": client.customer_name or customer, "date": jour,
            "resume": resume, "commandes": lignes, "liens_retrouves": liens["preuves"],
            "anomalies_client": anomalies, "plan_liens": plan, "ecritures_modifiees": False}
