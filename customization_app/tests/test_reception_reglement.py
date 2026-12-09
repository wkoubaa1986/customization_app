"""Traçabilité des copies de chèque/traite : tests sans écriture métier."""
from copy import deepcopy
from contextlib import contextmanager
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import reception_reglement as RR
from customization_app.patches import ensure_reception_reglement as INSTALL


class Piece(frappe._dict):
    def set(self, field, value):
        self[field] = value

    def is_new(self):
        return not self.get("existante")


def piece(**values):
    return Piece(dict({
        "doctype": "Payment Entry", "name": None, "docstatus": 0,
        "payment_type": "Receive", "party_type": "Customer", "party": "CLIENT-A",
        "company": "SOCIETE", "mode_of_payment": "Chèque", "paid_amount": 150,
        "received_amount": 150, "paid_from_account_currency": "TND",
        "paid_to_account_currency": "TND", "reference_no": "CHQ-12",
        "reference_date": "2027-03-01", "posting_date": "2027-03-01",
        "paid_to": "Chèques - A&S", "creation": "2026-12-08 10:11:12",
    }, **values))


def ancienne(**values):
    return piece(**dict({"name": "PE-ANCIENNE", "docstatus": 2,
                         "creation": "2026-10-12 08:09:10"}, **values))


@contextmanager
def environnement(sources=(), champs=True, amendee=None, types_comptes=None, impaye=None, historique=None):
    db = Mock()
    for methode in ("commit", "set_value", "sql", "insert", "delete"):
        getattr(db, methode).side_effect = AssertionError("Aucune écriture ni SQL direct autorisés")

    def value(doctype, name, fields, **kwargs):
        if doctype == "Account":
            return (types_comptes or {"Banque - A&S": "Bank"}).get(name)
        if doctype == "Payment Entry":
            return impaye if name == "PE-IMPAYEE" else amendee
        raise AssertionError(doctype)

    db.get_value.side_effect = value
    meta = Mock()
    meta.has_field.side_effect = lambda field: champs is True or field in (champs or [])
    def lecture_historique(rows):
        return {r["piece"]: (historique if historique is not None else {
            "date_reception": RR._jour(r["creation"]), "origine_reception": r["piece"],
            "source_date_reception": "creation_initiale"}) for r in rows}
    with patch.object(frappe, "db", db), \
            patch.object(frappe, "get_meta", return_value=meta), \
            patch.object(frappe, "get_all", return_value=list(sources)) as all_, \
            patch.object(RR.HIST, "lire", side_effect=lecture_historique), \
            patch.object(RR, "nowdate", return_value="2026-12-08"):
        yield db, all_


