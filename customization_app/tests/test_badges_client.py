"""Badges de comportement des clients (05/12/2026) : badge Paiement, badge Entretien, changements à écrire.

Tests purs : `python -m unittest customization_app.tests.test_badges_client` dans le contexte du site.
"""
import unittest
from unittest.mock import patch

import frappe

from customization_app import badges_client as BC
from customization_app import fiabilite_paiement as FP


def dette(montant=145, jours=20, sans_provision=0, raison="Ce client doit 145 DT depuis 20 jours."):
    return ({"niveau": FP.DETTE, "raison": raison, "dette": montant},
            {"dette": montant, "depuis_jours": jours, "sans_provision": sans_provision})


class TestRecalculSurProfil(unittest.TestCase):
    def setUp(self):
        self.avant = frappe._dict(accords_paiement=[], politique_paiement=[])
        self.cfg = frappe._dict(self.avant.copy(), get_doc_before_save=lambda: self.avant)
        self.enterContext(patch.object(BC, "_champs_presents", return_value=True))
        self.lot = self.enterContext(patch.object(BC, "_recalculer_lot"))
        self.job = self.enterContext(patch.object(frappe, "enqueue"))
        self.signal = self.enterContext(patch.object(frappe, "publish_realtime"))

    def test_accord_ajoute_retire_ou_prolonge(self):
        ligne = frappe._dict(customer="A", profil_paiement="livraison_30", jours_dette=30, jours_echeance=0)
        for avant, apres in (([], [ligne]), ([ligne], []),
                             ([ligne], [frappe._dict(ligne, valable_jusqu_au="2027-01-15")])):
            self.avant.accords_paiement, self.cfg.accords_paiement = avant, apres
            BC.apres_changement_profils(self.cfg)
            self.assertEqual(self.lot.call_args.args[0], ["A"])
            self.assertEqual("A" in self.lot.call_args.args[1]["accords"], bool(apres))
        self.assertEqual(self.lot.call_count, 3)
        self.signal.assert_called_with("profils_paiement_actualises", after_commit=True)
        self.job.assert_not_called()

    def test_remarque_seule_ne_declenche_rien(self):
        ligne = frappe._dict(customer="A", jours_dette=10, jours_echeance=30)
        self.avant.accords_paiement = [ligne]
        self.cfg.accords_paiement = [frappe._dict(ligne, remarque="Note corrigée")]
        BC.apres_changement_profils(self.cfg)
        self.lot.assert_not_called()
        self.job.assert_not_called()
        self.signal.assert_not_called()

    def test_changement_du_defaut_cible_les_groupes_qui_en_heritent(self):
        regle = frappe._dict(customer_group="Compte Pro", jours_dette=15, jours_echeance=30)
        self.avant.politique_paiement = [regle]
        self.cfg.politique_paiement = [regle, frappe._dict(customer_group=None, jours_dette=7, jours_echeance=0)]
        noms = [f"CLIENT-{i:03d}" for i in range(BC.TAILLE_LOT_PAIEMENT + 1)]
        with patch.object(frappe, "get_all", side_effect=[["Compte Pro", "Quincaillerie", "Autres", "Individuel"], noms]) as liste:
            BC.apres_changement_profils(self.cfg)
        self.assertEqual(liste.call_args.kwargs["filters"], {"customer_group": ["in", ["Quincaillerie"]]})
        self.job.assert_called_once_with("customization_app.badges_client.recalculer_paiement", clients=noms,
                                         queue="long", timeout=3600, enqueue_after_commit=True)
        self.lot.assert_not_called()

    def test_le_worker_relit_les_conditions_entre_deux_lots(self):
        configs = [frappe._dict(accords_paiement=[frappe._dict(customer="A", jours_dette=j, jours_echeance=0)])
                   for j in (15, 30)]
        self.lot.return_value = {"ecrits": 1, "journal": 0}
        with patch.object(BC, "TAILLE_LOT_PAIEMENT", 1), patch.object(frappe.db, "commit"), \
                patch.object(frappe, "get_doc", side_effect=configs) as lire:
            resultat = BC.recalculer_paiement(journal=True, clients=["B", "A", "A"])
        self.assertEqual(resultat, {"ecrits": 2, "candidats": 2, "journal": 0})
        self.assertEqual([lot.args[0] for lot in self.lot.call_args_list], [["A"], ["B"]])
        self.assertEqual([lot.args[1]["accords"]["A"]["jours_dette"] for lot in self.lot.call_args_list], [15, 30])
        for lecture in lire.call_args_list:
            self.assertEqual(lecture.args, ("Config Prime", "Config Prime"))
            self.assertTrue(lecture.kwargs["for_update"])
        self.signal.assert_called_once_with("profils_paiement_actualises", after_commit=True)


