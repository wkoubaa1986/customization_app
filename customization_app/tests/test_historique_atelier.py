"""Lecture de l'atelier dans l'historique client : tests purs, sans site ni mutation."""
import copy
import json
import unittest
from unittest.mock import patch

from customization_app import historique_atelier as A


def dossier(**champs):
    return {"name": "OSM-1", "client": "CLIENT-1", "statut": "Réceptionnée", **champs}


def tache(nom="T-REPARATION", **champs):
    return {"name": nom, "custom_client": "CLIENT-1", "machine_reparation": "OSM-1", "status": "Completed",
            "starts_on": "2026-12-01 09:00:00", **champs}


def commentaire(nom, date, texte):
    return {"name": nom, "reference_name": "OSM-1", "creation": date, "content": texte, "owner": "operatrice"}


def version(nom, date, changements):
    return {"name": nom, "docname": "OSM-1", "creation": date, "owner": "responsable",
            "data": json.dumps({"changed": changements})}


class TestJournalAtelier(unittest.TestCase):
    def test_reprise_et_cloture_ne_sont_pas_deux_arrivees_au_magasin(self):
        d = dossier(date_reception="2026-12-01 10:00:00", date_cloture_reception="2026-12-02 08:00:00",
                    tache_origine="T-ORIGINE")
        origine = tache("T-ORIGINE", machine_reparation=None, status="Cancelled", raison_annulation="Machine reprise à l'atelier")
        resultat = A.assembler([d], [origine])
        evenements = {e["type"]: e for e in resultat["evenements"]}
        self.assertIn("chez le client", evenements["prise_en_charge"]["titre"])
        self.assertEqual(evenements["prise_en_charge"]["date"], "2026-12-01 10:00:00")
        self.assertIn("ne donne pas l’heure exacte", evenements["reception_cloturee"]["texte"])
        self.assertEqual(resultat["taches"]["T-ORIGINE"][0]["role"], "origine")
        self.assertEqual(len(resultat["evenements"]), 2)  # La tâche n'est pas recréée dans le journal.
        self.assertNotIn("evenements", resultat["dossiers"][0])  # Le journal global seul sera paginé.

    def test_ancienne_reception_sans_origine_connue_reste_neutre(self):
        anciennes = [version("V1", "2026-12-02 11:00:00", [
            ["date_reception", "2026-11-30 09:00:00", "2026-12-02 11:00:00"]])]
        resultat = A.assembler([dossier(date_reception="2026-12-02 11:00:00", tache_origine="T-ORIGINE")], versions=anciennes)
        actuel, ancien = resultat["evenements"]
        self.assertEqual(actuel["titre"], "Reprise chez le client enregistrée")
        self.assertEqual(ancien["titre"], "Prise en charge enregistrée")
        self.assertEqual(ancien["date_source"], "version:date_reception")

    def test_date_reparation_courante_rattachee_a_une_seule_tache(self):
        d = dossier(date_reparee="2026-12-01 11:35:00", statut="Réparée")
        resultat = A.assembler([d], [tache(rapport_visite="Membrane contrôlée")])
        event = resultat["evenements"][0]
        self.assertEqual(event["type"], "reparation_terminee")
        self.assertEqual(event["titre"], "Dossier enregistré comme réparé")
        self.assertEqual(event["tache"], "T-REPARATION")
        self.assertEqual(event["date"], "2026-12-01 11:35:00")
        self.assertNotIn("Membrane", event["texte"])  # Le rapport reste sur l'intervention existante.
        plusieurs = A.assembler([d], [tache(), tache("T-2")])
        self.assertNotIn("tache", plusieurs["evenements"][0])

    def test_restitution_livraison_et_demontage_restent_distincts(self):
        d = dossier(statut="Rendue au client", date_rendue="2026-12-02 11:00:00", mode_restitution="Livraison",
                    tache_livraison="T-RETOUR")
        resultat = A.assembler([d], [tache("T-RETOUR", custom_type_dintervention="Entretien")])
        self.assertEqual(resultat["evenements"][0]["type"], "restitution")
        self.assertIn("livraison", resultat["evenements"][0]["titre"])
        self.assertEqual(resultat["evenements"][0]["tache"], "T-RETOUR")
        self.assertEqual(resultat["taches"]["T-RETOUR"][0]["role"], "livraison")
        detruit = dossier(statut="Rendue au client", date_rendue="2026-12-02 11:00:00", reglement_sortie="machine démontée",
                          tache_demontage="T-DEMONTAGE")
        resultat = A.assembler([detruit], [tache("T-DEMONTAGE")],
                              [commentaire("COM-1", "2026-12-02 11:00:00.500", "🧩 Machine démontée — tâche clôturée")])
        self.assertEqual(len(resultat["evenements"]), 1)
        self.assertEqual(resultat["evenements"][0]["type"], "demontage")
        self.assertEqual(resultat["evenements"][0]["tache"], "T-DEMONTAGE")
        self.assertEqual(resultat["dossiers"][0]["statut_libelle"], "Machine démontée")

    def test_sortie_sans_reparation_ne_devient_pas_une_reparation(self):
        d = dossier(statut="Rendue au client", sans_reparation=1, motif_sortie="Devis refusé",
                    date_rendue="2026-12-02 11:00:00")
        resultat = A.assembler([d], commentaires=[commentaire("C1", "2026-12-02 10:59:59.900", "↪️ Sortie sans réparation — Devis refusé")])
        self.assertEqual([e["type"] for e in resultat["evenements"]], ["sortie_sans_reparation"])
        self.assertNotIn("tache", resultat["evenements"][0])

    def test_derogations_superviseur_ne_doublent_pas_les_jalons(self):
        d = dossier(statut="Rendue au client", mode_restitution="Retrait au magasin",
                    date_cloture_reception="2026-12-01 10:00:00", date_rendue="2026-12-02 11:00:00")
        commentaires = [commentaire("C1", "2026-12-01 10:00:00.500", "🔓 Réception clôturée sans photo post-it par Salma (code superviseur)."),
                        commentaire("C2", "2026-12-02 11:00:00.500", "🔓 Rendue au client par Salma (code superviseur)")]
        resultat = A.assembler([d], commentaires=commentaires)
        self.assertEqual(len(resultat["evenements"]), 2)
        self.assertEqual({e["type"] for e in resultat["evenements"]}, {"restitution", "reception_cloturee"})
        self.assertTrue(all(e["date_source"] == "commentaire" for e in resultat["evenements"]))
        self.assertEqual(resultat["evenements"][0]["titre"], "Retrait au magasin enregistré")

    def test_planifications_annulations_et_presence_ne_deviennent_pas_des_reparations(self):
        cas = [("📅 Technicien affecté — Karim, le 2026-12-05", "Réparation planifiée", "journal"),
               ("🗑️ Affectation retirée — Karim", "Affectation retirée", "journal"),
               ("📍 Toujours au magasin — confirmé par Salma", "Présence au magasin confirmée", "suivi"),
               ("🧩 Démontage planifié — Karim", "Démontage planifié", "journal"),
               ("↩️ Démontage annulé par Salma", "Démontage annulé", "journal")]
        for texte, titre, typ in cas:
            with self.subTest(texte=texte):
                resultat = A.assembler([dossier()], commentaires=[commentaire("C1", "2026-12-01 10:00:00", texte)])
                event = resultat["evenements"][0]
                self.assertEqual(event["titre"], titre)
                self.assertEqual(event["type"], typ)
                self.assertNotIn("tache", event)

    def test_sms_et_suivi_ont_une_seule_ligne_malgre_champs_resumes(self):
        d = dossier(sms_pret_le="2026-12-02 10:00:00", commentaire_suivi="Viendra vendredi",
                    commentaire_suivi_le="2026-12-02 11:00:00", commentaire_suivi_par="Salma")
        commentaires = [commentaire("SMS1", "2026-12-02 10:00:00.100", "📲 SMS « prête » SIMULÉ (dev) : prête"),
                        commentaire("SMS2", "2026-12-02 10:00:02.100", "📲 SMS « rappel » envoyé : prête"),
                        commentaire("S1", "2026-12-02 11:00:00.300", "💬 Suivi — Viendra vendredi")]
        resultat = A.assembler([d], commentaires=commentaires)
        self.assertEqual(len(resultat["evenements"]), 3)  # Les deux vrais SMS restent distincts.
        self.assertTrue(all(e["date_source"] == "commentaire" for e in resultat["evenements"]))
        self.assertIn("SMS simulé", [e["titre"] for e in resultat["evenements"]])

    def test_reouverture_conserve_ancienne_sortie_et_date_reception_effacee(self):
        d = dossier(statut="Réception en cours", date_rendue=None, date_cloture_reception=None)
        versions = [version("V1", "2026-12-02 11:00:00", [
            ["statut", "Rendue au client", "Réceptionnée"], ["date_rendue", "2026-12-01 15:00:00", None],
            ["mode_restitution", "Retrait au magasin", None]]),
            version("V2", "2026-12-03 09:00:00", [["statut", "Réceptionnée", "Réception en cours"],
                ["date_cloture_reception", "2026-11-30 10:00:00", None]])]
        resultat = A.assembler([d], commentaires=[commentaire("C1", "2026-12-02 11:00:01", "↩️ Sortie annulée par Salma")], versions=versions)
        self.assertEqual(len([e for e in resultat["evenements"] if e["type"] == "reouverture"]), 2)
        sortie = next(e for e in resultat["evenements"] if e["type"] == "restitution")
        self.assertEqual(sortie["date"], "2026-12-01 15:00:00")
        self.assertIn("Retrait au magasin", sortie["titre"])
        self.assertNotIn("tache", sortie)
        cloture = next(e for e in resultat["evenements"] if e["type"] == "reception_cloturee")
        self.assertEqual(cloture["date"], "2026-11-30 10:00:00")
        self.assertEqual(resultat["dossiers"][0]["date_rendue"], "")

    def test_pas_de_date_inventee_depuis_modified_et_photos_dedoublonnees(self):
        d = dossier(modified="2026-12-04 18:00:00", photo_arrivee="/files/arrivee.jpg", photo_post_it="/files/post-it.jpg")
        t = tache(liste_photos_avant='📁 "/files/arrivee.jpg"\n/private/files/piece.jpg\njavascript:alert(1)',
                  liste_photos_apres="/files/reparee.jpg")
        initial = copy.deepcopy((d, t))
        resultat = A.assembler([d], [t])
        self.assertEqual(resultat["evenements"], [])
        photos = resultat["dossiers"][0]["photos"]
        self.assertEqual(len(photos), 4)
        self.assertNotIn("javascript:alert(1)", [p["url"] for p in photos])
        self.assertEqual((d, t), initial)


