"""Caisse, doublon SOGEC 37835. Tests sans site, sans base et sans appel externe."""
import unittest
from datetime import date
from unittest import mock

from customization_app import caisse_defaire as R
from customization_app import caisse_depenses as C
from customization_app import caisse_doublon_facture as D


ORIGINALE = {
    "name": "ACC-JV-2026-00563", "jour": date(2026, 8, 14), "montant": 748.940, "meme_ttc": True,
    "user_remark": "Dépense divers Quincaillerie : Fac SOGEC du 14-08-2026 / Chq N° 4001011",
}


class TestRefusCertain(unittest.TestCase):
    def test_numero_et_fournisseur_identiques_refuses_avant_toute_ecriture(self):
        je = C.frappe._dict(name="JE-A", user_remark="Fournisseur : STE SOGEC\nFacture n° 037835")
        for type_depense in C.TYPES_PAIEMENT_NET:
            with (
                self.subTest(type_depense=type_depense),
                mock.patch.object(C.frappe.local, "flags", C.frappe._dict(in_test=False), create=True),
                mock.patch.object(C.frappe, "only_for"),
                mock.patch.object(C.frappe, "get_system_settings", return_value=None),
                mock.patch.object(C.frappe, "get_all", return_value=[]),
                mock.patch.object(C.frappe, "db", mock.Mock()) as db,
                mock.patch.object(C, "message_doublon", return_value="déjà saisie"),
                mock.patch.object(C.frappe, "throw", side_effect=C.frappe.ValidationError) as refus,
                mock.patch.object(C, "_ecriture") as ecrire,
                mock.patch.object(D, "rechercher") as indices,
            ):
                db.sql.return_value = [je]
                with self.assertRaises(C.frappe.ValidationError):
                    C.creer(type_depense, 748.94, "Pas payé", description="Quincaillerie",
                            photo_facture="photo", fournisseur="SOGEC", numero_facture="N°37835")
                self.assertEqual(refus.call_args.args[0], "déjà saisie")
                self.assertIn("Dépense caisse —%", db.sql.call_args.args[1])
                self.assertIn("Dépense à payer —%", db.sql.call_args.args[1])
                indices.assert_not_called()
                ecrire.assert_not_called()

    def test_la_banque_lue_a_la_place_du_fournisseur_ne_suffit_pas_au_refus(self):
        with mock.patch.object(C.frappe, "get_all", return_value=[]), mock.patch.object(C.frappe, "db", mock.Mock()) as db:
            db.sql.return_value = [C.frappe._dict(user_remark="Fournisseur : SOGEC\nFacture n° 37835")]
            self.assertIsNone(C.facture_deja_saisie("37835", fournisseur="BANQUE EZZITOUNA"))


