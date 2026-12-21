"""Caisse de Jamel Aloui du 18/12/2026 (CLO-2570) : remise saisie sur le mauvais jour, defaite.

Le 19/12/2026 a 14:25, a la collecte, « reçu 41,000 » a ete saisi sur le comptage du 18/12, ou Jamel
declarait 0 compte et 0 remis : « Écart de remise » de 41, en attente de sa reponse. Ces 41 DT sont
ceux de la caisse du 19/12 (CLO-2638, comptee le 21/12 : 41 comptes, 41 remis). Tant que le 18/12
attend, les comptages suivants de la meme caisse (19/12, 21/12) ne se collectent pas : ils se
collectent dans l'ordre.

Le patch remet CLO-2570 « À collecter », comme avant la saisie (demande utilisateur du 21/12/2026) :
il se collecte alors a 0, puis le 19/12 a 41. Il ne valide rien a la place des personnes.

Ne fait rien si l'etat n'est plus exactement celui-la (Jamel a repondu, comptage deja collecte…).
"""
from __future__ import annotations

import frappe
from frappe.utils import cint, flt, now_datetime

COMPTAGE = "CLO-2570"
RECU_PAR_ERREUR = 41.0
MOTIF = ("↩️ saisie du 19/12 défaite à la demande de Wassim (21/12/2026) : les 41,000 DT reçus sont ceux de la "
         "caisse du 19/12 (CLO-2638), ce comptage se collecte à 0")


def a_defaire(cl) -> bool:
    """Le comptage est exactement dans l'etat laisse par la saisie du 19/12. Pur."""
    return (cint(cl.get("docstatus")) == 0 and cl.get("statut") == "Écart de remise"
            and abs(flt(cl.get("especes_remises"))) < 0.0005
            and abs(flt(cl.get("especes_recues")) - RECU_PAR_ERREUR) < 0.0005
            and cint(cl.get("tours_ecart")) == 1 and not cl.get("passation"))


def execute():
    if not frappe.db.exists("Cloture Caisse", COMPTAGE):
        return
    cl = frappe.get_doc("Cloture Caisse", COMPTAGE)
    if not a_defaire(cl):
        print(f"caisse Jamel 18/12 : {COMPTAGE} n'est plus en écart de 41 ({cl.statut}), rien fait")
        return
    valeurs = {
        "statut": "À collecter", "especes_recues": 0, "ecart_remise": 0, "tours_ecart": 0, "collecte_par": None,
        "nb_cheques_recus": 0, "nb_traites_recus": 0,
        "echanges": ((cl.echanges or "") + "\n[%s] %s" % (str(now_datetime())[:16], MOTIF)).strip(),
    }
    for champ in ("montant_cheques_recus", "montant_traites_recus"):
        if cl.meta.has_field(champ):
            valeurs[champ] = 0
    for champ in ("detail_cheques_recus", "detail_traites_recus"):
        if cl.meta.has_field(champ):
            valeurs[champ] = None
    # Ecriture directe : aucun controle de la fiche ne doit rejouer (fond de depart, pointage), on
    # ne fait que retirer ce que la saisie du 19/12 avait pose.
    frappe.db.set_value("Cloture Caisse", COMPTAGE, valeurs, update_modified=False)
    print(f"caisse Jamel 18/12 : {COMPTAGE} remis « À collecter » (0 remis)")
