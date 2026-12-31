"""Historique client et pièces à proposer (07/10/2026) — règles pures, sans la base."""
import copy
import datetime
import json
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

from customization_app import historique_client as H
from customization_app import pieces_a_changer as P
from customization_app.Maintenance import update_schedule as U

REGLES = {p["cle"]: dict(p) for p in P.DEFAUT_PIECES}
AUJ = "2026-10-07"


def evt(date, achat=(), machine=None, code="X", auto=False):
    return {"date": date, "achat": set(achat), "machine": machine, "code": code, "auto_uv": auto}


def par_cle(pieces):
    return {p["cle"]: p for p in pieces}


class TestArticles(unittest.TestCase):
    def test_cartouches_osmoseur(self):
        self.assertEqual(P.pieces_de_l_article("PF-10'-PP-UDF-CTO", "Cartouches anti-sédiment"), {"pp", "udf", "cto"})
        self.assertEqual(P.pieces_de_l_article("C-10'-PP-5m", "Cartouches anti-sédiment"), {"pp"})
        self.assertEqual(P.pieces_de_l_article("QF-10'-UDF", "Cartouches à charbon"), {"udf"})
        self.assertEqual(P.pieces_de_l_article("C-10'-CTO", "Cartouches à charbon"), {"cto"})
        self.assertEqual(P.pieces_de_l_article("F-T33-C-QF", "Filtres T33"), {"t33"})
        self.assertEqual(P.pieces_de_l_article("F-T33-M", "Filtres T33"), {"mineral"})
        self.assertEqual(P.pieces_de_l_article("F-T33-A", "Filtres T33"), {"alcalin"})
        self.assertEqual(P.pieces_de_l_article("M-75-Pu", "Membranes RO domestiques (≤100 GPD)"), {"membrane"})

    def test_lampes_resine_et_main_d_oeuvre(self):
        self.assertEqual(P.pieces_de_l_article("L-UV-6w", "Accessoires UV"), {"lampe_uv:6"})
        self.assertEqual(P.pieces_de_l_article("L-UV-55w", "Accessoires UV"), {"lampe_uv:55"})
        self.assertEqual(P.pieces_de_l_article("R-L", "Consommables & Accessoires"), {"resine"})
        self.assertEqual(P.pieces_de_l_article("M-E-OD", "Main d’œuvre"), set())     # main d'œuvre ≠ membrane
        self.assertEqual(P.pieces_de_l_article("S-S25", "Consommables & Accessoires"), set())   # le sel n'est pas suivi

    def test_porte_filtre_suivi_a_l_article(self):
        self.assertEqual(P.pieces_de_l_article("C-20'-PP-5m", "Cartouches anti-sédiment"), {"pf:C-20'-PP-5m"})
        self.assertEqual(P.pieces_de_l_article("C-10'-Bob-25m", "Cartouches anti-sédiment"), {"pf:C-10'-Bob-25m"})

    def test_pack_entretien_jamais_une_cartouche(self):
        """Les anciens packs désactivés sont rangés dans « Cartouches anti-sédiment » : leur contenu compte, pas eux."""
        self.assertEqual(P.pieces_de_l_article("P-E-2an-7-V", "Cartouches anti-sédiment"), set())


class TestMachines(unittest.TestCase):
    def test_etapes_du_code(self):
        self.assertEqual(P.etapes_du_code("AP-M-AJ-7-MA-SM"), {"mineral": True, "alcalin": True, "uv": False, "auto": False})
        self.assertEqual(P.etapes_du_code("AP-M-AJ-7-MUA-SM"), {"mineral": True, "alcalin": False, "uv": True, "auto": True})
        self.assertEqual(P.etapes_du_code("AP-P-EP-8-MAUA-SM"), {"mineral": True, "alcalin": True, "uv": True, "auto": True})
        self.assertEqual(P.etapes_du_code("AP-SM-8-DF"), {"mineral": True, "alcalin": True, "uv": True, "auto": False})
        self.assertEqual(P.etapes_du_code("AP-7-P"), {"mineral": True, "alcalin": True, "uv": False, "auto": False})
        self.assertEqual(P.etapes_du_code("AP-M-AJ-5-SM"), {"mineral": False, "alcalin": False, "uv": False, "auto": False})

    def test_osmoseur_lit_son_contenu(self):
        m = P.machine_de_la_ligne("AP-SM-8-DF", "RO domestique avec pompe", ["AP-SM-5", "M-75-DF", "F-T33-M", "F-T33-A", "F-UV-6w"])
        self.assertEqual(m["type"], "osmoseur")
        self.assertEqual(m["pieces"], {"pp", "udf", "cto", "t33", "membrane", "mineral", "alcalin", "lampe_uv:6"})
        self.assertFalse(m["auto"])
        self.assertTrue(P.machine_de_la_ligne("AP-X", "RO domestique avec pompe", ["Rel-24V"])["auto"])

    def test_porte_filtres(self):
        self.assertEqual(P.machine_de_la_ligne("P-F-T-10'-O-SC", "Porte-filtres", [])["pieces"], {"pp", "udf", "cto"})
        self.assertEqual(P.machine_de_la_ligne("P-F-S-10'-T-v2", "Porte-filtres", [])["pieces"], {"pp"})
        self.assertIsNone(P.machine_de_la_ligne("P-F-10'-O", "Porte-filtres", []))      # boîtier de rechange d'osmoseur

    def test_adoucisseur_et_uv(self):
        self.assertEqual(P.machine_de_la_ligne("Ad-25L", "Adoucisseurs Domestiques", [])["pieces"], {"resine"})
        self.assertEqual(P.machine_de_la_ligne("F-UV-12w", "Filtres UV", [])["pieces"], {"lampe_uv:12"})


