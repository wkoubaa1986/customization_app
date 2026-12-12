"""Cas synthétiques du patch de reprise des cinq repères. Aucun accès réseau ou base."""
import json
import unittest
from unittest.mock import patch

import frappe
from cryptography.fernet import Fernet

from customization_app.patches import rectifier_cinq_reperes_maps_20261212 as reprise


class TestRepriseReperes(unittest.TestCase):
    def setUp(self):
        self.client = "Client fictif"
        self.a = frappe._dict(
            name="Adresse fictive", address_line1="Exemple", country="Tunisia", city="Tunis",
            disabled=0, custom_lien_google_map="https://maps.app.goo.gl/exemple",
            custom_latitude=36.8, custom_longitude=10.2, custom_secteur="Test",
            custom_geocode_statut="À vérifier", custom_geocode_source="texte google estimé",
            links=[frappe._dict(link_doctype="Customer", link_name=self.client)])
        self.a.custom_geocode_signature = reprise.geo.signature(self.a)
        self.centre = {"Test": (36.8, 10.2)}
        self.site = self.enterContext(patch.object(reprise, "frappe"))
        self.site.db.get_value.return_value = 0
        self.site.db.has_column.return_value = True
        self.site.get_all.return_value = [self.a, frappe._dict(name="Autre", custom_lien_google_map="autre")]
        self.site.get_doc.return_value = self.a
        self.enterContext(patch.object(reprise.tournee, "_centres_secteurs", return_value=self.centre))
        self.enterContext(patch.object(reprise, "REPERES", {}))
        self.preparer((36.815672, 10.18251))

    def preparer(self, point):
        cle = reprise._cle(self.a, self.client)
        donnees = dict(old=[self.a.custom_latitude, self.a.custom_longitude], point=point)
        reprise.REPERES[reprise._cible(self.a)] = Fernet(cle).encrypt(json.dumps(donnees).encode()).decode()

    def verifier_refus(self):
        self.assertEqual(reprise.appliquer(ecrire=True)["corrigees"], 0)
        self.site.db.set_value.assert_not_called()

    def test_simulation_sans_ecriture_et_seule_fiche_ciblee(self):
        self.assertEqual(reprise.appliquer(), dict(attendues=1, retrouvees=1, eligibles=1, corrigees=0))
        self.site.db.set_value.assert_not_called()
        self.site.get_doc.assert_called_once_with("Address", self.a.name, for_update=False)

    def test_point_fiable_sans_validation_humaine_et_sans_reecriture(self):
        self.assertEqual(reprise.appliquer(ecrire=True)["corrigees"], 1)
        self.site.get_doc.assert_called_once_with("Address", self.a.name, for_update=True)
        self.site.db.get_value.assert_called_once_with("Customer", self.client, "disabled", for_update=True)
        doctype, nom, valeurs = self.site.db.set_value.call_args.args
        self.assertEqual((doctype, nom), ("Address", self.a.name))
        self.assertEqual(set(valeurs), {"custom_latitude", "custom_longitude", "custom_geocode_source",
                                        *reprise.geo.CHAMPS_ETAT})
        self.a.update(valeurs)
        self.assertEqual(reprise.geo.position_memorisee(self.a), (36.815672, 10.18251))
        self.assertEqual(self.a.custom_geocode_statut, "Fiable")
        self.assertEqual(self.a.custom_geocode_source, "lien adresse")
        self.assertIsNone(self.a.custom_geocode_valide_par)
        self.assertIsNone(self.a.custom_geocode_expire_le)
        self.assertEqual(reprise.appliquer(ecrire=True)["corrigees"], 0)
        self.site.db.set_value.assert_called_once()

    def test_fiche_changee_entre_la_selection_et_le_verrou(self):
        for champ, valeur in (
                ("custom_lien_google_map", "autre lien"), ("address_line1", "Nouvelle rue"),
                ("disabled", 1), ("country", "France"), ("custom_secteur", "Nouveau"),
                ("custom_latitude", 36.82), ("custom_longitude", 10.21),
                ("custom_geocode_valide_par", "Employé"), ("custom_geocode_statut", "Validée"),
                ("custom_geocode_statut", "Fiable"), ("custom_geocode_source", "position validée"),
                ("custom_geocode_motif", "Adresse modifiée : position à vérifier.")):
            with self.subTest(champ=champ, valeur=valeur):
                modifiee = frappe._dict(self.a)
                modifiee[champ] = valeur
                modifiee.custom_geocode_signature = reprise.geo.signature(modifiee)
                self.centre["Nouveau"] = self.centre["Test"]
                self.site.get_doc.return_value = modifiee
                self.verifier_refus()

    def test_signature_perimee(self):
        self.a.custom_geocode_signature = "périmée"
        self.verifier_refus()

    def test_client_modifie_partage_ou_absent(self):
        for noms in ([], ["Autre"], [self.client, "Autre"]):
            with self.subTest(noms=noms):
                self.a.links = [frappe._dict(link_doctype="Customer", link_name=n) for n in noms]
                self.verifier_refus()

    def test_client_introuvable_ou_desactive(self):
        for etat in (None, 1):
            self.site.db.get_value.return_value = etat
            self.verifier_refus()

    def test_point_hors_pays_hors_secteur_ou_sur_grille(self):
        for point in [(0, 0), (33.4, 10.2), (1362 / 37, 10.2)]:
            with self.subTest(point=point):
                self.preparer(point)
                self.verifier_refus()

    def test_secteur_sans_centre(self):
        self.centre.clear()
        self.verifier_refus()

    def test_site_sans_champs(self):
        self.site.db.has_column.return_value = False
        self.verifier_refus()
        self.site.get_all.assert_not_called()
