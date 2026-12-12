"""Tâches du calendrier rattachées à une activité du Suivi d'activité (activite_taches.py) — Wassim, 12/12/2026.

Fonctions pures et câblage (champ de la tâche, hook de clôture, écran). Le parcours réel — créer une formation depuis
une activité, rattacher, clôturer, retrouver la note — se joue dans le site, commit neutralisé.
Lancer en unittest simple — jamais `bench run-tests`.
"""
import inspect
import json
import os
import unittest

import customization_app
from customization_app import activite_taches as AT
from customization_app import formations as F
from customization_app import suivi_activite as SA

BASE = os.path.dirname(inspect.getfile(customization_app))


class TestLibelles(unittest.TestCase):
    def test_le_sujet_sans_l_icone_deja_affichee(self):
        self.assertEqual(AT.libelle_tache("Formation", "🎓 Formation : osmose — par Jamel, pour Badis", "Jamel"),
                         "Formation : osmose — par Jamel, pour Badis")
        self.assertEqual(AT.libelle_tache("Tournée commerciale", "Tournée commerciale — 6 client(s)", "Salma"),
                         "Tournée commerciale — 6 client(s)")

    def test_sans_sujet_le_type_et_l_employe(self):
        self.assertEqual(AT.libelle_tache("Construction", "", "Sadok Bouziri"), "Construction — Sadok Bouziri")
        self.assertEqual(AT.libelle_tache("Construction", None, None), "Construction")

    def test_la_premiere_ligne_seulement(self):
        self.assertEqual(AT.libelle_tache("Autre", "\nRanger la réserve\n\nÉtagères du fond.\n- Trier", "Hedi"), "Ranger la réserve")
        self.assertLessEqual(len(AT.libelle_tache("Autre", "x" * 400, None)), 110)

    def test_note_de_cloture(self):
        t = AT.texte_cloture("Formation", "2026-12-21 10:00:00", "Tache-09754", "Jamel Aloui", "  Vanne,\n réglage de la dureté. ")
        self.assertEqual(t, "🎓 Formation du 21/12/2026 terminée (Tache-09754) — Jamel Aloui : Vanne, réglage de la dureté.")
        self.assertEqual(AT.texte_cloture("Prospection", "2026-12-17 10:00:00", "Tache-4", "Salma", "5/5 appelés · 3 joints"),
                         "📞 Prospection du 17/12/2026 terminée (Tache-4) — Salma : 5/5 appelés · 3 joints")
        self.assertEqual(AT.texte_cloture("Tournée commerciale", "2026-12-14", "Tache-1", None, ""),
                         "🧭 Tournée commerciale du 14/12/2026 terminée (Tache-1).")
        self.assertEqual(AT.texte_cloture("Autre", "2026-12-17 15:00:00", "Tache-3", "Hedi", "Rangé."),
                         "☕ Tâche au magasin du 17/12/2026 terminée (Tache-3) — Hedi : Rangé.")
        longue = AT.texte_cloture("Construction", None, "Tache-2", "Sadok", "x" * 5000)
        self.assertTrue(longue.startswith("🔧 Construction terminée (Tache-2) — Sadok : "))
        self.assertTrue(longue.endswith("…"))
        self.assertLess(len(longue), AT.LONGUEUR_NOTE + 80)

    def test_le_repere_anti_doublon_est_dans_la_note(self):
        # on_tache_update cherche « terminée (Tache-…) » avant d'écrire : une tâche rouverte puis reclôturée ne
        # double pas la note.
        self.assertIn("terminée (Tache-09754)", AT.texte_cloture("Formation", None, "Tache-09754", None, None))
        self.assertIn('repere="terminée (%s)" % doc.name', inspect.getsource(AT.on_tache_update))


