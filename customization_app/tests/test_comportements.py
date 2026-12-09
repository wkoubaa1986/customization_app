"""Toile d'araignée des comportements : règles pures (sans base), puis sur le site avec des notes
posées et annulées (rien n'est conservé)."""
from __future__ import annotations

import unittest

from customization_app import comportements as C
from customization_app import rapport_prime as RP


class TestReglesPures(unittest.TestCase):
    def test_notes(self):
        self.assertEqual(C.note_taux(28, 38), 73.7)
        self.assertEqual(C.note_taux(5, 5), 100.0)
        self.assertIsNone(C.note_taux(2, 2))                       # trop peu de cas pour juger
        self.assertIsNone(C.note_taux(0, 0))
        self.assertEqual(C.note_cadence(34, 10, 4), 85.0)          # 3,4 par jour pour une cible de 4
        self.assertEqual(C.note_cadence(60, 10, 4), 100.0)         # la cible dépassée ne donne pas plus de 100
        self.assertIsNone(C.note_cadence(8, 2, 4))                 # deux jours de terrain : trop peu
        self.assertEqual([C.note_main(n) for n in (1, 3, 5, 0, None, 6)], [20.0, 60.0, 100.0, None, None, None])
        self.assertEqual(C.moyenne([80, None, 60]), 70.0)
        self.assertIsNone(C.moyenne([None, None]))
        self.assertEqual((C.coefficient_propose(76.4), C.coefficient_propose(None)), (76.0, None))

    def test_qui_est_juge_au_nombre_d_interventions(self):
        self.assertTrue(C.est_technicien("Technicien installation et maintenance"))
        self.assertFalse(C.est_technicien("Responsable Technico-Commercial"))
        self.assertFalse(C.est_technicien(None))

    def test_depots_et_note_direction(self):
        for deposes, repris, attendu in [(1, 2, None), (3, 4, 75.0), (0, 3, 0.0)]:
            t = C.toile({"depots_machines": (deposes, repris)}, {"direction": 4}, 4)
            self.assertEqual(t["axes"][0]["indicateurs"][0]["note"], attendu)
            self.assertEqual(t["axes"][-1]["note"], 80.0)
            self.assertEqual(t["note"], C.moyenne([attendu, 80.0]))
        notes = C._notes_main_annee({"Q1": {"direction": 3}, "Q3": {"direction": 4}})
        self.assertEqual(C.toile({}, notes, 4)["axes"][-1]["note"], 70.0)

    def test_toile(self):
        mesures = {"caisse_jour_meme": (28, 38), "pointage_gps": (1, 2),           # 2 cas : montré, pas compté
                   "livraison_rapide": (90, 100), "cadence": (30, 10),
                   "etapes_a_temps": (0, 0),                                       # rien : pas affiché
                   "caisse_juste": (38, 38)}
        t = C.toile(mesures, {"a_temps": 4, "qualite": 3}, 4)
        discipline, rapidite, a_temps, qualite, autonomie, direction = t["axes"]
        self.assertIsNone(direction["note"])
        self.assertEqual([a["cle"] for a in t["axes"]], list(C.CLES_AXES))
        self.assertEqual((discipline["note"], [i["cle"] for i in discipline["indicateurs"]]), (73.7, ["caisse_jour_meme", "pointage_gps"]))
        self.assertIsNone(discipline["indicateurs"][1]["note"])
        self.assertEqual(discipline["indicateurs"][0]["texte"], "28 sur 38")
        self.assertEqual(rapidite["note"], 82.5)                                   # (90 + 75) / 2
        self.assertEqual(rapidite["indicateurs"][1]["texte"], "3 par jour (cible 4)")
        self.assertEqual((a_temps["note"], a_temps["note_main"], a_temps["indicateurs"]), (80.0, 4, []))   # la note à la main seule
        self.assertEqual(qualite["note"], 80.0)                                    # (100 + 60) / 2 : mesure + note à la main
        self.assertEqual((t["note"], t["mesures"]), (79.1, 4))                     # (73,7 + 82,5 + 80 + 80) / 4 = 79,05
        # Un axe sans mesure ni note reste « non mesuré » et n'entre pas dans la note globale.
        t = C.toile({"caisse_jour_meme": (10, 10)}, {}, 4)
        self.assertEqual(([a["note"] for a in t["axes"]], t["note"], t["mesures"]), ([100.0, None, None, None, None, None], 100.0, 1))
        self.assertEqual(C.toile({}, {}, 4)["note"], None)

    def test_arrivee_au_magasin(self):
        # Sa demande du 07/12/2026 : la discipline compte l'arrivée au magasin, lue dans la Présence Aquaworld.
        self.assertEqual([C.minutes_de(h) for h in ("08:30:00", "8:30", None, "")], [510, 510, None, None])
        import datetime
        self.assertEqual(C.minutes_de(datetime.timedelta(hours=8, minutes=30)), 510)
        matin = {"date": "2026-11-10", "arrivee_aquaworld": "2026-11-10 08:40:00", "nuit_avant_lieu": "Domicile", "duree_matin": 35}
        self.assertEqual(C.arrivee_jugee(matin), 520)
        # Ne disent rien : voiture restée au magasin, pas d'arrivée, arrivée l'après-midi, trajet par le terrain
        # ou inconnu, déjà chez un client avant d'arriver.
        self.assertIsNone(C.arrivee_jugee(dict(matin, nuit_avant_lieu="Magasin")))
        self.assertIsNone(C.arrivee_jugee(dict(matin, arrivee_aquaworld=None)))
        self.assertIsNone(C.arrivee_jugee(dict(matin, arrivee_aquaworld="2026-11-10 14:05:00")))
        self.assertIsNone(C.arrivee_jugee(dict(matin, duree_matin=200)))
        self.assertIsNone(C.arrivee_jugee(dict(matin, duree_matin=None)))
        self.assertIsNone(C.arrivee_jugee(matin, "2026-11-10 08:05:00"))
        self.assertEqual(C.arrivee_jugee(matin, "2026-11-10 09:30:00"), 520)     # le client venait après : jugé
        # À l'heure jusqu'à l'heure réglée + la tolérance.
        self.assertEqual([C.a_l_heure(m, "08:30:00", 15) for m in (500, 510, 525, 526)], [True, True, True, False])
        self.assertEqual([C.a_l_heure(m, "08:30:00", 0) for m in (510, 511)], [True, False])
        self.assertEqual(C.INDICATEURS["arrivee_magasin"][0], "discipline")

    def test_notes_a_la_main_de_l_annee(self):
        self.assertEqual(C._notes_main_annee({"Q1": {"discipline": 4}, "Q2": {"discipline": 5, "qualite": 2}, "Q3": {}}),
                         {"discipline": 4, "qualite": 2})                          # (4 + 5) / 2 arrondi
        self.assertEqual(C._notes_main_annee({}), {})

    def test_chaque_indicateur_a_son_axe(self):
        for cle, (axe, libelle, aide) in C.INDICATEURS.items():
            self.assertIn(axe, C.CLES_AXES, cle)
            self.assertTrue(libelle and aide, cle)


