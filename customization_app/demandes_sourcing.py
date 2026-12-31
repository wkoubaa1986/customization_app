"""Listes d'achat envoyées depuis la caisse et devis reçus par Hedi."""
import hashlib
import math
from pathlib import PurePosixPath

import frappe
from frappe.utils import flt, now_datetime

from customization_app.pilotage_fournisseurs import _achats, _fournisseurs, photos_articles
from customization_app.pilotage_stock import _access
from customization_app.sous_traitant import CHAMP_FLAG
from customization_app.zones_magasin import _societe

DEMANDE = "Demande Sourcing"
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".heic", ".heif", ".bmp", ".tif", ".tiff"}


def _peut_deposer():
    """Le poste, pas la personne : le magasinier en titre du réglage « responsable magasin »."""
    from customization_app.sorties_magasin import magasinier_en_titre
    return frappe.session.user == "Administrator" or frappe.session.user == magasinier_en_titre()


def _identite():
    if frappe.session.user == "Administrator":
        return frappe.session.user
    personne = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"},
                                   ["employee_name", CHAMP_FLAG], as_dict=True)
    if not personne or personne.get(CHAMP_FLAG):
        frappe.throw("La demande d’achat est réservée aux employés internes.", frappe.PermissionError)
    return personne.employee_name


def _piece(url, extensions, demande):
    # Le téléversement Desk précède la création de la demande. Seul son auteur
    # peut l'y rattacher. Le verrou protège aussi deux demandes simultanées.
    if not isinstance(url, str) or not url.startswith("/private/files/") or PurePosixPath(url).suffix.lower() not in extensions:
        frappe.throw("Joignez un fichier privé dans le format indiqué.")
    noms = frappe.get_all("File", filters={"file_url": url, "owner": frappe.session.user,
                                          "is_private": 1, "is_folder": 0}, pluck="name", order_by="creation desc")
    for nom in noms:
        fichier = frappe.get_doc("File", nom, for_update=True)
        if fichier.file_url != url or not fichier.is_private or fichier.owner != frappe.session.user:
            continue
        if not fichier.attached_to_doctype or (fichier.attached_to_doctype == DEMANDE and fichier.attached_to_name == demande):
            return fichier
    frappe.throw("Ce fichier doit être téléversé par vous pour cette demande.", frappe.PermissionError)


def _rattacher(fichier, demande):
    if not fichier.attached_to_doctype:
        fichier.attached_to_doctype = DEMANDE
        fichier.attached_to_name = demande
        fichier.save(ignore_permissions=True)


@frappe.whitelist()
def rechercher_catalogue(texte: str):
    """Références actives lisibles par le demandeur, avec les correspondances exactes en tête."""
    _identite()
    terme = texte.strip()
    if not terme:
        return []
    champs = ["name", "item_name", "stock_uom"]

    def chercher(operateur, valeur):
        return frappe.get_list("Item", fields=champs, filters={"disabled": 0},
                               or_filters={"name": [operateur, valeur], "item_name": [operateur, valeur]},
                               order_by="item_name, name", limit_page_length=12)

    exacts = chercher("=", terme)
    motif = terme.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    proches = chercher("like", "%" + motif + "%")
    codes_exacts = {item.name for item in exacts}
    resultats = (exacts + [item for item in proches if item.name not in codes_exacts])[:12]
    images = photos_articles(item.name for item in resultats)
    for item in resultats:
        item.update(images.get(item.name, {}))
    return resultats


@frappe.whitelist(methods=["POST"])
def envoyer(articles: list | str, identifiant: str):
    personne = _identite()
    articles = frappe.parse_json(articles)
    if not isinstance(articles, list) or not articles or not identifiant or len(identifiant) > 140:
        frappe.throw("Ajoutez au moins un article à la demande.")
    cle = hashlib.sha256((frappe.session.user + "/" + identifiant).encode()).hexdigest()
    frappe.db.get_value("User", frappe.session.user, "name", for_update=True)
    precedent = frappe.db.get_value(DEMANDE, {"cle_envoi": cle}, "name", for_update=True)
    if precedent:
        return precedent
    doc = frappe.new_doc(DEMANDE)
    doc.update({"demandeur": personne, "statut": "À sourcer", "cle_envoi": cle})
    fichiers = {}
    for ligne in articles:
        if not isinstance(ligne, dict):
            frappe.throw("Ligne article invalide.")
        quantite = flt(ligne.get("quantite"), 6)
        if not math.isfinite(quantite) or quantite <= 0:
            frappe.throw("La quantité de chaque article doit être supérieure à zéro.")
        code = (ligne.get("article") or "").strip()
        description = (ligne.get("description_technique") or "").strip()
        photo = marque = None
        if code:
            article = frappe.get_list("Item", filters={"name": code, "disabled": 0}, fields=["item_name", "stock_uom"], limit=1)
            if not article:
                frappe.throw("Choisissez un article actif du catalogue.")
            designation, unite = article[0].item_name, article[0].stock_uom
        else:
            designation = (ligne.get("designation") or "").strip()
            unite = (ligne.get("unite") or "").strip()
            marque = (ligne.get("marque") or "").strip() or None
            if not designation or not description or not unite:
                frappe.throw("Renseignez le nom, la description technique et l’unité du nouvel article.")
            photo = ligne.get("photo")
            if photo not in fichiers:
                fichiers[photo] = _piece(photo, IMAGES, None)
        doc.append("articles", dict(article=code or None, designation=designation, description_technique=description,
                                    photo=photo, marque=marque, quantite=quantite, unite=unite))
    doc.insert(ignore_permissions=True)
    for fichier in fichiers.values():
        _rattacher(fichier, doc.name)
    return doc.name


