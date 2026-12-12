"""Classement commun des prospects, utilisable hors de la page de prospection."""
import frappe

CHAMP = "custom_etiquette_prospect"
SUPPLEMENTAIRES = ("Industriel",)


def etiquettes():
	"""Groupes de clients feuilles et étiquettes sans incidence commerciale."""
	feuilles = frappe.get_all("Customer Group", filters={"is_group": 0}, pluck="name", order_by="name asc")
	return list(dict.fromkeys([*feuilles, *SUPPLEMENTAIRES]))


def etiqueter(lead, etiquette):
	"""Service Python interne. L’appelant contrôle les droits et la transaction."""
	if not isinstance(lead, str) or not lead.strip():
		frappe.throw("Référence de prospect invalide.")
	if etiquette not in etiquettes():
		frappe.throw("Choisissez un groupe de prospect dans la liste.")
	fiche = frappe.db.get_value("Lead", lead, ["name", CHAMP], as_dict=True, for_update=True)
	if not fiche:
		frappe.throw("Prospect introuvable.")
	if fiche.get(CHAMP) != etiquette:
		frappe.db.set_value("Lead", fiche.name, CHAMP, etiquette)
	return etiquette