class TestPermissionsAtelier(unittest.TestCase):
    def test_refus_lecture_client_ou_atelier_ne_lit_aucun_dossier(self):
        for refus in ("Customer", A.DOCTYPE):
            with self.subTest(refus=refus), \
                    patch.object(A.frappe, "has_permission", side_effect=lambda dt, **kw: dt != refus), \
                    patch.object(A.frappe, "get_list") as lire, patch.object(A.frappe, "get_all") as lire_traces:
                resultat = A.get_atelier("CLIENT-1")
            self.assertFalse(resultat["autorise"])
            self.assertEqual(resultat["dossiers"], [])
            lire.assert_not_called()
            lire_traces.assert_not_called()

    def test_permissions_document_et_client_filtrent_aussi_taches_et_traces(self):
        dossiers = [dossier(), dossier(name="INTERDIT"), dossier(name="AUTRE", client="CLIENT-2")]
        taches = [tache(), tache("T-INTERDITE"), tache("T-AUTRE", custom_client="CLIENT-2")]
        permission = lambda dt, **kw: kw.get("doc") not in ("INTERDIT", "T-INTERDITE")
        with patch.object(A.frappe, "has_permission", side_effect=permission), \
                patch.object(A.frappe, "get_list", side_effect=[dossiers, taches]) as lire, \
                patch.object(A.frappe, "get_all", return_value=[]) as lire_traces:
            resultat = A.get_atelier("CLIENT-1")
        self.assertTrue(resultat["autorise"])
        self.assertEqual([d["name"] for d in resultat["dossiers"]], ["OSM-1"])
        self.assertEqual(set(resultat["taches"]), {"T-REPARATION"})
        self.assertEqual(lire.call_args_list[0].kwargs["filters"], {"client": "CLIENT-1"})
        self.assertEqual(lire.call_args_list[1].kwargs["filters"], {"custom_client": "CLIENT-1"})
        for appel in lire_traces.call_args_list:
            filtres = appel.kwargs["filters"]
            self.assertEqual(filtres.get("reference_name") or filtres.get("docname"), ["in", ["OSM-1"]])

    def test_sans_permission_tache_garde_dossier_sans_photos_de_tache(self):
        with patch.object(A.frappe, "has_permission", side_effect=lambda dt, **kw: dt != A.TACHE), \
                patch.object(A.frappe, "get_list", return_value=[dossier(tache_origine="T-ORIGINE")]) as lire, \
                patch.object(A.frappe, "get_all", return_value=[]):
            resultat = A.get_atelier("CLIENT-1")
        self.assertEqual(lire.call_count, 1)
        self.assertEqual(resultat["taches"], {})
        self.assertEqual(resultat["dossiers"][0]["taches"], [])


if __name__ == "__main__":
    unittest.main()
