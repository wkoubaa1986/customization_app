"""Trois articles en mémoire, vrai moteur de conversion, sans site ni session."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe

from customization_app import report_acide_sel as report
from customization_app.report_acide_sel import ACHAT, KILO, SAC, SEL, UNITE_SAC
from customization_app.sessions_articles import conversion_unites as c, plan, unites
from customization_app.tests.test_changement_unite import fixture
from customization_app.tests.test_unite_meme_session import CopieSimulee


class TestReport(CopieSimulee):
    def setUp(self):
        super().setUp()
        self.site.conf = {}
        self.site.PermissionError = frappe.PermissionError
        self.site.get_roles = Mock(return_value=["System Manager"])
        self.site.enqueue = Mock()
        self.enterContext(patch.object(report, "frappe", self.site))
        self.enterContext(patch.object(report, "today", return_value="2026-12-15"))
        self.db.get_value.side_effect = self.lire
        self.state = fixture()
        self.state.update(autre={}, temoin=None, refus=[], alertes=["Vérifier la ligne hors historique."])
        rows = self.state["rows"] = {dt: {} for dt in self.state["rows"]}
        for code, (source, ancienne, _, _) in report.CIBLES.items():
            for dt, lignes in fixture()["rows"].items():
                if dt in (c.UOMS, "Item Price"):
                    continue
                for cle, ligne in lignes.items():
                    if cle == "j":
                        continue
                    nom = source if dt == "Item" else source + cle
                    ligne.update(name=nom, item_code=source, stock_uom=ancienne)
                    if "uom" in ligne:
                        ligne["uom"] = ancienne
                    if dt == "Item":
                        ligne.update(dict.fromkeys(report.FICHES[code]))
                        ligne.update(item_name=source, description="Avant", purchase_uom=None, sales_uom=None)
                    rows[dt][nom] = ligne
            for index, unite in enumerate({"S-S25": ("Pièce", "Unité"), SAC: ("Kg", "100 Gram", "Pièce"),
                                           KILO: ("100 Gram", "Pièce")}[code], 1):
                nom = source + str(index)
                rows[c.UOMS][nom] = dict(name=nom, parent=source, parenttype="Item", parentfield="uoms", idx=index,
                                         uom=unite, conversion_factor="1")
            for liste in (*report.VENTES, ACHAT):
                nom = source + liste
                montant = "2.3" if liste == ACHAT else "1.7"
                rows["Item Price"][nom] = dict(name=nom, price_list=liste, item_code=source, uom=ancienne,
                                                currency="TND", price_list_rate=montant, valid_from="2024-01-01",
                                                buying=int(liste == ACHAT), selling=int(liste != ACHAT))
        rows["Item"][SEL]["custom_seo_weight"] = "25"
        rows["Item"]["A-C-25kg"]["custom_seo_weight"] = "0.1"
        rows["Sales Invoice Item"][SEL + "i"].update(stock_uom="Unité", uom="Unité")
        rows["Bin"][SEL + "b"]["actual_qty"] = "-104"
        self.state["headers"]["Sales Invoice"]["F1"]["total_qty"] = "15"
        unites.snapshot.side_effect = self.snapshot
        self.checkpoint()

    def lire(self, dt, nom, champ, *, for_update):
        self.assertTrue(for_update)
        if dt == "Comment":
            return self.state["temoin"]
        self.assertEqual(dt, "Item")
        return self.state["rows"][dt].get(nom, {}).get(champ)

    def snapshot(self, article, cible):
        etat = deepcopy(self.state)
        for dt, lignes in etat["rows"].items():
            champ = "parent" if dt == c.UOMS else "item_code"
            etat["rows"][dt] = {n: r for n, r in lignes.items() if r[champ] == article}
        etat["unites"] = {r["uom"]: {} for r in etat["rows"][c.UOMS].values()}
        etat["unites"][cible] = {}
        return etat

    def get_doc(self, dt, name=None, **kw):
        if isinstance(dt, dict) and dt["doctype"] == "Comment":
            return SimpleNamespace(insert=lambda set_name: self.state.update(temoin=set_name))
        doc = super().get_doc(dt, name, **kw)
        if dt == "Item":
            lignes = self.state["rows"][c.UOMS]
            doc.uoms = [SimpleNamespace(**u) for u in lignes.values() if u["parent"] == name]
            doc.remove = lambda enfant: lignes.pop(enfant.name)
        return doc

    def test_apercu_exhaustif_sans_ecriture(self):
        bilan = report.reporter()
        self.assertFalse(bilan["applique"] or bilan["refus"])
        self.assertEqual(self.state, self.committed[0])
        self.assertFalse(self.events or self.notes)
        self.db.set_value.assert_not_called()
        self.site.enqueue.assert_not_called()
        self.assertEqual(plan.canonical(bilan), plan.canonical(report.reporter("0")))
        for terme in ("SKU", "01 h 45", "product-search", "02 h"):
            self.assertIn(terme, " ".join(bilan["effets"]))
        kg, sel, sac = (bilan["articles"][code] for code in (KILO, SEL, SAC))
        self.assertEqual(kg["code_avant"], "A-C")
        self.assertEqual(len(kg["champs"]), 14)
        self.assertEqual(kg["conversion"]["stock"][0]["apres"], "23.65")
        self.assertEqual(kg["conversion"]["stock"][0]["valeur"], "127.71")
        tarif = kg["prix"]["A-C" + ACHAT]
        self.assertEqual((tarif["avant"], tarif["apres_conversion"], tarif["apres"]), ("2.3", "23", "5.4"))
        self.assertEqual({t["apres"] for t in sac["prix"].values()}, {"135", "250"})
        self.assertEqual(sac["champs"]["custom_seo_weight"], dict(avant="0.1", apres=25))
        for article in (kg, sel, sac):
            self.assertEqual(article["unites_a_retirer"], {})
        self.assertEqual(kg["unites_a_verifier_sans_retrait"]["A-C2"], dict(unite="Pièce", facteur="0.1"))
        self.assertEqual(sel["unites_a_verifier_sans_retrait"][SEL + "2"], dict(unite="Unité", facteur="1"))
        self.assertEqual(sel["conversion"]["historique_equivalent"], {"Unité": 1})
        self.assertEqual(sel["conversion"]["alertes"], self.state["alertes"])
        facture, = [g for g in bilan["detail_conversions"] if g["doctype"] == "Sales Invoice"]
        self.assertEqual(facture["apres"], {"total_qty": "10.5"})

    def test_recalcul_lot_et_seconde_execution_meme_apres_changement_tarif(self):
        report.reporter()
        rows = self.state["rows"]
        rows["Bin"]["A-Cb"].update(actual_qty="311", stock_value="167.94")
        bilan = report.reporter("1")
        self.assertTrue(bilan["applique"])
        self.assertEqual(bilan["articles"][KILO]["conversion"]["stock"][0]["avant"], "311")
        self.assertEqual(set(rows["Item"]), {SEL, SAC, KILO})
        self.assertEqual(rows["Bin"]["A-Cb"]["actual_qty"], "31.1")
        self.assertEqual(rows["Bin"]["A-Cb"]["stock_value"], "167.94")
        self.assertEqual(rows["Bin"][SEL + "b"]["actual_qty"], "-104")
        self.assertEqual(rows["Stock Ledger Entry"]["A-Cl"]["qty_after_transaction"], "23.65")
        self.assertEqual(rows["Sales Invoice Item"][SEL + "i"]["uom"], UNITE_SAC)
        self.assertEqual(rows["Sales Invoice Item"]["A-Ci"]["amount"], "8.5")
        self.assertEqual(self.state["headers"]["Sales Invoice"]["F1"]["grand_total"], "200")
        self.assertEqual(rows["Item"][KILO]["custom_seo_slug"], "acide-citrique-monohydrate-1-kg-ensign-e330")
        self.assertEqual(rows["Item"][KILO]["weight_per_unit"], 1)
        self.assertEqual(rows["Item"][SAC]["custom_seo_weight"], 25)
        for code, attendu in ((SEL, {UNITE_SAC: "1", "Unité": "1"}),
                              (SAC, {UNITE_SAC: "1", "100 Gram": "1", "Pièce": "1"}),
                              (KILO, {"Kg": "1", "100 Gram": "0.1", "Pièce": "0.1"})):
            self.assertEqual({u["uom"]: u["conversion_factor"] for u in rows[c.UOMS].values()
                              if u["parent"] == code}, attendu)
        for ligne in rows["Item Price"].values():
            achat = ligne["price_list"] == ACHAT
            self.assertEqual(ligne["price_list_rate"], {SAC: "135" if achat else "250", KILO: "5.4" if achat else "17",
                                                        SEL: "2.3" if achat else "1.7"}[ligne["item_code"]])
        self.assertEqual(len(self.events), 2)
        self.assertTrue(self.site.enqueue.call_args.kwargs["enqueue_after_commit"])
        self.db.commit.assert_not_called()
        rows["Item Price"]["A-C" + ACHAT]["price_list_rate"] = "6"
        trace = deepcopy((self.state, self.notes, self.events))
        self.assertTrue(report.reporter(1)["deja_applique"])
        self.assertEqual(trace, (self.state, self.notes, self.events))
        self.site.enqueue.assert_called_once()

    def test_etat_deja_converti_sans_temoin_pas_de_seconde_conversion(self):
        report.reporter(1)
        self.state["temoin"] = None
        trace = deepcopy(self.state)
        self.assertTrue(report.reporter(1)["deja_applique"])
        self.assertEqual(trace, self.state)
        self.state["rows"]["Item Price"]["A-C" + ACHAT]["price_list_rate"] = "23"
        self.assertTrue(report.reporter(1)["applique"])
        self.assertEqual(self.state["rows"]["Item Price"]["A-C" + ACHAT]["price_list_rate"], "5.4")
        self.assertEqual(len(self.events), 2)

    def test_autre_facteur_et_unite_supplementaire_conserves(self):
        lignes = self.state["rows"][c.UOMS]
        lignes["A-C2"]["conversion_factor"] = "2"
        lignes["plus"] = dict(lignes["A-C2"], name="plus", idx=3, uom="Carton", conversion_factor="50")
        bilan = report.reporter(1)["articles"][KILO]
        self.assertFalse(bilan["unites_a_retirer"])
        self.assertEqual(bilan["unites_a_verifier_sans_retrait"]["A-C2"]["facteur"], "0.2")
        self.assertEqual(lignes["plus"]["conversion_factor"], "5")

    def test_tarifs_personnels_expires_et_futurs_hors_forcage(self):
        tarifs = self.state["rows"]["Item Price"]
        tarifs["piece"] = dict(tarifs["A-C" + ACHAT], name="piece", uom="Pièce", customer="Client")
        for cle, cas in enumerate((dict(customer="Client"), dict(supplier="Fournisseur"), dict(batch_no="Lot"),
                                  dict(valid_from="2026-12-16"), dict(valid_upto="2026-12-14"))):
            tarifs[str(cle)] = dict(tarifs["A-C" + ACHAT], name=str(cle), **cas)
        report.reporter(1)
        self.assertEqual((tarifs["piece"]["uom"], tarifs["piece"]["price_list_rate"]), ("Pièce", "2.3"))
        for n in range(5):
            self.assertEqual(tarifs[str(n)]["price_list_rate"], "23")

    def test_refus_sans_aucune_ecriture(self):
        for cas in ("tarif absent", "tarif double", "devise", "code occupé", "stock inattendu", "refus moteur",
                    "article absent", "unité du tarif général", "champ absent"):
            with self.subTest(cas=cas):
                self.rollback()
                rows = self.state["rows"]
                tarifs = rows["Item Price"]
                prix = tarifs["A-C" + ACHAT]
                if cas == "tarif absent":
                    del tarifs[prix["name"]]
                elif cas == "tarif double":
                    tarifs["bis"] = dict(prix, name="bis", valid_from="2026-12-01")
                elif cas == "devise":
                    prix["currency"] = "EUR"
                elif cas == "code occupé":
                    rows["Item"][SAC] = dict(item_code=SAC, stock_uom=UNITE_SAC)
                elif cas == "stock inattendu":
                    rows["Item"]["A-C"]["stock_uom"] = "Sac"
                elif cas == "refus moteur":
                    rows["Stock Ledger Entry"]["A-Cl"]["stock_uom"] = "Inconnue"
                elif cas == "article absent":
                    del rows["Item"][SEL]
                elif cas == "unité du tarif général":
                    prix["uom"] = "Pièce"
                else:
                    del rows["Item"]["A-C"]["custom_seo_title"]
                self.assertTrue(report.reporter()["refus"])
                with self.assertRaisesRegex(ValueError, "Report refusé"):
                    report.reporter(1)
                self.db.set_value.assert_not_called()
                self.assertFalse(self.notes or self.events)

    def test_rollback_si_commit_intermediaire_ou_erreur_apres_renommages(self):
        for erreur in (lambda: self.db.commit(), lambda: self.state["rows"]["Bin"]["A-Cb"].update(stock_value="999"),
                       lambda: self.state["rows"]["Item Price"]["A-C" + ACHAT].update(price_list_rate="20")):
            with self.subTest(erreur=erreur):
                original = self.save
                def modifier(dt, name, fields):
                    original(dt, name, fields)
                    if name == "A-C" + ACHAT:
                        erreur()
                with patch.object(self, "save", side_effect=modifier), self.assertRaises((ValueError, RuntimeError)):
                    report.reporter(1)
                self.assertEqual(self.state, self.committed[0])
                self.assertFalse(self.notes)
                self.site.enqueue.assert_not_called()
        self.assertEqual(self.db.rollback.call_count, 3)

    def test_droits_copie_et_option_explicite(self):
        self.site.get_roles.return_value = ["Assistant Articles"]
        for mode in (0, 1):
            with self.assertRaises(frappe.PermissionError):
                report.reporter(mode)
        self.site.session.user = "Administrator"
        self.site.conf["articles_session_id"] = "copie"
        with self.assertRaises(frappe.PermissionError):
            report.reporter(1)
        self.site.conf.clear()
        for mode in (True, "oui", "01", 2, None):
            with self.assertRaises(ValueError):
                report.reporter(mode)
        self.db.get_value.assert_not_called()
        self.assertFalse(report.reporter()["refus"])

    def test_recette_complete_sur_donnees_simulees(self):
        from customization_app.tests import check_report_acide_sel as controle
        self.site.local.site = controle.SITE
        self.db.exists.side_effect = lambda dt, nom: self.lire(dt, nom, "name", for_update=True)
        self.db.transaction_writes = 0
        with patch.object(controle, "frappe", self.site), patch("builtins.print"):
            controle.recette()
            self.assertEqual(self.state, self.committed[0])
            self.db.rollback.assert_called_once()
            self.site.local.site = "autre.localhost"
            with self.assertRaises(RuntimeError):
                controle.recette()
