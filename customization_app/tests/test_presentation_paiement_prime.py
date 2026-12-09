import copy
import unittest

from customization_app.presentation_paiement_prime import normaliser


def verdict(ecart=1, unique=False):
    detail = {"etat": "delai", "retard": 0, "motif": "dette", "limite": "2026-12-12",
              "limite_banque": "2027-02-20", "depart": "2026-11-12", "jours_dette": 30,
              "jours_echeance": 100, "accord": False}
    return {"etat": "a_rapprocher", "retard": 0, "motif": "a_rapprocher", "groupe": "Compte Pro",
            "mensuel": True, "montant_hors": 0, "accord": False,
            "ventilation": {"commande": "SO1", "client": "C1", "total": round(100 + ecart, 3),
                "livree": 100, "non_livree": 0, "a_rapprocher": ecart,
                "livraisons": [{"bl": "BL1", "jour": "2026-11-12", "montant": 100,
                    "pieces": ["PE1"], "piece": "PE1", "methodes": ["bl_unique" if unique else "facture_bl"],
                    "situation": detail}],
                "anomalies": ["Couvertures et dette nette non rapprochées du total commercial",
                    f"Dette PE1 : {ecart:.3f} dépasse la valeur " + ("du BL unique" if unique else "disponible du BL BL1"),
                    f"Frais fixes de commande isolés : {ecart:.3f} DT"],
                "bases_echeances": {"BL1": {"fiable": False, "motif": "Écart du montant commercial"}}}}


class TestPresentationPaiementPrime(unittest.TestCase):
    def test_timbre_connu_reprend_delai_bl_sans_modifier_dette_ni_source(self):
        for unique in (False, True):
            with self.subTest(unique=unique):
                source = verdict(unique=unique)
                avant = copy.deepcopy(source)
                resultat = normaliser(source)
                self.assertEqual(source, avant)
                self.assertEqual(resultat["ventilation"], avant["ventilation"])
                self.assertEqual((resultat["etat"], resultat["motif"], resultat["limite"]),
                                 ("delai", "dette", "2026-12-12"))
                self.assertEqual((resultat["rapprochement_ignore"]["montant"],
                                  resultat["rapprochement_ignore"]["etat_source"]), (1, "a_rapprocher"))
                self.assertTrue(resultat["mensuel"])
                self.assertEqual(normaliser(resultat), resultat)
                resultat["ventilation"]["total"] = 999
                self.assertEqual(source["ventilation"]["total"], 101)

    def test_seuil_strict_au_millime(self):
        for ecart, ignore in ((.001, True), (4.999, True), (5, False), (5.001, False)):
            with self.subTest(ecart=ecart):
                source = verdict(ecart)
                resultat = normaliser(source)
                self.assertEqual("rapprochement_ignore" in resultat, ignore)
                self.assertEqual(resultat["ventilation"], source["ventilation"])
                if not ignore:
                    self.assertEqual(resultat, source)

    def test_anomalie_structurelle_meme_un_dinar_reste_visible(self):
        causes = ["BL BL1 : date de livraison absente ou invalide",
                  "BL1 : lien de client ou de ligne de commande incohérent",
                  "SO1 : détail de TVA incohérent avec le total enregistré",
                  "Sources insuffisantes pour une répartition FIFO fiable",
                  "BL BL1 : conflit entre couverture PAY et dette PE1",
                  "Nouvelle anomalie inconnue"]
        for cause in causes:
            with self.subTest(cause=cause):
                source = verdict()
                source["ventilation"]["anomalies"].append(cause)
                self.assertEqual(normaliser(source), source)

    def test_inconnu_incomplet_ou_rapprochement_bl_ne_sont_pas_masques(self):
        for mutation in (
            lambda v: v["ventilation"].update(total=None),
            lambda v: v["ventilation"].update(livree=float("nan")),
            lambda v: v["ventilation"].update(total=102),
            lambda v: v["ventilation"].update(non_livree=1, total=102),
            lambda v: v["ventilation"].update(livraisons=[]),
            lambda v: v["ventilation"]["livraisons"][0].update(jour=None),
            lambda v: v["ventilation"]["livraisons"][0].update(montant=99),
            lambda v: v["ventilation"]["livraisons"][0].update(pieces=[], piece=None),
            lambda v: v["ventilation"]["livraisons"][0].update(methodes=["inconnue"]),
            lambda v: v["ventilation"]["livraisons"][0].update(situation=None),
            lambda v: v["ventilation"]["livraisons"][0]["situation"].update(etat="a_rapprocher"),
        ):
            source = verdict()
            mutation(source)
            self.assertNotIn("rapprochement_ignore", normaliser(source))

    def test_impaye_prioritaire_conserve_hors_et_montant_hors(self):
        source = verdict()
        source.update(etat="hors", motif="impaye", montant_hors=100, retard=8)
        source["ventilation"]["livraisons"][0]["situation"].update(etat="hors", motif="impaye", retard=8)
        resultat = normaliser(source)
        self.assertIn("rapprochement_ignore", resultat)
        self.assertEqual((resultat["etat"], resultat["motif"], resultat["montant_hors"], resultat["retard"]),
                         ("hors", "impaye", 100, 8))
        source["etat"] = "a_rapprocher"
        self.assertEqual(normaliser(source), source)

    def test_montants_ou_sources_de_frais_non_concordants_restent_visibles(self):
        for anomalies in (
            [],
            ["Frais fixes de commande isolés : 1.000 DT"],
            ["Frais fixes de commande isolés : 2.000 DT", "Dette PE1 : 1.000 dépasse la valeur disponible du BL BL1"],
            ["Frais fixes de commande isolés : 1.000 DT", "Dette AUTRE : 1.000 dépasse la valeur disponible du BL BL1"],
            ["Frais fixes de commande isolés : 1.000 DT", "Dette PE1 : 1.000 dépasse la valeur disponible du BL AUTRE"],
        ):
            with self.subTest(anomalies=anomalies):
                source = verdict()
                source["ventilation"]["anomalies"] = anomalies
                self.assertEqual(normaliser(source), source)

    def test_deux_petits_residus_ne_passent_pas_sous_seuil_global(self):
        source = verdict(6)
        source["ventilation"]["anomalies"] = ["Frais fixes de commande isolés : 6.000 DT",
            "Dette PE1 : 3.000 dépasse la valeur disponible du BL BL1",
            "Dette PE2 : 3.000 dépasse la valeur disponible du BL BL1"]
        source["ventilation"]["livraisons"][0]["pieces"].append("PE2")
        self.assertEqual(normaliser(source), source)

    def test_aucun_verdict_ou_ventilation_absente_reste_identique(self):
        for source in (None, {}, {"etat": "ok"}, {"etat": "retard", "ventilation": None}):
            self.assertEqual(normaliser(source), source)
