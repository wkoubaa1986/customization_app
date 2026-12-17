"""
Numérotation automatique des factures — `custom_numero_facture`.

Source unique de la logique de numérotation, partagée avec « Facturation Auto ».

Quand une Sales Invoice est créée manuellement sans numéro, on lui attribue un numéro
qui « saute en avant » depuis le dernier numéro utilisé, afin de RÉSERVER un bloc de
trous que la Facturation Auto mensuelle remplira ensuite avec les factures des paiements
Zitouna (commandes livrées, encaissées sur le compte Zitouna).

Le modèle est AUTO-CORRECTEUR :
    reserve = paiements_Zitouna_en_attente + factures_PASSAGER − trous_libres_existants
  - paiements_Zitouna_en_attente : 1 facture par paiement Zitouna éligible non facturé (> 1 DT).
  - factures_PASSAGER : ventes LIVRÉES non facturées du mois → on facture 50 %, réparti en
    factures d'au plus 1000 DT → ceil(0.5 * ventes_livrées_non_facturées / 1000).
Au fil du temps, la Facturation Auto remplit les trous et de nouveaux paiements arrivent,
donc (en_attente − trous_libres) reste petit → les sauts restent raisonnables. La 1re facture
manuelle réserve le bloc ; les suivantes n'incrémentent que de 1 tant que le bloc tient.

SÉRIE PAR ANNÉE CIVILE (décision du propriétaire, 17/12/2026 : « tous les débuts de l'an on repart à 1 ») :
la série repart à 1 chaque 1er janvier, comme en 2023, 2024 et 2025. L'année qui compte est celle de la DATE DE LA
FACTURE, pas celle du jour de saisie : une facture du 31/12/2026 saisie le 05/01/2027 prend la suite de 2026.
Le nom imprimé porte le mois et l'année (FAC-01-2027-00001), il ne se confond pas avec le 1 d'une autre année.
(2026 n'était pas reparti à 1 : l'ancien script avait l'année 2025 écrite en dur, puis ce module, en juillet,
avait fait de la continuité la règle par une fenêtre glissante de 12 mois.)

Points clés (corrigés par rapport à l'ancien Server Script « Generation N Facture ») :
  - Aucune année codée en dur : la série de l'année de la facture, du 1er janvier au 31 décembre.
  - Brouillons (docstatus=0) pris en compte : numéros RÉSERVÉS (anti-collision) ET
    valeurs COMPTÉES dans l'estimation.
  - Estimation PASSAGER lisible (50 % / plafond 1000 DT) au lieu du magique 900.
  - Anti-collision : le numéro attribué est garanti libre.
  - Éligibilité des paiements alignée sur « Facturation Auto ».
"""

import math

import datetime

import frappe
from frappe.utils import getdate, nowdate, get_first_day, flt

# --- Constantes métier (nommées et commentées) -------------------------------
ZITOUNA_ACCOUNT = "STE430127B - Zitouna - A&S"
# LES COMPTES BANCAIRES (16/11/2026) : la société a deux banques. Un paiement encaissé à la BIAT — chèque,
# traite ou virement — est de l'argent entré en banque comme un paiement Zitouna : il se facture de même
# (décision utilisateur : « il faut ajouter la BIAT bien sûr, pour les chèques, virements et traites »).
# Sans cela il sortait du compte des paiements en attente et sa commande repassait en PASSAGER.
# CARTES (17/11/2026) : un paiement reçu par carte attend dans « Cartes à encaisser - A&S » que la banque verse
# la remise du terminal (bank_retenue_sync, `bank/monetique.py`). Avant, il était posé directement sur Zitouna et
# se facturait donc tout de suite : il continue — la banque a autorisé la carte, l'argent est acquis.
# ⚠️ Même liste dans le Server Script « Facturation Auto » (requête `payments_of_the_month`).
COMPTES_BANCAIRES = (ZITOUNA_ACCOUNT, "BIAT - A&S", "Cartes à encaisser - A&S")
# Client exclu de la facturation mensuelle sauf exception explicite (aligné Facturation Auto).
SPECIAL_INCLUDED_CUSTOMER = "Ayman Belguith"

# Montant minimal d'un paiement pour générer une facture (aligné Facturation Auto : > 1 DT).
MIN_PAYMENT_AMOUNT = 1.0