class TestCalcul(unittest.TestCase):
    RO = {"type": "osmoseur", "pieces": {"pp", "udf", "cto", "t33", "membrane", "lampe_uv:6"}, "auto": False}

    def test_cas_reel_anis_dammak(self):
        """Osmoseur 8 étages du 26/02/2025, cartouches rachetées le 08/01/2026, lampe UV jamais changée."""
        evts = [evt("2025-02-26", machine=self.RO, code="AP-SM-8-DF"),
                evt("2026-01-08", achat={"pp", "udf", "cto", "t33", "membrane"}, code="C-10'-CTO")]
        r = par_cle(P.calculer(evts, REGLES, AUJ))
        self.assertEqual((r["pp"]["statut"], r["pp"]["echeance"]), ("retard", "2026-07-08"))
        self.assertEqual((r["lampe_uv:6"]["statut"], r["lampe_uv:6"]["echeance"], r["lampe_uv:6"]["origine"]),
                         ("retard", "2025-11-26", "pose"))
        self.assertEqual((r["t33"]["statut"], r["t33"]["echeance"]), ("ok", "2027-01-08"))
        self.assertEqual(r["membrane"]["echeance"], "")
        self.assertEqual(r["membrane"]["statut"], "controle")
        self.assertFalse(r["membrane"]["remplacement_autorise"])

    def test_la_quantite_ne_compte_pas(self):
        """Trois minéraux le même jour = un seul changement : le compteur part de cette date."""
        evts = [evt("2026-02-12", achat={"mineral"}), evt("2026-02-12", achat={"mineral"}), evt("2026-02-12", achat={"mineral"})]
        self.assertEqual(par_cle(P.calculer(evts, REGLES, AUJ))["mineral"]["echeance"], "2027-02-12")

    def test_le_dernier_achat_remet_le_compteur(self):
        evts = [evt("2025-01-10", achat={"pp"}), evt("2026-06-01", achat={"pp"})]
        self.assertEqual(par_cle(P.calculer(evts, REGLES, AUJ))["pp"]["echeance"], "2026-12-01")

    def test_activation_automatique_sans_rappel_de_lampe(self):
        evts = [evt("2025-01-01", machine=self.RO), evt("2026-05-07", code="Rel-24V", auto=True)]
        self.assertNotIn("lampe_uv:6", par_cle(P.calculer(evts, REGLES, AUJ)))

    def test_uv_toute_la_maison_garde_ses_9_mois(self):
        uv = {"type": "uv", "pieces": {"lampe_uv:12"}, "auto": False}
        evts = [evt("2026-01-20", machine=uv), evt("2026-02-01", code="Rel-24V", auto=True)]
        self.assertEqual(par_cle(P.calculer(evts, REGLES, AUJ))["lampe_uv:12"]["echeance"], "2026-10-20")

    def test_resine_trois_ans_et_test_de_durete(self):
        ad = {"type": "adoucisseur", "pieces": {"resine"}, "auto": False}
        r = par_cle(P.calculer([evt("2023-09-01", machine=ad)], REGLES, AUJ))["resine"]
        self.assertEqual((r["echeance"], r["statut"]), ("2026-09-01", "retard"))
        self.assertIn("dureté", r["message"])

    def test_porte_filtre_selon_son_rythme(self):
        evts = [evt("2025-01-01", achat={"pf:C-20'-PP"}), evt("2025-04-01", achat={"pf:C-20'-PP"}),
                evt("2025-07-01", achat={"pf:C-20'-PP"})]
        r = par_cle(P.calculer(evts, REGLES, "2025-08-01", {"C-20'-PP": "PP 20 pouces"}))["pf:C-20'-PP"]
        self.assertEqual((r["intervalle_mois"], r["appris"], r["echeance"], r["libelle"]), (3, True, "2025-10-01", "PP 20 pouces"))

    def test_porte_filtre_achat_unique_intervalle_par_defaut(self):
        r = par_cle(P.calculer([evt("2026-01-01", achat={"pf:C-BIG"})], REGLES, AUJ))["pf:C-BIG"]
        self.assertEqual((r["intervalle_mois"], r["appris"]), (6, False))

    def test_cartouches_10_pouces_suivent_l_osmoseur(self):
        """Avec un osmoseur, le PP garde ses 6 mois même si le client a aussi un porte-filtre 10"."""
        pf = {"type": "porte_filtre", "pieces": {"pp"}, "auto": False}
        evts = [evt("2025-01-01", machine=pf), evt("2025-02-01", achat={"pp"}), evt("2025-03-01", achat={"pp"}),
                evt("2025-04-01", achat={"membrane"})]                          # membrane achetée = il a un osmoseur
        r = par_cle(P.calculer(evts, REGLES, AUJ))["pp"]
        self.assertEqual((r["intervalle_mois"], r["appris"]), (6, False))

    def test_ancien_bientot(self):
        r = par_cle(P.calculer([evt("2023-01-01", achat={"t33"}), evt("2026-04-20", achat={"pp"})], REGLES, AUJ))
        self.assertEqual(r["t33"]["statut"], "ancien")                         # > 2 intervalles de retard
        self.assertEqual(r["pp"]["statut"], "bientot")                         # échéance 20/10, dans 13 j

    def test_piece_desactivee(self):
        regles = {**REGLES, "membrane": {**REGLES["membrane"], "actif": 0}}
        self.assertNotIn("membrane", par_cle(P.calculer([evt("2020-01-01", achat={"membrane"})], regles, AUJ)))


class TestAffichage(unittest.TestCase):
    def test_pack_filtre_regroupe(self):
        pieces = P.calculer([evt("2026-01-08", achat={"pp", "udf", "cto"}), evt("2026-05-01", achat={"t33", "mineral"})],
                            REGLES, AUJ)
        g = P.regrouper(pieces)
        self.assertEqual([x["libelle"] for x in g], ["Pack filtre PP + UDF + CTO", "T33 + Minéral"])
        self.assertIn("Pack filtre PP + UDF + CTO (retard 3 mois)", P.texte_court(g))   # dû le 08/07, 91 j
        self.assertNotIn("T33", P.texte_court(g))                               # à jour : pas proposé

    def test_echeances_eloignees_pas_regroupees(self):
        g = P.regrouper(P.calculer([evt("2026-01-08", achat={"pp"}), evt("2026-06-01", achat={"udf"})], REGLES, AUJ))
        self.assertEqual(sorted(x["cle"] for x in g), ["pp", "udf"])


class TestHistorique(unittest.TestCase):
    def test_nature_commentaire(self):
        self.assertEqual(H.nature_commentaire("📵 1er appel sans réponse — appel de Salma"), "appel")
        self.assertEqual(H.nature_commentaire("[RELANCE-PAIEMENT] | SMS | ok"), "relance")
        self.assertEqual(H.nature_commentaire("🗺️ Tournée optimisée"), "auto")
        self.assertEqual(H.nature_commentaire("le client va vérifier avec sa femme"), "note")

    def test_premiers_passages(self):
        """Qui a appelé et quand : la PREMIÈRE modification de la ligne, lue dans le suivi de la liste."""
        v1 = {"owner": "salma@x", "creation": "2026-09-29 16:35",
              "data": json.dumps({"row_changed": [["clients", 57, "r1", [["a_été_appelé", 0, 1], ["resume_appel", "", "Ne répond pas 1er appel"]]]]})}
        v2 = {"owner": "hedi@x", "creation": "2026-10-01 10:00",
              "data": json.dumps({"row_changed": [["clients", 57, "r1", [["resume_appel", "Ne répond pas 1er appel", "Rendez-vous pris"]]],
                                                  ["clients", 3, "r2", [["secteur", "", "S1"]]]]})}
        p = H.premiers_passages([v1, v2], {"r1", "r2"})
        self.assertEqual((p["r1"]["par"], p["r1"]["le"]), ("salma@x", "2026-09-29 16:35"))
        self.assertNotIn("r2", p)                                              # le secteur n'est pas un appel

    def test_texte_sans_html(self):
        self.assertEqual(H.texte("<div class='ql-editor'><p>Rappeler&nbsp;demain</p></div>"), "Rappeler demain")
        # Une note d'appel est échappée à l'écriture : elle doit se relire telle que l'opératrice l'a tapée.
        self.assertEqual(H.texte("Test note d&apos;appel &lt;b&gt;gras&lt;/b&gt;"), "Test note d'appel <b>gras</b>")


