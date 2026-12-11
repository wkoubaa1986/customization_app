"""Une dette reconnue sur commande ne devient pas une échéance inventée."""
from datetime import date
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from customization_app import badge_compte_pro as B
from customization_app import badges_client as BC
from customization_app import profils_paiement as profils


REGLE = {"jours_dette": 15, "jours_echeance": 90}
CONFIG = {"groupes": {"Compte Pro": REGLE}, "accords": {}, "defaut": None}
JOUR = date(2026, 12, 10)


def source(couvertures=None):
    couvertures = couvertures or []
    return {"commande": "SO", "client": "C", "total": 100, "fifo_fiable": True,
            "livraisons": [{"bl": "BL", "jour": "2026-11-01", "montant": 100}],
            "couvertures": couvertures, "dettes": [{"piece": "DETTE", "montant": 101 - sum(c["montant"] for c in couvertures)}]}


def ventilation(non_datee=101, dates=None):
    dates = dates or []
    total = non_datee + sum(l["montant"] for l in dates)
    return {"commande": "SO", "client": "C", "total": total, "livree": total,
            "livree_non_datee": non_datee, "non_livree": 0, "a_rapprocher": 0,
            "anomalies": [], "livraisons": dates, "affectations_commandes": [
                {"commande": "SO", "piece": "DETTE", "montant": non_datee,
                 "methode": "commande_ttc_rapprochee", "preuve": "TTC rapproché"}]}


class TestDetteReconnueSansDate(TestCase):
    def test_reliquat_non_date_ne_cree_pas_un_retard_ancien(self):
        termes, doute = B.evaluer_vente(source(), lambda _: REGLE, {}, JOUR, ventilation())
        self.assertTrue(doute)
        self.assertEqual(sum(t["ouvert"] for t in termes), 0)
        self.assertEqual(sum(t["tardif"] for t in termes), 0)
        self.assertEqual(sum(t["reste"] for t in termes), 0)
        resultat = B.classer(termes, 0, doute, 101, JOUR, non_datee=101)
        self.assertEqual(resultat["badge"], B.RAPPROCHER)
        self.assertIn("101.000 DT", resultat["detail"])
        self.assertNotIn("dans le délai", resultat["detail"])

    def test_paiement_generique_ne_reconstitue_pas_une_date_pour_reliquat(self):
        couverture = {"piece": "PE", "jour": "2026-12-01", "montant": 50, "cibles": []}
        pieces = {"PE": frappe._dict(mode_of_payment="Espèces")}
        termes, doute = B.evaluer_vente(source([couverture]), lambda _: REGLE, pieces, JOUR,
                                      ventilation(non_datee=51))
        self.assertTrue(doute)
        self.assertEqual(sum(t["tardif"] for t in termes), 0)

    def test_paiement_natif_tardif_reste_prouve(self):
        couverture = {"piece": "PE", "jour": "2026-12-01", "montant": 50, "cibles": ["BL"]}
        pieces = {"PE": frappe._dict(mode_of_payment="Espèces")}
        termes, doute = B.evaluer_vente(source([couverture]), lambda _: REGLE, pieces, JOUR,
                                      ventilation(non_datee=51))
        self.assertEqual(sum(t["tardif"] for t in termes), 50)
        self.assertEqual(sum(t["ouvert"] for t in termes), 0)
        self.assertEqual(B.classer(termes, 0, doute, 51, JOUR, non_datee=51)["badge"], "À surveiller")

    def test_solde_prouve_et_paiement_tardif_sur_meme_echeance_un_seul_incident(self):
        couverture = {"piece": "PE", "jour": "2026-12-01", "montant": 50, "cibles": ["BL"]}
        vente = source([couverture])
        v = ventilation(non_datee=1, dates=[{"bl": "BL", "jour": "2026-11-01", "montant": 50, "piece": "DETTE"}])
        termes, _ = B.evaluer_vente(vente, lambda _: REGLE, {"PE": frappe._dict(mode_of_payment="Espèces")}, JOUR, v)
        ouvertes = B.echeances_ouvertes_rapprochees(vente, CONFIG, None, JOUR, v, groupe="Compte Pro")
        fusion = B._fusionner_echeances(termes + ouvertes)
        self.assertEqual(len(fusion), 1)
        self.assertEqual((fusion[0]["tardif"], fusion[0]["ouvert"]), (100, 50))
        self.assertEqual(B.classer(fusion, 0, True, 51, JOUR, non_datee=1)["badge"], B.RETARD)

    def test_echeances_ouvertes_ne_contiennent_pas_la_part_non_datee(self):
        v = ventilation(non_datee=34.720)
        self.assertEqual(B.echeances_ouvertes_rapprochees(source(), CONFIG, None, JOUR, v, groupe="Compte Pro"), [])
        self.assertEqual(v["livraisons"], [])
        self.assertEqual(v["livree"], 34.720)

    def test_impaye_et_perte_restant_prioritaires(self):
        for impaye, perte in ((10, 0), (0, 10)):
            with self.subTest(impaye=impaye, perte=perte):
                self.assertEqual(B.classer([], impaye, True, 100, JOUR, perte=perte, non_datee=34.720)["badge"],
                                 "Attention impayé")

    def test_meme_un_petit_reliquat_non_date_demande_verification(self):
        self.assertEqual(B.classer([], 0, False, 1, JOUR, non_datee=1)["badge"], B.RAPPROCHER)

    def test_derniere_facture_avec_date_de_remise_a_verifier(self):
        dernier = dict(facture="F2", depart="2026-09-30", limite_remise="2026-10-15",
                       reception_manquante=dict(piece="PE2", date_banque="2026-11-02"))
        ancien = dict(dernier, depart="2026-06-30", facture="F1")
        for rejet, attendu in [(False, B.RAPPROCHER), (True, "À surveiller")]:
            badge = B.classer([], 0, True, 0, JOUR, rejet_regle=rejet, remises_a_verifier=[dernier, ancien])
            self.assertEqual(badge["badge"], attendu)
            for texte in ("2 factures", "F2", "PE2", "15/10/2026", "02/11/2026"):
                self.assertIn(texte, badge["detail"])
            self.assertNotIn("F1", badge["detail"])
            self.assertEqual(badge["infobulle"]["remise_a_verifier"]["piece"], "PE2")

    def test_facture_mensuelle_echue_garde_son_retard_independant(self):
        facture = frappe._dict(name="INV", posting_date="2026-10-01", due_date="2026-11-01",
                               payment_terms_template=profils.MODELES_FACTURE["facture_30"])
        source_non_datee = source()
        source_non_datee["dettes"][0]["montant"] = 34.720
        db = MagicMock()
        db.sql_list.return_value = ["SO"]

        def lire(doctype, **kwargs):
            if doctype == "Sales Invoice":
                return [facture]
            if doctype in ("Bank Account", "POS Invoice", "Perte Dette Client"):
                return []
            raise AssertionError(doctype)

        with patch.object(frappe, "db", db), patch.object(frappe, "get_all", side_effect=lire), \
             patch("customization_app.api._repartition_par_compte", return_value={"total": 54.720}), \
             patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(0, 0, [])), \
             patch("customization_app.rapport_prime._dettes_ouvertes", return_value={"SO": {"montant": 34.720}}), \
             patch.object(B.PP, "regles", return_value=CONFIG), \
             patch.object(B, "_liens_factures", return_value=({"INV":{"SO-MENSUELLE":100}}, set())), \
             patch.object(B, "accords_valides", return_value={}), \
             patch.object(B, "lire_commandes", return_value={"SO": source_non_datee}), \
             patch.object(B, "_ventilation_ouverte", return_value=ventilation(non_datee=34.720)), \
             patch.object(B, "lire_factures", return_value={"INV": {"etat": "hors", "montant_hors": 20,
                 "premier_retard": "2026-11-01", "limite": "2026-11-01", "montant_retard_total": 20,
                 "solde": 20, "retard": 39}}):
            resultat = B.paiement("C", JOUR, groupe="Compte Pro")
        self.assertEqual(resultat["badge"], B.RETARD)
        self.assertIn("Solde en retard de 20.000 DT", resultat["detail"])
        self.assertIn("34.720 DT affectés", resultat["detail"])
        db.set_value.assert_not_called()
        db.commit.assert_not_called()


