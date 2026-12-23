"""Depuis frappe-bench/sites, avec le Python du bench. Aucune écriture sur mysite.

Le provisionneur lit le DEV et désinfecte une copie neuve. Cette copie joue
ensuite les rôles du coordinateur et de la cible dans une transaction annulée.
La seconde copie (lot proposé, gel et fichiers) et la file sont simulées.
"""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe
import httpx
import pymupdf
import requests
from frappe.utils import now_datetime

from customization_app.assistant_editeur_articles import ErreurEdition
from customization_app.patches import validateur_sessions_articles
from customization_app.sessions_articles import plan, provision, publication, purge, service, unites, worker
from customization_app.tests.check_unite_meme_session_dev import SITE, SITES

AGENT = "articles.chatgpt@aquaworld.local"
VALIDATEUR = "validation-116@example.invalid"
TEMOIN = "temoin-116@example.invalid"


@contextmanager
def copie_dev():
    if not __debug__ or Path.cwd().resolve() != SITES or worker.bench() != SITES.parent:
        raise ValueError("Lancer sans -O depuis frappe-bench/sites dans le DEV Aqua World.")
    source = provision.site_config(SITES.parent, SITE)
    local = source["articles_sessions"]
    assert source.get("developer_mode") and not source.get("articles_session_id")
    assert local["source_site"] == SITE and not local.get("source_bench")
    cfg = dict(source_site=SITE, db_admin_file=local["db_admin_file"], url_template="http://{site}:8000")
    admin = provision.lire_admin(cfg)
    assert admin["host"] == source["db_host"] and admin["host"] in {"mariadb", "db", "localhost", "127.0.0.1"}
    assert int(admin.get("port", 3306)) == int(source.get("db_port", 3306))
    session = "AS-" + secrets.token_hex(12)
    site = provision.nom_site(session, cfg)
    doc = SimpleNamespace(name=session, site_session=site, site_source=SITE, owner="Administrator")
    path = purge.cible(doc, SITES, SITE, SITE)
    assert not path.exists()
    try:
        # Pas de connexion Frappe au site de référence ni de session inscrite sur celui-ci.
        with patch.object(frappe.local, "site", SITE, create=True):
            copie, _ = provision.create(doc, cfg)
        assert copie == site
        db, marqueur = purge.verifier_marqueur(doc, path, admin, SITE)
        assert marqueur and db != source["db_name"]
        frappe.init(site=site, sites_path=str(SITES))
        try:
            assert frappe.local.site == site and frappe.conf.db_name == db
            assert frappe.conf.articles_session_id == session and frappe.conf.disable_scheduler
            frappe.connect()
            assert frappe.db.sql("SELECT DATABASE()")[0][0] == db
            # Le marqueur du site reste intact sur disque. Uniquement dans ce processus.
            frappe.conf.articles_session_id = None
            frappe.conf.articles_sessions = dict(cfg, enabled=True, source_site=site, max_sessions_per_user=1)
            frappe.conf.articles_sessions_publication_enabled = True
            frappe.flags.in_test = False  # only_for est neutralisé par in_test.
            frappe.flags.mute_emails = True
            with patch.object(frappe, "enqueue"), patch.object(frappe, "sendmail"), \
                    patch.object(requests.Session, "send", side_effect=AssertionError("HTTP interdit")), \
                    patch.object(httpx.Client, "send", side_effect=AssertionError("HTTP interdit")), \
                    patch.object(frappe.local.db, "commit"):
                yield
        finally:
            if getattr(frappe.local, "db", None):
                frappe.db.rollback()
            frappe.destroy()
    finally:
        if path.exists():
            # La purge vérifie aussi la preuve de propriété dans la base avant toute suppression.
            with TemporaryDirectory() as intents, patch.object(service, "save"), patch.object(frappe, "db", Mock()):
                purge.supprimer_copie(doc, cfg, SITES, SITE, Path(intents), {source["db_name"]})
            assert not path.exists()


def utilisateur(nom, *roles):
    # Comptes jetables sans mot de passe, sans notification ni modification des DocPerm.
    if not frappe.db.exists("User", nom):
        frappe.get_doc(dict(doctype="User", name=nom, email=nom, first_name="Recette",
                            enabled=1, user_type="System User")).db_insert()
    else:
        assert nom == AGENT
        frappe.db.set_value("User", nom, "enabled", 1)
    for role in roles:
        lien = dict(parenttype="User", parent=nom, parentfield="roles", role=role)
        if not frappe.db.exists("Has Role", lien):
            frappe.get_doc(dict(doctype="Has Role", **lien)).db_insert()
    frappe.cache.hdel("roles", nom)


def refuse(action, *args):
    try:
        action(*args)
    except frappe.PermissionError:
        return
    raise AssertionError("Accès indu à " + action.__name__)


