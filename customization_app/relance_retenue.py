"""🧾 RETENUE À LA SOURCE ATTENDUE — la dette qui n'en est pas une (11/12/2026).

Un client assujetti paie sa commande moins 1 % : il verse cette part au fisc pour notre compte et nous doit, à la
place, un certificat de retenue. La caisse enregistre ce qu'elle a reçu et laisse le 1 % en « Dette non payée ».
Dans Relance paiements cette dette ressemblait à toutes les autres, et l'employé réclamait de l'argent à un client
qui a payé (Enda Tamwil : 111,820 DT sur une commande de 11 182 DT).

Décision du propriétaire : la dette GARDE son type. On la MARQUE seulement d'une pastille, pour que celui qui
relance demande le certificat et non l'argent. À l'arrivée du certificat sur le portail TEJ, bank_retenue_sync le
rapproche de la pièce et retire la retenue de la dette (règle « la dette d'abord ») : la ligne s'efface seule.

Ce module ne fait que LIRE. Il ne dépend pas de bank_retenue_sync : sans lui, la pastille s'affiche quand même,
seule l'indication « certificat reçu » manque.
"""
from __future__ import annotations

import frappe
from frappe.utils import flt

MODE_DETTE = "Dette non payée"
MODE_RETENUE = "Retenue a la source vente"
TAUX = 1.0            # % du TTC : le taux des retenues de vente
MARGE = 0.05          # point de % : 0,95 % à 1,05 % du TTC (timbre, arrondi, base du client légèrement autre)
SEUIL_TTC = 1000.0    # sous 1 000 DT TTC, pas de retenue à la source
PIECES = ("Sales Invoice", "Sales Order")
CERTIFICAT = "Retenue Certificate"


def ressemble_a_une_retenue(ttc, dette, deja_retenue=False, taux=TAUX, marge=MARGE, seuil=SEUIL_TTC) -> bool:
    """La dette restée sur la pièce vaut-elle la retenue que le client a dû garder ? PURE.

    `deja_retenue` : la pièce porte déjà son écriture de retenue — ce qui reste dû est alors une vraie dette."""
    ttc, dette = flt(ttc, 3), flt(dette, 3)
    if deja_retenue or ttc < seuil or dette <= 0:
        return False
    return (taux - marge) / 100.0 * ttc - 0.0005 <= dette <= (taux + marge) / 100.0 * ttc + 0.0005


def retenir(dettes, ttc_par_piece, pieces_avec_retenue=(), certificats=None) -> dict:
    """{client: [{piece_doctype, piece, ttc, montant, certificat_recu}]} — PURE.

    `dettes` : [{customer, doctype, name, dette}], une ligne par pièce (toutes ses dettes additionnées).
    `certificats` : {pièce: référence du certificat arrivé au portail et pas encore logé}."""
    avec, certificats, out = set(pieces_avec_retenue or ()), certificats or {}, {}
    for d in dettes or []:
        ttc = (ttc_par_piece or {}).get(d["name"])
        if ttc is None or not ressemble_a_une_retenue(ttc, d.get("dette"), d["name"] in avec):
            continue
        out.setdefault(d["customer"], []).append({
            "piece_doctype": d["doctype"], "piece": d["name"], "ttc": flt(ttc, 3), "montant": flt(d["dette"], 3),
            "certificat_recu": certificats.get(d["name"]) or None})
    return out


def _dettes(clients=None) -> list:
    conditions, valeurs = "", {"mode": MODE_DETTE, "pieces": PIECES}
    if clients:
        conditions, valeurs["clients"] = "and pe.party in %(clients)s", tuple(clients)
    return frappe.db.sql("""
        select pe.party as customer, per.reference_doctype as doctype, per.reference_name as name,
               sum(per.allocated_amount) as dette
        from `tabPayment Entry` pe
        join `tabPayment Entry Reference` per on per.parent = pe.name
        where pe.docstatus = 1 and pe.party_type = 'Customer' and pe.mode_of_payment = %(mode)s
          and per.reference_doctype in %(pieces)s and per.allocated_amount > 0.001 {conditions}
        group by pe.party, per.reference_doctype, per.reference_name""".format(conditions=conditions),
                         valeurs, as_dict=True)


def _ttc(dettes) -> dict:
    out = {}
    for doctype in PIECES:
        noms = [d["name"] for d in dettes if d["doctype"] == doctype]
        if noms:
            out.update({r.name: flt(r.grand_total, 3) for r in frappe.get_all(
                doctype, filters={"name": ["in", noms], "docstatus": 1}, fields=["name", "grand_total"],
                limit_page_length=0)})
    return out


def _pieces_avec_retenue(noms) -> set:
    if not noms:
        return set()
    return set(frappe.db.sql_list("""
        select distinct per.reference_name from `tabPayment Entry Reference` per
        join `tabPayment Entry` pe on pe.name = per.parent
        where pe.docstatus = 1 and pe.mode_of_payment = %s and per.reference_name in %s""", (MODE_RETENUE, tuple(noms))))


def _certificats_recus(noms) -> dict:
    """Les certificats déjà arrivés au portail pour ces pièces et pas encore logés. Sans bank_retenue_sync : rien."""
    if not noms or not frappe.db.exists("DocType", CERTIFICAT):
        return {}
    out = {}
    for champ in ("sales_invoice", "sales_order"):
        if not frappe.get_meta(CERTIFICAT).has_field(champ):
            continue
        for r in frappe.get_all(CERTIFICAT, filters={champ: ["in", list(noms)], "payment_entry": ["is", "not set"]},
                                fields=["reference", champ], limit_page_length=0):
            out.setdefault(r[champ], r.reference)
    return out


def detecter(clients=None) -> dict:
    """{client: [pièces dont la dette vaut une retenue à la source]} — lecture seule."""
    dettes = _dettes(clients)
    ttc = _ttc(dettes)
    # On ne lit les retenues et les certificats que pour les pièces qui passent déjà le test du 1 %.
    noms = [d["name"] for d in dettes if d["name"] in ttc and ressemble_a_une_retenue(ttc[d["name"]], d["dette"])]
    return retenir(dettes, ttc, _pieces_avec_retenue(noms), _certificats_recus(noms))


@frappe.whitelist()
def par_client(clients=None):
    """Pour la page Relance paiements : {client: [pièces]} des dettes qui sont une retenue à la source attendue."""
    if frappe.session.user == "Guest" or not frappe.has_permission("Sales Order", "read"):
        frappe.throw("Accès aux commandes requis.", frappe.PermissionError)
    if isinstance(clients, str):
        clients = frappe.parse_json(clients)
    return detecter(clients or None)
