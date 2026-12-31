"""Clients Pro, hors site. Vrai safe_exec et requêtes de sélection sur des pièces fictives en mémoire."""
from contextlib import ExitStack
from datetime import datetime
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe.utils import CallbackManager
from jinja2 import Template

from customization_app import clients_b2b as page, facturation_mensuelle as mensuelle
from customization_app import facturation_numbering as numeros, facturation_paiements, facturation_sms


class Facture(SimpleNamespace):
    def append(self, table, ligne):
        self.items.append(frappe._dict(ligne))

    def insert(self):
        numeros.set_numero_facture(self)
        self.name = "INV-" + str(len(self.base.factures()) + 1)
        self.base.conn.execute("INSERT INTO `tabSales Invoice` VALUES (?,0)", (self.name,))
        self.base.after_commit.add(self.base.effet_hook)

    def submit(self):
        self.base.soumission(self)
        self.docstatus = 1
        self.base.conn.execute("UPDATE `tabSales Invoice` SET docstatus=1 WHERE name=?", (self.name,))
        for ligne in self.items:
            self.base.conn.execute("INSERT INTO `tabSales Invoice Item` VALUES (?,?)", (self.name, ligne.delivery_note))


class Base:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript("""
            CREATE TABLE tabCustomer(name,disabled,customer_group,custom_generation_facture_mensuelle,so_required);
            CREATE TABLE `tabSales Order`(name,docstatus,status,delivery_status);
            CREATE TABLE `tabDelivery Note`(name,customer,docstatus,is_return,status,posting_date,return_against,custom_reconciliation_stock);
            CREATE TABLE `tabDelivery Note Item`(parent,against_sales_order);
            CREATE TABLE `tabSales Invoice`(name,docstatus);
            CREATE TABLE `tabSales Invoice Item`(parent,delivery_note);
            CREATE TABLE tabItem(name,disabled);
            INSERT INTO tabCustomer VALUES ('A',0,'Compte Pro','Oui',0),('B',0,'Technicien','Oui',1);
            INSERT INTO tabItem VALUES ('Article',1),('Autre',1);
        """)
        self.before_commit, self.after_commit = CallbackManager(), CallbackManager()
        self.before_rollback, self.after_rollback = CallbackManager(), CallbackManager()
        self.verrou = False
        self.soumission, self.effet_hook, self.commit = Mock(), Mock(), Mock()
        self.get_default = self.get_single_value = self.add_index = self.count = self.escape = Mock(return_value=None)
        self.exists = Mock(return_value=False)
        self.email = "contact@example.com"
        self.numero_pris = None
        self.changements = []
        self.jour = "2026-12-10"

    def livraison(self, nom, client="A", jour=None, etat="Open", livree=True, retour=None):
        self.conn.execute("INSERT INTO `tabDelivery Note` VALUES (?,?,1,?,'To Bill',?,?,NULL)",
                          (nom, client, int(bool(retour)), jour or self.jour, retour))
        self.conn.execute("INSERT INTO `tabDelivery Note Item` VALUES (?,?)", (nom, nom))
        self.conn.execute("INSERT INTO `tabSales Order` VALUES (?,1,?,?)",
                          (nom, etat, "Fully Delivered" if livree else "Partly Delivered"))

    def factures(self):
        return self.conn.execute("SELECT delivery_note FROM `tabSales Invoice Item`").fetchall()

    def savepoint(self, nom):
        self.conn.execute("SAVEPOINT " + nom)
        self.verrou = False

    def rollback(self, save_point):
        self.conn.execute("ROLLBACK TO " + save_point)

    def get_value(self, dt, nom, champs, **options):
        if dt == "Server Script":
            assert nom == mensuelle.SCRIPT_NAME and options.get("for_update")
            self.verrou = True
            return nom
        if dt == "Sales Invoice":
            assert self.verrou and options["for_update"]
            return self.numero_pris
        assert self.verrou and dt == "Customer"
        if champs == "so_required":
            return self.conn.execute("SELECT so_required FROM tabCustomer WHERE name=?", (nom,)).fetchone()[0]
        assert options["for_update"]
        row = self.conn.execute("SELECT " + ", ".join(champs) + " FROM tabCustomer WHERE name=?", (nom,)).fetchone()
        return frappe._dict(zip(champs, row)) if row else None

    def set_value(self, dt, nom, champ, valeur, update_modified):
        assert self.verrou and not update_modified
        self.changements.append((dt, nom, valeur))
        self.conn.execute(f"UPDATE tab{dt} SET {champ}=? WHERE name=?", (valeur, nom))

    def sql(self, sql, args, as_dict=False, pluck=False):
        assert self.verrou
        if "max_invoice_number" in sql:
            return [frappe._dict(max_invoice_number=50)]
        if "tabContact Email" in sql:
            return [frappe._dict(emails=self.email)]
        if "tabItem" in sql:
            assert "FOR UPDATE" in sql
            return [row[0] for row in self.conn.execute("SELECT name FROM tabItem WHERE disabled=1") if row[0] in args[0]]
        if "NOT EXISTS" in sql:
            assert sql.count("FOR UPDATE") >= 2
        if "delivery_note IN %s" in sql:
            assert "FOR UPDATE" in sql
            sql, args = sql.replace("IN %s", "IN (" + ",".join(["%s"] * len(args[0])) + ")"), args[0]
        cursor = self.conn.execute(sql.replace("%s", "?").replace("FOR UPDATE", ""), tuple(map(
            lambda v: str(v) if v is not None else None, args)))
        return [frappe._dict(zip([c[0] for c in cursor.description], row)) for row in cursor]

    def get_all(self, dt, filters, **kwargs):
        if dt == "Notification":
            return ["Sales Invoice"]
        if dt == "Item":
            return ["Article", "Autre"]
        if dt == "Delivery Note Item":
            return [frappe._dict(against_sales_order=filters["parent"])]
        assert dt == "Payment Entry Reference"
        return [] if filters["reference_name"] == "Sans paiement" else [dict(parent="P", allocated_amount=30)]

    def get_doc(self, dt, name):
        if dt == "Item":
            return frappe._dict(disabled=0)
        if dt == "Payment Entry":
            return frappe._dict(name=name, mode_of_payment="Espèces", paid_amount=30)
        assert dt == "Delivery Note"
        client, jour = self.conn.execute("SELECT customer,posting_date FROM `tabDelivery Note` WHERE name=?", (name,)).fetchone()
        ligne = frappe._dict(name=name, qty=2, rate=50, item_code="Article", against_sales_order=name)
        return SimpleNamespace(name=name, customer=client, posting_date=jour, grand_total=100, total=100,
                               items=[ligne], get=lambda k: None)


