"""Tests unitaires sur pièces fictives, sans site, réseau, SQL ni écriture métier."""
import ast
from datetime import date
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import frappe
from bank_retenue_sync.facturation import tva
from customization_app import assistant_chatgpt as A
from customization_app import cloture_analyse as C
from customization_app import cloture_archives as Z
from customization_app import cloture_lecture as L
from customization_app import mcp_chatgpt as M

AU = date(2027, 1, 7)
MOIS = "2026-12"
ID = dict(site=L.DEV, acces="LECTURE_SOUS_PERMISSIONS", societe=A.CD.COMPANY, date_site=str(AU))


def temoin(groupe="Particulier", flag="Non"):
    so = dict(name="SO-001", customer="TIERS", net_total=100, grand_total=119, per_billed=0,
              advance_paid=0, delivery_status="Fully Delivered", currency="TND", status="To Bill",
              delivery_date=MOIS+"-02", docstatus=1)
    item = dict(parent="SO-001", name="L1", item_code="ARTICLE", item_group="Filtres", uom="Unité",
                qty=1, rate=100, net_amount=100)
    return dict(clients={"TIERS": dict(customer_group=groupe, custom_generation_facture_mensuelle=flag)},
                commandes={"SO-001": so}, cibles={"SO-001"}, factures={}, paiements={}, references={},
                lignes_facture=[], articles={"SO-001": [item]}, taxes={}, prix={}, livrees={"SO-001"},
                clients_incertains=set(), bl={"DN-001": dict(customer="TIERS", is_return=0)},
                bons=[dict(parent="DN-001", against_sales_order="SO-001", so_detail="L1",
                           item_code="ARTICLE", qty=1)])


def payer(d, mode="Chèque", montant=119, non_affecte=0, date_pe="2026-12-01"):
    d["paiements"]["PE-001"] = dict(party="TIERS", mode_of_payment=mode, paid_amount=montant,
                                   unallocated_amount=non_affecte, payment_type="Receive", paid_to="Banque",
                                   paid_from_account_currency="TND", paid_to_account_currency="TND",
                                   posting_date=date_pe)
    d["references"]["PE-001"] = ([dict(reference_doctype="Sales Order", reference_name="SO-001",
                                        allocated_amount=montant-non_affecte)] if montant > non_affecte else [])


def facturer(d):
    d["factures"]["INV-001"] = dict(customer="TIERS", status="Paid", is_return=0, currency="TND",
                                     docstatus=1, posting_date="2026-12-09", net_total=100,
                                     total_taxes_and_charges=19, grand_total=119, outstanding_amount=0)
    d["lignes_facture"].append(dict(parent="INV-001", so_detail="L1", sales_order="SO-001",
                                      item_code="ARTICLE", qty=1, net_amount=100))
    d["taxes"]["INV-001"] = [dict(rate=19, tax_amount=19, item_wise_tax_detail={"ARTICLE": [19, 19]})]
    payer(d)
    d["references"]["PE-001"][0].update(reference_doctype="Sales Invoice", reference_name="INV-001")


def analyser(d):
    r = C.Rapport(MOIS, AU)
    C.rapprochement(r, d, ("Banque",), tva.ventiler)
    return r


