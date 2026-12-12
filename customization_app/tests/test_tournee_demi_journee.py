"""Demi-journée libre tant que l'heure n'est pas annoncée au client (Wassim, 12/12/2026).

Le client de l'app RDV n'a que « matin » ou « après-midi » ; jusqu'au rappel de la veille, l'optimisation peut placer
sa visite partout dans cette demi-journée, sans la limite ± minutes de l'écran. Ensuite, la limite revient."""
import unittest
from unittest.mock import patch

import frappe

from customization_app import tournee_optimisation as T

FENETRES = {"matin": ("09:30:00", "12:30:00"), "apres_midi": ("13:30:00", "18:15:00")}


def tache(**k):
    base = dict(name="T-1", status="Open", starts_on="2026-12-15 09:30:00", ends_on="2026-12-15 10:00:00", temps=None)
    base[T.PROMESSE] = "Matin"
    base.update(k)
    return frappe._dict(base)


@patch.object(T.PL, "fenetres", lambda: FENETRES)
class TestDemiJourneeLibre(unittest.TestCase):
    def test_promesse_sans_heure_annoncee(self):
        self.assertTrue(T.demi_journee_libre(tache(), annoncees=set()))

    def test_heure_annoncee_par_le_rappel(self):
        self.assertFalse(T.demi_journee_libre(tache(), annoncees={"T-1"}))

    def test_heure_fixe_ou_sans_promesse_ou_promesse_illisible(self):
        self.assertFalse(T.demi_journee_libre(tache(**{T.HEURE_FIXE: 1}), annoncees=set()))
        self.assertFalse(T.demi_journee_libre(tache(**{T.PROMESSE: None}), annoncees=set()))
        self.assertFalse(T.demi_journee_libre(tache(**{T.PROMESSE: "Soir"}), annoncees=set()))

    def test_rappel_cherche_depuis_la_veille_du_jour(self):
        with patch.object(T.frappe, "get_all", return_value=["T-1"]) as g:
            self.assertEqual(T.heures_annoncees(["T-1", None], "2026-12-15"), {"T-1"})
        filtres = g.call_args.kwargs["filters"]
        self.assertEqual(filtres["creation"], [">=", "2026-12-14 00:00:00"])
        self.assertEqual(filtres["reference_name"], ["in", ["T-1"]])
        self.assertEqual(filtres["content"], ["like", "%Rappel SMS%"])
        with patch.object(T.frappe, "get_all") as g:
            self.assertEqual(T.heures_annoncees([], "2026-12-15"), set())
        g.assert_not_called()

    def test_application_toute_la_demi_journee_avant_le_rappel(self):
        doc = tache()
        with patch.object(T, "heures_annoncees", return_value=set()):
            T.verifier_limite_application(doc, {"starts_on": "2026-12-15 12:00:00"}, "2026-12-15", 60)   # +150 min
        with patch.object(T, "heures_annoncees", return_value={"T-1"}), \
                patch.object(T.frappe, "throw", side_effect=frappe.ValidationError):
            with self.assertRaises(frappe.ValidationError):
                T.verifier_limite_application(doc, {"starts_on": "2026-12-15 12:00:00"}, "2026-12-15", 60)

    def test_sans_promesse_la_limite_reste(self):
        doc = tache(**{T.PROMESSE: None})
        with patch.object(T.frappe, "throw", side_effect=frappe.ValidationError):
            with self.assertRaises(frappe.ValidationError):
                T.verifier_limite_application(doc, {"starts_on": "2026-12-15 12:00:00"}, "2026-12-15", 60)

    def test_pas_de_retour_a_l_heure_initiale_dans_la_demi_journee(self):
        a = dict(tache="A", client="A", de="E", employe="E", original_min=570, debut="12:00", debut_min=720,
                 service=30, mobile=True, deplace=False, decale=True, promesse=(570, 750), demi_journee_libre=True)
        e = [{"employe": "E", "nom": "E", "apres": {"arrets": [a]}}]
        self.assertEqual(T.retablir_limite_horaire(e, 60, lambda _: self.fail("rien à rétablir")), ([], None))

    def test_retour_a_l_heure_initiale_une_fois_l_heure_annoncee(self):
        a = dict(tache="A", client="A", de="E", employe="E", original_min=570, debut="12:00", debut_min=720,
                 service=30, mobile=True, deplace=False, decale=True, promesse=(570, 750), demi_journee_libre=False)
        e = [{"employe": "E", "nom": "E", "apres": {"arrets": [a]}}]

        def recaler(es):
            for x in es[0]["apres"]["arrets"]:
                x["debut"] = T._hm(x["debut_min"])
        retablis, _ = T.retablir_limite_horaire(e, 60, recaler)
        self.assertEqual([r["tache"] for r in retablis], ["A"])
        self.assertEqual(a["debut_min"], 570)

    def test_hors_demi_journee_toujours_retabli(self):
        a = dict(tache="A", client="A", de="E", employe="E", original_min=570, debut="12:30", debut_min=750,
                 service=30, mobile=True, deplace=False, decale=True, promesse=(570, 750), demi_journee_libre=True)
        e = [{"employe": "E", "nom": "E", "apres": {"arrets": [a]}}]

        def recaler(es):
            for x in es[0]["apres"]["arrets"]:
                x["debut"] = T._hm(x["debut_min"])
        retablis, _ = T.retablir_limite_horaire(e, 60, recaler)
        self.assertEqual([r["tache"] for r in retablis], ["A"])


if __name__ == "__main__":
    unittest.main()
