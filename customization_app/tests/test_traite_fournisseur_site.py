"""Recette MariaDB du règlement fournisseur, sur mysite.localhost uniquement.

Depuis frappe-bench/sites, utiliser la recette DEV du n° 103. Chaque cas est
annulé intégralement, y compris les validations internes de payer_factures.
"""
import base64
from datetime import timedelta
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

import frappe
from frappe.utils import flt, getdate, nowdate

from bank_retenue_sync.bank import registry
from bank_retenue_sync.bank_retenue_sync.report.paiements_a_venir import paiements_a_venir
from bank_retenue_sync.expenses import journal, ordres
from customization_app import caisse_depenses as C, caisse_pieces, ma_caisse, rapport_caisse_journaliere as rapport


def _factures(jour):
    """Trois factures ouvertes, d'un même fournisseur, sur le compte de la caisse."""
    lignes = frappe.db.sql("""
        SELECT pi.name, pi.supplier, pi.posting_date, pi.outstanding_amount
          FROM `tabPurchase Invoice` pi JOIN tabSupplier s ON s.name = pi.supplier
         WHERE pi.docstatus = 1 AND pi.is_return = 0 AND pi.on_hold = 0 AND s.disabled = 0
           AND pi.company = %s AND pi.credit_to = %s AND pi.currency = 'TND'
           AND pi.outstanding_amount > 1 AND pi.posting_date <= %s
         ORDER BY pi.posting_date, pi.name""", (C.COMPANY, C.COMPTE_CREDITEURS, jour), as_dict=True)
    groupes = {}
    for ligne in lignes:
        groupe = groupes.setdefault(ligne.supplier, [])
        groupe.append(ligne)
        if len(groupe) == 3:
            return groupe
    # Après un rafraîchissement du DEV, il peut ne plus y avoir trois soldes ouverts.
    # Dans ce cas, créer trois achats de service éphémères, sans mouvement de stock.
    from bank_retenue_sync.achat import facture
    fournisseur = lignes[0].supplier if lignes else frappe.db.get_value("Supplier", {"disabled": 0})
    article = frappe.db.get_value("Item", {"disabled": 0, "is_purchase_item": 1, "is_stock_item": 0,
                                         "has_variants": 0, "is_fixed_asset": 0})
    if not fournisseur or not article:
        raise RuntimeError("Jeu DEV incomplet pour créer les factures de service.")
    achats = []
    with patch.object(facture, "controle_actif", return_value=False):
        for montant in (20, 30, 40.123):
            pi = frappe.new_doc("Purchase Invoice")
            pi.update(dict(company=C.COMPANY, supplier=fournisseur, credit_to=C.COMPTE_CREDITEURS,
                           posting_date=jour, bill_date=jour, due_date=jour, update_stock=0,
                           disable_rounded_total=1, bill_no="TEST103-" + uuid4().hex[:12]))
            pi.append("items", dict(item_code=article, qty=1, rate=montant,
                                    expense_account=C.COMPTE_DEPENSE_DEFAUT, cost_center=C.CC))
            pi.set_missing_values()
            pi.calculate_taxes_and_totals()
            pi.set("payment_schedule", [])
            pi.append("payment_schedule", dict(due_date=jour, invoice_portion=100,
                                               payment_amount=pi.grand_total, mode_of_payment="Espèces"))
            pi.insert(ignore_permissions=True)
            pi.submit()
            achats.append(pi.reload())
    return sorted(achats, key=lambda pi: (pi.posting_date, pi.name))


def _confirmer(nom, mouvement):
    # Le test fournit explicitement l'association. Aucune règle de libellé présumée.
    lire = ordres.ordres_en_attente
    with patch.object(ordres, "ordres_en_attente", side_effect=lambda: [o for o in lire() if o.name == nom]), \
            patch.object(journal, "_auto_submit_enabled", return_value=True):
        return ordres.confirmer_par_banque([dict(mouvement, ordre_traite=nom)])


