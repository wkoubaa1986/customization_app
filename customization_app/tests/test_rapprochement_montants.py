"""Preuves de frais et de livraison totale sans changement de solde."""
from copy import deepcopy
from unittest import TestCase

from customization_app.dette_livree_moteur import ventiler_commande
from customization_app.rapprochement_montants import expliquer_rapprochement


def source():
    return {"commande": "SO", "client": "CLIENT", "total": 275.962, "montant_non_livre": 0,
            "complet": True, "fifo_fiable": True,
            "livraisons": [{"bl": "DN", "jour": "2026-11-12", "montant": 275.962}],
            "dettes": [{"piece": "PE", "montant": 276.962, "cibles": ["DN"], "preuve": "facture_bl"}],
            "couvertures": [], "anomalies": ["Frais fixes de commande isolés : 1.000 DT"],
            "frais_fixes": [{"doctype": "Sales Order", "name": "SO", "compte": "Timbre Fiscal",
                              "description": "Timbres Fiscaux", "montant": 1}]}


class TestExplicationRapprochement(TestCase):
    def expliquer(self, data, ventilation=None):
        ventilation = ventilation or ventiler_commande(data, "2026-12-10")
        avant = deepcopy((data, ventilation))
        r = expliquer_rapprochement(data, ventilation)
        self.assertEqual((data, ventilation), avant)
        self.assertAlmostEqual(r["frais_a_rapprocher"] + r["reste_a_expliquer"], ventilation["a_rapprocher"], places=9)
        self.assertTrue(set(data.get("anomalies", []) + ventilation.get("anomalies", [])) <= set(r["motifs"]))
        return r

    def test_timbre_facture_entierement_impayee_identifie_sans_ajouter_dette(self):
        r = self.expliquer(source())
        self.assertEqual((r["frais_identifies"], r["reste_a_expliquer"]), (1, 0))
        self.assertTrue(r["commande_entierement_livree"])
        self.assertIn("déjà compris", r["preuves"][0]["description"])
        self.assertEqual(r["preuves"][0]["documents"], [
            {"doctype": "Sales Order", "name": "SO"}, {"doctype": "Payment Entry", "name": "PE"},
            {"doctype": "Delivery Note", "name": "DN"}])

    def test_frais_affectes_a_commande_restent_inclus_dans_la_dette(self):
        data = source()
        data.update(company="SOCIETE", currency="TND")
        v = ventiler_commande(data, "2026-12-10")
        r = self.expliquer(data, v)
        self.assertEqual((v["total"], v["livree"], v["livree_non_datee"], v["a_rapprocher"]), (276.962, 276.962, 1, 0))
        self.assertEqual((r["frais_identifies"], r["frais_a_rapprocher"], r["reste_a_expliquer"]), (1, 0, 0))
        self.assertTrue(any("affect" in p["description"].lower() for p in r["preuves"]))

    def test_ancienne_commande_partiellement_payee_ne_soustrait_pas_timbre(self):
        data = source()
        data.update(total=26315.67, livraisons=[{"bl": "DN1", "jour": "2026-06-03", "montant": 1000},
                                            {"bl": "DN2", "jour": "2026-08-19", "montant": 25315.67}],
                    dettes=[{"piece": "PE-D", "montant": 32.72, "cibles": []}],
                    couvertures=[{"piece": "PE-C", "montant": 26283.95, "cibles": []}])
        r = self.expliquer(data)
        self.assertEqual((r["frais_identifies"], r["reste_a_expliquer"]), (0, 32.72))
        self.assertTrue(r["commande_entierement_livree"])
        self.assertIn("répartition", r["preuves"][0]["description"])
        self.assertTrue(any("part des frais" in m for m in r["motifs"]))

    def test_source_incomplete_pas_de_frais_confirme(self):
        data = source()
        data["fifo_fiable"] = False
        r = self.expliquer(data)
        self.assertEqual(r["frais_identifies"], 0)
        data["complet"] = False
        self.assertFalse(self.expliquer(data)["commande_entierement_livree"])

    def test_reference_contradictoire_pas_de_preuve_de_frais(self):
        data = source()
        data["dettes"][0]["cibles"] = ["AUTRE-DN"]
        r = self.expliquer(data)
        self.assertEqual(r["frais_identifies"], 0)
        self.assertFalse(r["commande_entierement_livree"])

    def test_taxe_d_autre_commande_ou_sans_compte_pas_identifiee(self):
        for champ, valeur in (("name", "AUTRE"), ("doctype", "Sales Invoice"), ("compte", "")):
            with self.subTest(champ=champ):
                data = source()
                data["frais_fixes"][0][champ] = valeur
                self.assertEqual(self.expliquer(data)["frais_identifies"], 0)

    def test_absence_egalite_exacte_pas_de_frais_identifie(self):
        data = source()
        data["dettes"][0]["montant"] = 277.962
        self.assertEqual(self.expliquer(data)["frais_identifies"], 0)
        data = source()
        data["livraisons"][0]["montant"] = 274.962
        self.assertEqual(self.expliquer(data)["frais_identifies"], 0)

    def test_montant_identifie_ne_depasse_jamais_a_rapprocher(self):
        data = source()
        v = ventiler_commande(data, "2026-12-10")
        v.update(livree=276.462, a_rapprocher=.5)
        self.assertEqual(self.expliquer(data, v)["frais_identifies"], 0)

    def test_sans_frais_ne_fabrique_pas_un_timbre(self):
        data = source()
        data.pop("frais_fixes")
        self.assertEqual(self.expliquer(data)["frais_identifies"], 0)

    def test_identites_invalides_conservent_tout_a_expliquer(self):
        for modification in ("piece_synthetique", "bl_sans_date", "client_different"):
            with self.subTest(modification=modification):
                data = source()
                v = ventiler_commande(data, "2026-12-10")
                if modification == "piece_synthetique":
                    data["dettes"][0]["piece"] = "solde:SO"
                elif modification == "bl_sans_date":
                    data["livraisons"][0]["jour"] = None
                else:
                    v["client"] = "AUTRE"
                r = self.expliquer(data, v)
                self.assertEqual((r["frais_identifies"], r["reste_a_expliquer"]), (0, 1))
                self.assertFalse(r["commande_entierement_livree"])

    def test_frais_repetes_pas_compte_deux_fois(self):
        data = source()
        data["frais_fixes"].append(dict(data["frais_fixes"][0]))
        data["dettes"][0]["montant"] = 277.962
        r = self.expliquer(data)
        self.assertEqual(r["frais_identifies"], 0)
        self.assertTrue(any("répétés" in m for m in r["motifs"]))

    def test_preuves_graph_documentees_sans_ecrire_les_lignes(self):
        data = source()
        data["preuves_rapprochement"] = [{"facture": "SI", "champ": "sales_order", "avant": "", "apres": "SO",
                                         "chemin": ["Sales Invoice Item:ROW.so_detail", "Sales Order Item:LINE.parent"]}]
        r = self.expliquer(data)
        self.assertEqual(len(r["preuves"]), 2)
        self.assertIn({"doctype": "Sales Invoice", "name": "SI"}, r["preuves"][1]["documents"])

    def test_ventilation_incoherente_refuse_la_certitude(self):
        data = source()
        v = ventiler_commande(data, "2026-12-10")
        v["total"] += 1
        self.assertEqual(self.expliquer(data, v)["frais_identifies"], 0)

    def test_montant_source_invalide_reste_explique_sans_certitude(self):
        data = source()
        v = ventiler_commande(data, "2026-12-10")
        data["frais_fixes"][0]["montant"] = float("nan")
        r = self.expliquer(data, v)
        self.assertEqual(r["frais_identifies"], 0)
        self.assertTrue(any("invalide" in m for m in r["motifs"]))

    def test_cfp_deux_frais_et_ancien_solde_non_reparti(self):
        premier = source()
        second = source()
        second.update(commande="SO2", total=102)
        second["livraisons"][0]["montant"] = 102
        second["dettes"][0]["montant"] = 103
        second["frais_fixes"][0]["name"] = "SO2"
        ancien = source()
        ancien.update(total=26315.67, livraisons=[{"bl": "DN1", "jour": "2026-06-03", "montant": 1000},
                                              {"bl": "DN2", "jour": "2026-08-19", "montant": 25315.67}],
                      dettes=[{"piece": "PE-D", "montant": 32.72, "cibles": []}],
                      couvertures=[{"piece": "PE-C", "montant": 26283.95, "cibles": []}])
        results = [self.expliquer(d) for d in (premier, second, ancien)]
        self.assertEqual(sum(r["frais_identifies"] for r in results), 2)
        self.assertEqual(sum(r["reste_a_expliquer"] for r in results), 32.72)