# --- Factures PASSAGER (règle métier) ----------------------------------------
# Les ventes LIVRÉES mais NON FACTURÉES du mois sont facturées à 50 % via des
# factures PASSAGER, chacune plafonnée à 1000 DT. On RÉSERVE donc autant de numéros
# que de factures PASSAGER à créer : ceil(0.5 * ventes_livrées_non_facturées / 1000).
PASSAGER_FACTOR = 0.5            # part facturée en PASSAGER (aligné Facturation Auto)
MAX_PASSAGER_INVOICE = 1000.0    # montant maximal d'une facture PASSAGER (DT)


def bornes_de_l_annee(jour):
    """(1er janvier, 31 décembre) de l'année de `jour` : les bornes d'une série de numéros."""
    annee = getdate(jour).year
    return datetime.date(annee, 1, 1), datetime.date(annee, 12, 31)


def used_invoice_numbers(since, include_draft=True, until=None):
    """Ensemble des numéros de facture déjà PRIS par les factures datées de `since` à `until`.

    include_draft=True → inclut les brouillons (docstatus=0) : leurs numéros sont
    réservés (anti-collision).
    """
    docstatus_clause = "docstatus IN (0, 1)" if include_draft else "docstatus = 1"
    until_clause = "AND posting_date <= %s" if until else ""
    rows = frappe.db.sql(
        f"""
        SELECT DISTINCT CAST(custom_numero_facture AS UNSIGNED) AS n
        FROM `tabSales Invoice`
        WHERE {docstatus_clause}
          AND custom_numero_facture REGEXP '^[0-9]+$'
          AND posting_date >= %s
          {until_clause}
        """,
        (since, until) if until else (since,),
        as_dict=True,
    )
    return set(int(r["n"]) for r in rows if r.get("n") is not None)


def free_slots_below_max(used):
    """Trous libres (numéros non pris) entre le min et le max de `used`."""
    if not used:
        return set()
    return set(range(min(used) + 1, max(used) + 1)) - used


def eligible_pending_payments(since, until=None):
    """Paiements BANCAIRES (Zitouna ou BIAT) éligibles NON encore facturés (aligné « Facturation Auto »).

    Commandes livrées (Fully Delivered ou BL réconcilié), non-Compte-Pro mensuel,
    encaissées sur le compte Zitouna, sans facture liée. Bornés à l'année de la série
    (`since` → `until`) : la Facturation Auto facture un paiement dans le mois où il est
    entré, donc dans la série de son année.
    """
    until_clause = "AND PE.posting_date <= %(until)s" if until else ""
    return frappe.db.sql(
        f"""
        SELECT DISTINCT
            PE.name AS Payment_Entry_Id,
            PE.paid_amount AS Paid_Amount,
            SO.customer AS Customer
        FROM `tabPayment Entry` AS PE
            INNER JOIN `tabPayment Entry Reference` AS PER ON PER.parent = PE.name
            INNER JOIN `tabSales Order` AS SO ON SO.name = PER.reference_name
            INNER JOIN `tabCustomer` AS CUS ON SO.customer = CUS.name
        WHERE
            PE.paid_to IN %(banques)s
            AND PE.docstatus = 1
            AND PE.posting_date >= %(since)s
            {until_clause}
            AND PER.reference_doctype = 'Sales Order'
            AND PE.name NOT IN (
                SELECT DISTINCT PER2.parent
                FROM `tabPayment Entry Reference` AS PER2
                WHERE PER2.reference_doctype = 'Sales Invoice'
            )
            AND (
                CUS.custom_generation_facture_mensuelle != 'Oui'
                OR CUS.name = %(special)s
            )
            AND SO.docstatus = 1
            AND SO.status != 'Closed'
            AND (
                SO.delivery_status = 'Fully Delivered'
                OR EXISTS (
                    SELECT 1
                    FROM `tabDelivery Note Item` dni
                        INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
                    WHERE dni.against_sales_order = SO.name
                        AND dn.docstatus = 1
                        AND dn.status != 'Closed'
                        AND dn.custom_reconciliation_stock IS NOT NULL
                )
            )
        """,
        {"banques": COMPTES_BANCAIRES, "since": since, "until": until, "special": SPECIAL_INCLUDED_CUSTOMER},
        as_dict=True,
    )