class TestBadgePaiement(unittest.TestCase):
    def test_il_paie_bien_pas_de_badge(self):
        self.assertEqual(BC.badge_paiement({"niveau": FP.OK, "raison": "", "dette": 0}, {})["badge"], "")
        self.assertEqual(BC.badge_paiement(None, None)["badge"], "")

    def test_dette_recente_dette_en_cours(self):
        b = BC.badge_paiement(*dette(jours=20), 60)
        self.assertEqual(b["badge"], BC.DOIT)
        self.assertEqual(b["dette"], 145)
        self.assertIn("145 DT", b["detail"])

    def test_dette_de_plus_de_60_jours_mauvais_payeur(self):
        self.assertEqual(BC.badge_paiement(*dette(jours=61), 60)["badge"], BC.MAUVAIS)
        self.assertEqual(BC.badge_paiement(*dette(jours=60), 60)["badge"], BC.DOIT)

    def test_une_societe_a_90_jours(self):
        self.assertEqual(BC.badge_paiement(*dette(jours=78), 90)["badge"], BC.DOIT)
        self.assertEqual(BC.badge_paiement(*dette(jours=91), 90)["badge"], BC.MAUVAIS)

    def test_titre_rejete_encore_ouvert_prioritaire_des_le_premier_jour(self):
        for age in (0, 60, 61, None):
            etat, faits = dette(jours=200, sans_provision=10.125)
            faits.update(sans_provision_jours=age, incidents=[{"le": "2026-03-10", "age": 20, "jours": 10}])
            badge = BC.badge_paiement(etat, faits)
            self.assertEqual(badge["badge"], "Attention impayé")
            self.assertIn("10.125 DT", badge["detail"])
        self.assertEqual(BC.badge_paiement({"niveau": FP.OK}, {"sans_provision": .001})["badge"], BC.IMPAYE)

    def test_rejet_integralement_paye_meme_avec_une_autre_dette(self):
        etat, faits = dette(jours=200)
        faits["incidents"] = [{"le": "2026-03-10", "age": 20, "jours": 10}]
        badge = BC.badge_paiement(etat, faits)
        self.assertEqual(badge["badge"], "À surveiller")
        self.assertIn("145 DT", badge["detail"])

    def test_perte_cloturee_ne_constitue_pas_un_paiement_ni_un_solde_a_reclamer(self):
        etat = {"niveau": FP.OK, "dette": 0}
        badge = BC.badge_paiement(etat, {"perte_titres": 618})
        self.assertEqual((badge["badge"], badge["dette"]), ("Attention impayé", 0))
        self.assertIn("618.000 DT · passé en perte", badge["detail"])
        self.assertNotIn("à régulariser", badge["detail"])
        mixte = BC.badge_paiement(etat, {"sans_provision": 25, "perte_titres": 618})
        self.assertIn("25.000 DT restant à régulariser", mixte["detail"])
        self.assertIn("618.000 DT · passé en perte", mixte["detail"])

    def test_reglements_partiels_et_perte_par_titre(self):
        cheque, traite = FP.CHEQUES
        origines = [frappe._dict(name=n, account=c, le="2026-03-10", montant=100) for n, c in
                    [("CH1", cheque), ("TR1", traite), ("CH2", cheque)]]
        mouvements = [frappe._dict(origine=n, account=c, transfere=t, encaisse=e, le="2026-03-20")
                      for n, c, t, e in [("CH1", cheque, 40, 40), ("TR1", traite, 100, 100),
                                         ("CH2", cheque, 30, 10)]]
        with patch.object(frappe.db, "sql", side_effect=[origines, mouvements]), \
                patch("customization_app.caisse_impayes.pieces_soldees_par_journal", return_value={"CH2": "JE"}):
            ouvert, perte, regles = FP.titres_rejetes("Client", "2026-03-24")
        # CH1 doit 60 ; CH2 a 20 en portefeuille et 70 en perte ; seule TR1 est payée.
        self.assertEqual((ouvert, perte, len(regles), regles[0]["jours"]), (80, 70, 1, 10))

    def test_vieille_dette_sans_cheque_reste_mauvais_payeur(self):
        etat, faits = dette(jours=400)
        faits["sans_provision_jours"] = None
        self.assertEqual(BC.badge_paiement(etat, faits, 60, 60)["badge"], BC.MAUVAIS)

    def test_age_inconnu_reste_dette_en_cours(self):
        self.assertEqual(BC.badge_paiement(*dette(jours=None), 60)["badge"], BC.DOIT)

    def test_a_surveiller(self):
        b = BC.badge_paiement({"niveau": FP.SURVEILLER, "raison": "Client à surveiller depuis un an : …", "dette": 0}, {})
        self.assertEqual(b["badge"], BC.SURVEILLER)
        self.assertEqual(b["dette"], 0)


