"""Règlement du retour hors site. Documents en mémoire, sans soumettre de vente en DEV."""
from copy import deepcopy
from inspect import unwrap
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import avoir_client as AC, avoir_retour as A, dette_reglement_retour as D
from customization_app import reglement_retour as R, retours_magasin as M, paiement_references


def _refuser(message, exc=frappe.ValidationError, **kwargs):
    raise exc(message)


def _dette(montant, document="C", jour="2026-10-10", piece="P", origine=None):
    return dict(avant=montant, document=document, date=jour, piece=piece, origine=origine)


def _vente(recu=500, dette=0, autres=()):
    return frappe._dict(name="C", customer="X", recu=recu, dette=dette, grand_total=500, emis={}, factures=[],
                        dettes=([_dette(dette)] if dette else []) + list(autres))


def _bl(n):
    ligne = frappe._dict(name="L" + n, item_code="A", against_sales_order="C", so_detail="I", rate=120,
                         conversion_factor=1, maximum=3, stock_disponible=3, ensemble=False)
    return dict(name=n, version="-", date="2026-12-30", lignes=[ligne], brouillon=None, echange=False, colis=False)


class TestApercu(unittest.TestCase):
    def setUp(self):
        self.so = SimpleNamespace(name="C", customer="X", company="S", customer_name="Nom",
                                  items=[frappe._dict(name="I", item_code="A", rate=100, conversion_factor=1)])
        self.ventes = {"C": _vente()}
        self.lignes = [dict(dn_detail="L1", qty=1)]
        self.retours = []
        for contexte in (
                patch.object(frappe, "throw", _refuser), patch.object(M, "_", str),
                patch.object(AC, "peut_creer_avoir", return_value=True),
                patch.object(M, "acces_retours", return_value=True),
                patch.object(M, "_livraisons", return_value=[_bl("1"), _bl("2")]),
                patch.object(R, "_commande", return_value=self.so),
                patch.object(A, "_commandes", return_value=self.ventes),
                patch.object(A, "lire_retours", return_value=(self.retours, 0)),
                patch.object(R, "nowdate", return_value="2026-12-31")):
            contexte.start()
            self.addCleanup(contexte.stop)

    def test_cinq_cas(self):
        for recu, dette, autre, diminuee, avoir in [(500, 0, 0, 0, 100), (450, 50, 0, 50, 50),
                                                    (0, 500, 0, 100, 0), (500, 0, 60, 60, 40), (0, 0, 60, 0, 0)]:
            self.ventes["C"] = _vente(recu, dette, [_dette(autre, "B")] if autre else [])
            a = unwrap(R.apercu)("C", self.lignes)
            self.assertEqual((a["dette_diminuee"], a["avoir"], a["valeur"]), (diminuee, avoir, diminuee + avoir))
            self.assertEqual(bool(a["raison"]), not recu and not dette)

    def test_facture_puis_autres_de_la_plus_ancienne_a_la_plus_recente(self):
        v = _vente(470, autres=[_dette(15, "B", "2026-05-01", "Q"), _dette(10, "A", "2026-01-01", "R"),
                               _dette(30, "F")])
        v.factures = [dict(name="F", numero="2755")]
        v.dette = 30
        self.ventes["C"] = v
        a = unwrap(R.apercu)("C", self.lignes, montant="50,005")
        self.assertEqual(a["factures"], v.factures)
        self.assertEqual([(d["document"], d["apres"], d["cette_vente"]) for d in a["dettes"]],
                         [("F", 0, True), ("A", 0, False), ("B", 4.995, False)])
        self.assertEqual((a["maximum"], a["valeur"], a["avoir"]), (100, 50.005, 0))

    def test_facture_du_mois_la_dette_de_cette_commande_d_abord(self):
        # BEN Sassi, 31/12/2026 : dix commandes sur une facture, la plus ancienne dette venait d'une autre commande.
        v = _vente(0, autres=[_dette(20, "F", "2026-11-13", "Q", "AUTRE"), _dette(60, "F", "2026-12-15", "R", "C"),
                              _dette(500, "Z", "2026-01-01", "S", "Z")])
        v.factures, v.dette = [dict(name="F", numero="2755")], 80
        self.ventes["C"] = v
        a = unwrap(R.apercu)("C", montant=80)
        self.assertEqual([(d["commande"], d["diminution"]) for d in a["dettes"]], [("C", 60), ("AUTRE", 20)])

    def test_aramex_aucun_reglement_mais_stock_autorise(self):
        self.ventes["C"] = _vente(0)
        self.ventes["C"].aramex = 500
        a = unwrap(R.apercu)("C", self.lignes)
        self.assertIn("Aramex", a["raison"])
        with patch.object(M, "valider", return_value=dict(name="R")), patch.object(AC, "_brouillon") as je:
            fait = unwrap(R.regler)("C", a["empreinte"], self.lignes, versions={"1": "-"})
        self.assertEqual(fait["bl_retours"], ["R"])
        je.assert_not_called()

    def test_prix_commande_quantites_plafond(self):
        lignes = '[{"dn_detail":"L1","qty":"0,25","prix":2000}]'
        a = unwrap(R.apercu)("C", lignes)
        self.assertEqual((a["valeur"], a["maximum"]), (25, 25))
        for montant in (0, -1, "NaN", "inf", "25.001", "4.0001", True):
            with self.assertRaises(frappe.ValidationError):
                unwrap(R.apercu)("C", lignes, montant=montant)
        for erreur in ([], self.lignes * 2, [dict(dn_detail="Autre", qty=1)], [dict(dn_detail="L1", qty=4)]):
            with self.assertRaises(frappe.ValidationError):
                unwrap(R.apercu)("C", erreur)

    def test_stock_seul_et_bureau_seul(self):
        with patch.object(AC, "peut_creer_avoir", return_value=False), patch.object(R.S, "magasin", return_value="M"), \
                patch.object(R.S, "entrepots", return_value=[]):
            ctx = unwrap(R.preparer)("C")
            self.assertTrue(ctx["recevoir"])
            self.assertFalse(ctx["regler"])
            self.assertEqual(ctx["livraisons"][0]["lignes"][0]["prix"], 100)
            for fn, args in [(R.apercu, ("C",)), (R.regler, ("C", "ancienne"))]:
                with self.assertRaises(frappe.PermissionError):
                    unwrap(fn)(*args, bl_retour="R")
        self.retours.append(dict(name="R", etat="À régler", reste=101, a_regler=100, attend=0, raison="", deja=0))
        with patch.object(M, "acces_retours", return_value=False):
            self.assertEqual(unwrap(R.preparer)("C")["livraisons"], [])
            for fn, args in [(R.apercu, ("C",)), (R.regler, ("C", "ancienne"))]:
                with self.assertRaises(frappe.PermissionError):
                    unwrap(fn)(*args, lignes=self.lignes)
            self.assertEqual(unwrap(R.apercu)("C", bl_retour="R")["valeur"], 100)
            with patch.object(AC, "peut_creer_avoir", return_value=False), self.assertRaises(frappe.PermissionError):
                unwrap(R.preparer)("C")

    def test_dette_sans_affectation_a_verifier_avant_de_crediter(self):
        self.ventes["C"].non_affectee = True
        with self.assertRaisesRegex(frappe.ValidationError, "affectée"):
            unwrap(R.apercu)("C", montant=10)

    def test_sans_retour_motif_et_dette_prioritaire(self):
        self.ventes["C"] = _vente(450, 50)
        a = unwrap(R.apercu)("C", montant=60)
        self.assertEqual((a["dette_diminuee"], a["avoir"]), (50, 10))
        with self.assertRaisesRegex(frappe.ValidationError, "motif"):
            unwrap(R.regler)("C", a["empreinte"], montant=60, motif=" ")
        self.assertFalse(hasattr(AC.create_avoir_from_sales_order, "__wrapped__"))

    def test_empreinte_et_versions_avant_toute_ecriture(self):
        a = unwrap(R.apercu)("C", self.lignes)
        with patch.object(M, "valider") as creer:
            for demande in [dict(lignes=self.lignes, versions={"1": "ancien"}),
                            dict(lignes=[dict(dn_detail="L2", qty=1)]), dict(lignes=self.lignes, montant=90)]:
                with self.assertRaisesRegex(frappe.ValidationError, "changé"):
                    unwrap(R.regler)("C", a["empreinte"], **demande)
            self.ventes["C"].dettes = [_dette(15, "B")]
            with self.assertRaisesRegex(frappe.ValidationError, "changé"):
                unwrap(R.regler)("C", a["empreinte"], self.lignes, versions={"1": "-"})
            creer.assert_not_called()

    def test_renvoi_sans_bl_et_retours_successifs(self):
        a = unwrap(R.apercu)("C", montant=25)
        self.ventes["C"].emis["J"] = 25
        with self.assertRaisesRegex(frappe.ValidationError, "changé"):
            unwrap(R.regler)("C", a["empreinte"], montant=25, motif="Geste")
        v = self.ventes["C"] = _vente(350, 150)
        a = unwrap(R.apercu)("C", self.lignes)
        self.assertEqual((a["dette_diminuee"], a["avoir"]), (100, 0))
        v.update(recu=350, compense=100, dette=50, dettes=[_dette(50)], emis={"J": 100})
        b = unwrap(R.apercu)("C", self.lignes)
        self.assertEqual((b["dette_diminuee"], b["avoir"]), (50, 50))
        self.assertEqual(A.disponible(v), 400)
        self.retours.append(dict(name="R", etat="Réglé", a_regler=0, attend=0))
        with self.assertRaisesRegex(frappe.ValidationError, "déjà réglé"):
            unwrap(R.apercu)("C", bl_retour="R")

    def test_deux_bl_en_un_geste_et_baisse_repartie(self):
        lignes = self.lignes + [dict(dn_detail="L2", qty=2)]
        a = unwrap(R.apercu)("C", lignes, montant=200)
        with patch.object(M, "valider", side_effect=[dict(name="R1"), dict(name="R2")]) as valider, \
                patch.object(A, "retours", return_value=[dict(name="R1", plafond=100), dict(name="R2", plafond=200)]), \
                patch.object(AC, "_brouillon", side_effect=[frappe._dict(name="J1"), frappe._dict(name="J2")]) as je, \
                patch.object(D, "enregistrer", return_value={"J1": {"dette": 0}, "J2": {"dette": 0}}) as ecrire, patch.object(A, "tracer"):
            fait = unwrap(R.regler)("C", a["empreinte"], lignes, montant=200, versions='{"1":"-","2":"-"}')
        self.assertEqual(fait["bl_retours"], ["R1", "R2"])
        self.assertEqual(fait["journal_entries"], ["J1", "J2"])
        self.assertEqual([x.args[0] for x in valider.call_args_list], ["1", "2"])
        self.assertEqual([x.args[1] for x in je.call_args_list], [66.667, 133.333])
        ecrire.assert_called_once()

    def _cheque(self, autre=0, recu=0, en_main=500):
        v = self.ventes["C"] = _vente(recu, autres=[_dette(autre, "B")] if autre else [])
        v.en_main = en_main
        return v

    def test_cheque_pas_encore_encaisse_la_dette_diminue_l_avoir_attend(self):
        for autre, recu, montant, diminuee, avoir, attend in [
                (60, 0, None, 60, 0, 40), (0, 0, None, 0, 0, 100), (150, 0, None, 100, 0, 0),
                (0, 30, None, 0, 30, 70), (60, 30, None, 60, 0, 40), (20, 30, None, 20, 10, 70),
                (60, 0, 50, 50, 0, 0), (60, 0, 80, 60, 0, 20)]:
            self._cheque(autre, recu, 500 - recu)
            a = unwrap(R.apercu)("C", self.lignes, montant=montant)
            self.assertEqual((a["dette_diminuee"], a["avoir"], a["attend"], a["raison"]), (diminuee, avoir, attend, ""),
                             (autre, recu, montant))
            self.assertEqual(a["valeur"], montant or 100)
        # Une dette mal affectée ne bloque que la création d'un avoir.
        self._cheque().non_affectee = True
        self.assertEqual(unwrap(R.apercu)("C", self.lignes)["attend"], 100)

    def test_cheque_sans_retour_seulement_ce_qui_se_regle_maintenant(self):
        self._cheque(60)
        self.assertEqual(unwrap(R.apercu)("C", montant=60)["dette_diminuee"], 60)
        with self.assertRaisesRegex(frappe.ValidationError, "60,000.*encaissement"):
            unwrap(R.apercu)("C", montant=61)

    def test_cheque_l_ecriture_garde_la_valeur_decidee(self):
        lignes = self.lignes + [dict(dn_detail="L2", qty=2)]

        def regler(autre, montant=None, choix=lignes, **autres):
            self._cheque(autre)
            a = unwrap(R.apercu)("C", choix, montant=montant, **autres)
            with patch.object(M, "valider", side_effect=[dict(name="R1"), dict(name="R2")]), \
                    patch.object(A, "retours", return_value=[dict(name="R1", plafond=100), dict(name="R2", plafond=200)]), \
                    patch.object(AC, "_brouillon", side_effect=lambda so, m, bl, *args, **kw: frappe._dict(
                        name="J" + bl["name"], total_credit=m, custom_bl_retour=bl["name"])), \
                    patch.object(D, "enregistrer", side_effect=lambda so, plan, js, cibles: {j.name: {"dette": 0} for j in js}) \
                    as ecrire, patch.object(A, "tracer") as tracer:
                fait = unwrap(R.regler)("C", a["empreinte"], choix, montant=montant, versions='{"1":"-","2":"-"}', **autres)
            ecrit = ecrire.call_args
            return fait, ecrit and ({j.name: j.total_credit for j in ecrit.args[2]}, ecrit.args[3]), \
                [t.kwargs["attend"] for t in tracer.call_args_list]

        self.assertEqual(regler(130)[1:], (({"JR1": 100, "JR2": 30}, {"JR1": 100, "JR2": 200}), [0, 170]))
        self.assertEqual(regler(60)[1:], (({"JR1": 60}, {"JR1": 100}), [40]))       # R2 reste entier dans le suivi
        fait, ecrit, _ = regler(0)
        self.assertEqual((fait["bl_retours"], fait["journal_entries"], fait["attend"], ecrit), (["R1", "R2"], [], 300, None))
        with self.assertRaisesRegex(frappe.ValidationError, "séparément"):
            regler(60, 200)
        # Second règlement du même BL : la valeur décidée compte ce qui a déjà été fait.
        self.retours.append(dict(name="R1", etat="À régler", reste=40, a_regler=25, attend=15, raison="", deja=60))
        fait, ecrit, attend = regler(25, choix=None, bl_retour="R1")
        self.assertEqual((fait["valeur"], ecrit, attend), (40, ({"JR1": 25}, {"JR1": 100}), [15]))

    def test_l_avoir_ne_s_annule_pas_sans_ses_dettes(self):
        with patch.object(D, "get_secret", return_value="s"):
            trace = D.TRACE + D._signature('{"parts":{}}') + ' {"parts":{}}'
            for remarque, defait, refuse in [("Avoir ancien", False, False), (trace, False, True), (trace, True, False),
                                             (trace.replace("{}", "[]"), False, False)]:
                je = SimpleNamespace(name="J", flags=frappe._dict(reglement_defait=defait),
                                     accounts=[SimpleNamespace(user_remark=None), SimpleNamespace(user_remark=remarque)])
                if refuse:
                    with self.assertRaisesRegex(frappe.ValidationError, "Annuler ce règlement"):
                        D.proteger(je)
                else:
                    D.proteger(je)

    def test_seule_la_direction_peut_defaire(self):
        with patch.object(frappe, "get_roles", return_value=["Accounts User"]), self.assertRaises(frappe.PermissionError):
            unwrap(R.defaire)("J")


