"""Offre du site des clients hors secteur (05/12/2026) : un code de 10 % sur le site, 30 jours, pour tous ; et le
3e SMS réservé au Grand Tunis (Bizerte et Nabeul : rien du tout)."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from customization_app import bons_reduction as B
from customization_app import offre_site as OS
from customization_app import relance_bon as RB

ZONE = ["Ariana", "Ben Arous", "Manouba", "Tunis"]


class TestTroisiemeSmsGrandTunis(unittest.TestCase):
    def test_bizerte_et_nabeul_ecartes(self):
        import frappe
        frappe.set_user("Administrator")
        self.assertTrue(RB.hors_de_la_zone("Bizerte", ZONE))
        self.assertTrue(RB.hors_de_la_zone("Nabeul|Bizerte", ZONE))
        self.assertFalse(RB.hors_de_la_zone("Tunis", ZONE))
        self.assertFalse(RB.hors_de_la_zone("Nabeul|ARIANA", ZONE))               # une adresse dans le Grand Tunis suffit
        self.assertFalse(RB.hors_de_la_zone("", ZONE))                           # sans adresse : comme avant, il reste
        self.assertFalse(RB.hors_de_la_zone(None, ZONE))
        self.assertIn("hors_zone", RB.MOTIFS)

    def test_la_zone_est_celle_de_tous_les_bons_automatiques(self):
        from customization_app import bon_fidelite as BF

        # 06/12/2026 : « la fidélisation sur tous nos secteurs d'activité » — Bizerte et Nabeul s'ajoutent au Grand Tunis
        self.assertEqual(sorted(BF.zone(B.DEFAUTS)), sorted(ZONE + ["Bizerte", "Nabeul"]))
        self.assertNotIn("fidelite_gouvernorats", B.DEFAUTS)


class TestCode(unittest.TestCase):
    def test_le_coupon_du_site(self):
        c = OS.charge_du_code("AWABC12", 10.0, "2027-02-01")
        self.assertEqual((c["code"], c["discount_type"], c["amount"], c["usage_limit"], c["usage_limit_per_user"], c["individual_use"]),
                         ("awabc12", "percent", "10", 1, 1, True))
        self.assertEqual(c["date_expires"], "2027-02-02T00:00:00")                # le 01/02 compte entier
        self.assertNotIn("maximum_amount", c)                                    # 0 = tout le panier
        self.assertEqual(c["meta_data"], [{"key": "aw_remise_livraison", "value": "oui"}])   # la livraison aussi
        self.assertEqual(OS.charge_du_code("AWABC12", 12.5, "2027-02-01", 300)["maximum_amount"], "300")
        self.assertEqual(OS.charge_du_code("AWABC12", 12.5, "2027-02-01")["amount"], "12.5")

    def test_la_remise_lue_sur_la_commande_du_site(self):
        commande = {"coupon_lines": [{"code": "autre", "discount": "5.000", "discount_tax": "0"},
                                     {"code": "awabc12", "discount": "8.403", "discount_tax": "1.597"}]}
        self.assertEqual(OS.code_utilise_dans(commande, "AWABC12"), 10.0)
        self.assertIsNone(OS.code_utilise_dans(commande, "AWZZZ99"))
        commande["meta_data"] = [{"key": "aw_remise_livraison_montant", "value": "0.800"}, {"key": "autre", "value": "9"}]
        self.assertEqual(OS.code_utilise_dans(commande, "AWABC12"), 10.8)        # la part retirée de la livraison compte
        self.assertIsNone(OS.code_utilise_dans({}, "AWABC12"))
        # la commande d'essai 8629 du site d'essai (05/12/2026), telle que l'API la rend
        essai = {"coupon_lines": [{"code": "awessai1", "discount": "0.170", "discount_tax": "0.000"}],
                 "meta_data": [{"key": "aw_remise_livraison_montant", "value": "1.000"}]}
        self.assertEqual(OS.code_utilise_dans(essai, "AWESSAI1"), 1.17)
        self.assertIsNone(OS.code_utilise_dans(None, "AWABC12"))

    def test_le_sms(self):
        import frappe
        from customization_app import modeles_sms as M
        frappe.set_user("Administrator")
        texte = OS.texte_sms(M.textes(), "Sami  Essai", 10.0, "AWABC12", "2027-02-01", "https://exemple.tn")
        for attendu in ("Bonjour Sami Essai,", "-10%", "AWABC12", "dans le panier", "01/02/2027", "https://exemple.tn"):
            self.assertIn(attendu, texte)
        self.assertNotIn("{", texte)
        a = M.analyser(texte)
        self.assertFalse(a["unicode"])
        self.assertLessEqual(a["segments"], 2)

    def test_l_email(self):
        from customization_app import bons_email as E

        sujet, page = E.contenu_offre_site("Sami", "10 % sur une commande du site", "2027-02-01", "AWABC12", "https://exemple.tn")
        self.assertIn("filtres", sujet)
        for attendu in ("AWABC12", "10 % sur une commande du site", "01/02/2027", "Commander sur le site", "https://exemple.tn",
                        "<b>panier</b>", "frais de livraison"):
            self.assertIn(attendu, page)

    def test_le_texte_de_la_reduction(self):
        self.assertEqual(B.texte_reduction(B.POURCENT_SITE, 10), "10 % sur une commande du site")
        self.assertEqual(B.texte_reduction(B.POURCENT_SITE, 12.5, sms=True), "-12,5% sur notre site")

    def test_reglages_par_defaut(self):
        d = B.DEFAUTS
        self.assertEqual((d["offre_site_actif"], d["offre_site_pourcent"], d["offre_site_validite_jours"], d["offre_site_panier_max"]),
                         (1, 10.0, 30, 0.0))
        from customization_app import bons_bilan as BB
        self.assertEqual(BB.ORIGINE_SITE, OS.ORIGINE)


class TestCodeSurUneCommandeSaisieIci(unittest.TestCase):
    """Le client hors secteur commande par téléphone et donne son code : 10 % sur toutes les lignes, une seule fois."""

    def test_dix_pour_cent_sur_chaque_ligne_livraison_comprise(self):
        lignes = [{"prix": 50.0, "avant": 0, "qty": 2, "facteur": 1}, {"prix": 10.0, "avant": 0, "qty": 1, "facteur": 1}]
        r, retire = B.reduire_au_pourcentage(lignes, 10)
        self.assertEqual([(x["avant"], x["prix"], x["change"]) for x in r], [(50.0, 45.0, True), (10.0, 9.0, True)])
        self.assertEqual(retire, 11.0)                                           # 2 × 5 + 1

    def test_reenregistrer_ne_retire_pas_une_2e_fois(self):
        lignes = [{"prix": 45.0, "avant": 50.0, "qty": 2, "facteur": 1}, {"prix": 9.0, "avant": 10.0, "qty": 1, "facteur": 1}]
        r, retire = B.reduire_au_pourcentage(lignes, 10)
        self.assertEqual([(x["avant"], x["prix"], x["change"]) for x in r], [(50.0, 45.0, False), (10.0, 9.0, False)])
        self.assertEqual(retire, 11.0)

    def test_un_prix_change_depuis_repart_de_ce_prix(self):
        # la règle de prix a été rejouée (retour à 50), ou le prix retapé à 40 : le code s'applique au nouveau prix
        r, retire = B.reduire_au_pourcentage([{"prix": 50.0, "avant": 50.0, "qty": 1, "facteur": 1},
                                              {"prix": 40.0, "avant": 50.0, "qty": 1, "facteur": 1}], 10)
        self.assertEqual([(x["avant"], x["prix"]) for x in r], [(50.0, 45.0), (40.0, 36.0)])
        self.assertEqual(retire, 9.0)

    def test_ligne_ajoutee_apres_et_ligne_gratuite(self):
        r, retire = B.reduire_au_pourcentage([{"prix": 45.0, "avant": 50.0, "qty": 1, "facteur": 1},
                                              {"prix": 20.0, "avant": 0, "qty": 1, "facteur": 1},
                                              {"prix": 0.0, "avant": 0, "qty": 1, "facteur": 1}], 10)
        self.assertEqual([x["prix"] for x in r], [45.0, 18.0, 0.0])
        self.assertEqual(retire, 7.0)

    def test_l_installation_n_est_jamais_reduite(self):
        # sa décision du 05/12/2026 : « les 10 % ne touchent pas l'installation, partout »
        r, retire = B.reduire_au_pourcentage([{"prix": 700.0, "avant": 0, "qty": 1, "facteur": 1},
                                              {"prix": 60.0, "avant": 0, "qty": 1, "facteur": 1, "hors_code": True},
                                              {"prix": 10.0, "avant": 0, "qty": 1, "facteur": 1}], 10)
        self.assertEqual([(x["avant"], x["prix"], x["change"]) for x in r], [(700.0, 630.0, True), (0.0, 60.0, False), (10.0, 9.0, True)])
        self.assertEqual(retire, 71.0)
        # une ligne d'installation réduite avant la règle reprend son prix
        r, retire = B.reduire_au_pourcentage([{"prix": 54.0, "avant": 60.0, "qty": 1, "facteur": 1, "hors_code": True}], 10)
        self.assertEqual((r[0]["avant"], r[0]["prix"], r[0]["change"], retire), (0.0, 60.0, True, 0.0))
        from customization_app import installation_commande
        self.assertEqual(B.PREFIXE_INSTALLATION, installation_commande.PREFIXE)

    def test_tva_en_plus_le_client_paie_moins_ttc(self):
        _r, retire = B.reduire_au_pourcentage([{"prix": 100.0, "avant": 0, "qty": 1, "facteur": 1.19}], 10)
        self.assertEqual(retire, 11.9)

    def test_le_code_n_est_plus_refuse_sur_une_commande_d_ici(self):
        bon = {"client": "C", "statut": B.EMIS, "type_reduction": B.POURCENT_SITE, "valable_jusquau": "2027-02-01"}
        self.assertIsNone(B.raison_invalide(bon, "C", "2027-01-15"))
        self.assertIn("expiré", B.raison_invalide(bon, "C", "2027-02-02"))
        self.assertIn("autre client", B.raison_invalide(bon, "D", "2027-01-15"))

    def test_a_la_validation_le_code_quitte_le_site(self):
        class Bon:
            pass

        appels = []

        def site(methode, chemin, **k):
            appels.append((methode, chemin))
            return [{"id": 77, "usage_count": 0}] if methode == "GET" else {"id": 77}

        with patch.object(OS, "simulation", return_value=False), patch.object(OS, "_appel", side_effect=site):
            self.assertEqual(OS.retirer_du_site("AWABC12"), "retiré du site")
        self.assertEqual(appels, [("GET", "coupons"), ("DELETE", "coupons/77")])

    def test_deja_servi_sur_le_site_la_validation_est_refusee(self):
        import frappe
        with patch.object(OS, "simulation", return_value=False), patch.object(OS, "_appel", return_value=[{"id": 77, "usage_count": 1}]):
            with self.assertRaises(frappe.ValidationError):
                OS.retirer_du_site("AWABC12")

    def test_site_injoignable_la_vente_n_est_pas_bloquee(self):
        with patch.object(OS, "simulation", return_value=False), patch.object(OS, "_appel", side_effect=RuntimeError("panne")), \
                patch("frappe.log_error") as journal, patch.object(B, "_trace_client") as trace, \
                patch("frappe.db.get_value", return_value="C"):
            self.assertEqual(OS.retirer_du_site("AWABC12"), "site injoignable")
        journal.assert_called_once()
        trace.assert_called_once()

    def test_sur_le_dev_aucun_appel(self):
        with patch.object(OS, "_appel") as site:
            self.assertEqual(OS.retirer_du_site("AWABC12"), "simulé (dev)")
        site.assert_not_called()


class TestEnBase(unittest.TestCase):
    JOUR = "2027-01-12"

    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("offre_site")
        self.cfg = dict(B.reglages(), date_debut="2027-01-02", offre_site_date_debut="2027-01-02", offre_site_actif=1, offre_site_pourcent=10.0,
                        offre_site_validite_jours=30, offre_site_max_par_jour=20, offre_site_panier_max=0.0)
        exclus = self.cfg["groupes_exclus_liste"] or [""]
        self.clients = frappe.get_all("Customer", filters={"disabled": 0, "customer_group": ["not in", exclus],
                                                           "custom_gere_par_partenaire": 0}, pluck="name", limit=3)
        frappe.db.delete(B.DOCTYPE, {"client": ["in", self.clients]})
        for c in self.clients:
            frappe.db.set_value("Customer", c, "email_id", "", update_modified=False)
        frappe.db.set_value("Customer", self.clients[0], "email_id", "essai@exemple.tn", update_modified=False)

    def tearDown(self):
        import frappe
        frappe.db.rollback(save_point="offre_site")

    def _choisis(self):
        import frappe
        return [{"client": c, "nom": c, "numero": "20000000", "echeancier": None, "sms2_le": frappe.utils.getdate("2026-12-20"),
                 "gouvernorats": "Sousse"} for c in self.clients[:2]]

    def _envoyer(self, **k):
        from customization_app import fiabilite_paiement as FP

        with patch.object(OS, "candidats", return_value=(self._choisis(), {m: 0 for m in OS.MOTIFS})), patch("frappe.db.commit"), \
                patch.object(B, "reglages", return_value=self.cfg), patch.object(B, "refus_paiement", return_value=None), \
                patch.object(FP, "etat", return_value={"niveau": FP.OK}):
            return OS.envoyer(today=self.JOUR, **k)

    def test_le_passage_cree_le_code_et_previent_par_sms_et_email(self):
        import frappe
        with patch("requests.request") as site, patch("frappe.sendmail") as courriel:
            r = self._envoyer()
        site.assert_not_called()                                    # dev : le site n'est jamais appelé
        courriel.assert_not_called()
        self.assertEqual((r["codes"], r["emails"], r["echecs"], r["simules"]), (2, 1, 0, True))
        bon = frappe.get_all(B.DOCTYPE, filters={"client": self.clients[0]},
                             fields=["name", "motif", "type_reduction", "montant", "valable_jusquau", "liste_appel", "statut",
                                     "sms_texte", "email_a"])[0]
        self.assertEqual((bon.motif, bon.type_reduction, bon.montant, str(bon.valable_jusquau), bon.liste_appel, bon.statut),
                         (B.MOTIF_SITE, B.POURCENT_SITE, 10.0, "2027-02-11", OS.ORIGINE, B.EMIS))
        self.assertIn(bon.name, bon.sms_texte)
        self.assertEqual(bon.email_a, "essai@exemple.tn")
        trace = frappe.get_all("Comment", filters={"reference_doctype": "Customer", "reference_name": self.clients[0],
                                                   "content": ["like", "%" + bon.name + "%"]}, pluck="content")[0]
        self.assertIn("10 % sur une commande du site", trace)

    def test_sans_code_sur_le_site_ni_bon_ni_message(self):
        import frappe
        with patch.object(OS, "creer_code_sur_le_site", side_effect=RuntimeError("site injoignable")), \
                patch("frappe.log_error") as journal:
            r = self._envoyer()
        self.assertEqual((r["codes"], r["echecs"]), (0, 2))
        self.assertEqual(journal.call_count, 2)
        self.assertFalse(frappe.get_all(B.DOCTYPE, filters={"client": ["in", self.clients], "liste_appel": OS.ORIGINE}))

    def test_en_prod_le_code_part_au_site(self):
        class Rep:
            status_code = 201
            text = ""

            def json(self):
                return {"id": 55}

        with patch.object(OS, "simulation", return_value=False), patch.object(OS, "_cible", return_value=("https://boutique.exemple", ("k", "s"))), \
                patch("requests.request", return_value=Rep()) as site, \
                patch("customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms.envoyer_sms_verifie") as sms, \
                patch("customization_app.bons_email.simulation", return_value=True):
            r = self._envoyer()
        self.assertEqual((r["codes"], r["echecs"]), (2, 0))
        self.assertEqual(sms.call_count, 2)
        methode, url = site.call_args_list[0].args
        charge = site.call_args_list[0].kwargs["json"]
        self.assertEqual((methode, url), ("POST", "https://boutique.exemple/wp-json/wc/v3/coupons"))
        self.assertEqual((charge["discount_type"], charge["amount"], charge["usage_limit"], charge["date_expires"]),
                         ("percent", "10", 1, "2027-02-12T00:00:00"))

    def test_un_code_du_site_ne_se_pose_pas_tout_seul_sur_une_commande_d_ici(self):
        self._envoyer()
        client = self.clients[0]
        self.assertEqual(B.bons_valides(client, self.JOUR), [])                  # rien à poser sur une commande saisie ici
        tous = B.bons_valides(client, self.JOUR, avec_site=True)
        self.assertEqual(len(tous), 1)                                           # mais il compte comme « bon en cours »
        self.assertIsNone(B.bon_a_venir(client))
        self.assertEqual(B.bons_des_clients([client])[client]["reduction"], "10 % sur une commande du site")

    def test_le_suivi_marque_le_code_utilise(self):
        import frappe
        self._envoyer()
        client = self.clients[0]
        bon = frappe.db.get_value(B.DOCTYPE, {"client": client, "liste_appel": OS.ORIGINE}, "name")
        commande = frappe._dict(name="ESSAI-WEB-1", customer=client, woocommerce_id="9001", transaction_date=frappe.utils.getdate(),
                                creation=frappe.utils.now_datetime())
        vrai_get_all = frappe.get_all

        def get_all(doctype, *a, **k):
            return [commande] if doctype == "Sales Order" else vrai_get_all(doctype, *a, **k)

        reponses = {"orders/9001": {"coupon_lines": [{"code": bon.lower(), "discount": "8.403", "discount_tax": "1.597"}]}}
        with patch.object(OS, "simulation", return_value=False), patch("frappe.db.commit"), patch("frappe.get_all", side_effect=get_all), \
                patch.object(OS, "_appel", side_effect=lambda m, chemin, **k: reponses.get(chemin, [])) as site:
            r = OS.suivre_les_codes()
        self.assertEqual(r["utilises"], 1)
        self.assertEqual(site.call_args_list[0].args, ("GET", "orders/9001"))
        self.assertEqual(frappe.db.get_value(B.DOCTYPE, bon, ["statut", "commande", "montant_applique"]), (B.UTILISE, "ESSAI-WEB-1", 10.0))

    def test_sur_le_dev_le_suivi_n_appelle_pas_le_site(self):
        with patch.object(OS, "_appel") as site:
            self.assertTrue(OS.suivre_les_codes()["simule"])
        site.assert_not_called()

    def test_rien_avant_le_jour_regle_ni_si_eteint(self):
        with patch.object(B, "reglages", return_value=dict(self.cfg, offre_site_date_debut="2999-01-01")), patch.object(OS, "envoyer") as envoi:
            self.assertTrue(OS.passage_du_matin()["attente"])
        envoi.assert_not_called()
        with patch.object(B, "reglages", return_value=dict(self.cfg, offre_site_date_debut="2020-01-01", offre_site_actif=0)), patch.object(OS, "envoyer") as envoi:
            self.assertFalse(OS.passage_du_matin()["actif"])
        envoi.assert_not_called()

    def test_l_offre_du_site_a_sa_propre_date(self):
        """Sa demande du 06/12/2026 : il règle lui-même le départ de l'offre du site (arrivage attendu), sans toucher
        à la date des envois d'entretien."""
        # la date générale est loin, celle de l'offre est passée : l'offre part
        with patch.object(B, "reglages", return_value=dict(self.cfg, date_debut="2999-01-01", offre_site_date_debut="2020-01-01")), \
                patch.object(OS, "envoyer", return_value={"codes": 0}) as envoi:
            self.assertNotIn("attente", OS.passage_du_matin())
        envoi.assert_called_once()
        # l'inverse : la date générale est passée, celle de l'offre non → rien
        with patch.object(B, "reglages", return_value=dict(self.cfg, date_debut="2020-01-01", offre_site_date_debut="2999-01-01")), \
                patch.object(OS, "envoyer") as envoi:
            self.assertTrue(OS.passage_du_matin()["attente"])
        envoi.assert_not_called()

    def test_la_phrase_d_attente_de_l_offre(self):
        self.assertEqual(OS.pas_commencee({"offre_site_date_debut": "2027-02-15"}, "2027-02-14"), "L’offre du site commence le 15/02/2027.")
        self.assertIsNone(OS.pas_commencee({"offre_site_date_debut": "2027-02-15"}, "2027-02-15"))
        # date de l'offre vidée : la date générale reprend la main ; rien du tout : pas d'attente
        self.assertTrue(OS.pas_commencee({"offre_site_date_debut": "", "date_debut": "2027-01-02"}, "2026-12-06"))
        self.assertIsNone(OS.pas_commencee({}, "2026-12-06"))
        self.assertEqual(B.DEFAUTS["offre_site_date_debut"], "2027-01-02")

    def test_le_cron_du_matin_le_lance(self):
        from customization_app import bon_fidelite as BF

        with patch.object(OS, "passage_du_matin", return_value={}) as offre, patch.object(BF, "passage_du_matin", return_value={}), \
                patch.object(RB, "passage_du_matin", return_value={}):
            RB.run_cron()
        offre.assert_called_once()


