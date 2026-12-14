"""Garanties publiées par article ou groupe. Les liens natifs suivent les renommages ERPNext."""
import frappe
from frappe.utils.nestedset import get_ancestors_of


DOCTYPE = "Garantie Produit"
CIBLES = {"Item": "article", "Item Group": "groupe"}
TEXTES = ("couverture", "exclusions", "conditions")
CHAMPS = ["article", "groupe", "duree_mois", *TEXTES]


def fiche(ligne):
    type_cible = "Item" if ligne.get("article") else "Item Group"
    return {"cible_type": type_cible, "cible": ligne.get(CIBLES[type_cible]),
            "duree_mois": ligne.get("duree_mois"),
            **{champ: ligne.get(champ) for champ in TEXTES if ligne.get(champ)}}


def actives(or_filters=None):
    lignes = frappe.get_all(DOCTYPE, filters={"actif": 1}, or_filters=or_filters, fields=CHAMPS,
                            order_by="article asc, groupe asc, name asc")
    return [fiche(ligne) for ligne in lignes]


def resoudre(article, groupes_proches, garanties):
    index = {(g["cible_type"], g["cible"]): g for g in garanties}
    regle = index.get(("Item", article))
    if regle is None:
        regle = next((index["Item Group", g] for g in groupes_proches if ("Item Group", g) in index), None)
    return {"article": article, "statut": "renseigné" if regle else "non renseigné", "garantie": regle}


def pour_article(article, garanties=None):
    if not isinstance(article, str) or not article.strip():
        frappe.throw("Le code article est requis.")
    item = frappe.db.get_value("Item", article, ["name", "item_group"], as_dict=True)
    if not item:
        frappe.throw("Article introuvable.", frappe.DoesNotExistError)
    groupes = [item.item_group, *get_ancestors_of("Item Group", item.item_group)] if item.item_group else []
    if garanties is None:
        portees = {"article": item.name}
        if groupes:
            portees["groupe"] = ["in", groupes]
        garanties = actives(or_filters=portees)
    return resoudre(item.name, groupes, garanties)


def voir_garantie(article):
    return pour_article(article)


def definir_garantie(cible_type, cible, duree_mois, actif, couverture=None, exclusions=None, conditions=None):
    from customization_app.sessions_articles import sandbox

    if not sandbox.active():
        frappe.throw("Une copie de session Articles est requise.", frappe.PermissionError)
    sandbox.ensure_catalogue_open()
    if not isinstance(cible_type, str) or cible_type not in CIBLES or not isinstance(cible, str) or not cible.strip():
        frappe.throw("Choisir une cible Item ou Item Group avec son identifiant exact.")
    if type(duree_mois) is not int or duree_mois < 0 or type(actif) is not bool:
        frappe.throw("Indiquer une durée entière en mois et un booléen actif.")
    champ = CIBLES[cible_type]
    nom = frappe.db.get_value(DOCTYPE, {champ: cible}, "name", for_update=True)
    doc = frappe.get_doc(DOCTYPE, nom, for_update=True) if nom else frappe.new_doc(DOCTYPE)
    doc.set(champ, cible)
    doc.duree_mois = duree_mois
    doc.actif = int(actif)
    for cle, valeur in (("couverture", couverture), ("exclusions", exclusions), ("conditions", conditions)):
        if valeur is not None:
            if not isinstance(valeur, str):
                frappe.throw("Les conditions de la garantie doivent être du texte.")
            doc.set(cle, valeur.strip())
    doc.save()
    return dict(fiche(doc), actif=bool(doc.actif))


def permission_document(doc, ptype, user):
    # Le rôle MCP dispose des droits natifs nécessaires au retrait dans la copie.
    # Sur la source, seul le gestionnaire peut éditer ou publier les garanties.
    from customization_app.sessions_articles.sandbox import active
    if ptype in {"create", "write", "delete"} and not active() and "System Manager" not in frappe.get_roles(user):
        return False
    return None
