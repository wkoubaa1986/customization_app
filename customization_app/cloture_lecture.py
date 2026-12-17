"""Lectures étroites du MCP de gestion. Les contrôles de rôle et de document se cumulent."""
from collections import defaultdict
from datetime import timedelta

import frappe
from frappe.utils import getdate, nowdate

from customization_app import cloture_analyse as analyse

PRODUCTION = "aquaworldservicing.opssync.pro"
DEV = "mysite.localhost"
MAX_LIGNES = 40000


def lire(doctype, champs, filtres, parent=None):
    """Les appelants fixent types, champs et filtres. Seuls les parents déjà visibles sont admis."""
    if not frappe.has_permission(parent or doctype, "read"):
        raise frappe.PermissionError
    colonnes = champs.split()
    rows = frappe.get_list(doctype, filters=filtres, fields=colonnes, parent_doctype=parent,
                           order_by="name asc", limit_page_length=MAX_LIGNES + 1)
    if len(rows) > MAX_LIGNES or any(not set(colonnes).issubset(row) for row in rows):
        raise ValueError("Lecture tronquée ou champs invisibles")
    return rows


def par_lot(dt, champs, filtres, champ, valeurs, parent=None):
    valeurs = sorted(set(valeurs))
    rows = []
    for pos in range(0, len(valeurs), 500):
        rows.extend(lire(dt, champs, {**filtres, champ: ["in", valeurs[pos:pos+500]]}, parent))
        if len(rows) > MAX_LIGNES:
            raise ValueError("Lecture tronquée")
    return rows


def enfants(dt, champs, parent, noms, champ):
    return par_lot(dt, "parent " + champs, {"parenttype": parent, "parentfield": champ},
                   "parent", noms, parent)


def groupe(rows, champ):
    groupes = defaultdict(list)
    for row in rows:
        groupes[row[champ]].append(row)
    return groupes


def index(rows):
    return {r["name"]: r for r in rows}


def identite():
    from customization_app import assistant_chatgpt as A
    A._acces()
    site, jour = frappe.local.site, getdate(nowdate())
    dev = bool(frappe.conf.get("developer_mode"))
    env = "DEV" if site == DEV and dev else "PRODUCTION" if site == PRODUCTION and not dev else "INCONNU"
    res = dict(site=site, environnement=env, version=analyse.VERSION, date_site=str(jour),
               mois_precedent=str(jour.replace(day=1) - timedelta(days=1))[:7],
               societe_attendue=A.CD.COMPANY, societe_verifiee=False, acces="SITE_NON_RECONNU")
    if env == "INCONNU":
        return res
    try:
        from bank_retenue_sync.api import cloture
        if not set(frappe.get_roles()).intersection(cloture.ROLES_LECTURE):
            return dict(res, acces="ROLE_COMPTABLE_REQUIS")
        cloture._guard()
        societes = lire("Company", "name default_currency", {})
        if len(societes) != 1 or societes[0]["name"] != A.CD.COMPANY or societes[0]["default_currency"] != "TND":
            return dict(res, acces="SOCIETE_NON_VERIFIEE")
        return dict(res, societe_verifiee=True, societe=A.CD.COMPANY, acces="LECTURE_SOUS_PERMISSIONS")
    except frappe.PermissionError:
        return dict(res, acces="LECTURE_REFUSEE")
    except Exception:
        return dict(res, acces="IDENTITE_INCOMPLETE")


def _serie(r, societe):
    filtres = {"company": societe, "docstatus": ["in", [0, 1]],
               "posting_date": ["between", [r.mois[:4] + "-01-01", r.mois[:4] + "-12-31"]]}
    return lire("Sales Invoice", "name posting_date docstatus custom_numero_facture", filtres)


