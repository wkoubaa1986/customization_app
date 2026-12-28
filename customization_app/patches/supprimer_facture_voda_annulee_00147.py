"""VODA, facture n° 01/2027 : supprimer la pièce annulée ACC-PINV-2026-00147 (demande du 28/12/2026).

Le 28/12/2026 la facture a été validée (13:10), annulée (13:13), puis refaite à l'identique et validée sous le
numéro ACC-PINV-2026-00147-1 (16:41) ; seule l'échéance diffère. La pièce annulée ne porte plus rien : son entrée
en stock et ses écritures sont annulées. Elle est supprimée pour ne laisser qu'une facture dans la liste, comme
ERPNext le ferait depuis l'écran, avec une copie dans « Documents supprimés ».

ERPNext refuse cette suppression tant que la facture refaite cite l'annulée dans « Modifié depuis » : ce renvoi
est donc effacé d'abord. La facture refaite ne change pas : numéro, stock, écritures, reste à payer, justificatif.

Rejouable : `bench --site <site> execute customization_app.patches.supprimer_facture_voda_annulee_00147.corriger`.
Un état inattendu n'arrête pas la migration : rien n'est écrit, le motif part dans le journal des erreurs.
"""
import os

import frappe
from frappe.model.delete_doc import get_dynamic_linked_docs, get_linked_docs
from frappe.utils import flt

ANNULEE = "ACC-PINV-2026-00147"
REFAITE = "ACC-PINV-2026-00147-1"
NUMERO = "01/2027"
TITRE = "Facture VODA annulée 00147"
# Traces qu'ERPNext efface lui-même avec la pièce (écritures annulées) ou qui ne sont qu'un journal de recalcul.
TRACES_ADMISES = {"GL Entry", "Stock Ledger Entry", "Payment Ledger Entry", "Repost Item Valuation"}
CHAMPS = ["docstatus", "supplier", "bill_no", "grand_total", "outstanding_amount", "amended_from", "naming_series"]


class EtatInattendu(Exception):
    pass


def _compte(doctype, piece, **filtres):
    return frappe.db.count(doctype, {"voucher_type": "Purchase Invoice", "voucher_no": piece, **filtres})


def _photo():
    """Ce qui ne doit pas bouger sur la facture refaite."""
    articles = frappe.get_all("Purchase Invoice Item", filters={"parent": REFAITE}, pluck="item_code")
    return {
        "piece": frappe.db.get_value("Purchase Invoice", REFAITE, ["docstatus", "grand_total", "outstanding_amount", "modified"]),
        "stock": _compte("Stock Ledger Entry", REFAITE, is_cancelled=0),
        "ecritures": _compte("GL Entry", REFAITE, is_cancelled=0),
        "quantites": sorted(frappe.get_all("Bin", filters={"item_code": ["in", articles]},
                                           fields=["item_code", "warehouse", "actual_qty"], as_list=True)),
    }


def etat():
    """→ "absent" (site sans ces pièces), "fait", ou "a_supprimer". Lève EtatInattendu pour tout autre cas."""
    r = frappe.db.get_value("Purchase Invoice", REFAITE, CHAMPS, as_dict=True)
    a = frappe.db.get_value("Purchase Invoice", ANNULEE, CHAMPS, as_dict=True)
    if not a:
        return "fait" if r and not r.amended_from else "absent"
    if not r:
        raise EtatInattendu(f"{ANNULEE} existe sans sa reprise {REFAITE}")
    if a.docstatus != 2 or r.docstatus != 1 or r.amended_from != ANNULEE:
        raise EtatInattendu(f"{ANNULEE} n'est plus annulée, ou {REFAITE} n'est plus sa reprise validée")
    if (a.supplier, a.bill_no, flt(a.grand_total, 3)) != (r.supplier, r.bill_no, flt(r.grand_total, 3)) or a.bill_no != NUMERO:
        raise EtatInattendu(f"{ANNULEE} et {REFAITE} ne sont plus la même facture n° {NUMERO}")
    vivantes = (_compte("Stock Ledger Entry", ANNULEE, is_cancelled=0) + _compte("GL Entry", ANNULEE, is_cancelled=0)
                + _compte("Payment Ledger Entry", ANNULEE, delinked=0))
    if vivantes:
        raise EtatInattendu(f"{ANNULEE} porte encore {vivantes} écriture(s) non annulée(s)")
    if not _compte("Stock Ledger Entry", REFAITE, is_cancelled=0) or not _compte("GL Entry", REFAITE, is_cancelled=0):
        raise EtatInattendu(f"{REFAITE} n'a pas son entrée en stock ou ses écritures")
    return "a_supprimer"


