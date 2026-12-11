"""Pertes de non paiement déjà passées : la décision de la direction, client par client (11/12/2026).

Le propriétaire a relu toutes les pertes de la prod (71 lignes, 7 273,785 DT) sur une page que je lui ai préparée et a
tranché : elles NE COMPTENT PAS dans le profil de paiement du client — chez un client B2B c'est lui qui les a
accordées, et les autres sont des gestes qu'il assume — SAUF pour deux clients, qui n'ont pas payé :

- « Adnane Cherif » (Faculté des sciences de Tunis) : 176,630 + 90,000 ;
- « Koubaâ Mahmoud » : 50,000.

Le patch écrit ces décisions dans le journal « Perte Dette Client » (une ligne par perte, cochée « classée après
coup »). Aucune écriture comptable. Rejouable : une perte déjà classée n'est pas touchée.

Il ne classe que les pertes passées jusqu'au 11/12/2026, le jour où il les a relues : une perte plus récente
attend sa propre décision.
"""
import frappe

COMPTENT = ("Adnane Cherif", "Koubaâ Mahmoud")
MOTIF = "Classement de la direction du 11/12/2026 sur les pertes déjà passées"
JUSQU_AU = "2026-12-11"


def execute():
    from customization_app import perte_dette

    try:
        # Les patchs passent avant la synchronisation des modèles : le journal (ou ses deux champs de classement)
        # peut ne pas exister encore.
        frappe.reload_doc("customize_erpnext", "doctype", "perte_dette_client")
        bilan = perte_dette.classer_existantes(COMPTENT, MOTIF, jusqu_au=JUSQU_AU)
        print("Pertes existantes classées : %(classees)s lignes (%(montant)s DT), dont %(comptent)s qui comptent "
              "(%(montant_comptent)s DT) : %(clients_comptent)s" % bilan)
    except Exception:
        # Le classement n'est pas vital : la mise en prod continue, l'erreur reste lisible.
        frappe.db.rollback()
        frappe.log_error(title="Patch pertes_existantes_classees", message=frappe.get_traceback()[:4000])
