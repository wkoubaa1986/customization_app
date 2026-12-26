"""Périmètre des fiches publiées et coexistence avec les anciennes copies Articles."""

import json

import frappe

from . import catalogue, plan

INTERRUPTEUR = "articles_fiches_directes"
DOSSIER, DOCUMENT = "Dossier Produit", "Document Produit"
LECTURES = frozenset({
    "suivre_lot_fiches",
    "articles_sans_fiche_technique", "documents_produit", "dossier_redaction", "diagnostiquer_fiche", "voir_media_fiche",
    "formats_fiche", "lire_document_produit", "gabarit_fiche_une_page", "essayer_fiche_une_page",
    "apercu_fiche", "telecharger_document_produit", "suivre_documents_produit",
})
ECRITURES = frozenset({
    "actualiser_fiche", "synchroniser_variantes", "valider_fiches_lot", "regenerer_pdf_lot",
    "enregistrer_format_fiche", "preparer_dossier_produit", "enregistrer_fiches", "corriger_document_produit",
    "lancer_document_produit", "generer_fiches_techniques", "valider_fiches", "confirmer_fiche",
})


def actif():
    conf = frappe.conf or {}
    return not conf.get("articles_session_id") and conf.get(INTERRUPTEUR) in (True, "1")


def direct(nom):
    return (nom in LECTURES or nom in ECRITURES) and actif()


def copie_fermee():
    """Consulter le réglage courant du coordinateur, y compris pour une copie antérieure à l’activation."""
    from .provision import site_config
    from .worker import bench

    site = (frappe.conf or {}).get("articles_session_coordinator")
    return bool(site and site_config(bench(), site).get(INTERRUPTEUR) in (True, "1"))


def perimetre(changements):
    """Ne pas envoyer sur la source le contenu privé de travaux non publiés."""
    articles, dossiers, documents, creations = set(), set(), set(), []
    for r in changements.get("renames", []):
        articles.update((r["old"], r["new"]))
    for u in plan.units(changements):
        articles.update((u["article"], u.get("article_source")))
    for op in changements.get("operations", []):
        dt, nom = op["doctype"], op["name"]
        champs = op.get("after") or op.get("before") or op.get("attachment") or {}
        if dt in (DOSSIER, DOCUMENT) and op["action"] == "create":
            creations.append([dt, nom])
        if dt == "File":
            dt, nom = champs.get("attached_to_doctype"), champs.get("attached_to_name")
        if dt == DOSSIER:
            dossiers.add(nom)
            articles.add(champs.get("article"))
        elif dt == DOCUMENT:
            documents.add(nom)
            dossiers.add(champs.get("dossier"))
        elif dt == "Item":
            articles.add(nom)
            articles.add(champs.get("variant_of"))
    return dict(articles=sorted(articles - {None}), dossiers=sorted(dossiers - {None}),
                documents=sorted(documents - {None}), creations=creations)


def dans_copie():
    """Sous le verrou de la copie. Ne pas figer la session ni recalculer tous les tarifs pour une fiche."""
    from . import runner, unites

    base = json.loads((runner.directory() / "base.json").read_text())["documents"]
    operations = []
    for dt in ("Item", DOSSIER, DOCUMENT, "File"):
        if dt not in base:
            continue
        filtres = {}
        if dt == "Item":
            # Les renommages et conversions ont aussi un journal distinct, même sans mise à jour de modified.
            filtres["modified"] = [">=", frappe.conf.articles_session_snapshot_at]
        if dt == "File":
            # Une seule lecture pour la galerie entière, sans ouvrir de fichier.
            filtres.update(attached_to_doctype=["in", catalogue.PIECES], is_folder=0)
            for f in frappe.get_all(dt, filters=filtres, fields=sorted(catalogue.FILE_FIELDS | {"name"}),
                                    limit_page_length=0):
                if base[dt].get(f.name) != f:
                    operations.append(dict(doctype=dt, name=f.name, after=f, action="update"))
            continue
        if dt == DOSSIER and frappe.db.exists(dt, {"etat_traitement": ["in", ["En attente", "En cours"]]}):
            raise ValueError("Attendre la fin du traitement des documents dans la copie.")
        for nom in frappe.get_all(dt, filters=filtres, pluck="name", limit_page_length=0):
            ancien = base[dt].get(nom)
            courant = catalogue.document(frappe.get_doc(dt, nom))
            if ancien != courant:
                operations.append(dict(doctype=dt, name=nom, after=courant, action="update" if ancien else "create"))
    evenements = [dict(old=r.ancien_code, new=r.nouveau_code) for r in frappe.get_all(
        "Renommage Session Articles", fields=["ancien_code", "nouveau_code"])]
    unites_modifiees = [e["unite"] for e in unites.entries(unites.copy_state())]
    return perimetre(dict(operations=operations, renames=evenements, unites=unites_modifiees))


