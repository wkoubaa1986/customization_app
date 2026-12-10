"""Affectations à la commande source : montants conservés, aucune base ni date inventée."""
from copy import deepcopy
from decimal import Decimal
from unittest import TestCase

from customization_app.rapprochement_commandes import affecter_reliquat


JOUR = "2026-12-10"


def source():
    return {"commande": "SO", "client": "CLIENT", "company": "SOCIETE", "currency": "TND",
            "total": 275.962, "montant_non_livre": 0, "complet": True, "fifo_fiable": True,
            "livraisons": [{"bl": "DN", "jour": "2026-11-12", "montant": 275.962}],
            "dettes": [{"piece": "PE", "montant": 276.962, "cibles": ["DN"]}],
            "couvertures": [], "anomalies": ["Frais fixes de commande isolés : 1.000 DT"],
            "frais_fixes": [{"doctype": "Sales Order", "name": "SO", "compte": "Timbre Fiscal",
                              "description": "Timbres Fiscaux", "montant": 1}]}


def ventilation():
    return {"commande": "SO", "client": "CLIENT", "total": 276.962, "livree": 275.962,
            "non_livree": 0, "a_rapprocher": 1,
            "livraisons": [{"piece": "PE", "bl": "DN", "jour": "2026-11-12", "montant": 275.962}],
            "anomalies": ["Dette PE : 1.000 dépasse la valeur disponible du BL DN"]}


def ancienne_commande():
    donnees = source()
    donnees.update(total=26315.670,
        livraisons=[{"bl": "DN1", "jour": "2026-05-01", "montant": 100},
                    {"bl": "DN2", "jour": "2026-05-02", "montant": 100},
                    {"bl": "DN3", "jour": "2026-05-03", "montant": 26115.670}],
        dettes=[{"piece": "PE-D", "montant": 32.720, "cibles": []}],
        couvertures=[{"piece": "PE-P1", "montant": 101.180, "cibles": ["DN1"]},
                     {"piece": "PE-P2", "montant": 100.610, "cibles": ["DN2"]},
                     {"piece": "PE-P3", "montant": 26082.160, "cibles": []}])
    ventile = ventilation()
    ventile.update(total=32.720, livree=0, a_rapprocher=32.720, livraisons=[],
        anomalies=["Couverture PE-P1 : 1.180 hors valeur du BL ciblé",
                   "Couverture PE-P2 : 0.610 hors valeur du BL ciblé"])
    return donnees, ventile


