"""Formations et constructions « pour apprendre » (formations.py) — demande de Wassim du 12/12/2026.

Les fonctions pures (tour du formateur, rythme, horaires, tuile) et la règle de clôture : le formateur clôt en notant
le produit ou les points abordés ; un technicien formé ne clôt pas, il note ce qu'il a appris.
La règle de l'app RDV (« le technicien libre prend le rang ») est dans test_portail_rdv_planning.
Lancer en unittest simple, dans le site — jamais `bench run-tests`.
"""
import datetime as dt
import inspect
import json
import os
import unittest
from unittest import mock

import frappe

import customization_app
from customization_app import cloture_tache as C
from customization_app import formations as F

BASE = os.path.dirname(inspect.getfile(customization_app))
FENETRES = {"matin": ("10:00:00", "13:00:00"), "apres_midi": ("14:00:00", "18:00:00")}
JOUR = dt.date(2026, 12, 15)


class TestTousLesEmployes(unittest.TestCase):
    """Wassim, 12/12/2026 : « je ne vois pas tous les employés, Salma par exemple »."""

    def test_l_equipe_technique_d_abord_puis_les_autres_par_nom(self):
        actifs = {"SALMA": "Salma Ben Saïd", "BADIS": "Badis Nasri", "NEJIB": "nejib Koubaa", "JAMEL": "Jamel Aloui"}
        self.assertEqual(F.completer_equipe(["JAMEL", "BADIS", None, "JAMEL"], actifs), ["JAMEL", "BADIS", "NEJIB", "SALMA"])

    def test_un_technicien_inactif_deja_dans_l_equipe_reste_et_rien_n_est_double(self):
        self.assertEqual(F.completer_equipe(["ANCIEN", "BADIS"], {"BADIS": "Badis", "SALMA": None}), ["ANCIEN", "BADIS", "SALMA"])
        self.assertEqual(F.completer_equipe([], {}), [])

    def test_le_partenaire_n_est_jamais_propose(self):
        """Wassim, 12/12/2026 : « Economic Aqua Solution, on la retire »."""
        actifs = {"SALMA": "Salma", "ECO": "Economic Aqua Solution", "BADIS": "Badis"}
        self.assertEqual(F.completer_equipe(["BADIS", "ECO"], actifs, {"ECO"}), ["BADIS", "SALMA"])
        self.assertIn("PC.employes_partenaires()", inspect.getsource(F.contexte))

    def test_la_fenetre_propose_tout_le_monde_formateurs_du_reglage_en_tete(self):
        js = open(os.path.join(BASE, "customize_erpnext", "page", "suivi_activite", "suivi_activite.js"), encoding="utf-8").read()
        self.assertIn("formateurs.concat(employes.filter(", js)
        self.assertIn("Employés formés", js)
        self.assertNotIn("au moins un technicien", js + inspect.getsource(F))


class TestTourDuFormateur(unittest.TestCase):
    def test_le_suivant_du_dernier(self):
        self.assertEqual(F.prochain_formateur(["JAMEL", "SADOK"], "JAMEL"), "SADOK")
        self.assertEqual(F.prochain_formateur(["JAMEL", "SADOK"], "SADOK"), "JAMEL")

    def test_le_premier_si_personne_n_a_encore_forme(self):
        self.assertEqual(F.prochain_formateur(["JAMEL", "SADOK"], None), "JAMEL")
        self.assertEqual(F.prochain_formateur(["JAMEL", "SADOK"], "UN_ANCIEN"), "JAMEL")

    def test_un_seul_formateur_ou_aucun(self):
        self.assertEqual(F.prochain_formateur(["JAMEL", None], "JAMEL"), "JAMEL")
        self.assertIsNone(F.prochain_formateur([None, ""], "JAMEL"))


