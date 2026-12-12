"""Garde-fous d'une intervention posée hors du portail : absence et chevauchement (12/12/2026).

`unittest.TestCase` pur : on n'éprouve que les règles — l'intervalle réel d'une tâche, ce qui chevauche, la phrase.
"""
from __future__ import annotations

import unittest
from datetime import date, datetime

from customization_app import rdv_garde_fous as G


def _t(h1, m1, h2, m2, titre="Entretien — Client", jour_entier=0):
    return {"debut": datetime(2026, 12, 14, h1, m1), "fin": datetime(2026, 12, 14, h2, m2), "titre": titre,
            "jour_entier": jour_entier}


class TestIntervalle(unittest.TestCase):

    def test_la_fin_saisie_fait_foi(self):
        d, f = G.intervalle("2026-12-14 10:00:00", "2026-12-14 11:15:00", "Entretien")
        self.assertEqual((d, f), (datetime(2026, 12, 14, 10, 0), datetime(2026, 12, 14, 11, 15)))

    def test_sans_fin_la_duree_du_type(self):
        _, f = G.intervalle("2026-12-14 10:00:00", None, "Installation")
        self.assertEqual(f, datetime(2026, 12, 14, 11, 15))

    def test_une_fin_avant_le_debut_est_ignoree(self):
        """Tâches anciennes dont la fin vaut le début : on ne conclut pas « durée nulle »."""
        _, f = G.intervalle("2026-12-14 10:00:00", "2026-12-14 10:00:00", "Entretien")
        self.assertEqual(f, datetime(2026, 12, 14, 10, 30))

    def test_type_inconnu_une_heure(self):
        _, f = G.intervalle("2026-12-14 10:00:00", None, "Autre")
        self.assertEqual(f, datetime(2026, 12, 14, 11, 0))

    def test_toute_la_journee_couvre_le_jour(self):
        d, f = G.intervalle("2026-12-14 10:00:00", "2026-12-14 12:00:00", "Installation", jour_entier=1)
        self.assertEqual((d, f), (datetime(2026, 12, 14, 0, 0), datetime(2026, 12, 15, 0, 0)))


class TestChevauchements(unittest.TestCase):

    def test_deux_taches_en_meme_temps(self):
        autres = [_t(10, 0, 11, 0)]
        self.assertEqual(len(G.chevauchements(datetime(2026, 12, 14, 10, 30), datetime(2026, 12, 14, 11, 30), autres)), 1)

    def test_deux_taches_qui_se_touchent_ne_se_chevauchent_pas(self):
        autres = [_t(10, 0, 11, 0)]
        self.assertEqual(G.chevauchements(datetime(2026, 12, 14, 11, 0), datetime(2026, 12, 14, 11, 30), autres), [])
        self.assertEqual(G.chevauchements(datetime(2026, 12, 14, 9, 0), datetime(2026, 12, 14, 10, 0), autres), [])

    def test_une_tache_qui_en_contient_une_autre(self):
        autres = [_t(10, 0, 10, 30)]
        self.assertEqual(len(G.chevauchements(datetime(2026, 12, 14, 9, 0), datetime(2026, 12, 14, 12, 0), autres)), 1)

    def test_seules_les_taches_concernees_sortent(self):
        autres = [_t(9, 0, 9, 30, "A"), _t(10, 0, 11, 0, "B"), _t(14, 0, 15, 0, "C")]
        pris = G.chevauchements(datetime(2026, 12, 14, 10, 30), datetime(2026, 12, 14, 11, 45), autres)
        self.assertEqual([c["titre"] for c in pris], ["B"])