class TestChronologieAppels(unittest.TestCase):
    def _version(self, date, auteur, changements):
        return {"creation": date, "owner": auteur,
                "data": json.dumps({"row_changed": [["clients", 1, "ligne-1", changements]]})}

    def test_deux_appels_gardent_leur_resultat_date_et_auteur(self):
        versions = [
            self._version("2026-12-02 15:40:00", "salma", [
                ["a_été_appelé", 0, 1], ["resume_appel", "", "Ne répond pas 1er appel"]]),
            self._version("2026-12-04 10:15:00", "amira", [
                ["resume_appel", "Ne répond pas 1er appel", "Rendez-vous pris"],
                ["reponse_client", "", "Mardi matin"]]),
        ]
        etapes = H.passages_appels(list(reversed(versions)), {"ligne-1"})["ligne-1"]
        self.assertEqual([(e["le"], e["par"], e["champs"]["resume_appel"]) for e in etapes], [
            ("2026-12-02 15:40:00", "salma", "Ne répond pas 1er appel"),
            ("2026-12-04 10:15:00", "amira", "Rendez-vous pris"),
        ])
        self.assertEqual(etapes[0]["champs"].get("reponse_client"), "")
        self.assertEqual(etapes[1]["champs"]["reponse_client"], "Mardi matin")
        ligne = H.frappe._dict(name="ligne-1", parent="LISTE-1", type_liste="Entretien", date="2026-12-01",
                               docstatus=1, appele=1, resume_appel="Rendez-vous pris", reponse_client="Mardi matin")
        with patch.object(H.frappe, "db", Mock()) as db:
            db.sql.side_effect = [[ligne], versions]
            affiches = H._appels_des_listes("CLIENT-1")
        self.assertEqual(len(affiches), 2)
        self.assertEqual(affiches[0]["titre"], "Entretien — Ne répond pas 1er appel")
        self.assertEqual(affiches[0]["texte"], "")
        self.assertEqual(affiches[1]["par"], "amira")
        self.assertEqual(affiches[1]["date"], "2026-12-04 10:15:00")

    def test_modifications_administratives_et_note_ne_creent_pas_d_appel(self):
        versions = [
            self._version("2026-12-02 15:40:00", "salma", [
                ["a_été_appelé", 0, 1], ["resume_appel", "", "Ne répond pas"]]),
            self._version("2026-12-03 07:00:00", "Administrator", [["secteur", "A", "B"]]),
            self._version("2026-12-03 08:00:00", "salma", [["a_été_appelé", "1", 1]]),
            self._version("2026-12-03 09:00:00", "amira", [["reponse_client", "", "Préférer le matin"]]),
            self._version("2026-12-04 07:00:00", "Administrator", [
                ["a_été_appelé", 1, 0], ["resume_appel", "Ne répond pas", ""],
                ["reponse_client", "Préférer le matin", ""]]),
        ]
        etapes = H.passages_appels(versions, {"ligne-1"})["ligne-1"]
        self.assertEqual([e["genre"] for e in etapes], ["appel", "note"])
        self.assertEqual(etapes[1]["titre"], "Compte rendu complété")

    def test_sans_version_la_date_de_liste_reste_explicitement_incertaine(self):
        ligne = H.frappe._dict(name="ligne-1", parent="LISTE-1", type_liste="Entretien", date="2026-12-01",
                               docstatus=1, appele=1, resume_appel="Rendez-vous pris", reponse_client="Matin")
        with patch.object(H.frappe, "db", Mock()) as db:
            db.sql.side_effect = [[ligne], []]
            resultat = H._appels_des_listes("CLIENT-1")
        self.assertEqual(len(resultat), 1)
        self.assertEqual(resultat[0]["date"], "2026-12-01")
        self.assertEqual(resultat[0]["par"], "")
        self.assertTrue(resultat[0]["date_estimee"])
        self.assertEqual(resultat[0]["date_source"], "liste")
        self.assertIn("date et auteur de l’appel non enregistrés", resultat[0]["detail"])

    def test_dedoublonner_les_lignes_repliquees_sans_fusionner_deux_auteurs(self):
        appel = {"source": "LISTE-1", "titre": "Ne répond pas", "texte": "", "date": "2026-12-02 15:40:12",
                 "par": "salma", "genre": "appel"}
        autre = {**appel, "par": "amira"}
        with patch.object(H, "_appels_des_listes", return_value=[appel, dict(appel), autre]), \
                patch.object(H, "_commentaires", return_value=[]), \
                patch.object(H, "_appels_commandes", return_value=[]), \
                patch.object(H, "_noms_utilisateurs", return_value={}):
            resultat = H.appels_et_commentaires("CLIENT-1", [], [], limite=None)
        self.assertEqual(len(resultat), 2)
        self.assertEqual({a["par"] for a in resultat}, {"salma", "amira"})


class TestPaginationEtResume(unittest.TestCase):
    def test_pagination_totaux_bornes_et_agrandissement(self):
        sources = {"appels": list(range(620)), "interventions": list(range(3)), "achats": list(range(82))}
        pages, meta = H.paginer_historique(sources, "60")
        self.assertEqual(len(pages["appels"]), 60)
        self.assertEqual(meta["sources"]["achats"], {"total": 82, "affiches": 60, "has_more": True})
        self.assertEqual(meta["sources"]["interventions"], {"total": 3, "affiches": 3, "has_more": False})
        agrandies, suivantes = H.paginer_historique(sources, 120)
        self.assertEqual(agrandies["appels"][:60], pages["appels"])
        self.assertFalse(suivantes["sources"]["achats"]["has_more"])
        bornees, maximum = H.paginer_historique(sources, 100000)
        self.assertEqual((len(bornees["appels"]), maximum["limite"], maximum["maximum"]), (500, 500, 500))
        self.assertTrue(maximum["has_more"])
        self.assertEqual(H.paginer_historique(sources, -2)[1]["limite"], 1)

    def test_resume_ignore_listes_dates_incertaines_et_interventions_non_realisees(self):
        appels = [
            {"genre": "liste", "date": "2026-12-04 10:00:00"},
            {"genre": "appel", "date": "2026-12-04 09:00:00", "date_estimee": True},
            {"genre": "note", "date": "2026-12-04 08:00:00"},
            {"genre": "appel", "date": "2026-12-03 15:00:00", "par": "salma"},
            {"genre": "appel", "date": "2026-12-08 10:00:00"},
        ]
        passees = [
            {"name": "annulee", "status": "Cancelled", "date": "2026-12-03"},
            {"name": "ouverte", "status": "Non réalisée", "date": "2026-12-02"},
            {"name": "terminee", "status": "Completed", "date": "2026-06-03"},
            {"name": "future", "status": "Completed", "date": "2026-12-10"},
        ]
        a_venir = [{"name": "seconde", "status": "Open", "date": "2026-12-10"},
                   {"name": "prochaine", "status": "Open", "date": "2026-12-08"}]
        resume = H.resume_historique(appels, a_venir, passees, "2026-12-04 12:00:00")
        self.assertEqual(resume["dernier_contact"]["par"], "salma")
        self.assertEqual(resume["derniere_intervention"]["name"], "terminee")
        self.assertEqual(resume["prochain_rdv"]["name"], "prochaine")

    def test_endpoint_resume_et_suivi_independants_des_listes_paginees(self):
        taches = [H.frappe._dict(name="TASK-%s" % i, status="Cancelled", starts_on="2026-12-03") for i in range(65)]
        taches += [H.frappe._dict(name="TERMINEE", status="Completed", starts_on="2026-06-03"),
                   H.frappe._dict(name="ANCIENNE_A_VERIFIER", status="Open", starts_on="2026-05-01"),
                   H.frappe._dict(name="PROCHAINE", status="Open", starts_on="2026-12-08")]
        appels = [{"genre": "note", "date": "2026-12-04 08:00:00"} for i in range(65)]
        appels += [{"genre": "appel", "date": "2026-12-02 10:00:00", "par": "salma"}]
        appels += [{"genre": "liste", "date": "2026-05-01", "source": "ANCIENNE_LISTE_A_APPELER"}]
        retours = [{"name": "BL-%s" % i, "rendu": 10} for i in range(65)]
        with ExitStack() as stack:
            lecture = stack.enter_context(patch.object(H.fiche_retours, "lire", return_value={"retours": retours, "total": 650}))
            for nom, resultat in (("_guard", None), ("_taches", taches), ("achats", []),
                                  ("entete", {}), ("appels_et_commentaires", appels), ("echeancier", {}), ("_bons", []), ("_avis", []),
                                  ("lire_atelier", {"autorise": False, "dossiers": [], "evenements": [], "taches": {}})):
                stack.enter_context(patch.object(H, nom, return_value=resultat))
            stack.enter_context(patch.object(H.PC, "pour_clients", return_value={}))
            stack.enter_context(patch.object(H.frappe, "get_all", return_value=[]))
            stack.enter_context(patch.object(H, "now_datetime", return_value=datetime.datetime(2026, 12, 4, 12)))
            resultat = H.get_historique.__wrapped__("CLIENT-1", limite=60)
        lecture.assert_called_once_with("CLIENT-1")
        self.assertEqual(resultat["retours"], retours[:60])
        self.assertEqual(resultat["total_retours"], 650)
        self.assertEqual(resultat["pagination"]["sources"]["retours"], {"total": 65, "affiches": 60, "has_more": True})
        self.assertEqual(len(resultat["appels"]), 60)
        self.assertEqual(len(resultat["interventions"]), 60)
        self.assertEqual(resultat["pagination"]["sources"]["interventions"]["total"], 67)
        self.assertEqual(resultat["resume"]["dernier_contact"]["par"], "salma")
        self.assertEqual(resultat["resume"]["derniere_intervention"]["name"], "TERMINEE")
        self.assertEqual(resultat["resume"]["prochain_rdv"]["name"], "PROCHAINE")
        self.assertEqual([t["name"] for t in resultat["suivi"]["interventions"]], ["ANCIENNE_A_VERIFIER"])
        self.assertEqual([a["source"] for a in resultat["suivi"]["appels"]], ["ANCIENNE_LISTE_A_APPELER"])
        self.assertNotIn("ANCIENNE_A_VERIFIER", [t["name"] for t in resultat["interventions"]])
        self.assertFalse(any(a.get("source") == "ANCIENNE_LISTE_A_APPELER" for a in resultat["appels"]))

    def test_commandes_separent_date_commande_livraison_et_devise(self):
        ligne = H.frappe._dict(name="SO-1", transaction_date="2026-06-01", delivery_date="2026-06-03",
                               status="To Deliver and Bill", grand_total=95, currency="TND", item_code="FILTRE",
                               item_name="Filtre", qty=1, item_group="Cartouches")
        with patch.object(H.frappe, "db", Mock()) as db, patch.object(H.PC, "machine_de_la_ligne", return_value=None):
            db.sql.return_value = [ligne]
            commande = H.achats("CLIENT-1")[0]
        self.assertEqual(commande["date_commande"], "2026-06-01")
        self.assertEqual(commande["livraison_prevue"], "2026-06-03")
        self.assertEqual(commande["date"], "2026-06-03")  # contrat des consommateurs existants
        self.assertEqual(commande["devise"], "TND")


