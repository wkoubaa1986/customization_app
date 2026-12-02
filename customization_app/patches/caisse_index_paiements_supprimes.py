"""Index sur Deleted Document (deleted_name) — 02/12/2026.

Le contrôle « compté puis disparu » relit la fiche d'un paiement supprimé pour reconnaître sa copie faite à
l'encaissement bancaire (caisse_paiements.recopie_a_l_encaissement). Sans index, chaque lecture parcourait les
~250 000 pièces supprimées (3,4 s mesurées sur la copie de prod), à chaque ouverture de la fenêtre de comptage."""
import frappe


def execute():
    frappe.db.add_index("Deleted Document", ["deleted_name"])