class TestSurLeSite(unittest.TestCase):
    def setUp(self):
        import frappe
        from frappe.utils import getdate, nowdate
        frappe.set_user("Administrator")
        self.annee = getdate(nowdate()).year
        # Un employé qui a compté des caisses cette année : il a au moins une mesure.
        self.emp = None
        for e in frappe.get_all("Employee", filters={"status": "Active", "user_id": ["is", "set"]}, fields=["name", "user_id"]):
            if frappe.db.count("Cloture Caisse", {"valide_par": e.user_id, "date_cloture": [">=", f"{self.annee}-01-01"]}) >= 5:
                self.emp = e
                if not RP.voit_tout(e.user_id):
                    break
        if not self.emp:
            self.skipTest("aucun employé n'a compté de caisse cette année sur ce site")
        frappe.db.savepoint("comportements")

    def tearDown(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="comportements")
        frappe.clear_cache(doctype="Config Prime")

    def _depart(self, annee):
        import frappe
        frappe.db.set_single_value("Config Prime", "annee_comportements", annee)
        frappe.clear_cache(doctype="Config Prime")

    def test_toile_de_l_annee_et_des_trimestres(self):
        self._depart(self.annee + 1)
        d = C.toile_employe(self.emp.name, self.annee)
        self.assertTrue(d["visible"] and d["direction"])
        self.assertFalse(d["compte"])                                              # pour information cette année
        self.assertEqual(set(d["periodes"]), {"annee", "Q1", "Q2", "Q3", "Q4"})
        annee = d["periodes"]["annee"]
        self.assertEqual([a["cle"] for a in annee["axes"]], list(C.CLES_AXES))
        caisse = [i for a in annee["axes"] for i in a["indicateurs"] if i["cle"] == "caisse_jour_meme"][0]
        self.assertGreaterEqual(caisse["total"], 5)
        self.assertLessEqual(caisse["bons"], caisse["total"])
        # L'année est la somme des trimestres.
        par_trimestre = sum(i["total"] for q in RP.TRIMESTRES for a in d["periodes"][q]["axes"]
                            for i in a["indicateurs"] if i["cle"] == "caisse_jour_meme")
        self.assertEqual(par_trimestre, caisse["total"])
        self.assertTrue(0 <= annee["note"] <= 100)
        self.assertTrue(all(d["periodes"][q]["coefficient_propose"] is None for q in RP.TRIMESTRES))   # pas avant l'année de départ

    def test_note_a_la_main_puis_retiree(self):
        import frappe
        avant = C.toile_employe(self.emp.name, self.annee)["periodes"]["Q1"]
        d = C.enregistrer_note(self.emp.name, self.annee, "Q1", {"discipline": 5, "qualite": 2}, {"qualite": "deux réclamations"})
        q1 = {a["cle"]: a for a in d["periodes"]["Q1"]["axes"]}
        self.assertEqual((q1["discipline"]["note_main"], q1["qualite"]["note_main"], q1["rapidite"]["note_main"]), (5, 2, None))
        self.assertEqual(d["periodes"]["Q1"]["remarques"], {"qualite": "deux réclamations"})
        self.assertEqual({a["cle"]: a["note_main"] for a in d["periodes"]["annee"]["axes"]}["discipline"], 5)
        d = C.enregistrer_note(self.emp.name, self.annee, "Q1", {"discipline": 3})          # remplace, pas de doublon ; qualité intacte
        q1 = {a["cle"]: a for a in d["periodes"]["Q1"]["axes"]}
        self.assertEqual((q1["discipline"]["note_main"], q1["qualite"]["note_main"]), (3, 2))
        self.assertEqual(frappe.db.count("Note Comportement", {"employee": self.emp.name, "annee": self.annee, "trimestre": "Q1"}), 2)
        d = C.enregistrer_note(self.emp.name, self.annee, "Q1", {"discipline": "", "qualite": ""})   # vide : la note est retirée
        self.assertEqual([a["note"] for a in d["periodes"]["Q1"]["axes"]], [a["note"] for a in avant["axes"]])
        self.assertRaises(frappe.ValidationError, C.enregistrer_note, self.emp.name, self.annee, "Q1", {"discipline": 9})
        self.assertRaises(frappe.ValidationError, C.enregistrer_note, self.emp.name, self.annee, "Q9", {"discipline": 3})

    def test_qui_voit_la_toile_et_quand_elle_compte(self):
        import frappe
        if RP.voit_tout(self.emp.user_id):
            self.skipTest("il faut un employé hors direction qui a compté des caisses")
        cfg = frappe.get_doc("Config Prime")
        cfg.set("employes", [{"employee": self.emp.name, "mode": "Ventes"}])
        cfg.save()
        self._depart(self.annee + 1)
        frappe.set_user(self.emp.user_id)
        d = C.toile_employe(None, self.annee)                       # avant l'année de départ : il ne la voit pas
        self.assertEqual((d["visible"], d["employee"]), (False, self.emp.name))
        self.assertNotIn("periodes", d)
        self.assertRaises(frappe.PermissionError, C.enregistrer_note, self.emp.name, self.annee, "Q1", {"discipline": 5})
        frappe.set_user("Administrator")
        self._depart(self.annee)                                    # l'année de départ est arrivée
        C.enregistrer_note(self.emp.name, self.annee, "Q1", {"discipline": 4, "rapidite": 4, "a_temps": 4, "qualite": 4})
        frappe.set_user(self.emp.user_id)
        autre = frappe.db.get_value("Employee", {"status": "Active", "name": ["!=", self.emp.name]}, "name")
        d = C.toile_employe(autre, self.annee)                      # il demande celle d'un autre : il reçoit la sienne
        self.assertEqual((d["visible"], d["employee"], d["direction"], d["compte"]), (True, self.emp.name, False, True))
        q1 = d["periodes"]["Q1"]
        self.assertIsNotNone(q1["note"])
        self.assertEqual(q1["coefficient_propose"], C.coefficient_propose(q1["note"]))
        self.assertIsNone(d["periodes"]["annee"]["coefficient_propose"])           # un coefficient est toujours celui d'un trimestre