def m(**k):
    return dict({"suivi": True, "refus": False, "relances": 0, "entretiens": 0, "annulations": 0}, **k)


class TestBadgeEntretien(unittest.TestCase):
    def test_infobulle_entretien_explique_le_seuil_applique_et_les_mesures(self):
        mesures = m(entretiens=2, relances=1, annulations=3, refus=True, dernier_jours=5, dernier_le="30/11/2026")
        info = BC.badge_entretien(mesures, annulations_max=3)["infobulle"]
        self.assertEqual((info["entretiens"], info["relances"], info["annulations"]), (2, 1, 3))
        self.assertEqual(info["dernier_le"], "30/11/2026")
        self.assertIn("seuil de 3", info["motifs"][0])
        self.assertIn("repris ses entretiens", info["motifs"][1])
        self.assertNotIn("infobulle", BC.badge_entretien({"partenaire": True}))
        self.assertNotIn("infobulle", BC.badge_entretien(None))

    def test_client_non_suivi_pas_de_badge(self):
        self.assertEqual(BC.badge_entretien(None)["badge"], "")
        self.assertEqual(BC.badge_entretien({"suivi": False})["badge"], "")

    def test_a_dit_non_hors_service(self):
        self.assertEqual(BC.badge_entretien(m(refus=True))["badge"], BC.HORS)
        # des entretiens payés il y a plus d'un an (ou sans date connue) ne changent rien : il n'est pas revenu
        self.assertEqual(BC.badge_entretien(m(refus=True, entretiens=3))["badge"], BC.HORS)
        self.assertEqual(BC.badge_entretien(m(refus=True, entretiens=3, dernier_jours=366))["badge"], BC.HORS)

    def test_non_mais_entretien_paye_depuis_moins_d_un_an_juge_normalement(self):
        """Cas du 05/12/2026 : 60 clients « Hors service » avaient payé un entretien depuis juin."""
        b = BC.badge_entretien(m(refus=True, entretiens=1, dernier_jours=5, dernier_le="30/11/2026"))
        self.assertEqual(b["badge"], BC.FIABLE)
        self.assertEqual(b["detail"], "1 entretien payé, 0 relance en 2 ans. Dernier entretien payé le 30/11/2026 : sa "
                                      "fiche le dit pourtant non intéressé ou perdu.")
        self.assertEqual(BC.badge_entretien(m(refus=True, entretiens=1, dernier_jours=365))["badge"], BC.FIABLE)
        self.assertEqual(BC.badge_entretien(m(refus=True, entretiens=1, relances=4, dernier_jours=40))["badge"], BC.COUTEUX)
        self.assertEqual(BC.badge_entretien(m(refus=True, entretiens=2, annulations=1, dernier_jours=40))["badge"], BC.RELANCER)
        # un client qui n'a jamais dit non n'a pas cette remarque
        self.assertNotIn("sa fiche", BC.badge_entretien(m(entretiens=1, dernier_jours=5, dernier_le="30/11/2026"))["detail"])

    def test_client_du_partenaire_mention_et_pas_hors_service(self):
        """Cas Marwen Mokhtar : « Non » posé d'office à la création par le partenaire, entretien payé quatre jours avant."""
        b = BC.badge_entretien({"partenaire": True})
        self.assertEqual(b["badge"], BC.PARTENAIRE)
        self.assertEqual(b["detail"], "Client du partenaire : c’est lui qui le relance, pas nous.")
        # même avec un échéancier, un « non » sur la fiche ou un historique chez nous : c'est le partenaire qui le suit
        self.assertEqual(BC.badge_entretien(m(partenaire=True, refus=True))["badge"], BC.PARTENAIRE)
        self.assertEqual(BC.badge_entretien(m(partenaire=True, entretiens=3, relances=9))["badge"], BC.PARTENAIRE)
        self.assertIn(BC.PARTENAIRE, BC.ENTRETIENS)

    def test_nouveau_sans_historique(self):
        self.assertEqual(BC.badge_entretien(m())["badge"], BC.NOUVEAU)
        self.assertEqual(BC.badge_entretien(m(relances=2))["badge"], BC.NOUVEAU)

    def test_fiable_au_plus_une_relance_par_entretien(self):
        self.assertEqual(BC.badge_entretien(m(entretiens=3, relances=0))["badge"], BC.FIABLE)
        self.assertEqual(BC.badge_entretien(m(entretiens=3, relances=3))["badge"], BC.FIABLE)
        self.assertEqual(BC.badge_entretien(m(entretiens=3, relances=4))["badge"], BC.RELANCER)

    def test_une_annulation_n_est_plus_fiable(self):
        self.assertEqual(BC.badge_entretien(m(entretiens=3, relances=0, annulations=1))["badge"], BC.RELANCER)

    def test_un_cycle_de_relances_sans_entretien_a_relancer(self):
        self.assertEqual(BC.badge_entretien(m(relances=3))["badge"], BC.RELANCER)
        self.assertEqual(BC.badge_entretien(m(relances=5))["badge"], BC.RELANCER)

    def test_couteux_six_relances_sans_entretien(self):
        b = BC.badge_entretien(m(relances=6))
        self.assertEqual(b["badge"], BC.COUTEUX)
        self.assertEqual(b["detail"], "6 relances en 2 ans, aucun entretien payé.")

    def test_couteux_plus_de_trois_relances_par_entretien(self):
        self.assertEqual(BC.badge_entretien(m(entretiens=2, relances=6))["badge"], BC.RELANCER)
        self.assertEqual(BC.badge_entretien(m(entretiens=2, relances=7))["badge"], BC.COUTEUX)

    def test_couteux_deux_annulations(self):
        b = BC.badge_entretien(m(entretiens=4, relances=1, annulations=2))
        self.assertEqual(b["badge"], BC.COUTEUX)
        self.assertIn("2 rendez-vous annulés de son fait", b["detail"])

    def test_seuils_reglables(self):
        self.assertEqual(BC.badge_entretien(m(entretiens=4, annulations=2), annulations_max=3)["badge"], BC.RELANCER)
        self.assertEqual(BC.badge_entretien(m(relances=6), relances_sans_entretien=9)["badge"], BC.RELANCER)
        self.assertEqual(BC.badge_entretien(m(entretiens=1, relances=3), relances_par_entretien=2)["badge"], BC.COUTEUX)

    def test_la_phrase_dit_les_chiffres(self):
        self.assertEqual(BC.badge_entretien(m(entretiens=1, relances=2))["detail"], "1 entretien payé, 2 relances en 2 ans.")


