"""Portefeuilles des commerciaux et machines achetées par les clients actifs."""
from collections import defaultdict
import re

import frappe
from frappe.utils import flt, now_datetime, nowdate

from customization_app.clients_b2b import _commerciaux_employes, _geo_par_client, _guard, tournees_ouvertes
from customization_app.rapport_prime import debit_gpd
from customization_app.reglages_clients_b2b import _json, _noms


FAMILLES = {"Osmoseurs Industriels": "Osmoseur industriel", "Appareils commerciaux": "Osmoseur commercial",
            "Bi-osmose": "Bi-osmose", "Adoucisseurs Industriels": "Adoucisseur industriel",
            "Adoucisseurs Commerciaux": "Adoucisseur commercial"}


def _capacite(article):
    if not article.item_group.startswith("Adoucisseurs"):
        return debit_gpd(article.name, article.item_name), "GPD"
    # La désignation peut aussi annoncer un débit horaire ou le diamètre de la bouteille.
    resine = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:l(?:itres?)?)\s+(?:de\s+)?résine", article.item_name or "", re.I)
    if not resine:
        resine = re.search(r"(\d+(?:[.,]\d+)?)\s*L\b", article.name, re.I)
    return (float(resine[1].replace(",", ".")) if resine else None), "L de résine"


def _achats_machines(clients):
    articles = {a.name: a for a in frappe.get_all("Item", filters={"item_group": ["in", list(FAMILLES)]},
                                                   fields=["name", "item_name", "item_group"])}
    if not clients or not articles:
        return {}
    mouvement = defaultdict(lambda: defaultdict(lambda: [0., 0.]))
    origine = {}
    # La même vente peut se retrouver sur une commande, un BL et une facture.
    # Les retours référencent la ligne ou la pièce d'origine dans la même famille de documents.
    sources = (
        ("Sales Order", "transaction_date", "p.name", "NULL", "NULL",
         [("custom_type_de_transaction", "=", "Vente directe sans BL et Facture"), ("custom_retour_colis", "=", 0)]),
        ("Delivery Note", "posting_date", "l.against_sales_order", "l.against_sales_invoice", "l.dn_detail", []),
        ("Sales Invoice", "posting_date", "l.sales_order", "NULL", "l.sales_invoice_item",
         [("is_opening", "!=", "Yes"), ("is_consolidated", "=", 0)]),
        ("POS Invoice", "posting_date", "l.sales_order", "NULL", "l.pos_invoice_item", [("is_opening", "!=", "Yes")]),
    )
    for dt, date, commande, facture, ligne_origine, conditions in sources:
        if not frappe.has_permission(dt, "read"):
            continue
        filtres = [[dt, *condition] for condition in conditions]
        filtres += [[dt, "docstatus", "=", 1], [dt, date, "<=", nowdate()], [dt + " Item", "item_code", "in", list(articles)]]
        pieces = frappe.get_list(dt, filters=filtres, pluck="name", distinct=True, order_by="", limit_page_length=0)
        if not pieces:
            continue
        retour = "NULL" if dt == "Sales Order" else "p.return_against"
        so_detail = "NULL" if dt == "Sales Order" else "l.so_detail"
        facturee = dt in ("Sales Invoice", "POS Invoice")
        bl = "COALESCE(NULLIF(l.delivery_note,''), dn.parent)" if facturee else "NULL"
        lien_bl = "LEFT JOIN `tabDelivery Note Item` dn ON dn.name=l.dn_detail" if facturee else ""
        lignes = frappe.db.sql(f"""
            SELECT p.customer, p.name piece, l.name ligne, l.item_code, l.stock_qty,
                   COALESCE(NULLIF({commande},''), soi.parent) commande, {bl} bl, {facture} facture,
                   {retour} retour, {ligne_origine} ligne_origine
            FROM `tab{dt} Item` l JOIN `tab{dt}` p ON p.name=l.parent
            LEFT JOIN `tabSales Order Item` soi ON soi.name={so_detail}
            {lien_bl}
            WHERE l.parent IN %(pieces)s AND l.item_code IN %(articles)s AND l.base_net_amount!=0
            ORDER BY (l.stock_qty < 0), p.name, l.idx
        """, {"pieces":tuple(pieces), "articles":tuple(articles)}, as_dict=True)
        for r in lignes:
            if r.customer not in clients:
                continue
            def cle(type_doc, nom):
                return (r.customer, r.item_code, type_doc, nom)
            source = (origine.get(cle(dt, r.ligne_origine)) or
                      (cle("Sales Order", r.commande) if r.commande else None) or
                      origine.get(cle(dt, r.retour)) or origine.get(cle("Delivery Note", r.bl)) or
                      (cle("Sales Invoice", r.facture) if r.facture else cle(dt, r.retour or r.piece)))
            origine[cle(dt, r.piece)] = origine[cle(dt, r.ligne)] = source
            quantites = mouvement[source][dt]
            if r.stock_qty > 0:
                quantites[0] += r.stock_qty
            else:
                quantites[1] -= r.stock_qty
    codes = defaultdict(set)
    for (client, code, _, _), sources_lues in mouvement.items():
        effectives = [q for dt,q in sources_lues.items() if dt != "Sales Order"] or list(sources_lues.values())
        if max(q[0] for q in effectives) > max(q[1] for q in effectives):
            codes[client].add(code)
    resultat = {}
    for client, noms in codes.items():
        machines = []
        for code in sorted(noms):
            a = articles[code]
            capacite, unite = _capacite(a)
            machines.append(dict(article=code, famille=FAMILLES[a.item_group], capacite=capacite, unite=unite))
        resultat[client] = machines
    return resultat