def sessions_actives():
    from . import service, worker

    actives = frappe.get_all(service.DT, filters={"site_source": service.config()["source_site"],
        "etat": ["not in", sorted(service.TERMINES)]}, fields=["name", "site_session", "etat", "review_json"],
        limit_page_length=0)
    resultats = {}
    for session in actives:
        try:
            if session.site_session:
                resultats[session.name] = worker.session_rpc(session, "fiche_changes")
            elif session.review_json:
                # L'annulation est une revue sans copie. Elle peut encore cibler la même version.
                resultats[session.name] = perimetre(json.loads(session.review_json)["plan"])
            elif session.etat not in ("Preparation", "Erreur"):
                raise ValueError("Revue manquante.")
        except Exception as exc:
            raise frappe.ValidationError(f"Vérification de la session {session.name} impossible. "
                                         "Attendez la fin de ses traitements puis réessayez.") from exc
    return resultats


def _cibles(nom, args):
    from aquaworld_ia.documents_produit import contexte as C, service as api
    from customization_app.assistant_documents_produit import _liste

    for cle in ("dossier", "document"):
        if cle in args and (not isinstance(args[cle], str) or not args[cle].strip()):
            raise ValueError("Identifiant de document invalide.")
    if nom == "generer_fiches_techniques":
        codes = _liste(args.get("codes"))
    elif nom in ("valider_fiches_lot", "regenerer_pdf_lot"):
        from aquaworld_ia.documents_produit.lots_fiches import dossier_documents

        codes = [api.dossier(dossier_documents(args["documents"]), "write").article
                 if "documents" in args else args.get("code")]
    elif nom in ("preparer_dossier_produit", "enregistrer_fiches", "synchroniser_variantes") or (
            nom == "actualiser_fiche" and "document" not in args):
        codes = [args.get("code")]
    elif nom == "lancer_document_produit":
        codes = [api.dossier(args.get("dossier"), "write").article]
    elif nom in ("corriger_document_produit", "valider_fiches", "confirmer_fiche", "actualiser_fiche"):
        v = api.document(args.get("document"), "write")
        codes = [api.dossier(v.dossier, "write").article]
    elif nom == "enregistrer_format_fiche":
        return set(), set()
    else:
        raise frappe.PermissionError()
    parents = set()
    for code in codes:
        if not isinstance(code, str) or not code.strip():
            raise ValueError("Indiquez le code d’un article déjà publié.")
        try:
            a = C.article_lisible(code)
        except frappe.DoesNotExistError:
            raise ValueError("Article absent de la source. Publiez d’abord l’article après revue humaine.") from None
        parents.add(C.article_lisible(a.variant_of).name if a.variant_of else a.name)
    dossiers = frappe.get_all(DOSSIER, filters={"article": ["in", sorted(parents)]}, pluck="name")
    variantes = frappe.get_all("Item", filters={"variant_of": ["in", sorted(parents)]}, pluck="name")
    return parents.union(variantes), set(dossiers)


def verifier_sessions(nom, args, sessions):
    from .publication import _serie_produit

    articles, dossiers = _cibles(nom, args)
    if not articles:
        return
    for identifiant, zone in sessions.items():
        touches = set(zone["dossiers"])
        if zone["documents"]:
            touches.update(frappe.get_all(DOCUMENT, filters={"name": ["in", zone["documents"]]}, pluck="dossier"))
        if articles.intersection(zone["articles"]) or dossiers.intersection(touches):
            raise ValueError(f"La session {identifiant} modifie déjà ce dossier ou ses articles. "
                             "Terminez sa publication après revue humaine ou faites retirer le changement "
                             "avec accord, puis relisez dossier_redaction.")
    # Une ancienne copie peut avoir créé des numéros identiques pour un autre produit.
    # GREATEST ne consomme aucun numéro supplémentaire. Le verrou de série tient jusqu'au commit.
    for dt, numero in sorted({tuple(c) for zone in sessions.values() for c in zone["creations"]}):
        if dt in (DOSSIER, DOCUMENT):
            _serie_produit(dt, numero)
    # La publication et l'annulation prennent ces mêmes lignes en écriture. Plusieurs lots de variantes
    # peuvent les lire ensemble. Les mises à jour ultérieures sont détectées par les empreintes métier.
    frappe.db.sql("select name from tabItem where name in %s order by name lock in share mode",
                  (tuple(sorted(articles)),))