class TestChangements(unittest.TestCase):
    def test_rien_ne_change(self):
        v = {"custom_badge_paiement": BC.DOIT, "custom_badge_paiement_detail": "x"}
        self.assertEqual(BC.changements(v, dict(v)), [])
        self.assertEqual(BC.changements({"custom_badge_paiement": None}, {"custom_badge_paiement": ""}), [])

    def test_le_badge_change(self):
        ch = BC.changements({"custom_badge_entretien": BC.COUTEUX, "custom_badge_entretien_detail": "a"},
                            {"custom_badge_entretien": BC.RELANCER, "custom_badge_entretien_detail": "b"})
        self.assertEqual([(c["champ"], c["badge"]) for c in ch],
                         [("custom_badge_entretien", True), ("custom_badge_entretien_detail", False)])

    def test_seule_la_phrase_change_pas_de_ligne_au_journal(self):
        ch = BC.changements({"custom_badge_paiement": BC.DOIT, "custom_badge_paiement_detail": "depuis 20 jours"},
                            {"custom_badge_paiement": BC.DOIT, "custom_badge_paiement_detail": "depuis 21 jours"})
        self.assertEqual([c["badge"] for c in ch], [False])


class TestLegende(unittest.TestCase):
    """L'explication affichée sur les écrans d'appel dit la règle en vigueur, seuils compris."""

    def test_tous_les_badges_sont_expliques(self):
        vus = [b["badge"] for f in BC.legende_des_badges() for b in f["badges"]]
        self.assertEqual(vus, [BC.IMPAYE, BC.RETOUR_ARAMEX, "En retard", "À rapprocher", BC.MAUVAIS, BC.DOIT, BC.SURVEILLER, BC.ANOMALIE, BC.EN_REGLE, BC.AUCUN_ACHAT, BC.FIABLE, BC.RELANCER, BC.COUTEUX, BC.NOUVEAU,
                               BC.FAIT_SEUL, BC.HORS, BC.PARTENAIRE])
        self.assertTrue(all(b["phrase"] for f in BC.legende_des_badges() for b in f["badges"]))

    def test_les_seuils_regles_sont_dans_le_texte(self):
        paiement, entretien = BC.legende_des_badges(45, 120, 4, 3, 2.5, 8)
        phrases = {b["badge"]: b["phrase"] for b in paiement["badges"] + entretien["badges"]}
        self.assertNotIn("45 jours", phrases[BC.MAUVAIS])
        self.assertIn("même partiellement", phrases[BC.IMPAYE])
        self.assertIn("deux échéances distinctes en retard sur 12 mois", phrases[BC.MAUVAIS])
        self.assertIn("régularisé dans les 12 derniers mois", phrases[BC.SURVEILLER])
        self.assertIn("Chaque client, particulier ou professionnel", paiement["sous_titre"])
        self.assertIn("tout l’historique", phrases[BC.AUCUN_ACHAT])
        self.assertIn("plus de 2,5 relances par entretien payé", phrases[BC.COUTEUX])
        self.assertIn("8 relances sans aucun entretien", phrases[BC.COUTEUX])
        self.assertIn("3 rendez-vous annulés", phrases[BC.COUTEUX])
        self.assertIn("aucun entretien depuis un an", phrases[BC.HORS])

    def test_fait_lui_meme_dit_son_seuil(self):
        _paiement, entretien = BC.legende_des_badges(seul_mois=9)
        phrases = {b["badge"]: b["phrase"] for b in entretien["badges"]}
        self.assertIn("9", phrases[BC.FAIT_SEUL])


