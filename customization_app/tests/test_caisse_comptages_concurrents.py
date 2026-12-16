"""Deux rapports calculés avant la première prise. Sans site ni transaction réelle."""
import json
import unittest
from unittest import mock

import frappe

from customization_app import argent_liquide as AL
from customization_app import caisse_cloture as CL
from customization_app import caisse_collecte as CC
from customization_app import caisse_paiements as CP


def paiement(nom, montant, mode="Espèces", cloture=None):
    return frappe._dict(name=nom, mode_of_payment=mode, paid_amount=montant, custom_cloture_caisse=cloture)


def rapport(caisse, *paiements):
    lignes, totaux = [], {}
    for pe in paiements:
        mode = pe.mode_of_payment
        lignes.append(dict(name=pe.name, mode=mode, amount=pe.paid_amount))
        totaux[mode] = totaux.get(mode, 0) + pe.paid_amount
    return {"employees": [{"employe": caisse, "orders": [{"payments": lignes}]}],
            "recap": {"par_mode": totaux, "grand_total": sum(totaux.values())}}


class TestPrise(unittest.TestCase):
    def setUp(self):
        def refuser(message):
            raise frappe.ValidationError(message)

        self.db = self.enterContext(mock.patch.object(frappe, "db", mock.Mock()))
        self.db.has_column.return_value = True
        self.db.get_value.return_value = None
        self.enterContext(mock.patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(mock.patch.object(CL, "_", str))
        self.enterContext(mock.patch.object(frappe, "throw", refuser))

    def test_deux_rapports_une_prise_et_un_nouveau_calcul(self):
        partage = paiement("P2", 60, "Chèque")
        libre = paiement("P1", 40)
        # Les lectures sont déjà faites dans les DEUX transactions.
        a = rapport("A", partage)
        b = rapport("B", partage, libre)
        apres = rapport("B", libre)
        apres["employees"][0]["orders"][0]["payments"].append(
            dict(name="P2", mode="Chèque", amount=60, deja_compte={"cloture": "CLO-A"}))
        en_base = {p.name: p for p in (libre, partage)}
        docs = []

        def sql(requete, params, **kwargs):
            if "SELECT" in requete:
                # Seule la relecture verrouillée voit le lien posé après le calcul de B.
                self.assertIn("docstatus = 1", requete)
                self.assertIn("ORDER BY name FOR UPDATE", requete)
                self.assertEqual(params[0], tuple(sorted(params[0])))
                return [en_base[nom] for nom in params[0]]
            if "SET custom_cloture_caisse = %s" in requete:
                for nom in params[1]:
                    pe = en_base[nom]
                    if not pe.custom_cloture_caisse:
                        pe.custom_cloture_caisse = params[0]

        def document(champs):
            doc = frappe._dict(champs, name="CLO-" + champs["caisse"])
            doc.insert = mock.Mock()
            doc.db_set = lambda champ, valeur, **kwargs: doc.update({champ: valeur})
            docs.append(doc)
            return doc

        self.db.sql.side_effect = sql
        self.enterContext(mock.patch.object(frappe, "session", frappe._dict(user="test")))
        self.enterContext(mock.patch.object(frappe, "get_doc", side_effect=document))
        self.enterContext(mock.patch.object(CL, "get_data", side_effect=[a, b, apres]))
        for obj, nom, resultat in (
                (frappe, "only_for", None), (CL, "_controler_droits", None), (CL, "controle_ordre", None),
                (CL, "debut_periode", "2026-12-16"), (CL, "points_controle", []), (CL, "_ouverture", 0),
                (CL, "publier_justifications", None), (CL, "compte_pour_autrui", None), (CL, "_tiroir", None),
                (CL, "now_datetime", "2026-12-16 18:00:00"), (CC, "mode_validation", "double"),
                (CC, "config", {"photo_obligatoire": 0}), (CC, "caisses_partenaires", set()),
                (CC, "caisses_sous_traitants", set()), (CC, "enregistrer_photo_remise", None),
                (CC, "notifier_collecteurs", None), (CP, "orphelins", []), (AL, "apports", [])):
            self.enterContext(mock.patch.object(obj, nom, return_value=resultat))

        valider = CL.valider.__wrapped__
        valider("A", "2026-12-16", 0, especes_remises=0, cheques_montants="60")
        with self.assertRaisesRegex(frappe.ValidationError, "autre comptage.*P2.*recommencez"):
            valider("B", "2026-12-16", 40, especes_remises=40)
        self.assertEqual(len(docs), 1)
        self.assertIsNone(libre.custom_cloture_caisse)
        CC.enregistrer_photo_remise.assert_called_once()
        CC.notifier_collecteurs.assert_called_once()
        self.db.commit.assert_called_once()
        valider("B", "2026-12-16", 40, especes_remises=40)
        self.assertEqual(len(docs), 2)
        for doc, pe, especes, cheques in ((docs[0], partage, 0, 60), (docs[1], libre, 40, 0)):
            self.assertEqual(pe.custom_cloture_caisse, doc.name)
            self.assertEqual(json.loads(doc.paiements_pris),
                             [dict(name=pe.name, mode=pe.mode_of_payment, montant=pe.paid_amount)])
            self.assertEqual((doc.encaissements_especes, doc.solde_theorique, doc.total_cheques),
                             (especes, especes, cheques))
            self.assertEqual(doc.pointage_ecarts, 0)

    def test_reouverture_conserve_ses_paiements_sans_prendre_ceux_des_autres(self):
        lignes = [dict(name="P", mode="Chèque", montant=10.001)]
        self.db.sql.return_value = [paiement("P", 10.001, "Chèque", "CLO-A")]
        CL._verrouiller_paiements(lignes, "CLO-A")
        with self.assertRaisesRegex(frappe.ValidationError, "autre comptage"):
            CL._verrouiller_paiements(lignes, "CLO-B")

    def test_paiement_supprime_annule_ou_modifie_depuis_le_rapport(self):
        for actuel in ([], [paiement("P", 10.001)], [paiement("P", 10, "Chèque")]):
            with self.subTest(actuel=actuel):
                self.db.sql.return_value = actuel
                with self.assertRaisesRegex(frappe.ValidationError, "paiement P.*recommencez"):
                    CL._verrouiller_paiements([dict(name="P", mode="Espèces", montant=10)])

    def test_sans_paiement_pas_de_verrou(self):
        CL._verrouiller_paiements([])
        self.db.sql.assert_not_called()
