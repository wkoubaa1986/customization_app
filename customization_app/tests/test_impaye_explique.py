"""L'« Impayé » d'Activité clients expliqué (impaye_explique) — les règles pures, sans base.

Les cas sont ceux du dev au 11/12/2026 : factures d'avant 2026 dont le client a payé la commande."""
import unittest

from customization_app import impaye_explique as IE


def codes(resultat):
    return [(p["code"], p["montant"]) for p in resultat["parts"]]


class TestExpliquer(unittest.TestCase):
    def test_millime(self):
        # Sté EGES-PLUS, ACC-SINV-2025-00534.
        r = IE.expliquer({"name": "F", "total": 264.001, "reste": 0.001, "timbre": 1.0,
                          "commandes": [{"name": "C", "total": 264.0}]})
        self.assertEqual(codes(r), [("arrondi", 0.001)])
        self.assertEqual(r["a_verifier"], 0.0)

    def test_timbre_fiscal_jamais_encaisse(self):
        # CFP, ACC-SINV-2025-00636 : facture = commande + 1 DT de timbre, chèque du montant de la commande.
        r = IE.expliquer({"name": "F", "total": 218.8, "reste": 1.0, "timbre": 1.0,
                          "commandes": [{"name": "SAL-ORD-2025-01527", "total": 217.8}]})
        self.assertEqual(codes(r), [("timbre", 1.0)])
        self.assertIn("Timbre fiscal de 1,000 DT", r["parts"][0]["texte"])
        self.assertEqual(r["a_verifier"], 0.0)

    def test_facture_au_dessus_de_la_commande(self):
        # Walid chihi, ACC-SINV-2024-00385 : facture 316, commande 244 payée par virement.
        r = IE.expliquer({"name": "F", "total": 316.0, "reste": 72.0, "timbre": 1.0,
                          "commandes": [{"name": "SAL-ORD-2024-00587", "total": 244.0}]})
        self.assertEqual(codes(r), [("facture_au_dessus", 72.0)])
        self.assertIn("SAL-ORD-2024-00587 (244,000)", r["parts"][0]["texte"])
        self.assertEqual(r["a_verifier"], 0.0)

    def test_facture_au_dessus_et_especes_restees_sur_la_commande(self):
        # Nizar Maddouri, ACC-SINV-2024-01101 : facture 350, commande 209 = 132,5 espèces sur la commande + 76,5.
        r = IE.expliquer({"name": "F", "total": 350.0, "reste": 273.5, "timbre": 1.0,
                          "commandes": [{"name": "SAL-ORD-2024-02209", "total": 209.0}], "paye_sur_commande": 132.5})
        self.assertEqual(codes(r), [("facture_au_dessus", 141.0), ("paye_sur_commande", 132.5)])
        self.assertEqual(r["a_verifier"], 0.0)

    def test_facture_sous_la_commande_espece_sur_la_commande(self):
        # Nizar Maddouri, ACC-SINV-2024-01107 : facture 108,4 pour une commande de 125 ; 65 en espèces sur la commande.
        r = IE.expliquer({"name": "F", "total": 108.4, "reste": 48.4, "timbre": 1.0,
                          "commandes": [{"name": "SAL-ORD-2024-02290", "total": 125.0}], "paye_sur_commande": 65.0})
        self.assertEqual(codes(r), [("paye_sur_commande", 48.4)])
        self.assertIn("payés sur la commande", r["parts"][0]["texte"])

    def test_avoir_du_client_sur_la_commande(self):
        # Mohamed El Khames Assoufi, ACC-SINV-2025-01257 : commande 2 687 = 2 049,5 + 520 facturés, avoir de 166.
        r = IE.expliquer({"name": "F", "total": 2049.5, "reste": 49.5, "timbre": 1.0,
                          "commandes": [{"name": "SAL-ORD-2025-03233", "total": 2687.0}],
                          "autres_factures": 520.0, "paye_sur_commande": 166.0, "avoir_sur_commande": 166.0})
        self.assertEqual(codes(r), [("paye_sur_commande", 49.5)])
        self.assertIn("avoir du client", r["parts"][0]["texte"])

    def test_facture_sans_commande_reste_sans_reglement(self):
        # Nizar Maddouri, ACC-SINV-2023-00282 : 204 facturés sans commande, 190 par chèque.
        r = IE.expliquer({"name": "F", "total": 204.0, "reste": 14.0, "timbre": 1.0, "commandes": []})
        self.assertEqual(codes(r), [("sans_reglement", 14.0)])
        self.assertEqual(r["a_verifier"], 14.0)

    def test_commande_jamais_payee(self):
        r = IE.expliquer({"name": "F", "total": 500.0, "reste": 500.0, "timbre": 1.0,
                          "commandes": [{"name": "C", "total": 500.0}]})
        self.assertEqual(codes(r), [("sans_reglement", 500.0)])
        self.assertEqual(r["a_verifier"], 500.0)

    def test_le_timbre_n_explique_pas_un_reste_plus_gros(self):
        r = IE.expliquer({"name": "F", "total": 101.0, "reste": 51.0, "timbre": 1.0,
                          "commandes": [{"name": "C", "total": 100.0}]})
        self.assertEqual(codes(r), [("facture_au_dessus", 1.0), ("sans_reglement", 50.0)])

    def test_le_reste_est_toujours_entierement_reparti(self):
        for f in ({"total": 350.0, "reste": 273.5, "commandes": [{"name": "C", "total": 209.0}], "paye_sur_commande": 100.0},
                  {"total": 90.0, "reste": 33.333, "commandes": []},
                  {"total": 90.0, "reste": 12.0, "timbre": 1.0, "commandes": [{"name": "C", "total": 60.0}]}):
            r = IE.expliquer(dict(f, name="F"))
            self.assertAlmostEqual(sum(p["montant"] for p in r["parts"]), f["reste"], places=3)


class TestVerdict(unittest.TestCase):
    def test_tout_explique(self):
        v = IE.verdict([{"reste": 72.0, "a_verifier": 0.0}, {"reste": 1.0, "a_verifier": 0.0}])
        self.assertEqual((v["niveau"], v["total"], v["a_verifier"]), ("explique", 73.0, 0.0))
        self.assertIn("Rien à réclamer", v["texte"])

    def test_une_part_sans_reglement(self):
        v = IE.verdict([{"reste": 273.5, "a_verifier": 0.0}, {"reste": 14.0, "a_verifier": 14.0}])
        self.assertEqual((v["niveau"], v["a_verifier"]), ("a_verifier", 14.0))
        self.assertIn("14,000 DT", v["texte"])

    def test_sous_le_seuil_rien_a_verifier(self):
        v = IE.verdict([{"reste": 0.6, "a_verifier": 0.6}])
        self.assertEqual(v["niveau"], "explique")

    def test_aucune_facture_ouverte(self):
        self.assertEqual(IE.verdict([])["niveau"], "rien")
        self.assertEqual(IE.verdict([{"reste": 0.001, "a_verifier": 0.0}])["niveau"], "rien")


if __name__ == "__main__":
    unittest.main()
