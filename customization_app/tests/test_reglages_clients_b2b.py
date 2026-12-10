"""Réglages groupés : permissions, concurrence et sauvegardes natives simulées."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from customization_app import reglages_clients_b2b as R


class MetaMemoire:
    def __init__(self):
        self.champs = {nom: frappe._dict(fieldname=nom, label=R.LIBELLES[cle], permlevel=0,
                                         read_only=0, is_virtual=0) for cle, nom in R.CHAMPS.items()}
        self.champs["default_price_list"] = frappe._dict(label="Liste de prix par défaut")
        self.champs["contacts"] = frappe._dict(fieldname="contacts", label="Contacts")

    def get_field(self, nom):
        return self.champs.get(nom)

    def get_table_fields(self):
        return [self.champs["contacts"]]


class LigneMemoire(frappe._dict):
    def get_valid_dict(self, **kwargs):
        return dict(self)


class ClientMemoire(frappe._dict):
    def __init__(self, suite, nom):
        super().__init__(deepcopy(suite.donnees[nom]))
        self.suite = suite
        self.meta = suite.meta
        self.flags = frappe._dict()
        self.contacts = [LigneMemoire(x) for x in self.contacts]

    def check_permission(self, action):
        if (self.name, action) in self.suite.refus:
            raise frappe.PermissionError(action)

    def has_permlevel_access_to(self, champ, df=None, permission_type="read"):
        return (self.name, champ, permission_type) not in self.suite.refus_champs

    def get_valid_dict(self, **kwargs):
        return {k: v for k, v in self.items() if k not in ("suite", "meta", "flags", "contacts")}

    def set(self, cle, valeur):
        self[cle] = valeur

    def save(self):
        self.suite.assertEqual(self.flags.notifications, [])
        self.suite.assertTrue(frappe.flags.mute_emails)
        self.suite.saves.append(self.name)
        if self.suite.hook:
            self.suite.hook(self)
        self.modified = "2026-12-10 15:00:00"
        self.modified_by = "gestion@example.test"
        self.suite.donnees[self.name] = deepcopy(self.get_valid_dict())
        self.suite.donnees[self.name]["contacts"] = [dict(x) for x in self.contacts]
        self.suite.versions_natives.append(self.name)
        return self

    def add_comment(self, genre, texte):
        if self.suite.erreur_commentaire == self.name:
            raise RuntimeError("Commentaire indisponible")
        self.suite.commentaires.append((self.name, genre, texte))


class TestReglagesClientsB2B(TestCase):
    def setUp(self):
        self.meta = MetaMemoire()
        self.donnees = {nom: dict(name=nom, customer_group="Compte Pro", modified="2026-12-10 10:00:00",
            modified_by="ancien@example.test", default_price_list="Compte Pro", contacts=[],
            **{R.CHAMPS["facture_mensuelle"]: "Non", R.CHAMPS["acces_b2b"]: 0}) for nom in ("A", "B")}
        self.refus, self.refus_champs = set(), set()
        self.saves, self.commentaires, self.versions_natives, self.lectures = [], [], [], []
        self.hook, self.erreur_commentaire = None, None
        self.config = frappe._dict(accords_paiement=[], politique_paiement=[])
        self.db = MagicMock()
        self.db.sql.return_value = []
        self.db.savepoint.side_effect = self.point
        self.db.rollback.side_effect = self.rollback
        self.enterContext(patch.object(frappe, "db", self.db))
        anciens_flags = getattr(frappe.local, "flags", None)
        def restaurer_flags():
            if anciens_flags is not None:
                frappe.local.flags = anciens_flags
            else:
                try:
                    del frappe.local.flags
                except AttributeError:
                    pass
        self.addCleanup(restaurer_flags)
        frappe.local.flags = frappe._dict(in_test=False)
        self.enterContext(patch.object(frappe, "flags", frappe._dict(mute_emails=False, _plafonds_b2b_lignes=["ancien"])))
        self.roles = self.enterContext(patch.object(frappe, "get_roles", return_value=["Responsable B2B"]))
        self.enterContext(patch.object(frappe, "throw", side_effect=self.throw))
        self.enterContext(patch.object(frappe, "get_doc", side_effect=self.doc))
        self.liste = self.enterContext(patch.object(frappe, "get_list", side_effect=lambda dt, **kw:
            [n for n in kw["filters"]["name"][1] if self.donnees[n]["customer_group"] in R.GROUPES_B2B]))
        self.enterContext(patch.object(frappe, "has_permission", side_effect=lambda dt, ptype, doc:
                                     (doc.name, ptype) not in self.refus))
        self.enterContext(patch.object(frappe, "generate_hash", return_value="TEST"))
        self.cache = self.enterContext(patch.object(frappe, "clear_document_cache"))
        self.enterContext(patch.object(R, "nowdate", return_value="2026-12-10"))

    def throw(self, message, exception=frappe.ValidationError, **kwargs):
        raise exception(message)

    def doc(self, dt, nom=None, **kwargs):
        self.lectures.append((dt, nom, kwargs))
        if dt == "Config Prime":
            return self.config
        self.assertEqual(dt, "Customer")
        return ClientMemoire(self, nom)

    def point(self, nom):
        self.avant = deepcopy((self.donnees, self.commentaires, self.versions_natives))

    def rollback(self, **kwargs):
        self.donnees, self.commentaires, self.versions_natives = deepcopy(self.avant)

    def enregistrer(self, valeurs=None, clients=None, versions=None):
        clients = clients or ["B", "A"]
        versions = versions if versions is not None else {n: self.donnees[n]["modified"] for n in clients}
        return R.enregistrer(clients, valeurs or {"acces_b2b": True}, versions)

    def rendre_mensuel(self, nom="A"):
        self.donnees[nom][R.CHAMPS["facture_mensuelle"]] = "Oui"

    def test_lecture_valeurs_et_droits_sans_mutation(self):
        out = R.lecture_clients(["A", "B"])
        self.assertFalse(out["A"]["facture_mensuelle"])
        self.assertFalse(out["A"]["acces_b2b"])
        self.assertTrue(out["A"]["peut_modifier_facturation"])
        self.assertTrue(out["A"]["peut_modifier_acces"])
        self.assertEqual(out["A"]["client_modifie_le"], self.donnees["A"]["modified"])
        self.db.savepoint.assert_not_called()

    def test_lecture_sans_role_b2b_ne_bloque_pas_plafond_du_vendeur(self):
        self.roles.return_value = ["Sales User"]
        out = R.lecture_clients(["A"])["A"]
        self.assertIsNone(out["facture_mensuelle"])
        self.assertIsNone(out["acces_b2b"])
        self.assertFalse(out["peut_modifier_facturation"])
        self.assertFalse(out["peut_modifier_acces"])
        self.liste.assert_not_called()

    def test_lecture_document_ou_champ_interdit_nexpose_pas_sa_valeur(self):
        self.rendre_mensuel()
        self.refus.add(("B", "read"))
        self.refus_champs.add(("A", R.CHAMPS["facture_mensuelle"], "read"))
        out = R.lecture_clients(["A", "B"])
        self.assertIsNone(out["A"]["facture_mensuelle"])
        self.assertFalse(out["A"]["peut_modifier_facturation"])
        self.assertIsNone(out["B"]["client_modifie_le"])
        self.assertIsNone(out["B"]["acces_b2b"])

    def test_lecture_sans_permission_doctype_reste_neutre(self):
        self.liste.side_effect = frappe.PermissionError
        self.assertFalse(R.lecture_clients(["A"])["A"]["peut_modifier_acces"])

    def test_lot_acces_sauvegarde_native_ordre_stable_et_audit(self):
        out = self.enregistrer()
        self.assertEqual(out["modifies"], 2)
        self.assertEqual([x["client"] for x in out["lignes"]], ["A", "B"])
        self.assertEqual(self.saves, ["A", "B"])
        self.assertEqual(self.versions_natives, ["A", "B"])
        self.assertTrue(all(x["acces_b2b"] for x in out["lignes"]))
        self.assertTrue(all(x["facture_mensuelle"] is False for x in out["lignes"]))
        self.assertEqual([r[1] for r in self.lectures[:2]], ["A", "B"])
        self.assertTrue(all(r[2].get("for_update") for r in self.lectures))
        self.assertTrue(all(c[1] == "Info" and "Non → Oui" in c[2] for c in self.commentaires))
        self.assertFalse(frappe.flags.mute_emails)
        self.assertNotIn("_plafonds_b2b_lignes", frappe.flags)
        self.db.commit.assert_not_called()
        self.db.set_value.assert_not_called()

    def test_mensuel_verrouille_configuration_avant_clients(self):
        out = self.enregistrer({"facture_mensuelle": 1})
        self.assertEqual(self.lectures[0], ("Config Prime", "Config Prime", {"for_update": True}))
        self.assertEqual(out["modifies"], 2)
        self.assertTrue(all(self.donnees[n][R.CHAMPS["facture_mensuelle"]] == "Oui" for n in ("A", "B")))
        self.assertTrue(all(self.donnees[n][R.CHAMPS["acces_b2b"]] == 0 for n in ("A", "B")))
        self.db.sql.assert_not_called()

    def test_aucun_changement_ne_sauvegarde_pas_et_najoute_pas_de_journal(self):
        self.assertEqual(self.enregistrer({"acces_b2b": False})["modifies"], 0)
        self.assertEqual(self.saves, [])
        self.assertEqual(self.commentaires, [])

    def test_entrees_strictes_et_pas_de_fausse_facture_auto(self):
        for valeurs in ({}, {"facture_auto": 1}, {"customer_group": "Compte Pro"}, {"acces_b2b": "Oui"},
                        {"acces_b2b": 2}, {"acces_b2b": None}, {"acces_b2b": 1.0}):
            with self.subTest(valeurs=valeurs), self.assertRaises(frappe.ValidationError):
                R.enregistrer(["A"], valeurs, {"A": self.donnees["A"]["modified"]})
        self.db.savepoint.assert_not_called()

    def test_role_et_droits_clients_et_champs_obligatoires(self):
        self.roles.return_value = ["Sales User"]
        with self.assertRaises(frappe.PermissionError):
            self.enregistrer()
        self.roles.return_value = ["Responsable B2B"]
        for refus in (("B", "write"), ("B", "read")):
            self.refus.add(refus)
            with self.assertRaises(frappe.PermissionError):
                self.enregistrer()
            self.refus.clear()
        self.refus_champs.add(("B", R.CHAMPS["acces_b2b"], "write"))
        with self.assertRaises(frappe.PermissionError):
            self.enregistrer()
        self.assertEqual(self.saves, [])

    def test_champ_read_only_refuse_meme_avec_permission_ecriture(self):
        self.meta.champs[R.CHAMPS["acces_b2b"]].read_only = 1
        self.assertFalse(R.lecture_clients(["A"])["A"]["peut_modifier_acces"])
        with self.assertRaises(frappe.PermissionError):
            self.enregistrer()

    def test_client_hors_groupe_refuse_avant_toute_sauvegarde(self):
        self.donnees["B"]["customer_group"] = "Individuel"
        with self.assertRaises(frappe.PermissionError):
            self.enregistrer()
        self.assertEqual(self.saves, [])

    def test_version_perimee_du_second_client_annule_sans_save(self):
        with self.assertRaises(frappe.TimestampMismatchError):
            self.enregistrer(versions={"A": self.donnees["A"]["modified"], "B": "ancienne"})
        self.assertEqual(self.saves, [])
        self.db.rollback.assert_called_once_with(save_point="reglages_clients_b2b_TEST")

    def test_versions_incompletes_et_clients_repetes_refuses(self):
        with self.assertRaises(frappe.TimestampMismatchError):
            self.enregistrer(versions={"A": self.donnees["A"]["modified"]})
        with self.assertRaises(frappe.ValidationError):
            self.enregistrer(clients=["A", "A"])
        self.db.savepoint.assert_not_called()

    def test_hook_modifiant_autre_champ_annule_et_nomme_le_libelle(self):
        self.hook = lambda d: d.set("default_price_list", "Autre prix") if d.name == "B" else None
        with self.assertRaisesRegex(frappe.ValidationError, "B.*Liste de prix par défaut"):
            self.enregistrer()
        self.assertTrue(all(self.donnees[n][R.CHAMPS["acces_b2b"]] == 0 for n in ("A", "B")))
        self.assertEqual(self.versions_natives, [])
        self.assertEqual(self.commentaires, [])
        self.assertFalse(frappe.flags.mute_emails)

    def test_hook_modifiant_une_table_annule_le_lot(self):
        self.hook = lambda d: d.contacts.append(LigneMemoire(name="CONTACT", phone="123"))
        with self.assertRaisesRegex(frappe.ValidationError, "Contacts"):
            self.enregistrer()
        self.assertEqual(self.donnees["A"]["contacts"], [])

    def test_erreur_audit_du_second_client_annule_tous_les_saves(self):
        self.erreur_commentaire = "B"
        with self.assertRaises(RuntimeError):
            self.enregistrer()
        self.assertEqual(self.saves, ["A", "B"])
        self.assertTrue(all(self.donnees[n][R.CHAMPS["acces_b2b"]] == 0 for n in ("A", "B")))
        self.assertEqual(self.commentaires, [])
        self.assertFalse(frappe.flags.mute_emails)
        self.db.commit.assert_not_called()

    def test_desactivation_refuse_accord_mensuel_actif_sans_le_modifier(self):
        self.rendre_mensuel()
        self.config.accords_paiement = [frappe._dict(customer="A", profil_paiement="facture_15_60",
                                                   valable_jusqu_au="2026-12-10")]
        with self.assertRaisesRegex(frappe.ValidationError, "accord de paiement actuel"):
            self.enregistrer({"facture_mensuelle": False})
        self.assertEqual(self.saves, [])
        self.assertEqual(self.config.accords_paiement[0].profil_paiement, "facture_15_60")

    def test_accord_expire_et_profil_facture_non_mensuel_ne_bloquent_pas(self):
        for profil, fin in (("facture_15_60", "2026-12-09"), ("facture_30", None)):
            with self.subTest(profil=profil):
                self.rendre_mensuel()
                self.config.accords_paiement = [frappe._dict(customer="A", profil_paiement=profil, valable_jusqu_au=fin)]
                self.assertEqual(self.enregistrer({"facture_mensuelle": False}, clients=["A"])["modifies"], 1)

    def test_groupe_mensuel_effectif_bloque_mais_accord_non_mensuel_prioritaire(self):
        self.rendre_mensuel()
        self.config.politique_paiement = [frappe._dict(customer_group="Compte Pro", profil_paiement="facture_15_90")]
        with self.assertRaises(frappe.ValidationError):
            self.enregistrer({"facture_mensuelle": False}, clients=["A"])
        self.config.accords_paiement = [frappe._dict(customer="A", profil_paiement="livraison_30")]
        self.assertEqual(self.enregistrer({"facture_mensuelle": False}, clients=["A"])["modifies"], 1)

    def test_commande_mensuelle_validee_non_facturee_bloque(self):
        self.rendre_mensuel()
        self.db.sql.return_value = [frappe._dict(name="SO", custom_accord_paiement_valide='{"profil_paiement":"facture_15_90"}')]
        with self.assertRaisesRegex(frappe.ValidationError, "commande validée encore à facturer"):
            self.enregistrer({"facture_mensuelle": False}, clients=["A"])
        sql, params = self.db.sql.call_args.args
        self.assertIn("docstatus=1", sql)
        self.assertIn("per_billed<99.999", sql)
        self.assertTrue(sql.strip().endswith("ORDER BY name FOR UPDATE"))
        self.assertEqual(params, ("A",))
        self.assertEqual(self.saves, [])