def _fiches(clients):
    """Charger les parents et leurs tables par lots pour les contrôles de permission sur la fiche complète."""
    tables = frappe.get_meta("Customer").get_table_fields()
    for i in range(0, len(clients), 400):
        noms = clients[i:i+400]
        parents = {r.name:r for r in frappe.get_all("Customer", filters={"name":["in",noms]}, fields=["*"])}
        for df in tables:
            enfants = frappe.get_all(df.options, filters={"parenttype":"Customer","parentfield":df.fieldname,
                                     "parent":["in",noms]}, fields=["*"], order_by="parent, idx")
            for r in enfants:
                if r.parent in parents:
                    parents[r.parent].setdefault(df.fieldname, []).append(r)
        for nom in noms:
            if nom in parents:
                yield frappe.get_doc(dict(parents[nom], doctype="Customer"))


def _equipe(doc):
    return [{"nom": r.sales_person, "part": flt(r.allocated_percentage)} for r in doc.sales_team]


def _modifiable(doc):
    return bool(doc.docstatus == 0 and not doc.meta.get_field("sales_team").read_only
                and doc.has_permission("write") and doc.has_permlevel_access_to("sales_team", permission_type="write"))


def _remplacer_equipe(doc, commercial):
    # Un save complet de Customer synchronise aussi les coordonnées et le contact principal.
    # Seule la table sales_team change ici, avec version et horodatage de la fiche parente.
    doc.check_if_locked()
    doc.load_doc_before_save(raise_exception=True)
    doc.set("sales_team", [{"sales_person": commercial, "allocated_percentage": 100}])
    doc._action = "save"
    doc.validate_workflow()
    doc.update_child_table("sales_team")
    doc.modified, doc.modified_by = now_datetime(), frappe.session.user
    frappe.db.set_value("Customer", doc.name, {"modified": doc.modified, "modified_by": doc.modified_by},
                        update_modified=False)
    doc.save_version()
    frappe.clear_document_cache("Customer", doc.name)
    doc.notify_update()


@frappe.whitelist()
def tableau():
    _guard()
    clients = frappe.get_list("Customer", filters={"disabled": 0},
                              pluck="name", order_by="customer_name, name", limit_page_length=0)
    geo = _geo_par_client(clients)
    machines = _achats_machines(set(clients))
    lignes = []
    for doc in _fiches(clients):
        client = doc.name
        if not doc.has_permission("read") or not doc.has_permlevel_access_to("sales_team", permission_type="read"):
            continue
        lieu = geo.get(client, {})
        lignes.append({"client": client, "nom": doc.customer_name or client, "groupe": doc.customer_group,
                       "secteur": lieu.get("secteur") or "", "ville": lieu.get("ville") or "",
                       "machines": machines.get(client, []), "equipe": _equipe(doc),
                       "version": str(doc.modified), "modifiable": _modifiable(doc)})
    vendeurs = frappe.get_all("Sales Person", filters={"enabled": 1, "is_group": 0}, pluck="name",
                              order_by="name", limit_page_length=0)
    return {"lignes": lignes, "commerciaux": vendeurs, "tournees": tournees_ouvertes(),
            "commerciaux_employes": _commerciaux_employes()}


@frappe.whitelist(methods=["POST"])
def affecter(clients, commercial, versions):
    """Un commercial à 100 % sur chaque fiche confirmée ; le lot est indivisible."""
    _guard()
    noms = _noms(clients)
    versions = _json(versions)
    if not isinstance(versions, dict) or set(versions) != set(noms):
        frappe.throw("Actualisez la répartition avant de confirmer.", frappe.TimestampMismatchError)
    if not isinstance(commercial, str) or not commercial.strip():
        frappe.throw("Choisissez un commercial.")
    vendeur = frappe.db.get_value("Sales Person", commercial, ["enabled", "is_group"], as_dict=True, for_update=True)
    if not vendeur or not vendeur.enabled or vendeur.is_group:
        frappe.throw("Choisissez un commercial actif.")
    point = "affectation_" + frappe.generate_hash(length=10)
    frappe.db.savepoint(point)
    docs = []
    try:
        for nom in noms:
            doc = frappe.get_doc("Customer", nom, for_update=True)
            doc.check_permission("read")
            if not _modifiable(doc) or not doc.has_permlevel_access_to("sales_team", permission_type="read"):
                frappe.throw("Vous ne pouvez pas affecter ce client.", frappe.PermissionError)
            if doc.disabled:
                frappe.throw("Cette sélection contient un client inactif.")
            if str(doc.modified) != versions[nom]:
                frappe.throw("Une fiche sélectionnée a changé. Actualisez la répartition et vérifiez la sélection.",
                             frappe.TimestampMismatchError)
            docs.append(doc)
        nouvelle_equipe = [{"nom": commercial, "part": 100}]
        modifies = 0
        lignes = []
        for doc in docs:
            if _equipe(doc) != nouvelle_equipe:
                _remplacer_equipe(doc, commercial)
                modifies += 1
            lignes.append({"client": doc.name, "version": str(doc.modified), "equipe": _equipe(doc)})
        return {"modifies": modifies, "lignes": lignes}
    except Exception:
        frappe.db.rollback(save_point=point)
        for doc in docs:
            frappe.clear_document_cache("Customer", doc.name)
        raise
