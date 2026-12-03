"""DEMANDES DU SITE (sa décision du 03/12/2026 nuit) : « Devenir client pro » et « Proposer ma candidature »
(technicien partenaire), deux formulaires publics servis par ERPNext (/devenir-client-pro, /candidature-partenaire)
— le site n'en est que la porte (prospect_url / partner_url du paquet, frais_livraison.contenu_site).

Tout arrive chez le RESPONSABLE TECHNICO-COMMERCIAL (Jamel aujourd'hui) : l'employé ACTIF dont la désignation est
« Responsable Technico-Commercial ». C'est lui qui donne les conditions (prix pro, ristourne, partenariat). Changer de
responsable = changer la désignation : formulaires et site suivent (son numéro part aussi au site, contact.pro).
- Client pro → un Lead (source « Site web », propriétaire et assignation au responsable, détails en commentaire).
  Cibles : quincailleries / revendeurs en traitement de l'eau, plombiers et installateurs, entreprises aux achats
  réguliers (seuil de 15 000 DT HT : décidé, mais NON affiché).
- Technicien partenaire → une « Candidature Partenaire » (statut, gouvernorat, villes, métier, appareils…), assignée au
  responsable.
Même numéro dans les 30 derniers jours : la demande est complétée (commentaire), pas recréée.

Garde-fous d'un formulaire public : champ piège invisible (robots), 5 envois par heure et par adresse IP, numéro
tunisien à 8 chiffres, textes tronqués.
"""
from __future__ import annotations

import re

import frappe
from frappe import _
from frappe.utils import add_days, cint, escape_html, nowdate

DESIGNATION_RESPONSABLE = "Responsable Technico-Commercial"
SOURCE_LEAD = "Site web"
DOCTYPE_CANDIDATURE = "Candidature Partenaire"
ENVOIS_MAX_IP = 5

ACTIVITES_PRO = ("Quincaillerie / revendeur en traitement de l'eau", "Plombier / installateur",
				 "Entreprise aux achats réguliers", "Autre")
METIERS = ("Plombier", "Technicien en traitement de l'eau", "Électricien", "Autre")
EXPERIENCES = ("Moins de 2 ans", "2 à 5 ans", "Plus de 5 ans")
APPAREILS = ("Osmoseurs domestiques", "Adoucisseurs", "Osmoseurs commerciaux / industriels", "Pompes",
			 "Filtres et porte-filtres")
# Chiffre d'affaires annuel prévu avec nous, par paliers (sa demande du 03/12/2026) : bornes reprises des paliers de
# ristourne (Palier ristourne : 5 000 / 15 000 / 50 000 / 100 000 DT HT). Le seuil n'est jamais présenté comme une règle.
CHIFFRES_AFFAIRES = ("Moins de 5 000 DT", "5 000 à 15 000 DT", "15 000 à 50 000 DT", "50 000 à 100 000 DT",
					 "Plus de 100 000 DT")
