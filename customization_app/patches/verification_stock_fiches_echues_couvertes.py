"""Vérification de stock : un comptage accepté clôt aussi les rendez-vous échus du même stock (30/11/2026).

Jusqu'ici, quand la fiche de la semaine précédente était restée ouverte, l'écran la présentait d'abord : le comptage
du jour la fermait, et la fiche du jour — créée d'avance par le planificateur — restait « à compter » au calendrier.
Le code couvre désormais ces fiches à l'acceptation (`stock_entrepots._couvrir_les_fiches_echues`). Ce patch, une
fois, remet d'accord ce qui existe : chaque vérification « En cours », jamais commencée, dont la date est passée ou
du jour, alors qu'un comptage du même stock a été accepté ce jour-là ou après, est couverte par ce comptage ; ses
tâches du calendrier passent au vert.

Le 30/11/2026 en prod : VERIF-2026-00023 (Stock Sadok, prévue le 30/11) couverte par VERIF-2026-00021, acceptée par
Hedi et Sadok le 30/11 à 09:48 et 09:50.
"""
import frappe
from frappe.utils import getdate, nowdate


def a_couvrir():
    """[(fiche à couvrir, fiche terminée qui la couvre, quand, par qui)]."""
    from customization_app.stock_entrepots import EN_COURS, TERMINEE, VERIF

    aujourd = getdate(nowdate())
    out = []
    for f in frappe.get_all(VERIF, filters={"statut": EN_COURS, "date": ["<=", aujourd]},
                            fields=["name", "entrepot", "date", "nb_comptes"], order_by="date asc"):
        if frappe.utils.cint(f.nb_comptes):
            continue
        t = frappe.get_all(VERIF, filters={"entrepot": f.entrepot, "statut": TERMINEE, "termine_le": [">=", f.date]},
                           fields=["name", "termine_le", "termine_par"], order_by="termine_le desc", limit=1)
        if t:
            out.append((f.name, t[0].name, t[0].termine_le, t[0].termine_par))
    return out


def execute():
    if not frappe.db.exists("DocType", "Verification Stock"):
        return
    from customization_app.stock_entrepots import _couvrir

    for fiche, par_fiche, quand, par in a_couvrir():
        _couvrir(fiche, par_fiche, quand, par or "Administrator")
