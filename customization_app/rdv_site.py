"""RENDEZ-VOUS VISIBLE SUR LE SITE (sa demande du 03/12/2026) : « Mon compte > commande » du site dit où en est le
rendez-vous d'une commande passée en ligne — à prendre, pris (jour + matin / après-midi / journée réservée, ou « vers
HH:MM » si l'heure est fixée), fait — et garde le bouton du portail (/rdv?wc=…&cle=…) pour le prendre, le revoir, le
déplacer ou l'annuler.

ERPNext écrit la méta `_aqua_rdv` de la commande WooCommerce (PUT /wp-json/wc/v3/orders/<id>) à chaque création,
modification ou suppression d'une tâche Installation / Livraison liée à la commande : portail, calendrier, fiche
(doc_events de hooks.py : la tâche est un type « custom », son contrôleur Python n'est jamais chargé). L'envoi part
en tâche de fond après la transaction ; il relit l'état au moment d'envoyer, puis encore une fois après, et renvoie si
une autre modification est arrivée entre-temps.

Pas de méta = aucune tâche n'a jamais existé : le site affiche alors « Choisir mon rendez-vous » sur ses commandes avec
installation (il le sait seul). Après une annulation, `to_book` le lui redit.

Cible : le site qui reçoit les règles de livraison (frais_livraison._cible), et SEULEMENT pour une commande venue de ce
site (même domaine que son « WooCommerce Server »). La copie de dev ne vise que la staging (aqua_site_essai) ou rien :
une commande de la boutique réelle n'y est jamais écrite. Même interrupteur que le paquet du site : rien ne part tant
que « Envoi au site » n'est pas coché dans « Règles de livraison » (en prod, à cocher le jour où le site est déployé).

Les fonctions du haut sont pures (sans base) : tests/test_rdv_site.py.
"""
from __future__ import annotations

import datetime as _dt

import frappe

META = "_aqua_rdv"
DOCTYPE_TACHE = "Tache de travail"
TYPES = ("Installation", "Livraison")        # portail_rdv.TYPES_AVEC_COMMANDE
CHAMP_HEURE_FIXE = "custom_tournee_fixe"    # portail_rdv.CHAMP_HEURE_FIXE
STATUTS_WC_MORTS = ("cancelled", "failed", "refunded", "trash")

JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre",
		"décembre")
FENETRES_DEFAUT = {"matin": ("09:30", "12:30"), "apres_midi": ("13:30", "17:30")}


def _jour_long(d: _dt.date) -> str:
	return "%s %d %s %d" % (JOURS[d.weekday()], d.day, MOIS[d.month - 1], d.year)


def creneau(debut: _dt.datetime, journee: bool, heure_fixe: bool, fenetres: dict | None = None) -> tuple:
	"""(slot, fenêtre « HH:MM – HH:MM » ou heure, texte) d'une tâche — les mots du portail et de son SMS."""
	f = fenetres or FENETRES_DEFAUT
	if journee:
		return "full_day", "", "journée réservée"
	if heure_fixe:
		h = debut.strftime("%H:%M")
		return "fixed_time", h, "vers %s" % h
	demi = "matin" if debut.strftime("%H:%M") < f["apres_midi"][0] else "apres_midi"
	fen = "%s – %s" % (f[demi][0][:5], f[demi][1][:5])
	return ("morning" if demi == "matin" else "afternoon"), fen, \
		("le matin (%s)" if demi == "matin" else "l'après-midi (%s)") % fen


def etat(taches: list, maintenant: _dt.datetime, fenetres: dict | None = None) -> dict:
	"""État du rendez-vous d'une commande, d'après ses tâches Installation / Livraison
	[{type, starts_on (datetime), status, journee, heure_fixe}] :
	- `booked` : la tâche ouverte la plus proche (à venir d'abord ; sinon la plus récente restée ouverte) ;
	- `done` : plus rien d'ouvert, au moins une faite ;
	- `to_book` : rien d'ouvert ni de fait (aucune tâche, ou toutes annulées)."""
	ouvertes = [t for t in taches if t.get("status") == "Open" and t.get("starts_on")]
	aujourdhui = maintenant.date()
	if ouvertes:
		a_venir = sorted((t for t in ouvertes if t["starts_on"].date() >= aujourdhui), key=lambda t: t["starts_on"])
		t = a_venir[0] if a_venir else max(ouvertes, key=lambda t: t["starts_on"])
		slot, fen, quand = creneau(t["starts_on"], bool(t.get("journee")), bool(t.get("heure_fixe")), fenetres)
		jour = t["starts_on"].date()
		texte = "%s le %s, %s" % (t["type"], _jour_long(jour), quand)
		if slot in ("morning", "afternoon"):
			texte += ". L'heure exacte vous est confirmée la veille"
		return {"status": "booked", "type": t["type"], "date": jour.isoformat(), "slot": slot, "window": fen,
				"label": texte + ".", "short": "%s : %s, %s" % (t["type"], jour.strftime("%d/%m"), quand),
				"past": jour < aujourdhui}
	faites = [t for t in taches if t.get("status") == "Completed" and t.get("starts_on")]
	if faites:
		t = max(faites, key=lambda t: t["starts_on"])
		jour = t["starts_on"].date()
		return {"status": "done", "type": t["type"], "date": jour.isoformat(), "slot": "", "window": "",
				"label": "%s faite le %s." % (t["type"], _jour_long(jour)),
				"short": "%s faite le %s" % (t["type"], jour.strftime("%d/%m")), "past": True}
	return {"status": "to_book", "type": "", "date": "", "slot": "", "window": "",
			"label": "Aucun rendez-vous pour le moment : choisissez votre jour.", "short": "Rendez-vous à prendre",
			"past": False}