class Ventes(unittest.TestCase):
    def test_tarif_ou_repli_theorique_sans_creation(self):
        d = temoin()
        self.assertEqual(analyser(d).totaux["diagnostic_0_5"], "30.000")
        d["prix"]["ARTICLE"] = [dict(price_list_rate=82, uom="Unité", currency="TND")]
        self.assertEqual(analyser(d).totaux["diagnostic_0_5"], "41.000")
        self.assertFalse(d["factures"])

    def test_mensuels_y_compris_solde(self):
        for groupe in C.PRO:
            for mode in ("Chèque", "Virement", "Traite", "Carte de crédit"):
                d = temoin(groupe, "Oui")
                payer(d, mode, 49, 9)
                r = analyser(d)
                self.assertEqual(r.totaux["diagnostic_0_5"], "0.000")
                self.assertEqual(r.totaux["montants_tnd"]["avances_mensuelles"], "49.000")
                self.assertEqual(r.totaux["montants_tnd"]["restes_mensuels_ht"], "100.000")
                self.assertEqual(len(r.lignes["mensuels"]), 2)

    def test_avance_ancienne_non_affectee(self):
        d = temoin("Quincaillerie", "Oui")
        payer(d, "Virement", 40, 40, "2026-11-30")
        r = analyser(d)
        self.assertEqual(r.totaux["montants_tnd"]["avances_anterieures_mensuelles"], "40.000")
        self.assertEqual(r.totaux["montants_tnd"]["banque_mensuels"], "0.000")
        self.assertIn("avance_non_affectee", r.resultat()["anomalies"])

    def test_pro_sans_paiement(self):
        self.assertEqual(analyser(temoin("Compte Pro", "Oui")).totaux["diagnostic_0_5"], "0.000")

    def test_paiement_mensuel_sur_facture_hors_mois(self):
        d = temoin("Quincaillerie", "Oui")
        payer(d, "Chèque")
        d["references"]["PE-001"][0].update(reference_doctype="Sales Invoice", reference_name="INV-999")
        d["autres"] = {"INV-999": dict(customer="TIERS", docstatus=1)}
        d["liens_externes"] = [dict(parent="INV-999", sales_order="SO-001")]
        r = analyser(d)
        self.assertIn("paiement_facture_hors_mois", r.resultat()["anomalies"])
        self.assertEqual(r.lignes["mensuels"][0]["commandes"], ["SO-001"])
        self.assertEqual(r.lignes["mensuels"][0]["mode"], "cheque")
        self.assertEqual(r.totaux["montants_tnd"]["factures_ttc"], "0.000")
        self.assertEqual(r.totaux["diagnostic_0_5"], "0.000")

    def test_avance_et_reste_sur_commande(self):
        d = temoin("Compte Pro", "Oui")
        payer(d, "Virement", 39, 9)
        r = analyser(d)
        self.assertEqual(r.lignes["mensuels"][1]["reste_apres_avance"], "89.000")
        self.assertIn("avance_commande_a_rapprocher", r.resultat()["anomalies"])

    def test_ambiguite_exclue(self):
        for groupe, flag in (("Compte Pro", None), ("Particulier", "Oui"), ("Quincaillerie", "Non")):
            r = analyser(temoin(groupe, flag))
            self.assertIn("vente_a_verifier", r.resultat()["anomalies"])
            self.assertEqual(r.totaux["diagnostic_0_5"], "0.000")

    def test_affectation_incoherente(self):
        d = temoin()
        payer(d)
        d["references"]["PE-001"] *= 2
        r = analyser(d)
        self.assertIn("dette_ou_paiement_ambigu", r.resultat()["anomalies"])
        self.assertEqual(r.totaux["diagnostic_0_5"], "0.000")

    def test_dette_ne_paie_pas(self):
        d = temoin()
        facturer(d)
        d["paiements"]["PE-001"]["mode_of_payment"] = "Dette non payée"
        self.assertIn("reglement_non_explique", analyser(d).resultat()["anomalies"])

    def test_tva_et_reglement(self):
        d = temoin()
        facturer(d)
        r = analyser(d)
        self.assertEqual(r.totaux["montants_tnd"]["tva"], "19.000")
        self.assertEqual(r.resultat()["decision"], "A_VERIFIER")
        self.assertEqual(r.lignes["factures"][0]["affecte"], "119.000")
        d["factures"]["INV-001"]["grand_total"] = 121
        self.assertIn("ecart_tva_ou_ttc", analyser(d).resultat()["anomalies"])

    def test_montant_identique_article_different(self):
        d = temoin()
        facturer(d)
        d["lignes_facture"][0]["item_code"] = "AUTRE"
        self.assertIn("liaison_facture_inconnue", analyser(d).resultat()["anomalies"])

    def test_facture_interne(self):
        d = temoin()
        facturer(d)
        d["factures"]["INV-001"]["status"] = "G-Auto-12-2026"
        r = analyser(d)
        self.assertIn("facture_interne_ou_ambigue", r.resultat()["anomalies"])
        self.assertEqual(r.totaux["diagnostic_0_5"], "0.000")

    def test_livraison_partielle(self):
        d = temoin()
        d["bons"][0]["qty"] = 0.5
        r = analyser(d)
        self.assertIn("quantite_non_livree_ou_hors_mois", r.resultat()["anomalies"])
        self.assertEqual(r.totaux["diagnostic_0_5"], "0.000")