@frappe.whitelist()
def lister(pilotage: int = 0):
    if pilotage:
        _access()
        filtres = {}
    else:
        _identite()
        filtres = {"owner": frappe.session.user}
    demandes = frappe.get_list(DEMANDE, filters=filtres, fields=["name", "creation", "demandeur", "statut"],
                               order_by="creation desc", limit_page_length=0)
    par_nom = {d.name: d for d in demandes}
    for d in demandes:
        d.articles = []
    if demandes:
        for ligne in frappe.get_all("Article Demande Sourcing", filters={"parent": ["in", list(par_nom)], "parenttype": DEMANDE},
                                    fields=["parent", "designation"], order_by="parent, idx"):
            par_nom[ligne.parent].articles.append(ligne.designation)
    return demandes


def _suggestions(articles):
    """Fournisseurs locaux visibles, classés selon le lien le plus précis avec chaque ligne."""
    resultat = {a.name: [] for a in articles}
    if not frappe.has_permission("Supplier", "read") or not frappe.has_permission("Item", "read"):
        return resultat
    noms = {s.name: s.supplier_name or s.name for s in _fournisseurs() if not s.disabled}
    if not noms:
        return resultat
    champs = ["name", "item_name", "item_group", "variant_of", "brand"]
    codes = [a.article for a in articles if a.article]
    fiches = {i.name: i for i in frappe.get_list("Item", filters={"name": ["in", codes]}, fields=champs,
                                                  limit_page_length=0)} if codes else {}
    rattaches = frappe.get_all("Item Supplier", filters={"parenttype": "Item", "parentfield": "supplier_items",
                                "parent": ["in", list(fiches)], "supplier": ["in", list(noms)]},
                                fields=["parent", "supplier"]) if fiches else []
    groupes = {i.item_group for i in fiches.values() if i.item_group}
    familles = set(frappe.get_all("Item Group", filters={"name": ["in", list(groupes)], "is_group": 0},
                                  pluck="name")) if groupes else set()
    marques = {a.marque for a in articles if a.marque} | {i.brand for i in fiches.values() if i.brand}
    modeles = {i.variant_of or i.name for i in fiches.values()}
    designations = {a.designation for a in articles if not a.article}
    criteres = {champ: ["in", list(valeurs)] for champ, valeurs in (
        ("name", modeles | fiches.keys() | designations), ("variant_of", modeles), ("item_group", familles),
        ("brand", marques), ("item_name", designations)) if valeurs}
    proches = frappe.get_list("Item", or_filters=criteres, fields=champs, limit_page_length=0) if criteres else []
    catalogue = {i.name: i for i in proches}
    achats = _achats(_societe(), list(noms), list(catalogue)) if frappe.has_permission("Purchase Invoice", "read") else []
    for a in articles:
        fiche = fiches.get(a.article)
        if a.article and not fiche:
            continue
        candidats = {r.supplier: (0, 0, "Référencé sur la fiche article", None)
                     for r in rattaches if r.parent == a.article}
        marque = (fiche.brand if fiche else a.marque) or ""
        for achat in achats:
            if achat.quantite_achetee <= 0:
                continue
            i = catalogue[achat.code]
            if fiche and i.name == fiche.name:
                rang, motif = 1, "A déjà fourni cet article"
            elif fiche and (i.variant_of or i.name) == (fiche.variant_of or fiche.name):
                rang, motif = 2, "A fourni le même modèle · " + (fiche.variant_of or fiche.name)
            elif not fiche and a.designation.casefold() in (i.name.casefold(), i.item_name.casefold()):
                rang, motif = 2, "A fourni une référence de même désignation · " + i.name
            elif fiche and fiche.item_group in familles and i.item_group == fiche.item_group:
                rang, motif = 3, "A fourni un article de la famille « " + i.item_group + " »"
            elif marque and (i.brand or "").casefold() == marque.casefold():
                rang, motif = 4, "A fourni la marque " + i.brand
            else:
                continue
            candidat = (rang, -achat.jour.toordinal(), motif, achat.jour)
            if achat.supplier not in candidats or candidat[:2] < candidats[achat.supplier][:2]:
                candidats[achat.supplier] = candidat
        meilleurs = sorted(candidats, key=lambda s: (*candidats[s][:2], noms[s].casefold(), s))[:5]
        resultat[a.name] = [dict(id=s, nom=noms[s], motif=candidats[s][2], date=candidats[s][3]) for s in meilleurs]
    return resultat