class TestBadgeSelonProfil(TestCase):
    def test_avoir_affecte_a_sa_date_et_retour_apres_reglement_integral(self):
        vente = dict(source(), dettes=[], total=95, bls_avec_retour=["BL"])
        avoir = frappe._dict(commande="SO", piece="JE", ttc=100, montant=100, jour=date(2026, 11, 1))
        with patch.object(frappe.db, "sql", return_value=[avoir]):
            B._reglements_directs({"SO": vente}, "C", JOUR)
        self.assertEqual(B.evaluer_vente(vente, lambda _: REGLE, {}, JOUR), ([], False))
        vente = dict(source(), dettes=[])
        avoir.jour = date(2026, 11, 22)
        with patch.object(frappe.db, "sql", return_value=[avoir]):
            B._reglements_directs({"SO": vente}, "C", JOUR)
        termes, doute = B.evaluer_vente(vente, lambda _: REGLE, {}, JOUR)
        self.assertFalse(doute)
        self.assertEqual((termes[0]["tardif"], termes[0]["retard"], termes[0]["reste"]), (100, 6, 0))

    def test_especes_affectees_le_jour_de_la_vente_malgre_la_ligne_negative(self):
        for montant, doute in [(100, False), (95, True)]:
            with self.subTest(montant=montant):
                vente = dict(source([dict(piece="PE", jour="2026-11-01", montant=montant, cibles=[])]),
                             total=100, fifo_fiable=False, dettes=[])
                vente["livraisons"][0]["montant"] = 110
                recu = frappe._dict(commande="SO", piece="PE", jour=date(2026, 11, 1), ttc=100)
                with patch.object(frappe.db, "sql", side_effect=[[], [recu]]):
                    B._reglements_directs({"SO": vente}, "C", JOUR)
                self.assertEqual(B.evaluer_vente(vente, lambda _: REGLE, {}, JOUR), ([], doute))

    def test_retour_apres_paiement_integral_en_especes(self):
        vente = dict(source([dict(piece="PE", jour="2026-11-01", montant=100, cibles=[])]),
                     total=90, bls_avec_retour=["BL"], dettes=[])
        vente["livraisons"][0]["montant"] = 90
        recu = frappe._dict(commande="SO", piece="PE", jour=date(2026, 11, 1), ttc=100)
        with patch.object(frappe.db, "sql", side_effect=[[], [recu]]):
            B._reglements_directs({"SO": vente}, "C", JOUR)
        self.assertEqual(B.evaluer_vente(vente, lambda _: REGLE, {}, JOUR), ([], False))

    def test_titre_collecte_par_economiq_date_sur_la_piece(self):
        vente = dict(source([dict(piece="PE", jour="2026-11-10", montant=100, cibles=["BL"])]), dettes=[])
        for mode in ("Chèque", "Traite bancaire LC"):
            p = frappe._dict(name="PE", mode_of_payment=mode, paid_to=B.COMPTE_ECONOMIQ,
                             en_banque=False, reference_date="2027-01-01")
            with self.subTest(mode=mode), patch.object(frappe.db, "sql_list", return_value=["PE"]) as gl:
                pieces = {"PE": p}
                self.assertEqual(B.evaluer_vente(vente, lambda _: REGLE, pieces, JOUR), ([], True))
                p.collecte_economiq = p.name in B._titres_collectes_economiq(pieces, "C", JOUR)
                self.assertEqual(gl.call_args.args[1], (("PE",), "C", JOUR))
                termes, doute = B.evaluer_vente(vente, lambda _: REGLE, pieces, JOUR)
                self.assertEqual((doute, termes[0]["tardif"], termes[0]["reste"]), (False, 0, 0))

    def test_paiements_groupes_avec_deux_echeances_distinctes(self):
        dates = [(date(2026, 1, 6), 1), (date(2026, 1, 7), 112)]
        def comptant(_):
            return {"jours_dette": 0, "jours_echeance": 0}
        def terme(montant, jour, encaissements):
            vente = dict(total=montant, livraisons=[dict(bl="BL", jour=jour, montant=montant)])
            return B._terme_facture_groupee(vente, comptant, encaissements)
        premier = terme(50, "2026-01-05", dates)
        second = terme(63, "2026-01-06", dates)
        self.assertEqual((premier["tardif"], second["tardif"]), (0, 0))
        self.assertEqual(B.classer([premier, second], 0, False, 0, JOUR)["badge"], "")
        dates = [(date(2026, 1, 11), 1), (date(2026, 1, 12), 112)]
        premier = terme(50, "2026-01-05", dates)
        second = terme(63, "2026-01-06", dates)
        self.assertEqual((premier["tardif"], premier["retard"], second["tardif"], second["retard"]), (50, 7, 62, 6))
        self.assertEqual(B.classer([premier, second], 0, False, 0, JOUR)["badge"], "Mauvais payeur")
        # Si 49 DT étaient déjà payés, la première commande pourrait avoir entre 1 et 50 DT en retard.
        dates = [(date(2026, 1, 5), 49), (date(2026, 1, 12), 64)]
        self.assertIsNone(terme(50, "2026-01-05", dates))
        self.assertEqual(terme(63, "2026-01-07", dates)["tardif"], 0)

    def test_ecart_ancien_et_echeance_de_janvier_sur_bl_de_decembre(self):
        vente = dict(source(), dettes=[], fifo_fiable=False)
        vente["livraisons"][0]["jour"] = "2025-12-20"
        self.assertEqual(B.evaluer_vente(vente, lambda _: {"jours_dette": 7, "jours_echeance": 7}, {}, JOUR), ([], False))
        self.assertEqual(B.evaluer_vente(vente, lambda _: {"jours_dette": 7, "jours_echeance": 15}, {}, JOUR),
                         ([], True))
        vente.update(fifo_fiable=True, couvertures=[dict(piece="CASH", montant=100, jour="2026-01-15", cibles=[])])
        lignes, doute = B.evaluer_vente(vente, lambda _: {"jours_dette": 15, "jours_echeance": 15},
                                         {"CASH": frappe._dict(mode_of_payment="Espèces")}, JOUR)
        self.assertFalse(doute)
        self.assertEqual(B.classer(lignes, 0, doute, 0, JOUR)["badge"], "À surveiller")

    def test_dette_du_jour_avec_ancienne_traite_encaissee(self):
        ancienne = dict(source([dict(piece="TRAITE", jour="2026-12-01", montant=100, cibles=[])]), dettes=[])
        actuelle = dict(source(), dettes=[dict(montant=100, nature="Dettes", jour=JOUR)],
                        livraisons=[dict(bl="NOUVEAU", montant=100, jour=JOUR)])
        piece = frappe._dict(name="TRAITE", mode_of_payment="Chèque", paid_to="Banque",
                             clearance_date="2026-12-01")
        with patch.object(frappe.db, "sql_list", return_value=["A", "B"]), \
                patch.object(frappe, "get_all", side_effect=lambda dt, **kw: [piece] if dt == "Payment Entry" else []), \
                patch.object(B, "accords_valides", return_value={}), \
                patch.object(B, "lire_commandes", return_value={"A": ancienne, "B": actuelle}), \
                patch.object(B, "comptes_bancaires_reglement", return_value={"Banque"}), \
                patch.object(B, "_ventilation_ouverte", return_value={}), \
                patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(0, 0, [])), \
                patch("customization_app.api._repartition_par_compte", return_value={"total": 100}), \
                patch("customization_app.rapport_prime._dettes_ouvertes", return_value={}):
            def badge(jour=JOUR):
                return B.paiement("C", jour, config=CONFIG, groupe="Compte Pro", decisions_pertes={})
            r = badge()
            self.assertEqual(r["badge"], "Dette en cours")
            self.assertIn("titres déjà encaissés", r["detail"])
            self.assertEqual(badge(date(2026, 12, 11))["badge"], "Dette en cours")
            self.assertEqual(badge(date(2026, 12, 30))["badge"], "Dette en cours")
            retard = badge(date(2026, 12, 31))
            self.assertEqual((retard["badge"], retard["infobulle"]["retard_max_jours"]), (B.RETARD, 6))
            actuelle["dettes"][0]["jour"] = "2026-12-09"
            self.assertEqual(badge()["badge"], B.RAPPROCHER)
            actuelle["dettes"][0]["jour"] = JOUR
            piece.paid_to = "Inconnu"
            self.assertEqual(badge()["badge"], B.RAPPROCHER)

    def test_decision_neutre_sur_la_seule_piece_designee(self):
        debut = "2026-11-01"
        vente = dict(source(), total=100, dettes=[], couvertures=[
            dict(piece="ARGENT", jour="2026-11-22", montant=40, cibles=["BL"]),
            dict(piece="PERTE", jour="2026-12-10", montant=60, cibles=["BL"])])
        pieces = {"ARGENT": frappe._dict(mode_of_payment="Espèces"),
                  "PERTE": frappe._dict(mode_of_payment=B.perte_dette.MODE_PERTE, perte_neutre=True)}
        vente["livraisons"] = [dict(bl="BL", jour=debut, montant=100)]
        termes, doute = B.evaluer_vente(vente, lambda _: REGLE, pieces, JOUR)
        self.assertFalse(doute)
        self.assertEqual((termes[0]["reste"], termes[0]["ouvert"], termes[0]["tardif"]), (0, 0, 40))
        pieces["PERTE"].perte_neutre = False
        self.assertEqual(B.evaluer_vente(vente, lambda _: REGLE, pieces, JOUR), ([], True))

    def test_impact_retenu_une_fois_a_sa_date_meme_sous_le_seuil(self):
        decisions = {nom: dict(impact=impact, montant=montant, date_perte=date_perte) for nom, impact, montant, date_perte in
                     [("PERTE", True, 0.485, JOUR), ("NEUTRE", False, 120, JOUR),
                      ("FUTURE", True, 300, "2026-12-11")]}
        with patch.object(B.perte_dette, "decisions", return_value=decisions) as lire, \
                patch("customization_app.api._repartition_par_compte", return_value={"total": 0}), \
                patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(0, 0, [])):
            badge = B.paiement("Client", JOUR)
        lire.assert_called_once_with("Client")
        self.assertEqual((badge["badge"], badge["dette"]), ("Attention impayé", 0))
        self.assertIn("0.485 DT", badge["detail"])
        self.assertNotIn("sans provision", badge["detail"])

    def test_perte_integrale_ne_demande_aucune_date_meme_si_la_repartition_est_inconnue(self):
        couverture = dict(piece="PERTE", jour="2026-12-10", montant=100, cibles=[])
        vente = dict(source([couverture]), dettes=[], fifo_fiable=False)
        pieces = {"PERTE": frappe._dict(mode_of_payment=B.perte_dette.MODE_PERTE, perte_neutre=True)}
        self.assertEqual(B.evaluer_vente(vente, lambda _: REGLE, pieces, JOUR), ([], False))
        couverture["montant"] = 80
        self.assertEqual(B.evaluer_vente(vente, lambda _: REGLE, pieces, JOUR), ([], True))

    def test_perte_ou_dette_native_sous_le_seuil(self):
        for mode in ("Perte de paiement", "Dette non payée"):
            pieces = {"PE": frappe._dict(mode_of_payment="Espèces"), "ECART": frappe._dict(mode_of_payment=mode)}
            for montant in (4.999, 5, 9):
                with self.subTest(mode=mode, montant=montant):
                    vente = dict(source([dict(piece="PE", jour="2026-11-02", montant=100-montant, cibles=[]),
                                         dict(piece="ECART", jour="2026-12-01", montant=montant, cibles=[])]), dettes=[])
                    termes, doute = B.evaluer_vente(vente, lambda _: REGLE, pieces, JOUR)
                    self.assertEqual(doute, montant >= B.PP.SEUIL)
                    if not doute:
                        self.assertEqual((termes[0]["reste"], termes[0]["tardif"]), (0, 0))

    def test_ecriture_affectee_datee_et_piece_manquante(self):
        couverture = dict(piece="JV", piece_type="Journal Entry", jour="2026-11-23", montant=100, cibles=["BL"])
        vente = dict(source([couverture]), dettes=[])
        termes, doute = B.evaluer_vente(vente, lambda _: REGLE, {}, JOUR)
        self.assertFalse(doute)
        self.assertEqual((termes[0]["reste"], termes[0]["tardif"], termes[0]["retard"]), (0, 100, 7))
        couverture["piece_type"] = "Payment Entry"
        self.assertEqual(B.evaluer_vente(vente, lambda _: REGLE, {}, JOUR), ([], True))

    def test_facture_groupee_avoir_et_arrondi_par_ligne(self):
        factures = [frappe._dict(name="FAC")]
        avoir = frappe._dict(name="AV", return_against="FAC")
        resolution = dict(commandes={"FAC": ["A", "B"], "AV": ["B"]}, factures_fiables={"FAC": True, "AV": True},
                          lignes={i: dict(facture=f, sales_order=c) for i, f, c in
                                  [("L1", "FAC", "A"), ("L2", "FAC", "B"), ("L3", "AV", "B")]})
        with patch.object(frappe, "get_all", return_value=[avoir]), \
                patch.object(B, "charger_liens_factures", return_value=resolution), \
                patch.object(frappe.db, "sql", side_effect=[[("L1", 99.999), ("L2", 100), ("L3", -10)],
                                                             [("A", 100), ("B", 100)]]) as sql:
            self.assertEqual(B._couvertes_par_montants({"A", "B"}, factures, "C", JOUR), {"A"})
            resolution["factures_fiables"]["AV"] = False
            self.assertEqual(B._couvertes_par_montants({"A", "B"}, factures, "C", JOUR), set())
            self.assertEqual(sql.call_count, 2)

    def test_dette_non_livree_et_solde_supplementaire_inexplique(self):
        vente = dict(source(), livraisons=[], dettes=[dict(montant=100)])
        with patch.object(frappe.db, "sql_list", side_effect=[[], ["SO"], [], ["SO"]]), \
                patch.object(frappe, "get_all", return_value=[]), patch.object(B, "accords_valides", return_value={}), \
                patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(0, 0, [])), \
                patch("customization_app.api._repartition_par_compte", side_effect=[{"total": 100}, {"total": 105}]), \
                patch("customization_app.rapport_prime._dettes_ouvertes", return_value={"SO": {"montant": 100}}), \
                patch.object(B, "lire_commandes", return_value={"SO": vente}) as lire, \
                patch.object(B, "_ventilation_ouverte", return_value={"non_livree": 100}):
            premier = B.paiement("C", JOUR, config=CONFIG, groupe="Compte Pro")
            self.assertEqual((premier["badge"], premier["dette"]), ("Dette en cours", 100))
            self.assertIn("100.000 DT de commande non livrée", premier["detail"])
            self.assertEqual(lire.call_args.args[0], ["SO"])
            self.assertEqual(B.paiement("C", JOUR, config=CONFIG, groupe="Compte Pro")["badge"], B.RAPPROCHER)

    def test_retenue_attendue_seulement_sur_la_piece_rapprochee(self):
        vente = dict(source([dict(piece="PE", montant=9900, jour="2026-11-01", cibles=[])]), factures=["FAC"])
        preuve = dict(piece_doctype="Sales Invoice", piece="FAC", montant=100, ttc=10000)
        reglement = frappe._dict(mode_of_payment="Virement", en_banque=True)
        def detecter():
            return B._retenue_attendue(vente, {"livree": 100, "total": 100}, {"PE": reglement},
                                       JOUR, lambda: [preuve], {"FAC": {"SO": 100}})
        self.assertEqual(detecter(), 100)
        for changements in ({"certificat_recu": "CERT"}, {"montant": 99}, {"piece": "AUTRE"}, {"ttc": 10010}):
            with self.subTest(changements=changements), patch.dict(preuve, changements):
                self.assertEqual(detecter(), 0)
        reglement.en_banque = False
        self.assertEqual(detecter(), 0)

    def test_retenue_imputee_et_cheque_selon_son_encaissement(self):
        vente = dict(source([
            dict(piece="CHEQUE", montant=90, jour="2026-11-04", cibles=["BL"]),
            dict(piece="RETENUE", montant=10, jour="2026-11-30", cibles=["BL"]),
        ]), dettes=[])
        cheque = frappe._dict(mode_of_payment="Chèque", en_banque=True, custom_reception_reglement_le="2026-11-04")
        pieces = {"CHEQUE": cheque, "RETENUE": frappe._dict(mode_of_payment=B.RAS_MODE)}

        def bilan(jour):
            termes, doute = B.evaluer_vente(vente, lambda _: REGLE, pieces, jour)
            self.assertFalse(doute)
            return termes[0], B.classer(termes, 0, doute, 0, jour)["badge"]

        terme, badge = bilan(JOUR)
        self.assertEqual((terme["reste"], terme["tardif"], badge), (0, 0, ""))
        cheque.update(en_banque=False, paid_to=B.PP.PORTEFEUILLES[0])
        terme, badge = bilan(JOUR)
        self.assertEqual((terme["a_encaisser"], badge), (90, "Dette en cours"))
        cheque.update(en_banque=True, clearance_date="2027-02-05")
        terme, badge = bilan(date(2027, 2, 5))
        self.assertEqual((terme["tardif"], badge), (90, "À surveiller"))

    def test_retenue_ne_solde_que_le_montant_impute(self):
        vente = dict(source([dict(piece="RETENUE", montant=10, jour="2026-11-01", cibles=["BL"])]),
                     dettes=[dict(montant=90)])
        termes, doute = B.evaluer_vente(vente, lambda _: REGLE, {"RETENUE": frappe._dict(mode_of_payment=B.RAS_MODE)}, JOUR)
        self.assertFalse(doute)
        self.assertEqual((termes[0]["reste"], termes[0]["ouvert"]), (90, 90))
        self.assertEqual(B.classer(termes, 0, doute, 90, JOUR)["badge"], "En retard")

    def test_tous_les_clients_suivent_les_echeances_meme_sans_accord_explicitement_saisi(self):
        attendu = {"badge": B.RETARD, "detail": "Échéance dépassée.", "dette": 50}
        with patch.object(B, "paiement", return_value=attendu), patch.object(B, "clients_avec_achat") as achats:
            for client in ("Particulier", "Technicien", "Sans groupe"):
                self.assertEqual(BC.paiement_en_direct(client, politique={}), attendu)
                self.assertEqual(BC.paiement_en_direct(client, politique={}, sous_profil=set(), acheteurs=set()), attendu)
            achats.assert_not_called()

    def test_deux_etats_sans_incident_et_parite_avec_le_lot(self):
        with patch.object(B, "paiement", return_value={"badge":"", "detail":"", "dette":0}):
            for verifie, attendu in ((set(), BC.AUCUN_ACHAT), ({"Client"}, BC.EN_REGLE)):
                with self.subTest(attendu=attendu), patch.object(B, "clients_avec_achat", return_value=verifie) as lire:
                    direct = BC.paiement_en_direct("Client")
                    lot = BC.paiement_en_direct("Client", acheteurs=verifie)
                    self.assertEqual((direct["badge"], lot), (attendu, direct))
                    lire.assert_called_once_with("Client")

    def test_achat_sans_limite_d_anciennete_dans_tous_les_canaux(self):
        docs = ("Delivery Note", "Sales Invoice", "POS Invoice", "Sales Order")
        for preuve in (*docs, None):
            with self.subTest(preuve=preuve), patch.object(frappe, "get_all",
                    side_effect=lambda dt, **kw: ["C"] if dt == preuve else []) as lire:
                self.assertEqual(B.clients_avec_achat("C", JOUR), {"C"} if preuve else set())
                for appel in lire.call_args_list:
                    dt, = appel.args
                    filtres = appel.kwargs["filters"]
                    self.assertEqual((filtres["docstatus"], filtres["base_grand_total"], filtres["customer"]), (1, [">",0], "C"))
                    if dt == "Sales Order":
                        self.assertEqual(filtres["transaction_date"], ["<=", JOUR])
                        self.assertEqual(filtres["custom_type_de_transaction"], "Vente directe sans BL et Facture")
                        self.assertEqual(filtres["custom_retour_colis"], 0)
                    else:
                        self.assertEqual((filtres["posting_date"], filtres["is_return"]), (["<=", JOUR], 0))
                        if dt != "Delivery Note":
                            self.assertEqual(filtres["is_opening"], ["!=", "Yes"])
                if not preuve:
                    self.assertEqual([a.args[0] for a in lire.call_args_list], list(docs))

    def test_deux_commandes_du_meme_client_gardent_leurs_conditions(self):
        base = {"jours_dette": 0, "jours_echeance": 0}
        config = {"groupes": {"Technicien": dict(base, profil_paiement="livraison_7"),
                              "Compte Pro": dict(base, profil_paiement="livraison_30")}, "accords": {}}
        ventes = {c: dict(source(), commande=c, total=100, dettes=[dict(montant=100)],
                          livraisons=[dict(bl="BL-"+c, jour="2026-11-27", montant=100)]) for c in ("A","B")}
        fige = profils.appliquer_profil(dict(base, profil_paiement="livraison_30", accord_commande=True))
        with patch.object(frappe.db, "sql_list", return_value=list(ventes)), patch.object(frappe, "get_all", return_value=[]), \
                patch("customization_app.api._repartition_par_compte", return_value={"total":200}), \
                patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(0,0,[])), \
                patch("customization_app.rapport_prime._dettes_ouvertes", return_value={}), \
                patch.object(B, "accords_valides", return_value={"B":fige}), \
                patch.object(B, "lire_commandes", return_value=ventes), patch.object(B, "_ventilation_ouverte", return_value={}):
            resultat = B.paiement("C", JOUR, config=config, groupe="Technicien")
            self.assertEqual(resultat["badge"], B.RETARD)
            self.assertIn("100.000 DT", resultat["detail"])
            self.assertIn("BL-A · Règle de groupe", resultat["detail"])
            self.assertIn("04/12/2026", resultat["detail"])
            config["accords"]["C"] = dict(base, profil_paiement="livraison_15")
            self.assertEqual(B.paiement("C", JOUR, config=config, groupe="Technicien")["badge"], "Dette en cours")
            fige.update(profils.appliquer_profil(dict(base, profil_paiement="comptant", accord_commande=True)))
            resultat = B.paiement("C", JOUR, config=config, groupe="Technicien")
            self.assertEqual(resultat["badge"], B.RETARD)
            self.assertIn("BL-B · Accord de la commande", resultat["detail"])

    def test_facture_ouverte_dans_le_delai_sans_piece_de_dette(self):
        terme = dict(facture="FAC", reste=50, ouvert=0, tardif=0, retard=0)
        self.assertEqual(B.classer([terme], 0, False, 0, JOUR)["badge"], "Dette en cours")

    def test_facture_autonome_et_facture_avec_reference_incomplete(self):
        ventes = {"SEULE": [], "LIEN-CASSE": [], "RATTACHEE": ["SO"]}
        resolution = dict(commandes=ventes, factures_fiables={"SEULE":False, "LIEN-CASSE":False, "RATTACHEE":True},
                          lignes={"1":{"facture":"SEULE"}, "2":{"facture":"LIEN-CASSE","delivery_note":"BL"},
                                  "3":{"facture":"RATTACHEE","so_detail":"LIGNE"}})
        with patch.object(B, "charger_liens_factures", return_value=resolution), \
                patch.object(frappe.db, "sql", return_value=[("SO",100)]):
            liens, incertaines = B._liens_factures([frappe._dict(name=n) for n in ventes])
        self.assertEqual(incertaines, {"LIEN-CASSE"})
        self.assertEqual(liens["RATTACHEE"], {"SO":100})
        self.assertEqual(liens["SEULE"], {})

    def test_facture_ordinaire_autonome_non_payee_particulier(self):
        facture = frappe._dict(name="FAC", posting_date="2026-11-01", due_date="2026-12-01",
                               outstanding_amount=55, is_pos=0, is_consolidated=0)
        bilan = dict(etat="hors", facture="FAC", montant_hors=55, montant_retard_total=55,
                     solde=55, retard=9, premier_retard="2026-12-01", limite="2026-12-01")
        with patch.object(frappe.db, "sql_list", return_value=[]), \
                patch.object(frappe, "get_all", side_effect=lambda dt, **kw: [facture] if dt == "Sales Invoice" else []), \
                patch("customization_app.api._repartition_par_compte", return_value={"total":0}), \
                patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(0,0,[])), \
                patch.object(B, "_liens_factures", return_value=({"FAC":{}},set())), \
                patch.object(B, "lire_factures", return_value={"FAC":bilan}) as factures:
            statut = B.paiement("Particulier", JOUR, config={}, groupe="Individuel")
        self.assertEqual(statut["badge"], "En retard")
        self.assertIn("55.000 DT", statut["detail"])
        self.assertIn("Échéance de la facture", statut["detail"])
        factures.assert_called_once_with([facture], JOUR, tolerance=5)

    def test_facture_avec_autre_modele_ne_reporte_pas_la_derogation_commande(self):
        facture = frappe._dict(name="FAC", payment_terms_template=profils.MODELES_FACTURE["facture_60"])
        accord = profils.appliquer_profil({"profil_paiement":"2_7", "accord_commande":True})
        vente = dict(source(), dettes=[dict(montant=100)])
        with patch.object(frappe.db, "sql_list", return_value=["SO"]), \
                patch.object(B, "_liens_factures", return_value=({"FAC":{"SO":100}}, set())), \
                patch.object(frappe, "get_all", side_effect=lambda dt, **kw: [facture] if dt == "Sales Invoice" else []), \
                patch("customization_app.api._repartition_par_compte", return_value={"total":100}), \
                patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(0,0,[])), \
                patch("customization_app.rapport_prime._dettes_ouvertes", return_value={}), \
                patch.object(B, "accords_valides", return_value={"SO":accord}), \
                patch.object(B, "lire_commandes", return_value={"SO":vente}) as commandes, \
                patch.object(B, "_ventilation_ouverte", return_value={}), patch.object(B, "lire_factures", return_value={}) as factures:
            statut = B.paiement("C", JOUR, config=CONFIG, groupe="Individuel")
        self.assertEqual(commandes.call_args.args[0], ["SO"])
        self.assertEqual(factures.call_args.args[0], [])
        self.assertIn("Accord de la commande · Chèque ou traite à la livraison", statut["detail"])
        self.assertEqual(statut["badge"], "En retard")

    def test_virement_juge_a_la_date_de_banque_et_compte_inconnu_a_rapprocher(self):
        regle = profils.appliquer_profil({"profil_paiement":"livraison_7"})
        v = dict(source([dict(piece="V", montant=100, jour="2026-11-07", cibles=["BL"])]), dettes=[])
        piece = frappe._dict(mode_of_payment="Virement", en_banque=True, clearance_date="2026-11-13")
        termes, doute = B.evaluer_vente(v, lambda _:regle, {"V":piece}, JOUR)
        self.assertEqual((termes[0]["tardif"], doute), (0, False))
        piece.clearance_date = "2026-11-14"
        termes, doute = B.evaluer_vente(v, lambda _:regle, {"V":piece}, JOUR)
        self.assertFalse(doute)
        self.assertEqual(B.classer(termes, 0, doute, 0, JOUR)["badge"], "À surveiller")
        piece.en_banque = False
        termes, doute = B.evaluer_vente(v, lambda _:regle, {"V":piece}, JOUR)
        self.assertEqual(B.classer(termes, 0, doute, 0, JOUR)["badge"], "À rapprocher")

    def test_rejet_regularise_prioritaire_sur_deux_retards_et_detail_conserve(self):
        termes = [dict(bl=bl, reste=50, ouvert=50, tardif=50, retard=9, premier_retard=date(2026,12,1))
                  for bl in ("BL1","BL2")]
        badge = B.classer(termes, 0, True, 100, JOUR, rejet_regle=True, non_datee=34.720)
        self.assertEqual(badge["badge"], "À surveiller")
        for texte in ("intégralement régularisé", "2 échéances distinctes", "100.000 DT"):
            self.assertIn(texte, badge["detail"])
        aide = badge["infobulle"]
        self.assertIn("intégralement régularisé", aide["motifs"][0])
        self.assertIn("2 échéances", aide["motifs"][1])
        self.assertEqual((aide["solde_en_retard"], aide["retard_max_jours"], aide["montant_sans_bl_date"]),
                         (100, 9, 34.720))
        self.assertEqual((aide["echeance"]["bl"], aide["echeance"]["date"]), ("BL1", "01/12/2026"))
        self.assertEqual(B.classer(termes, .001, False, 100, JOUR, rejet_regle=True)["badge"], "Attention impayé")


