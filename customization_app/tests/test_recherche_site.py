"""Recherche du site (13/12/2026) : le moteur de la fiche client B2B servi au site WooCommerce.

`unittest.TestCase` pur, SANS site : frappe.conf, la clé, product-search et la base sont simulés.
Lancer : `../../env/bin/python -m unittest customization_app.tests.test_recherche_site` (depuis apps/customization_app).
"""
import inspect
import unittest
from unittest.mock import MagicMock, patch

import frappe
import requests

from booking_ristourne import catalogue_client as CC
from customization_app import recherche_site as RS

# Sans site, on appelle la fonction elle-même : les enveloppes de frappe.whitelist et rate_limit ont besoin d'une
# requête (le refus sans clé est vérifié à part, sur le dev, par un vrai appel HTTP).
rechercher = inspect.unwrap(RS.rechercher)

SITE = {
    "C-5'-PP-5m": {"wc_id": 1648, "nom": "Cartouche, PP 5', 5-micron", "type": "simple"},
    "AP-SM": {"wc_id": 1500, "nom": "Osmoseur domestique", "type": "variable"},
    "Ad-MB-25L": {"wc_id": 1516, "nom": "Adoucisseur monobloc 25 L", "type": "simple"},
}
IA = [
    {"item_code": "M-I-AdI", "score": 0.05, "matched_fields": ["exact"]},          # main d'œuvre : pas sur le site
    {"item_code": "Ad-25L", "score": 0.045, "matched_fields": ["semantic"]},       # ancien code, renommé
    {"item_code": "Ad-MB-25L", "score": 0.04123456, "matched_fields": ["exact", "semantic"]},
    {"item_code": "Ad-MB-25L", "score": 0.03, "matched_fields": ["trigram"]},      # doublon
    {"item_code": "AP-SM", "score": 0.02, "matched_fields": ["semantic"]},
]


class TestFonctionsPures(unittest.TestCase):
    def test_nettoyer(self):
        self.assertEqual(RS.nettoyer("  filtre   osmoseur "), "filtre osmoseur")
        self.assertEqual(RS.nettoyer("robinet d\\'eau d\\'osmoseur"), "robinet d'eau d'osmoseur")
        self.assertEqual(len(RS.nettoyer("x" * 500)), 200)
        self.assertEqual(RS.nettoyer(None), "")

    def test_limite(self):
        self.assertEqual(RS.limite(None, "suggest"), 10)
        self.assertEqual(RS.limite(None, "page"), 48)
        self.assertEqual(RS.limite("999", "suggest"), 20)
        self.assertEqual(RS.limite(0, "page"), 48)
        self.assertEqual(RS.limite(3, "inconnu"), 3)

    def test_classer_garde_le_site_dans_l_ordre_sans_doublon(self):
        r = RS.classer(IA, SITE, 10)
        self.assertEqual([x["sku"] for x in r], ["Ad-MB-25L", "AP-SM"])
        self.assertEqual([x["rank"] for x in r], [1, 2])
        self.assertEqual(r[0], {"rank": 1, "sku": "Ad-MB-25L", "wc_id": 1516, "type": "simple",
                                "name": "Adoucisseur monobloc 25 L", "score": 0.0412, "reason": ["exact", "semantic"]})
        self.assertEqual(r[1]["type"], "variable")

    def test_classer_nombre_et_raison_par_defaut(self):
        r = RS.classer([{"item_code": c} for c in ("AP-SM", "C-5'-PP-5m", "Ad-MB-25L")], SITE, 2, ["erpnext"])
        self.assertEqual([x["sku"] for x in r], ["AP-SM", "C-5'-PP-5m"])
        self.assertEqual(r[0]["reason"], ["erpnext"])
        self.assertIsNone(r[0]["score"])

    def test_cle(self):
        self.assertFalse(RS.cle_valide(None, "x"))          # pas de clé réglée : tout est refusé
        self.assertFalse(RS.cle_valide("", ""))
        self.assertFalse(RS.cle_valide("bonne", "fausse"))
        self.assertFalse(RS.cle_valide("bonne", None))
        self.assertTrue(RS.cle_valide("bonne", "bonne"))