class TestReceptionReglement(unittest.TestCase):
    def test_creation_initiale_independante_echeance_et_dates_envoyees(self):
        for mode, compte in (("Chèque", "Chèques - A&S"), ("Traite Bancaire LC", "Traite Bancaire - A&S")):
            with self.subTest(mode=mode), environnement():
                doc = piece(mode_of_payment=mode, paid_to=compte,
                            **{RR.DATE: "2020-01-01", RR.ORIGINE: "PE-AUTRE"})
                RR.before_insert(doc)
                self.assertEqual(doc[RR.DATE], "2026-12-08")
                self.assertIsNone(doc[RR.ORIGINE])
                self.assertEqual(doc.reference_date, "2027-03-01")
                self.assertEqual(doc.posting_date, "2027-03-01")

    def test_creation_absente_utilise_horloge_serveur(self):
        with environnement():
            doc = piece(creation=None)
            RR.before_insert(doc)
            self.assertEqual(doc[RR.DATE], "2026-12-08")

    def test_schema_incomplet_piece_existante_et_hors_perimetre_intacts(self):
        variantes = [dict(existante=True), dict(payment_type="Internal Transfer"),
                     dict(payment_type="Pay"), dict(party_type="Supplier"), dict(mode_of_payment="Espèces")]
        for kwargs in variantes:
            with self.subTest(kwargs=kwargs), environnement() as (_db, all_):
                doc = piece(**kwargs)
                avant = deepcopy(doc)
                RR.before_insert(doc)
                self.assertEqual(doc, avant)
                all_.assert_not_called()
        for champs in (False, [RR.DATE], [RR.ORIGINE]):
            with self.subTest(champs=champs), environnement(champs=champs) as (_db, all_):
                doc = piece()
                avant = deepcopy(doc)
                RR.before_insert(doc)
                self.assertEqual(doc, avant)
                all_.assert_not_called()

    def test_copie_bancaire_preserve_date_conservee_et_origine_initiale(self):
        source = ancienne(paid_to="Banque - A&S", reference_no="CHQ-12 / BR:42",
                          **{RR.DATE: "2026-09-01", RR.ORIGINE: "PE-INITIALE"})
        avant = deepcopy(source)
        with environnement(sources=[source]) as (db, all_):
            doc = piece(paid_to="Banque - A&S", reference_no="CHQ-12 / BR:42 / RE:7",
                        **{RR.DATE: "1999-01-01", RR.ORIGINE: "PE-FALSIFIEE"})
            RR.before_insert(doc)
            self.assertEqual(doc[RR.DATE], "2026-09-01")
            self.assertEqual(doc[RR.ORIGINE], "PE-INITIALE")
            self.assertEqual(source, avant)
            self.assertEqual(all_.call_args.kwargs["filters"]["party"], "CLIENT-A")
            self.assertEqual(all_.call_args.kwargs["filters"]["docstatus"], ["in", [1, 2]])
            db.commit.assert_not_called()
            db.set_value.assert_not_called()

    def test_copie_ancienne_recupere_creation_du_portefeuille_encore_present(self):
        with environnement(sources=[ancienne()]):
            doc = piece(paid_to="Banque - A&S", reference_no="CHQ-12 / BR:42")
            RR.before_insert(doc)
            self.assertEqual(doc[RR.DATE], "2026-10-12")
            self.assertEqual(doc[RR.ORIGINE], "PE-ANCIENNE")

    def test_banque_ou_marqueur_sans_origine_ne_recoit_jamais_aujourdhui(self):
        variantes = [dict(paid_to="Banque - A&S"), dict(reference_no="CHQ-12 /BR:3"),
                     dict(reference_no="CHQ-12 / RE:8"), dict(paid_to="Chèques sans provision - A&S"),
                     dict(paid_to="Compte inconnu"), dict(paid_to=None)]
        for kwargs in variantes:
            with self.subTest(kwargs=kwargs), environnement():
                doc = piece(**kwargs, **{RR.DATE: "2020-01-01", RR.ORIGINE: "PE-FALSIFIEE"})
                RR.before_insert(doc)
                self.assertIsNone(doc[RR.DATE])
                self.assertIsNone(doc[RR.ORIGINE])

    def test_amendement_valide_reprend_source_soumise_ou_annulee(self):
        for statut in (1, 2):
            with self.subTest(statut=statut), environnement(amendee=ancienne(docstatus=statut)) as (_db, all_):
                doc = piece(amended_from="PE-ANCIENNE", paid_to="Banque - A&S")
                RR.before_insert(doc)
                self.assertEqual(doc[RR.DATE], "2026-10-12")
                self.assertEqual(doc[RR.ORIGINE], "PE-ANCIENNE")
                all_.assert_not_called()

    def test_source_autre_client_brouillon_montant_devise_ou_numero_refuses(self):
        variantes = [dict(party="AUTRE"), dict(docstatus=0), dict(party_type="Supplier"),
                     dict(payment_type="Pay"), dict(company="AUTRE"), dict(mode_of_payment="Traite"),
                     dict(paid_amount=151), dict(received_amount=151), dict(paid_amount="NaN"),
                     dict(paid_to_account_currency="EUR"), dict(paid_from_account_currency="EUR"),
                     dict(reference_no="CHQ-123"), dict(reference_date="2027-04-01"), dict(reference_date=None)]
        for kwargs in variantes:
            with self.subTest(kwargs=kwargs), environnement(amendee=ancienne(**kwargs)):
                doc = piece(amended_from="PE-ANCIENNE", paid_to="Banque - A&S")
                RR.before_insert(doc)
                self.assertIsNone(doc[RR.DATE])
                self.assertIsNone(doc[RR.ORIGINE])

    def test_numero_meme_prefixe_ne_suffit_pas(self):
        with environnement(sources=[ancienne(reference_no="CHQ-123")]):
            doc = piece(paid_to="Banque - A&S")
            RR.before_insert(doc)
            self.assertIsNone(doc[RR.DATE])

    def test_source_bancaire_non_tracee_n_invente_pas_reception(self):
        with environnement(sources=[ancienne(paid_to="Banque - A&S")]):
            doc = piece(paid_to="Banque - A&S", reference_no="CHQ-12 / BR:7")
            RR.before_insert(doc)
            self.assertIsNone(doc[RR.DATE])

    def test_dates_contradictoires_invalides_ou_futures_restant_a_verifier(self):
        variantes = [[ancienne(), ancienne(name="PE-2", creation="2026-10-13")],
                     [ancienne(**{RR.DATE: "date incorrecte"})],
                     [ancienne(**{RR.DATE: "2026-10-13"})],
                     [ancienne(creation="2027-01-01")]]
        for sources in variantes:
            with self.subTest(sources=sources), environnement(sources=sources):
                doc = piece(paid_to="Banque - A&S")
                RR.before_insert(doc)
                self.assertIsNone(doc[RR.DATE])

    def test_chaine_de_copies_meme_reception_et_borne_prudente(self):
        sources = [ancienne(**{RR.DATE: "2026-09-01"}),
                   ancienne(name="PE-2", creation="2026-11-02", paid_to="Banque - A&S",
                            reference_no="CHQ-12 / BR:3", **{RR.DATE: "2026-09-01", RR.ORIGINE: "PE-ANCIENNE"})]
        with environnement(sources=sources):
            doc = piece(paid_to="Banque - A&S")
            RR.before_insert(doc)
            self.assertEqual(doc[RR.DATE], "2026-09-01")
            self.assertEqual(doc[RR.ORIGINE], "PE-ANCIENNE")
        with environnement(sources=[ancienne()] * 51):
            doc = piece(paid_to="Banque - A&S")
            RR.before_insert(doc)
            self.assertIsNone(doc[RR.DATE])

    def test_aucun_montant_seul_ne_permet_recherche(self):
        with environnement(sources=[ancienne()]) as (_db, all_):
            doc = piece(reference_no="", paid_to="Banque - A&S")
            RR.before_insert(doc)
            self.assertIsNone(doc[RR.DATE])
            all_.assert_not_called()

    def test_numero_litteral_echappe_caracteres_like(self):
        with environnement() as (_db, all_):
            RR.before_insert(piece(reference_no="CHQ_12%"))
            self.assertEqual(all_.call_args.kwargs["filters"]["reference_no"], ["like", r"CHQ\_12\%%"])

    def test_premiere_copie_legacy_conserve_archive_plus_ancienne(self):
        historique = {"date_reception": "2026-06-02", "origine_reception": "PE-SUPPRIMEE",
                      "source_date_reception": "historique"}
        for compte in ("Chèques - A&S", "Banque - A&S"):
            with self.subTest(compte=compte), environnement(sources=[ancienne(paid_to=compte)], historique=historique):
                doc = piece(reference_no="CHQ-12 / BR:42", paid_to="Banque - A&S")
                RR.before_insert(doc)
                self.assertEqual(doc[RR.DATE], "2026-06-02")
                self.assertEqual(doc[RR.ORIGINE], "PE-SUPPRIMEE")

    def test_historique_ambigu_ne_fixe_pas_date_source_comme_exacte(self):
        with environnement(sources=[ancienne()], historique={"erreur_cycle": "instrument_duplique"}):
            doc = piece(paid_to="Banque - A&S")
            RR.before_insert(doc)
            self.assertIsNone(doc[RR.DATE])

    def test_recouvrement_date_nouveau_papier_sans_reprendre_impaye(self):
        impaye = ancienne(name="PE-IMPAYEE", docstatus=1, paid_to="Chèques sans provision - A&S",
                           **{RR.DATE: "2026-01-01"})
        with environnement(impaye=impaye) as (_db, all_):
            doc = piece(payment_type="Internal Transfer", party_type=None, party=None,
                        paid_from="Chèques sans provision - A&S", custom_impaye_origine="PE-IMPAYEE",
                        reference_no="CHQ-NOUVEAU", **{RR.DATE: "2026-01-01", RR.ORIGINE: "PE-IMPAYEE"})
            RR.before_insert(doc)
            self.assertEqual(doc[RR.DATE], "2026-12-08")
            self.assertIsNone(doc[RR.ORIGINE])
            self.assertEqual(all_.call_args.kwargs["filters"]["payment_type"], "Internal Transfer")
            self.assertEqual(all_.call_args.kwargs["filters"]["custom_impaye_origine"], "PE-IMPAYEE")

    def test_copie_recouvrement_preserve_nouvelle_reception_et_client_resolu(self):
        impaye = ancienne(name="PE-IMPAYEE", docstatus=1, paid_to="Chèques sans provision - A&S")
        source = ancienne(payment_type="Internal Transfer", party_type=None, party=None,
                          paid_from="Chèques sans provision - A&S", custom_impaye_origine="PE-IMPAYEE",
                          **{RR.DATE: "2026-10-12"})
        with environnement(sources=[source], impaye=impaye):
            doc = piece(payment_type="Internal Transfer", party_type=None, party=None,
                        paid_from="Chèques sans provision - A&S", custom_impaye_origine="PE-IMPAYEE",
                        paid_to="Banque - A&S", reference_no="CHQ-12 / BR:42")
            RR.before_insert(doc)
            self.assertEqual(doc[RR.DATE], "2026-10-12")
            self.assertEqual(doc[RR.ORIGINE], "PE-ANCIENNE")

    def test_recouvrement_origine_invalide_ou_copie_autre_impaye_refuses(self):
        impaye = ancienne(name="PE-IMPAYEE", docstatus=1, paid_to="Chèques sans provision - A&S")
        for origine in (None, dict(impaye, company="AUTRE"), dict(impaye, docstatus=2),
                        dict(impaye, paid_to="Banque - A&S")):
            with self.subTest(origine=origine), environnement(impaye=origine):
                doc = piece(payment_type="Internal Transfer", party_type=None, party=None,
                            paid_from="Chèques sans provision - A&S", custom_impaye_origine="PE-IMPAYEE",
                            **{RR.DATE: "2020-01-01"})
                RR.before_insert(doc)
                self.assertIsNone(doc[RR.DATE])
        source = ancienne(payment_type="Internal Transfer", party_type=None, party=None,
                          paid_from="Chèques sans provision - A&S", custom_impaye_origine="AUTRE-IMPAYE",
                          **{RR.DATE: "2026-10-12"})
        with environnement(impaye=impaye, sources=[source]):
            doc = piece(payment_type="Internal Transfer", party_type=None, party=None,
                        paid_from="Chèques sans provision - A&S", custom_impaye_origine="PE-IMPAYEE",
                        paid_to="Banque - A&S")
            RR.before_insert(doc)
            self.assertIsNone(doc[RR.DATE])


class TestInstallationReception(unittest.TestCase):
    def test_installe_seulement_deux_champs_sans_reprise_ni_commit(self):
        with patch.object(INSTALL, "create_custom_fields") as create, \
                patch.object(frappe, "clear_cache") as clear, environnement() as (db, _all):
            INSTALL.execute()
            INSTALL.execute()
            self.assertEqual(create.call_args_list[0], create.call_args_list[1])
            self.assertTrue(create.call_args.kwargs["update"])
            definitions = create.call_args.args[0]
            self.assertEqual(set(definitions), {"Payment Entry"})
            fields = definitions["Payment Entry"]
            self.assertEqual([f["fieldname"] for f in fields], [RR.DATE, RR.ORIGINE])
            self.assertEqual([f["fieldtype"] for f in fields], ["Date", "Data"])
            for f in fields:
                self.assertEqual((f["read_only"], f["allow_on_submit"], f["no_copy"]), (1, 0, 0))
            clear.assert_called_with(doctype="Payment Entry")
            db.commit.assert_not_called()
            db.set_value.assert_not_called()
            db.sql.assert_not_called()