class TestIndices(unittest.TestCase):
    def test_sogec_numero_seulement_sur_les_trois_scans(self):
        scans = [dict(ORIGINALE, file_name=f"Fac N° 37835 - SOGEC du 14-08-2026-p{i}.pdf")
                 for i in range(1, 4)]
        self.assertEqual(D._rapprocher(scans, [], "37835"), [{
            "doctype": "Journal Entry", "name": ORIGINALE["name"], "jour": "2026-08-14",
            "lien": "/app/journal-entry/ACC-JV-2026-00563",
            "montant": 748.94, "indices": ["fichier", "ttc"]}])

    def test_liens_des_trois_autres_sources_sans_donnees_de_la_piece(self):
        for dt, route in (("Depense A Payer", "depense-a-payer"),
                          ("Facture Achat a Saisir", "facture-achat-a-saisir"),
                          ("Purchase Invoice", "purchase-invoice")):
            with self.subTest(doctype=dt):
                source = dict(ORIGINALE, doctype=dt, name="Exemple 1")
                piece, = D._rapprocher([], [source], None)
                self.assertEqual(piece["lien"], f"/app/{route}/Exemple%201")
                self.assertNotIn("user_remark", piece)

    def test_chacun_des_champs_suffit_meme_sans_date_ou_si_le_montant_differe(self):
        for champ, indice in (("user_remark", "remarque"), ("remark", "remarque"),
                              ("cheque_no", "reference"), ("file_name", "fichier")):
            with self.subTest(champ=champ):
                je = dict(ORIGINALE, meme_ttc=False, **{champ: "Fac. n°037835 - SOGEC"})
                piece, = D._rapprocher([je], [], "N° 37835")
                self.assertEqual(piece["indices"], [indice])

    def test_reference_alphanumerique(self):
        je = dict(ORIGINALE, meme_ttc=False, cheque_no="Fact. n° fa-2026/017")
        self.assertEqual(D._rapprocher([je], [], "FA2026 017")[0]["indices"], ["reference"])

    def test_pas_de_sous_chaine_ni_de_numero_d_ecriture_automatique(self):
        for nom in ("137835", "378350", "A37835", "37835X", "37\n835", "facture-ACC-JV-2026-00563.pdf"):
            with self.subTest(nom=nom):
                je = dict(ORIGINALE, file_name=nom)
                self.assertEqual(D._rapprocher([je], [], "00563" if nom.endswith(".pdf") else "37835"), [])

    def test_ttc_seul_en_caisse_meme_sans_numero(self):
        for prefixe in (C.PREFIXE_CAISSE, C.PREFIXE_A_PAYER):
            je = dict(ORIGINALE, cheque_no=prefixe + "Quincaillerie")
            self.assertEqual(D._rapprocher([je], [], None)[0]["indices"], ["ttc"])

    def test_une_seule_piece_pour_le_meme_achat_et_priorite_aux_indices_cumules(self):
        je = dict(ORIGINALE, file_name="SOGEC 37835.pdf")
        fiche = {"doctype": "Facture Achat a Saisir", "name": "FAS-A", "jour": ORIGINALE["jour"],
                 "montant": 748.94, "journal_entry": je["name"], "purchase_invoice": "PI-A"}
        facture = dict(fiche, doctype="Purchase Invoice", name="PI-A", journal_entry=None, purchase_invoice=None)
        autre = dict(facture, name="PI-B")
        pieces = D._rapprocher([je], [autre, facture, fiche], "37835")
        self.assertEqual([p["name"] for p in pieces], [je["name"], "PI-B"])
        self.assertEqual([p["name"] for p in D._rapprocher([], [facture, fiche], "")], ["FAS-A"])

    def test_sans_date_ni_numero_aucune_lecture(self):
        self.assertEqual(D.rechercher("N° ", 748.94, None, jours=12), [])

    def test_fenetre_centree_sur_la_facture_et_exclusions_de_correction(self):
        reprise = {"origine": "JE-A", "fiche": "FAS-A", "depense": "DAP-A"}
        with mock.patch.object(D.frappe, "db", mock.Mock()) as db:
            db.sql.side_effect = [[], []]
            D.rechercher(None, 748.94, "2026-08-14", jours=D.FENETRE_JOURS, reprise=reprise)
        self.assertEqual(db.sql.call_count, 2)
        for appel in db.sql.call_args_list:
            params = appel.args[1]
            self.assertEqual((params["debut"], params["fin"]), (date(2026, 7, 15), date(2026, 9, 13)))
            self.assertIsNone(params["numero"])
            self.assertEqual({k: params[k] for k in reprise}, reprise)

    def test_refaire_ecarte_aussi_le_stock_les_bls_rouverts_et_le_brouillon_supprime(self):
        inv = {"je": "JE-A", "depense": {"name": "DAP-A"}, "fiche": {"name": "FAS-A"},
               "part": {"journal_entry": "JE-STOCK", "fiche": "FAS-STOCK"},
               "bls": [{"name": "FAS-BL", "journal_entry": "JE-BL"}],
               "achat": {"purchase_invoice": "PI-A"}}
        reprise = R._pieces_remplacees(inv)
        jes = [dict(ORIGINALE, name=nom, file_name="37835.pdf") for nom in ("JE-STOCK", "JE-BL")]
        fiches = [dict(ORIGINALE, doctype="Facture Achat a Saisir", name=nom) for nom in ("FAS-STOCK", "FAS-BL")]
        achats = [dict(ORIGINALE, doctype="Purchase Invoice", name=nom) for nom in ("PI-A", "PI-B")]
        with mock.patch.object(D.frappe, "db", mock.Mock()) as db:
            db.sql.side_effect = [jes, fiches + achats]
            pieces = D.rechercher("37835", 748.94, "2026-08-14", jours=D.FENETRE_JOURS, reprise=reprise)
        self.assertEqual([p["name"] for p in pieces], ["PI-B"])
        self.assertEqual((reprise["origine"], reprise["fiche"], reprise["depense"]), ("JE-A", "FAS-A", "DAP-A"))

    def test_refaire_ignore_le_brouillon_et_les_fiches_remplacees_dans_le_refus_strict(self):
        fiche = C.frappe._dict(name="FAS-A", numero_facture="37835")
        pi = C.frappe._dict(name="PI-A", bill_no="37835")
        sans = {("Facture Achat a Saisir", "FAS-A"), ("Purchase Invoice", "PI-A")}
        with mock.patch.object(C.frappe, "get_all", side_effect=[[fiche], [pi], [fiche], [pi, C.frappe._dict(pi, name="PI-B")]]):
            self.assertIsNone(C.facture_deja_saisie("37835", supplier="SOGEC", exclure=sans))
            self.assertEqual(C.facture_deja_saisie("37835", supplier="SOGEC", exclure=sans)["name"], "PI-B")