# Matricule fiscal joint (sa demande du 03/12/2026) : PDF, ou photo prise au téléphone ; fichier PRIVÉ sur la piste.
FICHIER_MAX_OCTETS = 5 * 1024 * 1024
SIGNATURES = ((b"%PDF-", "pdf"), (b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"))


def fichier_matricule(contenu, tel: str = "") -> tuple | None:
	"""(nom de fichier, octets) d'un fichier envoyé en base64 (« data:…;base64, » accepté), ou None s'il n'y en a pas.
	Refuse (ValueError) : base64 illisible, plus de 5 Mo, autre chose qu'un PDF / JPEG / PNG (lu dans les octets, pas
	dans le nom). PURE."""
	import base64
	import binascii

	contenu = str(contenu or "").strip()
	if not contenu:
		return None
	if contenu.startswith("data:") and "," in contenu:
		contenu = contenu.split(",", 1)[1]
	if len(contenu) > FICHIER_MAX_OCTETS * 4 // 3 + 8:
		raise ValueError("trop lourd")
	try:
		octets = base64.b64decode(contenu, validate=True)
	except (binascii.Error, ValueError):
		raise ValueError("illisible")
	if len(octets) > FICHIER_MAX_OCTETS:
		raise ValueError("trop lourd")
	ext = next((e for sig, e in SIGNATURES if octets.startswith(sig)), None)
	if not ext:
		raise ValueError("type")
	return "matricule-fiscal-%s.%s" % (tel or "site", ext), octets


def numero(brut) -> str:
	"""8 chiffres tunisiens, ou "" (indicatif 216 / 00216 retiré). PURE."""
	chiffres = re.sub(r"\D", "", str(brut or ""))
	if chiffres.startswith("00216"):
		chiffres = chiffres[5:]
	elif chiffres.startswith("216") and len(chiffres) == 11:
		chiffres = chiffres[3:]
	return chiffres if re.fullmatch(r"[2-9]\d{7}", chiffres) else ""


def texte(v, n: int = 140) -> str:
	return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def choix(v, permis) -> str:
	v = texte(v)
	return v if v in permis else ""


# Noms de la base (adresses, table des villes) écrits sans accent : on ne les change pas, on les AFFICHE accentués.
NOMS_AFFICHES = {"Beja": "Béja", "Kef": "Le Kef", "Medenine": "Médenine", "Kebili": "Kébili"}


def gouvernorats() -> list:
	from customization_app.sectorisation import VILLES_PAR_GOUVERNORAT

	return sorted(VILLES_PAR_GOUVERNORAT)


def gouvernorats_affiches() -> list:
	"""[(valeur enregistrée, nom affiché)], triés comme on les lit (Béja avec les B, Le Kef avec les K)."""
	return sorted(((g, NOMS_AFFICHES.get(g, g)) for g in gouvernorats()), key=lambda p: p[0])


def responsable() -> dict | None:
	"""{employe, nom, user, telephone} du responsable technico-commercial actif, ou None."""
	e = frappe.get_all("Employee", filters={"status": "Active", "designation": DESIGNATION_RESPONSABLE},
					   fields=["name", "employee_name", "user_id", "cell_number"], order_by="creation asc", limit=1)
	if not e:
		return None
	e = e[0]
	return {"employe": e.name, "nom": e.employee_name, "user": e.user_id, "telephone": numero(e.cell_number)}


def contact_pro() -> dict | None:
	"""Pour le site (contact.pro du paquet) : le numéro du responsable, appel et WhatsApp — pages Espace pro et
	Devenir partenaire. Sans numéro dans sa fiche : rien (le site garde le numéro général)."""
	r = responsable()
	if not r or not r["telephone"]:
		return None
	return {"label": "Responsable technico-commercial", "phone": r["telephone"], "whatsapp": r["telephone"]}


def _whatsapp(brut) -> str:
	"""Numéro WhatsApp facultatif : vide = pas de WhatsApp ; sinon 8 chiffres, comme le téléphone."""
	if not texte(brut):
		return ""
	wa = numero(brut)
	if not wa:
		frappe.throw(_("Le numéro WhatsApp doit avoir 8 chiffres (ou décochez « Même numéro » et laissez-le vide)."))
	return wa


def _garde_fous(piege):
	from customization_app.portail_rdv import _compteur_depasse

	if texte(piege):
		# Robot : on répond comme si tout allait bien, rien n'est enregistré.
		return True
	ip = getattr(frappe.local, "request_ip", None) or "?"
	if _compteur_depasse("demande_site_ip:%s" % ip, ENVOIS_MAX_IP, 3600):
		frappe.throw(_("Trop d'envois depuis cette connexion. Réessayez dans une heure ou appelez-nous."))
	return False


def _client_existant(tel: str) -> str | None:
	if not tel:
		return None
	return frappe.db.get_value("Customer", {"disabled": 0, "custom_liste_telephone": ["like", "%" + tel + "%"]}, "name")


def _assigner(doctype: str, nom: str, resp: dict | None, description: str):
	if not (resp and resp.get("user")):
		frappe.log_error("Demande du site sans responsable",
						 "Aucun employé actif « %s » avec un utilisateur : %s %s non assigné." % (
							 DESIGNATION_RESPONSABLE, doctype, nom))
		return
	from frappe.desk.form.assign_to import _add as assigner

	try:
		# Envoi d'un visiteur (Guest) : l'assignation se fait sans contrôle de droits — le document vient d'être créé
		# par ce même appel ; elle partage le document avec le responsable et le prévient.
		assigner({"doctype": doctype, "name": nom, "assign_to": [resp["user"]], "description": description,
				  "notify": 1}, ignore_permissions=True)
	except Exception:
		frappe.log_error("Demande du site : assignation", frappe.get_traceback())


def _verifier_pdf(fichier: tuple | None):
	"""AVANT de créer la piste : un PDF que Frappe refuserait (illisible, ou avec du JavaScript) est signalé au visiteur."""
	if not fichier or not fichier[0].endswith(".pdf"):
		return
	from frappe.utils.pdf import pdf_contains_js

	try:
		code = pdf_contains_js(fichier[1])
	except Exception:
		frappe.throw(_("Ce PDF est illisible : enregistrez-le à nouveau ou envoyez une photo du document."))
	if code:
		frappe.throw(_("Ce PDF contient du code : envoyez un PDF simple ou une photo du document."))


def _joindre(doctype: str, nom: str, fichier: tuple | None):
	"""Le matricule fiscal envoyé devient un fichier PRIVÉ attaché à la piste (visible des seuls utilisateurs du Desk).
	Un échec d'enregistrement ne fait pas perdre la demande : il est noté sur la piste et dans le journal des erreurs."""
	if not fichier:
		return
	try:
		frappe.get_doc({"doctype": "File", "file_name": fichier[0], "content": fichier[1], "is_private": 1,
						"attached_to_doctype": doctype, "attached_to_name": nom}).insert(ignore_permissions=True)
	except Exception:
		frappe.log_error("Demande du site : document joint", frappe.get_traceback())
		_commenter(doctype, nom, ["⚠️ Le document du matricule fiscal envoyé n'a pas pu être enregistré : le redemander."])


def _commenter(doctype: str, nom: str, lignes: list):
	frappe.get_doc({"doctype": "Comment", "comment_type": "Comment", "reference_doctype": doctype,
					"reference_name": nom, "content": "<br>".join(lignes)}).insert(ignore_permissions=True)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def demande_client_pro(entreprise, nom, telephone, activite, gouvernorat=None, ville=None, matricule=None,
					   message=None, site_web=None, chiffre_affaires=None, fichier=None, whatsapp=None):
	"""Formulaire « Devenir client pro ». `site_web` = champ piège (invisible) ; `fichier` = matricule fiscal en base64
	(PDF ou photo), joint à la piste en fichier privé ; `whatsapp` = numéro WhatsApp (vide : pas de WhatsApp)."""
	if _garde_fous(site_web):
		return {"ok": True}
	tel = numero(telephone)
	wa = _whatsapp(whatsapp)
	entreprise, nom = texte(entreprise), texte(nom)
	activite = choix(activite, ACTIVITES_PRO)
	if not (entreprise and nom and tel and activite):
		frappe.throw(_("Indiquez votre entreprise, votre nom, votre activité et un numéro à 8 chiffres."))
	try:
		piece = fichier_matricule(fichier, tel)
	except ValueError:
		frappe.throw(_("Le matricule fiscal doit être un PDF ou une photo (JPEG, PNG) de 5 Mo au plus."))
	_verifier_pdf(piece)
	gouv = choix(gouvernorat, gouvernorats())
	ca = choix(chiffre_affaires, CHIFFRES_AFFAIRES)
	details = ["🧾 <b>Demande « Devenir client pro » du site</b>",
			   "Activité : %s" % escape_html(activite),
			   "WhatsApp : %s" % (wa or "—"),
			   "Chiffre d'affaires annuel prévu avec nous (HT) : %s" % escape_html(ca or "—"),
			   "Lieu : %s" % escape_html(", ".join(filter(None, [texte(ville), gouv])) or "—"),
			   "Matricule fiscal : %s%s" % (escape_html(texte(matricule, 40) or "—"),
											" — 📎 document joint" if piece else ""),
			   "Message : %s" % escape_html(texte(message, 1000) or "—")]
	deja = _client_existant(tel)
	if deja:
		details.append("⚠️ Ce numéro est déjà sur la fiche client <b>%s</b>." % escape_html(deja))
	resp = responsable()
	existant = frappe.db.get_value("Lead", {"mobile_no": tel, "creation": [">=", add_days(nowdate(), -30)]}, "name")
	if existant:
		_commenter("Lead", existant, ["🔁 Nouvelle demande du même numéro"] + details)
		_joindre("Lead", existant, piece)
		return {"ok": True}
	if not frappe.db.exists("Lead Source", SOURCE_LEAD):
		frappe.get_doc({"doctype": "Lead Source", "source_name": SOURCE_LEAD}).insert(ignore_permissions=True)
	lead = frappe.get_doc({
		"doctype": "Lead", "first_name": nom, "company_name": entreprise, "mobile_no": tel, "whatsapp_no": wa,
		"city": texte(ville), "state": gouv, "country": "Tunisia" if frappe.db.exists("Country", "Tunisia") else None,
		"source": SOURCE_LEAD, "lead_owner": (resp or {}).get("user"),
	})
	lead.flags.ignore_permissions = True
	lead.flags.ignore_mandatory = True
	lead.insert()
	_commenter("Lead", lead.name, details)
	_joindre("Lead", lead.name, piece)
	_assigner("Lead", lead.name, resp, "Client pro (site) : %s — %s — %s%s" % (
		entreprise, activite, tel, (" — CA prévu : %s" % ca) if ca else ""))
	return {"ok": True}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def candidature_partenaire(nom, telephone, gouvernorat, metier, villes=None, experience=None, appareils=None,
						   vehicule=0, client_pro=0, message=None, site_web=None, whatsapp=None):
	"""Formulaire « Proposer ma candidature » (technicien partenaire). `site_web` = champ piège (invisible)."""
	if _garde_fous(site_web):
		return {"ok": True}
	tel = numero(telephone)
	wa = _whatsapp(whatsapp)
	nom = texte(nom)
	gouv = choix(gouvernorat, gouvernorats())
	metier = choix(metier, METIERS)
	if not (nom and tel and gouv and metier):
		frappe.throw(_("Indiquez votre nom, un numéro à 8 chiffres, votre gouvernorat et votre métier."))
	if isinstance(appareils, str):
		appareils = frappe.parse_json(appareils) if appareils.startswith("[") else [appareils]
	appareils = [a for a in (appareils or []) if a in APPAREILS]
	valeurs = {"nom": nom, "telephone": tel, "whatsapp": wa, "gouvernorat": gouv, "villes": texte(villes, 300), "metier": metier,
			   "experience": choix(experience, EXPERIENCES), "appareils": "\n".join(appareils),
			   "vehicule": 1 if cint(vehicule) else 0, "aussi_client_pro": 1 if cint(client_pro) else 0,
			   "message": texte(message, 1000), "source": SOURCE_LEAD}
	resp = responsable()
	existant = frappe.db.get_value(DOCTYPE_CANDIDATURE, {"telephone": tel, "creation": [">=", add_days(nowdate(), -30)]},
								   "name")
	if existant:
		_commenter(DOCTYPE_CANDIDATURE, existant, ["🔁 Nouvelle candidature du même numéro"] + [
			"%s : %s" % (k, escape_html(str(v))) for k, v in valeurs.items() if v])
		return {"ok": True}
	doc = frappe.get_doc(dict(valeurs, doctype=DOCTYPE_CANDIDATURE, statut="Nouvelle",
							  responsable=(resp or {}).get("user")))
	doc.flags.ignore_permissions = True
	doc.insert()
	deja = _client_existant(tel)
	if deja:
		_commenter(DOCTYPE_CANDIDATURE, doc.name, ["⚠️ Ce numéro est déjà sur la fiche client <b>%s</b>." % escape_html(deja)])
	_assigner(DOCTYPE_CANDIDATURE, doc.name, resp, "Candidat partenaire (site) : %s — %s — %s" % (nom, gouv, tel))
	return {"ok": True}


def contexte_page(context):
	"""En-tête commun des deux pages (mêmes coordonnées que /rdv) + listes des formulaires."""
	from urllib.parse import quote

	portail = frappe.db.get_singles_dict("Config Portail RDV") or {}
	context.no_cache = 1
	context.adresse = portail.get("adresse") or ""
	context.site_web = (portail.get("site_web") or "").strip().rstrip("/")
	context.lien_maps = (portail.get("lien_google_maps") or "").strip() or (
		"https://www.google.com/maps/search/?api=1&query=" + quote(context.adresse) if context.adresse else "")
	context.gouvernorats = gouvernorats_affiches()
	r = contact_pro()
	context.tel_pro = r["phone"] if r else ""
	return context
