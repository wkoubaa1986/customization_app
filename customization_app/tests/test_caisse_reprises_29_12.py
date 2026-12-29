"""Reprises du 29 décembre, gardes, transaction et conséquences sur les comptages. Aucun site."""
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe.utils import CallbackManager

from customization_app import caisse_garde, caisse_paiements, caisse_tiroir
from customization_app.patches import caisse_al_buhaira_29_12 as B
from customization_app.patches import caisse_reprises_29_12 as commun
from customization_app.patches import caisse_scps_29_12 as S

JOUR = commun.JOUR
D = frappe._dict


def sql_sur(db):
    """Rejouer les requêtes Frappe sur les tables en mémoire, y compris les listes IN."""
    def sql(req, params, **kwargs):
        valeurs = []

        def convertir(val):
            if isinstance(val, tuple):
                return "(" + ",".join(convertir(x) for x in val) + ")"
            valeurs.append(str(val))
            return "?"

        return [D(r) for r in db.execute(req % tuple(map(convertir, params)), valeurs)]
    return sql


def comptage():
    return D(name=S.CLOTURE, caisse=S.CAISSE, date_cloture=JOUR, docstatus=1, statut="Validée",
             collecte_par="aquaworld.servicing@exemple", collecte_le=JOUR + " 18:07:50.123", solde_ouverture=0,
             encaissements_especes=2232.500, apports_especes=0, depenses_especes=48.920, solde_theorique=2183.580,
             especes_comptees=2334.600, ecart=151.020, especes_remises=2334.600, especes_recues=2334.600,
             note="151 dt facture scps", echanges="ancienne trace", fond_conserve=0,
             paiements_pris=json.dumps([dict(name=n, mode="Espèces", montant=m) for n, m in S.PRISES.items()]))


def dette(nom):
    ref, parts = S.DETTES[nom]
    return D(name=nom, docstatus=1, payment_type="Receive", party_type="Customer", party=S.CLIENT,
             paid_to="Dettes - A&S", mode_of_payment="Dette non payée", reference_no=ref,
             paid_amount=round(sum(parts), 3), montant=round(sum(parts), 3), commande=S.FACTURE, motif="",
             posting_date="2026-09-30", references=[D(reference_doctype="Sales Invoice",
             reference_name=S.FACTURE, allocated_amount=m) for m in parts])


def dossier_technicien():
    enc = D(name=B.ENC, owner="koubaawassim@exemple", docstatus=1, custom_allocation_manuelle=1, creation=JOUR,
            dette_client=[D(client=B.CLIENT, type="Espèces", espece=35, date=JOUR)],
            dettes_a_encaisser=[D(ref_paiement=B.DETTE, type="Espèces", espece=35, date=JOUR,
                                  bl="SAL-ORD-2026-04220")])
    pe = D(name=B.PE, reference_no=enc.name, docstatus=1, company=commun.COMPANY, payment_type="Receive",
           paid_to="Espèces - A&S", mode_of_payment="Espèces", paid_amount=35, received_amount=35, owner=enc.owner,
           party_type="Customer", party=B.CLIENT, party_name="Sté ALBUHAIRA INVEST", posting_date=JOUR,
           creation=JOUR + " 22:31:00", references=[D(reference_doctype="Sales Invoice",
                                                     reference_name=B.FACTURE, allocated_amount=35)])
    facture = D(name=B.FACTURE, docstatus=1, customer=B.CLIENT, posting_date="2026-12-07")
    cl = D(name="CLO-2945", caisse=B.BUREAU, docstatus=1, statut="Validée", date_cloture=JOUR,
           especes_comptees=117, paiements_pris="[]")
    return pe, enc, facture, cl


