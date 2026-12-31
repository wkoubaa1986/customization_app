"""Avoir lié à un BL de retour (29/12/2026) — les décisions, sans base.

Ce qui se teste : ce que vaut un retour POUR UNE COMMANDE, ce qu'il reste à en rendre une fois un
avoir fait, et les refus. Le SQL et l'écriture de journal se rejouent sur le site, en transaction
annulée.
"""
import sqlite3
import unittest
from collections import defaultdict
from inspect import unwrap
from unittest.mock import Mock, patch

import frappe
from customization_app import avoir_client, avoir_retour as A, badges_client, relance_retenue

from customization_app.avoir_retour import (
    erreur_avoir,
    lignes_de_la_commande,
    montant_lisible,
    reste_et_proposition,
    resume_articles,
    valeur_du_retour,
)

SO = "WEB1-007881"


def ligne(montant, commande=SO, qte=-1, nom="Filtre"):
    return {"amount": montant, "against_sales_order": commande, "qty": qte, "item_name": nom}


def retour(rendu=120.0, plafond=121.0, deja=0.0):
    return dict(name="MAT-DN-2026-04530", rendu=rendu, plafond=plafond, deja=deja,
                **reste_et_proposition(rendu, plafond, deja))


class TestValeur(unittest.TestCase):
    def test_le_cas_reel_du_14_septembre(self):
        # BL de retour de 121,000 dont 1,000 de timbre : l'avoir fait à la main valait 120,000.
        v = valeur_du_retour([ligne(-100.0), ligne(-20.0)], SO, -120.0, -121.0)
        self.assertEqual(v, {"rendu": 120.0, "plafond": 121.0})

    def test_un_retour_de_deux_commandes_ne_donne_que_sa_part_sans_timbre(self):
        v = valeur_du_retour([ligne(-100.0), ligne(-50.0, "SAL-ORD-2026-00001")], SO, -150.0, -151.0)
        self.assertEqual(v, {"rendu": 100.0, "plafond": 100.0})

    def test_ligne_sans_commande_comptee_si_le_retour_n_a_qu_elle(self):
        v = valeur_du_retour([ligne(-100.0), ligne(-10.0, None)], SO, -110.0, -111.0)
        self.assertEqual(v, {"rendu": 110.0, "plafond": 111.0})

    def test_ligne_sans_commande_ignoree_si_deux_commandes(self):
        lignes = [ligne(-100.0), ligne(-10.0, None), ligne(-5.0, "AUTRE")]
        self.assertEqual(valeur_du_retour(lignes, SO, -115.0, -116.0)["rendu"], 100.0)

    def test_aucune_ligne_rattachee_on_suit_le_bl_rendu(self):
        lignes = [ligne(-30.0, None)]
        self.assertEqual(valeur_du_retour(lignes, SO, -30.0, -31.0, {SO})["rendu"], 30.0)
        self.assertEqual(valeur_du_retour(lignes, SO, -30.0, -31.0, {SO, "AUTRE"})["rendu"], 0.0)
        self.assertEqual(valeur_du_retour(lignes, SO, -30.0, -31.0)["rendu"], 0.0)

    def test_reprise_d_un_echange_a_zero(self):
        self.assertEqual(valeur_du_retour([ligne(0.0, None)], SO, 0.0, 0.0, {SO}), {"rendu": 0.0, "plafond": 0.0})

    def test_lignes_retenues(self):
        miennes, seule = lignes_de_la_commande([ligne(-1.0), ligne(-2.0, "AUTRE")], SO)
        self.assertEqual((len(miennes), seule), (1, False))


class TestReste(unittest.TestCase):
    def test_rien_encore_fait(self):
        self.assertEqual(reste_et_proposition(120.0, 121.0, 0.0), {"reste": 121.0, "propose": 120.0})

    def test_avoir_partiel(self):
        self.assertEqual(reste_et_proposition(120.0, 121.0, 60.0), {"reste": 61.0, "propose": 60.0})

    def test_tout_est_fait(self):
        self.assertEqual(reste_et_proposition(120.0, 121.0, 120.0), {"reste": 1.0, "propose": 0.0})
        self.assertEqual(reste_et_proposition(120.0, 121.0, 121.0), {"reste": 0.0, "propose": 0.0})