class Controle(unittest.TestCase):
    def test_identite_toutes_les_frontieres(self):
        from bank_retenue_sync.api import cloture
        societe = {"name": A.CD.COMPANY, "default_currency": "TND"}
        with patch.object(A, "_acces"), patch.object(cloture, "_guard") as guard, \
                patch.object(frappe, "get_roles", return_value=["Accounts User"]), \
                patch.object(L, "lire", return_value=[societe]) as lire, \
                patch.object(L, "nowdate", return_value=str(AU)), \
                patch.object(frappe, "conf", {"developer_mode": 1}), \
                patch.object(frappe.local, "site", L.DEV, create=True):
            self.assertTrue(L.identite()["societe_verifiee"])
            guard.assert_called_once()
            frappe.local.site = L.PRODUCTION
            self.assertEqual(L.identite()["acces"], "SITE_NON_RECONNU")
            frappe.conf["developer_mode"] = 0
            self.assertEqual(L.identite()["environnement"], "PRODUCTION")
            lire.return_value = [societe, societe]
            self.assertEqual(L.identite()["acces"], "SOCIETE_NON_VERIFIEE")
            frappe.local.site = "autre.invalid"
            self.assertEqual(L.identite()["acces"], "SITE_NON_RECONNU")

    def test_projection_orm_mensuels(self):
        d = temoin("Compte Pro", "Oui")
        payer(d, non_affecte=19)
        p = d["paiements"]["PE-001"]
        rows = {"Sales Order": list(d["commandes"].values()), "Sales Order Item": d["articles"]["SO-001"],
                "Payment Entry": [dict(p, name="PE-001")], "Payment Entry Reference": [
                    dict(d["references"]["PE-001"][0], parent="PE-001")],
                "Delivery Note": [dict(d["bl"]["DN-001"], name="DN-001")],
                "Delivery Note Item": d["bons"], "Customer": [dict(d["clients"]["TIERS"], name="TIERS")]}

        def simuler(doctype, fields, filters, **kw):
            if doctype == "Payment Entry" and filters["posting_date"][0] == "<":
                return []
            if doctype.endswith(("Item", "Reference")):
                self.assertTrue(kw["parent_doctype"])
                self.assertIn("parent", filters)
            return [{k: ligne[k] for k in fields} for ligne in rows.get(doctype, [])]

        with patch.object(L, "identite", return_value=ID), \
                patch.object(frappe, "get_list", side_effect=simuler), \
                patch.object(frappe, "has_permission", return_value=True), \
                patch.object(Z, "comparer") as archives:
            res = A.detail_cloture(MOIS, "mensuels", taille=1)
            archives.assert_not_called()
        self.assertEqual(res["total"], 2, res)
        self.assertEqual(res["suivante"], 2)
        self.assertEqual(res["lignes"][0]["avance"], "119.000")
        self.assertNotIn("TIERS", json.dumps(res))

    def test_bornes(self):
        self.assertEqual(C.bornes(MOIS, AU), ("2026-12-01", "2026-12-31"))
        self.assertEqual(C.bornes("2028-02", date(2028, 3, 1))[1], "2028-02-29")
        for m in (None, "2026-1", "2026-13", "2027-01", "2026-06", "2026-12 "):
            self.assertRaises(ValueError, C.bornes, m, AU)

    def test_serie(self):
        r = C.Rapport(MOIS, AU)
        C.numerotation(r, [dict(posting_date=j, custom_numero_facture=n, name="INV-"+n, docstatus=s)
                            for j, n, s in (("2026-11-30", "1", 1), ("2026-12-01", "002", 0),
                                            ("2026-12-02", "4", 1), ("2026-12-02", "04", 1),
                                            ("2027-01-02", "1", 1))])
        self.assertEqual(r.totaux["serie"]["trous"], 1)
        self.assertEqual(r.resultat()["anomalies"]["doublon_annuel"], 1)
        self.assertIn("reservation_non_validee", r.resultat()["anomalies"])

    def test_pagination(self):
        r = C.Rapport(MOIS, AU)
        for i in range(3):
            r.alerte("test", "INV-00"+str(i))
        self.assertEqual(r.resultat("anomalies", 1, 2)["suivante"], 2)
        fin = r.resultat("anomalies", 2, 2)
        self.assertIsNone(fin["suivante"])
        self.assertEqual(fin["lignes"][0]["reference"], "INV-002")

    def test_routage_sans_articles_ni_rest(self):
        from customization_app import mcp_dev, mcp_articles
        for n in ("rapport_cloture", "detail_cloture"):
            self.assertNotIn(n, mcp_articles.OUTILS)
            self.assertIn(n, mcp_dev.OUTILS)
            self.assertNotIn(n, str(A.schema_openapi("https://example.invalid")))
        outils = M.traiter(dict(id=1, method="tools/list"), M._appeler)["result"]["tools"]
        for o in outils:
            if o["name"] in A.OUTILS_CLOTURE:
                self.assertTrue(o["annotations"]["readOnlyHint"])
                self.assertFalse(o["inputSchema"]["additionalProperties"])
        with patch.object(L, "identite", return_value={"acces": "ROLE_COMPTABLE_REQUIS"}), \
                patch.object(L, "lire") as lecture:
            for nom in A.OUTILS_CLOTURE:
                params = {"mois": MOIS}
                if nom == "detail_cloture":
                    params.update(rubrique="mensuels")
                res = M.traiter(dict(id=2, method="tools/call", params=dict(name=nom, arguments=params)),
                                M._appeler)["result"]["structuredContent"]
                self.assertEqual(res["decision"], "BLOQUE")
                self.assertFalse(res["lecture_metier"])
            lecture.assert_not_called()

    def test_argument_generique_interdit(self):
        with self.assertRaises(M.ArgumentsInvalides):
            M.executer(A.rapport_cloture, {"mois": MOIS, "doctype": "User"})

    def test_hors_frontieres(self):
        with patch.object(L, "identite", return_value=ID), patch.object(L, "lire") as lecture:
            for rubrique, page, taille in (("autre", 1, 2), ("ventes", False, 2), ("ventes", 2, 51)):
                self.assertEqual(A.detail_cloture(MOIS, rubrique, page, taille)["decision"], "BLOQUE")
            self.assertEqual(A.rapport_cloture("2027-01")["decision"], "BLOQUE")
            lecture.assert_not_called()

    def test_pas_de_leak_si_exception(self):
        with patch.object(L, "identite", return_value=ID), \
                patch.object(L, "lire", side_effect=ValueError("/private/fichier-prive")):
            res = A.rapport_cloture(MOIS)
            self.assertEqual(res["decision"], "BLOQUE")
            self.assertNotIn("/private", json.dumps(res))

    def test_droit_manquant(self):
        with patch.object(frappe, "has_permission", return_value=False), patch.object(frappe, "get_list") as l:
            self.assertRaises(frappe.PermissionError, L.lire, "Company", "name", {})
            l.assert_not_called()

    def test_champ_masque(self):
        with patch.object(frappe, "has_permission", return_value=True), \
                patch.object(frappe, "get_list", return_value=[{}]):
            self.assertRaises(ValueError, L.lire, "Company", "name", {})

    def test_garde_statique(self):
        for mod in (L, Z, C):
            arbre = ast.parse(Path(mod.__file__).read_text())
            for n in ast.walk(arbre):
                if isinstance(n, ast.Attribute):
                    self.assertNotIn(n.attr, {"sql", "get_all", "commit", "save", "insert", "delete",
                                              "sendmail", "run", "enqueue", "set_user", "get_charges",
                                              "get_envois", "etat_des_envois", "get_dossier_mensuel"})
                if isinstance(n, ast.keyword):
                    self.assertNotEqual(n.arg, "ignore_permissions")


