"""Retours de stock et passage au bureau, hors site et sans appel au transporteur."""
from inspect import unwrap
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app import retours_magasin as M


def _refuser(message, exc=frappe.ValidationError, **kwargs):
    raise exc(message)


def _article(nom="L1", code="A", qte=2, facteur=1, **options):
    return frappe._dict(name=nom, item_code=code, qty=qte, stock_qty=qte * facteur,
                        conversion_factor=facteur, against_sales_order="C", **options)


def _rendu(qte, cle="L1", statut=1):
    return frappe._dict(dn_detail=cle, item_code="A", stock_qty=-qte, docstatus=statut)


class TestStock(unittest.TestCase):
    def setUp(self):
        for contexte in (patch.object(frappe, "throw", _refuser), patch.object(M, "_", str)):
            contexte.start()
            self.addCleanup(contexte.stop)

    def test_decimales_et_conversion(self):
        l = _article(qte=2.75, facteur=3)
        M._quantites([l], [_rendu(0.75), _rendu(3, statut=0), _rendu(6, statut=2)])
        self.assertEqual(l.maximum, 2.5)
        choix = M._selection({"lignes": [l]}, [{"dn_detail": "L1", "qty": "0,125"}], "D", {"D"})
        self.assertEqual((choix["L1"]["qty"], choix["L1"]["stock"]), (0.125, 0.375))

    def test_lignes_distinctes_du_meme_article_et_retour_ancien_sans_detail(self):
        lignes = [_article(), _article("L2")]
        M._quantites(lignes, [_rendu(1), _rendu(1.5, None)])
        self.assertEqual([l.maximum for l in lignes], [1, 1.5])
        with self.assertRaisesRegex(frappe.ValidationError, "total"):
            M._selection({"lignes": lignes}, [{"dn_detail": l.name, "qty": 1} for l in lignes], "D", {"D"})

    def test_refus_saisie_forgee(self):
        l = _article()
        M._quantites([l], [_rendu(1)])
        demande = dict(dn_detail="L1", qty=1)
        for lignes in ([], [demande, demande], [dict(demande, dn_detail="autre")], [42],
                       *([dict(demande, qty=q)] for q in (2, 1.000001, 0, -1, "NaN", "inf", "non", None, 0.0000001))):
            with self.subTest(lignes=lignes), self.assertRaises(frappe.ValidationError):
                M._selection({"lignes": [l]}, lignes, "D", {"D"})
        with self.assertRaisesRegex(frappe.ValidationError, "entrepôt"):
            M._selection({"lignes": [l]}, [demande], "D", {"M"})

    def test_ensemble_entier_et_destinations_mixtes(self):
        lignes = [_article(ensemble=True, impose="M"), _article("L2", "B")]
        M._quantites(lignes, [])
        demandes = [dict(dn_detail=l.name, qty=1) for l in lignes]
        choix = M._selection({"lignes": lignes}, demandes, "D", {"D", "M"})
        self.assertEqual([choix[n]["entrepot"] for n in ("L1", "L2")], ["M", "D"])
        demandes[0]["qty"] = 0.5
        with self.assertRaisesRegex(frappe.ValidationError, "entier"):
            M._selection({"lignes": lignes}, demandes, "D", {"M", "D"})

    def test_composants_livres_seulement_dans_le_bon_stock(self):
        source = _article(ensemble=True)
        M._quantites([source], [])
        livraison = {"name": "BL", "lignes": [source], "packs": {"L1": [frappe._dict(item_code="P", qty=4)]}}
        choix = M._selection(livraison, [dict(dn_detail="L1", qty=1)], "D", {"D"})
        l = frappe._dict(name="R1", dn_detail="L1", item_code="A", warehouse="D", against_sales_order="C",
                         qty=-1, stock_qty=-1)
        p = frappe._dict(parent_detail_docname="R1", warehouse="D", item_code="P", qty=-2)
        doc = SimpleNamespace(items=[l], packed_items=[p], issue_credit_note=0, is_return=1, return_against="BL")
        M._verifier_bl(doc, livraison, choix)
        for composants in ([], [dict(p, qty=-4)], [dict(p, warehouse="M")], [dict(p, item_code="autre")]):
            doc.packed_items = [frappe._dict(c) for c in composants]
            with self.assertRaisesRegex(frappe.ValidationError, "composants"):
                M._verifier_bl(doc, livraison, choix)

    def test_sous_traitant_meme_responsable_et_simple_lecteur(self):
        for responsable, prestataire in ((False, None), (True, "employé")):
            with patch.object(M.S, "est_responsable", return_value=responsable), \
                    patch.object(M, "sous_traitant_courant", return_value=prestataire), \
                    patch.object(M.avoir_client, "peut_creer_avoir", return_value=False):
                for methode, args in [(M.rechercher, ("BL",)), (M.suivi, ()), (M.valider, ("BL", "-", []))]:
                    with self.assertRaises(frappe.PermissionError):
                        unwrap(methode)(*args)

    def test_renvois_et_double_clic_meme_partiel(self):
        etat = dict(name="BL", brouillon=None, echange=False, colis=False, version="-")
        with patch.object(M, "_responsable"), patch.object(M, "_livraisons") as lecture, \
                patch.object(frappe.utils, "get_link_to_form", return_value="LIEN VERS BROUILLON"):
            for cas, texte in [(dict(brouillon="B"), "LIEN VERS BROUILLON"), (dict(echange=True), "fiche du BL"),
                               (dict(colis=True), "Retour reçu"), (dict(version="R1"), "a changé")]:
                lecture.return_value = [dict(etat, **cas)]
                with self.assertRaisesRegex(frappe.ValidationError, texte):
                    unwrap(M.valider)("BL", "-", [dict(dn_detail="L1", qty=1)], "D")

    def test_un_bl_partiel_sans_modifier_la_commande_ni_creer_d_avoir(self):
        from customization_app import retour_aramex
        from erpnext.controllers import sales_and_purchase_return as erp

        l = _article()
        M._quantites([l], [])
        livraison = dict(name="BL", brouillon=None, echange=False, colis=False, version="-", packs={}, lignes=[l])
        ligne = frappe._dict(name="R1", dn_detail="L1", item_code="A", against_sales_order="C")
        doc = SimpleNamespace(items=[frappe._dict(dn_detail="autre"), ligne], packed_items=[1],
                              name="R", return_against="BL", is_return=1, issue_credit_note=1,
                              flags=frappe._dict(), insert=Mock())
        doc.set = lambda key, value: setattr(doc, key, value)
        doc.get, doc.as_dict = lambda key: getattr(doc, key, None), lambda: doc
        with patch.object(M, "_responsable"), patch.object(M, "_livraisons", return_value=[livraison]), \
                patch.object(M.S, "entrepots", return_value=[{"name": "D"}]), \
                patch.object(frappe, "new_doc", return_value=doc) as creation, \
                patch.object(frappe, "get_doc", return_value=doc) as relu, \
                patch.object(erp, "make_return_doc", return_value=doc) as mapper, \
                patch.object(M, "nowdate", return_value="2026-12-30"), patch.object(M, "nowtime", return_value="12:00"), \
                patch.object(retour_aramex, "_valider_bl_retour") as soumettre, \
                patch.object(M.avoir_client, "create_avoir_from_sales_order") as avoir:
            resultat = unwrap(M.valider)("BL", "-", [dict(dn_detail="L1", qty=0.25)], "D", " Note ")
        creation.assert_called_once_with("Delivery Note")
        mapper.assert_called_once_with("Delivery Note", "BL", target_doc=doc)
        # ERPNext compte la quantité rendue sur la commande seulement si les lignes sont relues.
        relu.assert_called_once_with(doc)
        doc.insert.assert_called_once_with(ignore_permissions=True)
        soumettre.assert_called_once_with(doc)
        avoir.assert_not_called()
        self.assertEqual(resultat, {"name": "R"})
        self.assertEqual((doc.items, doc.issue_credit_note, doc.instructions, doc.packed_items), ([ligne], 0, "Note", []))
        self.assertEqual((ligne.qty, ligne.warehouse, ligne.dn_detail), (-0.25, "D", "L1"))

    def test_ristourne_ramenee_a_la_part_rendue(self):
        """BL de 850 avec 54,843 de ristourne : rendre 2,5 ne doit pas reprendre toute la ristourne."""
        doc = SimpleNamespace(return_against="BL", discount_amount=-54.843)
        with patch.object(M, "frappe", Mock(db=Mock(get_value=Mock(return_value=850)))):
            self.assertAlmostEqual(M.ristourne_rendue(doc, [frappe._dict(qty=-1, rate=2.5)]), -0.161, 3)
            self.assertAlmostEqual(M.ristourne_rendue(doc, [frappe._dict(qty=-1, rate=850)]), -54.843, 3)
        with patch.object(M, "frappe", Mock(db=Mock(get_value=Mock(return_value=0)))):
            self.assertEqual(M.ristourne_rendue(doc, []), 0)

    def test_badge_bureau_seul_et_periode(self):
        liste = [dict(etat="Avant le suivi", date="2025-01-01"), dict(etat="À régler", date="2026-12-30")]
        with patch.object(M, "_responsable"), patch.object(M.S, "_societe", return_value="A"), \
                patch.object(M, "nowdate", return_value="2026-12-30"), patch.object(M, "_verifications"), \
                patch.object(M.avoir_retour, "lire_retours", return_value=(liste, 0)), \
                patch.object(M.avoir_client, "peut_creer_avoir") as bureau:
            bureau.return_value = False
            self.assertEqual(unwrap(M.suivi)(compteur=1), {})
            self.assertEqual(unwrap(M.suivi)(), {"retours": liste[1:]})
            bureau.return_value = True
            M._responsable.side_effect = AssertionError      # l'avoir ne demande pas le droit sur le stock
            self.assertEqual(unwrap(M.suivi)(compteur=1), {"a_faire": 1})
            self.assertEqual(unwrap(M.suivi)(historique=1)["retours"], liste[::-1])
