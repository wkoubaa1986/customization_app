"""Lecture des pertes : preuves, net comptable, conservation et aucune décision."""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import frappe

from customization_app import pertes_prime_lecture as P


A, B, C = [f"SAL-ORD-2026-{n:05d}" for n in range(1, 4)]
COMPTE = "Perte de non paiement - A&S"
COMMANDES = {c: {"customer": "CLIENT"} for c in (A, B, C)}


def reference(nom="REF-1", commande=A, montant=175, dt="Sales Order"):
    return {"name": nom, "reference_doctype": dt, "reference_name": commande, "allocated_amount": montant}


def paiement(nom="PE-1", montant=175, **kw):
    return dict({"name": nom, "docstatus": 1, "party_type": "Customer", "party": "CLIENT",
                 "payment_type": "Receive", "paid_to": COMPTE, "paid_from": "Débiteurs",
                 "paid_amount": montant, "source_exchange_rate": 1,
                 "references": [reference(montant=montant)], "remarks": "Motif comptable"}, **kw)


def contrepartie(nom="JA-1", commande=A, montant=175, **kw):
    return dict({"name": nom, "account": "Débiteurs", "party_type": "Customer", "party": "CLIENT",
                 "reference_type": "Sales Order", "reference_name": commande,
                 "credit": max(montant, 0), "debit": max(-montant, 0)}, **kw)


def journal(nom="JE-1", lignes=None, **kw):
    return dict({"name": nom, "docstatus": 1, "accounts": lignes or [contrepartie()],
                 "user_remark": "Perte de non paiement (retour)"}, **kw)


def gl(nom="PE-1", montant=175, dt="Payment Entry", **kw):
    return dict({"voucher_type": dt, "voucher_no": nom, "posting_date": "2026-07-31",
                 "debit": max(montant, 0), "credit": max(-montant, 0)}, **kw)


def transaction(nom="TPE-LIGNE", paiement="PE-TPE", ecart=-51.9, **kw):
    return dict({"name": nom, "paiement": paiement, "etat": "Montant différent", "ecart_accepte": 1,
                 "montant_erp": 2645.9, "montant": 2645.9 + ecart, "ecart_montant": ecart,
                 "ecart_motif": "Accord commercial / TVA / retour : à examiner"}, **kw)


def sommes(rows):
    result = defaultdict(Decimal)
    for r in rows:
        result[r["commande"]] += Decimal(str(r["montant"]))
    return dict(result)