class _Doc(frappe._dict):
    """Les opérations documentaires des pièces. Aucun moteur comptable dans ce double."""

    def set(self, cle, valeur):
        self[cle] = valeur

    def append(self, cle, valeurs):
        ligne = _Doc(valeurs, parent=self.name, parenttype=self.doctype)
        self.setdefault(cle, []).append(ligne)
        if cle == "payment_schedule":
            ligne.name = "NOUVELLE"
            ligne.db_insert = Mock()
        return ligne

    def db_set(self, valeurs):
        self.update(valeurs)

    def cancel(self):
        self.docstatus = 2

    def insert(self, **kwargs):
        if self.doctype == "Payment Entry":
            self.references = paiement_references.fusionner_references(self.references)
        else:
            self.total_credit = R.dt(sum(l.credit_in_account_currency or 0 for l in self.accounts))

    def submit(self):
        self.docstatus = 1


def _reference(montant, doc="F", genre="Sales Invoice"):
    return _Doc(reference_doctype=genre, reference_name=doc, allocated_amount=montant)


class TestEcritures(unittest.TestCase):
    def setUp(self):
        self.ligne = _Doc(name="L", parent="C", parenttype="Sales Order", payment_amount=361.1, invoice_portion=100,
                          mode_of_payment=AC.MODE_DETTE, idx=1, due_date="2026-10-10", custom_row_uid="U",
                          custom_justification_dette="Accord", responsable="E")
        self.so = _Doc(name="C", doctype="Sales Order", customer="X", company="S", currency="TND",
                       payment_schedule=[self.ligne], docstatus=1)
        self.pe = _Doc(name="P", doctype="Payment Entry", docstatus=1, payment_type="Receive", party_type="Customer",
                       company="S", party="X", paid_to=D.P.COMPTE_DETTE, paid_from=AC.RECEIVABLE_ACCOUNT,
                       mode_of_payment=AC.MODE_DETTE, posting_date="2026-10-10", reference_date="2026-10-12",
                       paid_from_account_currency="TND", paid_to_account_currency="TND", custom_source_sales_order="C",
                       custom_source_row_uid="U", paid_amount=361.1, received_amount=361.1,
                       references=[_reference(36.11) for _ in range(10)], flags=frappe._dict())
        self.avoir = _Doc(name="J", doctype="Journal Entry", flags=frappe._dict(), company="S",
                          accounts=[_Doc(party="X", account=AC.RECEIVABLE_ACCOUNT, credit_in_account_currency=105),
                                    _Doc(debit_in_account_currency=105)], total_credit=105, custom_bl_retour="BL")
        self.docs = {"C": self.so, "P": self.pe, "J": self.avoir, "L": self.ligne}
        self.base = Mock()
        self.base.set_value.side_effect = self._modifier
        self.base.delete.side_effect = self._supprimer
        self.plan = dict(valeur=105, dette_diminuee=105, avoir=0, factures=[dict(name="F", numero="2755")],
                         dettes=[dict(_dette(361.1, "F"), diminution=105, cette_vente=True)])

        def charger(doctype, name, for_update):
            self.assertTrue(for_update)
            if name == "NOUVELLE":
                return self.so.payment_schedule[1]
            return self.docs[name]

        def copier(pe):
            copie = deepcopy(pe)
            copie.name = "P" + str(len(self.docs))
            self.docs[copie.name] = copie
            return copie

        def nouveau(doctype):
            self.docs["UTILISE"] = _Doc(name="UTILISE", doctype=doctype, flags=frappe._dict())
            return self.docs["UTILISE"]

        def soldes(noms):
            return {nom: frappe._dict(name=nom, status="Paid", outstanding_amount=0, grand_total=1000,
                                       posting_date="2026-11-30", custom_numero_facture=2755) for nom in noms}

        for contexte in (
                patch.object(frappe, "throw", _refuser), patch.object(frappe, "get_doc", side_effect=charger),
                patch.object(frappe, "db", self.base), patch.object(frappe, "copy_doc", side_effect=copier),
                patch.object(frappe, "new_doc", side_effect=nouveau), patch.object(frappe, "generate_hash", return_value="N"),
                patch.object(frappe, "get_system_settings", return_value=None),
                patch.object(D, "nowdate", return_value="2026-12-31"), patch.object(D, "now_datetime", return_value="date"),
                patch.object(D, "get_secret", return_value="test"), patch.object(D, "_soldes", side_effect=soldes),
                patch.object(D, "_grand_livre", side_effect=self._grand_livre),
                patch.object(AC, "_calcul_avoirs", side_effect=self._disponible)):
            contexte.start()
            self.addCleanup(contexte.stop)

    def _grand_livre(self, noms):
        return sum(self.docs[nom].paid_amount for nom in noms if self.docs[nom].docstatus == 1)

    def _disponible(self, client):
        montants = [d.total_credit * (-1 if d.mode_of_payment == AC.MODE_AVOIR else 1)
                    for d in self.docs.values() if d.docstatus == 1 and d.doctype == "Journal Entry"]
        return {"disponible": R.dt(sum(montants)), "utilise": R.dt(-sum(m for m in montants if m < 0))}

    def _modifier(self, doctype, nom, valeurs, *args):
        if doctype == "Payment Schedule":
            self.docs[nom].update(valeurs)

    def _supprimer(self, doctype, filtres):
        self.so.payment_schedule = [r for r in self.so.payment_schedule if r.name != filtres["name"]]

    def _faire(self):
        D.enregistrer(self.so, self.plan, [self.avoir])
        return D.trace_du_reglement("J")

    def test_dix_references_sur_facture_et_annulation(self):
        trace = self._faire()
        reste = self.docs[trace["mouvements"][0]["reliquat"]]
        usage = self.docs["UTILISE"]
        self.assertEqual((self.pe.docstatus, reste.docstatus, reste.paid_amount, len(reste.references)), (2, 1, 256.1, 1))
        self.assertEqual((reste.references[0].allocated_amount, reste.posting_date, reste.reference_date),
                         (256.1, "2026-10-10", "2026-10-12"))
        self.assertEqual((usage.mode_of_payment, usage.accounts[0].debit_in_account_currency, usage.accounts[1].reference_name,
                          usage.accounts[1].credit_in_account_currency), (AC.MODE_AVOIR, 105, "F", 105))
        self.assertEqual((reste.custom_source_row_uid, usage.custom_source_row_uid), ("U", "N"))
        self.assertEqual(reste.custom_source_fingerprint, D.P.empreinte(256.1, AC.MODE_DETTE, "", "", "2026-10-10"))
        self.assertEqual(usage.custom_source_fingerprint, D.P.empreinte(105, AC.MODE_AVOIR, "", "", "2026-10-10"))
        self.assertEqual((D._total(self.so), self.ligne.responsable, self.ligne.custom_justification_dette),
                         (361.1, "E", "Accord"))
        self.assertEqual(trace["parts"]["J"], dict(bl="BL", montant=105, dette=105))
        D.defaire(self.so, trace)
        self.assertEqual((reste.docstatus, usage.docstatus, self.avoir.docstatus), (2, 2, 2))
        self.assertEqual([r.payment_amount for r in self.so.payment_schedule], [361.1])
        self.assertEqual(self._grand_livre([n for n, d in self.docs.items() if d.doctype == "Payment Entry"]), 361.1)

    def test_dette_a_zero_sur_commande(self):
        self.pe.references = [_reference(361.1, "C", "Sales Order")]
        self.plan.update(valeur=361.1, dette_diminuee=361.1, factures=[],
                         dettes=[dict(_dette(361.1), diminution=361.1, cette_vente=True)])
        self.avoir.total_credit = self.avoir.accounts[0].credit_in_account_currency = 361.1
        trace = self._faire()
        self.assertIsNone(trace["mouvements"][0]["reliquat"])
        self.assertEqual(self.docs["UTILISE"].accounts[1].is_advance, "Yes")
        self.assertEqual((self.ligne.mode_of_payment, self.ligne.custom_row_uid), (AC.MODE_AVOIR, "U"))
        D.defaire(self.so, trace)
        self.assertEqual(self.ligne.mode_of_payment, AC.MODE_DETTE)

    def test_piece_partagee_ne_change_pas_les_autres_factures(self):
        self.pe.references = [_reference(40), _reference(121.1, "F2"), _reference(200)]
        self.plan["dettes"][0]["avant"] = 240
        trace = self._faire()
        reste = self.docs[trace["mouvements"][0]["reliquat"]]
        self.assertEqual(D._affectations(reste.references), {("Sales Invoice", "F"): 135, ("Sales Invoice", "F2"): 121.1})

    def test_aucun_echeancier_invente_sur_facture_seule(self):
        self.pe.custom_source_sales_order = self.pe.custom_source_row_uid = None
        trace = self._faire()
        self.assertIsNone(trace["mouvements"][0]["echeance"])
        self.assertIsNone(self.docs["UTILISE"].custom_source_sales_order)

    def test_reliquat_encaisse_depuis_et_trace_modifiee(self):
        trace = self._faire()
        self.docs[trace["mouvements"][0]["reliquat"]].docstatus = 2
        with self.assertRaisesRegex(frappe.ValidationError, "changé"):
            D.defaire(self.so, trace)
        self.avoir.accounts[1].user_remark += " "
        with self.assertRaisesRegex(frappe.ValidationError, "trace"):
            D.trace_du_reglement("J")
        self.assertEqual(self.avoir.docstatus, 1)

    def test_avoir_utilise_ailleurs_refuse(self):
        self.plan.update(valeur=130, avoir=25)
        self.avoir.total_credit = self.avoir.accounts[0].credit_in_account_currency = 130
        trace = self._faire()
        with patch.object(AC, "credit_utilisable", return_value=24.999), self.assertRaisesRegex(
                frappe.ValidationError, "déjà été utilisé"):
            D.defaire(self.so, trace)
        with patch.object(AC, "_calcul_avoirs", return_value={"disponible": 80, "utilise": 130}), \
                patch.object(AC, "credit_utilisable", return_value=80), self.assertRaisesRegex(
                    frappe.ValidationError, "déjà été utilisé"):
            D.defaire(self.so, trace)
        self.assertEqual(self.avoir.docstatus, 1)

    def test_invariant_facture_refuse_un_changement_de_statut_ou_de_reste(self):
        for changement in (dict(status="Unpaid"), dict(outstanding_amount=0.006)):
            etats = D._soldes(["F"])
            etats["F"].update(changement)
            with self.assertRaisesRegex(frappe.ValidationError, "facture"):
                D._controler_factures(etats)

    def test_echeance_ambigue_ou_dette_pas_integralement_affectee(self):
        self.pe.custom_source_row_uid = "introuvable"
        with self.assertRaises(frappe.ValidationError):
            self._faire()
        self.pe.references.pop()
        with self.assertRaises(frappe.ValidationError):
            self._faire()
        self.assertEqual(self.pe.docstatus, 1)

    def test_annulation_groupee_de_deux_bl_depuis_la_seconde_ecriture(self):
        deuxieme = deepcopy(self.avoir)
        deuxieme.update(name="J2", custom_bl_retour="BL2", total_credit=20)
        deuxieme.accounts[0].credit_in_account_currency = deuxieme.accounts[1].debit_in_account_currency = 20
        self.docs["J2"] = deuxieme
        self.plan.update(valeur=125, avoir=20)
        D.enregistrer(self.so, self.plan, [self.avoir, deuxieme])
        trace = D.trace_du_reglement("J2")
        self.assertEqual(trace["parts"]["J2"], dict(bl="BL2", montant=20, dette=0))
        with patch.object(AC, "credit_utilisable", return_value=20):
            D.defaire(self.so, trace)
        self.assertEqual((self.avoir.docstatus, deuxieme.docstatus), (2, 2))
        self.assertEqual(self._disponible("X")["disponible"], 0)

    def test_la_part_qui_attend_le_cheque_est_dans_la_trace_pas_dans_l_ecriture(self):
        self.plan.update(valeur=300, attend=195)
        D.enregistrer(self.so, self.plan, [self.avoir], {"J": 300})
        self.assertEqual(D.trace_du_reglement("J")["parts"]["J"], dict(bl="BL", montant=105, dette=105, cible=300))

    def test_ecart_de_grand_livre_fait_echouer_la_transaction(self):
        with patch.object(D, "_grand_livre", side_effect=[361.1, 256.101]), self.assertRaises(frappe.ValidationError):
            self._faire()