def _flux(r, societe):
    from bank_retenue_sync.facturation.tva import ventiler
    from customization_app.facturation_numbering import COMPTES_BANCAIRES

    mois = ["between", [r.debut, r.fin]]
    actifs = dict(company=societe, docstatus=1)
    champs_so = ("name customer delivery_status status docstatus currency advance_paid per_billed "
                 "net_total grand_total delivery_date")
    so = index(lire("Sales Order", champs_so, dict(actifs, delivery_date=mois)))
    bl = index(lire("Delivery Note", "name customer is_return", dict(actifs, posting_date=mois)))
    livrees, incertains = set(), set()
    bons = enfants("Delivery Note Item", "against_sales_order so_detail item_code qty",
                   "Delivery Note", bl, "items")
    for it in bons:
        livraison = bl[it["parent"]]
        commande = it["against_sales_order"]
        if not commande or livraison["is_return"]:
            r.alerte("livraison_a_verifier", it["parent"])
            incertains.add(livraison["customer"])
        else:
            livrees.add(commande)
    noms = set(so) | livrees
    so.update(index(par_lot("Sales Order", champs_so, {"company": societe}, "name", noms - set(so))))
    factures = index(lire("Sales Invoice",
                          "name posting_date docstatus status customer is_return currency net_total "
                          "grand_total outstanding_amount total_taxes_and_charges",
                          dict(actifs, posting_date=mois, is_opening="No")))
    lignes = enfants("Sales Invoice Item", "item_code qty net_amount sales_order so_detail delivery_note",
                     "Sales Invoice", factures, "items")
    taxes = enfants("Sales Taxes and Charges",
                    "rate tax_amount_after_discount_amount item_wise_tax_detail description account_head",
                    "Sales Invoice", factures, "taxes")
    taxes = [dict(t, tax_amount=t["tax_amount_after_discount_amount"]) for t in taxes]

    champs_pe = ("name posting_date party payment_type paid_to mode_of_payment paid_amount "
                 "unallocated_amount paid_from_account_currency paid_to_account_currency")
    filtres_pe = dict(actifs, party_type="Customer")
    paiements = index(lire("Payment Entry", champs_pe, dict(filtres_pe, posting_date=mois)))
    tiers = {x["customer"] for rows in (so, factures, bl) for x in rows.values()}
    # Inclut les avances antérieures et les paiements à cheval sur plusieurs commandes.
    paiements.update(index(par_lot("Payment Entry", champs_pe, dict(filtres_pe, posting_date=["<", r.debut]),
                                    "party", tiers)))
    paiements.update(index(lire("Payment Entry", champs_pe, dict(
        filtres_pe, posting_date=["<", r.debut], unallocated_amount=[">", 0]))))
    references = enfants("Payment Entry Reference", "reference_doctype reference_name allocated_amount",
                         "Payment Entry", paiements, "references")
    refs = groupe(references, "parent")
    # Les anciennes pièces entièrement imputées ailleurs ne sont pas un flux du mois.
    paiements = {n: p for n, p in paiements.items() if str(p["posting_date"]) >= r.debut
                 or analyse.montant(p["unallocated_amount"]) or not refs[n]
                 or any(x["reference_name"] in so or x["reference_name"] in factures for x in refs[n])}
    factures_liees = {x["reference_name"] for x in references if x["parent"] in paiements
                       and x["reference_doctype"] == "Sales Invoice"} - set(factures)
    autres = index(par_lot("Sales Invoice", "name customer docstatus", actifs, "name", factures_liees))
    liens_externes = enfants("Sales Invoice Item", "sales_order", "Sales Invoice", autres, "items")
    associees = {x["reference_name"] for x in references if x["parent"] in paiements
                 and x["reference_doctype"] == "Sales Order"}
    associees.update(x["sales_order"] for x in lignes + liens_externes if x["sales_order"])
    so.update(index(par_lot("Sales Order", champs_so, {"company": societe}, "name", associees - set(so))))
    items = enfants("Sales Order Item", "name item_code item_group qty rate net_amount uom",
                    "Sales Order", so, "items")
    tiers.update(x["party"] for x in paiements.values())
    tiers.update(x["customer"] for x in so.values())
    clients = index(par_lot("Customer", "name customer_group custom_generation_facture_mensuelle",
                            {}, "name", tiers))
    codes = {i["item_code"] for i in items}
    tarifs = par_lot("Item Price", "item_code price_list_rate uom currency valid_from valid_upto",
                     {"price_list": "Pro Grand Rayon", "selling": 1}, "item_code", codes)
    tarifs = [t for t in tarifs if (not t["valid_from"] or str(t["valid_from"]) <= r.fin)
              and (not t["valid_upto"] or str(t["valid_upto"]) >= r.fin)]
    analyse.rapprochement(r, dict(clients=clients, commandes=so, cibles=noms, factures=factures,
                                  paiements=paiements, references=refs, lignes_facture=lignes,
                                  articles=groupe(items, "parent"), taxes=groupe(taxes, "parent"),
                                  prix=groupe(tarifs, "item_code"), livrees=livrees,
                                  bons=bons, bl=bl, clients_incertains=incertains,
                                  autres=autres, liens_externes=liens_externes), COMPTES_BANCAIRES, ventiler)


def rapport(mois, rubrique=None, page=1, taille=25):
    infos = identite()
    if infos["acces"] != "LECTURE_SOUS_PERMISSIONS":
        try:
            analyse.bornes(mois, getdate(infos["date_site"]))
        except (KeyError, ValueError):
            mois = None
        return dict(infos, mois=mois, decision="BLOQUE", anomalies={infos["acces"]: 1}, lecture_metier=False)
    if (rubrique is not None and rubrique not in analyse.RUBRIQUES
            or type(page) is not int or not 1 <= page <= 100000
            or type(taille) is not int or not 1 <= taille <= 50):
        return dict(infos, decision="BLOQUE", anomalies={"PAGINATION_OU_RUBRIQUE_INVALIDE": 1})
    try:
        r = analyse.Rapport(mois, getdate(infos["date_site"]))
    except ValueError:
        return dict(infos, decision="BLOQUE", anomalies={"MOIS_INVALIDE_OU_NON_CLOS": 1})
    from customization_app import cloture_archives
    societe = infos["societe"]
    for nom, fn, rubriques in (
        ("serie", lambda: analyse.numerotation(r, _serie(r, societe)), {"numerotation"}),
        ("ventes", lambda: _flux(r, societe), {"ventes", "mensuels", "paiements", "factures"}),
        ("archives", lambda: cloture_archives.comparer(r, societe),
         {"charges", "justificatifs", "envois", "changements"}),
    ):
        if rubrique not in (None, "anomalies") and rubrique not in rubriques:
            continue
        try:
            fn()
        except frappe.PermissionError:
            r.alerte("lecture_refusee", source=nom)
        except Exception:
            # Ni messages Frappe, ni chemins ou contenu des pièces dans le rapport.
            r.alerte("source_indisponible_ou_incomplete", source=nom)
    return dict(infos, portee=rubrique or "synthese", **r.resultat(rubrique, page, taille))
