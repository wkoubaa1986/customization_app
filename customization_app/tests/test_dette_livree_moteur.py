"""Régressions métier du moteur pur, sans Frappe ni base de données."""
import copy
import itertools
import unittest
from decimal import Decimal

from customization_app.dette_livree_moteur import ventiler_commande

TODAY = "2026-12-08"


def lot(bl, montant, jour="2026-11-01"):
    return {"bl": bl, "montant": montant, "jour": jour}


def piece(nom, montant, cibles=(), **kw):
    return dict(piece=nom, montant=montant, cibles=list(cibles), **kw)


def commande(total, lots, dettes, couvertures=(), non_livre=0, complet=False, **kw):
    return dict(commande="SO-1", client="Client", total=total,
                montant_non_livre=non_livre, livraisons=list(lots), dettes=list(dettes),
                couvertures=list(couvertures), complet=complet, **kw)


class TestDetteLivreeMoteur(unittest.TestCase):
    def run_case(self, data):
        before = copy.deepcopy(data)
        out = ventiler_commande(data, TODAY)
        self.assertEqual(data, before, "Le moteur doit rester pur")
        self.assertEqual(Decimal(str(out["total"])), sum(
            (Decimal(str(out[k])) for k in ("livree", "non_livree", "a_rapprocher")), Decimal("0")))
        self.assertTrue(all(out[k] >= 0 for k in ("livree", "non_livree", "a_rapprocher")))
        self.assertEqual(Decimal(str(out["livree"])), sum(
            (Decimal(str(r["montant"])) for r in out["livraisons"]), Decimal(str(out["livree_non_datee"]))))
        self.assertEqual(Decimal(str(out["livree_non_datee"])), sum(
            (Decimal(str(r["montant"])) for r in out["affectations_commandes"]), Decimal("0")))
        return out

    def test_acompte_sur_livraison_partielle(self):
        # La dette700 est déjà nette de l'acompte300. Le moteur place le reste,
        # il ne lui soustrait pas de nouveau300 et ne prend pas min(700,400).
        out = self.run_case(commande(1000, [lot("BL-1", 400)], [piece("D-1", 700)],
                                    [piece("P-1", 300)], non_livre=600))
        self.assertEqual((out["livree"], out["non_livree"], out["a_rapprocher"]), (100, 600, 0))
        self.assertEqual(out["livraisons"][0]["jour"], "2026-11-01")

    def test_paiement_global_couvre_les_plus_anciennes_livraisons(self):
        out = self.run_case(commande(1000, [lot("BL-2", 600, "2026-11-20"), lot("BL-1", 400)],
                                    [piece("D", 700)], [piece("P", 300)], complet=True))
        self.assertEqual([(r["bl"], r["montant"], r["methode"]) for r in out["livraisons"]],
                         [("BL-1", 100, "fifo"), ("BL-2", 600, "fifo")])

    def test_paiement_cible_avant_paiement_fifo(self):
        out = self.run_case(commande(1000, [lot("BL-1", 400), lot("BL-2", 600, "2026-11-20")],
                                    [piece("D", 700)], [piece("P", 300, ["BL-2"])], complet=True))
        self.assertEqual([(r["bl"], r["montant"]) for r in out["livraisons"]],
                         [("BL-1", 400), ("BL-2", 300)])

    def test_dette_ciblee_reserve_sa_livraison(self):
        out = self.run_case(commande(1000, [lot("BL-1", 400), lot("BL-2", 600, "2026-11-20")],
                                    [piece("D-libre", 400), piece("D-exacte", 300, ["BL-2"])],
                                    [piece("P", 300)], complet=True))
        exact = [r for r in out["livraisons"] if r["piece"] == "D-exacte"]
        self.assertEqual([(r["bl"], r["montant"], r["methode"]) for r in exact],
                         [("BL-2", 300, "reference_bl")])
        self.assertEqual(out["livree"], 700)

    def test_solde_net_sur_bl_unique_sans_reconstituer_paiements(self):
        out = self.run_case(commande(1000, [lot("BL", 1000)], [piece("D", 75)], complet=True,
                                    fifo_fiable=False))
        self.assertEqual((out["livree"], out["a_rapprocher"]), (75, 0))
        self.assertEqual(out["livraisons"][0]["methode"], "bl_unique")

    def test_bl_unique_generique_ne_prend_pas_la_capacite_dette_exacte(self):
        # L'ordre alphabétique des pièces ne doit pas passer avant la preuve.
        out = self.run_case(commande(400, [lot("BL", 400)],
                                    [piece("A-generique", 300), piece("Z-exacte", 200, ["BL"])], complet=True))
        exact = next(r for r in out["livraisons"] if r["piece"] == "Z-exacte")
        self.assertEqual(exact["montant"], 200)
        self.assertEqual(out["a_rapprocher"], 100)

    def test_reliquat_multi_bl_non_ventile_reste_a_rapprocher(self):
        out = self.run_case(commande(26316.670, [lot("BL-1", 10000), lot("BL-2", 16316.670)],
                                    [piece("D-CFP", 32.720)], complet=True))
        self.assertEqual((out["livree"], out["non_livree"], out["a_rapprocher"]), (0, 0, 32.720))
        self.assertEqual(out["livraisons"], [])

    def test_exces_limpid_non_masque(self):
        out = self.run_case(commande(167.710, [lot("BL", 167.710, "2026-08-10")],
                                    [piece("D", 168, ["BL"])], complet=True))
        self.assertEqual((out["livree"], out["a_rapprocher"]), (167.710, 0.290))
        self.assertEqual(out["livraisons"][0]["jour"], "2026-08-10")

    def test_reference_facture_indiquee(self):
        out = self.run_case(commande(400, [lot("BL", 400)],
                                    [piece("D", 100, ["BL"], preuve="Facture vers BL unique")]))
        self.assertEqual(out["livraisons"][0]["methode"], "facture_bl")
        self.assertEqual(out["livraisons"][0]["preuve"], "Facture vers BL unique")

    def test_pas_de_fifo_sans_rapprochement_paiements(self):
        out = self.run_case(commande(1000, [lot("BL", 400)], [piece("D", 700)], non_livre=600))
        self.assertEqual((out["livree"], out["a_rapprocher"]), (0, 700))

    def test_pas_de_fifo_sur_sources_signalees_incompletes(self):
        out = self.run_case(commande(1000, [lot("BL", 400)], [piece("D", 700)],
                                    [piece("P", 300)], non_livre=600, fifo_fiable=False,
                                    anomalies=["Facture multi-commandes ambiguë"]))
        self.assertEqual(out["a_rapprocher"], 700)
        self.assertIn("Facture multi-commandes ambiguë", out["anomalies"])

    def test_sans_livraison_dette_non_livree(self):
        out = self.run_case(commande(1000, [], [piece("D", 700)], [piece("P", 300)], non_livre=1000))
        self.assertEqual((out["livree"], out["non_livree"], out["a_rapprocher"]), (0, 700, 0))

    def test_livraison_sans_date_est_a_rapprocher(self):
        out = self.run_case(commande(500, [lot("BL", 500, None)], [piece("D", 500)], complet=True))
        self.assertEqual((out["livree"], out["non_livree"], out["a_rapprocher"]), (0, 0, 500))

    def test_livraison_future_n_est_pas_deja_livree(self):
        out = self.run_case(commande(500, [lot("BL", 500, "2026-12-09")], [piece("D", 500)], complet=True))
        self.assertEqual((out["livree"], out["non_livree"], out["a_rapprocher"]), (0, 500, 0))
        out = self.run_case(commande(500, [lot("BL", 500, "2026-12-09")], [piece("D", 100, ["BL"])], complet=True))
        self.assertEqual((out["livree"], out["non_livree"], out["a_rapprocher"]), (0, 0, 100))

    def test_reference_inconnue_ne_devient_pas_bl_unique(self):
        out = self.run_case(commande(1000, [lot("BL", 1000)], [piece("D", 100, ["AUTRE-BL"])], complet=True))
        self.assertEqual(out["a_rapprocher"], 100)
        self.assertEqual(out["livraisons"], [])

    def test_retour_deja_deduit_du_lot_n_est_pas_deduit_encore(self):
        # BL1 était400 ; retour100 déjà intégré par le lecteur. Le total net
        # commercial800 et la couverture300 laissent intégralement BL2 à payer.
        out = self.run_case(commande(800, [lot("BL-1", 300), lot("BL-2", 500, "2026-11-20")],
                                    [piece("D", 500)], [piece("P", 300)], complet=True))
        self.assertEqual([(r["bl"], r["montant"]) for r in out["livraisons"]], [("BL-2", 500)])

    def test_conflit_couverture_precise_et_dette_signale(self):
        out = self.run_case(commande(400, [lot("BL", 400)], [piece("D", 300, ["BL"])],
                                    [piece("P", 300, ["BL"])], complet=True))
        self.assertEqual((out["livree"], out["a_rapprocher"]), (100, 200))
        self.assertTrue(any("conflit" in x for x in out["anomalies"]))

    def test_perimetre_facture_respecte(self):
        out = self.run_case(commande(1000, [lot("BL-1", 400), lot("BL-2", 400, "2026-11-10"),
                                          lot("BL-3", 200, "2026-11-20")],
                                    [piece("D", 300, ["BL-1", "BL-2"])], [piece("P", 700)], complet=True))
        self.assertFalse(any(x["bl"] == "BL-3" for x in out["livraisons"]))
        self.assertEqual((out["livree"], out["a_rapprocher"]), (100, 200))

    def test_refus_doublons_et_montants_invalides(self):
        normal = commande(100, [lot("BL", 100)], [piece("D", 100)], complet=True)
        cases = []
        x = copy.deepcopy(normal); x["livraisons"] *= 2; cases.append(x)
        x = copy.deepcopy(normal); x["dettes"] *= 2; cases.append(x)
        x = copy.deepcopy(normal); x["couvertures"] = [piece("P", 1), piece("P", 1)]; cases.append(x)
        x = copy.deepcopy(normal); x["couvertures"] = [piece("D", 1)]; cases.append(x)
        for val in (-1, float("nan"), "Infinity"):
            x = copy.deepcopy(normal); x["dettes"][0]["montant"] = val; cases.append(x)
        for x in cases:
            with self.subTest(data=x):
                with self.assertRaises(ValueError):
                    ventiler_commande(x, TODAY)

    def test_permutations_ne_changent_pas_la_ventilation(self):
        base = commande(1000, [lot("BL-A", 400), lot("BL-B", 600, "2026-11-20")],
                         [piece("D-A", 250, ["BL-B"]), piece("D-B", 300)],
                         [piece("P-A", 100, ["BL-B"]), piece("P-B", 350)], complet=True)
        attendu = self.run_case(base)
        for lots, dettes, couvertures in itertools.product(itertools.permutations(base["livraisons"]),
                                                         itertools.permutations(base["dettes"]),
                                                         itertools.permutations(base["couvertures"])):
            data = dict(base, livraisons=list(lots), dettes=list(dettes), couvertures=list(couvertures))
            self.assertEqual(self.run_case(data), attendu)

    def test_conservation_sur_plusieurs_niveaux_acompte(self):
        for livre in (0, 1.001, 400, 999.999, 1000):
            for paye in (0, 0.001, 100, 300, 400, 700, 1000):
                dette = round(1000 - paye, 3)
                data = commande(1000, [lot("BL", livre)] if livre else [], [piece("D", dette)],
                                [piece("P", paye)], non_livre=round(1000-livre, 3), complet=livre == 1000)
                out = self.run_case(data)
                self.assertEqual(out["livree"], round(max(0, livre-paye), 3))
                self.assertEqual(out["non_livree"], round(min(dette, 1000-livre), 3))
                self.assertEqual(out["a_rapprocher"], 0)


if __name__ == "__main__":
    unittest.main()
