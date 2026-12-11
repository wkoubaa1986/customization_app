"""Crédit sur facture : avances, date d'encaissement et limites inclusives."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import frappe
from frappe.utils import getdate

from customization_app import credit_facture as C, politique_paiement as PP, profils_paiement as P


class Facture(SimpleNamespace):
    def get(self, cle):
        return getattr(self, cle, None)

    def set(self, cle, valeur):
        setattr(self, cle, valeur)

    def append(self, cle, valeurs):
        getattr(self, cle).append(frappe._dict(valeurs))


def facture(**champs):
    valeurs = dict(name="FAC", customer="Particulier", posting_date="2026-11-30", due_date="2026-12-30",
                   is_return=0, is_pos=0, is_opening="No", grand_total=1000, rounded_total=0,
                   payment_terms_template="Dette", items=[frappe._dict(item_code="M-E-OD", qty=1)],
                   total_advance=0, payment_schedule=[], advances=[])
    return Facture(**dict(valeurs, **champs))


def mouvement(dt="Payment Entry", nom="PE", montant=-100, **champs):
    valeurs = dict(voucher_type=dt, voucher_no=nom, amount_in_account_currency=montant,
                   payment_type="Receive", paid_to="Banque", mode_of_payment="Virement",
                   posting_date="2026-12-30")
    return frappe._dict(dict(valeurs, **champs))


class TestCreditFacture(TestCase):
    def test_tolerance_du_badge_sur_facture_soldee_ou_ouverte(self):
        doc = facture(posting_date="2026-12-01", due_date="2026-12-10")
        origine = mouvement("Sales Invoice", "FAC", 100)
        for jour, etat_paye, etat_ouvert, retard in [("2026-12-15", "ok", "delai", 0),
                                                      ("2026-12-16", "retard", "hors", 6)]:
            with self.subTest(jour=jour):
                lignes = [origine, mouvement(posting_date=jour)]
                paye = C.bilan(doc, lignes, {"Banque"}, set(), jour, tolerance=5)
                ouvert = C.bilan(doc, [origine], {"Banque"}, set(), jour, tolerance=5)
                self.assertEqual((paye["etat"], paye["retard"]), (etat_paye, retard))
                self.assertEqual((ouvert["etat"], ouvert["retard"], ouvert["limite"]),
                                 (etat_ouvert, retard, "2026-12-10"))
                self.assertEqual(C.bilan(doc, lignes, {"Banque"}, set(), jour)["etat"], "retard")

    def test_tolerance_sur_remise_et_encaissement_du_cheque_mensuel(self):
        doc = facture(posting_date="2026-11-25", due_date="2027-01-24",
                      payment_terms_template=C.MODELES_FACTURE["facture_15_60"])
        pe = mouvement(mode_of_payment="Chèque", posting_date="2027-01-24")
        lignes = [mouvement("Sales Invoice", "FAC", 100), pe]
        for remise, banque, etat, jours in [("2026-12-15", "2027-01-29", "ok", 0),
                                            ("2026-12-16", "2027-01-29", "retard", 6),
                                            ("2026-12-15", "2027-01-30", "retard", 6)]:
            with self.subTest(remise=remise, banque=banque):
                pe.update(custom_reception_reglement_le=remise, clearance_date=banque)
                b = C.bilan(doc, lignes, {"Banque"}, set(), banque, tolerance=5)
                self.assertEqual((b["etat"], b["retard"], b["montant_retard_total"]), (etat, jours, 100 if jours else 0))
                self.assertEqual(b["limite_remise"], "2026-12-10")

    def test_dates_des_encaissements_reels_sans_ajustement_ni_titre_en_attente(self):
        mouvements = [mouvement("Sales Invoice", "FAC", 113),
                      mouvement(nom="CASH", montant=-1, paid_to="Caisse", mode_of_payment="Espèces", posting_date="2026-12-01"),
                      mouvement(nom="CHQ", montant=-112, mode_of_payment="Chèque",
                                posting_date="2026-12-02", clearance_date="2026-12-03"),
                      mouvement("Journal Entry", "AJUST", montant=-5),
                      mouvement(nom="PAPIER", montant=-25, paid_to="Chèques - A&S", mode_of_payment="Chèque")]
        def bilan(jour):
            return C.bilan(facture(), mouvements, {"Banque"}, {"Caisse"}, jour, avec_dates=True)
        self.assertEqual(bilan("2026-12-02")["encaissements"], [(getdate("2026-12-01"), 1)])
        self.assertEqual(bilan("2026-12-03")["encaissements"], [(getdate("2026-12-01"), 1), (getdate("2026-12-03"), 112)])

    def test_lecture_carte_groupee_sur_deux_factures(self):
        docs = [facture(name=n) for n in ("F1", "F2")]
        lignes = []
        for doc in docs:
            lignes.extend([mouvement("Sales Invoice", doc.name, 100, against_voucher_no=doc.name),
                           mouvement(nom="CARTE", paid_to="Terminal", mode_of_payment="Carte",
                                     against_voucher_no=doc.name)])
        with patch.object(frappe.db, "sql", return_value=lignes), \
                patch.object(C, "comptes_bancaires_reglement", return_value=set()), \
                patch.object(frappe, "get_all", return_value=[]), \
                patch.object(C, "cartes_encaissees", return_value={"CARTE"}) as cartes:
            bilans = C.lire(docs, "2026-12-30")
        cartes.assert_called_once()
        self.assertEqual(set(cartes.call_args.args[0]), {"CARTE"})
        self.assertEqual([bilans[d.name]["etat"] for d in docs], ["ok", "ok"])

    def test_carte_sur_facture_mensuelle_aux_dates_du_terminal(self):
        doc = facture(payment_terms_template=C.MODELES_FACTURE["facture_15_60"], due_date="2027-01-29")
        pe = mouvement(nom="CARTE", montant=-1000, paid_to="Terminal", mode_of_payment="Carte",
                       posting_date="2026-12-12", clearance_date="2027-02-01")
        lignes = [mouvement("Sales Invoice", "FAC", 1000), pe]
        def bilan(cartes):
            return C.bilan(doc, lignes, set(), set(), "2027-02-02", cartes=cartes)
        self.assertEqual(bilan(set())["etat"], "a_rapprocher")
        self.assertEqual(bilan({"CARTE"})["etat"], "ok")
        pe.posting_date = "2026-12-17"
        self.assertEqual((bilan({"CARTE"})["etat"], bilan({"CARTE"})["retard"]), ("retard", 2))
        pe.payment_type = "Pay"
        self.assertEqual(bilan({"CARTE"})["etat"], "a_rapprocher")

    def test_retenue_sur_facture_conserve_le_vrai_retard_et_le_solde_comptable(self):
        doc = facture(payment_terms_template=C.MODELES_FACTURE["facture_30"])
        dette = mouvement(nom="DETTE", montant=-10, mode_of_payment="Dette non payée", paid_to="Dettes - A&S")
        virement = mouvement(montant=-990, posting_date="2027-01-02")
        lignes = [mouvement("Sales Invoice", "FAC", 1000), dette, virement]
        def bilan():
            return C.bilan(doc, lignes, {"Banque"}, set(), "2027-02-01")
        s = bilan()
        self.assertEqual((s["solde"], s["montant_hors"]), (10, 10))
        self.assertEqual((s["hors_retenue"]["tardif"], s["hors_retenue"]["retard"]), (990, 3))
        virement.amount_in_account_currency = -500
        lignes.append(mouvement(nom="PE2", montant=-490))
        self.assertIsNone(bilan()["hors_retenue"])

    def test_tawfir_sans_fiche_bancaire_est_encaisse(self):
        tawfir = "Compte TAWFIR - Banque Zitouna - A&S"

        def lire(doctype, filters, pluck):
            if doctype == "Bank Account":
                self.assertEqual((filters, pluck), ({"is_company_account": 1}, "account"))
                return ["BIAT - A&S", "Chèques - A&S", None]
            self.assertEqual((doctype, pluck), ("Account", "name"))
            self.assertEqual(filters, {"name": tawfir, "account_type": "Bank", "is_group": 0})
            return [tawfir]

        with patch.object(frappe, "get_all", side_effect=lire):
            banques = C.comptes_bancaires_reglement()
        self.assertEqual(banques, {"BIAT - A&S", tawfir})
        mouvements = [mouvement("Sales Invoice", "FAC", 1000), mouvement(montant=-1000, paid_to=tawfir)]
        bilan = C.bilan(facture(), mouvements, banques, set(), "2026-12-30")
        self.assertEqual((bilan["a_temps"], bilan["solde"]), (1000, 0))

    def test_remise_et_banque_depuis_la_meme_facture_mensuelle(self):
        for jours, echeance in [(30, "2026-12-30"), (60, "2027-01-29"), (90, "2027-02-28")]:
            profil = f"facture_15_{jours}"
            doc = facture()
            with patch.object(frappe, "get_cached_doc"), patch.object(frappe, "get_cached_value", return_value="Oui"), \
                    patch.object(C, "_regle_actuelle", return_value={"profil_paiement": profil}):
                C.appliquer_echeance(doc)
                self.assertEqual(str(doc.due_date), echeance)
                self.assertEqual([t.invoice_portion for t in doc.payment_schedule], [100])
            base = [mouvement("Sales Invoice", "FAC", 1000)]
            cheque = mouvement(montant=-700, mode_of_payment="Chèque", paid_to="Chèques - A&S",
                               posting_date="2026-12-15")
            def suivi(jour):
                return C.bilan(doc, base + [cheque], {"Banque"}, set(), jour)
            self.assertEqual(suivi("2026-12-15")["etat"], "delai")
            s = suivi("2026-12-16")
            self.assertEqual((s["limite_remise"], s["montant_hors"], s["solde"]), ("2026-12-15", 300, 1000))
            cheque.paid_to = "Banque"
            cheque.custom_reception_reglement_le = "2026-12-17"
            cheque.clearance_date = "2027-03-01"
            s = suivi("2027-03-01")
            self.assertEqual((s["montant_retard_total"], s["montant_hors"], s["tardif"]), (1000, 300, 700))

    def test_remise_tardive_avec_encaissement_dans_le_delai(self):
        doc = facture(payment_terms_template=C.MODELES_FACTURE["facture_15_60"], due_date="2027-01-29")
        cheque = mouvement(montant=-1000, mode_of_payment="Chèque", custom_reception_reglement_le="2026-12-17",
                           clearance_date="2027-01-20")
        def bilan():
            return C.bilan(doc, [mouvement("Sales Invoice", "FAC", 1000), cheque], {"Banque"}, set(), "2027-01-25")
        s = bilan()
        self.assertEqual((s["etat"], s["retard"], s["montant_retard_total"], s["solde"]), ("retard", 2, 1000, 0))
        cheque.custom_reception_reglement_le = None
        incertain = bilan()
        self.assertEqual(incertain["etat"], "a_rapprocher")
        self.assertEqual(incertain["reception_manquante"], {"piece": "PE", "date_banque": "2027-01-20"})

    def test_remise_archivee_avant_copie_bancaire(self):
        doc = facture(payment_terms_template=C.MODELES_FACTURE["facture_15_60"], due_date="2027-01-29")
        base = mouvement("Sales Invoice", "FAC", 1000)
        jour = getdate("2027-01-25")
        for cycle, etat in [
                (dict(source_date_reception="historique", date_reception="2026-12-15"), "ok"),
                (dict(source_date_reception="historique", date_reception="2026-12-16"), "retard"),
                (dict(source_date_reception="creation_initiale", date_reception="2026-12-15"), "a_rapprocher"),
                (dict(source_date_reception="historique", date_reception="2027-01-22"), "a_rapprocher"),
                (dict(erreur_cycle="instrument_duplique"), "a_rapprocher")]:
            with self.subTest(cycle=cycle):
                cheque = mouvement(montant=-1000, mode_of_payment="Chèque", clearance_date="2027-01-20")
                rows = [base, cheque]
                with patch.object(frappe.db, "has_column", return_value=True), patch.object(frappe, "get_all"), \
                        patch.object(C.historique_reglements_prime, "lire", return_value={"PE": cycle}):
                    C._receptions_archivees([doc], {"FAC": rows}, {"Banque"}, jour)
                resultat = C.bilan(doc, rows, {"Banque"}, set(), jour)
                self.assertEqual(resultat["etat"], etat)
                self.assertEqual(resultat["a_temps"], 1000)
                self.assertEqual(bool(resultat["reception_manquante"]), etat == "a_rapprocher")

    def test_echeance_unique_par_livraison(self):
        for jours in (7, 15, 30):
            regle = P.appliquer_profil({"profil_paiement": f"livraison_{jours}", "jours_dette": 30})
            s = PP.juger(regle, "2026-12-01", dette={"montant": 500}, aujourdhui="2027-01-01")
            self.assertEqual((s["limite"], s["limite_banque"], s["retard"]),
                             (f"2026-12-{jours+1:02d}", f"2026-12-{jours+1:02d}", 31-jours))

    def test_prestation_et_choix_explicite(self):
        for code, modele, regle, attendu in [
            ("M-I-G", "Dette", None, None), ("M-E-OD", "", None, None),
            ("M-E-OD", "Cash", None, None), ("P-E-1an", "Dette", None, None),
            ("M-I-G", "Dette", {"jours_dette": 0}, None),
            ("ARTICLE", "Dette", {"profil_paiement": "facture_60"}, "facture_60"),
            ("ARTICLE", C.MODELES_FACTURE["facture_60"], {"profil_paiement": "facture_30"}, "facture_60"),
        ]:
            with self.subTest(code=code, modele=modele, regle=regle):
                doc = facture(payment_terms_template=modele, items=[frappe._dict(item_code=code, qty=1)])
                with patch.object(frappe, "get_cached_doc"), patch.object(frappe, "get_cached_value"), \
                     patch.object(C, "_regle_actuelle", return_value=regle):
                    C.appliquer_echeance(doc)
                    C.appliquer_echeance(doc)
                if attendu:
                    self.assertEqual(doc.payment_terms_template, C.MODELES_FACTURE[attendu])
                    self.assertEqual(len(doc.payment_schedule), 1)
                    self.assertEqual(doc.payment_schedule[0].invoice_portion, 100)
                    self.assertEqual(getdate(doc.due_date), getdate("2026-12-30" if attendu == "facture_30" else "2027-01-29"))
                else:
                    self.assertEqual(doc.payment_terms_template, modele)
                    self.assertEqual(doc.payment_schedule, [])

    def test_pas_de_retard_sur_bl_et_plafond_preserve(self):
        p = P.PROFILS["facture_60"]
        self.assertEqual(P._jours_base({"jours_dette": 15}, p), 15)
        self.assertEqual(P._jours_base(None, p), 0)
        self.assertEqual(PP.juger({"profil_paiement":"facture_60"}, "2025-01-01",
                                  dette={"montant":400}, aujourdhui="2026-12-10")["etat"], "suivi_facture")

    def test_solde_echeance_encaissements_et_impayes(self):
        doc = facture(payment_terms_template=C.MODELES_FACTURE["facture_30"])
        base = [mouvement("Sales Invoice", "FAC", 1000),
                mouvement(montant=-400, posting_date="2026-11-12", paid_to="Caisse", mode_of_payment="Espèces")]
        def bilan(mouvements, jour):
            return C.bilan(doc, base + mouvements, {"Banque"}, {"Caisse"}, jour)
        chq = mouvement(montant=-600, mode_of_payment="Chèque", paid_to="Chèques - A&S")
        s = bilan([chq], "2026-12-30")
        self.assertEqual((s["etat"], s["a_temps"], s["solde"]), ("delai", 400, 600))
        s = bilan([chq], "2026-12-31")
        self.assertEqual((s["etat"], s["retard"]), ("hors", 1))
        chq.paid_to = "Banque"
        chq.clearance_date = "2027-01-02"
        self.assertEqual(bilan([chq], "2026-12-31")["solde"], 600)
        s = bilan([chq], "2027-01-02")
        self.assertEqual((s["etat"], s["tardif"], s["retard"], s["solde"]), ("retard", 600, 3, 0))
        chq.paid_to = "Chèques sans provision - A&S"
        self.assertEqual(bilan([chq], "2026-12-30")["motif"], "impaye")
        chq.regularisation = True
        self.assertIsNone(bilan([chq], "2027-01-02")["solde"])

    def test_avoir_et_incertain(self):
        doc = facture()
        rows = [mouvement("Sales Invoice", "FAC", 1000), mouvement("Sales Invoice", "AV", -1000, avoir=1)]
        s = C.bilan(doc, rows, set(), set(), "2027-01-01")
        self.assertEqual((s["ajustements"], s["a_temps"], s["solde"], s["etat"]), (1000, 0, 0, "soldee_avec_ajustement"))
        rows[1] = mouvement(paid_to="Compte inconnu")
        self.assertIsNone(C.bilan(doc, rows, set(), set(), "2027-01-01")["solde"])