class TestPaiementParCarte(TestCase):
    """Une carte passée au terminal attend sur « Cartes à encaisser » : le client, lui, a payé ce jour-là."""
    ATTENTE = "Cartes à encaisser - A&S"

    def _vente(self, jour_paiement):
        regle = profils.appliquer_profil({"profil_paiement": "livraison_7"})
        vente = dict(source([dict(piece="CARTE", montant=100, jour=jour_paiement, cibles=[])]), dettes=[])
        return vente, (lambda _: regle)

    def _piece(self, **plus):
        return frappe._dict(name="CARTE", mode_of_payment="Carte de crédit", paid_to=self.ATTENTE, en_banque=False, **plus)

    def test_carte_encaissee_payee_a_temps_sans_doute(self):
        vente, regle = self._vente("2026-11-01")
        termes, doute = B.evaluer_vente(vente, regle, {"CARTE": self._piece(carte_encaissee=True)}, JOUR)
        self.assertFalse(doute)
        self.assertEqual(B.classer(termes, 0, doute, 0, JOUR)["badge"], "")

    def test_carte_encaissee_en_retard_reste_un_retard(self):
        vente, regle = self._vente("2026-11-20")          # BL du 01/11, 7 jours : limite le 08/11
        termes, doute = B.evaluer_vente(vente, regle, {"CARTE": self._piece(carte_encaissee=True)}, JOUR)
        self.assertFalse(doute)
        self.assertEqual(B.classer(termes, 0, doute, 0, JOUR)["badge"], "À surveiller")

    def test_carte_jamais_relevee_reste_a_rapprocher(self):
        vente, regle = self._vente("2026-11-01")
        termes, doute = B.evaluer_vente(vente, regle, {"CARTE": self._piece(carte_encaissee=False)}, JOUR)
        self.assertEqual((termes, doute), ([], True))
        # Une pièce sans la marque (ancien appelant) se comporte comme avant.
        self.assertEqual(B.evaluer_vente(vente, regle, {"CARTE": self._piece()}, JOUR), ([], True))

    def test_cartes_tenues_pour_encaissees(self):
        from bank_retenue_sync.bank import monetique
        pieces = {
            "RELEVEE": frappe._dict(name="RELEVEE", paid_to=self.ATTENTE, posting_date="2026-10-01"),
            "RECENTE": frappe._dict(name="RECENTE", paid_to=self.ATTENTE, posting_date="2026-12-05"),
            "LIMITE": frappe._dict(name="LIMITE", paid_to=self.ATTENTE, posting_date="2026-12-03"),     # 7 jours
            "ANCIENNE": frappe._dict(name="ANCIENNE", paid_to=self.ATTENTE, posting_date="2026-12-02"),  # 8 jours
            "BANQUE": frappe._dict(name="BANQUE", paid_to="BIAT - A&S", posting_date="2026-12-09"),
        }
        with patch.object(monetique, "compte_attente", return_value=self.ATTENTE), \
             patch.object(frappe, "get_all", return_value=["RELEVEE"]) as lecture:
            self.assertEqual(B.cartes_encaissees(pieces, JOUR), {"RELEVEE", "RECENTE", "LIMITE"})
        filtres = lecture.call_args.kwargs["filters"]["paiement"][1]
        self.assertEqual(sorted(filtres), ["ANCIENNE", "LIMITE", "RECENTE", "RELEVEE"])   # la banque n'est pas demandée

    def test_sans_compte_d_attente_regle_rien_n_est_retenu(self):
        from bank_retenue_sync.bank import monetique
        pieces = {"P": frappe._dict(name="P", paid_to=self.ATTENTE, posting_date="2026-12-09")}
        with patch.object(monetique, "compte_attente", return_value=None), \
             patch.object(frappe, "get_all", side_effect=AssertionError("aucune lecture attendue")):
            self.assertEqual(B.cartes_encaissees(pieces, JOUR), set())
