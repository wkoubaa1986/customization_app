"""Avances de décembre 2026 saisies en « Dépenses non déclarées », reprises en avances sur salaire (demande de Wassim,
26/12/2026). La caisse ne bouge pas ; aucune fiche de paie ne change.

- 205 DT du 07/12 (ACC-JV-2026-01158) = Badis Nasri 105 + Mohamed Amine Ferchichi 100 (dit par lui) ;
- 50 DT du 03/12 et 50 DT du 11/12 : Mohamed Amine Ferchichi.
Badis : ses 105 sont DÉJÀ retirés de sa fiche de décembre, à la main par la direction → rattachés à cette fiche.
Mohamed Amine : rien n'est décidé ici, la direction choisit dans « Contrôle de la paie » (fiche ou hors fiche).
Volontairement laissés : Salma 100 DT (hors fiche, déduits de son complément en espèces) et Radouan (parti, sans fiche)."""
import frappe
from frappe.utils import flt

from customization_app import avance_salaire as A
from customization_app import paie

BADIS, AMINE, MOIS = "Badis Nasri", "MOHAMED AMINE FERCHICHI", "2026-12-01"
REPRISES = {"ACC-JV-2026-01158": [(BADIS, 105), (AMINE, 100)], "ACC-JV-2026-01148": [(AMINE, 50)], "ACC-JV-2026-01193": [(AMINE, 50)]}


def execute():
    employes = {n: frappe.db.get_value("Employee", {"employee_name": n}, "name") for n in (BADIS, AMINE)}
    if not all(employes.values()):
        return
    paie._champs()          # créés sinon APRÈS les patchs (after_migrate) : `custom_avances_decidees` est lu ici
    for ecriture, parts in REPRISES.items():
        d = A._depenses_ressemblantes(None, None, ecriture)          # vide : absente, annulée ou déjà reprise
        if not d or abs(flt(d[0].montant) - sum(m for _n, m in parts)) > 0.0005:
            continue
        A.reprendre(ecriture, [{"employe": employes[n], "montant": m} for n, m in parts])
    avance = frappe.db.get_value(A.DOCTYPE, {"employe": employes[BADIS], "ecriture": "ACC-JV-2026-01158", "statut": A.RECUE,
                                             "decision": ["in", ["", None]]}, ["name", "montant"], as_dict=True)
    fiche = A._fiche_du(employes[BADIS], MOIS)
    if avance and fiche and A.part_manuelle(*A._avance_de_la_fiche(fiche.name)) >= flt(avance.montant):
        A.decider(avance.name, A.SUR_FICHE, MOIS, remplace_manuel=1)
