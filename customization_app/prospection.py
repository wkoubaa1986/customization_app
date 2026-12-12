"""Une tâche au magasin, ses appels et leur résultat. Aucun envoi ni modification des badges."""
from __future__ import annotations

import html
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import frappe
from frappe.utils import cint, get_datetime, now_datetime, nowdate

from customization_app import clients_b2b as B2B
from customization_app import etiquettes_prospect as E
from customization_app import partenaire_clients as PC
from customization_app import prospection_import as I
from customization_app.duree_tache import texte_duree

TACHE = "Tache de travail"
TYPE = "Prospection"
APPEL = "Appel Prospection"
MINUTES_FIXES = 10  # Ouverture et clôture de la liste.
MINUTES_PAR_APPEL = 4
JOIGNABLE = ("Oui", "Ne répond pas", "Faux numéro")
INTERETS = ("Pas intéressé", "À rappeler", "Intéressé", "Très intéressé")
PRODUITS = ("Osmoseurs", "Adoucisseurs", "Machines industrielles", "Filtres", "Entretien", "Autres")
_RESULTAT = ["groupe", "joignable", "interet", "ca_renseigne", "ca_possible", "produits", "note", "date_rappel", "appele_le"]
_IDENTITE = ["nom", "societe", "ville", "activite", "telephones", "email", "adresse", "contacts"]
_ACTION = object()  # Distinguer une action du service d’une sauvegarde du formulaire.


