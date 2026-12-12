"""Résumé du soir de l'optimisation (tournee_du_soir.py) — demande de Wassim du 12/12/2026.

Les fonctions pures : qui est coché comme à l'écran, ce que dit le sujet, ce que le corps signale (retard, changement
de technicien, passage matin ↔ après-midi), et la promesse centrale : le fichier n'applique rien.
Lancer en unittest simple — jamais `bench run-tests`.
"""
import datetime as dt
import inspect
import os
import unittest

import customization_app
from customization_app import tournee_du_soir as S

BASE = os.path.dirname(inspect.getfile(customization_app))
JOUR = dt.date(2026, 12, 14)


def arret(debut, client="Client", **k):
    a = {"tache": "Tache-1", "client": client, "type": "Entretien", "debut": debut, "fin": debut, "decale": False,
         "deplace": False, "non_place": False, "heure_fixe": False, "retard": 0, "hors_fenetre": False}
    a.update(k)
    return a


def proposition(arrets, **k):
    p = {"employes": [{"employe": "E1", "nom": "Badis Nasri", "visites": 5, "visites_apres": 5, "plafond_interventions": 5,
                       "avant": {"minutes": 52, "arrets": []}, "apres": {"minutes": 51, "arrets": arrets}}],
         "total": {"avant_min": 116, "apres_min": 107, "avant_km": 59.7, "apres_km": 58.0},
         "applicable": True, "avertissements": [], "calcule_le": "2026-12-13 19:15:02"}
    p.update(k)
    return p


class TestEmployesCoches(unittest.TestCase):
    def test_les_cases_par_defaut_de_l_ecran(self):
        liste = [{"employe": "BADIS"}, {"employe": "ABSENT", "absent": True}, {"employe": "HEDI", "hors_rdv": True},
                 {"employe": "EXCLU", "exclu": True}, {"employe": "AMINE", "sans_tache": True},
                 {"employe": "SADOK", "sans_tache": True, "remplacement": {"matin": "Badis"}}]
        self.assertEqual(S.employes_coches(liste), [{"employe": "BADIS", "depart": "magasin"},
                                                    {"employe": "SADOK", "depart": "magasin"}])

    def test_personne(self):
        self.assertEqual(S.employes_coches([]), [])
        self.assertEqual(S.employes_coches(None), [])


class TestDemiJournee(unittest.TestCase):
    def test_matin_vers_apres_midi_et_retour(self):
        self.assertEqual(S.change_de_demi_journee(arret("14:10", decale=True, ancien_debut="12:30")), "matin → après-midi")
        self.assertEqual(S.change_de_demi_journee(arret("12:45", decale=True, ancien_debut="14:00")), "après-midi → matin")

    def test_meme_demi_journee_ou_heure_inchangee(self):
        self.assertEqual(S.change_de_demi_journee(arret("10:50", decale=True, ancien_debut="11:55")), "")
        self.assertEqual(S.change_de_demi_journee(arret("14:10", ancien_debut="12:30")), "")
        self.assertEqual(S.change_de_demi_journee(arret("14:10", decale=True, ancien_debut=None)), "")

    def test_la_limite_vient_du_portail(self):
        a = arret("13:40", decale=True, ancien_debut="13:10")
        self.assertEqual(S.change_de_demi_journee(a, 14 * 60), "")
        self.assertEqual(S.change_de_demi_journee(a, 13 * 60 + 30), "matin → après-midi")