class TestRechercher(unittest.TestCase):
    def setUp(self):
        self.patches = [
            patch.object(frappe, "conf", frappe._dict({RS.CLE_CONF: "cle"})),
            patch.object(frappe, "get_request_header", return_value="cle"),
            patch.object(RS, "articles_du_site", side_effect=lambda codes: {c: SITE[c] for c in codes if c in SITE}),
            patch.object(RS, "_journal", return_value="abc123"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_mauvaise_cle(self):
        with patch.object(frappe, "get_request_header", return_value="autre"), \
                patch.object(CC, "chercher_product_search") as ia:
            with self.assertRaises(frappe.PermissionError):
                rechercher(q="filtre")
        ia.assert_not_called()

    def test_moteur_ia(self):
        with patch.object(CC, "chercher_product_search", return_value=IA) as ia, \
                patch.object(CC, "_recherche_locale") as locale:
            m = rechercher(q="adoucisseur", mode="suggest")
        self.assertEqual((m["ok"], m["source"], m["total"], m["search_id"]), (True, "ia", 2, "abc123"))
        self.assertTrue(m["engine_available"])
        locale.assert_not_called()
        # délai court et pas de « hors service » sur une lenteur : la fiche B2B ne doit pas en pâtir
        _, kwargs = ia.call_args
        self.assertEqual((kwargs["timeout"], kwargs["lenteur_est_panne"]), (RS.DELAIS_IA["suggest"], False))
        self.assertTrue(kwargs["website_only"])                     # n° 22 : le moteur ne classe que le site
        self.assertEqual(ia.call_args[0][1], 25)                     # 10 demandés → 25 au moteur

    def test_service_indisponible_secours_erpnext(self):
        def locale(q, n, groupe, corrections):
            corrections["carthouche"] = ["cartouche"]
            return ["C-5'-PP-5m", "Inconnu"]
        with patch.object(CC, "chercher_product_search", return_value=None), \
                patch.object(CC, "_recherche_locale", side_effect=locale):
            m = rechercher(q="carthouche pp", mode="page")
        self.assertEqual((m["source"], m["total"], m["engine_available"]), ("secours", 1, False))
        self.assertEqual(m["results"][0]["reason"], ["erpnext"])
        self.assertEqual(m["corrections"], {"carthouche": ["cartouche"]})

    def test_rien_sur_le_site_puis_secours(self):
        with patch.object(CC, "chercher_product_search", return_value=[{"item_code": "M-I-AdI"}]), \
                patch.object(CC, "_recherche_locale", return_value=["Ad-MB-25L"]):
            m = rechercher(q="adoucisseur")
        self.assertEqual((m["source"], [r["sku"] for r in m["results"]]), ("secours", ["Ad-MB-25L"]))

    def test_aucun_resultat(self):
        with patch.object(CC, "chercher_product_search", return_value=[]), \
                patch.object(CC, "_recherche_locale", return_value=[]):
            m = rechercher(q="chaudiere")
        self.assertEqual((m["ok"], m["source"], m["total"], m["engine_available"]), (True, "ia", 0, True))

    def test_trop_court(self):
        with patch.object(CC, "chercher_product_search") as ia:
            m = rechercher(q=" a ")
        ia.assert_not_called()
        self.assertEqual((m["total"], m["search_id"]), (0, None))


rechercher_photo = inspect.unwrap(RS.rechercher_photo)


class TestPhoto(unittest.TestCase):
    """Travail n° 23 : la famille reconnue (`image_type` du service) est rendue au site sous `photo_type`."""

    def setUp(self):
        for p in (
            patch.object(frappe, "conf", frappe._dict({RS.CLE_CONF: "cle"})),
            patch.object(frappe, "get_request_header", return_value="cle"),
            patch.object(RS, "articles_du_site", side_effect=lambda codes: {c: SITE[c] for c in codes if c in SITE}),
            patch.object(RS, "_quota_photos_atteint", return_value=False),
            patch.object(CC, "_fichier_photo", return_value=(b"jpeg", "p.jpg", "image/jpeg")),
        ):
            p.start()
        self.journal = patch.object(RS, "_journal", return_value="ph1").start()

    def tearDown(self):
        patch.stopall()

    def test_type_reconnu_rendu_et_journalise(self):
        detail = {"resultats": IA, "description": "noir, 3 robinets", "type": "fontaine à eau"}
        with patch.object(CC, "chercher_product_search_photo_detail", return_value=detail) as ps:
            m = rechercher_photo()
        self.assertEqual((m["ok"], m["photo_type"], m["photo_description"]), (True, "fontaine à eau", "noir, 3 robinets"))
        self.assertTrue(ps.call_args.kwargs["website_only"])
        self.assertEqual(self.journal.call_args.kwargs["description_photo"], "fontaine à eau — noir, 3 robinets")

    def test_service_sans_type_comme_avant(self):
        detail = {"resultats": IA, "description": "pompe bleue", "type": None}
        with patch.object(CC, "chercher_product_search_photo_detail", return_value=detail):
            m = rechercher_photo()
        self.assertIsNone(m["photo_type"])
        self.assertEqual(self.journal.call_args.kwargs["description_photo"], "pompe bleue")

    def test_conseil_seulement_sans_resultat(self):
        """N° 34 : rien de trouvé → le conseil du service (« Recadrez… ») est rendu au site, sinon jamais."""
        conseil = "Aucun produit trouvé. Recadrez la photo autour du produit ou tapez son nom."
        vide = {"resultats": [], "description": None, "type": None, "conseil": conseil, "secours_ia": False}
        with patch.object(CC, "chercher_product_search_photo_detail", return_value=vide):
            m = rechercher_photo()
        self.assertEqual((m["total"], m["conseil"]), (0, conseil))
        plein = {"resultats": IA, "description": None, "type": "osmoseur", "conseil": conseil, "secours_ia": True}
        with patch.object(CC, "chercher_product_search_photo_detail", return_value=plein):
            m = rechercher_photo()
        self.assertIsNone(m["conseil"])
        self.assertEqual(self.journal.call_args.kwargs["description_photo"], "osmoseur — lecture IA de secours")


class TestMoteurPartage(unittest.TestCase):
    """La fiche client B2B garde son comportement ; le site ne la fait pas basculer sur une simple lenteur."""

    def setUp(self):
        self.patches = [
            patch.object(CC, "_url_service", return_value="http://ps.test"),
            patch.object(CC, "_service_marque_hs", return_value=False),
            patch.object(frappe, "conf", frappe._dict()),
            patch.object(frappe, "log_error"),
        ]
        for p in self.patches:
            p.start()
        self.hs = patch.object(CC, "_marquer_service_hs").start()

    def tearDown(self):
        patch.stopall()

    def _reponse(self):
        r = MagicMock()
        r.raise_for_status.return_value = None
        r.json.return_value = {"results": [{"item_code": "A", "score": 1}, {"item_code": "A"}, {"item_code": "B"}]}
        return r

    def test_fiche_client_codes_sans_doublon(self):
        with patch.object(requests, "post", return_value=self._reponse()):
            self.assertEqual(CC._appeler_product_search("x", 10, None), ["A", "B"])

    def test_lenteur_pour_le_site_pas_de_hors_service(self):
        with patch.object(requests, "post", side_effect=requests.ReadTimeout("lent")):
            self.assertIsNone(CC.chercher_product_search("x", 10, timeout=0.9, lenteur_est_panne=False))
        self.hs.assert_not_called()

    def test_hote_injoignable_hors_service_meme_pour_le_site(self):
        with patch.object(requests, "post", side_effect=requests.ConnectTimeout("mort")):
            self.assertIsNone(CC.chercher_product_search("x", 10, timeout=0.9, lenteur_est_panne=False))
        self.hs.assert_called_once()

    def test_website_only_seulement_pour_le_site(self):
        with patch.object(requests, "post", return_value=self._reponse()) as post:
            CC._appeler_product_search("x", 10, None)                         # fiche client B2B
            self.assertNotIn("website_only", post.call_args.kwargs["json"])
            CC.chercher_product_search("x", 10, website_only=True)             # site
            self.assertIs(post.call_args.kwargs["json"]["website_only"], True)

    def _reponse_photo(self, corps):
        r = MagicMock(status_code=200)
        r.raise_for_status.return_value = None
        r.json.return_value = corps
        return r

    def test_photo_detail_type_et_ancienne_forme(self):
        corps = {"results": [{"item_code": "FF-5-Mini-75GPD"}], "auto_description": "fontaine", "image_type": "fontaine à eau"}
        with patch.object(requests, "post", return_value=self._reponse_photo(corps)) as post:
            d = CC.chercher_product_search_photo_detail(b"x", "p.jpg", "image/jpeg", None, 10, None, website_only=True)
            self.assertEqual((d["type"], d["description"]), ("fontaine à eau", "fontaine"))
            self.assertEqual(post.call_args.kwargs["data"]["website_only"], "true")
            # la fiche client B2B garde son couple (résultats, description), sans website_only
            res, desc = CC.chercher_product_search_photo(b"x", "p.jpg", "image/jpeg", None, 10, None)
            self.assertEqual(([r["item_code"] for r in res], desc), (["FF-5-Mini-75GPD"], "fontaine"))
            self.assertNotIn("website_only", post.call_args.kwargs["data"])

    def test_photo_service_sans_image_type(self):
        corps = {"results": [], "auto_description": "pompe"}
        with patch.object(requests, "post", return_value=self._reponse_photo(corps)):
            self.assertIsNone(CC.chercher_product_search_photo_detail(b"x", "p.jpg", "image/jpeg", None, 10, None)["type"])

    def test_photo_detail_conseil_et_secours(self):
        corps = {"results": [], "hint": " Recadrez la photo. ", "fallback_used": True}
        with patch.object(requests, "post", return_value=self._reponse_photo(corps)):
            d = CC.chercher_product_search_photo_detail(b"x", "p.jpg", "image/jpeg", None, 10, None, website_only=True)
        self.assertEqual((d["conseil"], d["secours_ia"]), ("Recadrez la photo.", True))
        with patch.object(requests, "post", return_value=self._reponse_photo({"results": []})):
            d = CC.chercher_product_search_photo_detail(b"x", "p.jpg", "image/jpeg", None, 10, None)
        self.assertEqual((d["conseil"], d["secours_ia"]), (None, False))

    def test_lenteur_pour_la_fiche_client_hors_service_comme_avant(self):
        with patch.object(requests, "post", side_effect=requests.ReadTimeout("lent")):
            self.assertIsNone(CC._appeler_product_search("x", 10, None))
        self.hs.assert_called_once()


if __name__ == "__main__":
    unittest.main()
