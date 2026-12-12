"""Lecture sans écriture de la liste d’appels, aussi bien à l’aperçu qu’à la confirmation."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from io import BytesIO
from zipfile import ZipFile

from frappe.utils import EMAIL_MATCH_PATTERN, validate_email_address

MAX_LIGNES = 500
MAX_OCTETS = 2 * 1024 * 1024
COLONNES = {
	"nom": ("nom", "nom complet", "nom et prenom", "nom prenom", "prenom nom", "prospect", "name"),
	"contact": ("contact", "nom contact", "nom du contact", "personne a contacter"),
	"client": ("client", "nom de client", "nom du client", "nom client"),
	"prenom": ("prenom", "first name"),
	"societe": ("societe", "entreprise", "raison sociale", "enseigne", "company"),
	"telephone": ("telephone", "tel", "mobile", "gsm", "numero", "portable", "fixe", "phone", "whatsapp",
	              "telephone mobile", "tel mobile", "telephone fixe", "tel fixe"),
	"email": ("e mail", "email", "mail", "courriel", "adresse mail", "adresse e mail", "adresse email"),
	"adresse": ("adresse", "adresse postale", "adresse client", "adresse du client", "address"),
	"ville": ("ville", "localite", "gouvernorat", "city"),
	"activite": ("activite", "secteur", "secteur d activite", "domaine", "metier"),
	"groupe": ("groupe", "type"),
}
_NUMERO = r"(?:(?:\+|00)?216)?([2-9][0-9]{7})"


def numeros(*valeurs):
	"""Numéros tunisiens fixes ou mobiles, distincts dans l’ordre de la fiche puis des contacts."""
	out = {}
	for valeur in valeurs:
		for brut in re.split(r"[,;/|\n\r]+", str(valeur or "")):
			chiffres = re.sub(r"[\s.()\-]", "", brut)
			m = re.fullmatch(_NUMERO, chiffres)
			if m:
				out[m[1]] = None
			elif paire := re.fullmatch(_NUMERO + _NUMERO, chiffres):
				out[paire[1]] = out[paire[2]] = None
	return list(out)


def est_mobile(numero):
	return numero[0] in "2459"


def mobiles_d_abord(numeros):
	return sorted(dict.fromkeys(numeros), key=est_mobile, reverse=True)


def _colonne(titre):
	texte = unicodedata.normalize("NFKD", str(titre or "")).encode("ascii", "ignore").decode()
	cle = re.sub("[^a-z0-9]+", " ", texte.lower()).strip()
	telephone = re.sub(r"^(?:n|numero) (?:de )?", "", cle)
	if re.sub(r" *\d+$", "", telephone) in COLONNES["telephone"]:
		return "telephone"
	return next((k for k, alias in COLONNES.items() if cle in alias), None)


def lire_excel(fichier):
	"""Le classeur reste en mémoire. Aucun calcul de formule ni lecture de lien externe."""
	from openpyxl import load_workbook

	if not isinstance(fichier, str) or len(fichier) > 4 * (MAX_OCTETS + 2) // 3:
		raise ValueError("Le fichier Excel doit faire au plus 2 Mo.")
	try:
		flux = BytesIO(base64.b64decode(fichier, validate=True))
		with ZipFile(flux) as archive:
			if sum(f.file_size for f in archive.infolist()) > 16 * 1024 * 1024:
				raise ValueError
		classeur = load_workbook(flux, read_only=True, keep_links=False, data_only=True)
		try:
			feuille = classeur.worksheets[0]
			lignes = list(feuille.iter_rows(max_col=64, max_row=MAX_LIGNES + 2, values_only=True))
			trop_long = (feuille.max_row or 0) > MAX_LIGNES + 1 or len(lignes) > MAX_LIGNES + 1
		finally:
			classeur.close()
	except Exception as exc:
		raise ValueError("Classeur illisible ou trop volumineux. Utilisez un fichier .xlsx.") from exc
	if trop_long:
		raise ValueError(f"Limitez la première feuille à {MAX_LIGNES} lignes plus les en-têtes.")
	champs = [_colonne(v) for v in lignes[0]] if lignes else []
	if "telephone" not in champs:
		raise ValueError("La première ligne doit contenir une colonne Téléphone, Mobile ou GSM.")
	out = []
	for i, valeurs in enumerate(lignes[1:], 2):
		if not any(v is not None for v in valeurs):
			continue
		ligne = {"source": f"Excel · ligne {i}"}
		telephones = []
		for champ, valeur in zip(champs, valeurs):
			if not champ or valeur is None:
				continue
			texte = str(valeur).strip()
			if champ == "telephone":
				telephones.append(texte)
			elif texte and not ligne.get(champ):
				ligne[champ] = texte
		ligne["telephone"] = "\n".join(telephones)
		if "contact" in ligne:
			ligne["nom"] = ligne["contact"]
		if ligne.get("prenom"):
			ligne["nom"] = (ligne.pop("prenom") + " " + ligne.get("nom", "")).strip()
		if "client" in ligne:
			champ = "societe" if ligne.get("nom") else "nom"
			ligne.setdefault(champ, ligne.pop("client"))
		out.append(ligne)
	return out


def _nettoyer(ligne):
	return {k: " ".join(str(ligne.get(k) or "").split())
	        for k in ("nom", "societe", "ville", "activite", "email", "adresse")}


def _coordonnees(fiche, saisie, type_, telephones):
	"""Séparer les informations de la carte des champs à écrire sur le prospect."""
	donnees = _nettoyer(fiche)
	contacts = fiche.get("contacts", "")
	if saisie is None:
		return donnees, contacts, {}, ""
	apport = {k: v for k, v in _nettoyer(saisie).items() if v}
	avertissement = ""
	email = apport.get("email")
	if email and (len(email) > 140 or not EMAIL_MATCH_PATTERN.fullmatch(email) or validate_email_address(email) != email):
		del apport["email"]
		avertissement = "E-mail invalide ignoré."
	if type_ == "client":
		# La fiche client reste la référence. Un simple « Nom » dans Excel n’est pas un contact.
		donnees.update({k: v for k, v in apport.items() if k in ("email", "adresse")})
		if saisie.get("contact") or "source" not in saisie:
			if apport.get("nom") and apport["nom"] != donnees["nom"]:
				contacts = "\n".join(filter(None, (apport["nom"], contacts)))
		return donnees, contacts, {}, avertissement
	donnees.update(apport)
	maj = {k: v for k, v in apport.items() if k != "adresse"}
	if set(telephones).difference(fiche.get("numeros", [])):
		maj["telephones"] = telephones
	return donnees, contacts, maj, avertissement


def _classement(fiche, saisie, type_, defaut, etiquettes):
	"""La sélection garde son groupe. Une colonne inconnue ne déclenche jamais le défaut."""
	actuel = fiche.get("groupe") or ""
	if saisie is None:
		return actuel, ""
	valeur = str(saisie.get("groupe") or "").strip()
	choix = etiquettes.get(valeur.casefold()) if valeur else defaut
	if valeur and not choix:
		return actuel, "Groupe inconnu ignoré." if actuel else "Groupe inconnu. À classer pendant l’appel."
	if type_ == "client":
		return actuel, ""
	if choix and actuel and choix != actuel:
		return choix, f"Remplacera le groupe « {actuel} » du prospect."
	return choix or actuel, ""


def preparer(clients, prospects, selection, saisie, fichier=None, *, email_unique=True, groupe="", etiquettes=()):
	"""Les identifiants choisis sont relus dans l’annuaire. Un numéro ambigu ne modifie aucune fiche."""
	if groupe and groupe not in etiquettes:
		raise ValueError("Choisissez un groupe de prospect dans la liste.")
	par_nom = {e.casefold(): e for e in etiquettes}
	entrees = [(f"Sélection · {i}", ref, None) for i, ref in enumerate(selection, 1)]
	entrees += [(f"Saisie · ligne {i}", None, l) for i, l in enumerate(saisie, 1)]
	if fichier:
		entrees += [(l["source"], None, l) for l in lire_excel(fichier)]
	if not 1 <= len(entrees) <= MAX_LIGNES:
		raise ValueError(f"Choisissez entre 1 et {MAX_LIGNES} personnes par liste.")

	index, exclus = defaultdict(set), set()
	emails = {}
	if email_unique:
		emails = {p["email"].casefold(): nom for nom, p in prospects.items() if p.get("email")}
	for type_, fiches in (("client", clients), ("lead", prospects)):
		for nom, fiche in fiches.items():
			if fiche.get("exclu"):
				exclus.update(fiche["numeros"])
				continue
			for tel in fiche["numeros"]:
				index[tel].add((type_, nom))

	lignes, refuses, vus, appeles = [], [], set(), set()
	for source, ref, saisie in entrees:
		def refuser(motif):
			refuses.append({"source": source, "motif": motif})

		if ref is not None:
			type_, nom = ref
			fiche = (clients if type_ == "client" else prospects).get(nom)
			if not fiche:
				refuser("Fiche introuvable.")
				continue
			source = fiche["nom"] or nom
			numeros_ligne = fiche["numeros"]
		else:
			numeros_ligne = numeros(saisie.get("telephone"))
		if not numeros_ligne:
			refuser("Téléphone tunisien absent ou invalide.")
			continue
		if ref is None or type_ == "lead":
			matches = set().union(*(index[num] for num in numeros_ligne))
			connus = [n for typ, n in matches if typ == "client"]
			if len(connus) > 1 or (not connus and ref is None and len(matches) > 1):
				refuser("Numéro partagé entre plusieurs fiches. Sélectionnez la fiche voulue.")
				continue
			if connus:
				type_, nom = "client", connus[0]
			elif ref is None:
				type_, nom = next(iter(matches), ("lead", None))
			fiche = (clients if type_ == "client" else prospects).get(nom, {})
		# Une fiche exclue ne concurrence pas la fiche active, mais ne doit pas renaître en Lead.
		if fiche.get("exclu") or (not nom and not exclus.isdisjoint(numeros_ligne)):
			refuser("Fiche désactivée, convertie ou à ne pas contacter.")
			continue
		telephones = fiche.get("numeros", [])
		if saisie is not None:
			telephones = mobiles_d_abord([*numeros_ligne, *telephones])
		# Deux clients cochés explicitement peuvent partager un standard. Ne perdre aucune des
		# deux fiches, mais jamais déduire laquelle rappeler depuis un numéro Excel ambigu.
		if (nom and (type_, nom) in vus) or (ref is None and not appeles.isdisjoint(telephones)):
			refuser("Doublon dans cette liste.")
			continue
		donnees, contacts, maj, avertissement = _coordonnees(fiche, saisie, type_, telephones)
		if not donnees["nom"] and not donnees["societe"]:
			refuser("Ajoutez le nom ou la société.")
			continue
		if any(len(v) > 140 for k, v in donnees.items() if k != "adresse"):
			refuser("Champ trop long (140 caractères maximum).")
			continue
		# L’identité vient des téléphones. Une boîte commune ne fusionne pas deux personnes
		# et ne doit pas faire échouer tout le lot si le CRM impose l’unicité sur Lead.
		if email_unique and "email" in maj:
			email = maj["email"].casefold()
			if email in emails and (not nom or emails[email] != nom):
				del maj["email"]
				avertissement = "E-mail déjà utilisé par un autre prospect. Conservé sur cet appel uniquement."
			else:
				emails[email] = nom
		classement, remarque = _classement(fiche, saisie, type_, groupe, par_nom)
		if type_ == "lead" and classement and classement != fiche.get("groupe"):
			maj["groupe"] = classement
		avertissement = " ".join(filter(None, (avertissement, remarque)))
		action = "Client" if type_ == "client" else (
			"Nouveau prospect" if not nom else "Prospect à mettre à jour" if maj else "Prospect")
		lignes.append(dict(donnees, source=source, client=nom if type_ == "client" else None,
		                   lead=nom if type_ == "lead" else None, telephones="\n".join(telephones),
		                   contacts=contacts, groupe=classement, action=action, maj=maj, avertissement=avertissement))
		vus.add((type_, nom))
		appeles.update(telephones)
	bilan = {"lignes": lignes, "refuses": refuses}
	bilan["empreinte"] = hashlib.sha256(json.dumps(bilan, sort_keys=True).encode()).hexdigest()
	return bilan