class TestSujet(unittest.TestCase):
    def test_gain_et_heures(self):
        p = proposition([arret("10:50", decale=True, ancien_debut="11:55"), arret("14:00", decale=True, ancien_debut="14:30")])
        self.assertEqual(S.sujet(p, JOUR), "Tournées du lundi 14/12 : 9 min de route en moins, 2 heure(s) à changer")

    def test_route_plus_longue_et_technicien(self):
        p = proposition([arret("10:55", decale=True, deplace=True, de_nom="Badis Nasri", ancien_debut="09:00")],
                        total={"avant_min": 683, "apres_min": 746, "avant_km": 532.3, "apres_km": 572.6})
        self.assertEqual(S.sujet(p, JOUR), "Tournées du lundi 14/12 : 1 h 03 de route en plus, 1 changement(s) de technicien")

    def test_rien_a_changer_et_non_applicable(self):
        self.assertEqual(S.sujet(proposition([arret("10:00")]), JOUR), "Tournées du lundi 14/12 : rien à changer")
        p = proposition([arret("10:00", decale=True, ancien_debut="11:00")], applicable=False, non_applicable=["x"])
        self.assertEqual(S.sujet(p, JOUR), "Tournées du lundi 14/12 : proposition non applicable")


class TestCorps(unittest.TestCase):
    def test_dit_d_abord_que_rien_n_est_applique(self):
        html = S.corps(proposition([arret("10:50", decale=True, ancien_debut="11:55")]), JOUR, lien="https://x/app")
        self.assertLess(html.index("Rien n’a été appliqué"), html.index("Badis Nasri"))
        self.assertIn("Route : 1 h 56 → 1 h 47", html)
        self.assertIn("était à 11:55", html)
        self.assertIn('href="https://x/app"', html)

    def test_signale_retard_technicien_et_demi_journee(self):
        p = proposition([arret("09:30", "Laura", non_place=True, retard=26),
                         arret("14:10", "Rim", decale=True, ancien_debut="12:30"),
                         arret("15:00", "Elyes", decale=True, deplace=True, de_nom="Sadok Bouziri", ancien_debut="15:30")])
        html = S.corps(p, JOUR)
        self.assertIn("arrivée 26 min après", html)
        self.assertIn("1 arrivée(s) en retard", html)
        self.assertIn("change de demi-journée : matin → après-midi", html)
        self.assertIn("1 visite(s) changeraient de demi-journée", html)
        self.assertIn("venait de Sadok Bouziri", html)

    def test_rien_a_changer(self):
        html = S.corps(proposition([arret("10:00")], rien="Rien à changer : la journée est déjà dans le meilleur ordre."), JOUR)
        self.assertIn("<b>Rien à changer.</b>", html)
        self.assertNotIn("changeraient de demi-journée", html)

    def test_non_applicable_et_avertissements_limites(self):
        p = proposition([arret("10:00", decale=True, ancien_debut="11:00")], applicable=False, non_applicable=["A et B se chevaucheraient"],
                        avertissements=["avis %d" % i for i in range(15)])
        html = S.corps(p, JOUR)
        self.assertIn("ne peut pas être appliquée", html)
        self.assertIn("A et B se chevaucheraient", html)
        self.assertIn("avis 11", html)
        self.assertNotIn("avis 12", html)
        self.assertIn("et 3 autre(s)", html)

    def test_le_nom_du_client_est_echappe(self):
        html = S.corps(proposition([arret("10:00", "<script>x</script>")]), JOUR)
        self.assertNotIn("<script>", html)


class TestRienNEstApplique(unittest.TestCase):
    """La promesse faite à Wassim : ce fichier calcule et écrit un e-mail, il ne touche à aucune tâche."""

    def test_le_fichier_n_appelle_ni_appliquer_ni_enregistrement(self):
        source = open(os.path.join(BASE, "tournee_du_soir.py"), encoding="utf-8").read()
        code = "\n".join(l for l in source.splitlines() if not l.strip().startswith("#"))
        code = code.split('"""', 2)[2]
        for interdit in ("appliquer(", ".save(", "set_value(", ".insert(", "db.sql(", "send_sms", "db.commit("):
            self.assertNotIn(interdit, code, interdit)

    def test_le_cron_est_a_19h15_avant_le_sms_de_20h(self):
        hooks = open(os.path.join(BASE, "hooks.py"), encoding="utf-8").read()
        self.assertIn('"15 19 * * *": ["customization_app.tournee_du_soir.cron"]', hooks)
        self.assertIn('"0 20 * * *"', hooks)


if __name__ == "__main__":
    unittest.main()
