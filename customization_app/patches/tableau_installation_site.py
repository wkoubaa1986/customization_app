"""Tableau « Prix d'installation » de la page Zones et tarifs (sa demande du 03/12/2026) : ordre osmoseur domestique,
commercial, industriel, adoucisseur, bi-osmose, porte-filtre ; filtre UV (30 DT = UV 6 W d'osmoseur seulement) et
bouteille FRP retirés du tableau ; ligne « Installation générale » expliquée ; délai annoncé de 3 jours ouvrés minimum.
Rien ne change dans le calcul des commandes. Un texte déjà saisi n'est jamais écrasé."""
import frappe

# UV_G (filtre UV toute la maison, 03/12/2026 soir) : en prod, la ligne existe déjà quand ce patch passe (réglage
# initial) — même place et même retrait du tableau que sur le dev (essai de migration sur copie de prod du 03/12/2026).
ORDRE = ("OD", "OC", "OI", "AD", "AD_IND", "BIO", "FONT", "PF", "UV", "UV_G", "VANNE", "FRP")
HORS_TABLEAU = {"UV", "UV_G", "VANNE", "FRP"}
TEXTE_GENERALE = ("Installation complète de traitement d’eau : plusieurs appareils posés ensemble, par exemple osmoseur, "
				  "adoucisseur, pompe doseuse et citerne. Un seul prix pour l’ensemble.")


def _vide(champ):
	return not frappe.db.sql("""select 1 from `tabSingles` where doctype = 'Regles Installation' and field = %s
		and ifnull(value, '') != ''""", champ)


def execute():
	if not frappe.db.exists("DocType", "Regles Installation"):
		return
	frappe.reload_doc("customize_erpnext", "doctype", "regle_installation_machine")
	frappe.reload_doc("customize_erpnext", "doctype", "regles_installation")
	lignes = frappe.get_all("Regle Installation Machine", filters={"parent": "Regles Installation"},
							fields=["name", "code", "idx"], order_by="idx")
	rang = {c: i for i, c in enumerate(ORDRE)}
	lignes.sort(key=lambda l: (rang.get((l.code or "").strip().upper(), len(ORDRE)), l.idx))
	for i, l in enumerate(lignes, 1):
		frappe.db.set_value("Regle Installation Machine", l.name,
							{"idx": i, "site_tableau": 0 if (l.code or "").strip().upper() in HORS_TABLEAU else 1},
							update_modified=False)
	if _vide("delai_site_jours"):
		frappe.db.set_single_value("Regles Installation", "delai_site_jours", 3)
	if _vide("texte_generale_site"):
		frappe.db.set_single_value("Regles Installation", "texte_generale_site", TEXTE_GENERALE)
	frappe.clear_document_cache("Regles Installation", "Regles Installation")
	frappe.db.commit()