class TestCampagneJamaisCommande(unittest.TestCase):
    """Campagne du 05/12/2026 : un code de 5 % pour la prochaine commande de tout client non pro qui n'a jamais commandé."""

    def _fiche(self, client, *numeros):
        return {"client": client, "nom": client, "numeros": list(numeros), "creation": None}

    def test_qui_recoit_le_code(self):
        fiches = [self._fiche("A", "20000001"), self._fiche("B", "20000002"), self._fiche("C"), self._fiche("D", "20000004"),
                  self._fiche("E", "20000001"), self._fiche("F", "20000006"), self._fiche("G", "20000007"),
                  self._fiche("H", "20000008"), self._fiche("I", "20000009")]
        retenus, ecartes = OS.trier_campagne(fiches, acheteurs={"20000004"}, deja={"F"}, en_cours={"G"}, geres={"H"}, refus={"B"})
        self.assertEqual(retenus, [{"client": "A", "nom": "A", "numero": "20000001"}, {"client": "I", "nom": "I", "numero": "20000009"}])
        self.assertEqual(ecartes, {"partenaire": 1, "refus_sms": 1, "sans_mobile": 1, "numero_d_un_acheteur": 1, "homonyme": 0,
                                   "fiche_d_essai": 0, "numero_en_double": 1, "deja_recu": 1, "bon_en_cours": 1})

    def test_les_doublons_d_un_client_qui_a_deja_commande(self):
        fiches = [dict(self._fiche("Mejri Wahid", "20000001"), homonyme=True),
                  dict(self._fiche("VEGA CABLES", "20000002"), numero_d_un_acheteur=True),     # son fixe est celui d'un acheteur
                  self._fiche("Test Hors zone", "20000003"), self._fiche("Tunisie Test Et Mesure", "20000004")]
        retenus, ecartes = OS.trier_campagne(fiches, set(), set(), set(), set(), set())
        self.assertEqual([c["client"] for c in retenus], ["Tunisie Test Et Mesure"])       # une vraie société
        self.assertEqual((ecartes["homonyme"], ecartes["numero_d_un_acheteur"], ecartes["fiche_d_essai"]), (1, 1, 1))

    def test_noms_et_numeros(self):
        self.assertEqual(OS.nom_normalise("Oueslati  Mohamed"), OS.nom_normalise("mohamed OUESLATI"))
        self.assertEqual(OS.nom_normalise("Béja Sté"), "beja ste")
        self.assertTrue(OS.nom_complet("Mejri Wahid"))
        self.assertFalse(OS.nom_complet("Mohamed"))                  # un prénom seul ne désigne personne
        self.assertFalse(OS.nom_complet("Ali B"))
        self.assertTrue(OS.fiche_d_essai("Test Hors zone"))
        self.assertTrue(OS.fiche_d_essai(" essai Salma"))
        self.assertFalse(OS.fiche_d_essai("Tunisie Test Et Mesure"))
        self.assertEqual(OS.numeros_de("71 253 255 / +216 20.000.001\n9876"), {"71253255", "20000001"})

    def test_un_nouveau_code_au_lancement_suivant_pas_avant_six_mois(self):
        bons = [("ancien", "2026-01-10 10:15:00"), ("recent", "2026-09-01 10:15:00"), ("de_ce_lancement", "2026-12-11 10:15:00")]
        lancee, jour = "2026-12-10 18:00:00", "2026-12-12 10:15:00"
        self.assertEqual(OS.deja_servis(bons, lancee, jour, 6), {"recent", "de_ce_lancement"})   # « ancien » : resservi
        self.assertEqual(OS.deja_servis(bons, lancee, jour, 0), {"ancien", "recent", "de_ce_lancement"})   # 0 = jamais deux fois
        # Une campagne qui tourne sans être relancée ne ressert personne, même un an plus tard.
        self.assertEqual(OS.deja_servis([("a", "2026-12-11 10:15:00")], lancee, "2027-12-20 10:15:00", 6), {"a"})
        # Pas lancée : l'aperçu répond comme si on la lançait maintenant.
        self.assertEqual(OS.deja_servis(bons, None, jour, 6), {"recent", "de_ce_lancement"})

    def test_le_sms_tient_en_un_seul(self):
        import frappe
        from customization_app import modeles_sms as M
        frappe.set_user("Administrator")
        texte = OS.texte_sms_campagne(M.textes(), "Mohamed Amine  Ben Abdallah", 5.0, "AWABC12", "2027-01-04", "www.aquaworldservicing.com")
        for attendu in ("Bonjour Mohamed Amine Ben Abdallah,", "-5%", "prochaine commande", "AWABC12", "au panier", "04/01/2027",
                        "www.aquaworldservicing.com"):
            self.assertIn(attendu, texte)
        self.assertNotIn("{", texte)
        a = M.analyser(texte)
        self.assertEqual((a["unicode"], a["segments"]), (False, 1))

    def test_l_email(self):
        from customization_app import bons_email as E

        sujet, page = E.contenu_campagne("Sami", "5 % sur une commande du site", "2027-01-04", "AWABC12", "www.aquaworldservicing.com")
        self.assertIn("prochaine commande", sujet)
        for attendu in ("AWABC12", "5 % sur une commande du site", "04/01/2027", "https://www.aquaworldservicing.com",
                        "prochaine commande", "par téléphone", "<b>panier</b>"):
            self.assertIn(attendu, page)
        self.assertNotIn("filtres", page)

    def test_reglages_par_defaut(self):
        d = B.DEFAUTS
        self.assertEqual((d["campagne_pourcent"], d["campagne_validite_jours"], d["campagne_max_par_jour"], d["campagne_lancee_le"],
                          d["campagne_redite_mois"]), (5.0, 30, 100, "", 6))
        from customization_app import bons_bilan as BB
        self.assertEqual(BB.ORIGINE_CAMPAGNE, OS.ORIGINE_CAMPAGNE)


