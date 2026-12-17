"""Affectation de la main-d’œuvre et preuves, sans charger de site."""
from datetime import date
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app import relances_config as RC
from customization_app.Maintenance import appareils as AP, choix_entretien as B, update_schedule as U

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
                  "F-T33-C":"Cartouches à charbon", "AP-M-AJ-5-SM":"RO flux direct", "AD":"Adoucisseurs Domestiques",
                  "FF-5-75GPD":"Fontaines", "FF-5-Mini-75GPD":"Fontaines",
                  "FF-5-75GPD-M":"Appareils commerciaux"}.get(code, "Entretien")
        return frappe._dict(item_code=code, item_group=groupe, item_name=code)

    def traiter(self, qtes, choix=None, autres=(), nom="SAL-ORD-2026-05019"):
        vente = dict(customer="C", sales_order=nom, delivery_date=JOUR, items=",,".join([*qtes,*autres]),
                     quantites_livrees=qtes, custom_appareils_entretien=json.dumps(choix or {}))
        return U.update_maintenance_schedule(vente, CFG, FAMS)

    def faites(self):
        return {k for k, ms in self.fiches.items() if any(r.actual_date for r in getattr(ms, "schedules", ()))}

    def test_non_sans_appareil_reglage_decoche_ne_passe_pas_au_bureau(self):
        self.parc.clear()
        U._client.return_value.custom_intéressé_par_le_service_entretien = "Non"
        vente = dict(customer="C", sales_order="SO", delivery_date=JOUR, items="M-E-OD",
                     quantites_livrees={"M-E-OD": 1})
        cfg = dict(CFG, echeancier_non_avec_entretien=0)
        stats = {}
        with patch.object(U, "create_maintenance_from_consumable_guess") as deviner:
            self.assertEqual(U.update_maintenance_schedule(vente, cfg, FAMS, stats=stats), "skip")
            deviner.assert_not_called()
        self.assertFalse(vente.get("custom_suivi_entretien"))
        self.assertEqual(stats, {})
        self.db.set_value.assert_not_called()
        U._reactiver_client.assert_not_called()

    def test_non_avec_reglage_par_defaut_visite_sur_la_fiche_devinee(self):
        self.parc.clear()
        client = U._client.return_value
        client.custom_intéressé_par_le_service_entretien = "Non"
        vente = dict(customer="C", sales_order="SO", delivery_date=JOUR, items="M-E-OD",
                     quantites_livrees={"M-E-OD": 1})
        stats = {}
        with patch.object(U, "create_maintenance_from_consumable_guess", return_value=self.fiches[AP1]):
            self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS, stats=stats), "guess")
        self.assertEqual(stats, {"devines_non_interesses": 1})
        self.assertEqual(vente["custom_suivi_entretien"], AP.SOLDE)
        self.assertEqual(self.faites(), {AP1})
        self.assertEqual(client.custom_intéressé_par_le_service_entretien, "Non")

    def test_non_reglage_decoche_conserve_l_entretien_sur_la_machine_existante(self):
        self.parc.pop()
        U._client.return_value.custom_intéressé_par_le_service_entretien = "Non"
        vente = dict(customer="C", sales_order="SO", delivery_date=JOUR, items="M-E-OD",
                     quantites_livrees={"M-E-OD": 1})
        cfg = dict(CFG, echeancier_non_avec_entretien=0)
        self.assertEqual(U.update_maintenance_schedule(vente, cfg, FAMS), "update")
        self.assertEqual(self.faites(), {AP1, PF})

    def test_livraison_avant_les_machines_sans_choix_ni_visite(self):
        for ligne in self.parc[1:]:
            ligne["start_date"] = "2026-12-13"
        vente = dict(customer="C", sales_order="SO", delivery_date=JOUR, items="M-E-OD",
                     quantites_livrees={"M-E-OD": 1})
        stats = {}
        with patch.object(U, "create_maintenance_from_consumable_guess") as deviner:
            self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS, stats=stats), "rien")
            deviner.assert_not_called()
        self.assertEqual(stats, {"achats_anterieurs": 2})
        self.assertFalse(self.faites())
        self.db.set_value.assert_not_called()
        self.assertEqual([o["ms"] for o in AP.proposer("C", JOUR)["M-E-OD"]], [PF])
        vente["custom_appareils_entretien"] = json.dumps({"M-E-OD": [[PF, CODES[PF]]]})
        self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "update")
        self.assertEqual(self.faites(), {PF})

    def test_seule_la_machine_deja_posee_est_eligible_le_jour_meme(self):
        self.parc[1]["start_date"] = JOUR
        self.parc[2]["start_date"] = "2026-12-13"
        self.assertEqual([o["ms"] for o in AP.proposer("C", JOUR)["M-E-OD"]], [AP1, PF])
        self.assertEqual(self.traiter({"M-E-OD": 1}), "update")
        self.assertEqual(self.faites(), {AP1, PF})

    def test_pas_de_controle_residuel_si_le_seul_appareil_est_posterieur(self):
        self.parc.pop()
        self.parc[1]["start_date"] = "2026-12-13"
        vente = dict(customer="C", sales_order="SO", delivery_date=JOUR, items="M-E-OD",
                     custom_suivi_entretien=AP.CONTROLE, custom_appareils_entretien='{"M-E-OD":[]}',
                     quantites_livrees={"M-E-OD": 1})
        self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "rien")
        self.assertFalse(vente["custom_suivi_entretien"])
        self.assertFalse(self.faites())
        self.db.set_value.assert_called_once_with("Sales Order", "SO", "custom_suivi_entretien", "", update_modified=False)

    def test_commande_mixte_ne_solde_que_le_porte_filtre_deja_installe(self):
        self.parc.pop()
        self.parc[1]["start_date"] = "2026-12-13"
        vente = dict(customer="C", sales_order="SO", delivery_date=JOUR, items="M-E-OD,,M-E-PF",
                     quantites_livrees={"M-E-OD": 1, "M-E-PF": 1})
        self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "update")
        self.assertEqual(vente["custom_suivi_entretien"], AP.SOLDE)
        self.assertEqual(json.loads(vente["custom_appareils_entretien"]), {"M-E-PF": [[PF, CODES[PF]]]})
        self.assertEqual(self.faites(), {PF})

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
        self.fiches[PF].save.assert_called_once()
        self.assertFalse(self.fiches[PF].schedules[1].actual_date)

    def test_porte_filtre_seul_avance_avec_la_machine_choisie_et_non_le_tarif(self):
        self.parc.pop()
        filtre = self.fiches[PF]
        filtre.add_comment = Mock()
        filtre.schedules[0].scheduled_date = date(2027, 3, 10)
        choix = {"M-E-Ad": [[AP1, CODES[AP1]]]}
        vente = dict(customer="C", sales_order="SO", delivery_date=JOUR, items="M-E-Ad",
                     quantites_livrees={"M-E-Ad": 1}, custom_appareils_entretien=json.dumps(choix))
        stats = {}
        self.assertEqual(U.update_maintenance_schedule(vente.copy(), CFG, FAMS, stats=stats), "update")
        self.assertEqual(U.update_maintenance_schedule(vente.copy(), CFG, FAMS, stats=stats), "rien")
        self.assertEqual(self.faites(), {AP1, PF})
        self.assertEqual(stats, {"porte_filtres_avec_machine": 1})
        self.assertEqual((filtre.schedules[0].actual_date, filtre.schedules[0].custom_sales_order), (JOUR, "SO"))
        self.assertEqual(filtre.schedules[1].scheduled_date, date(2027, 4, 4))
        self.assertFalse(filtre.schedules[1].actual_date)
        filtre.save.assert_called_once()
        filtre.add_comment.assert_called_once()
        self.assertIn(U.NOTE_PF_SEUL, filtre.add_comment.call_args.args[1])
        self.assertEqual(json.loads(self.db.set_value.call_args.args[2]["custom_appareils_entretien"]), choix)

    def test_tarif_osmoseur_sur_adoucisseur_ne_solde_pas_le_porte_filtre(self):
        self.parc.append(dict(machine("AD", "AD"), famille="ADOUCISSEUR"))
        self.fiches["AD"] = fiche("AD", "AD", JOUR)
        self.assertEqual(self.traiter({"M-E-OD": 1}, {"M-E-OD": [["AD", "AD"]]}), "update")
        self.assertEqual(self.faites(), {"AD"})

    def test_porte_filtre_vendu_ou_posterieur_pas_de_visite(self):
        self.parc.pop()
        self.parc[0]["sales_order"] = "POSE-PF"
        self.assertEqual(self.traiter({"M-E-OD": 1}, nom="POSE-PF"), "update")
        self.parc[0]["start_date"] = "2026-12-13"
        self.assertEqual(self.traiter({"M-E-OD": 1}, nom="AVANT-PF"), "update")
        self.assertEqual(self.faites(), {AP1})
        self.fiches[PF].save.assert_not_called()

    def test_porte_filtre_en_attente_du_bureau_ou_affecte_pas_de_solde_automatique(self):
        self.parc.pop()
        self.parc.append(machine("PF2", CODES[PF]))
        self.fiches["PF2"] = fiche("PF2", CODES[PF], JOUR)
        self.assertEqual(self.traiter({"M-E-OD": 1, "M-E-PF": 1}, nom="AMBIGU"), "update")
        self.assertEqual(self.db.set_value.call_args.args[2]["custom_suivi_entretien"], AP.CONTROLE)
        self.assertEqual(self.faites(), {AP1})
        choix = {"M-E-OD": [[AP1, CODES[AP1]], ["PF2", CODES[PF]]]}
        self.assertEqual(self.traiter({"M-E-OD": 2}, choix, nom="CHOISI"), "update")
        self.assertEqual(self.faites(), {AP1, "PF2"})
        self.fiches[PF].save.assert_not_called()

    def ajouter_porte_filtre_integre(self):
        self.parc.append(machine(AP1, CODES[PF]))
        integre = fiche(AP1, CODES[PF], JOUR)
        self.fiches[AP1].items.extend(integre.items)
        self.fiches[AP1].schedules.extend(integre.schedules)
        return integre

    def test_le_porte_filtre_de_la_meme_fiche_prime_sur_la_fiche_separee(self):
        self.ajouter_porte_filtre_integre()
        services = {"M-E-OD": 1, "M-E-OC": 1}
        choix = {"M-E-OD": [[AP1, CODES[AP1]]]}
        self.assertEqual(self.traiter(services, choix), "update")
        self.assertEqual(self.db.set_value.call_args.args[2]["custom_suivi_entretien"], AP.CONTROLE)
        self.assertEqual([r.item_code for r in self.fiches[AP1].schedules if r.actual_date], [CODES[AP1], CODES[PF]])
        # Si le bureau complète la même commande, la première fiche reste prioritaire.
        choix["M-E-OC"] = [[AP2, CODES[AP2]]]
        self.assertEqual(self.traiter(services, choix), "update")
        self.fiches[AP1].save.assert_called_once()
        self.fiches[AP2].save.assert_called_once()
        self.fiches[PF].save.assert_not_called()

    def test_porte_filtre_integre_sans_visite_ouverte_pas_de_report_sur_une_autre_fiche(self):
        self.parc.pop()
        integre = self.ajouter_porte_filtre_integre()
        for r in integre.schedules:
            r.completion_status = "Fully Completed"
        self.assertEqual(self.traiter({"M-E-OD": 1}), "update")
        self.assertEqual(self.faites(), {AP1})
        self.fiches[PF].save.assert_not_called()

    def test_05019_sans_choix_ne_solde_rien(self):
        self.assertEqual(self.traiter({"M-E-OD":1}), "controle")
        self.assertFalse(self.faites())
        self.db.set_value.assert_called_once_with("Sales Order", "SAL-ORD-2026-05019",
                                                  {"custom_suivi_entretien": AP.CONTROLE}, update_modified=False)
        self.assertEqual(self.fiches[AP2].schedules[0].scheduled_date, date(2027,1,16))

    def test_05019_choix_explicite_et_rejeu(self):
        choix = {"M-E-OD":[[AP1,CODES[AP1]]]}
        self.assertEqual(self.traiter({"M-E-OD":1}, choix), "update")
        self.assertEqual(self.traiter({"M-E-OD":1}, choix), "rien")
        self.assertEqual(self.faites(), {AP1, PF})
        self.fiches[AP1].save.assert_called_once()
        self.fiches[PF].save.assert_called_once()
        self.fiches[AP2].save.assert_not_called()
        self.assertEqual(self.fiches[AP2].schedules[0].scheduled_date, date(2027,1,16))

    def test_un_service_ne_paiera_jamais_deux_visites(self):
        for choix in ([[AP1,CODES[AP1]],[AP2,CODES[AP2]]], [[PF,CODES[AP1]]], [["AUTRE",CODES[AP1]]], [None]):
            self.assertEqual(self.traiter({"M-E-OD":1}, {"M-E-OD":choix}), "controle")
        self.assertFalse(self.faites())

    def test_deux_unites_deux_choix_distincts(self):
        qte = {"M-E-OD":2}
        paire = [AP1,CODES[AP1]]
        self.assertEqual(self.traiter(qte, {"M-E-OD":[paire,paire]}), "controle")
        self.assertFalse(self.faites())
        self.assertEqual(self.traiter(qte, {"M-E-OD":[paire,[AP2,CODES[AP2]]]}), "update")
        self.assertEqual(self.faites(), {AP1, AP2, PF})
        self.fiches[PF].save.assert_called_once()

    def test_deux_modeles_sur_un_seul_echeancier(self):
        self.parc[-1]["parent"] = AP1
        self.fiches[AP1].items.extend(self.fiches[AP2].items)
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
        so = SimpleNamespace(items=[frappe._dict(item_code="M-E-OD", qty=1)], customer="C")
        AP.memoriser(so, {"M-E-OD":[[AP2,CODES[AP2]]]}, JOUR)
        self.assertEqual(self.traiter({"M-E-OD":1}, json.loads(so.custom_appareils_entretien)), "controle")
        self.parc[-1]["quantite"] = 2
        self.assertEqual(self.traiter({"M-E-OD":1}), "controle")
        self.assertFalse(self.faites())

    def test_choix_technicien_et_appareil_devenu_certain_a_la_livraison(self):
        so = SimpleNamespace(items=[frappe._dict(item_code="M-E-OD", qty=1)], customer="C")
        AP.memoriser(so, {}, JOUR)
        self.assertEqual((so.custom_suivi_entretien, json.loads(so.custom_appareils_entretien)), (AP.CONTROLE, {"M-E-OD":[]}))
        self.parc.pop()
        self.assertEqual(self.traiter({"M-E-OD":1}, json.loads(so.custom_appareils_entretien)), "update")
        self.assertEqual(self.faites(), {AP1, PF})
        AP.memoriser(so, {}, JOUR)
        self.assertEqual(json.loads(so.custom_appareils_entretien), {"M-E-OD":[[AP1,CODES[AP1]]]})

    def test_formulaire_complet_et_appareil_unique_meme_si_deja_a_controler(self):
        self.parc.pop()
        vente = dict(customer="C", sales_order="SO", delivery_date=JOUR, items="M-E-OD",
                     custom_suivi_entretien=AP.CONTROLE, quantites_livrees={"M-E-OD":1})
        self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "update")
        self.assertEqual(vente["custom_suivi_entretien"], AP.SOLDE)
        self.assertEqual(self.faites(), {AP1, PF})
        self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "rien")
        self.fiches[AP1].save.assert_called_once()

    def test_04967_une_visite_et_quantite_en_trop_sans_rejeu(self):
        self.parc.pop()
        vente = dict(customer="C", sales_order="SAL-ORD-2026-04967", delivery_date=JOUR, items="M-E-OD",
                     quantites_livrees={"M-E-OD":2})
        self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "update")
        self.assertEqual(vente["custom_suivi_entretien"], AP.QUANTITE)
        self.assertEqual(json.loads(vente["custom_appareils_entretien"]), {"M-E-OD":[[AP1, CODES[AP1]]]})
        self.parc.append(machine(AP2,CODES[AP2]))
        self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "rien")
        self.assertEqual(self.faites(), {AP1, PF})
        self.fiches[AP1].save.assert_called_once()
        self.fiches[PF].save.assert_called_once()

    def bureau(self, qte=1):
        nom = "SAL-ORD-2026-05019"
        so = SimpleNamespace(name=nom, customer="C", docstatus=1, custom_suivi_entretien=AP.CONTROLE,
                             delivery_date=JOUR, items=[frappe._dict(item_code="M-E-OD")],
                             custom_appareils_entretien=None, check_permission=Mock(), add_comment=Mock())
        self.fiches[nom] = so
        vente = frappe._dict(customer="C", sales_order=nom, delivery_date=JOUR, items="M-E-OD",
                             custom_suivi_entretien=AP.CONTROLE, livraison_creee_le=JOUR)
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(in_test=True), create=True))
        self.enterContext(patch.object(RC, "config", return_value=CFG))
        self.enterContext(patch.object(AP, "livrees", return_value={"M-E-OD":qte}))
        self.enterContext(patch.object(U, "debut_suivi", return_value=JOUR))
        self.enterContext(patch.object(U, "commandes_a_traiter", return_value=[vente]))
        self.droit = self.enterContext(patch.object(frappe, "has_permission", return_value=True))
        self.enterContext(patch.object(frappe, "throw", side_effect=ValueError))
        self.db.sql.return_value = []
        return so, vente

    def fontaine(self, code="FF-5-75GPD"):
        self.parc[:] = [dict(machine("FONT", code), famille=U.famille_machine(self.article(code), FAMS))]
        self.fiches["FONT"] = fiche("FONT", code, date(2026, 8, 1))
        return ["FONT", code]

    def test_trois_commandes_fontaine_sans_choix_pas_de_devinette(self):
        for numero, code in (("04180", "FF-5-75GPD"), ("01834", "FF-5-Mini-75GPD"), ("04711", "FF-5-75GPD-M")):
            with self.subTest(numero=numero), patch.object(U, "create_maintenance_from_consumable_guess") as creer:
                self.fontaine(code)
                self.assertEqual(self.traiter({"M-E-OD": 1}, autres=["F-T33-C"],
                                              nom="SAL-ORD-2026-" + numero), "controle")
                self.assertEqual(self.db.set_value.call_args.args[2], {"custom_suivi_entretien": AP.CONTROLE})
                self.assertFalse(self.faites())
                creer.assert_not_called()

    def test_technicien_fontaine_seule_pas_de_preselection_choix_explicite(self):
        paire = self.fontaine()
        proposition, = AP.proposer("C", JOUR)["M-E-OD"]
        self.assertFalse(proposition["unique"])
        self.assertEqual([proposition["ms"], proposition["code"]], paire)
        so = SimpleNamespace(items=[frappe._dict(item_code="M-E-OD", qty=1)], customer="C")
        for selection in ([None], [[None, "AP-M-AJ-5-SM"]]):
            AP.memoriser(so, {"M-E-OD": selection}, JOUR)
            self.assertEqual(so.custom_suivi_entretien, AP.CONTROLE)
            self.assertEqual(self.traiter({"M-E-OD": 1}, json.loads(so.custom_appareils_entretien)), "controle")
        AP.memoriser(so, {"M-E-OD": [paire]}, JOUR)
        self.assertEqual(self.traiter({"M-E-OD": 1}, json.loads(so.custom_appareils_entretien)), "update")
        self.assertEqual(self.faites(), {"FONT"})

    def test_fontaine_et_osmoseur_sans_choix_puis_choix_explicite(self):
        paire = self.fontaine()
        self.parc.append(machine(AP1, CODES[AP1]))
        offres = AP.proposer("C", JOUR)["M-E-OD"]
        self.assertEqual([(o["ms"], o["unique"]) for o in offres], [(AP1, True), ("FONT", False)])
        self.assertEqual(self.traiter({"M-E-OD": 1}), "update")
        self.assertEqual(self.faites(), {AP1})
        self.assertEqual(self.traiter({"M-E-OD": 1}, {"M-E-OD": [paire]}, nom="AUTRE"), "update")
        self.assertEqual(self.faites(), {AP1, "FONT"})

    def test_bureau_choisit_fontaine_deja_suivie(self):
        paire = self.fontaine()
        so, vente = self.bureau()
        proposition, = B.proposer(so.name)
        self.assertEqual([[o["ms"], o["code"]] for o in proposition["options"]], [paire, [None, "AP-M-AJ-5-SM"]])
        with patch.object(U, "create_maintenance_from_consumable_guess") as creer:
            self.assertEqual(B.enregistrer(so.name, {"M-E-OD": [paire]}), AP.SOLDE)
            creer.assert_not_called()
        self.assertEqual(self.faites(), {"FONT"})
        self.assertEqual(json.loads(vente.custom_appareils_entretien), {"M-E-OD": [paire]})

    def test_bureau_cree_uniquement_sur_decision_et_garde_la_vraie_paire(self):
        self.fontaine()
        so, vente = self.bureau()
        code = "AP-M-AJ-5-SM"
        def nouvelle(client, jour, lignes, cfg):
            self.assertEqual(lignes[0]["item_code"], code)
            self.parc.append(dict(machine("NEUF", code), sales_order=so.name, start_date=jour, quantite=None))
            self.fiches["NEUF"] = fiche("NEUF", code, date(2027, 6, 12))
            return self.fiches["NEUF"]
        with patch.object(U, "_nouvel_echeancier", side_effect=nouvelle) as creer:
            with self.assertRaises(ValueError):
                B.enregistrer(so.name, {"M-E-OD": [[None, "AUTRE"]]})
            creer.assert_not_called()
            self.assertEqual(B.enregistrer(so.name, {"M-E-OD": [[None, code]]}), AP.SOLDE)
            self.assertEqual(json.loads(vente.custom_appareils_entretien), {"M-E-OD": [["NEUF", code]]})
            self.assertIn("NEUF", so.add_comment.call_args.args[1])
            self.assertEqual(self.faites(), {"NEUF"})
            self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "rien")
            creer.assert_called_once()

    def test_fiche_liee_a_la_commande_vente_ou_simple_entretien(self):
        paire = self.fontaine()
        so, _ = self.bureau()
        self.parc[0].update(sales_order=so.name, start_date=JOUR)
        with patch.object(U, "create_maintenance_from_consumable_guess") as creer:
            self.assertEqual(self.traiter({"M-E-OD": 1}), "controle")
            self.assertEqual([o["ms"] for o in B.proposer(so.name)[0]["options"]], [None])
            with self.assertRaises(ValueError):
                B.enregistrer(so.name, {"M-E-OD": [paire]})
            self.parc[0]["quantite"] = None
            self.assertEqual(self.traiter({"M-E-OD": 1}), "controle")
            self.assertEqual([o["ms"] for o in B.proposer(so.name)[0]["options"]], ["FONT", None])
            self.assertEqual(B.enregistrer(so.name, {"M-E-OD": [paire]}), AP.SOLDE)
            creer.assert_not_called()

    def test_bureau_reverifie_refus_annulation_et_parc_avant_creation(self):
        self.fontaine()
        so, _ = self.bureau()
        choix = {"M-E-OD": [[None, "AP-M-AJ-5-SM"]]}
        with patch.object(U, "create_maintenance_from_consumable_guess") as creer:
            for garde in ("clients_pas_de_systeme", "clients_echeancier_annule"):
                with patch.object(U, garde, return_value={"C": JOUR}), self.assertRaises(ValueError):
                    B.enregistrer(so.name, choix)
            self.parc.append(machine(AP1, CODES[AP1]))
            with self.assertRaises(ValueError):
                B.enregistrer(so.name, choix)
            creer.assert_not_called()
            self.db.set_value.assert_not_called()

    def test_non_reglage_decoche_autre_famille_choix_sans_creation(self):
        paire = self.fontaine()
        so, _ = self.bureau()
        RC.config.return_value = dict(CFG, echeancier_non_avec_entretien=0)
        U._client.return_value.custom_intéressé_par_le_service_entretien = "Non"
        self.assertEqual([o["ms"] for o in B.proposer(so.name)[0]["options"]], ["FONT"])
        self.assertEqual(B.enregistrer(so.name, {"M-E-OD": [paire]}), AP.SOLDE)
        self.assertEqual(self.faites(), {"FONT"})

    def test_deux_unites_affectees_a_deux_familles(self):
        so, _ = self.bureau(qte=2)
        self.assertEqual(B.enregistrer(so.name, {"M-E-OD": [[AP1, CODES[AP1]], [PF, CODES[PF]]]}), AP.SOLDE)
        self.assertEqual(self.faites(), {AP1, PF})

    def test_bureau_le_porte_filtre_accompagne_sans_absorber_le_surplus(self):
        so, vente = self.bureau(qte=3)
        ligne, = B.proposer(so.name)
        self.assertEqual((ligne["minimum"], ligne["quantite"], len(ligne["options"])), (2, 3, 3))
        choix = {"M-E-OD": [[AP1, CODES[AP1]], [AP2, CODES[AP2]]]}
        self.assertEqual(B.enregistrer(so.name, choix), AP.QUANTITE)
        self.assertEqual(json.loads(vente.custom_appareils_entretien), choix)
        self.assertEqual(self.faites(), {AP1, AP2, PF})
        self.fiches[PF].save.assert_called_once()

    def test_05019_bureau_choisit_une_seule_machine_trace_et_verrou(self):
        so, vente = self.bureau()
        proposition, = B.proposer(so.name)
        self.assertEqual([o["ms"] for o in proposition["options"]], [AP1, AP2, PF])
        self.assertEqual(proposition["quantite"], 1)
        so.check_permission.assert_called_once_with("read")
        choix = {"M-E-OD":[[AP2,CODES[AP2]]]}
        self.assertEqual(B.enregistrer(so.name, json.dumps(choix)), AP.SOLDE)
        frappe.get_doc.assert_any_call("Sales Order", so.name, for_update=True)
        self.assertEqual(json.loads(vente.custom_appareils_entretien), choix)
        self.assertIn(AP2, so.add_comment.call_args.args[1])
        self.fiches[AP1].save.assert_not_called()
        so.custom_suivi_entretien = vente.custom_suivi_entretien
        with self.assertRaises(ValueError):
            B.enregistrer(so.name, choix)
        self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "rien")
        self.fiches[AP2].save.assert_called_once()
        self.db.commit.assert_not_called()

    def test_bureau_ecarte_la_machine_posterieure_y_compris_a_l_enregistrement(self):
        so, _ = self.bureau()
        future = machine("FUTURE", CODES[AP1])
        future["start_date"] = "2026-12-13"
        self.parc.append(future)
        proposition, = B.proposer(so.name)
        self.assertEqual([o["ms"] for o in proposition["options"]], [AP1, AP2, PF])
        with self.assertRaises(ValueError):
            B.enregistrer(so.name, {"M-E-OD": [["FUTURE", CODES[AP1]]]})
        self.db.set_value.assert_not_called()
        for nom in (AP1, AP2):
            self.fiches[nom].save.assert_not_called()

    def test_bureau_droits_et_commandes_hors_perimetre(self):
        so, vente = self.bureau()
        self.droit.return_value = False
        with self.assertRaises(ValueError):
            B.proposer(so.name)
        self.droit.assert_called_once_with("Liste Appelle Entretien", "submit", ignore_share_permissions=True)
        with self.assertRaises(ValueError):
            B.enregistrer(so.name, {})
        self.droit.return_value = True
        vente.livraison_creee_le = date(2026,12,11)
        with self.assertRaises(ValueError):
            B.proposer(so.name)
        U.commandes_a_traiter.return_value = []
        with self.assertRaises(ValueError):
            B.proposer(so.name)
        self.db.set_value.assert_not_called()

    def test_bureau_deux_unites_deux_choix_valides_ou_aucun_solde(self):
        so, vente = self.bureau(qte=2)
        premier, second = [AP1,CODES[AP1]], [AP2,CODES[AP2]]
        for paires in ([], [premier], [premier,premier], [premier,[PF,CODES[AP2]]]):
            with self.assertRaises(ValueError):
                B.enregistrer(so.name, {"M-E-OD":paires})
        self.db.set_value.assert_not_called()
        self.assertEqual(B.enregistrer(so.name, {"M-E-OD":[premier,second]}), AP.SOLDE)
        for nom in (AP1,AP2):
            self.fiches[nom].save.assert_called_once()

    def test_bureau_reconnait_le_porte_filtre_seul_d_une_machine_deja_soldee(self):
        self.parc.pop()
        so, vente = self.bureau()
        choix = {"M-E-OD": [[AP1, CODES[AP1]]]}
        filtre = (PF, CODES[PF], JOUR)
        machine = (AP1, CODES[AP1], JOUR)
        for visites in ([filtre], [machine, (PF, CODES[PF], date(2026, 12, 11))]):
            self.db.sql.return_value = visites
            with self.assertRaises(ValueError):
                B._verifier_visites(vente, choix, FAMS)
        self.db.sql.return_value = [machine, filtre]
        self.fiches[PF].customer = "AUTRE"
        with self.assertRaises(ValueError):
            B._verifier_visites(vente, choix, FAMS)
        self.fiches[PF].customer = so.customer
        B._verifier_visites(vente, choix, FAMS)

    def test_bureau_complete_la_commande_mixte_sans_deuxieme_visite_du_porte_filtre(self):
        so, vente = self.bureau()
        so.items.append(frappe._dict(item_code="M-E-OC"))
        AP.livrees.return_value = {"M-E-OD": 1, "M-E-OC": 1}
        vente["items"] = "M-E-OD,,M-E-OC"
        vente.custom_appareils_entretien = json.dumps({"M-E-OD": [[AP1, CODES[AP1]]]})
        self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "update")
        self.assertEqual(vente.custom_suivi_entretien, AP.CONTROLE)
        self.assertEqual(self.faites(), {AP1, PF})
        so.custom_appareils_entretien = vente.custom_appareils_entretien
        self.db.sql.return_value = [(ms, CODES[ms], JOUR) for ms in self.faites()]
        self.assertEqual(B.enregistrer(so.name, {"M-E-OC": [[AP2, CODES[AP2]]]}), AP.SOLDE)
        self.assertEqual(self.faites(), {AP1, AP2, PF})
        for ms in self.faites():
            self.fiches[ms].save.assert_called_once()

    def test_bureau_ne_reaffecte_pas_une_visite_mais_accepte_son_accessoire_lie(self):
        so, vente = self.bureau()
        choix = {"M-E-OD":[[AP2,CODES[AP2]]]}
        self.db.sql.return_value = [(AP1, CODES[AP1], JOUR)]
        with self.assertRaises(ValueError):
            B.enregistrer(so.name, choix)
        self.db.set_value.assert_not_called()
        self.db.sql.return_value = [(AP2, AP.ACC.UV, JOUR)]
        with patch.object(AP.ACC, "liaison", return_value=(CODES[AP2], {AP.ACC.UV})):
            self.assertEqual(B.enregistrer(so.name, choix), AP.SOLDE)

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