class TestFaitLuiMeme(unittest.TestCase):
    """06/12/2026 : il achète ses cartouches sans payer d'entretien — on lui propose ses filtres, pas un rendez-vous."""

    def test_le_badge(self):
        b = BC.badge_entretien({"suivi": True, "fait_seul": True, "cartouches_le": "12/10/2026", "relances": 9, "entretiens": 0})
        self.assertEqual(b["badge"], BC.FAIT_SEUL)
        self.assertIn("12/10/2026", b["detail"])
        self.assertIn(BC.FAIT_SEUL, BC.ENTRETIENS)

    def test_il_passe_avant_hors_service_mais_apres_le_partenaire(self):
        self.assertEqual(BC.badge_entretien({"suivi": True, "fait_seul": True, "refus": True})["badge"], BC.FAIT_SEUL)
        self.assertEqual(BC.badge_entretien({"suivi": True, "fait_seul": True, "partenaire": True})["badge"], BC.PARTENAIRE)
        self.assertEqual(BC.badge_entretien({"suivi": False, "fait_seul": True})["badge"], "")      # client non suivi : rien

    def test_seules_les_cartouches_achetees_seules_comptent(self):
        cartouche, machine = {"code": "C-10'-PP", "cartouche": True}, {"code": "AP-5", "machine": True}
        self.assertTrue(BC.cartouches_achetees_seules([cartouche]))
        self.assertTrue(BC.cartouches_achetees_seules([cartouche, {"code": "M-75"}]))      # M-75 : une membrane, pas un service
        # mesuré le 06/12/2026 : 101 clients n'avaient de cartouches que sur le bon de livraison de leur machine neuve
        self.assertFalse(BC.cartouches_achetees_seules([cartouche, machine]))
        for service in ("M-E-OD", "M-I-OD", "M-R-OD", "m-r-od"):                            # posées par nous
            self.assertFalse(BC.cartouches_achetees_seules([cartouche, {"code": service}]), service)
        self.assertFalse(BC.cartouches_achetees_seules([{"code": "ROBINET"}]))
        self.assertFalse(BC.cartouches_achetees_seules([]))

    def test_sans_la_mesure_rien_ne_change(self):
        self.assertEqual(BC.badge_entretien({"suivi": True, "relances": 0, "entretiens": 2})["badge"], BC.FIABLE)
        self.assertEqual(BC.badge_entretien({"suivi": True, "refus": True})["badge"], BC.HORS)

    def test_le_site_et_les_ecrans_le_connaissent(self):
        import os
        js = open(os.path.join(os.path.dirname(BC.__file__), "public", "js", "badges_client.js"), encoding="utf-8").read()
        self.assertIn('"Fait lui-même"', js)


