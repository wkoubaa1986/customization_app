"""Affectation de la main-d’œuvre et preuves, sans charger de site."""
from datetime import date
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app import relances_config as RC
from customization_app.Maintenance import appareils as AP, update_schedule as U

JOUR = date(2026, 12, 12)
FAMS = RC.familles()
CFG = {"groupes_b2b_liste": [], "clients_generiques": "PASSAGER"}
PF, AP1, AP2 = "MAT-MSH-2024-00216", "MAT-MSH-2024-00425", "MAT-MSH-2026-00622"
CODES = {PF: "P-F-S-10'-O-v2", AP1: "AP-7-HF", AP2: "AP-P-DF-7-MA-SM"}


def machine(nom, code):
    return {"parent":nom, "item_code":code, "quantite":1, "start_date":"2024-01-01",
            "famille":"PF" if code==CODES[PF] else "RO_DOM", "sales_order":"POSE"}


def fiche(nom, code, jour):
    def visite(d):
        return frappe._dict(name=f"{nom}-{d}", item_code=code, scheduled_date=d, completion_status="Pending")
    return SimpleNamespace(name=nom, customer="C", docstatus=1, flags=frappe._dict(), save=Mock(),
                           items=[frappe._dict(item_code=code)], schedules=[visite(jour), visite(date(2027, 7, 1))])


