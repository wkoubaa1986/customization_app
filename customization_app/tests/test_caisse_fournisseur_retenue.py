"""Fiche fournisseur d'une « Dépense avec facture » qui porte une retenue (demande utilisateur 10/12/2026).

Cas réel : LA TOLERIE MODERNE, 1 775,885 TTC, retenue 17,749, aucune fiche fournisseur — le certificat
restait « Incomplet » jusqu'à ce que quelqu'un crée la fiche à la main. La fiche se crée désormais à
l'enregistrement, avec les garde-fous des factures d'achat : matricule lu, et jamais de doublon en silence.

Convention : `unittest.TestCase` pur, la base est simulée.
"""
from __future__ import annotations

import inspect
import os
import unittest
from unittest import mock

from customization_app import caisse_defaire as CF
from customization_app import caisse_depenses as CD

MF = "1234567A/M/000"
DIALOGUE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "customize_erpnext", "page", "caisse_journaliere", "caisse_journaliere.js")


def _rapprochement(certain=None, candidats=()):
    return {"certain": certain, "motif": "", "candidats": list(candidats), "matricule": None}


PROCHE = {"name": "TOLERIE MODERNE SARL", "supplier_name": "TOLERIE MODERNE SARL", "tax_id": "", "score": 0.9}


class TestFournisseurPourRetenue(unittest.TestCase):
    def setUp(self):
        self.poser = mock.patch.object(CD, "_poser_matricule").start()
        self.creer = mock.patch.object(CD, "_supplier", return_value="LA TOLERIE MODERNE").start()
        self.exists = mock.patch.object(CD.frappe.db, "exists", return_value=True, create=True).start()
        self.addCleanup(mock.patch.stopall)

    def _rapprocher(self, **kw):
        return mock.patch.object(CD, "_rapprocher_fournisseur", return_value=_rapprochement(**kw))

    def test_matricule_lu_sans_fiche_proche_la_fiche_est_creee(self):
        with self._rapprocher():
            self.assertEqual(CD.fournisseur_pour_retenue("LA TOLERIE MODERNE", MF),
                             ("LA TOLERIE MODERNE", True))
        self.creer.assert_called_once_with("LA TOLERIE MODERNE", matricule=MF, nouveau=True)

    def test_sans_matricule_lu_aucune_fiche(self):
        with self._rapprocher():
            self.assertEqual(CD.fournisseur_pour_retenue("LA TOLERIE MODERNE", ""), (None, False))
        self.creer.assert_not_called()

    def test_fiche_proche_sans_reponse_ni_creation_ni_refus(self):
        with self._rapprocher(candidats=[PROCHE]):
            self.assertEqual(CD.fournisseur_pour_retenue("LA TOLERIE MODERNE", MF), (None, False))
        self.creer.assert_not_called()

    def test_fiche_proche_et_nouveau_fournisseur_confirme(self):
        with self._rapprocher(candidats=[PROCHE]):
            self.assertEqual(CD.fournisseur_pour_retenue("LA TOLERIE MODERNE", MF, nouveau=True),
                             ("LA TOLERIE MODERNE", True))

    def test_fiche_reconnue_avec_certitude_complete_son_matricule(self):
        with self._rapprocher(certain="TOLERIE MODERNE SARL"):
            self.assertEqual(CD.fournisseur_pour_retenue("LA TOLERIE MODERNE", MF),
                             ("TOLERIE MODERNE SARL", False))
        self.poser.assert_called_once_with("TOLERIE MODERNE SARL", MF)
        self.creer.assert_not_called()

    def test_fiche_choisie_a_l_ecran(self):
        with self._rapprocher() as r:
            self.assertEqual(CD.fournisseur_pour_retenue("LA TOLERIE MODERNE", MF, supplier="TOLERIE MODERNE SARL"),
                             ("TOLERIE MODERNE SARL", False))
        r.assert_not_called()
        self.poser.assert_called_once_with("TOLERIE MODERNE SARL", MF)

    def test_sans_nom_rien(self):
        self.assertEqual(CD.fournisseur_pour_retenue("  ", MF), (None, False))