class TestPertesPures(unittest.TestCase):
    def calcul(self, ecritures, pieces, **kw):
        return P.repartir(ecritures, pieces, kw.pop("factures", {}), kw.pop("commandes", COMMANDES),
                          comptes=(COMPTE,), **kw)

    def test_perte_175_reste_fait_sans_decision_sur_prime_ni_motif(self):
        doc = journal()
        avant = deepcopy(doc)
        out = self.calcul([gl("JE-1", dt="Journal Entry")], {("Journal Entry", "JE-1"): doc})
        self.assertEqual(out, [{"commande": A, "montant": 175.0, "jour": "2026-07-31", "piece": "JE-1",
                               "piece_type": "Journal Entry", "ligne_source": "JA-1", "origine": "journal_client",
                               "motif": "Perte de non paiement (retour)"}])
        self.assertEqual(doc, avant)

    def test_aucun_seuil_5_ni_ancienne_tolerance_10(self):
        for montant in (4.913, 5, 9, 9.621, 10):
            with self.subTest(montant=montant):
                out = self.calcul([gl(montant=montant)], {("Payment Entry", "PE-1"): paiement(montant=montant)})
                self.assertEqual(out[0]["montant"], montant)

    def test_piece_annulee_exclue_meme_si_le_gl_est_fourni(self):
        for etat in (0, 2):
            self.assertEqual(self.calcul([gl()], {("Payment Entry", "PE-1"): paiement(docstatus=etat)}), [])

    def test_credit_reduit_perte_et_nest_jamais_rendu_positif(self):
        g = [gl(), gl("JE-REPRISE", -25, dt="Journal Entry")]
        docs = {("Payment Entry", "PE-1"): paiement(),
                ("Journal Entry", "JE-REPRISE"): journal("JE-REPRISE", [contrepartie(montant=-25)])}
        out = self.calcul(g, docs)
        self.assertEqual(sommes(out), {A: Decimal(150)})
        self.assertEqual(next(r for r in out if r["piece"] == "JE-REPRISE")["montant"], -25)

    def test_gl_duplique_ne_double_pas_perte(self):
        out = self.calcul([gl(), gl()], {("Payment Entry", "PE-1"): paiement()})
        self.assertEqual(sommes(out), {A: Decimal(175)})

    def test_paiement_partiellement_affecte_ne_charge_pas_toute_perte(self):
        pe = paiement(montant=50, references=[reference(montant=10)], unallocated_amount=40)
        out = self.calcul([gl(montant=50)], {("Payment Entry", "PE-1"): pe})
        self.assertEqual(sommes(out), {A: Decimal(10)})
        pe.pop("unallocated_amount")
        self.assertEqual(sommes(self.calcul([gl(montant=50)], {("Payment Entry", "PE-1"): pe})), {A: Decimal(10)})

    def test_ajustement_paiement_ne_confond_pas_perte_avec_total_regle(self):
        pe = paiement(montant=1000, paid_to="Banque", references=[reference(montant=600), reference("R2", B, 400)])
        out = self.calcul([gl(montant=5)], {("Payment Entry", "PE-1"): pe})
        self.assertEqual(sommes(out), {A: Decimal(3), B: Decimal(2)})
        self.assertTrue(all(r["origine"] == "paiement_ecart" for r in out))

    def test_journal_credit_client_superieur_a_perte_borne_sur_gl(self):
        doc = journal(lignes=[contrepartie(montant=1000)])
        out = self.calcul([gl("JE-1", 10, dt="Journal Entry")], {("Journal Entry", "JE-1"): doc})
        self.assertEqual(sommes(out), {A: Decimal(10)})
        doc["accounts"].append(contrepartie("JA-2", B, 1000))
        self.assertEqual(self.calcul([gl("JE-1", 10, dt="Journal Entry")], {("Journal Entry", "JE-1"): doc}), [])

    def test_journal_plusieurs_commandes_exact_preserve_debit_et_credit(self):
        doc = journal(lignes=[contrepartie(montant=100), contrepartie("JA-2", B, -20)])
        out = self.calcul([gl("JE-1", dt="Journal Entry", debit=100, credit=20)], {("Journal Entry", "JE-1"): doc})
        self.assertEqual(sommes(out), {A: Decimal(100), B: Decimal(-20)})

    def test_facture_multiple_prorata_conserve_les_millimes_et_hors_commande(self):
        pe = paiement(montant=.005, references=[reference(commande="SI", montant=.005, dt="Sales Invoice")])
        factures = {"SI": {"commandes": [A, B], "poids": {A: 1, B: 1, P.HORS_COMMANDE: 1}, "erreurs": []}}
        out = self.calcul([gl(montant=.005)], {("Payment Entry", "PE-1"): pe}, factures=factures)
        self.assertEqual(sommes(out), {A: Decimal('.002'), B: Decimal('.002')})
        self.assertEqual(self.calcul([gl(montant=.005)], {("Payment Entry", "PE-1"): pe},
                         factures={"SI": dict(factures["SI"], erreurs=["Origine incohérente"])}), [])

    def test_facture_gauto_unique_garde_perte_reelle_malgre_articles_differents(self):
        pe = paiement(references=[reference(commande="SI", dt="Sales Invoice")])
        f = {"SI": {"commandes": [A], "customer": "CLIENT", "erreurs": ["Articles synthétiques"]}}
        self.assertEqual(sommes(self.calcul([gl()], {("Payment Entry", "PE-1"): pe}, factures=f)), {A: Decimal(175)})
        f["SI"]["customer"] = "AUTRE"
        self.assertEqual(self.calcul([gl()], {("Payment Entry", "PE-1"): pe}, factures=f), [])

    def test_tpe_structures_perte_et_produit_sans_interpretation_motif(self):
        pe = paiement("PE-TPE", 2645.9, paid_to="Cartes")
        t1, t2 = transaction(), transaction("TPE-CREDIT", ecart=1)
        out = self.calcul([gl("JE-1", dt="Journal Entry", debit=51.9, credit=1)],
                         {("Journal Entry", "JE-1"): journal()}, tpe={"JE-1": [t1, t1, t2]}, paiements={"PE-TPE": pe})
        self.assertEqual(sommes(out), {A: Decimal('50.9')})
        self.assertEqual({r["ligne_source"] for r in out}, {"TPE-LIGNE", "TPE-CREDIT"})
        self.assertTrue(all(r["origine"] == "ecart_tpe" and r["motif"] == t1["ecart_motif"] for r in out))

    def test_tpe_acceptation_perimee_paiement_annule_et_gl_insuffisant(self):
        for t, pe, budget in ((transaction(montant_erp=2640), paiement("PE-TPE", 2645.9), 51.9),
                              (transaction(), paiement("PE-TPE", 2645.9, docstatus=2), 51.9),
                              (transaction(), paiement("PE-TPE", 2645.8), 51.9),
                              (transaction(), paiement("PE-TPE", 2645.9), 50)):
            self.assertEqual(self.calcul([gl("JE-1", budget, dt="Journal Entry")],
                             {("Journal Entry", "JE-1"): journal()}, tpe={"JE-1": [t]}, paiements={"PE-TPE": pe}), [])

    def test_economiq_ventile_tva_5_7_et_timbres_sans_seuil(self):
        lignes = [{"name": "TVA", "account": P.COMPTE_ECONOMIQ, "credit": 5.7,
                   "user_remark": f"Écart compte Economiq — {A} — TVA 19% 5,700"},
                  {"name": "TIMBRE", "account": P.COMPTE_ECONOMIQ, "credit": 1,
                   "user_remark": f"Écart compte Economiq — {B} — Timbre Fiscal 1,000"}]
        out = self.calcul([gl("JE-1", 6.7, dt="Journal Entry")], {("Journal Entry", "JE-1"): journal(lignes=lignes)})
        self.assertEqual(sommes(out), {A: Decimal('5.7'), B: Decimal(1)})
        self.assertEqual({r["ligne_source"] for r in out}, {"TVA", "TIMBRE"})
        self.assertTrue(all(r["origine"] == "ecart_economiq" for r in out))

    def test_economiq_convention_exacte_et_somme_comptable_obligatoires(self):
        for note, compte, budget in ((f"Mention libre {A}", P.COMPTE_ECONOMIQ, 5.7),
                                    (f"Écart compte Economiq — {A} — TVA", "Espèces", 5.7),
                                    (f"Écart compte Economiq — {A} — TVA", P.COMPTE_ECONOMIQ, 9.7)):
            doc = journal(lignes=[{"name": "TVA", "account": compte, "credit": 5.7, "user_remark": note}])
            self.assertEqual(self.calcul([gl("JE-1", budget, dt="Journal Entry")], {("Journal Entry", "JE-1"): doc}), [])

    def test_economiq_reprise_negative(self):
        doc = journal(lignes=[{"name": "REPRISE", "account": P.COMPTE_ECONOMIQ, "debit": 5.7,
                               "user_remark": f"Écart compte Economiq — {A} — reprise"}])
        out = self.calcul([gl("JE-1", -5.7, dt="Journal Entry")], {("Journal Entry", "JE-1"): doc})
        self.assertEqual(sommes(out), {A: Decimal('-5.7')})

    def test_source_inconnue_fournisseur_client_incoherent_omises(self):
        for pe in (paiement(party_type="Supplier"), paiement(party="AUTRE"), paiement(references=[])):
            self.assertEqual(self.calcul([gl()], {("Payment Entry", "PE-1"): pe}), [])