class TestQuinzaine(unittest.TestCase):
    def test_aucune_formation_encore(self):
        e = F.quinzaine(None, None, 15, JOUR)
        self.assertTrue(e["a_planifier"])
        self.assertEqual(e["conseillee"], JOUR)

    def test_une_formation_deja_prevue_eteint_le_rappel(self):
        e = F.quinzaine("2026-11-01", "2026-12-20", 15, JOUR)
        self.assertFalse(e["a_planifier"])
        self.assertEqual(e["conseillee"], dt.date(2026, 12, 20))
        self.assertIn("20/12/2026", e["texte"])

    def test_le_rythme_est_depasse(self):
        e = F.quinzaine("2026-11-28", None, 15, JOUR)              # 17 jours
        self.assertTrue(e["a_planifier"])
        self.assertEqual(e["jours"], 17)
        self.assertEqual(e["conseillee"], JOUR)                    # jamais une date passée

    def test_le_jour_meme_du_rythme(self):
        self.assertTrue(F.quinzaine("2026-11-30", None, 15, JOUR)["a_planifier"])

    def test_pas_encore_le_moment(self):
        e = F.quinzaine("2026-12-10", None, 15, JOUR)              # 5 jours
        self.assertFalse(e["a_planifier"])
        self.assertEqual(e["conseillee"], dt.date(2026, 12, 25))
        self.assertIn("25/12/2026", e["texte"])

    def test_jamais_un_dimanche(self):
        """Le jour conseillé tombe un jour d'atelier : un dimanche passe au lundi."""
        self.assertEqual(F.jour_ouvre("2026-12-13"), dt.date(2026, 12, 14))
        self.assertEqual(F.jour_ouvre("2026-12-14"), dt.date(2026, 12, 14))
        self.assertEqual(F.quinzaine(None, None, 15, "2026-12-13")["conseillee"], dt.date(2026, 12, 14))
        self.assertEqual(F.quinzaine("2026-12-05", None, 15, "2026-12-08")["conseillee"], dt.date(2026, 12, 21))   # le 20 = dimanche

    def test_rythme_vide_quinze_jours(self):
        self.assertEqual(F.quinzaine("2026-12-10", None, 0, JOUR)["conseillee"], dt.date(2026, 12, 25))


class TestHoraires(unittest.TestCase):
    def test_matin_et_apres_midi_sont_les_plages_de_l_app_rdv(self):
        self.assertEqual(F.horaires(JOUR, "Matin", None, FENETRES),
                         (dt.datetime(2026, 12, 15, 10), dt.datetime(2026, 12, 15, 13), False))
        self.assertEqual(F.horaires(JOUR, "Après-midi", None, FENETRES),
                         (dt.datetime(2026, 12, 15, 14), dt.datetime(2026, 12, 15, 18), False))

    def test_journee_entiere_depuis_l_ouverture_de_l_atelier(self):
        self.assertEqual(F.horaires(JOUR, "Journée entière", None, FENETRES),
                         (dt.datetime(2026, 12, 15, 8, 30), dt.datetime(2026, 12, 15, 18), True))

    def test_deux_ou_trois_heures_a_l_heure_choisie(self):
        self.assertEqual(F.horaires(JOUR, "2 h", "15:00", FENETRES),
                         (dt.datetime(2026, 12, 15, 15), dt.datetime(2026, 12, 15, 17), False))
        self.assertEqual(F.horaires(JOUR, "3 h", "14:00:00", FENETRES),
                         (dt.datetime(2026, 12, 15, 14), dt.datetime(2026, 12, 15, 17), False))

    def test_sans_heure_le_debut_du_matin(self):
        self.assertEqual(F.horaires(JOUR, "2 h", None, FENETRES)[0], dt.datetime(2026, 12, 15, 10))

    def test_duree_inconnue(self):
        with self.assertRaises(ValueError):
            F.horaires(JOUR, "5 h", None, FENETRES)

    def test_toutes_les_durees_proposees_se_calculent(self):
        for duree in F.DUREES:
            debut, fin, _jour_entier = F.horaires(JOUR, duree, "10:00", FENETRES)
            self.assertLess(debut, fin, duree)


class TestTuile(unittest.TestCase):
    def test_formation(self):
        self.assertEqual(F.titre_calendrier("Formation", "Adoucisseur 25 L", "Jamel", ["Badis", "Amine"]),
                         "Atelier\n🎓 Formation : Adoucisseur 25 L\nJamel\navec Badis, Amine")

    def test_construction_sans_apprenant(self):
        self.assertEqual(F.titre_calendrier("Construction", "", "Sadok", []), "Atelier\n🔧 Construction : —\nSadok")


def _doc(**valeurs):
    base = {"custom_type_dintervention": "Formation", "custom_choix_du_staff": "JAMEL", "rapport_visite": "",
            "renfort": [{"employe": "BADIS", "apprenant": 1}, {"employe": "AMINE", "apprenant": 1}]}
    base.update(valeurs)
    return frappe._dict(base)


