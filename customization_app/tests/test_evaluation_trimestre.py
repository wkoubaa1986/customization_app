"""Évaluation de fin de trimestre (evaluation_trimestre.py, 09/12/2026) : autonomie et note de la direction.

Hors `bench run-tests` (qui vide tabItem Price sur le site de dev) : lancer avec le script de rollback, par exemple
    python run_tests.py customization_app.tests.test_evaluation_trimestre
Les classes *Pur ne lisent rien ; TestSurLeSite écrit dans une transaction annulée à la fin.
"""

import random
import unittest
from collections import Counter
from unittest.mock import patch

import frappe
from frappe.utils import getdate

from customization_app import evaluation_trimestre as E


class TestReglesPur(unittest.TestCase):
    def test_lignes_de_la_toile(self):
        from customization_app import comportements as C
        r = {"autonomie": E.note_autonomie(8, 7, [7, 8]), "direction": E.note_direction([8, 8, 7, 9, 7])}
        lignes = E.indicateurs_de(r)
        # 0,4 × 8 + 0,2 × 7 + 0,4 × 7,5 = 7,6
        self.assertEqual((lignes["autonomie"]["note"], lignes["autonomie"]["texte"]),
                         (76.0, "7,6 / 10 (direction 8, lui 7, collègues 7,5)"))
        self.assertEqual((lignes["direction"]["note"], lignes["direction"]["texte"]), (78.0, "7,8 / 10"))
        self.assertEqual(E.indicateurs_de({}), {})
        an = E.indicateurs_de({"autonomie": dict(E.note_direction([7.6, 8.4]), trimestres=2)})
        self.assertEqual((an["autonomie"]["note"], an["autonomie"]["texte"]), (80.0, "8 / 10 · moyenne de 2 trimestres"))
        # sur la toile : l'axe autonomie = l'évaluation ; la note de la direction s'ajoute à sa note à la main (4/5 = 80)
        t = C.toile({}, {"direction": 4}, 4, evaluations=lignes)
        axes = {a["cle"]: a["note"] for a in t["axes"]}
        self.assertEqual((axes["autonomie"], axes["direction"], t["note"], t["mesures"]), (76.0, 79.0, 77.5, 2))
        self.assertIsNone(C.toile({}, {}, 4)["axes"][C.CLES_AXES.index("autonomie")]["note"])
        self.assertNotIn("autonomie", C.AXES_A_LA_MAIN)              # pas de note à la main : ce serait compter Néjib deux fois

    def test_tirage_equilibre(self):
        # chacun note min(2, n − 1) collègues, jamais lui-même, et chacun est noté autant de fois
        for n in range(1, 9):
            for graine in range(20):
                employes = [f"E{i}" for i in range(n)]
                t = E.tirage(employes, 2, random.Random(graine))
                k = min(2, n - 1)
                self.assertEqual(set(t), set(employes))
                notes = Counter()
                for e, collegues in t.items():
                    self.assertEqual(len(collegues), k)
                    self.assertEqual(len(set(collegues)), k)
                    self.assertNotIn(e, collegues)
                    notes.update(collegues)
                for e in employes:
                    self.assertEqual(notes[e], k)

    def test_tirage_au_sort(self):
        tirages = {tuple(sorted((e, tuple(c)) for e, c in E.tirage(list("ABCDE"), 2, random.Random(g)).items()))
                   for g in range(30)}
        self.assertGreater(len(tirages), 1)

    def test_note_autonomie_40_20_40(self):
        r = E.note_autonomie(8, 6, [7, 9])
        self.assertEqual(r["note"], 7.6)                       # 0,4 × 8 + 0,2 × 6 + 0,4 × 8
        self.assertEqual(r["sur_100"], 76.0)
        # une part manquante est répartie sur les autres
        self.assertEqual(E.note_autonomie(8, None, [7, 9])["note"], 8.0)
        self.assertEqual(E.note_autonomie(None, 6, [8])["note"], 7.33)        # (0,2 × 6 + 0,4 × 8) / 0,6
        self.assertEqual(E.note_autonomie(9)["poids"], {"direction": 1.0})
        self.assertIsNone(E.note_autonomie())

    def test_note_direction(self):
        self.assertEqual(E.note_direction([8, 7, 9, 6, 10])["note"], 8.0)
        self.assertEqual(E.note_direction([8, 7, 9, 6, 10])["sur_100"], 80.0)
        self.assertIsNone(E.note_direction([]))

    def test_verifier_notes(self):
        lignes = [{"name": "a"}, {"name": "b"}]
        self.assertEqual(E.verifier_notes(lignes, {"a": "7", "b": 10}), {"a": 7, "b": 10})
        for mauvais in ({"a": 7}, {"a": 7, "b": ""}, {"a": 0, "b": 5}, {"a": 11, "b": 5}, {"a": "x", "b": 5}):
            with self.assertRaises(ValueError):
                E.verifier_notes(lignes, mauvais)

    def test_ouverture_dix_jours_avant_la_fin(self):
        self.assertEqual(str(E.ouverture(2026, "Q4")), "2026-12-21")
        self.assertEqual(str(E.ouverture(2027, "Q1")), "2027-03-21")
        self.assertEqual(str(E.ouverture(2027, "Q2")), "2027-06-20")
        self.assertEqual(str(E.ouverture(2027, "Q3")), "2027-09-20")
        self.assertEqual(E.trimestre_de("2027-05-14"), "Q2")

    def test_resultats_seuls_les_questionnaires_remplis(self):
        def n(evalue, lien, axe, note):
            return {"evalue": evalue, "lien": lien, "axe": axe, "note": note}
        qs = [
            {"statut": E.REMPLI, "notes": [n("A", E.LIEN_SOI, "autonomie", 6), n("A", E.LIEN_SOI, "discipline", 9),
                                           n("B", E.LIEN_COLLEGUE, "autonomie", 7)]},
            {"statut": E.REMPLI, "notes": [n("A", E.LIEN_COLLEGUE, "autonomie", 7), n("A", E.LIEN_COLLEGUE, "autonomie", 9)]},
            {"statut": E.REMPLI, "notes": [n("A", E.LIEN_DIRECTION, a, 8) for a in E.CLES]},
            {"statut": E.A_REMPLIR, "notes": [n("A", E.LIEN_COLLEGUE, "autonomie", 1)]},       # ne compte pas
        ]
        r = E.resultats_de(qs)
        self.assertEqual(r["A"]["autonomie"]["note"], 7.6)
        self.assertEqual(r["A"]["direction"]["note"], 8.0)
        self.assertEqual(r["A"]["auto"], {"autonomie": 6, "discipline": 9})     # affiché seulement
        self.assertEqual(r["B"]["autonomie"]["note"], 7.0)                       # seulement ses collègues
        self.assertIsNone(r["B"]["direction"])