def lot(dossier_copie):
    suffixe = secrets.token_hex(5)
    code = "TEST-116-" + suffixe
    article = frappe.get_doc(dict(doctype="Item", item_code=code, item_name="Article de recette",
                                  description="Initiale", stock_uom="Kg", item_group="Coudes",
                                  is_stock_item=0, custom_sync_avec_woocommerce=0,
                                  taxes=[dict(item_tax_template="TVA 19% - A&S")])).insert()
    liste = frappe.db.get_value("Price List", {"enabled": 1, "selling": 1}, "name")
    prix = frappe.get_doc(dict(doctype="Item Price", item_code=code, price_list=liste, uom="Kg",
                               price_list_rate=12)).insert()
    # Deux photos déjà rattachées, appartenant à un tiers. La deuxième devient la principale.
    images = []
    for i in range(2):
        nom = f"{code}-{i}.png"
        chemin = Path(frappe.get_site_path("public", "files", nom))
        pix = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 4, 4), False)
        pix.clear_with(60 + 90 * i)
        chemin.write_bytes(pix.tobytes("png"))
        photo = frappe.get_doc(dict(doctype="File", file_name=nom, file_url="/files/" + nom, is_private=0,
                                    attached_to_doctype="Item", attached_to_name=code,
                                    attached_to_field="" if i else "image"))
        publication._prepare_attachment(photo)
        images.append(photo.insert())
    article.reload()
    article.image = images[0].file_url
    article.save()
    cibles = dict(links={"Document Produit": {}}, renames=[],
                  operations=[dict(doctype=d.doctype, name=d.name) for d in (article, prix, images[1])])
    base = publication._live(cibles)
    apres = deepcopy(base)
    docs = apres["documents"]
    docs["Item"][code].update(description="Relue", image=images[1].file_url, disabled=1)
    docs["Item Price"][prix.name]["price_list_rate"] = 15
    docs["File"][images[1].name]["attached_to_field"] = "image"
    dossier, version = "D-116-" + suffixe, "V-116-" + suffixe
    docs["Dossier Produit"][dossier] = dict(article=code, titre=article.item_name)
    pdf = "/private/files/" + code + ".pdf"
    docs["Document Produit"][version] = dict(
        dossier=dossier, type_document="Fiche technique", titre="Essai", statut="Brouillon", numero=1,
        langue="fr", pdf=pdf, contenu_json=plan.canonical({"titre": "Essai"}),
        contexte_json=plan.canonical({"article": {"name": code}}))
    docs["File"]["F-116-" + suffixe] = dict(file_name=code + ".pdf", file_url=pdf, is_private=1,
                                             attached_to_doctype="Document Produit", attached_to_name=version,
                                             attached_to_field="pdf")
    with pymupdf.open() as document:
        document.new_page()
        contenu = document.tobytes()
    fichiers = []
    for url, data in [(pdf, contenu), (images[1].file_url, chemin.read_bytes())]:
        cible = dossier_copie / ("" if url.startswith("/private/") else "public") / url.lstrip("/")
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(data)
        fichiers.append(dict(url=url, size=len(data), sha256=hashlib.sha256(data).hexdigest()))
    changements = plan.build(base, apres)
    demande = unites.conversion.request(code, "Sac-25 Kg", 1, "Recette de validation.")
    unite, _, _ = unites.prepare(demande)
    assert not unite["refus"]
    changements["unites"] = [unite]
    return dict(plan=changements, files=fichiers), article, prix, images, dossier, version, pdf, contenu


def publier(revue):
    ident, empreinte = revue["session"], revue["review_hash"]
    assert service.approuver(ident, empreinte)["valide_par"] == VALIDATEUR
    assert service.publier_session_articles(ident, empreinte)["etat"] == "Publication"
    worker.publier(ident)
    etat = service.voir_session_articles(ident)
    assert etat["etat"] == "Publiee", etat["message"]
    assert etat["publication"]["valide_par"] == VALIDATEUR
    assert frappe.db.get_value(publication.RECEIPT, ident, ["approved_by", "modified_by"]) == (VALIDATEUR, VALIDATEUR)


