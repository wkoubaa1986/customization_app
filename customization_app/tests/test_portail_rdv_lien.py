"""Lien du site vers le portail RDV (03/12/2026) : la séance ouverte sans code SMS ne voit que SA commande.
À lancer dans le contexte du site (frappe.throw), jamais par `bench run-tests` sur le site de dev."""
import unittest

import frappe

from customization_app import portail_rdv as P

LIEN = {"client": "C", "commande_seule": "SO-1", "adresses_seules": ["ADR-1"]}


class TestPorteeDuLien(unittest.TestCase):
    def test_seance_normale_sans_limite(self):
        P._verifier_portee({"client": "C"}, adresse="X", commande="Y", type_intervention="Entretien", compte=True)

    def test_sa_commande_son_adresse_son_installation(self):
        P._verifier_portee(LIEN, adresse="ADR-1", commande="SO-1", type_intervention="Installation")

    def test_tout_le_reste_refuse(self):
        for kw in ({"commande": "SO-2"}, {"adresse": "ADR-2"}, {"type_intervention": "Entretien"},
                   {"type_intervention": "Réparation"}, {"compte": True}):
            with self.subTest(**kw), self.assertRaises(frappe.PermissionError):
                P._verifier_portee(LIEN, **kw)


class TestRetourValide(unittest.TestCase):
    """« Revenir à ma commande » : seulement une page https du site qui a confirmé la clé."""
    SITE = "dev.aquaworldservicing.com"

    def test_page_du_site(self):
        for url in ("https://dev.aquaworldservicing.com/mon-compte/view-order/8624/",
                    "https://www.dev.aquaworldservicing.com/commande/order-received/8624/?key=wc_order_x"):
            with self.subTest(url=url):
                self.assertEqual(P._retour_valide(url, self.SITE), url)

    def test_ailleurs_refuse(self):
        for url in (None, "", "http://dev.aquaworldservicing.com/mon-compte/", "https://aquaworldservicing.com/",
                    "https://dev.aquaworldservicing.com.pirate.tn/", "javascript:alert(1)", "//pirate.tn/",
                    "https://pirate.tn/?u=https://dev.aquaworldservicing.com/",
                    "https://dev.aquaworldservicing.com/" + "x" * 600):
            with self.subTest(url=url):
                self.assertIsNone(P._retour_valide(url, self.SITE))
        self.assertIsNone(P._retour_valide("https://dev.aquaworldservicing.com/", None))



if __name__ == "__main__":
    unittest.main()