def _justificatifs_gardes():
    """Chaque fichier joint à l'annulée doit rester joint ailleurs : sinon Frappe l'efface du disque avec elle."""
    chemins = []
    for f in frappe.get_all("File", filters={"attached_to_doctype": "Purchase Invoice", "attached_to_name": ANNULEE},
                            fields=["name", "file_url", "content_hash"]):
        autre = f.content_hash and frappe.get_all("File", filters={"content_hash": f.content_hash, "name": ["!=", f.name],
                                                                   "attached_to_name": ["!=", ANNULEE]}, pluck="name", limit=1)
        if not autre:
            raise EtatInattendu(f"le fichier {f.file_url} n'est joint qu'à {ANNULEE}")
        chemins.append(frappe.get_doc("File", autre[0]).get_full_path())
    return chemins


def corriger():
    quoi = etat()
    if quoi != "a_supprimer":
        print(f"{TITRE} : {'déjà supprimée' if quoi == 'fait' else 'pièces absentes de ce site'}, rien à faire.")
        return quoi
    lire_compteurs = lambda: frappe.db.sql("select name, current from `tabSeries` where name like 'ACC-PINV-%%' order by name")
    compteurs, avant, fichiers = lire_compteurs(), _photo(), _justificatifs_gardes()

    frappe.db.set_value("Purchase Invoice", REFAITE, "amended_from", None, update_modified=False)
    doc = frappe.get_doc("Purchase Invoice", ANNULEE)
    liens = get_linked_docs(doc)
    if liens:
        raise EtatInattendu(f"{ANNULEE} est encore citée par {liens[0]['reference_doctype']} {liens[0]['reference_docname']}")
    autres = [l for l in get_dynamic_linked_docs(doc) if l["reference_doctype"] not in TRACES_ADMISES]
    if autres:
        raise EtatInattendu(f"{ANNULEE} est encore citée par {autres[0]['reference_doctype']} {autres[0]['reference_docname']}")
    # `force` ne saute que le contrôle des liens, fait ci-dessus ; `on_trash` d'ERPNext efface les écritures annulées.
    frappe.delete_doc("Purchase Invoice", ANNULEE, force=True, ignore_permissions=True)
    if lire_compteurs() != compteurs:   # Frappe recule le compteur si la pièce supprimée était la dernière de la série
        for nom, valeur in compteurs:
            frappe.db.sql("update `tabSeries` set current = %s where name = %s", (valeur, nom))

    restes = sum(frappe.db.count(dt, {"voucher_no": ANNULEE}) for dt in ("GL Entry", "Stock Ledger Entry", "Payment Ledger Entry"))
    if frappe.db.exists("Purchase Invoice", ANNULEE) or restes:
        raise EtatInattendu(f"{ANNULEE} ou {restes} de ses écritures existent encore")
    if _photo() != avant:
        raise EtatInattendu(f"{REFAITE} a bougé : {avant} → {_photo()}")
    manquants = [c for c in fichiers if not os.path.exists(c)]
    if manquants:
        raise EtatInattendu(f"justificatif disparu du disque : {manquants}")
    if etat() != "fait":
        raise EtatInattendu("contrôle final en échec")
    frappe.get_doc("Purchase Invoice", REFAITE).add_comment(
        "Info", f"Correctif du 28/12/2026 : cette facture reprend à l'identique {ANNULEE}, validée puis annulée le "
                f"même jour. La pièce annulée a été supprimée à la demande de la direction (copie dans « Documents supprimés »).")
    print(f"{TITRE} : supprimée.")
    return "supprimee"


def execute():
    frappe.db.savepoint("facture_voda_00147")
    try:
        corriger()
    except Exception:
        frappe.db.rollback(save_point="facture_voda_00147")
        frappe.log_error(title=f"{TITRE} : NON supprimée", message=frappe.get_traceback())
        print(f"{TITRE} : NON supprimée (voir le journal des erreurs), rien n'a été écrit.")