class TestTraiteSite(unittest.TestCase):
    def setUp(self):
        if (getattr(frappe.local, "site", None) != "mysite.localhost" or not frappe.conf.developer_mode
                or not frappe.flags.recette_traite_103):
            self.skipTest("Lancer avec la recette DEV n° 103")
        self.enterContext(patch.object(frappe.db, "commit"))
        self.enterContext(patch.object(caisse_pieces, "avertissements", return_value=[]))
        self.enterContext(patch.object(caisse_pieces, "_code_attendu", return_value="test-103"))
        self.addCleanup(frappe.db.rollback)
        self.jour = getdate(nowdate())
        self.echeance = self.jour + timedelta(days=2)
        self.factures = _factures(self.jour)
        self.fournisseur = self.factures[0].supplier
        self.noms = [f.name for f in self.factures]
        self.montants = [flt(f.outstanding_amount, 3) for f in self.factures]
        self.total = flt(sum(self.montants), 3)
        self.traite = dict(mode=C.MODE_TRAITE, montant=self.total, echeance=str(self.echeance),
                           n_piece="001030000123", banque="BIAT")

    def _payer(self, lignes, code="test-103"):
        return C.payer_factures(self.fournisseur, list(reversed(self.noms)), lignes, code_sans_photo=code)

    def _soldees(self):
        for nom in self.noms:
            self.assertEqual(flt(frappe.db.get_value("Purchase Invoice", nom, "outstanding_amount"), 3), 0)
        self.assertFalse(set(self.noms).intersection(f.name for f in C.factures_a_payer()["factures"]))

    def _rapport(self, noms, especes):
        lignes = [l for l in rapport._depenses_caisse(self.jour, self.jour, {})
                  if l["name"] in noms]
        self.assertEqual(len(lignes), len(noms))
        self.assertEqual([l["montant"] for l in lignes if l["mode"] == C.MODE_TRAITE],
                         [flt(self.total - especes, 3)])
        periode = dict(comptage=None, remise=None, debut=self.jour, en_main=[], ecarts=[])
        solde = ma_caisse._especes(frappe.session.user, periode, {"depenses": {"lignes": lignes}}, [], self.jour)
        self.assertEqual(solde["depenses"], especes)

    def test_fifo_confirmation_et_deuxieme_passage_zitouna(self):
        self.traite["banque"] = "Zitouna"
        self._confirmation(C.COMPTE_ZITOUNA)

    def test_fifo_confirmation_et_deuxieme_passage_biat(self):
        self._confirmation(C.COMPTE_BIAT)

    def _confirmation(self, compte):
        banque = self.traite["banque"]
        autres = {t["ordre"]: t["banque"] for t in C.traites_en_attente()}
        piece, = self._payer([self.traite])["pieces"]
        je = frappe.get_doc("Journal Entry", piece["journal_entry"])
        self.assertEqual((je.docstatus, je.mode_of_payment, je.cheque_no, getdate(je.cheque_date)),
                         (1, C.MODE_PAIEMENT_TRAITE, self.traite["n_piece"], self.echeance))
        for ligne, nom, mt in zip(je.accounts[:-1], self.noms, self.montants, strict=True):
            self.assertEqual((ligne.account, ligne.party_type, ligne.party), (C.COMPTE_CREDITEURS, "Supplier",
                                                                             self.fournisseur))
            self.assertEqual((ligne.reference_type, ligne.reference_name, flt(ligne.debit_in_account_currency, 3)),
                             ("Purchase Invoice", nom, mt))
        self.assertEqual((je.accounts[-1].account, flt(je.accounts[-1].credit_in_account_currency, 3)),
                         (C.COMPTE_DECOUVERT, self.total))
        self.assertTrue(frappe.db.exists("Comment", dict(reference_doctype="Journal Entry", reference_name=je.name,
                                                        content=["like", "%dispense%"])))
        self._soldees()
        self._rapport([je.name], 0)
        nom, = piece["ordres_traites"]
        ordre = frappe.get_doc(ordres.DOCTYPE, nom)
        self.assertEqual((ordre.statut, ordre.type_depense, ordre.journal_entry, ordre.compte_banque,
                          getdate(ordre.date_prevue), flt(ordre.montant, 3)),
                         (ordres.STATUT_ATTENTE, C.MODE_TRAITE, je.name, compte, self.echeance, self.total))
        self.assertIn(C.MENTION_BANQUE + banque, je.user_remark)
        self.assertEqual({t["ordre"]: t["banque"] for t in C.traites_en_attente()}, {**autres, nom: banque})
        a_venir = paiements_a_venir._traites_a_echoir(frappe._dict())
        self.assertEqual([t["compte_banque"] for t in a_venir if t["ordre"] == nom], [compte])
        self.assertEqual([l["banque"] for l in rapport._depenses_caisse(self.jour, self.jour, {})
                          if l["name"] == je.name], [banque])
        debit = self.echeance + timedelta(days=1)
        reference = "TEST105" + uuid4().hex[:10].upper()
        simule = dict(date=debit, debit=self.total, reference=reference, operation="TEST105")
        cle, = registry.upsert_movements([simule], banque=banque)["cles"]
        m, = [l for l in registry.registry_as_movements(debit, debit, banque=banque) if l["reference"] == reference]
        self.assertEqual(m["banque"], banque)
        avant = frappe.db.count("Journal Entry")
        autre = "BIAT" if banque == "Zitouna" else "Zitouna"
        self.assertEqual(_confirmer(nom, dict(m, banque=autre))["en_attente"], 1)
        self.assertEqual(ordre.reload().statut, ordres.STATUT_ATTENTE)
        with patch.object(journal, "build_journal_entry", side_effect=ValueError("Échec simulé")):
            self.assertEqual(_confirmer(nom, m)["en_attente"], 1)
        self.assertEqual(ordre.reload().statut, ordres.STATUT_ATTENTE)
        self._soldees()
        res = _confirmer(nom, m)
        self.assertEqual(res["vires"], 1, res["detail"][0].get("erreur_reglement"))
        ordre.reload()
        self.assertEqual((ordre.statut, ordre.mouvement), (ordres.STATUT_VIRE, cle))
        transfert = frappe.get_doc("Journal Entry", ordre.journal_entry)
        self.assertEqual((transfert.docstatus, getdate(transfert.posting_date)), (1, debit))
        self.assertIn(je.name, transfert.user_remark)
        self.assertIn(nom, transfert.user_remark)
        self.assertEqual([(a.account, flt(a.debit, 3), flt(a.credit, 3)) for a in transfert.accounts],
                         [(C.COMPTE_DECOUVERT, self.total, 0), (compte, 0, self.total)])
        self.assertEqual({t["ordre"]: t["banque"] for t in C.traites_en_attente()}, autres)
        self.assertEqual(_confirmer(nom, m)["vires"], 0)
        self.assertEqual(frappe.db.count("Journal Entry"), avant + 1)
        self.assertEqual(je.reload().docstatus, 1)
        self.assertEqual([a.reference_name for a in je.accounts[:-1]], self.noms)
        self._soldees()
        self._rapport([je.name], 0)
        self.assertFalse(any(l["name"] == transfert.name for l in rapport._depenses_caisse(debit, debit, {})))

    def test_especes_et_traite_avec_photo(self):
        # Contenu unique pour que le rollback de Frappe ne touche aucun fichier préexistant.
        contenu = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
                                "0000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082") + uuid4().bytes
        photo = "data:image/png;base64," + base64.b64encode(contenu).decode()
        traite = dict(self.traite, montant=flt(self.total - 1, 3), photo=photo,
                      photo_nom="test103-" + uuid4().hex + ".png")
        pe, piece = self._payer([dict(mode="Espèces", montant=1), traite], code=None)["pieces"]
        je = frappe.get_doc("Journal Entry", piece["journal_entry"])
        paiement = frappe.get_doc("Payment Entry", pe["payment_entry"])
        self.assertEqual((paiement.docstatus, paiement.paid_from, paiement.paid_amount), (1, C.COMPTE_ESPECES, 1))
        self.assertEqual(flt(je.accounts[0].debit, 3), flt(self.montants[0] - 1, 3))
        fichier = frappe.db.get_value("File", dict(attached_to_doctype="Journal Entry",
                                                    attached_to_name=je.name, is_private=1), "file_url")
        self.assertTrue(fichier)
        chemin = Path(frappe.get_site_path(fichier.lstrip("/")))
        self.assertTrue(chemin.is_file())
        self._soldees()
        self._rapport([je.name, paiement.name], 1)
        frappe.db.rollback()
        self.assertFalse(chemin.exists())

    def test_refus_et_ordre_indisponible(self):
        avant = frappe.db.count("Journal Entry")
        for champs in (dict(n_piece="123"), dict(echeance=None), dict(echeance="2026-02-31"),
                       dict(banque=""), dict(banque="Autre")):
            with self.assertRaises(frappe.ValidationError):
                self._payer([dict(self.traite, **champs)])
        with self.assertRaisesRegex(frappe.ValidationError, "photo"):
            self._payer([self.traite], code=None)
        with self.assertRaisesRegex(frappe.ValidationError, "deux fois"):
            self._payer([self.traite, self.traite])
        self.assertEqual(frappe.db.count("Journal Entry"), avant)
        frappe.db.savepoint("ordre_absent")
        with patch.object(ordres, "creer_ordre", return_value=None), self.assertRaisesRegex(
                frappe.ValidationError, "ordre"):
            self._payer([self.traite])
        frappe.db.rollback(save_point="ordre_absent")
        self.assertEqual(frappe.db.count("Journal Entry"), avant)
        self.assertEqual([flt(frappe.db.get_value("Purchase Invoice", nom, "outstanding_amount"), 3)
                          for nom in self.noms], self.montants)

    def test_traite_de_depense_sans_facture(self):
        reg = dict(mode=C.MODE_TRAITE, montant=17.321, n_cheque="001030000456",
                   banque="Zitouna", echeance=str(self.echeance))
        lignes = [{"account": C.COMPTE_DEPENSE_DEFAUT, "cost_center": C.CC,
                   "debit_in_account_currency": reg["montant"]}] + C._lignes_credit([reg])
        depense = C._ecriture(lignes, "Test 103", [C.libelle_traite(reg)])
        nom, = C._ordres_traites([reg], depense, "Test 103")
        res = _confirmer(nom, dict(date=self.echeance, debit=reg["montant"], reference="TEST103DEP"))
        detail, = res["detail"]
        self.assertNotIn("erreur_reglement", detail)
        # Supprimée en dernière position de sa série, l'écriture rend son numéro (revert_series_if_last) :
        # la recréée peut porter le même nom. Ce qui doit disparaître, c'est la ligne sur le découvert.
        self.assertFalse(frappe.db.exists("Journal Entry Account",
                                          {"parent": depense.name, "account": C.COMPTE_DECOUVERT}))
        reglee = frappe.get_doc("Journal Entry", detail["je"])
        self.assertEqual((reglee.docstatus, getdate(reglee.posting_date)), (1, self.jour))
        self.assertEqual({a.account for a in reglee.accounts}, {C.COMPTE_ZITOUNA, C.COMPTE_DEPENSE_DEFAUT})
