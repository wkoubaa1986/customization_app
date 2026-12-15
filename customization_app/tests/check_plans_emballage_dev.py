"""Recette n° 48, depuis frappe-bench avec ARTICLES_TEST_DB_ADMIN_FILE défini.

Le provisionneur crée une copie neuve de mysite.localhost. La source sert
uniquement à la lecture. La copie de recette est conservée, même en cas d'échec.
"""
import json
import os
from pathlib import Path
import secrets
from types import SimpleNamespace

import frappe
import pymupdf
from aquaworld_ia.emballage import aplats, mockup, studio
from aquaworld_ia.emballage.variantes import plan_du_design
from aquaworld_ia.ia import fichiers
from frappe.utils import cint

from customization_app.sessions_articles import provision, sandbox, worker
from customization_app.sessions_articles.copie_allegee import chemin_fichier


def verifier_design(doc, racine):
    galerie = studio.charger(doc.name, catalogues=0)["images"]
    for image in galerie:
        chemin = chemin_fichier(racine, image["file_url"])
        if chemin is None or not chemin.is_file():
            raise ValueError(f"{doc.name} : image de la galerie indisponible dans la copie.")
        with chemin.open("rb") as flux:
            assert flux.read(1), f"{doc.name} : image vide."

    if not doc.plan_a_plat:
        return 0, len(galerie)
    if chemin_fichier(racine, doc.plan_a_plat) is None:
        raise ValueError(f"{doc.name} : le plan doit être local à la copie.")
    contenu = fichiers.lire(doc.plan_a_plat)
    with pymupdf.open(stream=contenu, filetype="pdf") as pdf:
        assert pdf.is_pdf and pdf.page_count and not pdf[0].rect.is_empty, f"{doc.name} : plan PDF illisible."

    plan = plan_du_design(doc)
    codes = [f["code"] for f in plan["faces"] if f["code"] in mockup.FACES_VOLUME and f["w"] > 0 and f["h"] > 0]
    textures = mockup.faces_rendues(contenu, plan, codes=codes, dpi=100, max_pixels=1200)
    assert codes and [code for code, _ in textures] == codes, f"{doc.name} : textures manquantes."
    assert all(png.startswith(b"\x89PNG\r\n\x1a\n") for _, png in textures), f"{doc.name} : texture illisible."
    # Même lecture sur un design sans palette d'impression. Aucun jugement de conformité.
    rapport = aplats.controle_pdf(contenu, doc.encres_impression or ["#000000"])
    assert rapport["pixels"] >= 0 and isinstance(rapport["ecarts"], list), f"{doc.name} : lecture des aplats incomplète."
    return len(textures), len(galerie)


def main():
    bench = Path("/workspace/development/frappe-bench")
    source = "mysite.localhost"
    admin = os.environ["ARTICLES_TEST_DB_ADMIN_FILE"]
    if worker.bench() != bench:
        raise ValueError("Lancer cette recette dans le bench de développement Aqua World.")
    session = "AS-" + secrets.token_hex(12)
    cfg = dict(source_site=source, db_admin_file=admin, url_template="http://{site}:8000")
    doc = SimpleNamespace(name=session, owner="Administrator")
    frappe.init(site=source, sites_path=str(bench / "sites"))
    try:
        if not cint(frappe.conf.developer_mode) or frappe.conf.articles_session_id:
            raise ValueError("Le site source doit être le DEV de référence.")
        # L'ouverture normale inscrirait une session sur le coordinateur DEV.
        # Appeler le même provisionneur sans créer ce document sur la source.
        print("Préparation de la copie de recette", provision.nom_site(session, cfg), flush=True)
        site, _ = provision.create(doc, cfg)
    finally:
        frappe.destroy()

    racine = bench / "sites" / site
    frappe.init(site=site, sites_path=str(bench / "sites"))
    try:
        if frappe.conf.articles_session_id != session or frappe.conf.articles_session_source != source:
            raise ValueError("La copie ne porte pas l'identité de cette recette.")
        frappe.connect()
        sandbox.isolate_http()
        nb_plans = nb_textures = nb_images = 0
        for nom in frappe.get_all("Design Emballage", pluck="name", order_by="name"):
            textures, images = verifier_design(frappe.get_doc("Design Emballage", nom), racine)
            nb_plans += bool(textures)
            nb_textures += textures
            nb_images += images
        assert nb_plans, "Aucun plan à contrôler."
    finally:
        frappe.destroy()

    revue = worker.rpc(site, "review", session=session, timeout=1800)
    assert not revue["plan"]["renames"] and not revue["plan"]["operations"] and not revue["files"], "Revue non vide."
    mesures = json.loads((racine / "private/articles-session/mesures.json").read_text())
    assert mesures["fichiers_ecartes"] > 0 and mesures["octets_fichiers_ecartes"] > 0, "Aucun ancien PDF écarté."
    total = sum(mesures[k] for k in ("octets_base_estimes", "octets_fichiers", "octets_instantane"))
    print(f"OK · {nb_plans} plans lus · {nb_textures} textures · {nb_images} images en galerie · revue vide")
    print(f"{mesures['fichiers_ecartes']} PDF écartés ({mesures['octets_fichiers_ecartes']} octets) · "
          f"copie estimée à {total / 10**9:.2f} Go · {site}")


if __name__ == "__main__":
    main()