class TestIntegrationAtelier(unittest.TestCase):
    def _atelier(self, evenements, taches=None):
        return {"autorise": True, "dossiers": [{"name": "OSM-1", "statut": "Réparée"}],
                "evenements": evenements,
                "taches": taches if taches is not None else {"TASK-1": [{"dossier": "OSM-1"}]}}

    def _evenement(self, nom="reparation", **champs):
        return {"id": nom, "dossier": "OSM-1", "tache": "TASK-1", "date": "2026-12-04 10:00:00",
                "titre": "Réparation enregistrée", **champs}

    def _endpoint(self, taches, atelier, limite=60):
        with ExitStack() as stack:
            stack.enter_context(patch.object(H.fiche_retours, "lire", return_value={"retours": []}))
            for nom, resultat in (("_guard", None), ("_taches", taches), ("achats", []), ("entete", {}),
                                  ("appels_et_commentaires", []), ("echeancier", {}), ("_bons", []), ("_avis", []),
                                  ("lire_atelier", atelier)):
                stack.enter_context(patch.object(H, nom, return_value=resultat))
            stack.enter_context(patch.object(H.PC, "pour_clients", return_value={}))
            stack.enter_context(patch.object(H.frappe, "get_all", return_value=[]))
            stack.enter_context(patch.object(H, "now_datetime", return_value=datetime.datetime(2026, 12, 4, 12)))
            return H.get_historique.__wrapped__("CLIENT-1", limite=limite)

    def test_jalon_fusionne_sans_dupliquer_la_tache_ni_modifier_sa_date_prevue(self):
        evenement = self._evenement()
        atelier = self._atelier([evenement], {"TASK-1": [{"dossier": "OSM-1"}, {"dossier": "OSM-1"}]})
        passees = [{"name": "TASK-1", "status": "Completed", "date": "2026-10-01 09:00:00",
                    "rapport": "Pompe remplacée"}]
        originaux = copy.deepcopy((atelier, passees))
        integre, futurs, anciens = H.integrer_atelier(atelier, [], passees)
        self.assertEqual(integre["evenements"], [])
        self.assertEqual(futurs, [])
        self.assertEqual(len(anciens), 1)
        self.assertEqual(anciens[0]["atelier_dossiers"], ["OSM-1"])
        self.assertEqual(anciens[0]["atelier_evenement"], evenement)
        self.assertEqual(anciens[0]["date_historique"], evenement["date"])
        self.assertEqual(anciens[0]["date"], "2026-10-01 09:00:00")
        self.assertEqual(anciens[0]["rapport"], "Pompe remplacée")
        self.assertEqual((atelier, passees), originaux)

    def test_plusieurs_jalons_sur_la_meme_tache_restent_visibles_une_fois_chacun(self):
        evenements = [self._evenement("reparation"),
                      self._evenement("autre_cycle", date="2026-11-02 11:00:00"),
                      self._evenement("suivi", tache="", date="2026-12-04 11:00:00")]
        atelier, _, anciens = H.integrer_atelier(self._atelier(evenements), [], [
            {"name": "TASK-1", "status": "Completed", "date": "2026-10-01"}])
        visibles = [anciens[0]["atelier_evenement"]] + atelier["evenements"]
        self.assertCountEqual([e["id"] for e in visibles], [e["id"] for e in evenements])
        self.assertEqual(len(atelier["evenements"]), 2)

    def test_pas_de_fusion_sans_tache_terminee_date_et_dossier_correspondants(self):
        cas = [
            ("tache inconnue", {"tache": "TASK-AUTRE"}, "Completed"),
            ("dossier d’un autre client", {"dossier": "OSM-AUTRE-CLIENT"}, "Completed"),
            ("date absente", {"date": ""}, "Completed"),
            ("tache encore ouverte", {}, "Non réalisée"),
            ("tache annulee", {}, "Cancelled"),
        ]
        for libelle, champs, statut in cas:
            with self.subTest(cas=libelle):
                evenement = self._evenement(**champs)
                atelier, _, anciens = H.integrer_atelier(self._atelier([evenement]), [], [
                    {"name": "TASK-1", "status": statut, "date": "2026-10-01"}])
                self.assertEqual(atelier["evenements"], [evenement])
                self.assertNotIn("atelier_evenement", anciens[0])
                self.assertNotIn("date_historique", anciens[0])

    def test_rendez_vous_futur_relie_sans_fusion_ni_changement_de_date(self):
        evenement = self._evenement()
        a_venir = [{"name": "TASK-1", "status": "Open", "date": "2026-12-08 09:00:00"}]
        atelier, futurs, anciens = H.integrer_atelier(self._atelier([evenement]), a_venir, [])
        self.assertEqual(futurs[0]["atelier_dossiers"], ["OSM-1"])
        self.assertEqual(futurs[0]["date"], "2026-12-08 09:00:00")
        self.assertNotIn("atelier_evenement", futurs[0])
        self.assertEqual(atelier["evenements"], [evenement])
        self.assertEqual(anciens, [])
        self.assertNotIn("atelier_dossiers", a_venir[0])

    def test_tache_deja_enrichie_ne_perd_pas_son_premier_jalon(self):
        premier = self._evenement("premier")
        suivant = self._evenement("suivant", date="2026-12-04 11:00:00")
        atelier, _, anciens = H.integrer_atelier(self._atelier([suivant]), [], [
            {"name": "TASK-1", "status": "Completed", "date": "2026-10-01",
             "atelier_evenement": premier, "date_historique": premier["date"]}])
        self.assertEqual(anciens[0]["atelier_evenement"], premier)
        self.assertEqual(anciens[0]["date_historique"], premier["date"])
        self.assertEqual(atelier["evenements"], [suivant])

    def test_endpoint_cloture_recente_d_une_ancienne_tache_visible_des_la_premiere_page(self):
        taches = [H.frappe._dict(name="TASK-RECENTE", status="Completed", starts_on="2026-12-03"),
                  H.frappe._dict(name="TASK-1", status="Completed", starts_on="2026-10-01",
                                 rapport_visite="Pompe remplacée")]
        resultat = self._endpoint(taches, self._atelier([self._evenement()]), limite=1)
        self.assertEqual([t["name"] for t in resultat["interventions"]], ["TASK-1"])
        self.assertEqual(resultat["interventions"][0]["date"], "2026-10-01")
        self.assertEqual(resultat["interventions"][0]["date_historique"], "2026-12-04 10:00:00")
        self.assertEqual(resultat["atelier"]["evenements"], [])
        self.assertEqual(resultat["pagination"]["sources"]["interventions"],
                         {"total": 2, "affiches": 1, "has_more": True})
        self.assertEqual(resultat["pagination"]["sources"]["atelier"]["total"], 0)

    def test_endpoint_pagine_les_evenements_sans_perdre_dossiers_photos_et_liens(self):
        atelier = self._atelier([self._evenement("suivi-recent", tache=""),
                                 self._evenement("suivi-ancien", tache="", date="2026-11-01")])
        atelier["dossiers"][0].update({"photos": [{"url": "/private/files/arrivee.jpg", "libelle": "À l’arrivée"},
                                                 {"url": "/files/remise.jpg", "libelle": "À la remise"}],
                                         "commande_client": "SO-1", "statut": "Prête au magasin"})
        original = copy.deepcopy(atelier)
        resultat = self._endpoint([], atelier, limite=1)
        self.assertEqual(resultat["atelier"]["dossiers"], original["dossiers"])
        self.assertEqual(resultat["atelier"]["taches"], original["taches"])
        self.assertTrue(resultat["atelier"]["autorise"])
        self.assertEqual([e["id"] for e in resultat["atelier"]["evenements"]], ["suivi-recent"])
        self.assertEqual(resultat["pagination"]["sources"]["atelier"],
                         {"total": 2, "affiches": 1, "has_more": True})
        self.assertEqual(atelier, original)