class TestSCPS(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))

    def test_comptage_du_dev_et_variantes_refusees(self):
        self.assertTrue(S.cloture_attendue(comptage()))
        for changement in (dict(statut="À collecter", docstatus=0, especes_comptees=2183.6), dict(docstatus=2),
                           dict(especes_recues=2334.599), dict(note="différente"), dict(ecart=151),
                           dict(paiements_pris="[]"), dict(paiements_pris="{"), dict(collecte_par=""),
                           dict(date_cloture="2026-12-30"), dict(caisse="Autre"), dict(collecte_le=None)):
            with self.subTest(changement=changement):
                self.assertFalse(S.cloture_attendue(D(comptage(), **changement)))

    def test_chaque_allocation_y_compris_le_timbre(self):
        for nom in S.DETTES:
            pe = dette(nom)
            self.assertTrue(S.dette_attendue(pe))
            pe.references[0].allocated_amount -= 0.001
            self.assertFalse(S.dette_attendue(pe))
            pe = dette(nom)
            pe.custom_cloture_caisse = "CLO"
            self.assertFalse(S.dette_attendue(pe))

    def test_six_prises_le_29_aucune_le_lendemain_et_meme_reference_du_tiroir(self):
        cl = comptage()
        valeurs = S.correction(cl, "ENC", "PE", "JE", "quand")
        self.assertEqual((valeurs["encaissements_especes"], valeurs["apports_especes"],
                          valeurs["solde_theorique"], valeurs["ecart"]), (2325.165, 58.335, 2334.580, 0.020))
        self.assertEqual(set(valeurs), {"encaissements_especes", "apports_especes", "solde_theorique",
                                       "ecart", "paiements_pris", "echanges"})
        self.assertTrue(valeurs["echanges"].startswith("ancienne trace"))
        self.assertFalse(S.cloture_attendue(D(cl, **valeurs)))
        self.assertEqual(caisse_tiroir.reference_de(1000, 0, 0, cl.ecart)["reference"],
                         caisse_tiroir.reference_de(1151, 0, 0, valeurs["ecart"])["reference"])
        prises = json.loads(valeurs["paiements_pris"])
        self.assertEqual(prises[-1], dict(name="PE", mode="Espèces", montant=92.665))
        self.assertEqual(len(prises), 6)
        lien = dict(caisse=S.CAISSE, cloture=S.CLOTURE, date=JOUR)
        liens = {p["name"]: lien for p in prises}
        db = self.enterContext(patch.object(frappe, "db", Mock()))
        db.has_column.return_value = True
        for jour in (JOUR, "2026-12-30"):
            db.sql.side_effect = [[D(cl, **valeurs)] if jour == JOUR else [], []]
            anciens = dict(paiements=[dict(name=p["name"], mode=p["mode"], amount=p["montant"],
                                           saisi_par=S.CAISSE) for p in prises])
            compte = caisse_paiements.appliquer_clotures([], anciens, {}, jour, jour, lien_de=liens)
            self.assertEqual(anciens["total"], 2325.165 if jour == JOUR else 0)
            self.assertFalse(any(c["figes"] or c["relus"] for c in compte))

    def test_allocation_datee_et_scripts_une_fois_pendant_migrate(self):
        db = self.enterContext(patch.object(frappe, "db", Mock()))
        db.get_value.side_effect = lambda dt, n, k: int(n.startswith("SAL-ORD-"))
        self.enterContext(patch.object(S.dettes, "_dettes", return_value=[dette(n) for n in S.DETTES]))
        for migration in (False, True):
            evenements = []
            doc = D(name="ENC", flags=D(), dette_client=[], dettes_a_encaisser=[])
            doc.append = lambda k, v: doc[k].append(D(v))
            doc.insert = lambda **kw: evenements.append("insert")
            doc.submit = lambda: evenements.append("submit")

            def script(dt, n):
                evt = dict(S.SCRIPTS)[n]
                return D(script_type="DocType Event", doctype_event=evt, reference_doctype="Encaissement Paiement",
                         execute_doc=lambda d: evenements.append(evt))

            with patch.object(frappe, "flags", D(in_migrate=migration)), patch.object(S, "lire", script), \
                    patch.object(frappe, "new_doc", return_value=doc):
                self.assertEqual(S._encaisser(), "ENC")
            self.assertEqual(evenements, ["insert", "After Save", "submit", "After Submit"] if migration
                             else ["insert", "submit"])
            self.assertEqual([l.date for l in doc.dette_client + doc.dettes_a_encaisser], [JOUR] * 4)
            self.assertEqual({l.ref_paiement: l.espece for l in doc.dettes_a_encaisser},
                             {n: dette(n).montant for n in S.DETTES})
            self.assertTrue(doc.custom_allocation_manuelle)
        db.commit.assert_not_called()

    def test_paiement_saisi_tard_exclu_des_orphelins_par_son_lien(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE `tabPayment Entry` (name, posting_date, creation, owner, party, party_name, mode_of_payment,
                paid_to, paid_amount, reference_no, docstatus, payment_type, custom_cloture_caisse,
                custom_exclu_caisse, amended_from);
            CREATE TABLE `tabCloture Caisse` (caisse, date_cloture, compte_le, creation, docstatus);
            INSERT INTO `tabPayment Entry` VALUES ('PE','2026-12-29','2026-12-30 09:00:00','a','C','C',
                'Espèces','Espèces - A&S',92.665,'ENC',1,'Receive',NULL,0,NULL);
        """)
        db.execute("INSERT INTO `tabCloture Caisse` VALUES (?,?,?,NULL,1)", (S.CAISSE, JOUR, JOUR + " 18:00:00"))

        self.enterContext(patch.object(frappe, "db", Mock(sql=sql_sur(db))))
        self.enterContext(patch.object(frappe.utils, "get_fullname", side_effect=str))
        self.enterContext(patch.object(caisse_paiements, "suivi_depuis", return_value=frappe.utils.get_datetime(JOUR)))
        places = self.enterContext(patch.object(caisse_paiements, "_ou_compte", return_value=[(S.CAISSE, JOUR)]))
        # Le témoin sans lien reviendrait au comptage suivant.
        self.assertEqual([p["name"] for p in caisse_paiements.orphelins(S.CAISSE, "2026-12-31")], ["PE"])
        places.reset_mock()
        db.execute("UPDATE `tabPayment Entry` SET custom_cloture_caisse=?", (S.CLOTURE,))
        self.assertEqual(caisse_paiements.orphelins(S.CAISSE, "2026-12-31"), [])
        places.assert_not_called()


class TestAttribution(unittest.TestCase):
    def base_paiements(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.create_function("CONCAT", 2, lambda a, b: a + b)
        db.executescript("""
            CREATE TABLE `tabPayment Entry` (name, company COLLATE NOCASE, party, party_type, mode_of_payment,
                paid_from, paid_to, creation, owner, posting_date, reference_no, reference_date, payment_type,
                paid_amount, received_amount, paid_from_account_currency, paid_to_account_currency, amended_from,
                custom_source_sales_order, custom_source_row_uid, custom_impaye_origine, custom_reception_reglement_le,
                custom_reception_reglement_origine, docstatus, custom_exclu_caisse);
            CREATE TABLE `tabRegularisation Caisse` (cle UNIQUE, nature, caisse, poche, document_type,
                document, montant, date_anomalie);
        """)
        self.enterContext(patch.object(frappe, "db", Mock(sql=sql_sur(db))))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(patch.object(caisse_garde.R, "_repartitions", return_value={}))
        self.enterContext(patch.object(caisse_paiements, "liens", return_value={}))
        return db

    def test_papiers_de_dette_pointes_dans_la_seule_caisse_du_technicien(self):
        from customization_app import caisse_cloture as cloture, caisse_pointage as pointage

        db = self.base_paiements()
        anciens = dict(paiements=[])
        for nom, mode, compte, montant, numero in (
                ("A", "Chèque", "Chèques - A&S", 10, "0000001 - BIAT"),
                ("B", "Chèque", "Chèques - A&S", 10, "0000002 - BIAT"),
                ("C", "Traite bancaire LC", "Traite Bancaire - A&S", 5.125, "0012")):
            db.execute("""INSERT INTO `tabPayment Entry` (name, company, party, mode_of_payment, paid_to, creation,
                owner, posting_date, payment_type, paid_amount, docstatus, reference_no)
                VALUES (?, ?, 'Client', ?, ?, ?, 'tech', ?, 'Receive', ?, 1, ?)""",
                       (nom, commun.COMPANY, mode, compte, JOUR + " 12:00:00", JOUR, montant, numero))
            anciens["paiements"].append(dict(name=nom, mode=mode, date=JOUR, amount=montant, reference_no=numero))
        contexte = ({}, {}, {"tech": "Technicien"}, {}, {})
        self.enterContext(patch.object(caisse_garde, "_contexte", return_value=contexte))
        self.enterContext(patch.object(caisse_garde.HIST, "lire", return_value={}))
        _, alertes = caisse_garde.R._attribuer([], anciens, JOUR, JOUR)
        self.assertEqual(alertes, [])
        data = {"anciens": anciens}
        self.assertEqual(caisse_paiements.pris_par(data, "Bureau"), [])
        self.assertEqual(cloture.pieces_attendues(data, "Technicien"),
                         {"Chèque": dict(nb=2, total=20), "Traite": dict(nb=1, total=5.125)})
        mesures = dict(data=data)
        self.assertEqual(cloture._pieces_a_pointer("Technicien", mesures, None), {"source": "jour"})
        attendu = pointage.attendu_pour("Technicien", mesures)
        self.assertFalse(pointage.pointer(attendu, {"Chèque": [10, 10], "Traite": [5.125]})["ecarts"])
        self.assertTrue(pointage.pointer(attendu, {"Chèque": [20], "Traite": [5.125]})["ecarts"])

    def test_rapport_paiement_libre_et_rattachement_cible(self):
        pe, _, _, _ = dossier_technicien()
        db = self.base_paiements()
        for nom in (B.PE, "AUTRE"):
            db.execute("""INSERT INTO `tabPayment Entry` (name, company, party, mode_of_payment, paid_to, creation,
                owner, posting_date, payment_type, paid_amount, docstatus)
                VALUES (?, ?, ?, 'Espèces', ?, ?, ?, ?, 'Receive', 35, 1)""",
                       (nom, pe.company, pe.party, pe.paid_to, pe.creation, pe.owner, JOUR))

        self.enterContext(patch.object(caisse_garde, "_contexte", return_value=({}, {}, {pe.owner: B.BUREAU}, {}, {})))

        def rapport():
            lignes = dict(paiements=[dict(name=nom, mode="Espèces", date=JOUR, amount=35,
                                          saisi_par_reel=B.BUREAU) for nom in (B.PE, "AUTRE")])
            caisse_garde.R._attribuer([], lignes, JOUR, JOUR)
            self.assertTrue(all(p["saisi_par_reel"] == B.BUREAU for p in lignes["paiements"]))
            return [p["saisi_par"] for p in lignes["paiements"]]

        self.assertEqual(rapport(), [B.BUREAU, B.BUREAU])
        db.execute("""INSERT INTO `tabRegularisation Caisse` VALUES (?,?,?,'Caisse','Payment Entry',?,35,?)""",
                   (caisse_tiroir.cle_paiement(B.PE), caisse_tiroir.PAIEMENT_RATTACHE, B.TECHNICIEN, B.PE, JOUR))
        self.assertEqual(rapport(), [B.TECHNICIEN, B.BUREAU])
        db.execute("UPDATE `tabRegularisation Caisse` SET poche='Collecte'")
        self.assertEqual(rapport(), [B.BUREAU, B.BUREAU])

    def test_une_seule_piece_et_une_seule_caisse(self):
        pe, enc, facture, cl = dossier_technicien()
        self.assertTrue(B.concordent(pe, enc, facture, cl))
        for changement in (dict(owner="autre"), dict(received_amount=34), dict(custom_cloture_caisse="CLO"),
                           dict(docstatus=2), dict(custom_exclu_caisse=1), dict(reference_no="autre")):
            self.assertFalse(B.concordent(D(pe, **changement), enc, facture, cl))
        cl.paiements_pris = json.dumps([dict(name=B.PE)])
        self.assertFalse(B.concordent(pe, enc, facture, cl))

    def test_encaisseur_rectifie_et_saisie_conservee(self):
        pe, enc, facture, cl = dossier_technicien()
        auteurs = {pe.owner: B.BUREAU}
        def caisse():
            return caisse_garde.prevoir(pe, [], {}, {}, auteurs, {(B.BUREAU, JOUR): JOUR + " 19:00:00"})
        self.assertEqual(caisse()["caisse"], B.BUREAU)
        pe.caisse_reception = B.TECHNICIEN
        self.assertEqual((caisse()["caisse"], caisse()["jour"]), (B.TECHNICIEN, JOUR))
        self.assertEqual(pe.owner, enc.owner)


class TestReprises(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.after_commit = CallbackManager()
        self.db.get_value.return_value = None
        self.log = self.enterContext(patch.object(frappe, "log_error"))
        self.message = self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(frappe, "get_traceback", return_value="trace"))

    def test_dev_aucune_ecriture(self):
        cl = comptage()
        cl.update(statut="À collecter", docstatus=0, especes_comptees=2183.6)
        with patch.object(S, "lire", return_value=cl):
            S.execute()
        B.execute()
        self.assertEqual(self.message.call_count, 2)
        self.assertTrue(all("rien fait" in appel.args[0] for appel in self.message.call_args_list))
        self.log.assert_not_called()
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_erreur_apres_paiement_rollback_local_sans_effacer_les_autres_callbacks(self):
        effets = []
        self.db.after_commit.add(lambda: effets.append("avant"))
        def echec():
            self.db.after_commit.add(lambda: effets.append("à annuler"))
            raise RuntimeError("erreur simulée")
        commun.executer("essai", echec)
        self.db.rollback.assert_called_once_with(save_point="essai")
        self.log.assert_called_once()
        self.db.after_commit.run()
        self.assertEqual(effets, ["avant"])
        self.db.commit.assert_not_called()

    def test_reprise_et_second_passage_scps(self):
        cl = comptage()
        self.enterContext(patch.object(frappe, "session", D(user="avant")))
        self.enterContext(patch.object(frappe, "flags", D()))
        self.enterContext(patch.object(frappe, "set_user", side_effect=lambda u: frappe.session.update(user=u)))
        self.enterContext(patch.object(S, "now_datetime", return_value=JOUR))
        self.enterContext(patch.object(S, "lire", return_value=cl))
        self.enterContext(patch.object(S, "_encaisser", return_value="ENC"))
        self.enterContext(patch.object(S, "_paiement", return_value="PE"))
        self.db.get_all.return_value = []       # aucune commande marquée « outil de paiement »
        self.db.sql.side_effect = [[], [(S.argent_liquide.COMPTE_ESPECES, 151),
                                        (S.dettes.COMPTE_DETTES, -92.665),
                                        (S.caisse_sans_client.DEFAULT_DEBIT_ACCOUNT, -58.335)]]
        self.enterContext(patch.object(S.argent_liquide, "apports",
                                       return_value=[dict(name="JE", caisse=S.CAISSE, montant=S.SANS_CLIENT)]))
        je = self.enterContext(patch.object(S.caisse_sans_client, "enregistrer", return_value="JE"))

        def verifier(doc):
            commun.exiger(S.cloture_attendue(doc), "état différent")
            return "titulaire"

        def modifier(dt, nom, champs, *a, **kw):
            if dt == "Cloture Caisse":
                cl.update(champs)

        self.db.set_value.side_effect = modifier
        with patch.object(S, "_verifier_dossier", verifier):
            S.execute()
            S.execute()
        self.assertEqual(frappe.session.user, "avant")
        self.log.assert_not_called()
        self.assertEqual(cl.ecart, 0.020)
        je.assert_called_once()
        self.db.set_value.assert_any_call("Payment Entry", "PE", "custom_cloture_caisse", S.CLOTURE,
                                          update_modified=False)
        self.assertEqual(self.db.set_value.call_count, 2)
        self.db.commit.assert_not_called()

    def test_rattachement_sans_ecriture_comptable_et_second_passage(self):
        pe, enc, facture, cl = dossier_technicien()
        docs = {d.name: d for d in (pe, enc, facture, cl)}
        self.enterContext(patch.object(B, "lire", side_effect=lambda dt, n: docs[n]))
        self.enterContext(patch.object(frappe, "session", D(user="avant")))
        self.enterContext(patch.object(frappe, "get_all", return_value=["ferchichiaaymen687@exemple"]))
        self.enterContext(patch.object(B.caisse_collecte, "_caisse_de", return_value=B.TECHNICIEN))
        self.enterContext(patch.object(B, "now_datetime", return_value=JOUR))
        self.db.exists.return_value = False
        self.db.get_value.side_effect = [None, 1, None, "REG"]
        self.enterContext(patch.object(caisse_garde, "attributions", side_effect=[
            {B.PE: dict(caisse=c, reception=JOUR)} for c in (B.BUREAU, B.TECHNICIEN)]))
        creer = self.enterContext(patch.object(frappe, "get_doc"))
        B.execute()
        B.execute()
        self.log.assert_not_called()
        creer.assert_called_once()
        reg = creer.call_args.args[0]
        self.assertEqual((reg["caisse"], reg["document"], reg["poche"], reg["effet"]),
                         (B.TECHNICIEN, B.PE, "Caisse", 0))
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()