class TestAppareils(unittest.TestCase):
    def setUp(self):
        dates = {PF:date(2026,10,14), AP1:date(2026,10,26), AP2:date(2027,1,16)}
        self.fiches = {k:fiche(k,c,dates[k]) for k,c in CODES.items()}
        self.parc = [machine(k,c) for k,c in CODES.items()]
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.enterContext(patch.object(frappe, "get_doc", side_effect=lambda dt, nom, **kw: self.fiches[nom]))
        self.enterContext(patch.object(AP.ACC, "parc", return_value=self.parc))
        self.enterContext(patch.object(U, "extend_schedule_for_sms"))
        self.enterContext(patch.object(U, "_reactiver_client"))
        self.enterContext(patch.object(U, "_client", return_value=frappe._dict(
            customer_group="Particulier", custom_intéressé_par_le_service_entretien="Oui")))
        self.enterContext(patch.object(U, "_item", side_effect=self.article))
        self.enterContext(patch.object(U, "log"))
        self.enterContext(patch.object(RC, "familles", return_value=FAMS))

    def article(self, code, cache=None):
        groupe = {CODES[PF]:"Porte-filtres", CODES[AP1]:"RO flux direct", CODES[AP2]:"RO flux direct",
                  "F-T33-C":"Cartouches à charbon"}.get(code, "Entretien")
        return frappe._dict(item_code=code, item_group=groupe, item_name=code)

    def traiter(self, qtes, choix=None, autres=(), nom="SAL-ORD-2026-05019"):
        vente = dict(customer="C", sales_order=nom, delivery_date=JOUR, items=",,".join([*qtes,*autres]),
                     quantites_livrees=qtes, custom_appareils_entretien=json.dumps(choix or {}))
        return U.update_maintenance_schedule(vente, CFG, FAMS)

    def faites(self):
        return {k for k,ms in self.fiches.items() if any(r.actual_date for r in ms.schedules)}

    def test_bl_06641_porte_filtre_seul_sans_reglage(self):
        familles = [dict(f, article_entretien="" if f["code"]=="PF" else f["article_entretien"]) for f in FAMS]
        self.assertEqual(U.familles_cibles([self.article("M-E-PF")], familles), ({"PF"},{"PF"}))
        self.assertEqual(self.traiter({"M-E-PF":1}, nom="SAL-ORD-2026-05034"), "update")
        self.assertEqual(self.faites(), {PF})
        self.assertEqual(self.fiches[PF].schedules[0].custom_sales_order, "SAL-ORD-2026-05034")
        self.assertEqual(self.fiches[PF].schedules[1].scheduled_date, date(2027,8,29))

    def test_porte_filtre_et_osmoseur(self):
        self.traiter({"M-E-PF":1, "M-E-OD":1}, {"M-E-OD":[[AP2,CODES[AP2]]]}, ["F-T33-C"])
        self.assertEqual(self.faites(), {PF,AP2})

    def test_05019_sans_choix_ne_solde_rien(self):
        self.assertEqual(self.traiter({"M-E-OD":1}), "controle")
        self.assertFalse(self.faites())
        self.db.set_value.assert_called_once_with("Sales Order","SAL-ORD-2026-05019","custom_suivi_entretien",
                                                   "À contrôler",update_modified=False)
        self.assertEqual(self.fiches[AP2].schedules[0].scheduled_date, date(2027,1,16))

    def test_05019_choix_explicite_et_rejeu(self):
        choix = {"M-E-OD":[[AP1,CODES[AP1]]]}
        self.assertEqual(self.traiter({"M-E-OD":1}, choix), "update")
        self.assertEqual(self.traiter({"M-E-OD":1}, choix), "rien")
        self.assertEqual(self.faites(), {AP1})
        self.fiches[AP1].save.assert_called_once()
        self.assertEqual(self.fiches[AP2].schedules[0].scheduled_date, date(2027,1,16))

    def test_un_service_ne_paiera_jamais_deux_visites(self):
        for choix in ([[AP1,CODES[AP1]],[AP2,CODES[AP2]]], [[PF,CODES[PF]]], [["AUTRE",CODES[AP1]]], [None]):
            self.assertEqual(self.traiter({"M-E-OD":1}, {"M-E-OD":choix}), "controle")
        self.assertFalse(self.faites())

    def test_deux_unites_deux_choix_distincts(self):
        qte = {"M-E-OD":2}
        paire = [AP1,CODES[AP1]]
        self.assertEqual(self.traiter(qte, {"M-E-OD":[paire,paire]}), "controle")
        self.assertFalse(self.faites())
        self.assertEqual(self.traiter(qte, {"M-E-OD":[paire,[AP2,CODES[AP2]]]}), "update")
        self.assertEqual(self.faites(), {AP1,AP2})

    def test_deux_modeles_sur_un_seul_echeancier(self):
        self.parc[-1]["parent"] = AP1
        self.fiches[AP1].schedules.extend(self.fiches[AP2].schedules)
        self.assertEqual(self.traiter({"M-E-OD":1}), "controle")
        self.traiter({"M-E-OD":1}, {"M-E-OD":[[AP1,CODES[AP2]]]})
        self.assertEqual([r.item_code for r in self.fiches[AP1].schedules if r.actual_date],[CODES[AP2]])

    def test_deux_lignes_indiscernables_exigent_un_controle(self):
        self.parc.append(machine(AP1, CODES[AP1]))
        self.assertEqual(self.traiter({"M-E-OD": 1}, {"M-E-OD": [[AP1, CODES[AP1]]]}), "controle")
        self.assertFalse(self.faites())

    def test_choix_perime_et_machine_vendue_en_deux_exemplaires(self):
        self.parc.pop()
        self.assertEqual(self.traiter({"M-E-OD":1}, {"M-E-OD":[[AP2,CODES[AP2]]]}), "controle")
        self.parc[-1]["quantite"] = 2
        self.assertEqual(self.traiter({"M-E-OD":1}), "controle")
        self.assertFalse(self.faites())

    def test_technicien_choix_unique_automatique_et_ambigu_conserve(self):
        so = SimpleNamespace(items=[frappe._dict(item_code="M-E-OD", qty=1)], customer="C")
        AP.memoriser(so, {}, JOUR)
        self.assertEqual((so.custom_suivi_entretien, json.loads(so.custom_appareils_entretien)), (AP.CONTROLE, {"M-E-OD":[]}))
        self.parc.pop()
        self.assertEqual(self.traiter({"M-E-OD":1}, json.loads(so.custom_appareils_entretien)), "controle")
        AP.memoriser(so, {}, JOUR)
        self.assertEqual(json.loads(so.custom_appareils_entretien), {"M-E-OD":[[AP1,CODES[AP1]]]})

    def test_pieces_seules_trace_sans_decalage_ni_visite_et_rejeu(self):
        self.parc.pop()
        visites = self.fiches[AP1].schedules
        calendrier = [r.scheduled_date for r in visites]
        self.assertEqual(self.traiter({}, autres=["F-T33-C"]), "pieces")
        self.assertEqual(self.traiter({}, autres=["F-T33-C"]), "rien")
        self.assertEqual(visites[0].custom_pieces_achetees.count("Pièces achetées"), 1)
        self.assertEqual([r.scheduled_date for r in visites], calendrier)
        self.assertFalse(self.faites())
        self.assertFalse(visites[0].custom_sales_order)
        U._reactiver_client.assert_not_called()

    def test_sans_unite_livree_pas_de_solde(self):
        for qty in (0,-1,0.5):
            self.assertEqual(self.traiter({"M-E-PF":qty}), "controle")
        self.assertFalse(self.faites())

    def test_quantites_livrees_uniquement_bons_valides(self):
        import sqlite3
        bd = sqlite3.connect(":memory:")
        self.addCleanup(bd.close)
        bd.executescript("""
            create table `tabDelivery Note` (name, docstatus, status);
            create table `tabDelivery Note Item` (parent, against_sales_order, item_code, qty);
            insert into `tabDelivery Note` values ('A',1,'Completed'), ('B',1,'Completed'), ('C',2,'Cancelled'),
                ('D',0,'Draft'), ('E',1,'Closed');
            insert into `tabDelivery Note Item` values ('A','SO','M-E-OD',1), ('B','SO','M-E-OD',1),
                ('A','SO','M-E-PF',1), ('C','SO','M-E-OD',1), ('D','SO','M-E-OD',1), ('E','SO','M-E-OD',1),
                ('A','SO2','M-E-PF',1), ('A','SO','Autre',3);
        """)
        self.db.sql.side_effect = lambda sql, args: bd.execute(
            sql.replace("in %s", "in (?,?)").replace("%s", "?"), (args[0], *args[1]))
        self.assertEqual(AP.livrees("SO", ["M-E-OD", "M-E-PF"]), {"M-E-OD": 2, "M-E-PF": 1})