class TestSurLeSite(unittest.TestCase):
    """Écrit dans une transaction annulée à la fin (script de rollback)."""

    def setUp(self):
        frappe.set_user("Administrator")
        self.evalues = E.employes_evalues()
        if len(self.evalues) < 3:
            self.skipTest("moins de 3 employés avec une prime sur ce site")
        if frappe.db.exists(E.DOCTYPE, {"annee": 2026, "trimestre": "Q4"}):
            self.skipTest("évaluation du T4 2026 déjà ouverte sur ce site")

    def tearDown(self):
        frappe.set_user("Administrator")

    def test_ouvrir_remplir_resultats_cloturer(self):
        crees = E.ouvrir(2026, "Q4")
        n = len(self.evalues)
        self.assertEqual(len(crees), n + 1)                                 # chacun + la direction
        self.assertEqual(E.ouvrir(2026, "Q4"), [])                          # une seule fois
        docs = [frappe.get_doc(E.DOCTYPE, c) for c in crees]
        employes = [d for d in docs if d.role == E.ROLE_EMPLOYE]
        direction = [d for d in docs if d.role == E.ROLE_DIRECTION]
        self.assertEqual(len(direction), 1)
        self.assertEqual(len(direction[0].notes), n * len(E.CLES))
        notes_par = Counter()
        for d in employes:
            self.assertEqual(str(d.date_limite), "2026-12-31")
            soi = [l for l in d.notes if l.lien == E.LIEN_SOI]
            collegues = [l for l in d.notes if l.lien == E.LIEN_COLLEGUE]
            self.assertEqual(sorted(l.axe for l in soi), sorted(E.CLES))
            self.assertEqual(len(collegues), 2)
            self.assertNotIn(d.evaluateur, [l.evalue for l in collegues])
            notes_par.update(l.evalue for l in collegues)
        self.assertEqual(set(notes_par.values()), {2})                      # chacun noté par 2 collègues

        # l'employé : la barre, son questionnaire, ses notes
        d = employes[0]
        frappe.set_user(d.utilisateur)
        barre = E.a_remplir()
        self.assertEqual(barre["name"], d.name)
        q = E.questionnaire(d.name)
        self.assertEqual(q["groupes"][0]["lien"], E.LIEN_SOI)
        self.assertEqual(len(q["groupes"][0]["lignes"]), len(E.CLES))
        lignes = [l["name"] for g in q["groupes"] for l in g["lignes"]]
        with self.assertRaises(frappe.ValidationError):
            E.enregistrer(d.name, {lignes[0]: 7})                           # il en manque
        with self.assertRaises(frappe.ValidationError):
            E.enregistrer(d.name, {l: 11 for l in lignes})
        E.enregistrer(d.name, {l: 7 for l in lignes})
        self.assertEqual(frappe.db.get_value(E.DOCTYPE, d.name, "statut"), E.REMPLI)
        self.assertIsNone(E.a_remplir())
        with self.assertRaises(frappe.ValidationError):
            E.enregistrer(d.name, {l: 8 for l in lignes})                   # déjà rempli
        # un autre employé (sans droit de direction) ne lit pas ce questionnaire
        autre = next((x for x in employes[1:] if not {"System Manager"} & set(frappe.get_roles(x.utilisateur))), None)
        if autre:
            frappe.set_user(autre.utilisateur)
            if not E._est_direction():
                with self.assertRaises(frappe.PermissionError):
                    E.questionnaire(d.name)

        # la direction : 9 partout
        frappe.set_user("Administrator")
        dq = E.questionnaire(direction[0].name)
        E.enregistrer(direction[0].name, {l["name"]: 9 for g in dq["groupes"] for l in g["lignes"]})
        r = {e["employee"]: e for e in E.resultats(2026, "Q4")["employes"]}
        moi = r[d.evaluateur]
        # lui 7, Néjib 9, ses 2 collègues pas encore → (0,4 × 9 + 0,2 × 7) / 0,6
        self.assertEqual(moi["autonomie"]["note"], 8.33)
        self.assertEqual(moi["direction"]["note"], 9.0)
        # ses 2 collègues n'ont rien envoyé : leurs noms, sans note
        self.assertEqual([c["note"] for c in moi["notes_collegues"]], [None, None])
        # sur la toile : la direction voit le trimestre en cours, l'employé seulement une fois le trimestre fini
        with patch.object(E, "nowdate", return_value="2026-12-09"):
            toile = E.indicateurs_toile(d.evaluateur, 2026, en_cours=True)
            self.assertEqual(E.indicateurs_toile(d.evaluateur, 2026)["Q4"], {})
        self.assertEqual(toile["Q4"]["autonomie"]["note"], 83.3)
        self.assertEqual(toile["annee"]["direction"]["note"], 90.0)
        self.assertNotIn("autonomie", toile["Q1"])
        with patch.object(E, "nowdate", return_value="2027-01-01"):
            self.assertEqual(E.indicateurs_toile(d.evaluateur, 2026)["Q4"]["autonomie"]["note"], 83.3)

        # fin du trimestre : les autres passent « Non rempli », la direction est prévenue
        clos = E.cloturer("2027-01-01")
        self.assertEqual(set(clos), {x.name for x in employes[1:]})
        self.assertEqual({frappe.db.get_value(E.DOCTYPE, c, "statut") for c in clos}, {E.NON_REMPLI})


if __name__ == "__main__":
    unittest.main()
