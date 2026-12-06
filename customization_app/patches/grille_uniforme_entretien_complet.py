"""Grille uniforme des bons et « entretien complet » (06/12/2026) : ce que la prod doit changer au migrate.

Ses décisions du 06/12/2026 :
- « un bon à domicile = 10 DT » : le bon de relance offert à la main passe de 15 à 10 DT ;
- « la fidélisation, on l'applique sur tous nos secteurs d'activité » : Bizerte et Nabeul rejoignent les gouvernorats
  des bons automatiques ;
- le badge « Fait lui-même » entre dans la liste des badges Entretien de la fiche client.

Les deux réglages ne sont changés que s'ils portent encore la valeur d'AVANT (15 DT ; les quatre gouvernorats du Grand
Tunis) : une valeur retouchée à la main entre-temps est laissée telle quelle. Les nouveaux réglages (fidélité à temps,
remise en service, entretien complet, « fait lui-même », clients « Hors service ») reçoivent leurs valeurs décidées par `poser_defauts`.
Les envois automatiques restent retenus par leurs dates et leurs cases : ce patch n'envoie rien.

Idempotent ; une ligne dit ce qui a été fait.
"""
import frappe

ANCIENNE_ZONE = {"ariana", "ben arous", "manouba", "tunis"}


def execute():
	from customization_app import badges_client as BC
	from customization_app import bons_reduction as B

	for doctype in ("config_bons_reduction", "bon_de_reduction", "relance_bon_entretien"):
		frappe.reload_doc("customize_erpnext", "doctype", doctype)

	faits = []
	champ = frappe.db.get_value("Custom Field", {"dt": "Customer", "fieldname": "custom_badge_entretien"}, "name")
	if champ:
		options = "\n" + "\n".join(BC.ENTRETIENS)
		if (frappe.db.get_value("Custom Field", champ, "options") or "") != options:
			frappe.db.set_value("Custom Field", champ, "options", options)
			frappe.clear_cache(doctype="Customer")
			faits.append("badge « %s » ajouté" % BC.FAIT_SEUL)

	valeurs = dict(frappe.db.sql("select field, value from tabSingles where doctype = %s", (B.CONFIG,)))
	if valeurs.get("montant_appel") not in (None, "") and abs(float(valeurs["montant_appel"]) - 15.0) < 0.0005:
		frappe.db.set_single_value(B.CONFIG, "montant_appel", B.DEFAUTS["montant_appel"], update_modified=False)
		faits.append("bon de relance 15 → 10 DT")
	zone = {g.strip().lower() for g in str(valeurs.get("zone_gouvernorats") or "").split("\n") if g.strip()}
	if zone == ANCIENNE_ZONE:
		frappe.db.set_single_value(B.CONFIG, "zone_gouvernorats", B.DEFAUTS["zone_gouvernorats"], update_modified=False)
		faits.append("Bizerte et Nabeul ajoutés aux bons automatiques")

	poses = B.poser_defauts()
	frappe.clear_cache(doctype=B.CONFIG)
	print("Grille uniforme des bons — %s ; %d nouveau(x) réglage(s) posé(s)." % (" ; ".join(faits) or "rien à changer", len(poses)))