def duree_estimee(nombre: int) -> int:
	"""Minutes à réserver pour les appels retenus, arrondies au quart d’heure supérieur."""
	if nombre <= 0:
		return 0
	minutes = MINUTES_FIXES + MINUTES_PAR_APPEL * nombre
	return ((minutes + 14) // 15) * 15


def _responsable():
	return bool(set(frappe.get_roles()).intersection(B2B.ROLES))


def _employe():
	return frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")


def _equipe():
	partenaires = PC.employes_partenaires()
	employes = frappe.db.sql("""
		select e.name, e.employee_name from tabEmployee e join tabUser u on u.name = e.user_id
		where e.status = 'Active' and u.enabled = 1 and u.user_type = 'System User'
		order by e.employee_name""")
	return {ref: nom for ref, nom in employes if ref not in partenaires}


def _nom(valeur):
	if not isinstance(valeur, str) or not valeur.strip() or len(valeur) > 140:
		frappe.throw("Référence invalide.")
	return valeur


def _tache(nom, ecrire=False):
	doc = frappe.get_doc(TACHE, _nom(nom), for_update=ecrire)
	affecte = bool(doc.custom_choix_du_staff and doc.custom_choix_du_staff == _employe())
	if doc.custom_type_dintervention != TYPE or (not affecte and (ecrire or not _responsable())):
		frappe.throw("Cette liste d’appels ne vous est pas attribuée.", frappe.PermissionError)
	if ecrire and doc.status != "Open":
		frappe.throw("Cette prospection est terminée ou annulée.")
	return doc, affecte and doc.status == "Open"


def _verifier_creneau(debut, fin):
	if not debut or not fin or fin <= debut or debut.date() != fin.date():
		frappe.throw("Indiquez un début et une fin dans la même journée.")


def verifier_tache(doc, method=None):
	"""Même depuis le calendrier, impossible de détourner la liste ou de la clôturer sans bilan."""
	ancien = doc.get_doc_before_save()
	if doc.get("custom_type_dintervention") != TYPE:
		if ancien and ancien.get("custom_type_dintervention") == TYPE:
			frappe.throw("Conservez le type Prospection de cette liste d’appels.")
		return
	if doc.is_new():
		B2B._guard()
		if doc.flags.get("prospection") is not _ACTION:
			frappe.throw("Créez la liste avec le bouton Prospection du calendrier.")
	elif not ancien or ancien.get("custom_type_dintervention") != TYPE:
		frappe.throw("Créez une nouvelle prospection avec sa liste d’appels.")
	elif doc.flags.get("prospection") is not _ACTION:
		B2B._guard()
		if ancien.status == "Completed" or doc.status == "Completed":
			frappe.throw("La clôture se fait depuis la liste d’appels.")
		if doc.custom_choix_du_staff != ancien.custom_choix_du_staff and doc.custom_choix_du_staff not in _equipe():
			frappe.throw("Choisissez un employé actif avec accès au bureau.")
	interdits = ("custom_client", "select_address", "details_adresse", "google_map", "secteur", "commande_client", "renfort")
	if cint(doc.get("toute_la_journée")) or any(doc.get(k) for k in interdits):
		frappe.throw("Réservez un créneau au magasin pour un seul employé, sans client ni adresse.")
	_verifier_creneau(get_datetime(doc.starts_on) if doc.starts_on else None,
	                  get_datetime(doc.ends_on) if doc.ends_on else None)


def _annuaire(verrouiller=False):
	"""Lecture en lots, y compris les téléphones secondaires des contacts liés par Dynamic Link."""
	clients, prospects = {}, {}
	for c in frappe.get_all("Customer", fields=["name", "customer_name", "customer_group", "disabled",
	                                             "custom_liste_telephone", "mobile_no", "custom_telephone",
	                                             *B2B._champs_badge_paiement()], order_by="customer_name"):
		clients[c.name] = dict(nom=c.customer_name or c.name, groupe=c.customer_group,
		                       badge=c.get("custom_badge_paiement") or "", exclu=c.disabled,
		                       numeros=I.numeros(c.custom_liste_telephone, c.mobile_no, c.custom_telephone))
	contacts = defaultdict(list)
	for c in frappe.db.sql("""
		select d.link_name client, c.full_name, c.mobile_no, c.phone, p.phone autre
		from `tabDynamic Link` d join tabContact c on c.name = d.parent
		left join `tabContact Phone` p on p.parent = c.name and p.parenttype = 'Contact'
		where d.parenttype = 'Contact' and d.link_doctype = 'Customer'
		order by c.is_primary_contact desc, c.name, p.idx""", as_dict=True):
		if c.client not in clients:
			continue
		numeros = clients[c.client]["numeros"]
		for tel in I.numeros(c.mobile_no, c.phone, c.autre):
			if tel not in numeros:
				numeros.append(tel)
			libelle = f"{c.full_name} · {tel}"
			if c.full_name and libelle not in contacts[c.client]:
				contacts[c.client].append(libelle)
	for nom, textes in contacts.items():
		clients[nom]["contacts"] = "\n".join(textes)

	# Lecture courante à la confirmation d’un import pour ne pas créer deux Lead simultanément.
	for l in frappe.db.get_values("Lead", {}, ["name", "lead_name", "company_name", "city", "industry",
	                                         "mobile_no", "phone", "email_id", "disabled", "status", E.CHAMP],
	                              as_dict=True, order_by="name", for_update=verrouiller):
		prospects[l.name] = dict(nom=l.lead_name, societe=l.company_name, ville=l.city, activite=l.industry,
		                         numeros=I.mobiles_d_abord(I.numeros(l.mobile_no, l.phone)), email=l.email_id,
		                         groupe=l.get(E.CHAMP), exclu=l.disabled or l.status in ("Converted", "Do Not Contact"))
	# Lead ne porte qu’un mobile et un fixe. Retrouver aussi un prospect par son troisième
	# numéro, même si sa dernière liste n’a pas encore été appelée. Aucun document Address.
	if prospects:
		for ligne in frappe.db.sql("""
			select `lead`, telephones, adresse from (
				select `lead`, telephones, adresse,
				       row_number() over (partition by `lead` order by creation desc, name desc) as rang
				from `tabAppel Prospection` where `lead` is not null and `lead` != ''
			) dernier where rang = 1""", as_dict=True):
			p = prospects.get(ligne.lead)
			if p:
				p["adresse"] = ligne.adresse
				p["numeros"] = I.mobiles_d_abord([*p["numeros"], *I.numeros(ligne.telephones)])
	return clients, prospects


def _cle(ligne):
	return ("client", ligne.client) if ligne.client else ("lead", ligne.lead)


def _derniers(clients, leads, sauf=None):
	"""Uniquement les fiches de la liste à afficher, dernier verdict connu par personne."""
	conditions = [[champ, "in", list(noms)] for champ, noms in (("client", clients), ("lead", leads)) if noms]
	if not conditions:
		return {}
	filtres = {"appele_le": ["is", "set"]}
	if sauf:
		filtres["tache"] = ["!=", sauf]
	out = {}
	for l in frappe.get_all(APPEL, filters=filtres, or_filters=conditions, order_by="appele_le desc, creation desc",
	                        fields=["client", "lead", "appele_le", "joignable", "interet", "note", "date_rappel", "activite"]):
		out.setdefault(_cle(l), l)
	return out


@frappe.whitelist()
def accueil():
	"""L’employé voit ses tâches. Le responsable retrouve aussi celles qu’il a confiées."""
	responsable = _responsable()
	filtres = {"custom_type_dintervention": TYPE, "status": "Open"}
	if not responsable:
		moi = _employe()
		if not moi:
			frappe.throw("Accès réservé à l’équipe.", frappe.PermissionError)
		filtres["custom_choix_du_staff"] = moi
	return dict(responsable=responsable, taches=frappe.get_all(
		TACHE, filters=filtres, fields=["name", "starts_on", "custom_employé", "subject"], order_by="starts_on"))


@frappe.whitelist()
def choix():
	B2B._guard()
	clients, leads = _annuaire()
	geo = B2B._geo_par_client(list(clients))
	for nom, personne in clients.items():
		personne["secteur"] = geo.get(nom, {}).get("secteur", "")
	for client, commercial in frappe.db.sql("""
		select parent, sales_person from `tabSales Team` where parenttype='Customer' order by idx"""):
		if client in clients:
			clients[client].setdefault("commercial", commercial)
	derniers = _derniers(clients, leads)
	fiches = []
	for type_, personnes in (("client", clients), ("lead", leads)):
		for nom, p in personnes.items():
			if p.get("exclu"):
				continue
			dernier = derniers.get((type_, nom))
			rappel = bool(dernier and dernier.interet == "À rappeler")
			fiches.append(dict(ref=[type_, nom], nom=p["nom"], societe=p.get("societe"), numeros=p["numeros"],
			                   groupe=p.get("groupe"), secteur=p.get("secteur"), commercial=p.get("commercial"),
			                   badge=p.get("badge"), rappel=rappel, date_rappel=dernier.date_rappel if rappel else None))
	return dict(employes=_equipe(), fiches=fiches, maximum=I.MAX_LIGNES, groupes=E.etiquettes())


def _liste(valeur):
	if isinstance(valeur, str):
		valeur = json.loads(valeur)
	if not isinstance(valeur, list):
		raise ValueError("Liste invalide.")
	return valeur


def _preparer(selection, saisie, fichier, groupe, confirmer=False):
	try:
		selection, saisie = _liste(selection), _liste(saisie)
		if any(not isinstance(ref, list) or len(ref) != 2 or ref[0] not in ("client", "lead")
		       or not isinstance(ref[1], str) for ref in selection) or any(not isinstance(l, dict) for l in saisie):
			raise ValueError("Liste de personnes invalide.")
		clients, leads = _annuaire(verrouiller=bool(confirmer and (saisie or fichier)))
		email_unique = bool(saisie or fichier) and not cint(
			frappe.db.get_single_value("CRM Settings", "allow_lead_duplication_based_on_emails"))
		return I.preparer(clients, leads, selection, saisie, fichier, email_unique=email_unique,
		                  groupe=groupe, etiquettes=E.etiquettes())
	except ValueError as exc:
		frappe.throw(str(exc))


@frappe.whitelist(methods=["POST"])
def apercu(selection="[]", saisie="[]", fichier=None, groupe=""):
	B2B._guard()
	liste = _preparer(selection, saisie, fichier, groupe)
	minutes = duree_estimee(len(liste["lignes"]))
	return dict(liste, duree_estimee=minutes, duree_texte=texte_duree(minutes), minutes_par_appel=MINUTES_PAR_APPEL)


def _prospect(ligne):
	if ligne["lead"] and not ligne["maj"]:
		return ligne["lead"]
	if ligne["lead"]:
		doc = frappe.get_doc("Lead", ligne["lead"], for_update=True)
	else:
		doc = frappe.get_doc({"doctype": "Lead"})
	maj = ligne["maj"]
	if "telephones" in maj:
		for numero in maj["telephones"]:
			champ = "mobile_no" if I.est_mobile(numero) else "phone"
			if not doc.get(champ):
				doc.set(champ, numero)
	if "nom" in maj and maj["nom"] != doc.get("lead_name"):
		from erpnext.selling.doctype.customer.customer import parse_full_name

		doc.first_name, doc.middle_name, doc.last_name = parse_full_name(maj["nom"])
	for source, champ in (("societe", "company_name"), ("ville", "city"), ("email", "email_id"), ("groupe", E.CHAMP)):
		if source in maj:
			doc.set(champ, maj[source])
	# L’activité libre reste sur l’appel, seule une industrie existante peut être liée sur Lead.
	if maj.get("activite") and frappe.db.exists("Industry Type", maj["activite"]):
		doc.industry = maj["activite"]
	doc.flags.notifications = []
	doc.save(ignore_permissions=True)
	return doc.name


@frappe.whitelist(methods=["POST"])
def creer(employe, debut, duree, empreinte, selection="[]", saisie="[]", fichier=None, groupe=""):
	B2B._guard()
	equipe = _equipe()
	if _nom(employe) not in equipe:
		frappe.throw("Choisissez un employé actif avec accès au bureau.")
	try:
		debut = datetime.fromisoformat(str(debut))
		minutes = int(str(duree))
		if debut.tzinfo or not 1 <= minutes < 1440:
			raise ValueError
		fin = debut + timedelta(minutes=minutes)
	except (ValueError, OverflowError):
		frappe.throw("Vérifiez le jour, l’heure et la durée en minutes.")
	_verifier_creneau(debut, fin)
	apercu = _preparer(selection, saisie, fichier, groupe, confirmer=True)
	if empreinte != apercu["empreinte"] or not apercu["lignes"]:
		frappe.throw("Liste vide ou modifiée. Vérifiez à nouveau l’aperçu.")
	lignes = apercu["lignes"]
	tache = frappe.get_doc(dict(doctype=TACHE, custom_type_dintervention=TYPE, custom_choix_du_staff=employe,
	                           custom_employé=equipe[employe], dans_local="Oui", starts_on=debut, ends_on=fin, status="Open",
	                           subject=f"Prospection — {len(lignes)} appel(s)"))
	tache.flags.duree_fixee = True
	tache.flags.prospection = _ACTION
	tache.flags.notifications = []
	tache.insert(ignore_permissions=True)
	for i, l in enumerate(lignes, 1):
		lead = None if l["client"] else _prospect(l)
		appel = frappe.get_doc(dict(doctype=APPEL, tache=tache.name, ordre=i, client=l["client"], lead=lead,
		                            groupe=l["groupe"], **{k: l[k] for k in _IDENTITE}))
		appel.flags.notifications = []
		appel.insert(ignore_permissions=True)
	return dict(tache=tache.name, nombre=len(lignes))


def _lignes(tache, verrouiller=False):
	return frappe.db.get_values(APPEL, {"tache": tache}, ["name", "client", "lead", *_IDENTITE, *_RESULTAT],
	                            as_dict=True, order_by="ordre asc", for_update=verrouiller)


def bilan(lignes):
	appeles = [l for l in lignes if l.get("appele_le")]
	joints = sum(l["joignable"] == "Oui" for l in appeles)
	interesses = sum(l["interet"] in INTERETS[2:] for l in appeles)
	ca = sum((Decimal(str(l["ca_possible"])) for l in appeles if l["ca_renseigne"]), Decimal(0))
	montant = f"{ca:.3f}".replace(".", ",")
	texte = (f"{len(appeles)}/{len(lignes)} appelés · {joints} joints · {interesses} intéressés"
	         f" · CA annuel possible {montant} DT")
	groupes = Counter(l.get("groupe") or "Sans groupe" for l in appeles)
	if groupes:
		texte += "\n" + " · ".join(f"{n} {g}" for g, n in groupes.most_common())
	return dict(total=len(lignes), appeles=len(appeles), joints=joints, interesses=interesses,
	            ca_possible=float(ca), par_groupe=dict(groupes), texte=texte)


def resultats(tache):
	"""Lecture compacte pour l’agent. Un montant inconnu reste distinct d’une estimation nulle."""
	doc, _ = _tache(tache)
	lignes = _lignes(doc.name)
	return dict(tache=doc.name, bilan=bilan(lignes), appels=[
		dict(client=l.client, lead=l.lead, nom=l.nom or l.societe, groupe=l.groupe, joignable=l.joignable, interet=l.interet,
		     produits=(l.produits or "").splitlines(), ca_annuel_dt=l.ca_possible if l.ca_renseigne else None,
		     note=l.note, rappel=l.date_rappel) for l in lignes if l.appele_le])


def _actualiser_groupes(lignes):
	"""Relire en lots les fiches des appels à faire, sans réécrire les classements passés."""
	for lien, table, champ in (("client", "Customer", "customer_group"), ("lead", "Lead", E.CHAMP)):
		a_faire = {l.get(lien): l for l in lignes if not l.appele_le and l.get(lien)}
		if a_faire:
			for fiche in frappe.get_all(table, filters={"name": ["in", list(a_faire)]}, fields=["name", champ]):
				a_faire[fiche.name].groupe = fiche.get(champ) or ""


@frappe.whitelist()
def ouvrir(tache):
	doc, modifiable = _tache(tache)
	lignes = _lignes(doc.name)
	_actualiser_groupes(lignes)
	derniers = _derniers({l.client for l in lignes if l.client}, {l.lead for l in lignes if l.lead}, sauf=doc.name)
	for l in lignes:
		l.dernier = derniers.get(_cle(l))
		if l.dernier and not l.activite:
			l.activite = l.dernier.activite
	return dict(tache=doc.name, debut=doc.starts_on, employe=doc.custom_employé, statut=doc.status,
	            modifiable=modifiable, lignes=lignes, bilan=bilan(lignes), rapport=doc.rapport_visite,
	            joignable=JOIGNABLE, interets=INTERETS, familles=PRODUITS, groupes=E.etiquettes())


def verdict(joignable, interet="", ca_possible=None, produits="[]", note="", date_rappel=None):
	if joignable not in JOIGNABLE:
		raise ValueError("Indiquez si la personne est joignable.")
	if not isinstance(note, str) or len(note) > 2000:
		raise ValueError("Limitez la note à 2 000 caractères.")
	familles = _liste(produits)
	if any(p not in PRODUITS for p in familles):
		raise ValueError("Famille de produits inconnue.")
	connu = ca_possible not in (None, "")
	if joignable == "Oui":
		if interet not in INTERETS:
			raise ValueError("Précisez l’intérêt de la personne jointe.")
	elif interet or connu or familles:
		raise ValueError("Réservez la qualification aux personnes jointes.")
	montant = Decimal(0)
	if connu:
		try:
			montant = Decimal(str(ca_possible).replace(",", "."))
			if (not montant.is_finite() or not 0 <= montant < 10**12
					or montant != montant.quantize(Decimal("0.001"))):
				raise InvalidOperation
		except InvalidOperation as exc:
			raise ValueError("Montant en DT invalide (positif ou nul, trois décimales au plus).") from exc
	rappel = None
	if date_rappel:
		try:
			rappel = date.fromisoformat(str(date_rappel))
		except ValueError as exc:
			raise ValueError("Date de rappel invalide.") from exc
		if interet != "À rappeler" or rappel.isoformat() < nowdate():
			raise ValueError("Choisissez « À rappeler » et une date à partir d’aujourd’hui.")
	return dict(joignable=joignable, interet=interet or "", ca_possible=float(montant), ca_renseigne=int(connu),
	            produits="\n".join(dict.fromkeys(familles)), note=note.strip(), date_rappel=rappel)


def _commentaire(l):
	parties = ["📞 Prospection", l.joignable, l.interet, ", ".join((l.produits or "").splitlines())]
	if l.ca_renseigne:
		parties.append(f"CA annuel possible {l.ca_possible:.3f} DT".replace(".", ","))
	if l.date_rappel:
		parties.append("Rappel le " + l.date_rappel.strftime("%d/%m/%Y"))
	parties.append(l.note)
	return html.escape(" · ".join(t for t in parties if t))


@frappe.whitelist(methods=["POST"])
def noter(tache, appel, joignable, interet="", ca_possible=None, produits="[]", note="", date_rappel=None, groupe=""):
	doc, _ = _tache(tache, ecrire=True)
	l = frappe.get_doc(APPEL, _nom(appel), for_update=True)
	if l.tache != doc.name:
		frappe.throw("Cet appel ne fait pas partie de cette liste.", frappe.PermissionError)
	if l.appele_le:
		frappe.throw("Cet appel a déjà été enregistré. Rechargez la liste.")
	try:
		l.update(verdict(joignable, interet, ca_possible, produits, note, date_rappel))
	except ValueError as exc:
		frappe.throw(str(exc))
	if not l.client and joignable == "Oui":
		l.groupe = E.etiqueter(l.lead, groupe)
	else:
		if groupe:
			frappe.throw("Seul un prospect joint peut être classé pendant l’appel.")
		_actualiser_groupes([l])
	l.appele_le = now_datetime()
	l.appele_par = doc.custom_choix_du_staff
	l.flags.notifications = []
	l.save(ignore_permissions=True)
	if l.client:
		commentaire = frappe.get_doc(dict(doctype="Comment", comment_type="Comment", reference_doctype="Customer",
		                                  reference_name=l.client, content=_commentaire(l)))
		commentaire.flags.notifications = []
		commentaire.insert(ignore_permissions=True)
	etat = frappe.db.get_values(APPEL, {"tache": doc.name},
	                            ["groupe", "joignable", "interet", "ca_renseigne", "ca_possible", "appele_le"],
	                            as_dict=True, for_update=True)
	return dict(ligne={k: l.get(k) for k in _RESULTAT}, bilan=bilan(etat))


@frappe.whitelist(methods=["POST"])
def cloturer(tache, rapport=""):
	doc, _ = _tache(tache, ecrire=True)
	resume = bilan(_lignes(doc.name, verrouiller=True))
	if not resume["total"] or resume["appeles"] < resume["total"]:
		frappe.throw("Enregistrez un résultat pour chaque appel avant de clôturer.")
	if not isinstance(rapport, str) or len(rapport) > 2000:
		frappe.throw("Limitez le compte rendu à 2 000 caractères.")
	doc.rapport_visite = rapport.strip() or resume["texte"]
	doc.status = "Completed"
	doc.flags.prospection = _ACTION
	doc.flags.notifications = []
	doc.save(ignore_permissions=True)
	return dict(tache=doc.name, bilan=resume, rapport=doc.rapport_visite)