class TestAffectationCommande(TestCase):
    def calculer(self, donnees=None, ventile=None, jour=JOUR):
        donnees = source() if donnees is None else donnees
        ventile = ventilation() if ventile is None else ventile
        avant = deepcopy((donnees, ventile))
        resultat = affecter_reliquat(donnees, ventile, jour)
        self.assertEqual((donnees, ventile), avant, "Les sources, affectations et anomalies doivent rester intactes")
        self.assertEqual(Decimal(str(resultat["montant"])),
                         sum((Decimal(str(a["montant"])) for a in resultat["affectations"]), Decimal(0)))
        self.assertTrue(all(a["montant"] > 0 and a["commande"] == donnees["commande"]
                            and a["methode"] == "commande_ttc_rapprochee" for a in resultat["affectations"]))
        self.assertTrue(all("jour" not in a and "bl" not in a and "limite" not in a for a in resultat["affectations"]))
        return resultat

    def refuser(self, donnees=None, ventile=None, jour=JOUR):
        resultat = self.calculer(donnees, ventile, jour)
        self.assertEqual((resultat["montant"], resultat["affectations"]), (0, []))
        self.assertTrue(resultat.get("motif_refus"))
        return resultat

    def test_timbre_residuel_affecte_sans_rededuire_part_deja_datee(self):
        resultat = self.calculer()
        self.assertEqual(resultat["montant"], 1)
        self.assertEqual([(a["piece"], a["montant"]) for a in resultat["affectations"]], [("PE", 1)])
        self.assertIn("276.962 DT", resultat["affectations"][0]["preuve"])

    def test_ancienne_commande_ttc_exact_malgre_depassements_sur_ses_bl(self):
        resultat = self.calculer(*ancienne_commande())
        self.assertEqual(resultat["montant"], 32.720)
        self.assertEqual([(a["piece"], a["montant"]) for a in resultat["affectations"]], [("PE-D", 32.720)])
        self.assertIn("26316.670 DT", resultat["affectations"][0]["preuve"])

    def test_cfp_32720_plus_deux_timbres_sans_deplacement_entre_commandes(self):
        anciens = ancienne_commande()
        deuxieme, v2 = source(), ventilation()
        troisieme, v3 = source(), ventilation()
        troisieme.update(commande="SO3", total=102)
        troisieme["livraisons"][0]["montant"] = 102
        troisieme["dettes"][0]["montant"] = 103
        troisieme["frais_fixes"][0]["name"] = "SO3"
        v3.update(commande="SO3", total=103, livree=102)
        v3["livraisons"][0]["montant"] = 102
        resultats = [self.calculer(d, v) for d, v in (anciens, (deuxieme, v2), (troisieme, v3))]
        self.assertEqual([r["montant"] for r in resultats], [32.720, 1, 1])
        self.assertEqual(sum(Decimal(str(r["montant"])) for r in resultats), Decimal("34.720"))

    def test_reliquats_distincts_par_piece_et_somme_conservee(self):
        donnees = source()
        donnees.update(total=100, livraisons=[{"bl": "A", "jour": "2026-11-01", "montant": 50},
                                            {"bl": "B", "jour": "2026-11-02", "montant": 50}],
            dettes=[{"piece": "PE1", "montant": 61, "cibles": []},
                    {"piece": "PE2", "montant": 40, "cibles": []}])
        ventile = ventilation()
        ventile.update(total=101, livree=75, a_rapprocher=26,
            livraisons=[{"piece": "PE1", "bl": "A", "jour": "2026-11-01", "montant": 50},
                        {"piece": "PE2", "bl": "B", "jour": "2026-11-02", "montant": 25}])
        resultat = self.calculer(donnees, ventile)
        self.assertEqual([(a["piece"], a["montant"]) for a in resultat["affectations"]], [("PE1", 11), ("PE2", 15)])

    def test_aucun_frais_invente_si_ttc_deja_exact_sans_frais(self):
        donnees, ventile = ancienne_commande()
        donnees["frais_fixes"] = []
        donnees["couvertures"][2]["montant"] -= 1
        self.assertEqual(self.calculer(donnees, ventile)["montant"], 32.720)

    def test_pas_de_tolérance_de_six_dinars_ni_meme_un_millime(self):
        for ecart in (6, .001):
            with self.subTest(ecart=ecart):
                donnees, ventile = ancienne_commande()
                donnees["couvertures"][2]["montant"] += ecart
                self.assertIn("exactement", self.refuser(donnees, ventile)["motif_refus"])

    def test_commande_soldee_nest_jamais_destination(self):
        donnees, ventile = source(), ventilation()
        donnees["dettes"] = []
        donnees["couvertures"] = [{"piece": "PE-C", "montant": 276.962, "cibles": []}]
        self.refuser(donnees, ventile)
        ventile.update(total=0, livree=0, a_rapprocher=0, livraisons=[])
        self.assertEqual(self.calculer(donnees, ventile), {"montant": 0.0, "affectations": []})

    def test_identites_et_metadonnees_source_requises(self):
        for champ in ("commande", "client", "company", "currency"):
            with self.subTest(champ=champ):
                donnees = source()
                donnees.pop(champ)
                self.refuser(donnees)
        for champ in ("commande", "client", "company", "currency"):
            with self.subTest(ventilation=champ):
                ventile = ventilation()
                ventile[champ] = "AUTRE"
                self.refuser(ventile=ventile)

    def test_sources_incompletes_et_retours_ambigus_refuses(self):
        for champ, valeur in (("complet", False), ("fifo_fiable", False), ("montant_non_livre", 1), ("docstatus", 2)):
            with self.subTest(champ=champ):
                donnees = source()
                donnees[champ] = valeur
                donnees["anomalies"].append("Retour non rattachable à sa livraison d'origine")
                self.refuser(donnees)

    def test_bl_futur_date_absente_ou_valeur_incomplete_refuses(self):
        for champ, valeur in (("jour", "2026-12-11"), ("jour", None), ("jour", "2026-02-31"),
                              ("montant", 275.961), ("is_return", 1), ("company", "AUTRE")):
            with self.subTest(champ=champ, valeur=valeur):
                donnees = source()
                donnees["livraisons"][0][champ] = valeur
                self.refuser(donnees)
        donnees = source()
        donnees["livraisons"].append(deepcopy(donnees["livraisons"][0]))
        self.refuser(donnees)

    def test_piece_synthetique_etrangere_dupliquee_et_cible_hors_commande_refusees(self):
        for groupe in ("dettes", "couvertures"):
            for champ, valeur in (("piece", "solde:SO"), ("cibles", ["AUTRE-DN"]),
                                  ("commande", "AUTRE-SO"), ("piece_type", "Sales Invoice")):
                with self.subTest(groupe=groupe, champ=champ):
                    donnees, ventile = ancienne_commande()
                    donnees[groupe][0][champ] = valeur
                    self.refuser(donnees, ventile)
            donnees, ventile = ancienne_commande()
            donnees[groupe].append(deepcopy(donnees[groupe][0]))
            self.refuser(donnees, ventile)
        donnees, ventile = ancienne_commande()
        donnees["couvertures"][0]["piece"] = "PE-D"
        self.refuser(donnees, ventile)

    def test_frais_documentes_positifs_sur_commande_uniquement(self):
        for champ, valeur in (("doctype", "Sales Invoice"), ("name", "AUTRE-SO"), ("compte", ""),
                              ("montant", -1), ("montant", 0), ("montant", "NaN")):
            with self.subTest(champ=champ, valeur=valeur):
                donnees = source()
                donnees["frais_fixes"][0][champ] = valeur
                self.refuser(donnees)

    def test_frais_copies_ne_comptent_pas_deux_fois_meme_si_egalite_apparente(self):
        donnees, ventile = source(), ventilation()
        donnees["frais_fixes"].append(deepcopy(donnees["frais_fixes"][0]))
        donnees["dettes"][0]["montant"] += 1
        ventile["total"] += 1
        ventile["a_rapprocher"] += 1
        self.assertIn("répétés", self.refuser(donnees, ventile)["motif_refus"])

    def test_affectations_deja_datees_incoherentes_refusees(self):
        for champ, valeur in (("piece", "AUTRE-PE"), ("bl", "AUTRE-DN"), ("jour", "2026-11-13"),
                              ("montant", 277), ("montant", -1), ("montant", "Infinity")):
            with self.subTest(champ=champ, valeur=valeur):
                ventile = ventilation()
                ventile["livraisons"][0][champ] = valeur
                self.refuser(ventile=ventile)
        ventile = ventilation()
        ventile["livraisons"].append(deepcopy(ventile["livraisons"][0]))
        self.refuser(ventile=ventile)

    def test_somme_globale_juste_ne_masque_pas_piece_suraffectee(self):
        donnees = source()
        donnees["dettes"] = [{"piece": "PE1", "montant": 10, "cibles": ["DN"]},
                              {"piece": "PE2", "montant": 266.962, "cibles": ["DN"]}]
        ventile = ventilation()
        ventile["livraisons"] = [
            {"piece": "PE1", "bl": "DN", "jour": "2026-11-12", "montant": 20},
            {"piece": "PE2", "bl": "DN", "jour": "2026-11-12", "montant": 255.962}]
        self.assertIn("par pièce", self.refuser(donnees, ventile)["motif_refus"])

    def test_dette_ou_couverture_negative_ou_non_finie_nest_pas_absorbee(self):
        for groupe in ("dettes", "couvertures"):
            for valeur in (-1, "NaN", "Infinity", None):
                with self.subTest(groupe=groupe, valeur=valeur):
                    donnees, ventile = ancienne_commande()
                    donnees[groupe][0]["montant"] = valeur
                    self.refuser(donnees, ventile)

    def test_categories_incoherentes_ne_creent_pas_daffectation(self):
        for champ, valeur in (("total", 277), ("livree", 276), ("non_livree", 1), ("a_rapprocher", 2),
                              ("a_rapprocher", -1), ("a_rapprocher", "NaN")):
            with self.subTest(champ=champ):
                ventile = ventilation()
                ventile[champ] = valeur
                self.refuser(ventile=ventile)

    def test_date_analyse_et_montants_invalides_refuses(self):
        self.refuser(jour="hier")
        for cle in ("total", "montant_non_livre"):
            for valeur in (None, -1, "NaN", "Infinity", True):
                with self.subTest(cle=cle, valeur=valeur):
                    donnees = source()
                    donnees[cle] = valeur
                    self.refuser(donnees)
