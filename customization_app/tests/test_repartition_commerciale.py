from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe
from customization_app import repartition_commerciale as R


class TestAffectation(TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.docs = {}
        self.versions = {"A": "v1", "B": "v2"}
        for nom, version in self.versions.items():
            doc = Mock(name=nom, modified=version, disabled=0, docstatus=0, customer_group="Quincaillerie")
            doc.meta.get_field.return_value.read_only = 0
            doc.name = nom
            doc.sales_team = []
            doc.set.side_effect = lambda field, rows, doc=doc: setattr(doc, field, [frappe._dict(r) for r in rows])
            self.docs[nom] = doc
        stack.enter_context(patch.object(R, "_guard"))
        stack.enter_context(patch.object(frappe, "get_doc", side_effect=lambda dt, nom, **k: self.docs[nom]))
        stack.enter_context(patch.object(frappe, "clear_document_cache"))
        def refuser(message, exc=frappe.ValidationError):
            raise exc(message)
        stack.enter_context(patch.object(frappe, "throw", side_effect=refuser))
        self.db = stack.enter_context(patch.object(frappe, "db", new=Mock()))
        self.db.get_value.return_value = frappe._dict(enabled=1, is_group=0)

    def appliquer(self):
        return R.affecter(["B", "A"], "Vendeur", self.versions)

    def test_remplace_une_equipe_et_preserve_les_fiches_deja_affectees(self):
        self.docs["A"].sales_team = [frappe._dict(sales_person=n, allocated_percentage=50) for n in ("V1", "V2")]
        self.docs["B"].sales_team = [frappe._dict(sales_person="Vendeur", allocated_percentage=100)]
        res = self.appliquer()
        self.assertEqual(res["modifies"], 1)
        self.assertTrue(all(l["equipe"] == [{"nom": "Vendeur", "part": 100}] for l in res["lignes"]))
        self.docs["B"].update_child_table.assert_not_called()
        self.docs["A"].update_child_table.assert_called_once_with("sales_team")
        self.docs["A"].save_version.assert_called_once()

    def test_version_ou_permission_invalide_sur_le_second_client(self):
        self.docs["B"].modified = "autre"
        with self.assertRaises(frappe.TimestampMismatchError):
            self.appliquer()
        self.docs["B"].modified = "v2"
        self.docs["B"].has_permission.return_value = False
        with self.assertRaises(frappe.PermissionError):
            self.appliquer()
        self.docs["A"].update_child_table.assert_not_called()

    def test_echec_du_second_enregistrement_annule_le_lot(self):
        self.docs["B"].save_version.side_effect = frappe.ValidationError("Journal indisponible")
        with self.assertRaises(frappe.ValidationError):
            self.appliquer()
        self.docs["A"].update_child_table.assert_called_once()
        self.db.rollback.assert_called_once_with(save_point=self.db.savepoint.call_args.args[0])

    def test_commercial_desactive_et_client_inactif(self):
        self.db.get_value.return_value.enabled = 0
        with self.assertRaises(frappe.ValidationError):
            self.appliquer()
        self.db.get_value.return_value.enabled = 1
        self.docs["B"].disabled = 1
        with self.assertRaises(frappe.ValidationError):
            self.appliquer()
        self.docs["A"].update_child_table.assert_not_called()

    def test_groupe_individuel_et_fiche_sans_groupe(self):
        self.docs["A"].customer_group = "Individuel"
        self.docs["B"].customer_group = None
        self.assertEqual(self.appliquer()["modifies"], 2)

    def test_unites_de_capacite(self):
        for groupe, code, nom, attendu in [
                ("Adoucisseurs Commerciaux", "AD-43", "Débit Max 4 T/Heure -43 L Résine", (43,"L de résine")),
                ("Adoucisseurs Industriels", "AD-100L-R", "FRP 1465", (100,"L de résine")),
                ("Bi-osmose", "OS-300GPD", "", (300,"GPD")),
                ("Osmoseurs Industriels", "OS-X", "Modèle industriel", (None,"GPD"))]:
            self.assertEqual(R._capacite(frappe._dict(name=code, item_name=nom, item_group=groupe)), attendu)


class TestAchatsMachines(TestCase):
    def test_commande_livree_facturee_et_retour_complet(self):
        article = frappe._dict(name="OS-800GPD", item_name="Osmoseur", item_group="Bi-osmose")
        def ligne(piece, client, quantite, **champs):
            return frappe._dict(piece=piece, ligne=piece+"-1", item_code=article.name, customer=client,
                                stock_qty=quantite, **champs)
        commandes = [ligne("C1","Gardé",1,commande="C1"), ligne("C2","Rendu",1,commande="C2")]
        livraisons = [ligne("BL1","Gardé",1,commande="C1"), ligne("BL2","Rendu",1,commande="C2"),
                      ligne("RETOUR","Rendu",-1,retour="BL2",ligne_origine="BL2-1")]
        factures = [ligne("F1","Gardé",1,bl="BL1"), ligne("F2","Rendu",1,bl="BL2"),
                    ligne("F3","Facture seule",1), ligne("F4","Hors sélection",1)]
        def visibles(dt, **kwargs):
            self.assertIn([dt,"docstatus","=",1], kwargs["filters"])
            return [dt]
        with patch.object(frappe, "get_all", return_value=[article]), patch.object(frappe, "has_permission", side_effect=lambda dt,_: dt!="POS Invoice"), \
                patch.object(frappe, "get_list", side_effect=visibles), patch.object(frappe.db, "sql", side_effect=[commandes,livraisons,factures]):
            achats = R._achats_machines({"Gardé","Rendu","Facture seule"})
        self.assertEqual(set(achats), {"Gardé","Facture seule"})
        self.assertEqual(achats["Gardé"], [dict(article=article.name,famille="Bi-osmose",capacite=800,unite="GPD")])