def dossiers_plus_recents(documents, depuis):
    """Limiter le contrôle aux dossiers réellement liés au reçu de publication."""
    codes = set(documents.get("Item", {}))
    codes.update(item["variant_of"] for item in documents.get("Item", {}).values() if item.get("variant_of"))
    dossiers = set(documents.get(DOSSIER, {}))
    dossiers.update(v["dossier"] for v in documents.get(DOCUMENT, {}).values())
    if codes:
        dossiers.update(frappe.get_all(DOSSIER, filters={"article": ["in", sorted(codes)]}, pluck="name"))
    if not dossiers:
        return []
    recents = set()
    for dt, champ in ((DOSSIER, "name"), (DOCUMENT, "dossier")):
        recents.update(frappe.get_all(dt, filters={champ: ["in", sorted(dossiers)], "modified": [">", depuis]},
                                      pluck=champ))
    return sorted(recents)


def accord_ia(nom, arguments):
    from customization_app.assistant_documents_produit import _accord_ia, OUTILS_LOTS

    if nom in OUTILS_LOTS:
        _accord_ia(nom, arguments.get("ia_du_site"))
    if nom in ("lancer_document_produit", "generer_fiches_techniques"):
        action = "fiche" if nom == "generer_fiches_techniques" else arguments.get("action")
        _accord_ia(action, arguments.get("ia_du_site"))


def modification(nom, arguments):
    appliquer = arguments.get("appliquer", 0)
    if type(appliquer) is not int or appliquer not in (0, 1):
        raise ValueError("appliquer doit valoir 0 ou 1.")
    return nom == "valider_fiches" or bool(appliquer)


def ecrire(args):
    """Entrée du processus source. Ne jamais se fier au drapeau writing du coordinateur."""
    from customization_app import assistant_documents_produit as F, mcp_chatgpt as transport
    from . import sandbox

    nom = args.get("tool")
    spec = F.OUTILS.get(nom) or F.OUTILS_DIRECTS.get(nom)
    if not actif() or sandbox.active() or nom not in ECRITURES or not spec or spec[2] is not True:
        raise frappe.PermissionError("Écriture directe de fiche désactivée ou outil non autorisé.")
    arguments, user = args["arguments"], args["user"]
    if "session" in arguments or "session" in args or not user or user == "Guest" or not frappe.db.get_value(
            "User", user, "enabled"):
        raise frappe.PermissionError("Écriture directe de fiche refusée.")
    frappe.set_user(user)
    frappe.only_for(("Assistant Articles", "Item Manager", "System Manager"))
    accord_ia(nom, arguments)
    action = arguments.get("action")
    if nom == "lancer_document_produit":
        if action in ("valider", "valider_variantes"):
            raise ValueError("Relisez apercu_fiche puis utilisez valider_fiches avec document et empreinte.")
        if action not in ("fiche", "photos", "variantes", "pdf", "traduire"):
            raise ValueError("Utilisez enregistrer_fiches pour les fiches techniques et les manuels.")
    if nom == "corriger_document_produit" or (nom == "lancer_document_produit" and action in ("pdf", "traduire")):
        document = arguments.get("document")
        if not isinstance(document, str) or not document:
            raise ValueError("Indiquez une version du document sur la source.")
        v = F._api().document(document, "write")
        if v.type_document not in (F.GENRE, F.MANUEL):
            raise ValueError("Type de document inconnu.")
        if nom == "corriger_document_produit" and v.type_document != arguments.get("type_document", F.GENRE):
            raise ValueError("Précisez le type_document à corriger.")
    if nom == "preparer_dossier_produit":
        valeurs = arguments.get("valeurs") or {}
        if isinstance(valeurs, str):
            valeurs = json.loads(valeurs)
        if not isinstance(valeurs, dict) or {"consignes", "consignes_variantes"} & valeurs.keys():
            raise ValueError("Seule l’entreprise fournit les consignes dans le dossier. Demandez sa confirmation écrite.")
    if modification(nom, arguments):
        if not isinstance(args.get("sessions_actives"), dict):
            raise frappe.PermissionError("Contrôle des sessions manquant.")
        verifier_sessions(nom, arguments, args["sessions_actives"])
    # L'envoi en file utilise les workers natifs du site, jamais le fournisseur configuré dans une copie.
    return transport.executer(getattr(F, nom), arguments)