class TestPhotosArticles(unittest.TestCase):
    def test_sources_dedoublonnees_et_pieces_regroupees_conservent_leurs_references(self):
        commandes = [{"articles": [{"code": "C-PP"}, {"code": "C-PP"}, {"code": "SANS-IMAGE"}]}]
        pieces = {"pieces": [{"cle": "pp+udf", "membres": ["pp", "udf"], "article_depart": "C-PP"}],
                  "detail": [{"cle": "pp", "article_depart": "C-PP"},
                             {"cle": "udf", "article_depart": "C-UDF"},
                             {"cle": "membrane", "article_depart": "MACHINE"}]}
        planning = {"echeanciers": [{"machines": [{"item_code": "MACHINE"}, {"item_code": "ANCIEN-CODE"}]}]}
        items = [H.frappe._dict(name="C-PP", item_name="Cartouche PP", image="/files/pp.jpg"),
                 H.frappe._dict(name="C-UDF", item_name="Cartouche UDF", image="/files/udf.jpg"),
                 H.frappe._dict(name="MACHINE", item_name="Osmoseur", image="/files/osmoseur.jpg"),
                 H.frappe._dict(name="SANS-IMAGE", item_name="Filtre sans photo", image=None)]
        with patch.object(H.frappe, "get_all", return_value=items) as lecture:
            resultat = H.articles_references(commandes, pieces, planning)
        lecture.assert_called_once_with("Item", filters={"name": ["in", ["ANCIEN-CODE", "C-PP", "C-UDF", "MACHINE", "SANS-IMAGE"]]},
                                        fields=["name", "item_name", "image"], limit_page_length=0)
        self.assertEqual(resultat["C-UDF"], {"code": "C-UDF", "nom": "Cartouche UDF", "image": "/files/udf.jpg"})
        self.assertEqual(resultat["SANS-IMAGE"]["image"], "")
        self.assertEqual(resultat["ANCIEN-CODE"], {"code": "ANCIEN-CODE", "nom": "ANCIEN-CODE", "image": ""})
        self.assertEqual(resultat["MACHINE"]["image"], "/files/osmoseur.jpg")
        self.assertNotIn("membrane", resultat)  # La source machine n'est pas assimilée à une cartouche.

    def test_aucun_code_aucune_requete(self):
        with patch.object(H.frappe, "get_all") as lecture:
            self.assertEqual(H.articles_references([{"articles": [{"code": ""}]}],
                                                 {"pieces": [{}], "detail": []},
                                                 {"echeanciers": [{"machines": [{}]}]}), {})
        lecture.assert_not_called()

    def test_endpoint_lit_seulement_les_articles_des_commandes_visibles_et_un_echeancier(self):
        commandes = [{"name": "SO-1", "articles": [{"code": "VISIBLE"}]}]
        commandes += [{"name": "SO-2", "articles": [{"code": "HORS-PAGE"}]}]
        planning = {"echeanciers": [{"machines": [{"item_code": "MACHINE"}]}]}
        items = [H.frappe._dict(name="VISIBLE", item_name="Article commandé", image="/files/article.jpg"),
                 H.frappe._dict(name="MACHINE", item_name="Machine suivie", image="")]
        with ExitStack() as stack:
            stack.enter_context(patch.object(H.fiche_retours, "lire", return_value={"retours": []}))
            for nom, valeur in (("_guard", None), ("_taches", []), ("achats", commandes),
                                ("entete", {}), ("appels_et_commentaires", []), ("_bons", []), ("_avis", []),
                                ("lire_atelier", {"autorise": False, "dossiers": [], "evenements": [], "taches": {}})):
                stack.enter_context(patch.object(H, nom, return_value=valeur))
            echeancier = stack.enter_context(patch.object(H, "echeancier", return_value=planning))
            stack.enter_context(patch.object(H.PC, "pour_clients", return_value={}))
            lecture = stack.enter_context(patch.object(H.frappe, "get_all", side_effect=[["SO-1", "SO-2"], items]))
            stack.enter_context(patch.object(H, "now_datetime", return_value=datetime.datetime(2026, 12, 4, 12)))
            resultat = H.get_historique.__wrapped__("CLIENT-1", limite=1)
        echeancier.assert_called_once_with("CLIENT-1")
        self.assertEqual(resultat["echeancier"], planning)
        self.assertEqual(set(resultat["articles"]), {"MACHINE", "VISIBLE"})
        self.assertEqual(resultat["articles"]["VISIBLE"],
                         {"code": "VISIBLE", "nom": "Article commandé", "image": "/files/article.jpg"})
        self.assertEqual(lecture.call_args_list[-1].args, ("Item",))
        self.assertEqual(lecture.call_args_list[-1].kwargs["filters"], {"name": ["in", ["MACHINE", "VISIBLE"]]})
        self.assertEqual(resultat["pagination"]["sources"]["achats"]["total"], 2)
        self.assertEqual(resultat["entretien_propose"], {})


