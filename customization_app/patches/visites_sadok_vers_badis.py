"""Visites de Sadok confiées à Badis à partir du 14/12/2026 (Wassim, 12/12/2026).

« Toutes les tâches entretien, installation, réparation, autres que l'atelier, à partir du 14/12, passent de Sadok à
Badis. » Même règle que celle appliquée sur le DEV le 12/12 (12 entretiens) : porteur Sadok, ouverte, Entretien /
Installation / Réparation, pas « dans le local », à partir du 14/12 — et jamais une journée déjà passée au moment du
déploiement. Sadok garde l'atelier, les constructions, ses « Autre » et ses jours de récupération.

Chaque tâche passe par son enregistrement normal (titre, couleur, nom de l'employé recalculés par les hooks). Pendant
un patch, Frappe et Raven n'envoient aucune notification. Une tâche refusée par une règle reste à Sadok et est notée
dans le journal d'erreurs, sans arrêter le déploiement.
"""
import frappe
from frappe.utils import getdate, nowdate

SADOK, BADIS = "HR-EMP-00001", "HR-EMP-00014"
DEPUIS = "2026-12-14"
TYPES = ("Entretien", "Installation", "Réparation")


def execute():
	if not (frappe.db.exists("Employee", SADOK) and frappe.db.exists("Employee", BADIS)):
		return
	depuis = max(getdate(DEPUIS), getdate(nowdate()))
	noms = frappe.get_all("Tache de travail", filters={
		"custom_choix_du_staff": SADOK, "status": "Open", "custom_type_dintervention": ["in", TYPES],
		"starts_on": [">=", "%s 00:00:00" % depuis], "dans_local": ["!=", "Oui"]}, pluck="name", order_by="starts_on asc")
	# dans_local vide : le filtre « != » de Frappe garde aussi les NULL (ifnull).
	nom_badis = frappe.db.get_value("Employee", BADIS, "employee_name")
	refus = []
	for nom in noms:
		frappe.db.savepoint("visite_sadok_badis")
		try:
			doc = frappe.get_doc("Tache de travail", nom)
			doc.custom_choix_du_staff = BADIS
			doc.set("custom_employé", nom_badis)
			doc.flags.ignore_permissions = True
			doc.save()
		except Exception:
			frappe.db.rollback(save_point="visite_sadok_badis")
			frappe.local.message_log = []
			refus.append("%s : %s" % (nom, frappe.get_traceback().strip().splitlines()[-1][:200]))
	if refus:
		frappe.log_error("\n".join(refus), "Patch visites Sadok → Badis : tâches restées à Sadok")
	print("Visites Sadok → Badis : %d passée(s), %d refusée(s)" % (len(noms) - len(refus), len(refus)))