class TestSupplierNouveau(unittest.TestCase):
    def test_nouveau_fournisseur_cree_malgre_les_fiches_proches(self):
        doc = mock.Mock(name="doc")
        doc.name = "LA TOLERIE MODERNE"
        with mock.patch.object(CD, "_rapprocher_fournisseur", return_value=_rapprochement(candidats=[PROCHE])), \
                mock.patch.object(CD.frappe, "get_doc", return_value=doc):
            self.assertEqual(CD._supplier("LA TOLERIE MODERNE", matricule=MF, nouveau=True), "LA TOLERIE MODERNE")
            doc.insert.assert_called_once()
            self.assertEqual(doc.tax_id, MF)

    def test_sans_reponse_les_fiches_proches_font_refuser(self):
        with mock.patch.object(CD, "_rapprocher_fournisseur", return_value=_rapprochement(candidats=[PROCHE])), \
                mock.patch.object(CD.frappe, "throw", side_effect=RuntimeError) as throw:
            with self.assertRaises(RuntimeError):
                CD._supplier("LA TOLERIE MODERNE", matricule=MF)
            throw.assert_called_once()


class TestProposition(unittest.TestCase):
    """Ce que la fenêtre annonce avant l'enregistrement."""

    def setUp(self):
        mock.patch.object(CD.frappe, "only_for", create=True).start()
        mock.patch.object(CD, "_compte_retenue", return_value="Retenue a la source achat - A&S").start()
        mock.patch.object(CD, "_controle_retenue", return_value={
            "retenue": 17.749, "net": 1758.136, "origine": "regle", "assujettie": True,
            "alerte_sans_retenue": False, "avertissements": []}).start()
        self.addCleanup(mock.patch.stopall)

    def _proposer(self, matricule=MF, candidats=(), nouveau=0, type_depense="Dépense avec facture"):
        with mock.patch.object(CD, "_rapprocher_fournisseur", return_value=_rapprochement(candidats=candidats)):
            return CD.proposition_retenue(type_depense, 1775.885, timbre=1, fournisseur="LA TOLERIE MODERNE",
                                          matricule=matricule, nouveau_fournisseur=nouveau)

    def test_la_fiche_sera_creee(self):
        r = self._proposer()
        self.assertTrue(r["fiche_a_creer"])
        self.assertEqual(r["avertissements"], [])
        self.assertIn("sera créée à l'enregistrement", r["infos"][0])
        self.assertIn(MF, r["infos"][0])

    def test_sans_matricule_le_message_le_dit(self):
        r = self._proposer(matricule="")
        self.assertNotIn("fiche_a_creer", r)
        self.assertIn("Aucune fiche fournisseur", r["avertissements"][0])
        self.assertIn("matricule fiscal n'a pas été lu", r["avertissements"][0])

    def test_fiche_proche_il_faut_choisir(self):
        r = self._proposer(candidats=[PROCHE])
        self.assertNotIn("fiche_a_creer", r)
        self.assertIn("ressemble", r["avertissements"][0])
        self.assertEqual(r["fournisseur_candidats"], [PROCHE])

    def test_nouveau_fournisseur_confirme(self):
        r = self._proposer(candidats=[PROCHE], nouveau=1)
        self.assertTrue(r["fiche_a_creer"])

    def test_facture_d_achat_cree_meme_sans_matricule_et_le_signale(self):
        r = self._proposer(matricule="", type_depense="Facture d'achat")
        self.assertTrue(r["fiche_a_creer"])
        self.assertIn("Matricule fiscal non lu", r["avertissements"][0])


class TestBranchement(unittest.TestCase):
    def test_creer_cree_la_fiche_et_prepare_le_certificat(self):
        src = inspect.getsource(CD.creer)
        self.assertIn("nouveau_fournisseur", inspect.signature(CD.creer).parameters)
        self.assertIn('if type_depense == "Dépense avec facture" and retenue > 0:', src)
        self.assertIn("fournisseur_pour_retenue(fournisseur, matricule, supplier", src)
        self.assertIn("_preparer_certificat(je.name, supplier)", src)
        self.assertIn('resultat["fournisseur_cree"] = fournisseur_cree', src)
        # La fiche naît AVANT l'écriture : un refus plus loin annule tout, fiche comprise.
        self.assertLess(src.index("fournisseur_pour_retenue("), src.index("je = _ecriture("))

    def test_corriger_et_refaire_transmettent_le_choix(self):
        for f in (CD.corriger, CF.refaire):
            self.assertIn("nouveau_fournisseur", inspect.signature(f).parameters)
            self.assertIn("nouveau_fournisseur=nouveau_fournisseur", inspect.getsource(f))

    def test_le_dialogue_envoie_le_choix_et_fait_choisir(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        self.assertIn("nouveau_fournisseur: etat.nouveau_fournisseur ? 1 : 0,", js)
        self.assertIn("etat.retenue_candidats = r.supplier ? [] : (r.fournisseur_candidats || []);", js)
        self.assertIn("r.message.fournisseur_cree", js)
        self.assertEqual(js.count("etat.nouveau_fournisseur = !choix;"), 6)


if __name__ == "__main__":
    unittest.main()