class TestMessage(unittest.TestCase):
    JOUR = date(2026, 12, 14)

    def test_rien_a_dire(self):
        self.assertIsNone(G.message("Badis Nasri", self.JOUR, None, []))

    def test_absence(self):
        m = G.message("Sadok Bouziri", self.JOUR, "en congé", [])
        self.assertIn("Sadok Bouziri est en congé le 14/12/2026", m)
        self.assertIn("enregistrée quand même", m)

    def test_chevauchement_cite_la_tache_et_ses_heures(self):
        m = G.message("Badis Nasri", self.JOUR, None, [_t(10, 0, 11, 15, "Entretien — Ben Salah")])
        self.assertIn("« Entretien — Ben Salah » (10:00 – 11:15)", m)

    def test_au_dela_de_deux_on_compte(self):
        m = G.message("Badis Nasri", self.JOUR, None, [_t(10, 0, 11, 0, "A"), _t(10, 15, 11, 0, "B"),
                                                         _t(10, 30, 11, 0, "C"), _t(10, 45, 11, 0, "D")])
        self.assertIn("« A »", m)
        self.assertIn("« B »", m)
        self.assertNotIn("« C »", m)
        self.assertIn("2 autre(s)", m)

    def test_toute_la_journee(self):
        m = G.message("Badis Nasri", self.JOUR, None, [_t(0, 0, 23, 59, "Installation hors zone", jour_entier=1)])
        self.assertIn("(toute la journée)", m)

    def test_un_titre_ne_peut_pas_injecter_de_html(self):
        m = G.message("Badis Nasri", self.JOUR, None, [_t(10, 0, 11, 0, "<b>x</b>")])
        self.assertNotIn("<b>", m)

    def test_le_titre_du_calendrier_est_ramene_a_la_ligne_du_client(self):
        titre = "Secteur 3\n🔧 Entretien: Client: sabri driss\nBadis Nasri"
        self.assertEqual(G.titre_court(titre), "🔧 Entretien: Client: sabri driss")
        self.assertEqual(G.titre_court("Réunion d’équipe"), "Réunion d’équipe")
        self.assertEqual(G.titre_court(None), "")
        self.assertEqual(len(G.titre_court("Client: " + "x" * 200)), 60)
        m = G.message("Badis Nasri", self.JOUR, None, [_t(10, 30, 11, 0, titre)])
        self.assertIn("« 🔧 Entretien: Client: sabri driss » (10:30 – 11:00)", m)
        self.assertNotIn("\n", m)

    def test_absence_et_chevauchement_ensemble(self):
        m = G.message("Badis Nasri", self.JOUR, "en congé", [_t(10, 0, 11, 0, "A")])
        self.assertIn("en congé", m)
        self.assertIn("« A »", m)


if __name__ == "__main__":
    unittest.main()


class _Doc(dict):
    """Une tâche en mémoire : `get`, `set`, `flags`, `is_new`, `get_doc_before_save`."""

    def __init__(self, avant=None, nouveau=False, **champs):
        super().__init__(champs)
        import frappe
        self.flags = frappe._dict()
        self._avant, self._nouveau = avant, nouveau

    def set(self, champ, valeur):
        self[champ] = valeur

    def is_new(self):
        return self._nouveau

    def get_doc_before_save(self):
        return self._avant


class TestPromesseSuitLeBureau(unittest.TestCase):
    """La demi-journée promise suit un déplacement fait à la main ; elle n'est jamais inventée (12/12/2026)."""

    FENETRES = {"matin": ("09:30:00", "12:30:00"), "apres_midi": ("13:30:00", "17:30:00")}

    def _suivre(self, doc):
        from unittest import mock
        from customization_app import portail_rdv_planning as PL
        with mock.patch.object(PL, "fenetres", lambda: self.FENETRES):
            G.suivre_promesse(doc)
        return doc.get(PL.CHAMP_PROMESSE)

    def test_deplacee_l_apres_midi_par_le_bureau(self):
        avant = {"starts_on": datetime(2027, 1, 5, 10, 0)}
        doc = _Doc(avant, starts_on=datetime(2027, 1, 5, 14, 30), demi_journee_promise="Matin")
        self.assertEqual(self._suivre(doc), "Après-midi")

    def test_heure_inchangee_rien_ne_bouge(self):
        avant = {"starts_on": datetime(2027, 1, 5, 14, 0)}
        doc = _Doc(avant, starts_on=datetime(2027, 1, 5, 14, 0), demi_journee_promise="Matin")
        self.assertEqual(self._suivre(doc), "Matin")

    def test_pas_de_promesse_pas_d_invention(self):
        avant = {"starts_on": datetime(2027, 1, 5, 10, 0)}
        doc = _Doc(avant, starts_on=datetime(2027, 1, 5, 14, 30), demi_journee_promise="")
        self.assertEqual(self._suivre(doc), "")

    def test_le_portail_a_deja_pose_la_sienne(self):
        avant = {"starts_on": datetime(2027, 1, 5, 10, 0)}
        doc = _Doc(avant, starts_on=datetime(2027, 1, 5, 14, 30), demi_journee_promise="Matin")
        doc.flags.promesse_posee = True
        self.assertEqual(self._suivre(doc), "Matin")

    def test_passee_en_journee_entiere(self):
        avant = {"starts_on": datetime(2027, 1, 5, 10, 0)}
        doc = _Doc(avant, starts_on=datetime(2027, 1, 6, 9, 30), demi_journee_promise="Matin",
                   **{"toute_la_journée": 1})
        self.assertEqual(self._suivre(doc), "")