class TestEntretienPropose(unittest.TestCase):
    def _item(self, code, groupe="Cartouches anti-sédiment", **champs):
        return H.frappe._dict({"name": code, "item_name": code, "item_group": groupe,
                              "disabled": 0, "has_variants": 0, "image": "/files/" + code + ".jpg", **champs})

    def _lien(self, code, **champs):
        return {"article": code, "type": "Consommable", "toutes_les_variantes": True, **champs}

    def _proposer(self, pieces, sources, candidats, liens, planning=None, familles=None):
        with patch.object(H.frappe, "get_all", side_effect=[sources, candidats]), \
                patch.object(H, "_liens_entretien", return_value=liens), \
                patch.object(H, "_articles_entretien_famille", return_value=familles or {}):
            return H.propositions_entretien(pieces, planning or {})

    def test_pack_exact_prioritaire_sans_acheter_aussi_les_composants(self):
        machine = self._item("AP-7-DF", "RO domestique avec pompe", disabled=1)
        pack = "PF-10'-PP-UDF-CTO"
        pieces = {"pieces": [{"cle": "pp+udf+cto", "membres": ["pp", "udf", "cto"],
                              "article_depart": machine.name, "origine": "pose"}]}
        liens = {machine.name: {"liens": [self._lien(pack, type="Accessoire"), self._lien(pack),
                                          self._lien("C-10'-PP-5m"), self._lien("F-T33-M")]}}
        propositions, photos = self._proposer(pieces, [machine],
                                              [self._item(pack), self._item("C-10'-PP-5m"), self._item("F-T33-M")], liens)
        retenus = propositions["pp+udf+cto"]["articles"]
        self.assertEqual([p["code"] for p in retenus], [pack])
        self.assertEqual(retenus[0]["compatibilite"], "validee")
        self.assertIn("AP-7-DF", retenus[0]["libelle"])
        self.assertEqual(set(photos), {pack})
        self.assertEqual(photos[pack]["image"], "/files/" + pack + ".jpg")

    def test_les_variantes_partielles_et_les_modeles_cibles_ne_sont_pas_proposes(self):
        machine = self._item("AP-MODELE", "RO domestique avec pompe", has_variants=1)
        pieces = {"pieces": [{"cle": "mineral", "article_depart": machine.name, "origine": "pose"}]}
        liens = {machine.name: {"liens": [self._lien("F-T33-M", toutes_les_variantes=False),
                                          self._lien("F-T33-M-MODELE"), self._lien("F-T33-M-ANCIEN")]}}
        propositions, photos = self._proposer(pieces, [machine],
            [self._item("F-T33-M"), self._item("F-T33-M-MODELE", has_variants=1), self._item("F-T33-M-ANCIEN", disabled=1)], liens)
        self.assertEqual(propositions["mineral"]["articles"], [])
        self.assertIn("préciser", propositions["mineral"]["message"])
        self.assertEqual(photos, {})

    def test_options_alternatives_explicites_et_aucune_piece_hors_besoin(self):
        machine = self._item("AP-MACHINE", "RO domestique avec pompe")
        pieces = {"pieces": [{"cle": "pp+udf+cto", "membres": ["pp", "udf", "cto"], "article_depart": machine.name},
                              {"cle": "pp", "article_depart": machine.name}]}
        codes = ["PF-10'-PP-UDF-CTO", "P-QF-10'-PP-UDF-CTO", "C-10'-PP-5m"]
        liens = {machine.name: {"liens": [self._lien(code) for code in codes]}}
        propositions, _ = self._proposer(pieces, [machine], [self._item(code) for code in codes], liens)
        self.assertEqual(len(propositions["pp+udf+cto"]["articles"]), 2)
        self.assertIn("ne pas les cumuler", propositions["pp+udf+cto"]["message"])
        self.assertEqual([p["code"] for p in propositions["pp"]["articles"]], ["C-10'-PP-5m"])

    def test_repli_ancien_achat_actif_explicitement_non_confirme(self):
        piece = self._item("F-T33-M")
        pieces = {"pieces": [{"cle": "mineral", "article_depart": piece.name, "origine": "achat"}]}
        propositions, photos = self._proposer(pieces, [piece], [], {})
        article = propositions["mineral"]["articles"][0]
        self.assertEqual(article["source"], "achat")
        self.assertEqual(article["compatibilite"], "a_confirmer")
        self.assertIn("Déjà acheté", article["libelle"])
        self.assertEqual(set(photos), {piece.name})

    def test_achat_incompatible_ne_devient_pas_un_repli(self):
        piece = self._item("F-T33-M")
        machine = self._item("AP-MACHINE", "RO domestique avec pompe")
        pieces = {"pieces": [{"cle": "mineral", "article_depart": piece.name, "origine": "achat"}]}
        planning = {"echeanciers": [{"machines": [{"item_code": machine.name}]}]}
        liens = {machine.name: {"liens": [self._lien(piece.name, type="Incompatible")]}}
        propositions, photos = self._proposer(pieces, [piece, machine], [], liens, planning)
        self.assertEqual(propositions["mineral"]["articles"], [])
        self.assertEqual(photos, {})

    def test_endpoint_enrichit_photos_et_conserve_references_sources(self):
        avec_photo = {"F-T33-M": {"code": "F-T33-M", "nom": "Minéral", "image": "/files/mineral.jpg"}}
        propositions = {"mineral": {"articles": [{"code": "F-T33-M", "source": "catalogue"}], "message": ""}}
        reference = {"MACHINE": {"code": "MACHINE", "nom": "Machine", "image": "/files/machine.jpg"}}
        with ExitStack() as stack:
            stack.enter_context(patch.object(H.fiche_retours, "lire", return_value={"retours": [], "indisponible": True}))
            for nom, resultat in (("_guard", None), ("_taches", []), ("achats", []), ("entete", {}),
                                  ("appels_et_commentaires", []), ("echeancier", {}), ("_bons", []), ("_avis", []),
                                  ("lire_atelier", {"autorise": False, "dossiers": [], "evenements": [], "taches": {}}),
                                  ("articles_references", reference), ("propositions_entretien", (propositions, avec_photo))):
                stack.enter_context(patch.object(H, nom, return_value=resultat))
            stack.enter_context(patch.object(H.PC, "pour_clients", return_value={}))
            stack.enter_context(patch.object(H.frappe, "get_all", return_value=[]))
            stack.enter_context(patch.object(H, "now_datetime", return_value=datetime.datetime(2026, 12, 4, 12)))
            resultat = H.get_historique.__wrapped__("CLIENT-1")
        self.assertTrue(resultat["retours_indisponibles"])
        self.assertEqual(resultat["retours"], [])
        self.assertEqual(resultat["entretien_propose"], propositions)
        self.assertEqual(set(resultat["articles"]), {"MACHINE", "F-T33-M"})
        self.assertEqual(resultat["articles"]["F-T33-M"]["image"], "/files/mineral.jpg")

    def test_ancien_osmoseur_sans_liens_affiche_les_vrais_t33_standard(self):
        machine = self._item("AP-5", "RO domestique avec pompe", disabled=1)
        codes = ["F-T33-C", "F-T33-C-QF", "F-T33-C-B", "F-T33-C-B-QF", "F-T33-R", "F-T33-M"]
        familles = {code: self._item(code, "Filtres T33") for code in codes}
        pieces = {"pieces": [{"cle": "t33", "article_depart": "AP-5", "origine": "pose"}]}
        propositions, photos = self._proposer(pieces, [machine], [], {}, familles=familles)
        articles = propositions["t33"]["articles"]
        self.assertEqual([a["code"] for a in articles], ["F-T33-C", "F-T33-C-QF"])
        self.assertTrue(all(a["source"] == "famille" and a["compatibilite"] == "a_verifier" for a in articles))
        self.assertTrue(all("Compatible avec" not in a["libelle"] for a in articles))
        self.assertIn("ne pas les cumuler", propositions["t33"]["message"])
        self.assertEqual(set(photos), {"F-T33-C", "F-T33-C-QF"})

    def test_composant_emballe_historique_prioritaire_sur_famille(self):
        pack = self._item("P-E-2an-5-HF")
        t33 = self._item("F-T33-C-QF", "Filtres T33")
        pieces = {"pieces": [{"cle": "t33", "article_depart": pack.name, "origine": "achat",
                              "articles_reference": [t33.name]}]}
        familles = {code: self._item(code, "Filtres T33") for code in ("F-T33-C", "F-T33-C-QF")}
        propositions, photos = self._proposer(pieces, [pack, t33], [], {}, familles=familles)
        articles = propositions["t33"]["articles"]
        self.assertEqual([a["code"] for a in articles], [t33.name])
        self.assertIn("Composant du pack acheté", articles[0]["libelle"])
        self.assertEqual(articles[0]["source"], "achat")
        self.assertEqual(set(photos), {t33.name})

    def test_ancien_big_ne_devient_pas_un_t33_standard(self):
        ancien = self._item("F-T33-C-B", "Filtres T33", disabled=1)
        familles = {code: self._item(code, "Filtres T33") for code in ("F-T33-C", "F-T33-C-B-QF")}
        pieces = {"pieces": [{"cle": "t33", "article_depart": ancien.name, "origine": "achat"}]}
        propositions, _ = self._proposer(pieces, [ancien], [], {}, familles=familles)
        self.assertEqual([a["code"] for a in propositions["t33"]["articles"]], ["F-T33-C-B-QF"])

    def test_famille_ne_reintroduit_pas_piece_incompatible_ni_inactive(self):
        machine = self._item("AP-5", "RO domestique avec pompe")
        pieces = {"pieces": [{"cle": "mineral", "article_depart": machine.name, "origine": "pose"}]}
        familles = {"F-T33-M": self._item("F-T33-M", "Filtres T33"),
                    "F-T33-M-QF": self._item("F-T33-M-QF", "Filtres T33", disabled=1)}
        liens = {machine.name: {"liens": [self._lien("F-T33-M", type="Incompatible")]}}
        propositions, photos = self._proposer(pieces, [machine], [], liens, familles=familles)
        self.assertEqual(propositions["mineral"]["articles"], [])
        self.assertEqual(photos, {})

    def test_prefiltre_standard_ne_propose_pas_le_format_big(self):
        machine = self._item("AP-5", "RO domestique avec pompe")
        pieces = {"pieces": [{"cle": "udf", "article_depart": machine.name, "origine": "pose"}]}
        familles = {code: self._item(code, "Cartouches à charbon") for code in ("C-10'-UDF", "C-10'B-UDF")}
        propositions, _ = self._proposer(pieces, [machine], [], {}, familles=familles)
        self.assertEqual([a["code"] for a in propositions["udf"]["articles"]], ["C-10'-UDF"])

    def test_lampe_sans_puissance_demande_la_mesure_pas_un_article_au_hasard(self):
        pieces = {"pieces": [{"cle": "lampe_uv", "article_depart": "", "origine": "pose"}]}
        propositions, photos = self._proposer(pieces, [], [], {})
        self.assertEqual(propositions["lampe_uv"]["articles"], [])
        self.assertIn("puissance", propositions["lampe_uv"]["message"])
        self.assertEqual(photos, {})

    def test_pack_famille_prioritaire_sur_achat_de_trois_cartouches_en_plus(self):
        machine = self._item("AP-5", "RO domestique avec pompe")
        besoin = ["pp", "udf", "cto"]
        pieces = {"pieces": [{"cle": "pp+udf+cto", "membres": besoin, "article_depart": machine.name}]}
        codes = ["PF-10'-PP-UDF-CTO", "P-QF-10'-PP-UDF-CTO", "C-10'-PP-5m", "C-10'-UDF", "C-10'-CTO"]
        familles = {code: self._item(code) for code in codes}
        propositions, _ = self._proposer(pieces, [machine], [], {}, familles=familles)
        self.assertEqual({a["code"] for a in propositions["pp+udf+cto"]["articles"]}, P.PACKS_PREFILTRES)

    def test_membrane_sans_mesure_ou_sous_seuil_aucun_produit_meme_lie_ou_achete(self):
        membrane = self._item("M-75-DF", "Membranes RO domestiques")
        machine = self._item("AP-5", "RO domestique avec pompe")
        planning = {"echeanciers": [{"machines": [{"item_code": machine.name}]}]}
        liens = {machine.name: {"liens": [self._lien(membrane.name)]}}
        for ppm in (None, 0, 199, 200):
            with self.subTest(ppm=ppm):
                pieces = {"pieces": [{"cle": "membrane", "article_depart": membrane.name, "origine": "achat",
                                      "remplacement_autorise": False, "mesure_ppm": {"valeur": ppm}}]}
                propositions, photos = self._proposer(pieces, [membrane, machine], [], liens, planning)
                self.assertEqual(propositions["membrane"]["articles"], [])
                self.assertEqual(photos, {})
                self.assertIn("200 ppm", propositions["membrane"]["message"])

    def test_membrane_exige_une_mesure_strictement_superieure_a_200_meme_si_drapeau_vrai(self):
        membrane = self._item("M-75-DF", "Membranes RO domestiques")
        for ppm in (None, 0, 199, 200, 201):
            with self.subTest(ppm=ppm):
                pieces = {"pieces": [{"cle": "membrane", "article_depart": membrane.name, "origine": "achat",
                                      "remplacement_autorise": True,
                                      "mesure_ppm": {"valeur": ppm, "unite": "ppm", "point": "eau_produite"}}]}
                propositions, _ = self._proposer(pieces, [membrane], [], {})
                self.assertEqual([a["code"] for a in propositions["membrane"]["articles"]],
                                 [membrane.name] if ppm == 201 else [])