if __name__ == "__main__":
    unittest.main()


class TestClientDePassage(unittest.TestCase):
    """PASSAGER porte les ventes anonymes du comptoir : il ne reçoit pas de badge Paiement."""

    def test_le_client_de_comptoir_n_est_pas_juge(self):
        with patch.object(BC, "clients_de_passage", return_value={"PASSAGER"}), \
             patch("customization_app.perte_dette.decisions", return_value={}), \
             patch("customization_app.api._repartition_par_compte", return_value={"total": 0.0}), \
             patch("customization_app.badge_compte_pro.paiement",
                   side_effect=AssertionError("PASSAGER ne doit pas être calculé")):
            self.assertEqual(BC.paiement_en_direct("PASSAGER", politique={}),
                             {"badge": "", "detail": "", "dette": 0.0})

    def test_perte_decidee_et_titre_rejete_conservent_chacun_son_montant(self):
        decision = {"PE": dict(impact=True, montant=80, date_perte="2026-01-01")}
        with patch.object(BC, "clients_de_passage", return_value={"PASSAGER"}), \
                patch("customization_app.perte_dette.decisions", return_value=decision), \
                patch("customization_app.api._repartition_par_compte", return_value={"total": 21}), \
                patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(21, 5, [])):
            badge = BC.paiement_en_direct("PASSAGER")
        self.assertEqual((badge["badge"], badge["dette"]), (BC.IMPAYE, 21))
        for texte in ("21.000 DT restant", "5.000 DT · passé en perte", "80.000 DT comptés"):
            self.assertIn(texte, badge["detail"])

    def _anomalie(self, pieces, total):
        """dette_de_passage avec la base remplacée : pièces de dette, commandes référencées, créateurs."""
        def sql(requete, *a, **k):
            if "tabGL Entry" in requete:
                return [frappe._dict(p) for p in pieces]
            if "tabPayment Entry Reference" in requete:
                return [("PE-2", "SO-2")]
            if "tabSales Order" in requete:
                return [("SO-1", "badis@x"), ("SO-2", "jamel@x")]
            raise AssertionError(requete)
        noms = {"badis@x": "Badis Nasri", "jamel@x": "Jamel Aloui", "salma@x": "Salma"}
        with patch("customization_app.api._repartition_par_compte", return_value={"total": total}), \
             patch("customization_app.api._relance_account_list", return_value=["Dettes - A&S"]), \
             patch.object(frappe.db, "sql", side_effect=sql), \
             patch.object(frappe.db, "has_column", return_value=True), \
             patch.object(frappe.db, "get_value", side_effect=lambda dt, nom, champ: noms.get(nom)):
            return BC.dette_de_passage("PASSAGER")

    def test_une_dette_sur_passager_est_une_anomalie_et_nomme_son_auteur(self):
        r = self._anomalie([
            dict(piece="PE-1", jour="2026-12-11", auteur="badis@x", source="SO-1", restant=7.0),
            dict(piece="PE-2", jour="2026-12-10", auteur="salma@x", source=None, restant=80.0),
        ], 87.0)
        self.assertEqual((r["badge"], r["dette"]), (BC.ANOMALIE, 87.0))
        self.assertIn("Dette de 87.000 DT sur un client de comptoir", r["detail"])
        self.assertIn("SO-1 du 11/12/2026 (7.000 DT), créée par Badis Nasri ;", r["detail"])
        # La commande vient de la référence du paiement ; celui qui a enregistré la dette n'est pas son créateur.
        self.assertIn("SO-2 du 10/12/2026 (80.000 DT), créée par Jamel Aloui, dette enregistrée par Salma.", r["detail"])
        self.assertEqual([l["par"] for l in r["infobulle"]["anomalie"]], ["Badis Nasri", "Jamel Aloui"])
        self.assertIn(BC.ANOMALIE, BC.PAIEMENTS)

    def test_au_dela_de_trois_pieces_le_detail_compte_le_reste(self):
        pieces = [dict(piece=f"PE-{i}", jour="2026-12-0%d" % i, auteur="salma@x", source=None, restant=10.0) for i in range(1, 6)]
        detail = self._anomalie(pieces, 50.0)["detail"]
        self.assertEqual(detail.count("créée par"), 3)
        self.assertIn("Et 2 autres.", detail)

    def test_un_solde_d_arrondi_n_est_pas_une_anomalie(self):
        with patch("customization_app.api._repartition_par_compte", return_value={"total": 0.004}), \
             patch.object(frappe.db, "sql", side_effect=AssertionError("aucune lecture attendue")):
            self.assertEqual(BC.dette_de_passage("PASSAGER"), {"badge": "", "detail": "", "dette": 0.0})

    def test_la_legende_explique_l_anomalie(self):
        paiement = BC.legende_des_badges()[0]["badges"]
        self.assertIn(BC.ANOMALIE, [b["badge"] for b in paiement])

    def test_un_vrai_client_reste_juge(self):
        calcul = {"badge": "En retard", "detail": "Échéance convenue dépassée.", "dette": 50.0}
        with patch.object(BC, "clients_de_passage", return_value={"PASSAGER"}), \
             patch("customization_app.badge_compte_pro.paiement", return_value=calcul):
            self.assertEqual(BC.paiement_en_direct("Client", politique={}), calcul)

    def test_la_liste_suit_le_reglage_et_retombe_sur_passager(self):
        chemin = "customization_app.Maintenance.update_schedule.clients_generiques"
        with patch(chemin, return_value=["PASSAGER", "COMPTOIR"]):
            self.assertEqual(BC.clients_de_passage(), {"PASSAGER", "COMPTOIR"})
        with patch(chemin, side_effect=RuntimeError("réglage illisible")):
            self.assertEqual(BC.clients_de_passage(), {"PASSAGER"})