@frappe.whitelist()
def detail(demande: str, pilotage: int = 0):
    if pilotage:
        _access()
    doc = frappe.get_doc(DEMANDE, demande)
    doc.check_permission("read")
    images = photos_articles(a.article for a in doc.articles)
    articles = [dict(id=a.name, article=a.article, designation=a.designation, marque=a.marque, description_technique=a.description_technique,
                     quantite=a.quantite, unite=a.unite, photo=a.photo or images.get(a.article, {}).get("image")) for a in doc.articles]
    devis = [dict(fournisseur=d.nom_fournisseur, piece=d.piece, date=d.depose_le,
                  lignes=d.articles_couverts.splitlines()) for d in doc.devis]
    retours = [dict(ligne=r.ligne, fournisseur=r.nom_fournisseur, texte=r.texte, date=r.creation)
               for r in doc.retours]
    if pilotage:
        suggestions = _suggestions(doc.articles)
        for a in articles:
            a["suggestions"] = suggestions[a["id"]]
    return dict(name=doc.name, demandeur=doc.demandeur, statut=doc.statut, articles=articles,
                devis=devis, retours=retours, peut_deposer=_peut_deposer())


def _demande_acheteur(demande):
    _access()
    if not _peut_deposer():
        frappe.throw("L’enregistrement des réponses fournisseurs est réservé au magasinier.", frappe.PermissionError)
    doc = frappe.get_doc(DEMANDE, demande, for_update=True)
    doc.check_permission("read")
    return doc


def _fournisseur_reponse(fournisseur, autre_fournisseur):
    fournisseur, nom = fournisseur.strip(), autre_fournisseur.strip()
    if bool(fournisseur) == bool(nom):
        frappe.throw("Choisissez un fournisseur du système ou saisissez son nom.")
    if fournisseur:
        candidats = frappe.get_list("Supplier", filters={"name": fournisseur, "disabled": 0}, pluck="supplier_name", limit=1)
        if not candidats:
            frappe.throw("Fournisseur introuvable ou désactivé.")
        nom = candidats[0]
    return fournisseur or None, nom


@frappe.whitelist(methods=["POST"])
def noter_retour(demande: str, ligne: str, texte: str, identifiant: str, fournisseur: str = "", autre_fournisseur: str = ""):
    doc = _demande_acheteur(demande)
    if ligne not in {a.name for a in doc.articles} or not texte.strip() or not identifiant or len(identifiant) > 140:
        frappe.throw("Choisissez une ligne de la demande et indiquez la réponse du fournisseur.")
    fournisseur, nom = _fournisseur_reponse(fournisseur, autre_fournisseur)
    if not any(r.identifiant == identifiant for r in doc.retours):
        doc.append("retours", dict(ligne=ligne, fournisseur=fournisseur, nom_fournisseur=nom,
                                   texte=texte.strip(), identifiant=identifiant,
                                   owner=frappe.session.user, creation=now_datetime()))
        doc.save(ignore_permissions=True)
    return doc.name


@frappe.whitelist(methods=["POST"])
def deposer_devis(demande: str, lignes: list | str, piece: str, fournisseur: str = "", autre_fournisseur: str = ""):
    doc = _demande_acheteur(demande)
    demandes = {a.name for a in doc.articles}
    lignes = frappe.parse_json(lignes)
    if not isinstance(lignes, list) or not all(isinstance(l, str) for l in lignes):
        frappe.throw("Sélection d’articles invalide.")
    selection = set(lignes)
    if not selection or not selection <= demandes:
        frappe.throw("Sélectionnez les articles de cette demande couverts par le devis.")
    fournisseur, nom = _fournisseur_reponse(fournisseur, autre_fournisseur)
    fichier = _piece(piece, IMAGES | {".pdf"}, doc.name)
    for devis in doc.devis:
        if devis.piece == piece and devis.fournisseur == (fournisseur or None) and devis.nom_fournisseur == nom:
            if set(devis.articles_couverts.splitlines()) == selection:
                return doc.name
            frappe.throw("Ce devis est déjà déposé pour ce fournisseur.")
    doc.append("devis", dict(fournisseur=fournisseur or None, nom_fournisseur=nom, piece=piece,
                             articles_couverts="\n".join(sorted(selection)), depose_le=now_datetime(), depose_par=frappe.session.user))
    couverts = {ligne for devis in doc.devis for ligne in devis.articles_couverts.splitlines()}
    doc.statut = "Devis reçus" if couverts == demandes else "Devis partiels"
    doc.save(ignore_permissions=True)
    _rattacher(fichier, doc.name)
    return doc.name