class TestProposition(unittest.TestCase):
    def test_sommes_affectees_validees_avoir_utilise_compris(self):
        # Exécuter le SQL de la lecture groupée sur deux commandes fictives, sans site.
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE `tabSales Order` (name, customer, company, grand_total, docstatus, per_billed, custom_retour_colis);
            INSERT INTO `tabSales Order` VALUES ('A','X','S',500,1,0,0), ('B','X','S',500,1,0,0);
            CREATE TABLE `tabSales Invoice` (name, docstatus, is_return);
            CREATE TABLE `tabSales Invoice Item` (parent, sales_order);
            INSERT INTO `tabSales Invoice` VALUES ('F1',2,0), ('F2',1,0);
            INSERT INTO `tabSales Invoice Item` VALUES ('F1','A'), ('F2','B');
            CREATE TABLE `tabPayment Entry` (name, party, company, party_type, payment_type, docstatus, mode_of_payment, paid_to);
            INSERT INTO `tabPayment Entry` VALUES
                ('P','X','S','Customer','Receive',1,'Espèces','Espèces - A&S'),
                ('D','X','S','Customer','Receive',1,'Dette non payée','Dettes - A&S'),
                ('T','X','S','Customer','Receive',1,'Dette non payée','Livraison Aramex - A&S'),
                ('V','X','S','Customer','Receive',1,'Dette non payée','Perte de non paiement - A&S'),
                ('L','X','S','Customer','Receive',1,'Perte de paiement','Perte de non paiement - A&S'),
                ('N','X','S','Customer','Receive',2,'Carte','Banque');
            CREATE TABLE `tabPayment Entry Reference` (parent, reference_doctype, reference_name, allocated_amount);
            INSERT INTO `tabPayment Entry Reference` VALUES
                ('P','Sales Order','A',400), ('P','Sales Order','B',70), ('D','Sales Order','A',30),
                ('L','Sales Order','A',20), ('N','Sales Order','A',60), ('T','Sales Order','B',11), ('V','Sales Order','B',7);
            CREATE TABLE `tabJournal Entry` (name, company, mode_of_payment, docstatus);
            INSERT INTO `tabJournal Entry` VALUES ('J','S','Avoir client',1), ('K','S','Avoir client',0);
            CREATE TABLE `tabJournal Entry Account` (parent, party, party_type, reference_type, reference_name,
                                                    credit_in_account_currency);
            INSERT INTO `tabJournal Entry Account` VALUES ('J','X','Customer','Sales Order','A',50),
                ('J','X','Customer',NULL,NULL,50), ('K','X','Customer','Sales Order','A',40);
        """)

        db.executescript("""
            ALTER TABLE `tabSales Invoice` ADD customer DEFAULT 'X';
            ALTER TABLE `tabSales Invoice` ADD company DEFAULT 'S';
            ALTER TABLE `tabSales Invoice` ADD custom_numero_facture DEFAULT '2755';
            ALTER TABLE `tabSales Invoice` ADD grand_total DEFAULT 500;
            ALTER TABLE `tabSales Invoice Item` ADD amount DEFAULT 500;
            ALTER TABLE `tabPayment Entry` ADD posting_date DEFAULT '2026-01-01';
            ALTER TABLE `tabPayment Entry` ADD modified;
            ALTER TABLE `tabPayment Entry` ADD paid_amount;
            ALTER TABLE `tabPayment Entry` ADD reference_no;
            ALTER TABLE `tabPayment Entry` ADD custom_source_sales_order;
            ALTER TABLE `tabPayment Entry Reference` ADD idx;
            ALTER TABLE `tabPayment Entry Reference` ADD name;
            ALTER TABLE `tabJournal Entry` ADD custom_source_sales_order;
            ALTER TABLE `tabJournal Entry Account` ADD user_remark;
        """)

        def executer(sql, params, as_dict):
            def citer(valeur):
                if isinstance(valeur, tuple):
                    return "(" + ",".join(map(citer, valeur)) + ")"
                return db.execute("SELECT quote(?)", (valeur,)).fetchone()[0]
            args = {k: citer(v) for k, v in params.items()} if isinstance(params, dict) else tuple(map(citer, params))
            return [frappe._dict(dict(r)) for r in db.execute(sql % args)]

        with patch.object(frappe, "db", Mock(sql=executer)), patch.object(relance_retenue, "detecter", return_value={}), \
                patch.object(badges_client, "clients_de_passage", return_value=set()):
            commandes = A._commandes({"A", "B"})
            self.assertEqual(commandes["B"].factures, [dict(name="F2", numero="2755")])
            self.assertEqual(len(commandes["B"].dettes), 1)
            with patch.object(badges_client, "clients_de_passage", return_value={"X"}):
                comptoir = A._commandes({"A", "B"})
                self.assertEqual(comptoir["B"].dettes, [])
                self.assertEqual(len(comptoir["A"].dettes), 1)
            with patch.object(relance_retenue, "detecter", return_value={
                    "X": [dict(piece_doctype="Sales Order", piece="A")]}):
                self.assertEqual(A._commandes({"A"})["A"].dettes, [])
            db.executescript("""
                INSERT INTO `tabPayment Entry Reference` (parent, reference_doctype, reference_name, allocated_amount)
                    VALUES ('D','Sales Invoice','F2',12),('D','Sales Invoice','F2',8),('P','Sales Invoice','F2',10);
            """)
            facture = A._commandes({"B"})["B"]
            self.assertEqual((facture.dette, facture.recu), (20, 80))
            self.assertEqual({d["document"]: d["avant"] for d in facture.dettes}, {"A": 30, "F2": 20})
            # Comptoir : sur la facture commune, la dette d'une autre commande est celle d'une autre personne.
            with patch.object(badges_client, "clients_de_passage", return_value={"X"}):
                self.assertEqual(A._commandes({"B"})["B"].dettes, [])
                db.execute("UPDATE `tabPayment Entry` SET reference_no='B' WHERE name='D'")
                self.assertEqual([d["origine"] for d in A._commandes({"B"})["B"].dettes], ["B", "B"])
            # Chèque tenu, encaissé, revenu impayé, puis remplacé par le client (transfert à part).
            db.executescript("""
                ALTER TABLE `tabPayment Entry` ADD paid_from;
                ALTER TABLE `tabPayment Entry` ADD custom_impaye_origine;
                INSERT INTO `tabSales Order` VALUES ('C','Y','S',500,1,0,0);
                INSERT INTO `tabPayment Entry` (name, party, company, party_type, payment_type, docstatus, mode_of_payment,
                    paid_to, paid_amount) VALUES ('Q','Y','S','Customer','Receive',1,'Chèque','Chèques - A&S',500);
                INSERT INTO `tabPayment Entry Reference` (parent, reference_doctype, reference_name, allocated_amount)
                    VALUES ('Q','Sales Order','C',400);
            """)

            def lu():
                c = A._commandes({"C"})["C"]
                return c.recu, c.en_main

            self.assertEqual(lu(), (0, 400))
            for compte, attendu in [("Economiq Aqua Solution - A&S", (0, 0)), ("Traite Bancaire - A&S", (0, 400)),
                                    ("BIAT - A&S", (400, 0)), ("Chèques sans provision - A&S", (0, 0))]:
                db.execute("UPDATE `tabPayment Entry` SET paid_to=? WHERE name='Q'", (compte,))
                self.assertEqual(lu(), attendu, compte)
            for nom, compte, montant in [("T1", "Espèces - A&S", 100), ("T2", "Chèques - A&S", 300),
                                         ("T3", A.COMPTE_PERTE, 100)]:
                db.execute("""INSERT INTO `tabPayment Entry` (name, payment_type, docstatus, paid_from, paid_to, paid_amount,
                    custom_impaye_origine) VALUES (?,'Internal Transfer',1,'Chèques sans provision - A&S',?,?,'Q')""",
                           (nom, compte, montant))
            self.assertEqual(lu(), (80, 240))
        self.assertEqual((commandes["A"].recu, commandes["A"].facturee), (450, False))
        self.assertEqual((commandes["B"].recu, commandes["B"].facturee), (70, True))
        self.assertEqual((commandes["A"].dette, commandes["A"].aramex), (30, 0))
        self.assertEqual((commandes["B"].dette, commandes["B"].aramex), (0, 11))

    def test_quatre_reglements(self):
        # reçu, dette du client → avoir, dette à diminuer. Le dernier : ni payé ni dû (colis refusé).
        for recu, due, avoir, dette in [(500, 0, 100, 0), (450, 50, 50, 50), (200, 300, 0, 100), (0, 500, 0, 100),
                                        (0, 0, 0, 0)]:
            with self.subTest(recu=recu, due=due):
                self.assertEqual(reste_et_proposition(100, 101, 0, ttc=500, recu=recu, cumul_rendu=100, dette=due),
                                 dict(reste=101, propose=avoir, dette=dette))

    def test_la_dette_corrigee_par_le_bureau_n_est_plus_a_diminuer(self):
        for recu, due in [(450, 0), (200, 200), (0, 400)]:
            self.assertEqual(reste_et_proposition(100, 101, 0, ttc=500, recu=recu, cumul_rendu=100, dette=due)["dette"], 0)

    def test_un_avoir_partiel_ne_change_pas_la_dette(self):
        for recu, deja, avoir, dette in [(450, 20, 30, 50), (450, 50, 0, 50), (500, 101, 0, 0)]:
            self.assertEqual(reste_et_proposition(100, 101, deja, ttc=500, recu=recu, cumul_rendu=100, dette=500 - recu),
                             dict(reste=101 - deja, propose=avoir, dette=dette))

    def setUp(self):
        self.commandes = {n: frappe._dict(name=n, customer="C", recu=350, dette=150, grand_total=500)
                          for n in (SO, "B")}
        self.bls = [frappe._dict(name=n, return_against="BL" + n, customer="C",
                                 posting_date=A.RAPPEL_DEPUIS, total=-100, grand_total=-101)
                    for n in ("R1", "R2")]
        self.lignes = {b.name: [frappe._dict(ligne(-100))] for b in self.bls}
        self.origines = defaultdict(set)
        self.lies = defaultdict(list)
        self.libres = defaultdict(list)

    def bilan(self):
        return A._dossiers(self.bls, self.commandes, self.lignes, self.origines, self.lies, self.libres)

    def test_deux_bl_successifs_la_part_payee_n_est_proposee_qu_une_fois(self):
        a, b = self.bilan()
        self.assertEqual((a["etat"], a["propose"], a["dette"]), ("À régler", 0, 100))
        self.assertEqual((b["etat"], b["propose"], b["dette"]), ("À régler", 50, 50))
        self.lies["R2", "C"] = [dict(commande=SO, montant=20)]
        b = self.bilan()[1]
        self.assertEqual((b["reste"], b["propose"], b["dette"]), (81, 30, 50))
        self.lies["R2", "C"].append(dict(commande=SO, montant=30))
        self.assertEqual(self.bilan()[1]["a_regler"], 50)
        self.lies["R2", "C"].append(dict(commande=SO, montant=50, dette_diminuee=50))
        self.assertEqual(self.bilan()[1]["etat"], "Réglé")

    def test_un_retour_de_deux_commandes_ne_decompte_pas_l_avoir_de_l_autre(self):
        self.lignes["R2"].append(frappe._dict(ligne(-200, "B")))
        self.lies["R2", "C"] = [dict(commande=SO, montant=20)]
        parts = {r["commande"]: r for r in self.bilan() if r["name"] == "R2"}
        self.assertEqual((parts[SO]["propose"], parts[SO]["reste"]), (30, 80))
        self.assertEqual((parts["B"]["propose"], parts["B"]["reste"]), (50, 200))

    def test_ligne_sans_commande_avec_et_sans_origine(self):
        self.lignes["R1"] = [frappe._dict(ligne(-200, None))]
        self.origines["BLR1"].add(SO)
        self.assertEqual(self.bilan()[0]["propose"], 50)
        self.origines["BLR1"].add("B")
        r = self.bilan()[0]
        self.assertEqual((r["etat"], r["propose"], r["commande"]), ("Rien à rendre", 0, None))

    def _etats(self):
        return [(r["etat"], r["a_regler"], r["attend"]) for r in self.bilan()]

    def test_vente_payee_par_un_cheque_pas_encore_encaisse(self):
        # Wassim, 31/12/2026 : les dettes diminuent tout de suite, l'avoir attend l'argent.
        v = self.commandes[SO]
        v.update(recu=0, dette=0, dettes=[], en_main=500)
        self.assertEqual(self._etats(), [(A.ATTEND, 0, 100)] * 2)
        self.assertEqual([r["raison"] for r in self.bilan()], ["", ""])
        v.dettes = [dict(avant=130)]                       # une autre vente du client : la dette sert dans l'ordre des BL
        self.assertEqual(self._etats(), [("À régler", 100, 0), ("À régler", 30, 70)])
        v.update(recu=50, en_main=450)                     # un acompte en espèces ne s'ajoute pas à une dette plus grande
        self.assertEqual(self._etats(), [("À régler", 100, 0), ("À régler", 30, 70)])
        v.update(recu=500, en_main=0)                      # encaissé
        self.assertEqual(self._etats(), [("À régler", 100, 0)] * 2)
        v.update(recu=0, en_main=80)
        self.assertEqual(self._etats(), [("À régler", 80, 0), ("Rien à rendre", 0, 0)])

    def test_le_reste_qui_attend_le_cheque_n_est_jamais_oublie(self):
        v = self.commandes[SO]
        self.bls = self.bls[:1]
        un = dict(commande=SO, montant=60, dette_diminuee=60, cible=100)
        deux = dict(commande=SO, montant=40, dette_diminuee=0, cible=100)
        baisse = dict(commande=SO, montant=30, dette_diminuee=0, cible=90)
        v.update(dette=0, dettes=[], recu=0, en_main=500, emis={"J": 60})
        self.lies["R1", "C"] = [un]
        self.assertEqual(self._etats(), [(A.ATTEND, 0, 40)])
        v.update(recu=500, en_main=0)
        self.assertEqual(self._etats(), [("À régler", 40, 0)])
        self.assertEqual(self.bilan()[0]["reste"], 40)     # la valeur décidée ne remonte pas
        v.update(recu=0)                                   # chèque rendu au client, vente jamais payée
        r = self.bilan()[0]
        self.assertEqual((r["etat"], r["raison"]), ("Rien à rendre",
                         "Chèque ou traite non encaissé : le reste sera dû quand le client aura payé."))
        v.update(recu=500)
        for avoirs, attendu in [([un, deux], ("Réglé", 0, 0)), ([un, baisse], ("Réglé", 0, 0)),
                                ([deux], ("À régler", 60, 0)), ([baisse], ("À régler", 60, 0))]:
            self.lies["R1", "C"], v.emis = avoirs, {str(i): a["montant"] for i, a in enumerate(avoirs)}
            self.assertEqual(self._etats(), [attendu], avoirs)

    def test_ancien_retour_avec_avoirs_libres(self):
        self.bls[0].posting_date = "2026-12-28"
        self.commandes[SO].recu = 500
        self.libres["C"] = [dict(date="2026-12-27"), dict(date="2026-12-29")]
        r = self.bilan()[0]
        self.assertEqual((r["etat"], r["propose"], r["libres"]), ("Avant le suivi", 0, [dict(date="2026-12-29")]))

    def test_facture_et_raisons_sans_avoir(self):
        self.commandes[SO].facturee = True
        r = self.bilan()[1]
        self.assertEqual((r["etat"], r["propose"], r["dette"]), ("À régler", 50, 50))
        self.assertIsNone(erreur_avoir(r, 10))
        self.lies["R2", "C"] = [dict(commande=SO, montant=50, dette_diminuee=20)]
        self.assertEqual(self.bilan()[1]["etat"], "Réglé")   # facturée après l'avoir
        self.lies.clear()
        self.commandes[SO].update(facturee=False, recu=0, dette=500)
        self.assertEqual([(r["etat"], r["dette"], r["raison"]) for r in self.bilan()], [("À régler", 100, "")] * 2)
        self.commandes[SO].dette = 130
        self.assertEqual([r["a_regler"] for r in self.bilan()], [100, 30])
        self.commandes[SO].update(dette=0, aramex=500)
        self.assertEqual(self.bilan()[1]["raison"], "Paiement attendu d’Aramex")
        self.commandes[SO].aramex = 0
        self.assertEqual(self.bilan()[1]["raison"], "Commande non payée")
        self.commandes[SO].custom_retour_colis = 1
        self.assertEqual(self.bilan()[1]["raison"], "Colis refusé")
        self.bls[1].custom_echange_de = "BL"
        self.lignes["R2"] = [frappe._dict(ligne(0, None))]
        self.assertEqual(self.bilan()[1]["raison"], "Reprise d’échange")

    def test_creation_interdite_meme_sans_retour_et_avant_lecture(self):
        def refuser(message, exc):
            raise exc(message)

        with patch.object(frappe, "get_roles", return_value=["Responsable magasin", "Magasinier principal"]), \
                patch.object(frappe, "throw", refuser), patch.object(avoir_client, "_", str), \
                patch.object(frappe, "get_doc") as lire:
            for bl in ("R1", None):
                with self.assertRaises(frappe.PermissionError):
                    unwrap(avoir_client.create_avoir_from_sales_order)(SO, 20, bl_retour=bl)
            lire.assert_not_called()

    def test_sans_retour_le_motif_est_obligatoire(self):
        commande = self.commandes[SO]
        commande.update(company="S", docstatus=1)
        with patch.object(avoir_client, "peut_creer_avoir", return_value=True), patch.object(frappe, "db", Mock()), \
                patch.object(avoir_client, "_commande", return_value=commande), patch.object(avoir_client, "_", str), \
                patch.object(avoir_client, "flt", lambda v, p: round(float(v), p)), \
                patch.object(frappe, "new_doc") as creer, \
                patch.object(frappe, "throw", side_effect=frappe.ValidationError) as refus:
            with self.assertRaises(frappe.ValidationError):
                unwrap(avoir_client.create_avoir_from_sales_order)(SO, 20, posting_date=A.RAPPEL_DEPUIS, remark=" ")
        self.assertIn("motif", refus.call_args.args[0])
        creer.assert_not_called()

    def test_tout_employe_sauf_le_magasinier_et_les_techniciens(self):
        for roles, fiche, attendu in [
                (["Responsable magasin", "Sales Manager"], "E", True),                  # Jamel, Sadok
                (["Sales Manager"], "E", True),                                         # Salma, sans le stock
                (["Magasinier principal", "Responsable magasin"], "E", False),          # Hedi
                (["Technicien"], "E", False), (["Sous-traitant"], "E", False), (["Partenaire"], "E", False),
                (["Accounts Manager", "Magasinier principal", "Partenaire"], None, True),  # la direction
                (["Sales Manager"], None, False)]:                                      # parti, ou sans fiche
            with patch.object(frappe, "get_roles", return_value=roles), \
                    patch.object(frappe, "session", frappe._dict(user="u"), create=True), \
                    patch.object(frappe, "db", Mock(exists=Mock(return_value=fiche))):
                self.assertEqual(avoir_client.peut_creer_avoir(), attendu, roles)

    def test_bureau_cree_un_avoir_sans_reference_comptable_sur_la_bonne_part(self):
        commande = self.commandes[SO]
        commande.update(company="S", docstatus=1, advance_paid=500)
        journal = Mock()
        journal.name = "J"
        lignes = []

        def ajouter(table, compte):
            lignes.append(frappe._dict(compte))
            return lignes[-1]

        journal.append = ajouter
        with patch.object(frappe, "get_roles", return_value=["Accounts Manager"]), \
                patch.object(frappe, "new_doc", return_value=journal), patch.object(frappe, "db", Mock()), \
                patch.object(avoir_client, "_commande", return_value=commande), \
                patch.object(avoir_client, "flt", lambda v, p: round(float(v), p)), \
                patch.object(A, "champ_pose", return_value=True), patch.object(A, "retours", return_value=self.bilan()), \
                patch.object(A, "tracer") as tracer:
            reponse = unwrap(avoir_client.create_avoir_from_sales_order)(
                SO, 30, bl_retour="R2", posting_date=A.RAPPEL_DEPUIS, deja_vu=0, propose_vu=50)
        self.assertEqual(reponse["paye"], 350)
        self.assertEqual(lignes[0].user_remark, A.PREFIXE_COMMANDE + SO)
        self.assertNotIn("reference_name", lignes[0])
        self.assertEqual(lignes[0].credit_in_account_currency, lignes[1].debit_in_account_currency)
        journal.db_set.assert_called_once_with(A.CHAMP, "R2", update_modified=False)
        journal.submit.assert_called_once()
        tracer.assert_called_once()

    def test_avoir_partiel_deja_cree_depuis_le_clic(self):
        with patch.object(A, "champ_pose", return_value=True), patch.object(A, "retours", return_value=[retour(deja=10)]), \
                patch.object(A, "_", str), patch.object(frappe, "throw", side_effect=frappe.ValidationError):
            with self.assertRaises(frappe.ValidationError):
                A.verifier(None, retour()["name"], 10, deja_vu=0)
            with self.assertRaises(frappe.ValidationError):
                A.verifier(None, retour()["name"], 10, deja_vu=10, propose_vu=15)


class TestRefus(unittest.TestCase):
    def test_accepte_les_articles_et_le_timbre(self):
        self.assertIsNone(erreur_avoir(retour(), 120.0))
        self.assertIsNone(erreur_avoir(retour(), 121.0))

    def test_refuse_au_dela_du_bl(self):
        self.assertIn("dépasse", erreur_avoir(retour(), 121.001))
        self.assertIn("121,000", erreur_avoir(retour(), 500.0))

    def test_refuse_le_second_avoir_entier(self):
        erreur = erreur_avoir(retour(deja=120.0), 120.0)
        self.assertIn("dépasse", erreur)
        self.assertIn("déjà 120,000", erreur)

    def test_refuse_un_retour_deja_solde(self):
        self.assertIn("déjà donné tout son avoir", erreur_avoir(retour(deja=121.0), 1.0))

    def test_refuse_un_bl_qui_n_est_pas_un_retour_de_la_commande(self):
        self.assertIn("n'est pas un retour validé", erreur_avoir(None, 10.0))

    def test_un_avoir_partiel_puis_le_reste(self):
        self.assertIsNone(erreur_avoir(retour(deja=60.0), 61.0))


class TestTexte(unittest.TestCase):
    def test_montant(self):
        self.assertEqual(montant_lisible(1234.5), "1 234,500")
        self.assertEqual(montant_lisible(0), "0,000")

    def test_articles(self):
        self.assertEqual(resume_articles([ligne(-1, qte=-2, nom="Acc020-A"), ligne(-1, qte=-1, nom="Filtre")]),
                         "2 × Acc020-A, 1 × Filtre")
        self.assertTrue(resume_articles([ligne(-1, nom="A%d" % i) for i in range(6)]).endswith("… (+2)"))


if __name__ == "__main__":
    unittest.main()