class TestLectureSansEcriture(unittest.TestCase):
    def test_lecture_filtre_gl_annule_dates_et_docstatus_sans_mutation(self):
        requetes = []
        def sql(query, args, **kw):
            requetes.append((query, args))
            self.assertTrue(query.lstrip().startswith("SELECT"))
            self.assertIn("is_cancelled=0", query)
            self.assertEqual(args["debut"], "2026-01-01")
            self.assertEqual(args["fin"], "2026-12-31")
            return [frappe._dict(gl()), frappe._dict(gl("PE-ANNULE"))]
        def all_(doctype, **kw):
            if doctype == "Account":
                return [COMPTE]
            self.assertEqual(doctype, "Sales Order")
            return [frappe._dict(name=A, customer="CLIENT")]
        def get_doc(dt, name):
            self.assertEqual(dt, "Payment Entry")
            d = paiement(name, docstatus=2 if name == "PE-ANNULE" else 1)
            return SimpleNamespace(as_dict=lambda: d)
        with patch.object(P.frappe, "db", SimpleNamespace(sql=sql)), \
             patch.object(P.frappe, "get_all", side_effect=all_), patch.object(P.frappe, "get_doc", side_effect=get_doc):
            out = P.lire("2026-01-01", "2026-12-31")
        self.assertEqual(sommes(out), {A: Decimal(175)})
        self.assertEqual(len(requetes), 1)

    def test_intervalle_inverse_ne_lit_rien(self):
        with patch.object(P.frappe, "get_all", side_effect=AssertionError("Lecture inutile")):
            self.assertEqual(P.lire("2026-12-31", "2026-01-01"), [])


if __name__ == "__main__":
    unittest.main()