class TestInterventionsPassees(unittest.TestCase):
    """18/11/2026 : « en interventions passées, le rendre plus beau, avec rapport, sujet, type, technicien, commande,
    statut, et des liens » ; et « pièces à proposer : pas trop user friendly » (tableau coupé sur le téléphone)."""

    def _js(self):
        import os
        chemin = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "public", "js", "historique_client.js")
        with open(chemin, encoding="utf-8") as f:
            return f.read()

    def _fonction_js(self, nom):
        return self._js().split("  function %s(" % nom, 1)[1].split("\n  function ", 1)[0]

    def test_le_serveur_rend_le_statut_et_le_montant_de_la_commande_liee(self):
        import inspect
        from customization_app import historique_client as H
        self.assertIn("so.status AS commande_statut, so.grand_total AS commande_total", inspect.getsource(H._taches))
        self.assertIn("LEFT JOIN `tabSales Order` so ON so.name = t.commande_client", inspect.getsource(H._taches))
        source = inspect.getsource(H.interventions)
        for cle in ('"commande_statut"', '"commande_total"', '"sujet"', '"rapport"', '"raison_annulation"', '"employe"', '"type"'):
            self.assertIn(cle, source)

    def test_les_interventions_a_venir_ont_la_meme_carte(self):
        """« Aussi, interventions à venir dans l'historique doit être mobile friendly » (18/11/2026)."""
        a_venir = self._fonction_js("a_venir")
        self.assertIn("carte_intervention(t, pastille, false)", a_venir)
        self.assertNotIn("<table>", a_venir)

    def test_une_carte_par_intervention_avec_ses_liens(self):
        js = self._js()
        bloc = self._fonction_js("carte_intervention")
        self.assertIn('lien("Tache de travail", t.name)', bloc)
        self.assertIn('lien("Sales Order", t.commande)', bloc)
        for attendu in ('bloc("Sujet", t.sujet)', 'bloc("Rapport", t.rapport)', "t.raison_annulation", "t.employe", "pill(t.status)",
                        "STATUTS_CMD[st]", "t.commande_total"):
            self.assertIn(attendu.replace("pill(t.status)", "${pastille}"), bloc)
        self.assertNotIn("<table>", bloc)                         # plus de tableau à sept colonnes, coupé à droite
        self.assertIn('"To Bill": "À facturer"', js)              # le statut de la commande se lit en français

    def test_les_bons_de_reduction_restent_dans_l_historique(self):
        # Un bon utilisé, expiré ou annulé reste accessible, quel que soit l'onglet qui le présente.
        bloc = self._fonction_js("bons")
        for attendu in ('b.statut === "Émis"', 'b.statut === "Utilisé"', 'lien("Sales Order", b.commande)', "b.retire", "b.offert_par"):
            self.assertIn(attendu, bloc)
        self.assertIn('if (!l.length) return "";', bloc)          # pas de section vide chez un client sans bon

    def test_les_avis_apres_entretien_sont_dans_l_historique(self):
        # 06/12/2026 : « est-ce que l'avis du client reste aussi sur l'historique ? » — réponse, mot du client, suite donnée.
        bloc = self._fonction_js("avis")
        for attendu in ('a.reponse === "Content"', 'a.reponse === "Pas content"', "a.commentaire", "a.suite", "a.traite_par",
                        "a.technicien", "a.entretien_le", "sans réponse", "à rappeler"):
            self.assertIn(attendu, bloc)
        self.assertIn('if (!l.length) return "";', bloc)          # pas de section vide chez un client sans avis
        self.assertIn("${avis(h) ?", self._js())                  # la section est posée dans le panneau
        import inspect
        from customization_app import historique_client as H
        source = inspect.getsource(H.get_historique)
        self.assertIn("avis = _avis(client)", source)
        self.assertIn('"avis": avis,', source)

    def test_les_avis_ne_cassent_jamais_l_historique(self):
        from customization_app import avis_entretien as AV
        from customization_app import historique_client as H
        with patch.object(AV, "historique", side_effect=RuntimeError("panne")):
            self.assertEqual(H._avis("CLIENT"), [])
        ligne = H.frappe._dict(name="AVIS-1", entretien_le="2027-01-04", envoye_le="2027-01-05 08:00:00", nom_technicien="Badis",
                               reponse="Pas content", repondu_le="2027-01-05 09:30:00", commentaire="Fuite", google_clique_le=None,
                               traite=1, traite_par="x@y", traite_le="2027-01-05 11:00:00", suite="Rappelé", bon_de_livraison="BL-1")
        with patch.object(AV.frappe, "get_all", side_effect=[[ligne], [H.frappe._dict(name="x@y", full_name="Salma")]]):
            r = AV.historique("CLIENT")
        self.assertEqual(r, [{"avis": "AVIS-1", "entretien_le": "2027-01-04", "envoye_le": "2027-01-05", "technicien": "Badis",
                              "reponse": "Pas content", "repondu_le": "2027-01-05", "commentaire": "Fuite", "google": False,
                              "traite": True, "traite_par": "Salma", "traite_le": "2027-01-05", "suite": "Rappelé", "bl": "BL-1"}])

    def test_le_bouton_sur_la_commande_et_la_fiche_client(self):
        # 06/12/2026 : le bouton dès que le client de la commande est choisi (commande neuve comprise), et sur la fiche client.
        js = self._js()
        self.assertIn('frappe.ui.form.on("Sales Order", { refresh: bouton_commande, customer: bouton_commande });', js)
        self.assertIn('frappe.ui.form.on("Customer", { refresh: (frm) => bouton_fiche(frm, frm.is_new() ? null : frm.doc.name) });', js)
        bloc = self._fonction_js("bouton_fiche").split("\n  }", 1)[0]
        self.assertIn("frm.remove_custom_button(LIBELLE_BOUTON);", bloc)      # changer de client ne laisse pas deux boutons
        self.assertIn("partenaire_seul()", bloc)                              # le partenaire ne lit pas l'historique de nos clients
        self.assertNotIn("is_new", bloc)                                      # la commande neuve l'a aussi

    def test_l_avis_est_aussi_dans_le_fil_des_echanges(self):
        # sans chercher : à la date de la réponse (sinon du SMS d'avis), sous « Tout » et « Notes & relances »
        bloc = self._fonction_js("evenements")
        for attendu in ("(h.avis || []).forEach", "cle: `avis-${a.avis || i}`", 'categorie: "notes"',
                        "a.repondu_le || a.envoye_le", "Le client n’a pas encore répondu."):
            self.assertIn(attendu, bloc)

    def test_les_pieces_a_proposer_en_cartes(self):
        bloc = self._fonction_js("pieces")
        self.assertNotIn("<table>", bloc)
        self.assertNotIn("Dernier changement", bloc)
        self.assertNotIn("À changer le", bloc)
        for attendu in ("x.intervalle_mois", "x.message", "libelle_piece(x)", "hc-pcs"):
            self.assertIn(attendu, bloc)

    def test_l_echeancier_defile_au_lieu_d_etre_coupe(self):
        self.assertIn('<div class="hc-x"><table>${tete_t}', self._js())
        self.assertIn(".hc-wrap .hc-x{overflow-x:auto}", self._js())


