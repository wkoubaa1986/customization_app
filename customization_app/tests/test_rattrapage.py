"""Liste Appels Rattrapage — client injoignable (05/10/2026) : le 1er appel sans réponse le laisse dans la
liste, le 2e l'en sort. Le rapport lui-même (son SQL en base) est exécuté avant / après chaque geste."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from customization_app import api

CLIENT = "ESSAI RATTRAPAGE"
AUTRE = "ESSAI RATTRAPAGE 2"


class TestAppelSansReponse(unittest.TestCase):
    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("rattrapage")
        hier = frappe.utils.add_days(frappe.utils.nowdate(), -1)
        avant = frappe.utils.add_days(frappe.utils.nowdate(), -8)
        self.t1 = self._tache("ESSAI-RATT-1", CLIENT, f"{avant} 10:00:00")
        self.t2 = self._tache("ESSAI-RATT-2", CLIENT, f"{hier} 10:00:00")     # 2e rendez-vous manqué du même client
        self.t3 = self._tache("ESSAI-RATT-3", AUTRE, f"{hier} 11:00:00")

    def tearDown(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="rattrapage")

    def _rattrapee(self, tache, raison):
        """marquer_tache_rattrapee COMMITE (appel direct du navigateur) : neutralisé, sinon le savepoint du test saute."""
        with patch("frappe.db.commit"):
            api.marquer_tache_rattrapee(tache, raison)

    def _tache(self, name, client, starts_on):
        import frappe
        frappe.get_doc({"doctype": "Tache de travail", "name": name, "custom_client": client, "nom_client": client,
                        "subject": "Entretien osmoseur", "custom_type_dintervention": "Entretien",
                        "status": "Cancelled", "raison_annulation": "Client non joignable", "starts_on": starts_on}).db_insert()
        return name

    def _liste(self) -> dict:
        import frappe
        _colonnes, lignes = frappe.get_doc("Report", "Liste Appels Rattrapage").execute_script_report({})[:2]
        return {r["name"]: r for r in lignes if r["name"].startswith("ESSAI-RATT-")}

    def test_premier_appel_reste_deuxieme_sort(self):
        import frappe
        self.assertEqual(set(self._liste()), {self.t1, self.t2, self.t3})
        r = api.appel_sans_reponse([self.t1, self.t2])                       # les deux cartes du client
        self.assertEqual((r["recontacte"], r["sort"]), (api.RECONTACTE_1ER_APPEL, False))
        liste = self._liste()
        self.assertEqual(set(liste), {self.t1, self.t2, self.t3})              # toujours dans la liste
        self.assertEqual(liste[self.t1]["recontacte"], api.RECONTACTE_1ER_APPEL)
        self.assertTrue(liste[self.t1]["recontacte_le"])
        self.assertEqual(liste[self.t1]["recontacte_par"], frappe.utils.get_fullname("Administrator"))
        self.assertTrue(frappe.db.exists("Comment", {"reference_name": self.t1, "content": ["like", "%1er appel sans réponse%"]}))

        r = api.appel_sans_reponse([self.t1, self.t2])
        self.assertEqual((r["recontacte"], r["sort"]), (api.RECONTACTE_2E_APPEL, True))
        self.assertEqual(set(self._liste()), {self.t3})                        # le client sort, l'autre reste
        self.assertEqual(frappe.db.get_value("Tache de travail", self.t2, "recontacte"), api.RECONTACTE_2E_APPEL)

    def test_rendez_vous_repris_apres_un_premier_appel(self):
        import frappe
        api.appel_sans_reponse([self.t3])
        self._rattrapee(self.t3, "planifié")                       # au 2e appel, il a répondu
        self.assertNotIn(self.t3, self._liste())
        self.assertEqual(frappe.db.get_value("Tache de travail", self.t3, ["recontacte", "recontacte_par"]),
                         ("planifié", "Administrator"))

    def test_refus(self):
        import frappe
        with self.assertRaises(frappe.ValidationError):
            api.appel_sans_reponse([self.t1, self.t3])                         # deux clients à la fois
        self._rattrapee(self.t3, "Investigué")
        with self.assertRaises(frappe.ValidationError):
            api.appel_sans_reponse([self.t3])                                  # déjà sortie de la liste
        with self.assertRaises(frappe.ValidationError):
            api.appel_sans_reponse([])
        self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func.get(api.appel_sans_reponse), ["POST"])

    def test_sans_droit_d_ecriture(self):
        import frappe
        sans_droit = next((u for u in frappe.get_all("User", filters={"enabled": 1, "user_type": "System User",
                                                                      "name": ["not in", ["Administrator", "Guest"]]}, pluck="name")
                           if not frappe.has_permission("Tache de travail", "write", user=u)), None)
        if not sans_droit:
            self.skipTest("tous les utilisateurs peuvent modifier les tâches")
        frappe.set_user(sans_droit)
        with self.assertRaises(frappe.PermissionError):
            api.appel_sans_reponse([self.t1])


class TestAutreReponse(TestAppelSansReponse):
    """« ✍️ Autre réponse » (ex-« Investiguer », refonte des cartes du 05/12/2026) : le client sort de la liste et le
    rapport déjà écrit sur la tâche est gardé."""

    # Les essais de la classe mère ne sont pas rejoués ici.
    test_premier_appel_reste_deuxieme_sort = test_rendez_vous_repris_apres_un_premier_appel = None
    test_refus = test_sans_droit_d_ecriture = None

    def test_la_note_s_ajoute_au_rapport_et_le_client_sort(self):
        import frappe
        frappe.db.set_value("Tache de travail", self.t1, {"rapport_visite": "Client absent, portail fermé",
                                                          "custom_choix_du_staff": frappe.db.get_value("Employee", {}, "name")},
                            update_modified=False)
        with patch("frappe.db.commit"):
            self.assertTrue(api.save_investigation_note(self.t1, "Il rappellera en janvier"))
        rapport, recontacte = frappe.db.get_value("Tache de travail", self.t1, ["rapport_visite", "recontacte"])
        self.assertEqual(recontacte, "Investigué")
        self.assertTrue(rapport.startswith("Client absent, portail fermé\n— Rattrapage ("), rapport)
        self.assertTrue(rapport.endswith(") : Il rappellera en janvier"), rapport)
        self.assertEqual(set(self._liste()), {self.t2, self.t3})

    def test_la_carte_recoit_l_adresse_et_le_technicien(self):
        import frappe
        frappe.db.set_value("Tache de travail", self.t3, {"details_adresse": "Secteur: Secteur 2\n3 rue des Essais, Ariana",
                                                          "custom_employé": "Technicien Essai"}, update_modified=False)
        ligne = self._liste()[self.t3]
        self.assertEqual(ligne["details_adresse"], "Secteur: Secteur 2\n3 rue des Essais, Ariana")
        self.assertEqual(ligne["technicien"], "Technicien Essai")


class TestDernierPassage(TestAppelSansReponse):
    """« ✅ Dernier passage » (05/12/2026, cas Marwen Mokhtar : deux appareils à deux adresses, l'un fait la veille du
    rendez-vous manqué de l'autre) : la carte dit qu'on vient de passer chez le client, et si c'était à la même adresse."""

    test_premier_appel_reste_deuxieme_sort = test_rendez_vous_repris_apres_un_premier_appel = None
    test_refus = test_sans_droit_d_ecriture = None

    def _fait(self, jours_avant, adresse_fiche="", adresse="", type_="Entretien"):
        """Une intervention TERMINÉE chez AUTRE, `jours_avant` jours avant son rendez-vous manqué (t3, hier 11:00)."""
        import frappe
        jour = frappe.utils.add_days(frappe.utils.nowdate(), -1 - jours_avant)
        frappe.get_doc({"doctype": "Tache de travail", "name": "ESSAI-RATT-FAIT-%d" % jours_avant, "custom_client": AUTRE,
                        "nom_client": AUTRE, "subject": "Fait", "custom_type_dintervention": type_, "status": "Completed",
                        "starts_on": f"{jour} 09:00:00", "select_address": adresse_fiche, "details_adresse": adresse,
                        "custom_employé": "Technicien Essai"}).db_insert()
        return "ESSAI-RATT-FAIT-%d" % jours_avant

    def _manque(self, adresse_fiche="", adresse=""):
        import frappe
        frappe.db.set_value("Tache de travail", self.t3, {"select_address": adresse_fiche, "details_adresse": adresse},
                            update_modified=False)

    def test_sans_passage_recent_rien(self):
        self._fait(31)                                           # trop ancien : il n'explique rien
        ligne = self._liste()[self.t3]
        self.assertFalse(ligne.get("dernier_tache"))

    def test_autre_adresse(self):
        self._manque("ESSAI-ADR-CENTRE", "083 av. des Essais, Tunis")
        self._fait(9, "ESSAI-ADR-CENTRE", "083 av. des Essais, Tunis")
        fait = self._fait(1, "ESSAI-ADR-AIN", "résidence des Essais, Ain Zaghouan", type_="Réparation")
        ligne = self._liste()[self.t3]
        self.assertEqual(ligne["dernier_tache"], fait)           # le plus récent, pas celui d'il y a 9 jours
        self.assertEqual(ligne["dernier_type"], "Réparation")
        self.assertEqual(ligne["dernier_technicien"], "Technicien Essai")
        self.assertEqual(ligne["dernier_adresse"], "résidence des Essais, Ain Zaghouan")
        self.assertEqual(ligne["dernier_meme_adresse"], 0)
        self.assertEqual(str(ligne["dernier_le"])[11:16], "09:00")

    def test_meme_adresse_par_la_fiche(self):
        self._manque("ESSAI-ADR-CENTRE", "083 av. des Essais, Tunis")
        self._fait(0, "ESSAI-ADR-CENTRE", "083 av. des Essais, Tunis, Tunisia")   # le même jour, deux heures avant
        self.assertEqual(self._liste()[self.t3]["dernier_meme_adresse"], 1)

    def test_sans_fiche_adresse_le_texte_decide(self):
        self._manque("", "083 Av. des Essais,  Tunis")
        self._fait(2, "", "083 av. des essais, tunis")
        self.assertEqual(self._liste()[self.t3]["dernier_meme_adresse"], 1)

    def test_sans_fiche_adresse_textes_differents(self):
        self._manque("", "083 av. des Essais, Tunis")
        self._fait(2, "ESSAI-ADR-AIN", "résidence des Essais, Ain Zaghouan")
        self.assertEqual(self._liste()[self.t3]["dernier_meme_adresse"], 0)

    def test_un_autre_client_ne_compte_pas(self):
        self._fait(1)                                            # chez AUTRE : rien pour CLIENT
        self.assertFalse(self._liste()[self.t2].get("dernier_tache"))


class TestNoteApresRapport(unittest.TestCase):
    def test_rapport_vide_la_note_seule(self):
        self.assertEqual(api.note_apres_rapport(None, " Ne veut plus ", "Salma", "2026-12-05"), "Ne veut plus")
        self.assertEqual(api.note_apres_rapport("  ", "Ne veut plus", "Salma", "2026-12-05"), "Ne veut plus")

    def test_rapport_garde_note_a_la_suite(self):
        self.assertEqual(api.note_apres_rapport("Client absent", "Ne veut plus", "Salma Ben Saïd", "2026-12-05"),
                         "Client absent\n— Rattrapage (Salma Ben Saïd, 05/12/2026) : Ne veut plus")

    def test_meme_note_ou_note_vide(self):
        self.assertEqual(api.note_apres_rapport("Ne veut plus", "Ne veut plus", "Salma", "2026-12-05"), "Ne veut plus")
        self.assertEqual(api.note_apres_rapport("Client absent", "", "Salma", "2026-12-05"), "Client absent")
