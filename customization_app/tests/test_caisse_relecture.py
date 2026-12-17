"""Relecture des paiements d'une journée comptée, sans site ni écriture."""
import json
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import caisse_cloture as CL
from customization_app import caisse_collecte as CC
from customization_app import caisse_paiements as CP
from customization_app import rapport_caisse_journaliere as R
from customization_app.tests.test_caisse_pdf import _cloture


def prise(nom, montant, mode="Espèces"):
    return {"name": nom, "mode": mode, "montant": montant}


def cloture(nom, date, prises, caisse="A"):
    return frappe._dict(name=nom, caisse=caisse, date_cloture=date, paiements_pris=json.dumps(prises))


class TestRelecture(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.has_column.return_value = True
        self.db.sql.side_effect = self.sql
        self.enterContext(patch.object(frappe, "get_all", return_value=[]))
        self.enterContext(patch.object(frappe.utils, "get_fullname", return_value="A"))
        self.enterContext(patch.object(R, "_exclusions", return_value=(set(), set())))
        self.enterContext(patch.object(CC, "peut_voir_toutes_les_caisses", return_value=True))
        self.enterContext(patch.object(R, "_depenses_caisse", return_value=[]))
        self.enterContext(patch.object(R, "_paiements_anciennes_commandes", side_effect=self.anciens))
        self.enterContext(patch("customization_app.caisse_garde.attributions", return_value={}))
        self.clotures, self.actuels = [], []
        self.liens = self.enterContext(patch.object(CP, "liens", return_value={}))

    def anciens(self, *args):
        return {"paiements": [dict(p) for p in self.actuels]}

    def sql(self, requete, valeurs, **kw):
        if "tabEmployee" in requete:
            return []
        self.assertIn("c.docstatus < 2", requete)
        cs = [c for c in self.clotures if valeurs[1] <= c.date_cloture <= valeurs[2]
              and (len(valeurs) < 4 or c.caisse == valeurs[3])]
        if "c.paiements_pris" in requete:
            return cs
        return [frappe._dict(name=p["name"], paid_amount=p["amount"], mode_of_payment=p["mode"],
                             cloture=c.name, caisse=c.caisse, date_cloture=c.date_cloture)
                for c in cs for p in self.actuels if self.liens.return_value.get(p["name"], {}).get("cloture") == c.name]

    def ajouter(self, nom, mt, jour, c=None, mode="Espèces", creation=None):
        self.actuels.append(dict(name=nom, mode=mode, amount=mt, date=jour, creation_date=creation or jour, saisi_par="A"))
        if c:
            self.liens.return_value[nom] = dict(cloture=c.name, caisse=c.caisse, date=c.date_cloture)

    def test_deux_cheques_apres_remise_en_banque(self):
        for j, montant, original, copie in (("04", 194, "08773", "08807"), ("14", 135.027, "08952", "09010")):
            jour = "2026-12-" + j
            prises = [prise(original, montant, "Chèque")]
            c = cloture("C", jour, prises)
            self.clotures, self.actuels = [c], []
            self.ajouter(copie, montant, "2026-12-16", c, "Chèque")
            data = R.get_data(jour, jour, "A")
            self.assertEqual(CP.pris_par(data, "A"), prises)
            self.assertEqual(data["recap"]["grand_total"], montant)
            self.assertEqual(data["comptages"][0]["relus"][0]["name"], copie)
            self.assertEqual(CL.pieces_attendues(data, "A")["Chèque"], {"nb": 1, "total": montant})

    def test_antidate_09019_avant_et_apres_prise(self):
        j1, j2 = "2026-12-15", "2026-12-16"
        self.clotures = [cloture("CLO-2434", j1, [])]
        self.ajouter("09019", 57, j1, creation=j2)
        for pris in (False, True):
            if pris:
                self.clotures.append(cloture("CLO-2483", j2, [prise("09019", 57)]))
                self.liens.return_value["09019"] = dict(cloture="CLO-2483", caisse="A", date=j2)
            avant = R.get_data(j1, j1, "A")
            self.assertEqual(avant["recap"]["grand_total"], 0)
            self.assertEqual(CC.activite_par_caisse(avant), {})
            for debut in (j1, j2):
                data = R.get_data(debut, j2, "A")
                self.assertEqual(data["recap"]["grand_total"], 57)
                self.assertEqual(CP.pris_par(data, "A"), [prise("09019", 57)])

    def test_annulation_sans_remplacement_et_pdf(self):
        jour = "2026-12-14"
        self.clotures = [cloture("C", jour, [prise("PE-annulee", 135)])]
        data = R.get_data(jour, jour, "A")
        self.assertEqual(data["recap"]["par_mode"], {"Espèces": 135})
        with patch.object(CL, "_traces", return_value={}), patch.object(frappe, "log_error", Mock()), \
                patch("booking_ristourne.impression.aqua_identite", return_value=frappe._dict(logo_url="")):
            html = CL._html_instantane(_cloture(caisse="A", name="C", date_cloture=jour), data)
        self.assertIn("Différences depuis le comptage", html)
        self.assertIn("PE-annulee", html)
        self.assertIn("135,000&nbsp;DT", html)

    def test_copie_corrigee_et_reouverture(self):
        jour = "2026-12-14"
        c = cloture("C", jour, [prise("PE", 100)])
        self.clotures = [c]
        self.ajouter("PE-1", 88, jour, c, "Chèque")
        data = R.get_data(jour, jour, "A")
        self.assertEqual(data["recap"]["par_mode"], {"Espèces": 100})
        self.assertEqual(data["comptages"][0]["relus"], [prise("PE-1", 88, "Chèque")])
        self.assertEqual(CP.pris_par(R._rapport(jour, jour, "A", figer=False), "A"), [prise("PE-1", 88, "Chèque")])

    def test_carte_corrigee_sous_le_meme_numero(self):
        jour = "2026-12-09"
        c = cloture("C", jour, [prise("08832", 281, "Carte de crédit")])
        self.clotures = [c]
        self.ajouter("08832", 286.7, jour, c, "Carte de crédit")
        data = R.get_data(jour, jour, "A")
        self.assertEqual(data["recap"]["grand_total"], 281)
        self.assertEqual(data["comptages"][0]["relus"][0]["montant"], 286.7)

    def test_filtre_multiple_ne_divulgue_pas_le_comptage_ecarte(self):
        jour = "2026-12-09"
        self.clotures = [cloture(x, jour, [prise("PE-" + x, 20)], x) for x in "ABC"]
        data = R.get_data(jour, jour, employes=["A", "B"])
        self.assertEqual(data["recap"]["grand_total"], 40)
        self.assertEqual([x["caisse"] for x in data["comptages"]], ["A", "B"])
        self.assertNotIn("PE-C", str(data))

    def test_sans_liste_fiable_garder_le_calcul_par_lien(self):
        jour = "2026-12-09"
        c = cloture("C", jour, [])
        self.clotures = [c]
        self.ajouter("PE", 70, jour, c)
        for c.paiements_pris in (None, "invalide", "{}", "[{}]"):
            data = R.get_data(jour, jour, "A")
            self.assertEqual(data["comptages"], [])
            self.assertEqual(data["recap"]["grand_total"], 70)