def hote(url: str | None) -> str:
	from urllib.parse import urlparse

	return (urlparse(url or "").hostname or "").lower().removeprefix("www.")


# ───────────────────────────── base ─────────────────────────────

def _taches(commande: str) -> list:
	lignes = frappe.get_all(DOCTYPE_TACHE, filters={"commande_client": commande, "custom_type_dintervention": ["in", TYPES]},
							fields=["custom_type_dintervention", "starts_on", "status", "toute_la_journée", CHAMP_HEURE_FIXE])
	return [{"type": l.custom_type_dintervention, "starts_on": frappe.utils.get_datetime(l.starts_on) if l.starts_on else None,
			 "status": l.status, "journee": l.get("toute_la_journée"), "heure_fixe": l.get(CHAMP_HEURE_FIXE)}
			for l in lignes]


def etat_commande(commande: str) -> dict:
	from customization_app.portail_rdv_planning import fenetres

	f = {demi: (d[:5], fin[:5]) for demi, (d, fin) in fenetres().items()}
	return etat(_taches(commande), frappe.utils.now_datetime(), f)


def _commande_du_site(commande: str):
	"""(base, auth, id WooCommerce) — ou (None, None, raison) si la commande ne doit pas être écrite d'ici."""
	from customization_app import frais_livraison as FL

	so = frappe.db.get_value("Sales Order", commande, ["woocommerce_id", "woocommerce_server"], as_dict=True)
	if not so or not so.woocommerce_id or not so.woocommerce_server:
		return None, None, "pas une commande du site"
	if not _envoi_actif():
		return None, None, "Envoi au site non coché (Règles de livraison)"
	base, auth, refus = FL._cible(frappe.get_single(FL.REGLAGE))
	if refus:
		return None, None, refus
	url_serveur = frappe.db.get_value("WooCommerce Server", so.woocommerce_server, "woocommerce_server_url")
	if not url_serveur or hote(url_serveur) != hote(base):
		# ex. sur le dev relié à la staging : une vraie commande de la boutique (WEB1-…) n'est jamais écrite.
		return None, None, "commande d'un autre site (%s)" % so.woocommerce_server
	return base, auth, str(so.woocommerce_id)


def envoyer(commande: str, timeout: int = 20) -> dict:
	"""Écrit l'état du rendez-vous de `commande` sur sa commande du site. Relit après l'envoi : si une tâche a changé
	entre-temps (deux envois croisés), renvoie le nouvel état — au plus trois fois."""
	import requests

	base, auth, wc = _commande_du_site(commande)
	if not base:
		return {"envoye": False, "message": wc}
	url = "%s/wp-json/wc/v3/orders/%s" % (base, wc)
	en_tache_de_fond = bool(getattr(frappe.local, "job", None))
	envoye = None
	for _essai in range(3 if en_tache_de_fond else 1):
		e = etat_commande(commande)
		if e == envoye:
			break
		valeur = dict(e, updated_at=frappe.utils.now_datetime().strftime("%Y-%m-%dT%H:%M:%S"), order=commande)
		try:
			rep = requests.put(url, json={"meta_data": [{"key": META, "value": valeur}]}, auth=auth,
								timeout=timeout)
		except Exception as ex:
			frappe.log_error("Rendez-vous → site : %s" % commande, str(ex)[:500])
			return {"envoye": False, "message": str(ex)[:300]}
		if not 200 <= rep.status_code < 300:
			frappe.log_error("Rendez-vous → site : %s" % commande, "%s %s" % (rep.status_code, rep.text[:500]))
			return {"envoye": False, "message": "%s %s" % (rep.status_code, rep.text[:300])}
		envoye = e
		if en_tache_de_fond:
			# Tâche de fond sans écriture : clore la lecture pour voir ce que les autres ont validé entre-temps
			# (REPEATABLE READ garderait la même photo).
			frappe.db.rollback()
	return {"envoye": True, "message": envoye.get("short") if envoye else ""}


def _envoi_actif() -> bool:
	from customization_app import frais_livraison as FL

	return bool(frappe.db.get_single_value(FL.REGLAGE, "envoi_actif"))


def _a_envoyer(commande: str | None) -> bool:
	return bool(commande) and bool(frappe.db.get_value("Sales Order", commande, "woocommerce_id"))


def sur_tache(doc, method=None):
	"""Tâche enregistrée ou supprimée (doc_events on_update, after_delete) : la commande liée — et l'ancienne si la
	tâche en a changé — partent au site après la transaction, un envoi en file par commande."""
	if frappe.flags.in_patch or frappe.flags.in_migrate or frappe.flags.in_install or frappe.flags.in_import:
		return
	if not _envoi_actif():
		return
	commandes = {doc.get("commande_client")}
	avant = doc.get_doc_before_save() if hasattr(doc, "get_doc_before_save") else None
	if avant:
		commandes.add(avant.get("commande_client"))
	types = {doc.get("custom_type_dintervention"), avant.get("custom_type_dintervention") if avant else None}
	if not types & set(TYPES):
		return
	for c in sorted(filter(None, commandes)):
		if _a_envoyer(c):
			frappe.enqueue("customization_app.rdv_site.envoyer", queue="short", commande=c,
						   enqueue_after_commit=True, job_id="rdv_site:%s" % c, deduplicate=True)


@frappe.whitelist()
def renvoyer(commande: str) -> dict:
	"""Bouton / console : renvoie tout de suite l'état du rendez-vous d'une commande au site."""
	frappe.only_for(("System Manager", "Sales Manager"))
	return envoyer(commande)
