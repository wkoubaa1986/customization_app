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

    def test_facture_mensuelle_echue_garde_son_retard_independant(self):
        facture = frappe._dict(name="INV", posting_date="2026-10-01", due_date="2026-11-01")
        source_non_datee = source()
        source_non_datee["dettes"][0]["montant"] = 34.720
        db = MagicMock()
        db.sql_list.return_value = ["SO"]
        db.sql.return_value = [("INV", "SO-MENSUELLE", 100)]

        def lire(doctype, **kwargs):
            if doctype == "Sales Invoice":
                return [facture]
            if doctype == "Bank Account":
                return []
            raise AssertionError(doctype)

        with patch.object(frappe, "db", db), patch.object(frappe, "get_all", side_effect=lire), \
             patch("customization_app.api._repartition_par_compte", return_value={"total": 54.720}), \
             patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(0, 0, [])), \
             patch("customization_app.rapport_prime._dettes_ouvertes", return_value={"SO": {"montant": 34.720}}), \
             patch.object(B.PP, "regles", return_value=CONFIG), \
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
    def test_perimetre_partage_entre_fiche_et_recalcul(self):
        config = {"accords": {"Individuel avec accord": {}}}
        b2b = {f"B2B {g}": g for g in B.GROUPES_B2B}
        def pieces(sql, args):
            nom = "Commande seule" if "Sales Order" in sql else "Facture seule"
            return [nom] if not args["client"] or args["client"] == nom else []
        with patch.object(frappe, "get_cached_value", side_effect=lambda dt, c, champ: b2b.get(c, "Individuel")), \
                patch.object(frappe, "get_all", return_value=list(b2b)), patch.object(frappe, "get_meta"), \
                patch.object(frappe.db, "sql_list", side_effect=pieces), \
                patch.object(B, "paiement", return_value={"badge":"En retard"}) as par_profil, \
                patch.object(BC.FP, "etat_detaille", return_value=({}, {}, 60)) as ancien:
            tous = B.clients_sous_profil(config)
            self.assertEqual(tous, set(b2b) | set(config["accords"]) | {"Commande seule", "Facture seule"})
            for client in sorted(tous | {"Comptant sans accord"}):
                direct = BC.paiement_en_direct(client, {"jours_retard":60}, politique=config)
                lot = BC.paiement_en_direct(client, {"jours_retard":60}, politique=config, sous_profil=tous)
                self.assertEqual(direct, lot)
                self.assertEqual(direct["badge"], "En retard" if client in tous else "")
            self.assertEqual(par_profil.call_count, len(tous) * 2)
            self.assertEqual(ancien.call_count, 2)

    def test_deux_commandes_du_meme_client_gardent_leurs_conditions(self):
        base = {"jours_dette": 0, "jours_echeance": 0}
        config = {"groupes": {"Technicien": dict(base, profil_paiement="livraison_7"),
                              "Compte Pro": dict(base, profil_paiement="livraison_30")}, "accords": {}}
        ventes = {c: dict(source(), commande=c, total=100, dettes=[dict(montant=100)],
                          livraisons=[dict(bl="BL-"+c, jour="2026-12-01", montant=100)]) for c in ("A","B")}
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
            self.assertIn("08/12/2026", resultat["detail"])
            config["accords"]["C"] = dict(base, profil_paiement="livraison_15")
            self.assertEqual(B.paiement("C", JOUR, config=config, groupe="Technicien")["badge"], "Dette en cours")
            fige.update(profils.appliquer_profil(dict(base, profil_paiement="comptant", accord_commande=True)))
            resultat = B.paiement("C", JOUR, config=config, groupe="Technicien")
            self.assertEqual(resultat["badge"], B.RETARD)
            self.assertIn("BL-B · Accord de la commande", resultat["detail"])

    def test_facture_ouverte_dans_le_delai_sans_piece_de_dette(self):
        terme = dict(facture="FAC", reste=50, ouvert=0, tardif=0, retard=0)
        self.assertEqual(B.classer([terme], 0, False, 0, JOUR)["badge"], "Dette en cours")

    def test_facture_avec_autre_modele_ne_reporte_pas_la_derogation_commande(self):
        facture = frappe._dict(name="FAC", payment_terms_template=profils.MODELES_FACTURE["facture_60"])
        accord = profils.appliquer_profil({"profil_paiement":"2_7", "accord_commande":True})
        vente = dict(source(), dettes=[dict(montant=100)])
        with patch.object(frappe.db, "sql_list", return_value=["SO"]), \
                patch.object(frappe.db, "sql", return_value=[("FAC","SO",100)]), \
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
        piece = frappe._dict(mode_of_payment="Virement", en_banque=True, clearance_date="2026-11-10")
        termes, doute = B.evaluer_vente(v, lambda _:regle, {"V":piece}, JOUR)
        self.assertFalse(doute)
        self.assertEqual(B.classer(termes, 0, doute, 0, JOUR)["badge"], "À surveiller")
        piece.en_banque = False
        termes, doute = B.evaluer_vente(v, lambda _:regle, {"V":piece}, JOUR)
        self.assertEqual(B.classer(termes, 0, doute, 0, JOUR)["badge"], "À rapprocher")

    def test_rejet_regularise_prioritaire_sur_deux_retards_et_detail_conserve(self):
        termes = [dict(bl=bl, reste=50, ouvert=50, tardif=50, retard=9, premier_retard=date(2026,12,1))
                  for bl in ("BL1","BL2")]
        badge = B.classer(termes, 0, False, 100, JOUR, rejet_regle=True)
        self.assertEqual(badge["badge"], "À surveiller")
        for texte in ("intégralement régularisé", "2 échéances distinctes", "100.000 DT"):
            self.assertIn(texte, badge["detail"])
        self.assertEqual(B.classer(termes, .001, False, 100, JOUR, rejet_regle=True)["badge"], "Attention impayé")
