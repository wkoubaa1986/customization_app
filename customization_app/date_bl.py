"""Date d'un BL = jour de sa VALIDATION (sa demande du 03/12/2026).

Le Server Script « Generation payement » crée le BL d'une commande avec la date de livraison PRÉVUE de la commande
et la case « Modifier la date et l'heure de comptabilisation » cochée. ERPNext garde alors cette date quand le magasin
valide le BL, parfois des jours plus tard : depuis le 01/09/2026, 82 BL datés AVANT leur validation (jusqu'à plus de
30 jours) et 76 APRÈS (livraison prévue plus tard), surtout ceux qui passent par « En attente validation magasin ».

Au moment de la validation, la case est décochée et la date et l'heure du moment posées : ERPNext les garde
(`TransactionBase.validate_posting_time`). Fait en `before_validate`, AVANT tous les contrôles (exercice, période
close, valorisation du stock), pour qu'ils voient la vraie date.

Hors règle :
  - les BL de RETOUR : leur date suit celle du BL ou de l'échange d'origine (retour_echange, retour_aramex) ;
  - un BL dont le code a fixé la date exprès : `doc.flags.garder_date` (BL consolidé d'un partenaire, qui remplace
    un BL déjà validé et en garde la date) ;
  - les patchs (`frappe.flags.in_patch`) : ils rejouent le passé.
"""
import frappe
from frappe.utils import nowdate, nowtime


def doit_dater(doc) -> bool:
	"""Vrai si ce BL est en train d'être VALIDÉ et doit prendre la date du jour. Fonction pure (hors flags)."""
	if getattr(doc, "_action", None) != "submit":
		return False
	if doc.get("is_return") or (doc.flags and doc.flags.get("garder_date")):
		return False
	return not frappe.flags.in_patch


def dater_a_la_validation(doc, method=None):
	if not doit_dater(doc):
		return
	doc.set_posting_time = 0
	doc.posting_date = nowdate()
	doc.posting_time = nowtime()