class TestTacheAuMagasin(unittest.TestCase):
    """Wassim, 12/12/2026 : « créer une tâche de travail Autre, lieu Magasin, avec ce qu'il y a dans la tâche en note,
    avec le ou les employés »."""

    def test_la_note_reprend_l_activite_et_ce_qui_reste_a_faire(self):
        note = AT.note_activite(" Ranger la réserve ", "Étagères du fond.\nÉtiqueter.", [
            {"libelle": "Vider", "fait": 1}, {"libelle": " Trier ", "fait": 0}, {"libelle": "", "fait": 0}, {"libelle": "Étiqueter"}])
        self.assertEqual(note, "Ranger la réserve\n\nÉtagères du fond.\nÉtiqueter.\n\nÀ faire :\n- Trier\n- Étiqueter")
        self.assertEqual(AT.note_activite("Seul le titre", None, []), "Seul le titre")
        self.assertEqual(AT.note_activite("Tout est fait", "", [{"libelle": "a", "fait": 1}]), "Tout est fait")
        longue = AT.note_activite("T", "x" * 5000, [])
        self.assertEqual(len(longue), AT.LONGUEUR_SUJET + 1)
        self.assertTrue(longue.endswith("…"))

    def test_la_tuile_du_calendrier(self):
        self.assertEqual(AT.titre_magasin("Ranger la réserve", ["Hedi ibidhii"]), "☕ Ranger la réserve\nMagasin\nHedi ibidhii")
        self.assertEqual(AT.titre_magasin("Ranger  la\nréserve", ["Hedi", "Salma", "Badis"]), "☕ Ranger la réserve\nMagasin\nHedi\navec Salma, Badis")
        self.assertLessEqual(len(AT.titre_magasin("x" * 300, ["A"]).split("\n")[0]), 73)

    def test_une_seule_tache_le_premier_la_porte_les_autres_en_renfort(self):
        source = inspect.getsource(AT.creer_tache)
        for attendu in ('"custom_type_dintervention": TYPE_MAGASIN', '"custom_choix_du_staff": employes[0]',
                        '"renfort": [{"employe": e} for e in employes[1:]]', "CHAMP: activite", "duree_fixee = True",
                        "verifier_activite(name)"):
            self.assertIn(attendu, source)
        # au magasin : ni client ni adresse, comme une vérification de stock — elle ne compte pas comme une visite
        for absent in ("select_address", "custom_client", "secteur"):
            self.assertNotIn(absent, source)
        self.assertEqual(AT.TYPE_MAGASIN, "Autre")
        self.assertEqual(AT.DUREES_MAGASIN["1 h"], 60)

    def test_l_ecran_de_la_tache_au_magasin(self):
        with open(os.path.join(BASE, "customize_erpnext", "page", "suivi_activite", "suivi_activite.js"), encoding="utf-8") as f:
            js = f.read()
        for attendu in ('data-lier="magasin"', "tache_magasin(a, recharger)", '".preparer_tache"', '".creer_tache"'):
            self.assertIn(attendu, js)


class TestCablage(unittest.TestCase):
    def test_les_trois_types_demandes(self):
        self.assertEqual(AT.TYPES_LIABLES, ("Formation", "Construction", "Tournée commerciale", "Prospection"))
        # « Autre » se crée depuis l'activité mais ne se propose pas au rattachement : il y en a trop (stock, etc.).
        self.assertEqual(set(AT.ICONES), set(AT.TYPES_LIABLES) | {AT.TYPE_MAGASIN})
        self.assertNotIn(AT.TYPE_MAGASIN, AT.TYPES_LIABLES)

    def test_le_champ_de_la_tache(self):
        with open(os.path.join(BASE, "customize_erpnext", "doctype", "tache_de_travail", "tache_de_travail.json"), encoding="utf-8") as f:
            j = json.load(f)
        champ = next(c for c in j["fields"] if c["fieldname"] == AT.CHAMP)
        self.assertEqual((champ["fieldtype"], champ["options"]), ("Link", AT.DOCTYPE_ACTIVITE))
        # Un employé qui ne lit pas l'activité doit pouvoir enregistrer sa tâche ; une copie de tâche ne garde pas le lien.
        self.assertEqual((champ.get("ignore_user_permissions"), champ.get("no_copy")), (1, 1))
        self.assertIn(AT.CHAMP, j["field_order"])
        types = next(c for c in j["fields"] if c["fieldname"] == "custom_type_dintervention")["options"].split("\n")
        self.assertTrue(set(AT.TYPES_LIABLES) <= set(types))

    def test_la_cloture_de_la_tache_ecrit_dans_l_activite(self):
        with open(os.path.join(BASE, "hooks.py"), encoding="utf-8") as f:
            self.assertIn('"customization_app.activite_taches.on_tache_update"', f.read())
        # jamais bloquant : la clôture d'une tâche ne dépend pas du Suivi d'activité
        source = inspect.getsource(AT.on_tache_update)
        self.assertIn("except Exception", source)
        self.assertIn("frappe.log_error", source)

    def test_seul_le_responsable_rattache(self):
        for f in (AT.rattachables, AT.rattacher, AT.detacher, AT.verifier_activite):
            self.assertIn("_responsable()", inspect.getsource(f), f.__name__)

    def test_une_activite_supprimee_libere_ses_taches(self):
        self.assertIn("AT.detacher_tout(name)", inspect.getsource(SA.supprimer))
        self.assertLess(inspect.getsource(SA.supprimer).index("detacher_tout"), inspect.getsource(SA.supprimer).index("delete_doc"))

    def test_la_formation_nait_rattachee(self):
        self.assertIn("activite", inspect.signature(F.demander).parameters)
        self.assertIn("AT.verifier_activite(activite)", inspect.getsource(F.demander))
        self.assertIn("AT.noter_appris(tache, nom, texte)", inspect.getsource(F.noter_appris))

    def test_l_ecran(self):
        with open(os.path.join(BASE, "customize_erpnext", "page", "suivi_activite", "suivi_activite.js"), encoding="utf-8") as f:
            js = f.read()
        for attendu in ("📅 Tâches du calendrier", 'data-lier="Formation"', 'data-lier="Construction"', 'data-lier="existante"',
                        "data-detacher", "a.peut_lier", "a.nb_taches", "activite: options.activite || null"):
            self.assertIn(attendu, js)
