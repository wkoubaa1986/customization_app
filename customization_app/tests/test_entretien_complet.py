"""Entretien complet (06/12/2026) : un bon marqué « entretien complet » ne se retire que si la commande porte tous
les filtres DUS sur la machine de CE client ; un bon incomplet attend, il n'est jamais perdu.

Tests purs + le contrôle posé sur la commande : dans le contexte du site (jamais `bench run-tests`)."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from customization_app import bons_reduction as B
from customization_app import entretien_complet as EC


def piece(cle, statut):
    return {"cle": cle, "statut": statut}


class TestFiltresDus(unittest.TestCase):
    def test_les_filtres_de_sa_machine_seulement(self):
        # un 5 étapes : ni minéral ni alcalin — on ne les lui demande jamais
        detail = [piece("pp", "retard"), piece("udf", "bientot"), piece("cto", "ok"), piece("t33", "ancien"), piece("membrane", "retard")]
        self.assertEqual(EC.filtres_dus(detail), (True, ["pp", "udf", "t33"]))

    def test_dans_l_ordre_de_l_osmoseur(self):
        detail = [piece("alcalin", "retard"), piece("pp", "retard"), piece("mineral", "retard")]
        self.assertEqual(EC.filtres_dus(detail)[1], ["pp", "mineral", "alcalin"])

    def test_la_membrane_la_lampe_et_la_resine_n_en_font_pas_partie(self):
        self.assertEqual(EC.filtres_dus([piece("membrane", "retard"), piece("uv", "retard"), piece("resine", "retard")]), (False, []))

    def test_machine_inconnue(self):
        self.assertEqual(EC.filtres_dus([]), (False, []))
        self.assertEqual(EC.filtres_dus(None), (False, []))

    def test_tout_est_a_jour(self):
        self.assertEqual(EC.filtres_dus([piece("pp", "ok"), piece("t33", "ok")]), (True, []))


class TestGrandEntretien(unittest.TestCase):
    def test_un_filtre_annuel_du(self):
        self.assertIs(EC.annuel_du([piece("pp", "retard"), piece("t33", "bientot")]), True)
        self.assertIs(EC.annuel_du([piece("pp", "retard"), piece("t33", "ok"), piece("mineral", "ok")]), False)

    def test_sans_filtre_annuel_connu_on_ne_sait_pas(self):
        self.assertIsNone(EC.annuel_du([piece("pp", "retard")]))                    # porte-filtre, ou machine inconnue
        self.assertIsNone(EC.annuel_du([]))
        self.assertEqual(EC.ANNUELS, ("t33", "mineral", "alcalin"))                 # sa confirmation du 06/12/2026


class TestManquants(unittest.TestCase):
    def test_tout_y_est(self):
        self.assertEqual(EC.manquants(True, ["pp", "udf", "t33"], {"pp", "udf", "cto", "t33"}), [])

    def test_il_manque_le_t33(self):
        self.assertEqual(EC.manquants(True, ["pp", "udf", "t33"], {"pp", "udf"}), ["t33"])
        self.assertEqual(EC.manquants(True, ["pp", "t33"], set()), ["pp", "t33"])

    def test_rien_n_est_du_la_main_d_oeuvre_seule_suffit(self):
        self.assertEqual(EC.manquants(True, [], set()), [])

    def test_machine_inconnue_au_moins_un_filtre(self):
        self.assertEqual(EC.manquants(False, [], set()), ["filtre"])
        self.assertEqual(EC.manquants(False, [], {"membrane"}), ["filtre"])
        self.assertEqual(EC.manquants(False, [], {"pp"}), [])
        self.assertEqual(EC.manquants(False, [], {"pf:20"}), [])                    # une cartouche de porte-filtre compte

    def test_la_phrase(self):
        self.assertEqual(EC.noms(["pp", "udf", "t33"]), "PP, UDF et T33")
        self.assertEqual(EC.noms(["mineral"]), "minéral")
        self.assertEqual(EC.noms(["filtre"]), "au moins un filtre")
        self.assertEqual(EC.noms([]), "")


class TestLecture(unittest.TestCase):
    def test_une_panne_de_lecture_ne_bloque_jamais_la_commande(self):
        import frappe
        frappe.set_user("Administrator")
        with patch.object(EC.PC, "pour_clients", side_effect=RuntimeError("panne")), patch("frappe.log_error"):
            self.assertEqual(EC.etat_client("CLIENT-X"), {"connu": False, "dus": [], "annuel": None, "detail": []})
        self.assertFalse(EC.etat_client(None)["connu"])

    def test_le_controle_de_la_commande(self):
        doc = {"customer": "CLIENT-X", "transaction_date": "2027-01-12"}
        with patch.object(EC, "etat_client", return_value={"connu": True, "dus": ["pp", "t33"], "annuel": True, "detail": []}), \
                patch.object(EC, "_articles_de_la_commande", return_value=[("A", "g")]), \
                patch.object(EC.PC, "pieces_de_l_article", return_value={"pp"}):
            self.assertEqual(EC.controle_commande(doc), {"connu": True, "dus": ["pp", "t33"], "manque": ["t33"], "phrase": "T33"})


class TestBonSurLaCommande(unittest.TestCase):
    """Le bon « entretien complet » : posé si les filtres y sont, en attente sinon, refusé s'il est tapé quand même."""

    def setUp(self):
        import frappe
        frappe.set_user("Administrator")

    def test_un_bon_ordinaire_n_est_pas_concerne(self):
        with patch.object(EC, "controle_commande") as controle:
            self.assertIsNone(B._manque_pour_complet({}, {"type_reduction": B.MONTANT_FIXE, B.CHAMP_COMPLET: 0}))
            self.assertIsNone(B._manque_pour_complet({}, {"type_reduction": B.POURCENT_SITE, B.CHAMP_COMPLET: 1}))
            self.assertIsNone(B._manque_pour_complet({}, None))
        controle.assert_not_called()

    def test_le_bon_complet_dit_ce_qui_manque(self):
        bon = {"type_reduction": B.MO_OFFERTE, B.CHAMP_COMPLET: 1}
        with patch.object(EC, "controle_commande", return_value={"manque": ["t33"], "phrase": "T33"}):
            self.assertEqual(B._manque_pour_complet({}, bon), {"manque": ["t33"], "phrase": "T33"})
        with patch.object(EC, "controle_commande", return_value={"manque": [], "phrase": ""}):
            self.assertIsNone(B._manque_pour_complet({}, bon))

    def _commande(self):
        import frappe
        client = frappe.get_all("Customer", filters={"disabled": 0}, pluck="name", limit=1)[0]
        doc = frappe.new_doc("Sales Order")
        doc.customer = client
        doc.transaction_date = "2027-01-12"
        doc.append("items", {"item_code": "M-E-OD", "qty": 1, "rate": 25, "price_list_rate": 25})
        doc.flags.bon_sans_message = True
        return doc

    def _bon(self, nom, complet):
        import frappe
        return frappe._dict({"name": nom, "code": nom, "type_reduction": B.MONTANT_FIXE, "montant": 10, B.CHAMP_COMPLET: complet})

    def test_filtres_manquants_le_bon_attend_et_la_commande_passe(self):
        doc = self._commande()
        with patch.object(B, "bons_valides", return_value=[self._bon("AWTEST1", 1)]), patch.object(B, "_pris_ailleurs", return_value=False), \
                patch.object(B, "_bon_en_attente", return_value=None), \
                patch.object(EC, "controle_commande", return_value={"manque": ["t33", "mineral"], "phrase": "T33 et minéral"}):
            B.appliquer_sur_commande(doc)
        self.assertFalse(doc.get(B.CHAMP_BON))                                      # rien de posé, rien de perdu
        self.assertEqual(doc.flags.bon_incomplet["code"], "AWTEST1")
        self.assertEqual(doc.flags.bon_incomplet["phrase"], "T33 et minéral")
        self.assertEqual(doc.items[0].rate, 25)

    def test_un_bon_ordinaire_passe_devant_un_bon_complet_en_attente(self):
        doc = self._commande()
        vus = []

        def manque(d, bon):
            vus.append(bon.name)
            return {"manque": ["t33"], "phrase": "T33"} if bon.get(B.CHAMP_COMPLET) else None

        with patch.object(B, "bons_valides", return_value=[self._bon("AWTEST1", 1), self._bon("AWTEST2", 0)]), \
                patch.object(B, "_pris_ailleurs", return_value=False), patch.object(B, "_bon_en_attente", return_value=None), \
                patch.object(B, "_manque_pour_complet", side_effect=manque), \
                patch.object(B.frappe.db, "get_value", side_effect=RuntimeError("stop : bon choisi")):
            with self.assertRaises(RuntimeError):                                   # on s'arrête à la lecture du bon choisi
                B.appliquer_sur_commande(doc)
        self.assertEqual(doc.get(B.CHAMP_BON), "AWTEST2")
        self.assertEqual(vus, ["AWTEST1", "AWTEST2"])

    def test_la_phrase_du_bon_dit_la_condition(self):
        self.assertIn("entretien complet", B.texte_reduction(B.MONTANT_FIXE, 10, complet=True))
        self.assertEqual(B.texte_reduction(B.MONTANT_FIXE, 10, sms=True, complet=True), "10 DT de reduction (entretien complet)")
        self.assertEqual(B.texte_reduction(B.POURCENT_SITE, 10, complet=True), B.texte_reduction(B.POURCENT_SITE, 10))


if __name__ == "__main__":
    unittest.main()