class Preuves(unittest.TestCase):
    def test_zip_fictif(self):
        entree = dict(document_type="Purchase Invoice", document_name="PI-001", date="2026-11-20",
                      ttc=20, pieces=["fictif.pdf"], bloc="achats")
        man = dict(version=1, mois="2026-11", charges=[entree], retards=[], factures=[])
        contenu = {"2026-11/manifeste.json": json.dumps(man), "2026-11/Dépenses/fictif.pdf": b"%PDF-ancienne"}
        for titre in ("Facturation", "Liste des Charges", "Identification Bancaire", "Caisse espèces"):
            contenu[f"2026-11/{titre} 2026-11.xlsx"] = b"PK\x03\x04fictif"
        data = b"conteneur fictif"
        e = dict(mois="2026-11", empreinte_zip=hashlib.sha256(data).hexdigest(), fichier="Z")
        r = C.Rapport(MOIS, AU)
        with patch.object(Z, "_fichier", return_value=data), patch.object(Z, "ZipFile") as lecteur:
            z = lecteur.return_value.__enter__.return_value
            z.namelist.return_value = list(contenu)
            z.getinfo.return_value.file_size = 100
            z.read.side_effect = contenu.__getitem__
            docs = Z._remises(r, e, [9999])
            z.namelist.return_value = [n for n in contenu if "Caisse" not in n]
            self.assertRaises(ValueError, Z._remises, r, e, [9999])
            z.namelist.return_value = list(contenu)
            e["empreinte_zip"] = "0"*64
            self.assertRaises(ValueError, Z._remises, r, e, [9999])
        cle = "Purchase Invoice", "PI-001"
        Z._comparer_piece(r, cle, ("2026-11-20", C.arr(20), None), docs[cle],
                          C.Counter({hashlib.sha256(b"nouvelle").hexdigest(): 1}))
        self.assertIn("justificatifs_modifies", r.resultat()["anomalies"])
        self.assertNotIn("fictif.pdf", json.dumps(r.resultat("changements")))

    def test_complement_sans_dossier(self):
        blob = b"fictif"
        piece = dict(document_type="Purchase Invoice", document_name="PI-001", date_piece="2026-11-01",
                     reference="X", impression=1, ttc_connu=1, ttc=20, fichier="Z",
                     empreinte=hashlib.sha256(blob).hexdigest())
        with patch.object(Z, "_fichier", return_value=blob):
            docs = Z._complements({"name": "E"}, [piece], [999])
            self.assertEqual(docs["Purchase Invoice", "PI-001"][1], 20)

    def test_ne_retient_pas_simulation_echec_ou_manuel(self):
        for s in ("Simulé", "Échec", "Envoyé", "En cours"):
            r = C.Rapport(MOIS, AU)
            e = dict(statut=s, name="ENV-2026-12-01", mois=MOIS, fichier="Z", creation="2027-01-02",
                     constitue_le=None, envoye_le="2027-01-02", email_queue=None, nb_telechargements=0)
            with patch.object(Z, "lire", side_effect=[[e], []]), \
                    patch.object(Z, "enfants", return_value=[]), patch.object(Z, "_remises") as lire:
                self.assertEqual(Z._journal(r, [999]), ({}, {}))
                lire.assert_not_called()
            self.assertIn("tentative_existante_ne_pas_renvoyer", r.resultat()["anomalies"])

    def test_retard(self):
        r = C.Rapport(MOIS, AU)
        Z._comparer_piece(r, ("Purchase Invoice", "PI-001"), ("2026-11-07", 100, None), None, C.Counter())
        self.assertIn("absente_des_remises", r.resultat()["anomalies"])

    def test_archive_non_remise_distincte(self):
        r = C.Rapport(MOIS, AU)
        z = dict(name="F", file_name="Dossier facturation 2026-12 (20270105-1015).zip",
                 creation="2027-01-05 10:15:00")
        with patch.object(Z, "lire", return_value=[z]), patch.object(Z, "_remises", return_value={}), \
                patch("bank_retenue_sync.facturation.dossier.lire_etat", return_value={}):
            self.assertEqual(Z._dernier_zip(r, {}, [123]), {})
            self.assertFalse(r.totaux["dernier_zip"]["trace_envoi"])
            self.assertIn("etat_generation_non_confirme", r.resultat()["anomalies"])

    def test_erreurs_du_bon_zip_uniquement(self):
        r = C.Rapport(MOIS, AU)
        etat = dict(statut="termine", fichier_id="F", erreurs=["privé"])
        with patch("bank_retenue_sync.facturation.dossier.lire_etat", return_value=etat):
            self.assertIsNone(Z._etat_generation(r, "Z"))
            self.assertEqual(Z._etat_generation(r, "F"), 1)
        self.assertIn("erreurs_generation_zip", r.resultat()["anomalies"])
        self.assertNotIn("privé", json.dumps(r.resultat("anomalies"), ensure_ascii=False))

    def test_envoi_reel_et_doublon(self):
        r = C.Rapport(MOIS, AU)
        e = dict(statut="Envoyé", name="ENV-2026-12-01", mois=MOIS, fichier="Z",
                 creation="2027-01-03", constitue_le="2027-01-02", envoye_le="2027-01-03",
                 empreinte_zip="simulee", message_id="id", email_queue="file", nb_telechargements=0)
        with patch.object(Z, "lire", side_effect=[[e, dict(e, name="ENV-2026-12-02")], []]), \
                patch.object(Z, "enfants", return_value=[]), patch.object(Z, "_remises", return_value={}):
            Z._journal(r, [200])
        self.assertIn("plusieurs_envois", r.resultat()["anomalies"])
        self.assertEqual(r.totaux["mois_avec_zip_trace"], [MOIS])

    def test_fichier_distant_refuse(self):
        doc = SimpleNamespace(is_folder=False, is_remote_file=True, check_permission=lambda action: None)
        with patch.object(frappe, "get_doc", return_value=doc):
            self.assertRaises(ValueError, Z._fichier, "F", [100])