def unbilled_delivered_sales(today):
    """SUM(grand_total) des commandes LIVRÉES et NON FACTURÉES ce mois-ci.

    Base de la facturation PASSAGER (aligné « Facturation Auto » : commandes
    Fully Delivered du mois, sans aucune Sales Invoice liée).

    EXCLUT les commandes ayant déjà un paiement Zitouna en attente : celles-ci
    seront facturées via les factures liées aux paiements (pas en PASSAGER), donc
    on ne doit pas les compter deux fois.
    """
    first_day = get_first_day(getdate(today))
    last_day = frappe.utils.get_last_day(getdate(today))
    rows = frappe.db.sql(
        """
        SELECT SUM(so.grand_total) AS total
        FROM `tabSales Order` so
        WHERE so.docstatus = 1
          AND so.status != 'Closed'
          AND so.delivery_status = 'Fully Delivered'
          AND so.delivery_date BETWEEN %(first_day)s AND %(last_day)s
          AND NOT EXISTS (
              SELECT 1 FROM `tabSales Invoice Item` sii
              WHERE sii.sales_order = so.name AND sii.docstatus = 1
          )
          AND NOT EXISTS (
              SELECT 1
              FROM `tabPayment Entry Reference` per
                  INNER JOIN `tabPayment Entry` pe ON pe.name = per.parent
              WHERE per.reference_doctype = 'Sales Order'
                AND per.reference_name = so.name
                AND pe.paid_to IN %(banques)s
                AND pe.docstatus = 1
                AND pe.name NOT IN (
                    SELECT DISTINCT per2.parent
                    FROM `tabPayment Entry Reference` per2
                    WHERE per2.reference_doctype = 'Sales Invoice'
                )
          )
        """,
        {"first_day": first_day, "last_day": last_day, "banques": COMPTES_BANCAIRES},
        as_dict=True,
    )
    return flt(rows[0]["total"]) if rows and rows[0].get("total") else 0.0


def passager_invoice_count(delivered_not_invoiced_total):
    """Nombre de factures PASSAGER à réserver pour la valeur livrée non facturée.

    On facture 50 % de cette valeur, réparti en factures d'au plus 1000 DT.
    """
    target = PASSAGER_FACTOR * flt(delivered_not_invoiced_total)
    if target <= 0:
        return 0, 0.0
    return int(math.ceil(target / MAX_PASSAGER_INVOICE)), round(target, 3)


def compute_breakdown(today=None, include_draft=True, posting_date=None):
    """Calcule le prochain numéro ET le détail (pour dry-run / logs / validation).

    `posting_date` : date de la facture à numéroter (par défaut `today`). Son ANNÉE choisit la
    série : seuls les numéros des factures datées de cette année comptent, et la première
    facture de l'année prend le 1. Une facture datée d'une autre année que le jour de saisie
    (facture du 31/12 saisie en janvier) est estimée sur son propre mois.

    Retourne un dict avec toutes les valeurs intermédiaires et `next_numero`.
    """
    today = getdate(today or nowdate())
    posting = getdate(posting_date) if posting_date else today
    reference = today if posting.year == today.year else posting
    since, until = bornes_de_l_annee(posting)

    used = used_invoice_numbers(since, include_draft=include_draft, until=until)

    # Aucune facture datée de cette année : la série de l'année commence à 1.
    if not used:
        return {
            "today": str(today),
            "anchor": str(since),
            "year": posting.year,
            "max_used": 0,
            "free_slots": 0,
            "pending_payments_gt1": 0,
            "delivered_not_invoiced": 0.0,
            "passager_target": 0.0,
            "passager_invoices": 0,
            "reserve": 1,
            "next_numero": 1,
            "no_history": True,
        }

    max_used = max(used)
    free = free_slots_below_max(used)

    # (1) Factures liées aux paiements Zitouna déjà reçus, non encore facturés.
    pending = eligible_pending_payments(since, until)
    pending_count = sum(1 for p in pending if flt(p.get("Paid_Amount")) > MIN_PAYMENT_AMOUNT)

    # (2) Factures PASSAGER : 50 % des ventes livrées non facturées du mois,
    #     plafonnées à 1000 DT/facture.
    sales = unbilled_delivered_sales(reference)
    passager_count, passager_target = passager_invoice_count(sales)

    # Réserve auto-correctrice : total à couvrir moins les trous déjà libres.
    reserve = max(pending_count + passager_count - len(free), 1)

    candidate = max_used + reserve
    # Anti-collision : garantir un numéro libre (brouillons inclus dans `used`).
    while candidate in used:
        candidate += 1

    return {
        "today": str(today),
        "anchor": str(since),
        "year": posting.year,
        "max_used": max_used,
        "free_slots": len(free),
        "pending_payments_gt1": pending_count,
        "delivered_not_invoiced": round(sales, 3),
        "passager_target": passager_target,
        "passager_invoices": passager_count,
        "reserve": reserve,
        "next_numero": candidate,
        "no_history": False,
    }


