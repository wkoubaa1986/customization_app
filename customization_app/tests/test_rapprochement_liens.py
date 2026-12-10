"""Rapprochements structurels purs, sans site ni donnée comptable modifiée."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from customization_app.rapprochement_liens import charger_liens_factures, resoudre_liens_factures


def entete(name, **kw):
    return dict(name=name, customer="CLIENT", company="SOCIETE", currency="TND", docstatus=1, **kw)


class TestLiensFactures(TestCase):
    def setUp(self):
        self.factures = {"SI": entete("SI")}
        self.lignes = {"SI-L": dict(name="SI-L", parent="SI", dn_detail="DN-L")}
        self.commandes = {"SO": entete("SO")}
        self.so_items = {"SO-L": dict(name="SO-L", parent="SO")}
        self.livraisons = {"DN": entete("DN")}
        self.dn_items = {"DN-L": dict(name="DN-L", parent="DN", so_detail="SO-L")}

    def resoudre(self):
        args = (self.factures, self.lignes, self.commandes, self.so_items, self.livraisons, self.dn_items)
        avant = deepcopy(args)
        resultat = resoudre_liens_factures(*args)
        self.assertEqual(args, avant, "Le rapprochement de lecture ne modifie aucune source")
        return resultat

    def test_chaine_complete_depuis_identite_ligne_bl(self):
        r = self.resoudre()
        self.assertEqual(r["commandes"], {"SI": ["SO"]})
        self.assertEqual(r["livraisons"], {"SI": {"SO": ["DN"]}})
        ligne = r["lignes"]["SI-L"]
        self.assertTrue(ligne["fiable"])
        self.assertEqual((ligne["sales_order"], ligne["so_detail"], ligne["delivery_note"]), ("SO", "SO-L", "DN"))
        self.assertEqual({p["champ"] for p in r["preuves"]}, {"sales_order", "so_detail", "delivery_note"})
        self.assertTrue(all(p["avant"] == "" and p["chemin"] for p in r["preuves"]))

    def test_ligne_commande_suffit_sans_livraison_inventee(self):
        self.lignes["SI-L"] = dict(name="SI-L", parent="SI", so_detail="SO-L")
        r = self.resoudre()
        self.assertEqual(r["commandes"]["SI"], ["SO"])
        self.assertEqual(r["livraisons"]["SI"], {})
        self.assertEqual(r["lignes"]["SI-L"]["dn_detail"], "")

    def test_bl_unique_commande_sans_inventer_identite_ligne(self):
        self.lignes["SI-L"] = dict(name="SI-L", parent="SI", delivery_note="DN")
        r = self.resoudre()
        self.assertEqual(r["commandes"]["SI"], ["SO"])
        self.assertEqual(r["lignes"]["SI-L"]["so_detail"], "")
        self.assertEqual(r["lignes"]["SI-L"]["dn_detail"], "")

    def test_chemins_repetes_ne_doublent_pas_les_liens(self):
        self.lignes["SI-L"].update(sales_order="SO", so_detail="SO-L", delivery_note="DN")
        self.dn_items["DN-L"]["against_sales_order"] = "SO"
        self.lignes["SI-L2"] = dict(self.lignes["SI-L"], name="SI-L2")
        r = self.resoudre()
        self.assertEqual(r["commandes"]["SI"], ["SO"])
        self.assertEqual(r["livraisons"]["SI"], {"SO": ["DN"]})
        self.assertEqual(r["preuves"], [])

    def test_facture_partiellement_inconnue_non_affectable(self):
        self.lignes["SI-L2"] = dict(name="SI-L2", parent="SI")
        r = self.resoudre()
        self.assertFalse(r["factures_fiables"]["SI"])
        self.assertEqual(r["commandes"]["SI"], [])
        self.assertTrue(r["lignes"]["SI-L"]["fiable"])
        self.assertFalse(r["lignes"]["SI-L2"]["fiable"])

    def test_ligne_fiable_reste_documentee_apres_une_ligne_inconnue(self):
        self.lignes["INCONNUE"] = dict(name="INCONNUE", parent="SI")
        r = self.resoudre()
        self.assertFalse(r["factures_fiables"]["SI"])
        self.assertTrue(r["lignes"]["SI-L"]["fiable"])
        self.assertEqual(len(r["lignes"]["SI-L"]["preuves"]), 3)

    def test_autre_client_societe_devise_interdit_tout_lien(self):
        for collection in ("factures", "commandes", "livraisons"):
            for champ in ("customer", "company", "currency"):
                with self.subTest(collection=collection, champ=champ):
                    self.setUp()
                    objets = getattr(self, collection)
                    next(iter(objets.values()))[champ] = "AUTRE"
                    r = self.resoudre()
                    self.assertFalse(r["factures_fiables"]["SI"])
                    self.assertEqual(r["preuves"], [])

    def test_en_tete_manquant_ou_non_valide(self):
        for collection in ("factures", "commandes", "livraisons"):
            for statut in (0, 2, None):
                with self.subTest(collection=collection, statut=statut):
                    self.setUp()
                    next(iter(getattr(self, collection).values()))["docstatus"] = statut
                    r = self.resoudre()
                    self.assertFalse(r["factures_fiables"]["SI"])
                    self.assertEqual(r["preuves"], [])
        self.setUp()
        self.commandes.clear()
        self.assertTrue(any("introuvable" in x for x in self.resoudre()["anomalies"]["SI"]))

    def test_reference_existante_contradictoire_pas_ecrasee(self):
        self.commandes["AUTRE"] = entete("AUTRE")
        self.lignes["SI-L"]["sales_order"] = "AUTRE"
        r = self.resoudre()
        self.assertEqual(r["lignes"]["SI-L"]["sales_order"], "AUTRE")
        self.assertFalse(r["factures_fiables"]["SI"])
        self.assertEqual(r["preuves"], [])

    def test_contradiction_ligne_commande_et_ligne_bl(self):
        self.so_items["SO-L2"] = dict(name="SO-L2", parent="SO")
        self.lignes["SI-L"]["so_detail"] = "SO-L2"
        r = self.resoudre()
        self.assertFalse(r["factures_fiables"]["SI"])
        self.assertEqual(r["preuves"], [])

    def test_contradiction_en_tete_bl_et_identite_ligne(self):
        self.livraisons["DN2"] = entete("DN2")
        self.lignes["SI-L"]["delivery_note"] = "DN2"
        self.assertFalse(self.resoudre()["factures_fiables"]["SI"])

    def test_bl_multi_commandes_exige_reference_plus_precise(self):
        self.commandes["SO2"] = entete("SO2")
        self.dn_items["DN-L2"] = dict(name="DN-L2", parent="DN", against_sales_order="SO2")
        self.lignes["SI-L"] = dict(name="SI-L", parent="SI", delivery_note="DN")
        self.assertFalse(self.resoudre()["factures_fiables"]["SI"])
        self.lignes["SI-L"]["sales_order"] = "SO"
        self.assertTrue(self.resoudre()["factures_fiables"]["SI"])

    def test_ligne_ou_entete_absent_reste_explique(self):
        self.dn_items.clear()
        r = self.resoudre()
        self.assertFalse(r["factures_fiables"]["SI"])
        self.assertIn("Ligne de livraison DN-L introuvable.", r["anomalies"]["SI"])
        self.lignes.clear()
        self.assertFalse(self.resoudre()["factures_fiables"]["SI"])

    def test_bl_partiellement_inconnu_ne_devient_pas_commande_unique(self):
        self.lignes["SI-L"] = dict(name="SI-L", parent="SI", delivery_note="DN")
        self.dn_items["DN-L2"] = dict(name="DN-L2", parent="DN")
        self.assertFalse(self.resoudre()["factures_fiables"]["SI"])

    def test_chargeur_lit_en_lots_sans_aucune_ecriture(self):
        import frappe
        tables = {"Sales Invoice": self.factures, "Sales Invoice Item": self.lignes,
                  "Sales Order": self.commandes, "Sales Order Item": self.so_items,
                  "Delivery Note": self.livraisons, "Delivery Note Item": self.dn_items}
        requetes = []

        def sql(query, params, as_dict):
            requetes.append((query, params))
            self.assertTrue(query.startswith("SELECT "))
            self.assertTrue(as_dict)
            table = query.split("FROM `tab", 1)[1].split("`", 1)[0]
            return [frappe._dict(row) for row in tables[table].values()]

        with patch.object(frappe, "db", SimpleNamespace(sql=sql), create=True):
            r = charger_liens_factures(["SI", "SI"])
        self.assertEqual(r["commandes"], {"SI": ["SO"]})
        self.assertEqual(len(requetes), 6)
        self.assertEqual(requetes[0][1], (("SI",),))

    def test_chargeur_vide_ne_lit_rien(self):
        import frappe
        with patch.object(frappe, "db", SimpleNamespace(sql=lambda *_a, **_kw: self.fail("Lecture inattendue")), create=True):
            self.assertEqual(charger_liens_factures([])["commandes"], {})