class TestFacturation(unittest.TestCase):
    def setUp(self):
        self.base = b = Base()
        self.addCleanup(b.conn.close)
        self.initial = frappe._dict(facturation_month_end="2024-01-31", facturation_customer="B", facturation_send_sms="1")
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for cle, valeur in dict(db=b, session=frappe._dict(user="responsable", data={}), flags=frappe._dict(),
                                dev_server=False, form_dict=self.initial, response=frappe._dict(), cache={},
                                conf=frappe._dict(encryption_key="test"), message_log=[], debug_log=[], error_log=[]).items():
            self.stack.enter_context(patch.object(frappe.local, cle, valeur, create=True))
        self.stack.enter_context(patch("frappe.utils.safe_exec.is_safe_exec_enabled", return_value=True))
        self.stack.enter_context(patch("frappe.utils.data.nowdate", side_effect=lambda: b.jour))
        self.stack.enter_context(patch.object(mensuelle, "now_datetime", return_value=datetime(2026, 12, 10, 11, 0)))
        self.stack.enter_context(patch.object(frappe, "cache", Mock(make_key=lambda cle: cle)))
        self.roles = self.mock(frappe, "get_roles", ["Responsable B2B"])
        self.mock(frappe, "has_permission", True)
        self.mock(frappe, "get_system_settings", "Commercial Rounding")
        self.mock(frappe, "log")
        self.mock(frappe, "log_error")
        self.mock(frappe, "logger", Mock())
        self.mock(frappe, "get_all", side=b.get_all)
        self.mock(frappe, "get_doc", side=b.get_doc)
        self.mock(frappe, "new_doc", side=self.facture)
        self.mock(frappe, "render_template", side=lambda texte, contexte: Template(texte).render(contexte))
        self.appels = self.mock(frappe.utils.safe_exec, "call_whitelisted_function", side=self.appeler)
        self.envoi = self.mock(frappe, "sendmail", True)
        self.pdf = self.mock(frappe, "attach_print", {})
        self.file = self.mock(frappe, "enqueue")
        self.sms = self.mock(facturation_sms, "_enqueue_invoice_ready")
        self.mobiles = self.mock(facturation_sms, "mobiles_client", ["20000000"])
        self.credits = self.mock(mensuelle.facturation_credits, "_apply_available_credits", 10)
        self.mock(facturation_paiements, "_invoice_payments", side=self.paiements)
        self.numeros = self.mock(numeros, "used_invoice_numbers", {1, 3, 74})
        self.mock(numeros, "eligible_pending_payments", [])
        self.mock(numeros, "unbilled_delivered_sales", 0)

    def mock(self, module, nom, valeur=None, side=None):
        return self.stack.enter_context(patch.object(module, nom, return_value=valeur, side_effect=side))

    def facture(self, dt):
        self.doc = Facture(base=self.base, items=[], set_taxes=Mock(), calculate_taxes_and_totals=Mock(),
                           save=Mock(), reload=Mock(), add_comment=Mock(), check_permission=Mock(), set_advances=Mock(),
                           discount_amount=5, grand_total=45, outstanding_amount=0, docstatus=0)
        return self.doc

    def appeler(self, fonction, **args):
        if fonction.endswith("quantites_rendues"):
            return {args["bl"]: 2 if args["bl"] == "Rendu" else 1}
        if fonction.endswith("mention"):
            return "Remise pour retour"
        return 0

    def paiements(self, invoice):
        return self.doc, facturation_paiements.summarize([
            {"mode_of_payment": "Dette non payée", "allocated_amount": 15},
            {"mode_of_payment": "Espèces", "allocated_amount": 30}], 0)

    def apercu(self):
        result = page.apercu_facture_mensuelle("A")
        if "erreur" in result:
            self.fail(result)
        return result

    def test_apercu_sans_trace_un_seul_client_et_motifs(self):
        b = self.base
        b.livraison("Pris", livree=False)
        b.livraison("Retour", retour="Pris")
        b.livraison("Autre client", client="B")
        b.livraison("Novembre", jour="2026-11-30")
        b.livraison("Demain", jour="2026-12-11")
        b.livraison("Incomplète", livree=False)
        b.livraison("Clôturée", etat="Closed")
        b.livraison("Sans paiement")
        b.livraison("Rendu")
        ancien = Mock()
        b.after_commit.add(ancien)
        r = self.apercu()
        self.assertEqual(r["pris"], [dict(bl="Pris", date=b.jour, montant=50)])
        self.assertEqual({e["bl"]: e["motif"] for e in r["ecartes"]}, {
            "Demain": "Livraison datée après aujourd’hui", "Clôturée": "Commande clôturée",
            "Incomplète": "Commande pas entièrement livrée", "Retour": "Bon de retour",
            "Rendu": "Tous les articles ont été rendus", "Sans paiement": "Aucun paiement trouvé"})
        self.assertEqual([r[k] for k in ("ttc", "remise", "paye", "reste", "credit")], [45, 5, 30, 15, 10])
        self.assertEqual(self.doc.items[0].qty, 1)
        self.assertEqual(self.doc.custom_numero_facture, "75")
        self.assertNotIn("numero", r)
        self.credits.assert_called_once()
        self.assertFalse(b.conn.execute("SELECT * FROM `tabSales Invoice`").fetchall())
        self.assertFalse(any(nom == "Autre" for dt, nom, v in b.changements))
        self.assertIs(frappe.local.form_dict, self.initial)
        b.after_commit.run()
        ancien.assert_called_once()
        for effet in (b.effet_hook, b.commit, self.envoi, self.pdf, self.sms, self.file, self.doc.add_comment):
            effet.assert_not_called()

    def test_validation_trace_sans_envoi_puis_cron_ne_prend_que_la_suite(self):
        b = self.base
        b.livraison("Premier")
        b.email = None
        a = self.apercu()
        self.assertFalse(a["email"])
        self.assertIn("e-mail", page.facturer_maintenant("A", a["empreinte"], 1)["erreur"])
        self.assertEqual(b.factures(), [])
        r = page.facturer_maintenant("A", a["empreinte"], 0)
        self.assertEqual(r["numero"], "FAC-12-2026-00075")
        self.assertEqual(r["email"], "")
        self.assertIn("responsable", self.doc.add_comment.call_args.args[1])
        self.assertIn("10/12/2026", self.doc.add_comment.call_args.args[1])
        self.assertEqual(b.factures(), [("Premier",)])
        self.assertEqual(b.get_value("Customer", "A", "so_required"), 0)
        self.assertEqual(b.conn.execute("SELECT SUM(disabled) FROM tabItem").fetchone()[0], 2)
        b.commit.assert_not_called()
        b.after_commit.run()
        b.effet_hook.assert_called_once()
        self.assertIn("erreur", page.facturer_maintenant("A", a["empreinte"], 0))
        self.assertEqual(self.apercu()["ecartes"][0]["motif"], "Déjà facturé")
        b.livraison("Deuxième", jour="2026-12-31")
        b.livraison("Autre", client="B", jour="2026-12-31")
        lot = mensuelle.run("2026-12", dry_run=1, send_emails=1, send_sms=1)
        self.assertEqual([r["delivery_notes"] for r in lot["created"]], [["Deuxième"], ["Autre"]])
        self.assertEqual(self.doc.custom_numero_facture, "52")
        self.assertEqual(b.factures(), [("Premier",)])
        b.after_commit.run()
        b.effet_hook.assert_called_once()
        for effet in (b.commit, self.envoi, self.pdf, self.sms, self.file):
            effet.assert_not_called()

    def test_premier_janvier_serie_et_envoi_apres_confirmation(self):
        self.base.jour = "2027-01-01"
        self.base.livraison("Janvier")
        self.numeros.return_value = set()
        r = page.facturer_maintenant("A", self.apercu()["empreinte"], "1")
        self.assertEqual(r["numero"], "FAC-01-2027-00001")
        self.assertEqual(str(self.numeros.call_args.args[0]), "2027-01-01")
        self.assertEqual(str(self.numeros.call_args.kwargs["until"]), "2027-12-31")
        self.pdf.assert_called_once()
        self.assertEqual(self.envoi.call_args.kwargs["recipients"], [r["email"]])
        self.assertIn("jusqu’au 2027-01-01", self.envoi.call_args.kwargs["message"])
        self.assertNotIn("la facture pour le mois", self.envoi.call_args.kwargs["message"])
        self.sms.assert_called_once_with(r["facture"], ["20000000"])

    def test_roles_regime_et_requete_invalide(self):
        self.roles.return_value = ["Sales Manager"]
        with patch.object(frappe, "throw", side_effect=frappe.PermissionError):
            for fn in (page.apercu_facture_mensuelle, page.facturer_maintenant):
                with self.assertRaises(frappe.PermissionError):
                    fn("A")
        self.roles.return_value = ["System Manager"]
        for client in (None, "", " ", ["A", "B"], "Manquant"):
            self.assertIn("erreur", page.apercu_facture_mensuelle(client))
        for champ, valeur in (("disabled", 1), ("customer_group", "Autre"), ("custom_generation_facture_mensuelle", "Non")):
            self.base.conn.execute(f"UPDATE tabCustomer SET {champ}=? WHERE name='A'", (valeur,))
            self.assertIn("erreur", page.apercu_facture_mensuelle("A"))
            self.base.conn.execute("UPDATE tabCustomer SET disabled=0, customer_group='Compte Pro' WHERE name='A'")
        self.base.soumission.assert_not_called()

    def test_destinataire_ou_bl_modifie_et_erreur_envoi_annulent_tout(self):
        b = self.base
        b.livraison("Unique")
        a = self.apercu()
        b.email = "autre@example.com"
        self.assertIn("aperçu", page.facturer_maintenant("A", a["empreinte"], 1)["erreur"])
        self.envoi.assert_not_called()
        b.livraison("Nouveau")
        b.email = "contact@example.com"
        self.assertIn("aperçu", page.facturer_maintenant("A", a["empreinte"], 0)["erreur"])
        self.sms.side_effect = ValueError("technique")
        self.assertNotIn("technique", page.facturer_maintenant("A", self.apercu()["empreinte"], 1)["erreur"])
        b.after_commit.run()
        b.effet_hook.assert_not_called()
        self.assertEqual(b.factures(), [])
        self.assertFalse(b.conn.execute("SELECT * FROM `tabSales Invoice`").fetchall())

    def test_commit_du_pdf_differe_et_messages_des_hooks_isoles(self):
        """Frappe valide la transaction en imprimant (journal d'accès) : rien ne doit rester si la suite échoue."""
        self.base.livraison("Unique")

        def imprimer(**_):
            frappe.local.message_log.append("technique")
            frappe.db.commit()
            return {}

        self.pdf.side_effect = imprimer
        a = self.apercu()
        self.sms.side_effect = ValueError("panne après l'impression")
        self.assertIn("erreur", page.facturer_maintenant("A", a["empreinte"], 1))
        self.assertFalse(self.base.conn.execute("SELECT * FROM `tabSales Invoice`").fetchall())
        self.sms.side_effect = None
        self.assertEqual(page.facturer_maintenant("A", a["empreinte"], 1)["email"], "contact@example.com")
        self.assertEqual(frappe.local.message_log, [])
        self.base.commit.assert_not_called()

    def test_cron_reprend_le_verrou_et_laisse_un_bl_facture_entre_deux_clients(self):
        self.base.livraison("BL-A")
        self.base.livraison("BL-B1", client="B")
        self.base.livraison("BL-B2", client="B")

        def facturer_ailleurs(**_):
            if len(self.base.factures()) == 1:  # pendant l'e-mail de A, B1 est facturé depuis Clients Pro
                self.base.conn.execute("INSERT INTO `tabSales Invoice` VALUES ('AUTRE',1)")
                self.base.conn.execute("INSERT INTO `tabSales Invoice Item` VALUES ('AUTRE','BL-B1')")
                self.base.verrou = False
            return True

        self.envoi.side_effect = facturer_ailleurs
        lot = mensuelle.run("2026-12", dry_run=0, send_emails=1)
        self.assertEqual([c["delivery_notes"] for c in lot["created"]], [["BL-A"], ["BL-B2"]])
        self.assertEqual(sorted(f[0] for f in self.base.factures()), ["BL-A", "BL-B1", "BL-B2"])

    def test_agent_ia_ne_facture_pas(self):
        self.base.livraison("Unique")
        with patch.object(frappe.local, "session", frappe._dict(user="agent-ia@aquaworld.local", data={})):
            for appel in (lambda: page.apercu_facture_mensuelle("A"), lambda: page.facturer_maintenant("A", "0" * 64, 1)):
                with self.assertRaises(frappe.PermissionError):
                    appel()
        self.assertEqual(self.base.factures(), [])

    def test_verrou_occupe_et_client_different_ne_declenchent_rien(self):
        self.base.livraison("Unique")
        with patch.object(self.base, "get_value", side_effect=frappe.QueryTimeoutError) as verrou:
            self.assertIn("déjà en cours", page.apercu_facture_mensuelle("A")["erreur"])
            verrou.assert_called_once_with("Server Script", mensuelle.SCRIPT_NAME, "name",
                                           for_update=True, wait=False)
        with patch.object(self.base, "sql", return_value=[frappe._dict(customer="B", name="Intrus")]):
            self.assertIn("erreur", page.apercu_facture_mensuelle("A"))
        self.base.soumission.assert_not_called()
        self.envoi.assert_not_called()

    def test_apercu_lie_au_client_au_jour_et_au_responsable(self):
        b = self.base
        b.livraison("A-1")
        b.livraison("B-1", client="B")
        signature = self.apercu()["empreinte"]
        self.assertIn("erreur", page.facturer_maintenant("B", signature, 1))
        with patch.object(frappe.local, "session", frappe._dict(user="autre", data={})):
            self.assertIn("erreur", page.facturer_maintenant("A", signature, 1))
        b.jour = "2026-12-11"
        self.assertIn("erreur", page.facturer_maintenant("A", signature, 1))
        self.assertEqual(b.factures(), [])
        self.envoi.assert_not_called()

    def test_numero_pris_depuis_la_lecture_du_hook(self):
        self.base.livraison("A-1")
        signature = self.apercu()["empreinte"]
        self.base.numero_pris = "INV-concurrente"
        self.assertIn("erreur", page.facturer_maintenant("A", signature, 1))
        self.assertEqual(self.base.factures(), [])
        self.envoi.assert_not_called()

    def test_brouillon_exclu_facture_annulee_reprise_et_numero_obligatoire(self):
        b = self.base
        b.livraison("BL")
        b.conn.execute("INSERT INTO `tabSales Invoice` VALUES ('X',0)")
        b.conn.execute("INSERT INTO `tabSales Invoice Item` VALUES ('X','BL')")
        vide = self.apercu()
        self.assertIn("brouillon", vide["ecartes"][0]["motif"])
        self.assertNotIn("empreinte", vide)
        b.conn.execute("UPDATE `tabSales Invoice` SET docstatus=2")
        self.assertEqual(self.apercu()["pris"][0]["bl"], "BL")
        self.numeros.side_effect = RuntimeError("série indisponible")
        self.assertIn("erreur", page.apercu_facture_mensuelle("A"))
        self.assertEqual(b.conn.execute("SELECT COUNT(*) FROM `tabSales Invoice`").fetchone()[0], 1)

    def test_cron_sans_parametre_numero_du_mois_et_notifications_habituelles(self):
        self.base.jour = "2026-12-31"
        self.base.livraison("BL")
        frappe.local.form_dict = frappe._dict()
        self.base.savepoint("cron")
        resultat = mensuelle._script()
        self.assertEqual(resultat["Nom_fac"], "FAC-12-2026-00051")
        self.assertIn("la facture pour le mois de", self.envoi.call_args.kwargs["message"])
        self.appels.assert_any_call("customization_app.facturation_credits.apply_available_credits", invoice="INV-1")
        self.appels.assert_any_call("customization_app.facturation_sms.enqueue_invoice_ready", invoice="INV-1")
        self.base.rollback("cron")

    def test_sans_mobile_et_adresse_invalide(self):
        b = self.base
        b.livraison("BL")
        b.email = "invalide"
        self.assertFalse(self.apercu()["email"])
        self.mobiles.return_value = []
        b.email = "contact@example.com"
        r = page.facturer_maintenant("A", self.apercu()["empreinte"], 1)
        self.assertEqual(r["mobiles"], [])
        self.sms.assert_not_called()
        self.envoi.assert_called_once()

    def test_apis_publiques_credits_et_sms_restent_interdites(self):
        for methode in (facturation_sms.enqueue_invoice_ready, mensuelle.facturation_credits.apply_available_credits):
            with self.assertRaises(frappe.PermissionError):
                methode("Autre facture")
        self.credits.assert_not_called()
        self.sms.assert_not_called()
