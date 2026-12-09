"""Achats facturés par fournisseur local dans Pilotage stock & achats."""
import frappe
from frappe.utils import flt, nowdate

from customization_app.pilotage_stock import _access, resolve_image
from customization_app.prime_stock_achats import GROUPE_IMPORT, PAYS_LOCAL, _condition_fournisseur_local
from customization_app.zones_magasin import _societe


def _fournisseurs(nom=None):
    visibles = frappe.get_list("Supplier", filters={"name": nom} if nom else {},
                               pluck="name", limit_page_length=0)
    if not visibles:
        return []
    return frappe.db.sql(f"""
        select s.name, s.supplier_name, s.disabled from tabSupplier s
        where s.name in %(visibles)s and {_condition_fournisseur_local()}
        order by s.supplier_name, s.name
    """, {"visibles": tuple(visibles), "import": GROUPE_IMPORT, "pays": PAYS_LOCAL}, as_dict=True)


def _achats(societe, fournisseurs, codes=None):
    if not fournisseurs or codes == []:
        return []
    factures = frappe.get_list("Purchase Invoice", filters={
        "company": societe, "supplier": ["in", fournisseurs], "docstatus": 1,
        "posting_date": ["<=", nowdate()]}, pluck="name", limit_page_length=0)
    if not factures:
        return []
    # Une facture peut contenir plusieurs lignes du même article, voire plusieurs conditionnements.
    condition_articles = "and i.item_code in %(codes)s" if codes is not None else ""
    return frappe.db.sql(f"""
        select x.supplier, x.facture, x.jour, x.avoir, x.code, max(x.nom) nom, x.unite,
               sum(x.quantite) quantite, sum(x.montant) montant,
               sum(if(x.avoir=0 and x.quantite>0,x.quantite,0)) quantite_achetee,
               sum(if(x.avoir=0 and x.quantite>0,x.montant,0)) montant_achete
        from (
            select p.supplier, p.name facture, p.posting_date jour, p.posting_time heure, p.creation,
                   p.is_return avoir, coalesce(i.item_code,'') code, coalesce(nullif(i.item_name,''),i.item_code,'') nom,
                   if(i.stock_qty!=0 and coalesce(i.stock_uom,'')!='',i.stock_uom,i.uom) unite,
                   if(i.stock_qty!=0 and coalesce(i.stock_uom,'')!='',i.stock_qty,i.qty) quantite,
                   i.base_net_amount montant
            from `tabPurchase Invoice` p join `tabPurchase Invoice Item` i on i.parent=p.name
            where p.name in %(factures)s and p.docstatus=1 and coalesce(p.is_opening,'No')!='Yes' {condition_articles}
        ) x
        group by x.supplier,x.facture,x.jour,x.heure,x.creation,x.avoir,x.code,if(x.code='',x.nom,''),x.unite
        order by x.jour desc,x.heure desc,x.creation desc,x.facture desc,x.code,x.unite
    """, {"factures": tuple(factures), "codes": tuple(codes or ())}, as_dict=True)


def _cle_article(ligne):
    return (ligne.code, ligne.nom if not ligne.code else "", ligne.unite or "")


def _catalogue(fournisseurs, lignes):
    repertoire = {s.name: dict(s, articles={}) for s in fournisseurs}
    for r in lignes:
        articles = repertoire[r.supplier]["articles"]
        article = articles.setdefault(_cle_article(r), dict(code=r.code, nom=r.nom, unite=r.unite,
                                      quantite=0, montant=0, prix=None, date=None, facture=None))
        article["quantite"] += r.quantite
        article["montant"] += r.montant
        if article["facture"] is None and r.quantite_achetee > 0:
            article.update(prix=r.montant_achete / r.quantite_achetee, date=r.jour, facture=r.facture)
    for s in repertoire.values():
        s["articles"] = sorted(s["articles"].values(), key=lambda a: ((a["nom"] or a["code"]).casefold(), a["code"], a["unite"] or ""))
        s["montant"] = flt(sum(a["montant"] for a in s["articles"]), 3)
    return list(repertoire.values())


def photos_articles(codes):
    codes = {code for code in codes if code}
    if not codes:
        return {}
    champs = ["item_code", "image", "variant_of"]
    articles = frappe.get_list("Item", filters={"name": ["in", list(codes)]}, fields=champs, limit_page_length=0)
    catalogue = {a.item_code: a for a in articles}
    parents = {a.variant_of for a in articles if not a.image and a.variant_of} - catalogue.keys()
    if parents:
        for modele in frappe.get_list("Item", filters={"name": ["in", list(parents)]}, fields=champs, limit_page_length=0):
            catalogue[modele.item_code] = modele
    return {a.item_code: resolve_image(a, catalogue) for a in articles}


@frappe.whitelist()
def catalogue():
    _access()
    societe = _societe()
    fournisseurs = _fournisseurs()
    lignes = _achats(societe, [s.name for s in fournisseurs])
    repertoire = _catalogue(fournisseurs, lignes)
    images = photos_articles(r.code for r in lignes)
    for fournisseur in repertoire:
        for article in fournisseur["articles"]:
            article.update(images.get(article["code"], {}))
    return dict(fournisseurs=repertoire, societe=societe,
                devise=frappe.get_cached_value("Company", societe, "default_currency"))


@frappe.whitelist()
def historique(fournisseur: str, code: str = "", nom: str = "", unite: str = ""):
    _access()
    if not fournisseur or not _fournisseurs(fournisseur):
        frappe.throw("Fournisseur local inaccessible.", frappe.PermissionError)
    cle = (code or "", nom if not code else "", unite or "")
    return [dict(facture=r.facture, date=r.jour, avoir=r.avoir, quantite=r.quantite, montant=r.montant,
                 prix=(r.montant_achete / r.quantite_achetee if r.quantite_achetee else
                       r.montant / r.quantite if r.quantite else None))
            for r in _achats(_societe(), [fournisseur]) if _cle_article(r) == cle]
