"""Clients « Hors service » (06/12/2026) : code filtres à ceux qui ne veulent pas de technicien (« Fait lui-même »,
vrais refus — sa décision), un seul SMS « Remise en service » aux injoignables, rien à qui n'a plus d'appareil."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from customization_app import bons_reduction as B
from customization_app import hors_service as HS


class TestSansAppareil(unittest.TestCase):
    def test_la_reponse_de_la_liste(self):
        from customization_app import liste_appels as LA

        self.assertEqual(HS.PAS_DE_SYSTEME, LA.PAS_DE_SYSTEME)
        self.assertEqual(HS.FAIT_LUI_MEME, LA.FAIT_LUI_MEME)
        self.assertTrue(HS.sans_appareil(LA.PAS_DE_SYSTEME, ""))

    def test_les_refus_qui_le_disent(self):
        # les refus qualifiés relevés sur la copie de prod du 03/12/2026
        for refus in ("perdu : n'a plus l'osmoseur", "perdu : n’habite pas dans cette maison", "perdu : pas d'appareil",
                      "perdu : a déménagé", "perdu : appareil vendu"):
            self.assertTrue(HS.sans_appareil("Autres reponses", refus), refus)

    def test_un_refus_ordinaire_garde_son_appareil(self):
        for refus in ("perdu : pas besoin d'entretien", "perdu : refuse l'entretien", "perdu : n'utilise pas l'osmoseur",
                      "perdu : Non veut plus d'entretien", "", None):
            self.assertFalse(HS.sans_appareil("Autres reponses", refus), refus)


class TestClasser(unittest.TestCase):
    def test_plus_d_appareil_rien(self):
        self.assertEqual(HS.classer("Perdu", HS.PAS_DE_SYSTEME, "", True), HS.RIEN)
        self.assertEqual(HS.classer("Perdu", "Autres reponses", "perdu : n'a plus l'osmoseur", True), HS.RIEN)

    def test_fait_lui_meme_ses_filtres(self):
        self.assertEqual(HS.classer("", HS.FAIT_LUI_MEME, "", True), HS.FILTRES)
        self.assertEqual(HS.classer("À requalifier", HS.FAIT_LUI_MEME, "", False), HS.FILTRES)

    def test_un_vrai_refus_recoit_le_bon_de_remise_filtres(self):
        # sa décision du 06/12/2026 : « les vrais refus : envoie un bon de remise filtres »
        self.assertEqual(HS.classer("Perdu", "Autres reponses", "perdu : pas besoin d'entretien", True), HS.FILTRES)
        self.assertEqual(HS.classer("Perdu", "Ne répond pas 2ieme appel", "", True), HS.FILTRES)
        self.assertEqual(HS.classer("", "Autres reponses", "perdu : refuse l'entretien", True), HS.FILTRES)

    def test_les_injoignables_un_sms_de_remise_en_service(self):
        for reponse in ("Ne répond pas 2ieme appel", "Autres reponses", "Il va passer au magasin", "", None):
            self.assertEqual(HS.classer("À requalifier", reponse, "", True), HS.REMISE, reponse)

    def test_sans_technicien_possible_le_code_du_site(self):
        # hors de nos gouvernorats, main d'œuvre au-dessus du plafond, remise en service déjà reçue
        self.assertEqual(HS.classer("", "Ne répond pas 2ieme appel", "", False), HS.FILTRES)


class TestReglages(unittest.TestCase):
    def test_tout_est_reglable(self):
        import json, os

        self.assertEqual([B.DEFAUTS[k] for k in ("hors_actif", "hors_filtres", "hors_remise", "hors_max_par_jour", "hors_redite_mois")],
                         [1, 1, 1, 10, 12])
        chemin = os.path.join(os.path.dirname(B.__file__), "customize_erpnext", "doctype", "config_bons_reduction",
                              "config_bons_reduction.json")
        d = json.load(open(chemin, encoding="utf-8"))
        champs = {f["fieldname"] for f in d["fields"]}
        for cle in ("hors_actif", "hors_filtres", "hors_remise", "hors_max_par_jour", "hors_redite_mois"):
            self.assertIn(cle, champs)
            self.assertIn(cle, d["field_order"])

    def test_le_cron_du_matin_le_lance(self):
        import inspect
        from customization_app import relance_bon as RB

        self.assertIn("hors_service.passage_du_matin", inspect.getsource(RB.run_cron))


class TestPassage(unittest.TestCase):
    """En base, sur de vrais clients prêtés au badge le temps du test (tout est défait)."""

    JOUR = "2027-01-12"

    def setUp(self):
        import frappe
        from customization_app import badges_client as BC

        frappe.set_user("Administrator")
        frappe.db.savepoint("hors_service_test")
        frappe.db.sql("update tabCustomer set custom_badge_entretien = '' where custom_badge_entretien = %s", BC.HORS)
        self.clients = frappe.get_all("Customer", filters={"disabled": 0}, pluck="name", limit=6)
        for c in self.clients:
            frappe.db.set_value("Customer", c, {"custom_badge_entretien": BC.HORS, "custom_statut_relance": ""}, update_modified=False)
        frappe.db.delete(B.DOCTYPE, {"client": ["in", self.clients]})
        self.cfg = dict(B.reglages(), hors_actif=1, hors_filtres=1, hors_remise=1, hors_max_par_jour=10, hors_redite_mois=12,
                        date_debut="2027-01-02", offre_site_date_debut="2027-01-02",
                        validite_appel_jours=30, retour_type=B.MO_OFFERTE, complet_retour=1, retour_une_fois=1)

    def tearDown(self):
        import frappe
        frappe.db.rollback(save_point="hors_service_test")

    def _candidats(self, reponses=None, refus_sms=(), a_domicile=True, cfg=None, exclus=()):
        import frappe
        from customization_app import fiabilite_paiement as FP
        from customization_app import relance_bon as RB
        from customization_app import relances_config as RC

        fiches = {c: frappe._dict(name=c, customer_name="Client %d" % i, telephones="20 111 22%d" % i, mobile_no="",
                                  secteurs="Secteur 1", gouvernorats="Tunis") for i, c in enumerate(self.clients)}
        with patch.object(RB, "_fiches", return_value=fiches), patch.object(HS, "_reponses", return_value=reponses or {}), \
                patch.object(HS, "_appareils", return_value={c: ("votre osmoseur domestique", a_domicile) for c in self.clients}), \
                patch.object(RC, "clients_refus_sms", return_value=set(refus_sms)), \
                patch.object(RB, "dans_nos_secteurs", return_value=True), patch.object(RB, "hors_de_la_zone", return_value=False), \
                patch.object(B, "_client_exclu", side_effect=lambda c, cfg: "pro" if c in exclus else None), \
                patch.object(FP, "etat", return_value={"niveau": FP.OK}):
            return HS.candidats(self.JOUR, cfg or self.cfg)

    def test_qui_recoit_quoi(self):
        import frappe

        a, b, c, d, e, f = self.clients
        frappe.db.set_value("Customer", b, "custom_statut_relance", "Perdu", update_modified=False)
        frappe.get_doc({"doctype": B.DOCTYPE, "client": f, "motif": B.MOTIF_EXCUSE, "type_reduction": B.MONTANT_FIXE,
                        "montant": 10, "valable_jusquau": "2027-06-01"}).insert(ignore_permissions=True)
        reponses = {a: {"reponse": HS.FAIT_LUI_MEME, "refus": ""},
                    b: {"reponse": "Autres reponses", "refus": "perdu : pas besoin d'entretien"},
                    c: {"reponse": "Ne répond pas 2ieme appel", "refus": ""},
                    d: {"reponse": HS.PAS_DE_SYSTEME, "refus": ""}}
        choisis, ecartes = self._candidats(reponses, refus_sms={e})
        self.assertEqual({x["client"]: x["envoi"] for x in choisis}, {a: HS.FILTRES, b: HS.FILTRES, c: HS.REMISE})
        self.assertEqual({k: v for k, v in ecartes.items() if v and k in HS.MOTIFS},
                         {"sans_appareil": 1, "refus_sms": 1, "bon_en_cours": 1})
        self.assertEqual((ecartes["filtres"], ecartes["remise"], ecartes["total"]), (2, 1, 3))

    def test_pas_deux_fois_dans_l_annee_et_la_limite_du_jour(self):
        import frappe

        a = self.clients[0]
        bon = frappe.get_doc({"doctype": B.DOCTYPE, "client": a, "motif": B.MOTIF_SITE, "type_reduction": B.POURCENT_SITE,
                              "montant": 10, "valable_jusquau": "2026-12-01", "liste_appel": HS.ORIGINE}).insert(ignore_permissions=True)
        frappe.db.set_value(B.DOCTYPE, bon.name, {"statut": B.EXPIRE, "creation": "2026-11-01 10:00:00"}, update_modified=False)
        choisis, ecartes = self._candidats(cfg=dict(self.cfg, hors_max_par_jour=2))
        self.assertNotIn(a, [x["client"] for x in choisis])
        self.assertEqual((ecartes["deja_recu"], len(choisis), ecartes["en_attente"]), (1, 2, 3))

    def test_chaque_envoi_se_coupe(self):
        choisis, ecartes = self._candidats(cfg=dict(self.cfg, hors_remise=0))
        self.assertEqual((choisis, ecartes["eteint"]), ([], 6))                      # tous injoignables : rien ne part
        choisis, _e = self._candidats(a_domicile=False, cfg=dict(self.cfg, hors_remise=0))
        self.assertEqual({x["envoi"] for x in choisis}, {HS.FILTRES})                # pas de technicien possible : le code

    def test_un_pro_ou_un_client_du_partenaire_jamais(self):
        choisis, ecartes = self._candidats(exclus=set(self.clients[:2]))
        self.assertEqual((len(choisis), ecartes["exclu"]), (4, 2))

    def test_rien_avant_les_jours_regles_ni_si_eteint(self):
        with patch.object(B, "reglages", return_value=dict(self.cfg, hors_actif=0)), patch.object(HS, "envoyer") as envoi:
            self.assertEqual(HS.passage_du_matin(), {"actif": False})
        with patch.object(B, "reglages", return_value=dict(self.cfg, date_debut="2999-01-01", offre_site_date_debut="2999-01-01")), \
                patch.object(HS, "envoyer") as envoi2:
            r = HS.passage_du_matin()
        self.assertTrue(r["attente"][HS.FILTRES] and r["attente"][HS.REMISE])
        envoi.assert_not_called()
        envoi2.assert_not_called()

    def test_la_remise_en_service_cree_le_bon_et_ne_part_qu_une_fois(self):
        import frappe

        c = self.clients[0]
        un = [{"client": c, "nom": "Client 0", "numero": "20111220", "envoi": HS.REMISE, "reponse": "Ne répond pas 2ieme appel",
               "appareil": "votre osmoseur domestique", "secteurs": "Secteur 1"}]
        from customization_app import bons_email, offre_site as OS

        with patch.object(HS, "candidats", return_value=(un, {m: 0 for m in HS.MOTIFS})), patch.object(B, "reglages", return_value=self.cfg), \
                patch.object(OS, "simulation", return_value=True), patch("frappe.db.commit"), \
                patch.object(bons_email, "envoyer", return_value={"etat": "pas d'adresse"}), patch.object(B, "_trace_client"):
            r = HS.envoyer(today=self.JOUR)
        self.assertEqual((r["bons"], r["codes"], r["echecs"]), (1, 0, 0))
        bon = frappe.get_all(B.DOCTYPE, filters={"client": c}, fields=["motif", "type_reduction", "liste_appel", "statut",
                                                                     "valable_jusquau", "sms_texte", B.CHAMP_COMPLET])[0]
        self.assertEqual((bon.motif, bon.type_reduction, bon.liste_appel, bon.statut, str(bon.valable_jusquau), bon[B.CHAMP_COMPLET]),
                         (B.MOTIF_RETOUR, B.MO_OFFERTE, HS.ORIGINE, B.EMIS, "2027-02-11", 1))
        self.assertIn("si entretien complet", bon.sms_texte)
        # le lendemain : il a un bon en cours, et la remise en service ne se redonne pas
        choisis, ecartes = self._candidats()
        self.assertNotIn(c, [x["client"] for x in choisis])


if __name__ == "__main__":
    unittest.main()