class TestAcces(unittest.TestCase):
    def _avec(self, roles, lecture=True):
        from unittest.mock import patch
        with patch.object(H.frappe, "get_roles", return_value=roles), \
                patch.object(H.frappe, "has_permission", return_value=lecture):
            return H._autorise()

    def test_technicien_et_operatrice(self):
        self.assertTrue(self._avec(["Employee", "Sales User", "Stock User"]))

    def test_partenaire_seul_exclu(self):
        """Le partenaire exécute chez nos clients, mais leur historique (achats, échéancier, appels) reste à nous."""
        self.assertFalse(self._avec(["Employee", "Partenaire", "Raven User"]))

    def test_sans_lecture_client(self):
        self.assertFalse(self._avec(["Employee"], lecture=False))


class TestTraceDecalage(unittest.TestCase):
    def test_texte(self):
        t = U.texte_decalage("OSMO", datetime.date(2025, 3, 1), datetime.date(2026, 2, 20), "SO-7", 356,
                             [(datetime.date(2025, 9, 1), datetime.date(2026, 8, 23),
                               {"custom_sms_1": datetime.date(2025, 9, 3), "custom_sms1_status": "Success",
                                "custom_sms_2": datetime.date(2025, 9, 10), "custom_sms2_status": "Failed",
                                "custom_appelle": datetime.date(2025, 10, 1)})])
        self.assertIn("Visite OSMO du 01/03/2025 réalisée par SO-7", t)
        self.assertIn("01/09/2025 → 23/08/2026", t)
        self.assertIn("SMS1 03/09/2025 ✓", t)
        self.assertIn("SMS2 10/09/2025 ✗ Failed", t)
        self.assertIn("appelé 01/10/2025", t)

    def test_sans_visite_suivante(self):
        self.assertTrue(U.texte_decalage("OSMO", "2025-03-01", "2025-03-05", "SO-1", 4, []).endswith("(livraison du 05/03/2025)."))


if __name__ == "__main__":
    unittest.main()