class TestCloture(unittest.TestCase):
    """« Pour le formateur : le produit ou les points abordés ; pour les formés : qu'est-ce qu'ils ont appris. »"""

    def _verifier(self, doc, moi):
        with mock.patch.object(frappe.db, "get_value", return_value=moi):
            F.verifier_cloture(doc)

    def test_le_formateur_doit_noter_les_points_abordes(self):
        with self.assertRaises(frappe.ValidationError) as ctx:
            self._verifier(_doc(), "JAMEL")
        self.assertIn("points abordés", str(ctx.exception))
        with self.assertRaises(frappe.ValidationError):
            self._verifier(_doc(rapport_visite="   "), "JAMEL")

    def test_le_formateur_clot_avec_ses_points(self):
        self._verifier(_doc(rapport_visite="Adoucisseur 25 L : réglage de la vanne, régénération."), "JAMEL")

    def test_un_technicien_forme_ne_clot_pas(self):
        with self.assertRaises(frappe.ValidationError) as ctx:
            self._verifier(_doc(rapport_visite="Tout est noté."), "BADIS")
        self.assertIn("formateur", str(ctx.exception))

    def test_un_renfort_qui_n_apprend_pas_peut_clore(self):
        doc = _doc(rapport_visite="Points notés.", renfort=[{"employe": "HEDI", "apprenant": 0}])
        self._verifier(doc, "HEDI")

    def test_le_bureau_clot_avec_les_points(self):
        self._verifier(_doc(rapport_visite="Points notés."), None)       # Administrator, Salma : pas techniciens formés
        with self.assertRaises(frappe.ValidationError):
            self._verifier(_doc(), None)

    def test_les_autres_types_ne_sont_pas_touches(self):
        for type_i in ("Construction", "Entretien", "Autre"):
            self._verifier(_doc(custom_type_dintervention=type_i), "BADIS")

    def test_le_dialogue_demande_les_points_abordes(self):
        self.assertIn("Formation", C.TYPES_RAPPORT)
        self.assertEqual(C._libelle_rapport("Formation"), F.LIBELLE_RAPPORT)
        self.assertIsNone(C._libelle_rapport("Entretien"))
        self.assertIsNone(C._libelle_rapport("Construction"))            # la construction garde photos + transformation


class TestFiche(unittest.TestCase):
    """La fiche de la tâche et les réglages disent la même chose que le code."""

    def _champs(self, doctype):
        with open(os.path.join(BASE, "customize_erpnext", "doctype", doctype, doctype + ".json"), encoding="utf-8") as f:
            return {x["fieldname"]: x for x in json.load(f)["fields"]}

    def test_le_type_formation_existe(self):
        options = self._champs("tache_de_travail")["custom_type_dintervention"]["options"].split("\n")
        self.assertIn("Formation", options)
        self.assertIn("Construction", options)

    def test_ni_position_ni_temps_pour_une_formation_ou_une_construction(self):
        """Elles se font à l'atelier : la fiche ne doit réclamer ni lien Google Maps ni temps passé pour clôturer."""
        champs = self._champs("tache_de_travail")
        for champ in ("google_map", "temps"):
            for type_i in ("Formation", "Construction"):
                self.assertIn('!="%s"' % type_i, champs[champ]["mandatory_depends_on"], (champ, type_i))
        self.assertNotIn("Formation", C.TYPES_GMAP)

    def test_la_ligne_de_renfort_porte_l_apprenant(self):
        champs = self._champs("tache_renfort")
        self.assertEqual(champs["apprenant"]["fieldtype"], "Check")
        self.assertIn("appris", champs)
        self.assertIn("appris_le", champs)

    def test_le_reglage_des_formateurs(self):
        champs = self._champs("config_suivi_activite")
        for champ in ("formation_formateur_1", "formation_formateur_2"):
            self.assertEqual(champs[champ]["options"], "Employee")
        self.assertEqual(champs["formation_rythme_jours"]["fieldtype"], "Int")


class TestAppRdv(unittest.TestCase):
    def test_formation_et_construction_ne_sont_pas_des_visites(self):
        from customization_app import portail_rdv_planning as PL

        self.assertEqual(PL.TYPES_APPRENTISSAGE, F.TYPES)
        for type_i in F.TYPES:
            self.assertFalse(PL.est_visite("Adresse-1", "Ariana", type_i))       # même avec une adresse
        self.assertTrue(PL.est_visite("Adresse-1", None, "Entretien"))


if __name__ == "__main__":
    unittest.main()
