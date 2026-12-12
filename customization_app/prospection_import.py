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

MAX_LIGNES = 500
MAX_OCTETS = 2 * 1024 * 1024
COLONNES = {
	"nom": ("nom", "contact", "nom contact", "nom du contact", "nom complet", "nom et prenom", "nom prenom",
	        "prenom nom", "prospect", "client", "name"),
	"prenom": ("prenom", "first name"),
	"societe": ("societe", "entreprise", "raison sociale", "enseigne", "company"),
	"telephone": ("telephone", "tel", "tel 1", "telephone 1", "mobile", "gsm", "numero", "numero de telephone",
	              "n tel", "n telephone", "n de telephone", "telephone mobile", "tel mobile", "portable", "fixe", "phone", "whatsapp"),
	"ville": ("ville", "localite", "gouvernorat", "city"),
	"activite": ("activite", "secteur", "secteur d activite", "domaine", "metier"),
}


def numeros(*valeurs):
	"""Numéros tunisiens fixes ou mobiles, distincts dans l’ordre de la fiche puis des contacts."""
	out = {}
	for valeur in valeurs:
		for brut in re.split(r"[,;/|\n\r]+", str(valeur or "")):
			chiffres = re.sub(r"[\s.()\-]", "", brut)
			m = re.fullmatch(r"(?:(?:\+|00)?216)?([2-9][0-9]{7})", chiffres)
			if m:
				out[m[1]] = None
			elif re.fullmatch(r"(?:[2-9][0-9]{7}){2}", chiffres):
				out[chiffres[:8]] = out[chiffres[8:]] = None
	return list(out)


def _colonne(titre):
	texte = unicodedata.normalize("NFKD", str(titre or "")).encode("ascii", "ignore").decode()
	cle = re.sub("[^a-z0-9]+", " ", texte.lower()).strip()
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
		for champ, valeur in zip(champs, valeurs):
			if champ and valeur is not None and not ligne.get(champ):
				ligne[champ] = str(valeur).strip()
		if ligne.get("prenom"):
			ligne["nom"] = (ligne.pop("prenom") + " " + ligne.get("nom", "")).strip()
		out.append(ligne)
	return out


def _nettoyer(ligne):
	return {k: " ".join(str(ligne.get(k) or "").split()) for k in ("nom", "societe", "ville", "activite")}


def preparer(clients, prospects, selection, saisie, fichier=None):
	"""Les identifiants choisis sont relus dans l’annuaire. Un numéro ambigu ne modifie aucune fiche."""
	entrees = [(f"Sélection · {i}", ref, None) for i, ref in enumerate(selection, 1)]
	entrees += [(f"Saisie · ligne {i}", None, l) for i, l in enumerate(saisie, 1)]
	if fichier:
		entrees += [(l["source"], None, l) for l in lire_excel(fichier)]
	if not 1 <= len(entrees) <= MAX_LIGNES:
		raise ValueError(f"Choisissez entre 1 et {MAX_LIGNES} personnes par liste.")

	index = defaultdict(set)
	for type_, fiches in (("client", clients), ("lead", prospects)):
		for nom, fiche in fiches.items():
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
		tel = numeros_ligne[0]
		if ref is None and len(numeros_ligne) > 1:
			refuser("Indiquez un seul téléphone par prospect.")
			continue
		if ref is None or type_ == "lead":
			# Un Lead peut avoir un fixe et un mobile. Vérifier les deux avant de le rappeler.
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
		if fiche.get("exclu"):
			refuser("Fiche désactivée, convertie ou à ne pas contacter.")
			continue
		# Deux clients cochés explicitement peuvent partager un standard. Ne perdre aucune des
		# deux fiches, mais jamais déduire laquelle rappeler depuis un numéro Excel ambigu.
		if (nom and (type_, nom) in vus) or (ref is None and tel in appeles):
			refuser("Doublon dans cette liste.")
			continue
		donnees = _nettoyer(fiche)
		maj = {}
		if saisie is not None and type_ == "lead":
			maj = {k: v for k, v in _nettoyer(saisie).items() if v}
			donnees.update(maj)
		if not donnees["nom"] and not donnees["societe"]:
			refuser("Ajoutez le nom ou la société.")
			continue
		if any(len(v) > 140 for v in donnees.values()):
			refuser("Champ trop long (140 caractères maximum).")
			continue
		telephones = fiche.get("numeros") or [tel]
		action = "Client" if type_ == "client" else (
			"Nouveau prospect" if not nom else "Prospect à mettre à jour" if maj else "Prospect")
		lignes.append(dict(donnees, source=source, client=nom if type_ == "client" else None,
		                   lead=nom if type_ == "lead" else None, telephones="\n".join(telephones),
		                   contacts=fiche.get("contacts", ""), action=action, maj=maj))
		vus.add((type_, nom))
		appeles.update(telephones)
	bilan = {"lignes": lignes, "refuses": refuses}
	bilan["empreinte"] = hashlib.sha256(json.dumps(bilan, sort_keys=True).encode()).hexdigest()
	return bilan
