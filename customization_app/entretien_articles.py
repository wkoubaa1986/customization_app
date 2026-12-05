"""Références actives d'une famille d'entretien, sans présumer leur compatibilité.

La lecture est bornée aux codes des familles demandées, en une seule requête Item.
Le panneau distingue ces candidats des liens de compatibilité validés du catalogue.
"""
from __future__ import annotations

import re

import frappe
from frappe.utils import cint

from customization_app import pieces_a_changer as PC


PREFIXES = {
    "pp": ("C-10'-PP-", "QF-10'-PP-"),
    "udf": ("C-10'-UDF", "QF-10'-UDF", "C-10'B-UDF"),
    "cto": ("C-10'-CTO", "QF-10'-CTO", "C-10'B-CTO"),
    "t33": ("F-T33-C",),
    "mineral": ("F-T33-M",),
    "alcalin": ("F-T33-A",),
}
CHAMPS = ("name", "item_name", "item_group", "disabled", "has_variants", "image")


def articles_par_famille(cles: set) -> dict:
    """{code: Item} des références réelles couvrant uniquement les familles demandées.

    Une famille n'est pas une preuve de compatibilité : raccordement et format restent à
    vérifier par l'appelant. Les T33 BIG sont conservés comme candidats identifiables.
    Une lampe exige une puissance précise. Les membranes sont volontairement exclues :
    elles restent sélectionnées par lien validé ou référence d'achat dans l'historique.
    """
    besoins = {cle for cle in (cles or set()) if isinstance(cle, str)} - {"membrane", "lampe_uv"}
    prefixes, exacts = set(), set()
    for cle in besoins:
        prefixes.update(PREFIXES.get(cle, ()))
        puissance = re.fullmatch(r"lampe_uv:([1-9][0-9]*)", cle)
        if puissance:
            prefixes.add("L-UV-" + puissance.group(1))
        elif cle.startswith("pf:") and cle[3:]:
            exacts.add(cle[3:])
        elif cle == "resine":
            exacts.update(PC.RESINES)
    if {"pp", "udf", "cto"} <= besoins:
        exacts.update(PC.PACKS_PREFILTRES)
    filtres = [["name", "like", prefixe + "%"] for prefixe in sorted(prefixes)]
    if exacts:
        filtres.append(["name", "in", sorted(exacts)])
    if not filtres:
        return {}
    articles = frappe.get_all("Item", filters={"disabled": 0, "has_variants": 0}, or_filters=filtres,
                              fields=list(CHAMPS), order_by="name asc", limit_page_length=0)
    resultat = {}
    for ligne in articles:
        article = frappe._dict(ligne)
        if cint(article.disabled) or cint(article.has_variants):
            continue
        couvre = PC.pieces_de_l_article(article.name, article.item_group)
        # Le préfixe 6 peut aussi trouver 60 W ; seule la clé exacte 6 W est retenue.
        if couvre and couvre <= besoins:
            resultat[article.name] = article
    return resultat
