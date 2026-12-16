"""Écarts de marge sur les prix et les paliers, sans écriture ni accès au site marchand."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt

from customization_app import marge_minimale as marge, tarifs_affichage as tarifs
from customization_app.analyse_articles import ALLOWED_USER


@frappe.whitelist()
def rapport(liste=None):
    """Par liste, prix de base relevés et paliers masqués, avec la marge avant correction."""
    if frappe.session.user != ALLOWED_USER and "System Manager" not in frappe.get_roles():
        frappe.throw(_("Accès réservé."), frappe.PermissionError)
    r = marge.reglage()
    if not r.get("actif"):
        return {"actif": False, "listes": {}}
    par_liste = defaultdict(list)
    codes = set()
    for p in tarifs.prix_en_vigueur(liste, toutes_unites=True):
        par_liste[p.price_list].append(p)
        codes.add(p.item_code)
    calcul = marge.Affichage(codes, r)
    tva = tarifs.taux_tva(codes)
    web = set(frappe.get_all("Item WooCommerce Server", filters={
        "enabled": 1, "parenttype": "Item", "woocommerce_id": ["is", "set"]}, pluck="parent"))
    listes = {}
    for nom, lignes in sorted(par_liste.items()):
        regles = tarifs.paliers(lignes, nom)
        ecarts = []
        for p in sorted(lignes, key=lambda x: x.item_code):
            code = p.item_code
            taux = tva.get(code, tarifs.TVA_PAR_DEFAUT)
            prix = flt(p.price_list_rate)
            d = calcul.prix(code, nom, prix, taux, regles.get(code), uom=p.uom)
            if d["releve"] or d["caches"]:
                ecarts.append(dict(article=code, nom=p.item_name, unite=p.uom or p.stock_uom,
                                   prix=prix, cout_ht=calcul.cout(code, p.uom), tva=taux,
                                   marge_base=d["marge_base"], prix_releve=d["releve"], plancher=d["plancher"],
                                   paliers_caches=d["caches"], sur_le_site=code in web))
        listes[nom] = ecarts
    return {"actif": True, "taux": r["taux"], "base": r["base"], "listes": listes, "site": _site(liste)}


def _site(liste):
    """Prix prévus, y compris les bases inchangées. Aucun appel à WooCommerce."""
    filtres = {"enable_sync": 1, "enable_price_list_sync": 1, "price_list": liste or tarifs.LISTE_SITE}
    lignes = []
    for serveur in frappe.get_all("WooCommerce Server", filters=filtres, fields=["name", "price_list"]):
        articles = tarifs.articles_site(serveur.name)
        prix = marge.prix_site(articles, serveur.price_list)
        for a in articles:
            d = prix[a.item_code]
            statut = "bloqué par le garde-fou" if d["bloque_garde_fou"] else "à synchroniser"
            prix_envoye = d["prix_envoye"]
            if d["prix_liste"] is None:
                statut = "sans tarif"
            elif a.variant_of and not a.id_modele:
                statut = "lien du modèle manquant"
                prix_envoye = None
            lignes.append(dict(serveur=serveur.name, liste=serveur.price_list, article=a.item_code,
                               prix_liste=d["prix_liste"], prix_commande=d["prix_commande"],
                               prix_envoye=prix_envoye,
                               cout_ht=d["cout_ht"], bloque_garde_fou=d["bloque_garde_fou"], statut=statut))
    return lignes