class TestCampagneEnBase(unittest.TestCase):
    JOUR = "2026-12-10"

    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("campagne")
        self.cfg = dict(B.reglages(), campagne_pourcent=5.0, campagne_validite_jours=30, campagne_max_par_jour=2,
                        campagne_lien="www.aquaworldservicing.com", campagne_lancee_le="2026-12-09 18:00:00")
        frappe.db.delete(B.DOCTYPE, {"liste_appel": OS.ORIGINE_CAMPAGNE})

    def tearDown(self):
        import frappe
        frappe.db.rollback(save_point="campagne")

    def _passage(self, **k):
        with patch("frappe.db.commit"), patch.object(B, "reglages", return_value=self.cfg), patch.object(B, "refus_paiement", return_value=None):
            return OS.envoyer_campagne(today=self.JOUR, **k)

    def test_les_candidats_n_ont_jamais_commande_et_ne_sont_pas_pros(self):
        import frappe
        retenus, _ecartes = OS.candidats_campagne(self.cfg)
        self.assertTrue(retenus)
        clients = [c["client"] for c in retenus]
        self.assertEqual(len(clients), len(set(clients)))
        self.assertEqual(len({c["numero"] for c in retenus}), len(retenus))      # un numéro ne reçoit qu'un code
        for doctype in ("Sales Order", "Delivery Note", "Sales Invoice"):
            self.assertFalse(frappe.get_all(doctype, filters={"customer": ["in", clients], "docstatus": 1}, limit=1), doctype)
        pros = set(self.cfg["groupes_exclus_liste"]) | {"Quincaillerie", "Technicien", "Compte Pro", "Pro Grand Rayon"}
        self.assertFalse(frappe.get_all("Customer", filters={"name": ["in", clients], "customer_group": ["in", list(pros)]}, limit=1))

    def test_un_client_cree_apres_le_lancement_n_y_entre_pas(self):
        import frappe
        retenus, _e = OS.candidats_campagne(self.cfg)
        dernier = retenus[0]["client"]                                           # la fiche la plus récente
        cree_le = frappe.db.get_value("Customer", dernier, "creation")
        avant, _e = OS.candidats_campagne(self.cfg, cree_le)
        self.assertNotIn(dernier, [c["client"] for c in avant])

    def test_le_passage_sert_n_clients_par_jour_une_seule_fois(self):
        import frappe
        with patch("requests.request") as site, patch("frappe.sendmail") as courriel:
            a_blanc = self._passage(dry_run=True)
            self.assertFalse(frappe.get_all(B.DOCTYPE, filters={"liste_appel": OS.ORIGINE_CAMPAGNE}))
            r = self._passage()
            suite = self._passage()
        site.assert_not_called()                                    # dev : ni site, ni e-mail, ni SMS
        courriel.assert_not_called()
        self.assertEqual((a_blanc["candidats"], r["codes"], r["echecs"], r["simules"]), (2, 2, 0, True))
        self.assertEqual(r["reste"], a_blanc["reste"] - 2)
        bons = frappe.get_all(B.DOCTYPE, filters={"liste_appel": OS.ORIGINE_CAMPAGNE},
                              fields=["name", "client", "motif", "type_reduction", "montant", "valable_jusquau", "statut", "sms_texte"])
        self.assertEqual(len(bons), 4)                              # deux passages, quatre clients différents
        self.assertEqual(len({b.client for b in bons}), 4)
        self.assertEqual(suite["codes"], 2)
        for b in bons:
            self.assertEqual((b.motif, b.type_reduction, b.montant, str(b.valable_jusquau), b.statut),
                             (OS.MOTIF_CAMPAGNE, B.POURCENT_SITE, 5.0, "2027-01-09", B.EMIS))
            self.assertIn(b.name, b.sms_texte)
            self.assertIn("-5%", b.sms_texte)
        # Le code se donne aussi au téléphone : il compte parmi les bons que la commande saisie ici accepte.
        self.assertEqual(B.bons_valides(bons[0].client, self.JOUR, avec_site=True)[0]["name"], bons[0].name)
        self.assertTrue(B.bons_des_clients([bons[0].client])[bons[0].client]["site"])

    def test_trois_echecs_de_suite_arretent_le_passage(self):
        self.cfg["campagne_max_par_jour"] = 10
        with patch.object(OS, "creer_code_sur_le_site", side_effect=RuntimeError("site injoignable")) as site, \
                patch("frappe.log_error"):
            r = self._passage()
        self.assertEqual((r["codes"], r["echecs"], r.get("arret")), (0, 3, True))
        self.assertEqual(site.call_count, 3)

    def test_rien_tant_qu_elle_n_est_pas_lancee(self):
        with patch.object(B, "reglages", return_value=dict(self.cfg, campagne_lancee_le="")), patch.object(OS, "envoyer_campagne") as envoi:
            self.assertEqual(OS.passage_campagne(), {"lancee": False})
        envoi.assert_not_called()
        with patch.object(B, "reglages", return_value=self.cfg), patch.object(OS, "envoyer_campagne", return_value={"codes": 2}) as envoi:
            self.assertEqual(OS.passage_campagne(), {"codes": 2})
        envoi.assert_called_once()

    def test_seule_la_direction_la_lance(self):
        import frappe
        self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func.get(OS.lancer_campagne), ["POST"])
        self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func.get(OS.arreter_campagne), ["POST"])
        autre = next((u for u in frappe.get_all("User", filters={"enabled": 1, "user_type": "System User",
                                                                 "name": ["not in", ["Administrator", "Guest"]]}, pluck="name")
                      if "System Manager" not in frappe.get_roles(u)), None)
        if not autre:
            self.skipTest("tous les utilisateurs sont de la direction")
        frappe.set_user(autre)
        try:
            with self.assertRaises(frappe.PermissionError):
                OS.lancer_campagne()
        finally:
            frappe.set_user("Administrator")

    def test_le_cron_du_matin_la_lance(self):
        from customization_app import bon_fidelite as BF

        with patch.object(OS, "passage_du_matin", return_value={}), patch.object(BF, "passage_du_matin", return_value={}), \
                patch.object(RB, "passage_du_matin", return_value={}), patch.object(OS, "passage_campagne", return_value={}) as campagne:
            RB.run_cron()
        campagne.assert_called_once()

