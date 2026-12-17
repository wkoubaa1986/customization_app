"""Reprise des appels jusqu’au 26/11 inclus. Données fictives, sans site."""
from datetime import date, datetime
import json
import unittest
from unittest.mock import Mock, call, patch

import frappe

from customization_app import liste_appels as LA
from customization_app.patches import rattraper_reponses_entretien as P

JOUR = date(2026, 10, 7)


def ligne(**champs):
    valeurs = dict(name="L", parent="LIST-1", date="2026-10-06", jour=JOUR, docstatus=1,
                   client="C", statut=LA.A_REQUALIFIER, interesse="Oui", resume_appel=LA.FAIT_LUI_MEME,
                   échéancier_dentretien="E1", detail_articles='{"A":"2026-02-01"}')
    return frappe._dict(dict(valeurs, **champs))


class TestHistorique(unittest.TestCase):
    def test_tentative_puis_premiere_coche_puis_date_de_liste(self):
        diff = json.dumps({"row_changed": [["clients", i, nom, [["a_été_appelé", 0, 1]]]
                                           for i, nom in enumerate(["L", "T"])]})
        lignes = P.dater_et_trier([ligne(name="T", custom_tentative_le=datetime(2026, 11, 26, 10)),
                                   ligne(), ligne(name="S")],
                                  [("2026-10-15", diff), ("2026-10-07", diff)])
        self.assertEqual([(a.name, a.jour) for a in lignes],
                         [("S", date(2026, 10, 6)), ("L", JOUR), ("T", date(2026, 11, 26))])

    def test_anciens_numeros_regroupes_sur_la_ligne(self):
        a = ligne(info="Appareils\nAutres échéanciers : E2, E3")
        self.assertEqual(P.appareils(a), {("E1", "A"), ("E2", "A"), ("E3", "A")})
        self.assertEqual(P.appareils(ligne()), {("E1", "A")})

    def test_ventilation_explicite_dedoublonnee_prime_sur_les_anciennes_mentions(self):
        a = ligne(info="Autres échéanciers : E3", detail_articles='{"A":"2026-02-01","B":"2026-06-02"}',
                  custom_appareils_relance='[["E1","B"],["E2","A"],["E2","A"],["E2","absent"]]')
        self.assertEqual(P.appareils(a), {("E1", "B"), ("E2", "A")})

    def test_json_incomplet_ne_devine_pas_un_appareil(self):
        self.assertFalse(P.appareils(ligne(detail_articles="incomplet")))
        self.assertFalse(P.appareils(ligne(custom_appareils_relance="[[")))
        self.assertFalse(P.appareils(ligne(échéancier_dentretien=None)))


