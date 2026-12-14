"""Contrat public du centre et amorçage explicite, sans site Frappe."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe import _dict

from customization_app import centre_information as ci
from customization_app.customize_erpnext.doctype.centre_information.centre_information import CentreInformation
from customization_app.patches import centre_information as amorce


def centre_vide():
    return _dict(contacts=[], paiements=[], retours=[], horaires=[], note_horaires=None)


class TestCentreInformation(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "local", _dict(flags=_dict(in_test=False))))
        self.centre = centre_vide()
        self.centre.contacts = [_dict(service="Atelier", employe="E-FICTIF", whatsapp=1, afficher_prenom=0)]
        self.employes = {"E-FICTIF": _dict(first_name="Exemple", employee_name="Nom complet", cell_number="20 000 001")}
        self.site = {"version": 3, "currency": "TND", "contact": {"phone": "20000001"}}

    def paquet(self):
        return ci.assembler(self.site, self.centre, self.employes, [])

    def test_numero_dans_la_fiche_et_prenom_facultatif(self):
        self.assertEqual(self.paquet()["contacts"], [{"service": "Atelier", "telephone": "20000001", "whatsapp": True}])
        self.centre.contacts[0].afficher_prenom = 1
        self.employes["E-FICTIF"].cell_number = "+216 20 000 002"
        c, = self.paquet()["contacts"]
        self.assertEqual(c, dict(service="Atelier", telephone="20000002", whatsapp=True, prenom="Exemple"))
        self.employes.clear()
        self.assertEqual(self.paquet()["contacts"], [dict(service="Atelier", telephone=None, whatsapp=False)])

    def test_numero_personnel_exclu_des_contacts_du_site_et_du_texte_libre(self):
        for tel in ("98511119", "+216 98 511 119", "00216-98.511.119", "(216) 98 511 119", "98_511_119"):
            with self.subTest(tel=tel):
                self.employes["E-FICTIF"].cell_number = tel
                self.centre.contacts[0].afficher_prenom = 1
                self.site["contact"] = dict(phone=tel, whatsapp=tel, pro=dict(phone=tel, whatsapp=tel))
                self.site["map_note"] = "Appeler le " + tel
                self.centre.note_horaires = "WhatsApp " + tel
                origine = deepcopy(self.site)
                paquet = self.paquet()
                self.assertEqual(paquet["contacts"], [dict(service="Atelier", telephone=None, whatsapp=False)])
                self.assertNotIn(tel, json.dumps(paquet, ensure_ascii=False))
                self.assertEqual(paquet["site"]["contact"]["pro"]["phone"], None)
                self.assertEqual(self.site, origine)

    def test_blocs_vides_et_version_du_contenu(self):
        initial = self.paquet()
        self.assertEqual(initial["site"], self.site)
        for cle in ("paiements", "retours", "garanties"):
            self.assertEqual(initial[cle], [])
        self.assertEqual(initial["horaires"], dict(plages=[], note=None))
        self.assertEqual(initial["version"], self.paquet()["version"])
        for champ, changement in ((self.site, {"version": 5}), (self.centre, {"note_horaires": "Sur rendez-vous"}),
                                  (self.employes["E-FICTIF"], {"cell_number": "20000003"})):
            with self.subTest(changement=changement), patch.dict(champ, changement):
                self.assertNotEqual(self.paquet()["version"], initial["version"])

    def test_seules_les_regles_actives_et_les_valeurs_saisies_sortent(self):
        self.centre.paiements = [_dict(actif=0, moyen="Inactif"),
                                 _dict(actif=1, moyen="Exemple", public_concerne="Pros", conditions="Condition test")]
        self.centre.retours = [_dict(actif=0), _dict(actif=1, portee="Article", article="A", delai_jours=12)]
        self.centre.horaires = [_dict(jour="Mardi", ouverture=timedelta(hours=9), fermeture="13:30")]
        p = self.paquet()
        self.assertEqual(p["paiements"], [dict(moyen="Exemple", public_concerne="Pros", conditions="Condition test")])
        self.assertEqual(p["retours"], [dict(portee="Article", article="A", groupe=None, delai_jours=12,
                                              conditions=None, frais=None)])
        self.assertEqual(p["horaires"]["plages"], [dict(jour="Mardi", ouverture="09:00:00", fermeture="13:30:00")])

    def test_get_reserve_aux_lecteurs_et_controle_avant_lecture(self):
        self.assertIn(ci.contenu, frappe.whitelisted)
        self.assertNotIn(ci.contenu, frappe.guest_methods)
        self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[ci.contenu], ["GET"])
        for user, roles, permis in (("Guest", [ci.ROLE], False), ("autre", ["All"], False),
                                    ("lecteur", [ci.ROLE], True), ("gestion", ["System Manager"], True)):
            with self.subTest(user=user), patch.object(frappe, "session", _dict(user=user)), \
                    patch.object(frappe, "get_roles", return_value=roles), \
                    patch.object(frappe, "throw", side_effect=frappe.PermissionError), \
                    patch.object(frappe, "get_single", return_value=centre_vide()) as single, \
                    patch.object(ci.garanties, "actives", return_value=[]), \
                    patch.object(ci.frais_livraison, "contenu_site", return_value=self.site):
                if permis:
                    self.assertEqual(ci.contenu()["site"], self.site)
                else:
                    with self.assertRaises(frappe.PermissionError):
                        ci.contenu()
                    single.assert_not_called()

    def test_appel_article_empreinte_et_resolution(self):
        regle = dict(cible_type="Item", cible="A", duree_mois=6, exclusions="Exemple")
        resolution = dict(article="A", statut="renseigné", garantie=regle)
        with patch.object(frappe, "session", _dict(user="lecteur")), patch.object(frappe, "get_roles", return_value=[ci.ROLE]), \
                patch.object(frappe, "get_single", return_value=self.centre), \
                patch.object(frappe, "get_all", return_value=[]) as employes, \
                patch.object(ci.garanties, "actives", return_value=[regle]), \
                patch.object(ci.garanties, "pour_article", return_value=resolution) as chercher, \
                patch.object(ci.frais_livraison, "contenu_site", return_value=self.site):
            p = ci.contenu("A")
            chercher.assert_called_once_with("A", [regle])
            self.assertEqual(employes.call_args.kwargs["filters"]["status"], "Active")
            self.assertEqual(p["garantie_article"], resolution)
            self.assertEqual(p["garanties"], [dict(cible_type="Item", cible="A", duree_mois=6, empreinte=ci.digest(regle))])
            generale = ci.contenu()["version"]
            regle["exclusions"] = "Autre texte"
            self.assertNotEqual(ci.contenu()["version"], generale)
            self.assertNotEqual(ci.contenu()["version"], p["version"])

    def test_controle_portee_retour_et_service_unique(self):
        retour = _dict(portee="Groupe d’articles", article="Ancien", groupe="G")
        retour.set = retour.__setitem__
        centre = _dict(contacts=[], retours=[retour])
        CentreInformation.validate(centre)
        self.assertIsNone(retour.article)
        with patch.object(frappe, "throw", side_effect=ValueError):
            retour.groupe = None
            with self.assertRaises(ValueError):
                CentreInformation.validate(centre)
            centre.contacts = [_dict(service="SAV"), _dict(service=" sav ")]
            centre.retours.clear()
            with self.assertRaises(ValueError):
                CentreInformation.validate(centre)


class TestAmorcage(unittest.TestCase):
    def setUp(self):
        self.rdv = _dict(tel_support="25 511 119", whatsapp="00216 25 511 119")
        self.employes = [_dict(name="E1", cell_number="+216 25 511 119"), _dict(name="E2", cell_number="98511119")]
        self.commercial = dict(employe="E3", telephone="51511918")

    def affectations(self):
        with patch.object(frappe, "get_single", return_value=self.rdv), \
                patch.object(frappe, "get_all", return_value=self.employes), \
                patch.object(amorce, "responsable", return_value=self.commercial):
            return amorce.affectations()

    def test_deux_affectations_validees_uniquement(self):
        self.assertEqual(self.affectations(), {amorce.PLANIFICATION: dict(employe="E1", whatsapp=1),
                                               amorce.COMMERCIAL: dict(employe="E3", whatsapp=1)})
        self.employes.append(_dict(name="E4", cell_number="25511119"))
        self.commercial["telephone"] = "20000001"
        self.assertEqual(self.affectations(), {})
        self.employes.pop()
        self.rdv.tel_support = self.rdv.whatsapp = "98511119"
        self.assertEqual(self.affectations(), {})

    def test_patch_rejouable_et_choix_manuel_preserve(self):
        centre = Mock(contacts=[_dict(service=amorce.COMMERCIAL, employe=None)])
        centre.append.side_effect = lambda table, row: centre.contacts.append(_dict(row))
        db, role = Mock(), Mock()
        db.exists.side_effect = (False, True)
        with patch.object(frappe, "db", db), patch.object(frappe, "get_single", return_value=centre), \
                patch.object(frappe, "get_doc", return_value=role) as nouveau, \
                patch.object(amorce, "affectations", return_value=self.affectations()):
            amorce.execute()
            amorce.execute()
        nouveau.assert_called_once_with(dict(doctype="Role", role_name=ci.ROLE, desk_access=0, is_custom=1))
        role.insert.assert_called_once()
        centre.save.assert_called_once()
        self.assertEqual(len(centre.contacts), 5)
        for r in centre.contacts:
            self.assertEqual(r.get("employe"), "E1" if r.service == amorce.PLANIFICATION else None)
            self.assertNotIn("telephone", r)
            self.assertFalse(r.get("afficher_prenom"))

    def test_schema_reference_les_quatre_tables_sans_donnees_metier_par_defaut(self):
        base = Path(__file__).resolve().parents[1] / "customize_erpnext" / "doctype"
        def schema(nom):
            cle = nom.lower().replace(" ", "_")
            return json.loads((base / cle / (cle + ".json")).read_text())
        centre = schema(ci.CENTRE)
        enfants = [f["options"] for f in centre["fields"] if f["fieldtype"] == "Table"]
        self.assertEqual(len(enfants), 4)
        for nom in enfants:
            enfant = schema(nom)
            self.assertEqual(enfant["istable"], 1)
            self.assertFalse(any(f.get("default") for f in enfant["fields"]))
        self.assertEqual(centre["permissions"], [dict(role="System Manager", read=1, write=1)])