def verifier(racine):
    frappe.set_user("Administrator")
    validateur_sessions_articles.execute()
    validateur_sessions_articles.execute()
    utilisateur(TEMOIN, "Item Manager")
    utilisateur(VALIDATEUR, "Item Manager", service.VALIDATEUR)
    utilisateur(AGENT, "Assistant Articles", service.VALIDATEUR)
    frappe.set_user(AGENT)
    ident = service.ouvrir_session_articles("Recette validateur")["session"]
    doc = service.load(ident)
    assert doc.owner == AGENT and doc.membres == "[]"
    site = provision.nom_site(ident, {})
    service.save(doc, etat="Ouverte", site_session=site, snapshot_at=now_datetime())
    try:
        service.ouvrir_session_articles()
    except ErreurEdition as exc:
        assert exc.mcp_detail["error_code"] == "ACTIVE_SESSION_LIMIT"
        assert exc.mcp_detail["sessions_actives"][0]["session"] == ident
    else:
        raise AssertionError("Plafond non appliqué.")
    frappe.set_user("Administrator")
    depot = racine / "sites" / site
    provision.write_json(depot / "site_config.json", {"articles_session_id": ident})
    lot_initial, article, prix, images, dossier, version, pdf, contenu = lot(depot)

    def copie(session, operation, **args):
        assert session.name == ident
        if operation == "review":
            return deepcopy(lot_initial)
        assert operation == "freeze" and args["review_hash"] == session.review_hash

    def source(operation, **args):
        assert frappe.local.site == doc.site_source != SITE
        if operation == "publish":
            return publication.publish(args)
        assert operation == "inverse_review"
        return publication.inverse_review(**args)

    with patch.object(worker, "session_rpc", copie), patch.object(worker, "source_rpc", source), \
            patch.object(worker, "bench", return_value=racine):
        frappe.set_user(AGENT)
        revue = service.preparer_revue_articles(ident)
        refuse(service.approuver, ident, revue["review_hash"])
        refuse(publication._validator, AGENT)
        frappe.set_user(TEMOIN)
        assert not any(d["session"] == ident for d in service.mes_sessions_articles())
        for action in (service.voir_session_articles, service.ouvrir_dev, service.reprendre_session_articles,
                       service.abandonner_session_articles, service.preparer_annulation_publication):
            refuse(action, ident)
        refuse(service.selectionner, ident, revue["review_hash"], [])
        refuse(service.approuver, ident, revue["review_hash"])
        refuse(service.publier_session_articles, ident, revue["review_hash"])
        refuse(publication._validator, TEMOIN)
        frappe.set_user(VALIDATEUR)
        assert "System Manager" not in frappe.get_roles()
        assert any(d["session"] == ident for d in service.mes_sessions_articles())
        refuse(purge.maintenant, ident)
        refuse(worker.recuperer_publications)
        droits = [(prix, "write"), (images[1], "write"), (frappe.new_doc("Dossier Produit"), "create"),
                  (frappe.new_doc("Document Produit"), "create")]
        def interdits():
            return [d.doctype for d, droit in droits if not d.has_permission(droit)]
        avant = interdits()
        print("Droits propres insuffisants pour", ", ".join(avant) or "aucun type testé")
        revue = service.voir_session_articles(ident)
        assert revue["peut_valider"] and not revue["peut_partager"]
        garder = [c["id"] for c in revue["changements"] if c.get("field") != "disabled"]
        revue = service.selectionner(ident, revue["review_hash"], garder)
        assert len(revue["revue"]["excluded"]) == 1
        publier(revue)
        code = article.name
        item = frappe.get_doc("Item", code)
        assert (item.description, item.stock_uom, item.image, item.disabled) == ("Relue", "Sac-25 Kg", images[1].file_url, 0)
        prix.reload()
        assert (prix.price_list_rate, prix.uom) == (15, "Sac-25 Kg")
        assert frappe.db.get_value("File", images[1].name, "attached_to_field") == "image"
        assert frappe.db.get_value("Document Produit", version, "pdf") == pdf
        assert Path(frappe.get_site_path(pdf.lstrip("/"))).read_bytes() == contenu
        for dt, nom in (("Item", code), ("Item Price", prix.name), ("File", images[1].name),
                        ("Document Produit", version), ("Dossier Produit", dossier)):
            assert frappe.db.get_value(dt, nom, "modified_by") == VALIDATEUR, dt
            assert frappe.db.exists("Comment", dict(reference_doctype=dt, reference_name=nom,
                                    owner=VALIDATEUR, content=["like", "%validée par " + VALIDATEUR + "%"])), dt
        assert interdits() == avant
        inverse = service.preparer_annulation_publication(ident)
        assert not inverse["revue"]["obstacles"]
        publier(inverse)
        item.reload()
        prix.reload()
        assert (item.description, item.stock_uom, item.image) == ("Initiale", "Kg", images[0].file_url)
        assert (prix.price_list_rate, prix.uom) == (12, "Kg")
        assert not frappe.db.get_value("File", images[1].name, "attached_to_field")
        assert not frappe.db.exists("Document Produit", version) and not frappe.db.exists("Dossier Produit", dossier)
        assert not frappe.db.exists("File", {"file_url": pdf})
        assert interdits() == avant


if __name__ == "__main__":
    with copie_dev(), TemporaryDirectory() as racine:
        verifier(Path(racine))
    print("OK · droits, sélection, publication, traçabilité, fichiers, tarif, unité, annulation et nettoyage.")