class TestReprise(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.sql_list.return_value = []
        self.enterContext(patch.object(P.RC, "journal"))
        self.enterContext(patch.object(P.RC, "config", return_value={}))
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(LA, "_deja_traite", return_value=False))
        self.inscrire = self.enterContext(patch.object(LA, "inscrire_entretien_client", return_value=["solde"]))
        self.statut = self.enterContext(patch.object(LA, "_appliquer_statut"))
        self.magasin = self.enterContext(patch.object(LA, "_reporter_magasin"))
        self.db.sql.return_value = [frappe._dict(parent="E1", item_code="A", scheduled_date="2026-01-01")]

    def appliquer(self, *lignes):
        with patch.object(P, "_appels", return_value=lignes):
            return P.execute()

    def test_le_26_novembre_seule_la_reponse_sans_temoin_est_reprise(self):
        jour = date(2026, 11, 26)
        with patch.object(LA, "_deja_traite", side_effect=lambda client, trace, liste: client == "D"):
            bilan = self.appliquer(ligne(client="C", statut="", jour=jour),
                                   ligne(name="2", client="D", statut="", jour=jour),
                                   ligne(name="3", client="E", statut="", jour=date(2026, 11, 27)))
        self.assertEqual(bilan["B"], dict(lignes=1, clients=1, visites=1))
        self.assertEqual(bilan["ecarts"], {"réponse déjà traitée": 1})
        self.inscrire.assert_called_once_with("C", [("E1", "A")], "LIST-1", jour, rattrapage=P.TRACES["B"])

    def test_derniere_reponse_en_A_toutes_en_B_avec_compte_distinct(self):
        bilan = self.appliquer(ligne(name="ancien", parent="LIST-0"), ligne(type_liste="Relance"),
                               ligne(client="D", statut="", parent="LIST-2", name="2"),
                               ligne(client="D", statut=None, parent="LIST-3", name="3", jour=date(2026, 11, 26)))
        self.assertEqual(bilan["A"], dict(lignes=1, clients=1, visites=1))
        self.assertEqual(bilan["B"], dict(lignes=2, clients=1, visites=2))
        for groupe in ("A", "B"):
            self.assertEqual(bilan["dont_non"][groupe], dict(lignes=0, clients=0, visites=0))
        self.assertEqual(bilan["reactives"], 1)
        self.statut.assert_called_once_with("C", LA.FAIT_LUI_MEME, True, "LIST-1", JOUR)

    def test_non_compte_seulement_les_soldes_et_distingue_clients_lignes_et_visites(self):
        self.inscrire.side_effect = [["A"], ["A", "B"], ["C"], ["A"], []]
        bilan = self.appliquer(ligne(client="Oui"), ligne(interesse="Non"),
                               ligne(client="D", statut="", interesse="Non", parent="LIST-2"),
                               ligne(client="D", statut="", interesse="Non", parent="LIST-3"),
                               ligne(client="E", interesse="Non"))
        self.assertEqual(bilan["A"], dict(lignes=2, clients=2, visites=3))
        self.assertEqual(bilan["dont_non"]["A"], dict(lignes=1, clients=1, visites=2))
        self.assertEqual(bilan["B"], dict(lignes=2, clients=1, visites=2))
        self.assertEqual(bilan["dont_non"]["B"], bilan["B"])
        self.assertEqual(bilan["reactives"], 2)
        self.assertEqual([c.args[0] for c in self.statut.call_args_list], ["Oui", "C"])
        traces = [c.kwargs["rattrapage"] for c in self.inscrire.call_args_list]
        self.assertNotIn("« Non »", traces[0])
        self.assertTrue(all("« Non »" in t for t in traces[1:]))

    def test_pas_de_bascule_de_A_vers_B_au_second_passage(self):
        self.db.sql_list.return_value = ["C"]
        with patch.object(LA, "_deja_traite", side_effect=lambda c, t, l: l == "LIST-1"):
            bilan = self.appliquer(ligne(name="ancien", parent="LIST-0", statut=""), ligne(statut=""))
        self.inscrire.assert_not_called()
        self.assertEqual(bilan["ecarts"], {"appel plus récent": 1, "réponse déjà traitée": 1})

    def test_rdv_ou_appel_plus_recent_meme_en_brouillon_empeche_A(self):
        for suite in (ligne(name="2", resume_appel=LA.RENDEZ_VOUS), ligne(name="3", parent="LIST-3", docstatus=0),
                      ligne(name="4", jour=P.DEBUT_TRAITEMENT)):
            self.appliquer(ligne(), suite)
        self.inscrire.assert_not_called()
        self.statut.assert_not_called()

    def test_ni_perdu_ni_desactive_ni_magasin_non(self):
        for champs in (dict(statut="Perdu"), dict(statut="Perdu", interesse="Non"), dict(disabled=1)):
            for reponse in (LA.MAGASIN, LA.FAIT_LUI_MEME):
                self.appliquer(ligne(resume_appel=reponse, **champs))
        bilan = self.appliquer(ligne(resume_appel=LA.MAGASIN, interesse=" Non "))
        self.assertEqual(bilan["ecarts"], {"refus entretien": 1})
        self.assertEqual(bilan["magasins"], 0)
        self.inscrire.assert_not_called()
        self.statut.assert_not_called()
        self.magasin.assert_not_called()

    def test_deux_lignes_du_client_sur_une_liste_ancienne(self):
        self.db.sql.return_value.append(frappe._dict(parent="E2", item_code="A", scheduled_date="2026-02-01"))
        for statut, groupe in ((LA.A_REQUALIFIER, "A"), ("", "B")):
            self.inscrire.reset_mock()
            with patch.object(LA, "_deja_traite", side_effect=[False, True]) as temoin:
                bilan = self.appliquer(ligne(statut=statut), ligne(name="2", statut=statut, échéancier_dentretien="E2"))
            temoin.assert_called_once()
            self.assertEqual(bilan[groupe], dict(lignes=2, clients=1, visites=2))
            self.assertEqual([c.args[1] for c in self.inscrire.call_args_list], [[("E1", "A")], [("E2", "A")]])

    def test_achat_depuis_ne_decale_pas_ce_calendrier_ni_un_autre_appareil(self):
        self.db.sql.return_value.extend([
            frappe._dict(parent="E1", item_code="A", actual_date="2026-10-08", custom_sales_order="SO"),
            frappe._dict(parent="E2", item_code="A", scheduled_date=JOUR),
            frappe._dict(parent="E3", item_code="A", scheduled_date="2026-10-08"),
            frappe._dict(parent="E4", item_code="A", scheduled_date=JOUR, completion_status="Fully Completed"),
        ])
        self.appliquer(ligne(custom_appareils_relance='[["E1","A"],["E2","A"],["E3","A"],["E4","A"]]'))
        self.assertEqual(self.inscrire.call_args.args[1], [("E2", "A")])

    def test_aucun_solde_aucune_reactivation(self):
        self.db.sql.return_value = []
        bilan = self.appliquer(ligne())
        self.assertEqual(bilan["reactives"], 0)
        self.inscrire.assert_not_called()
        self.statut.assert_not_called()

    def test_magasin_uniquement_en_A_sans_report_existant(self):
        for champs in (dict(statut=""), dict(report="2027-01-31"), {}):
            bilan = self.appliquer(ligne(resume_appel=LA.MAGASIN, **champs))
        self.assertEqual(self.magasin.call_args_list, [call("C", "LIST-1", JOUR, 15)])
        self.assertEqual(bilan["magasins"], 1)
        self.statut.assert_not_called()
