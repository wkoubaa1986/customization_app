"""Actualiser les classes de paiement des clients concernés par un rejet bancaire."""
import frappe

from customization_app import badges_client as badges
from customization_app.fiabilite_paiement import CHEQUES


def _rattacher_perte_2024():
    """Compléter le lien d’origine uniquement si le journal, ses lignes et les deux chèques concordent."""
    from customization_app.caisse_impayes import IMPAYES, PERTE

    nom = "ACC-JV-2026-00200"
    journal = frappe.db.get_value("Journal Entry", nom,
                                  ["docstatus", "posting_date", "company", "user_remark", "custom_impayes_soldes"], as_dict=True)
    if not journal or journal.docstatus != 1 or str(journal.posting_date) != "2024-12-31" or journal.custom_impayes_soldes:
        return
    pieces = {"ACC-PAY-2024-00925": 3781, "ACC-PAY-2024-02180": 618}
    lignes = frappe.db.sql("""
        SELECT account, SUM(debit-credit) FROM `tabGL Entry` WHERE is_cancelled=0
        AND voucher_type='Journal Entry' AND voucher_no=%s GROUP BY account
    """, (nom,))
    if dict(lignes) != {IMPAYES: -4399, PERTE: 4399}:
        return
    for piece, montant in pieces.items():
        p = frappe.db.get_value("Payment Entry", piece, ["docstatus", "company", "party", "posting_date",
                                "paid_to", "base_received_amount", "payment_type", "party_type"], as_dict=True)
        if (not p or p.docstatus != 1 or p.company != journal.company or p.paid_to != IMPAYES
                or p.base_received_amount != montant or p.payment_type != "Receive" or p.party_type != "Customer"):
            return
        if not any(p.party in l and p.posting_date.strftime("%d-%m-%Y") in l and f"{montant:,.3f}" in l
                   for l in (journal.user_remark or "").splitlines()):
            return
    frappe.db.set_value("Journal Entry", nom, "custom_impayes_soldes", "\n".join(pieces), update_modified=False)


def execute():
    champ = frappe.db.get_value("Custom Field", {"dt": "Customer", "fieldname": "custom_badge_paiement"}, "name")
    if not champ:
        return
    _rattacher_perte_2024()
    ancien = "Chèque impayé"
    options = (frappe.db.get_value("Custom Field", champ, "options") or "").split("\n")
    nouvelles = list(dict.fromkeys([badges.IMPAYE if o == ancien else o for o in options] + list(badges.PAIEMENTS)))
    if options != nouvelles:
        frappe.db.set_value("Custom Field", champ, "options", "\n".join(nouvelles))
        frappe.clear_cache(doctype="Customer")

    clients = set(frappe.get_all("Customer", filters={"custom_badge_paiement": ancien}, pluck="name"))
    clients.update(frappe.db.sql_list("""
        SELECT DISTINCT p.party FROM `tabPayment Entry` p
        JOIN `tabGL Entry` g ON g.voucher_type='Payment Entry' AND g.voucher_no=p.name
        WHERE p.docstatus=1 AND p.party_type='Customer' AND g.is_cancelled=0 AND g.debit>0 AND g.account IN %s
    """, (CHEQUES,)))
    if clients:
        cfg = badges.reglages()
        ecrits = badges._ecrits(list(clients))
        calcules = {}
        for client in ecrits:
            b = badges.paiement_en_direct(client, cfg)
            calcules[client] = {"custom_badge_paiement": b["badge"], "custom_badge_paiement_detail": b["detail"]}
        badges._appliquer(calcules, ecrits, journal=bool(frappe.db.exists("DocType", badges.JOURNAL)))