class ControleSuivant(Exception):
    """Interrompre la saisie au contrôle de retenue, avant toute écriture réelle."""


class TestAlerte(unittest.TestCase):
    def setUp(self):
        self.args = dict(type_depense="Dépense avec facture", montant=748.94, mode="Pas payé",
                         description="Quincaillerie", fournisseur="BANQUE EZZITOUNA",
                         numero_facture="37835", date_facture="2026-08-14", photo_facture="scan")
        self.piece = dict(ORIGINALE, file_name="Fac N° 37835 - SOGEC.pdf")
        self.journal = [self.piece]
        self.enterContext(mock.patch.object(C.frappe.local, "flags", C.frappe._dict(in_test=False, mute_messages=True),
                                            create=True))
        self.reponse = self.enterContext(mock.patch.object(C.frappe.local, "response", {}, create=True))
        self.enterContext(mock.patch.object(C.frappe, "only_for"))
        self.enterContext(mock.patch.object(C.frappe, "get_system_settings", return_value=None))
        self.db = self.enterContext(mock.patch.object(C.frappe, "db", mock.Mock()))
        self.db.sql.side_effect = lambda sql, params, as_dict: self.journal if "tabFile" in sql else []
        self.db.get_value.return_value = None
        self.enterContext(mock.patch.object(C, "_rapprocher_fournisseur", return_value={"certain": None}))
        self.strict = self.enterContext(mock.patch.object(C, "facture_deja_saisie", return_value=None))
        self.suivant = self.enterContext(mock.patch.object(C, "_controle_retenue", side_effect=ControleSuivant))

    def _alerte(self, action=C.creer, **kw):
        self.reponse.clear()
        with self.assertRaises(D.DoublonFacturePossible):
            action(**dict(self.args, **kw))
        alerte = self.reponse["doublon_facture"]
        self.assertEqual(alerte["pieces"][0]["name"], ORIGINALE["name"])
        self.assertTrue(alerte["empreinte"])
        return alerte["empreinte"]

    def test_les_deux_types_bloquent_et_seule_la_confirmation_adequate_permet_de_continuer(self):
        for type_depense in C.TYPES_PAIEMENT_NET:
            with self.subTest(type_depense=type_depense):
                self.args["type_depense"] = type_depense
                empreinte = self._alerte()
                self.assertEqual(self._alerte(confirmation_doublon=1), empreinte)
                self.suivant.assert_not_called()
                with self.assertRaises(ControleSuivant):
                    C.creer(**self.args, confirmation_doublon=empreinte)
                self.suivant.reset_mock()
        self.db.commit.assert_not_called()

    def test_changement_de_saisie_ou_de_liste_redemande_confirmation(self):
        empreinte = self._alerte()
        self.assertNotEqual(self._alerte(montant=749, confirmation_doublon=empreinte), empreinte)
        self.journal.append(dict(self.piece, name="JE-B"))
        self.assertNotEqual(self._alerte(confirmation_doublon=empreinte), empreinte)
        self.suivant.assert_not_called()

    def test_une_confirmation_ne_leve_jamais_un_refus_strict(self):
        empreinte = self._alerte()
        self.strict.return_value = {"name": "JE-A"}
        with mock.patch.object(C, "message_doublon", return_value="Déjà saisie"):
            with self.assertRaisesRegex(C.frappe.ValidationError, "Déjà saisie"):
                C.creer(**self.args, confirmation_doublon=empreinte)
        self.suivant.assert_not_called()

    def test_sans_numero_le_ttc_reste_controle(self):
        self.piece["cheque_no"] = C.PREFIXE_CAISSE + "Quincaillerie"
        self._alerte(numero_facture=None)
        self.strict.assert_not_called()
        self.assertEqual(self.reponse["doublon_facture"]["pieces"][0]["indices"], ["ttc"])

    def test_aucun_indice_ou_depense_non_facturee(self):
        with self.assertRaises(ControleSuivant):
            C.creer(**dict(self.args, type_depense="Dépense non facturée", mode="Espèces"))
        self.db.sql.assert_not_called()
        self.journal.clear()
        with self.assertRaises(ControleSuivant):
            C.creer(**self.args)
        self.assertNotIn("doublon_facture", self.reponse)

    def test_reprise_fournie_par_le_navigateur_refusee(self):
        with self.assertRaisesRegex(C.frappe.ValidationError, "Corriger"):
            C.creer(**self.args, reprise={"origine": ORIGINALE["name"]})
        self.suivant.assert_not_called()

    def test_corriger_avertit_avant_annulation_et_ignore_les_pieces_corrigees(self):
        je = mock.Mock()
        je.name = "JE-A"
        fiche = {"name": "FAS-A", "supplier": "SOGEC"}
        with (
            mock.patch.object(C, "_ecriture_de_caisse", return_value=(je, {}, fiche, None, "")),
            mock.patch.object(C, "_photos_de_l_ecriture", return_value=("scan", None)) as photos,
        ):
            empreinte = self._alerte(C.corriger, journal_entry=je.name)
            je.cancel.assert_not_called()
            photos.assert_not_called()
            self.db.set_value.assert_not_called()
            self.assertEqual(self.strict.call_args.kwargs["sauf_fiche"], "FAS-A")
            self.assertEqual(self.strict.call_args.kwargs["sauf_ecriture"], je.name)
            with self.assertRaises(ControleSuivant):
                C.corriger(journal_entry=je.name, **self.args, confirmation_doublon=empreinte)
            je.cancel.assert_called_once()
            self.assertEqual(self.strict.call_count, 2)

    def test_refaire_avertit_avant_de_defaire_et_recontrole_au_second_clic(self):
        inv = {"je": "JE-A", "depense": {"name": "DAP-A"}, "fiche": None,
               "infos": {}, "caisse": "A", "auteur": "employe"}
        with (
            mock.patch.object(R, "inventaire", return_value=inv),
            mock.patch.object(R, "_motif", return_value=""),
            mock.patch.object(R, "_auteur_utilisable", return_value=True),
            mock.patch.object(R.frappe, "session", C.frappe._dict(user="employe")),
            mock.patch.object(R.frappe, "set_user"),
            mock.patch.object(R.frappe, "get_doc"),
            mock.patch.object(C, "_photos_de_l_ecriture", return_value=("scan", None)),
            mock.patch.object(R, "_fichiers", return_value={}) as fichiers,
            mock.patch.object(R, "defaire") as defaire,
        ):
            empreinte = self._alerte(R.refaire, journal_entry=inv["je"])
            defaire.assert_not_called()
            fichiers.assert_not_called()
            self.assertEqual(self.db.sql.call_args.args[1]["depense"], "DAP-A")
            with self.assertRaises(ControleSuivant):
                R.refaire(journal_entry=inv["je"], **self.args, confirmation_doublon=empreinte)
            defaire.assert_called_once_with(inv)
            self.assertEqual(self.strict.call_count, 2)


