"""Comptage du dépôt défectueux et sorties pour perte décidées par Wassim."""
import json
import math

import frappe
from frappe.utils import flt, now_datetime

from customization_app import stock_entrepots as stock

DECIDEUR = "koubaawassim@gmail.com"
TYPE_SORTIE = "Inventaire - sortie"


def _entrepot():
    return frappe.db.get_single_value(stock.CONFIG, "entrepot_defectueux")


def references(depot):
    return frappe.db.sql("""select b.item_code code, i.item_name libelle, i.stock_uom unite,
                i.item_group groupe, b.actual_qty attendu, b.valuation_rate taux
            from tabBin b join tabItem i on i.name=b.item_code
            where b.warehouse=%s and b.actual_qty!=0 order by b.item_code""", depot, as_dict=True)


def completer(feuille):
    depot = feuille.get("entrepot_defectueux") or _entrepot()
    if not depot:
        return False
    if depot in (stock.magasin(), frappe.db.get_single_value(stock.CONFIG, "entrepot_hall")):
        frappe.throw("Le dépôt défectueux doit être distinct du Magasin et du Hall.")
    changement = not feuille.get("entrepot_defectueux")
    feuille["entrepot_defectueux"] = depot
    connus = {l["code"] for l in feuille["lignes"] if l["entrepot"] == depot}
    for r in references(depot):
        if r.code not in connus:
            feuille["lignes"].append(dict(r, entrepot=depot, zone=depot, defectueux=True))
            changement = True
    return changement


def ajouter_article(feuille, code):
    depot = feuille.get("entrepot_defectueux")
    if not depot or depot != _entrepot():
        frappe.throw("Le dépôt défectueux doit être configuré.")
    if any(l.get("defectueux") and l["code"] == code for l in feuille["lignes"]):
        return
    article = frappe.db.get_value("Item", {"name": code, "is_stock_item": 1},
                                  ["item_name", "stock_uom", "item_group"], as_dict=True)
    if not article:
        frappe.throw("Choisissez un article suivi en stock.")
    solde = frappe.db.get_value("Bin", {"item_code": code, "warehouse": depot},
                                ["actual_qty", "valuation_rate"]) or (0, 0)
    feuille["lignes"].append(dict(code=code, entrepot=depot, zone=depot, libelle=article.item_name,
                                  unite=article.stock_uom, groupe=article.item_group, attendu=flt(solde[0]),
                                  taux=flt(solde[1]), defectueux=True))


def reste_valide(feuille):
    """Les quantités d'une sortie annulée redeviennent disponibles à la décision."""
    reste = {l["code"]: max(0, flt(l.get("compte"), 6)) for l in feuille["lignes"] if l.get("defectueux")}
    pertes = feuille.get("pertes_defectueux") or []
    pieces = [p["piece"] for p in pertes]
    actives = set(frappe.get_all("Stock Entry", filters={"name": ["in", pieces], "docstatus": 1},
                                 pluck="name")) if pieces else set()
    for perte in pertes:
        if perte["piece"] in actives:
            for code, quantite in perte["quantites"].items():
                reste[code] = flt(reste[code] - quantite, 6)
    return reste


def autoriser_sortie(doc, method=None):
    if doc.stock_entry_type != TYPE_SORTIE:
        return
    depot = _entrepot()
    if depot and any(l.s_warehouse == depot for l in doc.items):
        if frappe.session.user != DECIDEUR or not frappe.flags.get("perte_defectueux_validee"):
            frappe.throw("La sortie pour perte du dépôt défectueux doit être créée par Wassim depuis un comptage validé.",
                         frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def creer(name, version, quantites):
    from customization_app import comptage_mensuel as c

    if frappe.session.user != DECIDEUR:
        frappe.throw("Seul Wassim peut créer cette perte.", frappe.PermissionError)
    doc, _ = c._charger(name, verrou=True)
    if doc.statut != c.VALIDE or str(doc.modified) != version:
        frappe.throw("Ouvrez la dernière version du comptage validé avant de créer la perte.")
    feuille = json.loads(doc.feuille)
    depot = feuille.get("entrepot_defectueux")
    if not depot or depot != _entrepot():
        frappe.throw("Le dépôt défectueux de cette fiche ne correspond pas au dépôt configuré.")
    selection = frappe.parse_json(quantites)
    if not isinstance(selection, dict) or not selection:
        frappe.throw("Sélectionnez au moins un article et sa quantité.")
    reste = reste_valide(feuille)
    societe = frappe.db.get_value("Warehouse", depot, "company")
    compte, centre = frappe.db.get_value("Company", societe, ["stock_adjustment_account", "cost_center"])
    sortie = frappe.new_doc("Stock Entry")
    sortie.update(dict(company=societe, stock_entry_type=TYPE_SORTIE, purpose="Material Issue", from_warehouse=depot,
                       remarks=f"Perte de stock défectueux après comptage validé {doc.name}."))
    quantites_sorties = {}
    for code in sorted(selection):
        try:
            qte = float(selection[code])
        except (ValueError, TypeError, OverflowError):
            frappe.throw("Quantité de perte invalide.")
        if not math.isfinite(qte) or qte <= 0 or flt(qte, 6) != qte or qte > reste.get(code, 0):
            frappe.throw("La quantité à sortir doit être positive et comprise dans le solde du comptage validé.")
        actuel = frappe.db.get_value("Bin", {"warehouse": depot, "item_code": code}, "actual_qty", for_update=True)
        if qte > flt(actuel, 6):
            frappe.throw(f"Stock disponible insuffisant pour {frappe.utils.escape_html(code)}.")
        quantites_sorties[code] = qte
        sortie.append("items", dict(item_code=code, qty=qte, s_warehouse=depot, expense_account=compte, cost_center=centre))
    sortie.insert()
    frappe.flags.perte_defectueux_validee = True
    try:
        sortie.submit()
    finally:
        frappe.flags.pop("perte_defectueux_validee", None)
    feuille.setdefault("pertes_defectueux", []).append(dict(piece=sortie.name, quantites=quantites_sorties,
                                                            par=frappe.session.user, le=str(now_datetime())))
    doc.feuille = json.dumps(feuille, ensure_ascii=False)
    doc.save(ignore_permissions=True)
    return sortie.name

