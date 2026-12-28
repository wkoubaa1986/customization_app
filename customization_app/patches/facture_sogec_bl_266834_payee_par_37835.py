"""SOGEC, BL n° 266834 du 09/05/2026 : la facture d'achat est déjà payée par la facture n° 37835 (décision du 28/12/2026).

Le BL (4 flotteurs silencieux à 13,024, soit 61,994 TTC, mention manuscrite « Facture fin du mois ») a été saisi en
facture d'achat ACC-PINV-2026-00034, avec entrée en stock. La facture SOGEC n° 37835 du 14/08/2026 (748,940 TTC,
chèque 4001011 Zitouna) reprend ce BL — ligne « FLOTTEUR SILENCIEUX N LAITON 4 × 13,024 = 52,096 » — mais elle a été
saisie en dépense (ACC-JV-2026-00563) : tout en « Charges Diverses » et TVA, sans lien avec la facture d'achat.
Résultat : la facture d'achat reste à payer, et ses 61,994 sont comptés deux fois (achat de stock et charge, TVA de
9,898 comprise).

Rien n'est à repayer. Une écriture de correction sort la part du BL de la charge et la rattache à la facture d'achat :
    Dr Créditeurs (SOGEC, sur ACC-PINV-2026-00034)  61,994
        Cr Charges Diverses                                  52,096
        Cr TVA 19 %                                           9,898
Elle est datée du 28/12/2026 : le dossier d'août, déjà envoyé au comptable, n'est pas modifié ; la TVA déduite deux
fois (mai et août) est reprise en décembre — à signaler au comptable.

Rejouable : `bench --site <site> execute customization_app.patches.facture_sogec_bl_266834_payee_par_37835.corriger`.
Un état inattendu n'arrête pas la migration : rien n'est écrit, le motif part dans le journal des erreurs.
"""
import frappe
from frappe.utils import flt

FACTURE = "ACC-PINV-2026-00034"
DEPENSE = "ACC-JV-2026-00563"
FOURNISSEUR = "SOGEC"
BL = "266834"
TTC, HT, TVA = 61.994, 52.096, 9.898
TTC_DEPENSE = 748.940
DATE = "2026-12-28"
COMPTE_CHARGE = "Charges Diverses - A&S"
COMPTE_TVA = "TVA 19% - A&S"
MARQUE = "Correction SOGEC 37835 / BL 266834"
TITRE = "Facture SOGEC BL 266834 payée par la facture 37835"


class EtatInattendu(Exception):
    pass


def _correction():
    return frappe.db.get_value("Journal Entry", {"cheque_no": MARQUE, "docstatus": 1}, "name")


def etat():
    """→ "absent" (site sans ces pièces), "fait", ou "a_corriger". Lève EtatInattendu pour tout autre cas."""
    if not frappe.db.exists("Purchase Invoice", FACTURE) or not frappe.db.exists("Journal Entry", DEPENSE):
        return "absent"
    f = frappe.db.get_value("Purchase Invoice", FACTURE,
                            ["docstatus", "supplier", "bill_no", "grand_total", "outstanding_amount", "credit_to"], as_dict=True)
    d = frappe.db.get_value("Journal Entry", DEPENSE, ["docstatus", "total_debit", "user_remark"], as_dict=True)
    if f.docstatus != 1 or f.supplier != FOURNISSEUR or (f.bill_no or "").strip() != BL or flt(f.grand_total, 3) != TTC:
        raise EtatInattendu(f"{FACTURE} n'est plus la facture validée du BL {BL} de {FOURNISSEUR} ({TTC} TTC)")
    if d.docstatus != 1 or flt(d.total_debit, 3) != TTC_DEPENSE or FOURNISSEUR not in (d.user_remark or ""):
        raise EtatInattendu(f"{DEPENSE} n'est plus la dépense validée de la facture {FOURNISSEUR} n° 37835 ({TTC_DEPENSE})")
    charges = {l.account: flt(l.debit, 3) for l in frappe.get_all(
        "Journal Entry Account", filters={"parent": DEPENSE}, fields=["account", "debit"])}
    if charges.get(COMPTE_CHARGE, 0) < HT or charges.get(COMPTE_TVA, 0) < TVA:
        raise EtatInattendu(f"{DEPENSE} ne porte plus la charge et la TVA dont la part du BL doit sortir")
    reste, correction = flt(f.outstanding_amount, 3), _correction()
    if correction and reste == 0:
        return "fait"
    if not correction and reste == TTC:
        return "a_corriger"
    raise EtatInattendu(f"{FACTURE} : reste à payer {reste}, écriture de correction {correction or 'absente'}")


def corriger():
    quoi = etat()
    if quoi != "a_corriger":
        print(f"{TITRE} : {'déjà fait' if quoi == 'fait' else 'pièces absentes de ce site'}, rien à faire.")
        return quoi
    f = frappe.get_doc("Purchase Invoice", FACTURE, for_update=True)
    je = frappe.get_doc({
        "doctype": "Journal Entry", "voucher_type": "Journal Entry", "company": f.company,
        "posting_date": DATE, "cheque_no": MARQUE, "cheque_date": DATE,
        "user_remark": (f"Facture {FOURNISSEUR} n° 37835 du 14/08/2026 (chèque 4001011 Zitouna, {DEPENSE}) : elle reprend le BL "
                        f"{BL} du 09/05/2026, déjà saisi en facture d'achat {FACTURE}. La part du BL sort de la charge et "
                        f"règle la facture d'achat. Aucun argent ne sort."),
        "accounts": [
            {"account": f.credit_to, "party_type": "Supplier", "party": FOURNISSEUR, "debit_in_account_currency": TTC,
             "reference_type": "Purchase Invoice", "reference_name": FACTURE},
            {"account": COMPTE_CHARGE, "credit_in_account_currency": HT},
            {"account": COMPTE_TVA, "credit_in_account_currency": TVA},
        ],
    })
    je.flags.ignore_permissions = True
    je.insert()
    je.submit()
    if etat() != "fait":
        raise EtatInattendu("contrôle final en échec")
    f.reload()
    f.add_comment("Info", f"{MARQUE} : payée par la facture {FOURNISSEUR} n° 37835 du 14/08/2026 (chèque 4001011 Zitouna, "
                          f"saisie en dépense {DEPENSE}). Écriture de correction {je.name} : la part du BL sort de la charge.")
    frappe.get_doc("Journal Entry", DEPENSE).add_comment(
        "Info", f"{MARQUE} : cette facture reprend le BL {BL}, déjà saisi en facture d'achat {FACTURE}. "
                f"{HT} de charge et {TVA} de TVA en sont sortis par {je.name} (28/12/2026). TVA déduite en mai et en août : "
                f"à signaler au comptable.")
    print(f"{TITRE} : corrigé par {je.name}.")
    return "corrige"


def execute():
    frappe.db.savepoint("facture_sogec_bl_266834")
    try:
        corriger()
    except Exception:
        frappe.db.rollback(save_point="facture_sogec_bl_266834")
        frappe.log_error(title=f"{TITRE} : NON appliqué", message=frappe.get_traceback())
        print(f"{TITRE} : NON appliqué (voir le journal des erreurs), rien n'a été écrit.")