class TestLectureFournisseur(unittest.TestCase):
    def test_la_banque_du_rib_ne_designe_ni_le_fournisseur_ni_la_charge(self):
        from bank_retenue_sync.ai import invoice_extract

        for type_depense, photo, format_attendu in (
            ("Dépense avec facture", "data:application/pdf;base64,JVBERg==", "input_file"),
            ("Facture d'achat", "data:image/jpeg;base64,/9j/", "input_image"),
        ):
            with self.subTest(type_depense=type_depense):
                client = mock.Mock()
                client.responses.create.side_effect = [
                    mock.Mock(output_text='{"supplier_name":"SOGEC","invoice_no":"37835","total_ttc":748.94}'),
                    mock.Mock(output_text='{"description":"Achat de quincaillerie","type_document":"facture"}'),
                ]
                with (
                    mock.patch.object(invoice_extract, "_get_client_model_temp", return_value=(client, "test", 0)),
                    mock.patch.object(C.frappe.local, "flags", C.frappe._dict(in_test=False), create=True),
                    mock.patch.object(C.frappe, "only_for"),
                    mock.patch.object(C.frappe, "get_system_settings", return_value=None),
                    mock.patch.object(C, "_consigne_matricule", return_value=""),
                    mock.patch.object(C, "comptes_classifiables", return_value=[]),
                    mock.patch.object(C, "_rapprocher_fournisseur", return_value={
                        "certain": None, "candidats": [], "motif": ""}),
                ):
                    lu = C.analyser(photo, type_depense)
                extraction, description = client.responses.create.call_args_list
                contenu = extraction.kwargs["input"][0]["content"]
                self.assertEqual(contenu[0]["type"], format_attendu)
                for consigne in (contenu[1]["text"], description.kwargs["instructions"]):
                    for terme in ("RIB", "numéro de compte", "banque du fournisseur", "cachet",
                                  "matricule fiscal", "frais bancaires"):
                        self.assertIn(terme, consigne)
                self.assertIn("supplier_name à null", contenu[1]["text"])
                self.assertEqual(lu["fournisseur"], "SOGEC")
                self.assertIn("quincaillerie", lu["description"])
                self.assertEqual(lu["montant"], 748.94)