def compute_next_numero(doc=None, today=None, include_draft=True):
    """Numéro à attribuer à une facture, dans la série de l'année de SA date. Voir compute_breakdown."""
    posting_date = getattr(doc, "posting_date", None) if doc is not None else None
    return compute_breakdown(today=today, include_draft=include_draft,
                             posting_date=posting_date)["next_numero"]


def set_numero_facture(doc, method=None):
    """Hook `before_insert` sur Sales Invoice : attribue `custom_numero_facture`.

    N'agit que si le champ est vide (respecte un numéro déjà saisi/importé) et que la
    facture n'est pas une facture d'ouverture.
    """
    if getattr(doc, "custom_numero_facture", None):
        return
    if getattr(doc, "is_opening", None) == "Yes":
        return
    try:
        doc.custom_numero_facture = str(compute_next_numero(doc))
    except Exception:
        # Ne jamais bloquer la création d'une facture à cause de la numérotation auto.
        frappe.log_error(frappe.get_traceback(), "set_numero_facture")


def renumeroter_si_l_annee_change(doc, method=None):
    """Hook `validate` sur Sales Invoice (AVANT `refuser_numero_en_double`) : un brouillon qui change d'année
    change de série.

    ERPNext redate à la validation une facture sans « Modifier la date et l'heure de comptabilisation » :
    un brouillon créé le 31/12/2026 (numéro de la série 2026) et validé le 02/01/2027 passe en 2027 en
    gardant son numéro de 2026 — un 2900 au milieu des 1, 2, 3 de 2027, que la saisie suivante
    prendrait pour le dernier numéro de l'année. Quand l'année de la date change et que le numéro n'a
    pas été retouché dans le même enregistrement, la facture reprend un numéro dans la série de sa
    nouvelle année.
    """
    if getattr(doc, "is_opening", None) == "Yes" or doc.is_new():
        return
    avant = doc.get_doc_before_save()
    if not avant or not avant.posting_date or not doc.posting_date:
        return
    if getdate(avant.posting_date).year == getdate(doc.posting_date).year:
        return
    if str(avant.get("custom_numero_facture") or "") != str(doc.get("custom_numero_facture") or ""):
        return  # numéro choisi à la main dans ce même enregistrement : on le respecte
    ancien = doc.custom_numero_facture
    # Le brouillon porte encore son ancien numéro en base : il ne gêne pas la nouvelle année (autre série).
    doc.custom_numero_facture = str(compute_next_numero(doc))
    frappe.msgprint(
        frappe._("Facture datée de {0} : elle change de série, le n° {1} devient le n° {2}.")
        .format(getdate(doc.posting_date).year, ancien or "—", doc.custom_numero_facture),
        alert=True,
    )


def autre_facture_avec_le_numero(numero, posting_date, name=None):
    """Le nom d'une autre facture (brouillon ou validée) portant `numero` la même année, sinon None.

    L'année de la date de pièce fait la frontière : la série repart à 1 chaque 1er janvier (ce fut le
    cas en 2023, 2024, 2025, puis de nouveau à partir de 2027) ; un numéro de 2024 n'a jamais gêné 2025.
    """
    numero = str(numero or "").strip()
    if not numero.isdigit() or not posting_date:
        return None
    rows = frappe.db.sql(
        """SELECT name FROM `tabSales Invoice`
           WHERE docstatus < 2 AND name != %s
             AND custom_numero_facture REGEXP '^[0-9]+$'
             AND CAST(custom_numero_facture AS UNSIGNED) = %s
             AND YEAR(posting_date) = YEAR(%s)
           LIMIT 1""",
        (name or "", int(numero), getdate(posting_date)),
    )
    return rows[0][0] if rows else None


def refuser_numero_en_double(doc, method=None):
    """Hook `validate` sur Sales Invoice : dernier rempart contre un numéro déjà pris.

    Les scripts (Facturation Auto, facturation mensuelle, numérotation manuelle) choisissent
    chacun leur numéro avec leur propre lecture de la base ; le 07/10/2026 l'un d'eux a redonné
    2397-2417 à des factures du 30/09 alors que des factures d'octobre les portaient. Quoi qu'ils
    décident, la facture ne passe pas si une autre facture de l'année a déjà ce numéro.
    """
    if getattr(doc, "is_opening", None) == "Yes":
        return
    autre = autre_facture_avec_le_numero(getattr(doc, "custom_numero_facture", None), doc.posting_date, doc.name)
    if autre:
        frappe.throw(
            frappe._("Le numéro de facture {0} est déjà porté par {1} (même année) : choisissez un autre numéro.")
            .format(doc.custom_numero_facture, autre),
            title=frappe._("Numéro de facture en double"),
        )
