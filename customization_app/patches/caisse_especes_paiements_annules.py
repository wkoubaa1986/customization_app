"""Page Caisse Espèces : ne plus compter les paiements annulés ni la TVA retenue à la source (28/12/2026).

Le Server Script API « get caisse situation api » (EN BASE) calcule, pour chaque facture de vente, les espèces
reçues : paiements entrés dans Espèces / Sabah Espèces / Perte de non paiement, corrigés de l'écart entre le total
des paiements et le TTC (la part sans paiement compte comme des espèces, un trop-alloué en est retiré). Deux défauts,
mesurés en comparant la page au Bilan annuel :

1. `total_allocated` additionnait TOUTES les lignes de paiement de la facture, y compris celles des paiements
   ANNULÉS (un chèque encaissé = paiement annulé puis recopié, une saisie refaite…). Le total dépassait le TTC et la
   page retirait la différence des espèces : 4 464,216 DT d'espèces en moins sur 8 factures de 2026 (FM WATER PLUS,
   BEN Sassi BIOAQUA : 595 reçus, 0 affiché).
2. La TVA retenue à la source par un organisme public est soldée par une ÉCRITURE (bank_retenue_sync.tej.retenue_tva),
   pas par un paiement : elle tombait dans « la part sans paiement » et passait pour des espèces (R.N.T.A, 227,608).

Le script garde des fins de ligne mixtes : on n'y remplace que des fragments, dans son style. Idempotent.
"""
import re

import frappe

SCRIPT = "get caisse situation api"
FAIT = "AS retenue_ecriture"
MOTIF = re.compile(r"(WHERE per\.reference_name = si\.name)(\r?\n)(\s*)(\), 0\) AS total_allocated,)")
ANCIEN_CALCUL = "allocated = float(r.total_allocated or 0)"
NOUVEAU_CALCUL = "allocated = float(r.total_allocated or 0) + float(r.retenue_ecriture or 0)"


def corriger(s: str):
    """Rend le script corrigé, ou None si l'un des deux fragments attendus n'y est pas (exactement une fois)."""
    if len(MOTIF.findall(s)) != 1 or s.count(ANCIEN_CALCUL) != 1:
        return None

    def remplacer(m):
        nl, marge = m.group(2), m.group(3)
        sous_requete = nl.join(marge + ligne for ligne in (
            "COALESCE((",
            "    SELECT SUM(jea.credit - jea.debit)",
            "    FROM `tabJournal Entry Account` jea",
            "    JOIN `tabJournal Entry` je ON je.name = jea.parent",
            "    WHERE jea.reference_type = 'Sales Invoice'",
            "      AND jea.reference_name = si.name",
            "      AND je.docstatus = 1",
            "      AND (je.user_remark LIKE '%%retenue _ la source%%' OR je.cheque_no LIKE '%%retenue _ la source%%')",
            "), 0) AS retenue_ecriture,",
        ))
        return (m.group(1) + nl + marge + "      AND per.docstatus = 1" + nl + marge + m.group(4) + nl + sous_requete)

    return MOTIF.sub(remplacer, s).replace(ANCIEN_CALCUL, NOUVEAU_CALCUL)


def execute():
    if not frappe.db.exists("Server Script", SCRIPT):
        return "script absent"
    s = frappe.db.get_value("Server Script", SCRIPT, "script") or ""
    if FAIT in s:
        return "déjà fait"
    nouveau = corriger(s)
    if not nouveau:
        frappe.log_error(s[:3000], "caisse_especes_paiements_annules : fragments introuvables")
        return "fragments introuvables : script laissé tel quel"
    frappe.db.set_value("Server Script", SCRIPT, "script", nouveau, update_modified=False)
    frappe.db.commit()
    frappe.cache().delete_value("server_script_map")
    return "modifié"
