"""Comparaison seulement. Exemples anonymisés des dix écarts de lecture du travail 79."""
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import caisse_garde as G


def jour(j):
    return "2026-12-%02d" % j


def tache(j, caisse, creation=None, **kw):
    return dict(starts_on=jour(j), caisse=caisse, creation=creation or jour(1), **kw)


def source(j, auteur="bureau", **kw):
    return dict(name="P", owner=auteur, creation=jour(j) + " 17:30:00", custom_source_sales_order="SO",
                custom_source_row_uid="U", **kw)


class TestPrevisions(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.auteurs = {"bureau": "P", "tech": "A", "magasin": "C"}
        self.ventes = {"SO": dict(owner="magasin", transaction_date=jour(4), creation=jour(1), lignes={"U"})}

    def prevoir(self, p, taches=(), commandes=("SO",), fermetures=None, **kw):
        return G.prevoir(p, commandes, self.ventes, {"SO": taches}, self.auteurs, fermetures or {}, **kw)

    def test_dix_ecarts_du_rapport_avant_correction(self):
        # numéro actif, original, réception, auteur, jour de vente, interventions, caisse et jour attendus
        cas = [
            ("08746", "08746", 2, "bureau", 1, [tache(1, "A"), tache(2, "B")], "B", 2),
            ("08747", "08714", 1, "bureau", 1, [tache(3, "B", jour(1) + " 18:00")], "P", 1),
            ("08782", "08782", 5, "bureau", 2, [], "P", 5),
            ("08807", "08773", 4, "magasin", 4, [], "C", 4),
            ("08896", "08896", 11, "bureau", 7, [tache(7, "B"), tache(11, "B")], "B", 11),
            ("08968", "08968", 14, "bureau", 14, [], "P", 15),
            ("08990", "08990", 15, "magasin", 14, [tache(14, "D")], "C", 15),
            ("09001", "09001", 15, "bureau", 7, [tache(7, "B"), tache(15, "B")], "B", 15),
            ("09010", "08952", 14, "tech", 14, [], "A", 14),
            ("09011", "08971", 15, "bureau", 10, [], "P", 15),
        ]
        for nom, original, entree, auteur, vente, taches, attendu, date in cas:
            with self.subTest(nom=nom):
                vendeur = {"08747": "bureau", "08968": "bureau", "09010": "tech"}.get(nom, "magasin")
                self.ventes["SO"].update(transaction_date=jour(vente), owner=vendeur)
                initial = dict(source(entree, auteur), name=original)
                commandes = [] if nom == "09011" else ["SO"]
                fermetures = {("P", jour(14)): jour(14) + " 17:28:00"}
                for ordre in (taches, list(reversed(taches))):
                    prev = self.prevoir(initial, ordre, commandes, fermetures)
                    self.assertEqual((prev["caisse"], prev["jour"]), (attendu, jour(date)))
                mode = "Chèque" if nom != original else "Espèces"
                p = dict(prev, name=nom, origine=original, mode=mode, montant=10)
                r = dict(name=original, caisse=attendu, jour=jour(date), cloture="CL", mode=mode, montant=10)
                self.assertEqual(G.confronter([p], [r], {nom: {"cloture": "CL"}})[0]["etat"], "accord")

    def test_visite_sans_compte_renfort_ignore_et_deux_intervenants(self):
        p = source(4)
        t = tache(4, "Sans compte", renfort="Autre")
        self.assertEqual(self.prevoir(p, [t, t])["caisse"], "Sans compte")
        for ts in ([t, tache(4, "B")], [tache(4, "B"), t]):
            self.assertIsNone(self.prevoir(p, ts)["caisse"])
        self.assertEqual(self.prevoir(p, [tache(4, "B", status="Cancelled")])["caisse"], "P")
        self.assertEqual(self.prevoir(p, [tache(4, "B", docstatus=2)])["caisse"], "P")

    def test_avance_et_vente_magasin_chez_celui_qui_saisit(self):
        self.assertEqual(self.prevoir(source(4), [tache(9, "A")])["caisse"], "P")
        self.assertEqual(self.prevoir(source(4))["caisse"], "P")
        self.assertEqual(self.prevoir(source(4), commandes=[])["caisse"], "P")
        self.ventes["SO"]["lignes"] = {"autre"}
        self.assertEqual(self.prevoir(source(4), [tache(4, "A")])["caisse"], "P")

    def test_facture_groupee_une_seule_decision(self):
        commandes = G._commandes({"lignes": [{"commandes": ["SO", "SO2"]}, {"commandes": ["SO"]}]})
        self.assertEqual(self.prevoir(source(4), [tache(4, "A")], commandes)["caisse"], "P")

    def test_robot_sans_preuve_et_tache_certaine(self):
        p = source(2, "Administrator")
        self.assertIsNone(self.prevoir(p)["caisse"])
        self.assertEqual(self.prevoir(p, [tache(2, "B")])["caisse"], "B")

    def test_remise_aramex_et_sous_traitant(self):
        self.assertEqual(self.prevoir(source(4, reference_no="Aramex N: 123456"))["caisse"], "P")
        self.assertEqual(self.prevoir(source(4), compte_propre="Externe")["caisse"], "Externe")
        self.assertEqual(self.prevoir(source(4), transfert=True)["caisse"], "P")
        lignes = [dict(name=n, mode="Chèque", montant=m, jour=jour(4), caisse="P")
                  for n, m in (("x", 60), ("y", 40), ("z", 40))]
        G._pieces_aramex(lignes, {"x": "lot", "y": "lot"})
        self.assertEqual(lignes[0]["montant_piece"], 100)
        self.assertEqual(lignes[1]["portions"], ["x", "y"])
        self.assertNotIn("portions", lignes[2])

    def test_impaye(self):
        p = source(4, payment_type="Internal Transfer", mode_of_payment="Chèque", custom_impaye_origine="IMP",
                   numero_impaye="1234-Banque / BR:7", reference_no="1234-Banque / Redépôt de IMP")
        self.assertTrue(G._redepot(p))
        p["reference_no"] = "5678-Banque / Remplace IMP"
        self.assertFalse(G._redepot(p))
        self.assertEqual(self.prevoir(p)["caisse"], "P")

    def test_pas_de_choix_par_la_cloture_du_paiement(self):
        p = source(4, custom_cloture_caisse="CLO-B", posting_date=jour(2))
        self.assertEqual(self.prevoir(p), self.prevoir(source(4)))
        self.assertEqual(self.prevoir(p, fermetures={("C", jour(4)): jour(4) + " 18:00"})["jour"], jour(4))


class TestOrigines(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))

    def test_copie_bancaire_de_numero_reutilise(self):
        pe = dict(source(8), payment_type="Receive", party="Client", mode_of_payment="Chèque", paid_amount=194,
                  received_amount=194, reference_no="1234 / BR:45", reference_date=jour(4))
        bon = dict(pe, name="O", owner="magasin", creation=jour(4), reference_no="1234", docstatus=2)
        autre = dict(bon, paid_amount=90, owner="autre")
        cycle = dict(origine_reception="O", date_reception=jour(4))
        self.assertEqual(G.origine(pe, cycle, {"O": [autre, bon]}), bon)
        self.assertIsNone(G.origine(pe, cycle, {"O": [autre]}))
        self.assertIsNone(G.origine(pe, cycle, {"O": [bon, dict(bon, owner="autre")]}))
        self.assertIsNone(G.origine(pe, {"erreur_cycle": "instrument_duplique"}, {}))

    def test_comparaison_sans_ecran_ni_ecriture_sur_un_jour(self):
        with patch.object(frappe, "db", Mock()) as db, patch.object(G, "_previsions", return_value=[]):
            db.sql.return_value = []
            self.assertEqual(G.comparer(jour(2), jour(2)), [])
            for appel in db.sql.call_args_list:
                self.assertTrue(appel.args[0].strip().startswith("SELECT"))
            db.commit.assert_not_called()
            db.set_value.assert_not_called()

    def test_libre_lien_piece_prise_et_jour_differents(self):
        p = dict(name="P", origine="O", jour=jour(2), caisse="A", montant=100, mode="Espèces")
        r = dict(p, name="O", cloture="CL")
        liens = {"P": {"cloture": "CL"}}
        self.assertEqual(G.confronter([p], [], {})[0]["etat"], "libre")
        self.assertEqual(G.confronter([], [r], {})[0]["etat"], "prise sans réception")
        self.assertEqual(G.confronter([p], [r], {})[0]["etat"], "lien différent")
        self.assertEqual(G.confronter([p], [r, r], liens)[0]["etat"], "prises multiples")
        self.assertEqual(G.confronter([p, dict(p, name="P2")], [r], liens)[0]["etat"], "origine dupliquée")
        self.assertEqual(G.confronter([p], [dict(r, montant=99)], liens)[0]["etat"], "pièce modifiée")
        self.assertEqual(G.confronter([p], [dict(r, jour=jour(3))], liens)[0]["etat"], "caisse ou jour différent")

    def test_banque_directe_et_partenaire_hors_caisses(self):
        paiements = [frappe._dict(name=n, mode_of_payment="Espèces", paid_amount=90, creation=jour(4),
                                  posting_date=jour(4), paid_to=n) for n in ("Partenaire", "Banque")]
        with patch.object(G, "_sources", return_value={p.name: p for p in paiements}), \
                patch.object(G.R, "_repartitions", return_value={}), \
                patch.object(G, "_contexte", return_value=({}, {}, {}, {}, {})):
            self.assertEqual(G._previsions(paiements, {}), [])

    def test_aramex_deux_caisses_ne_recoivent_pas_le_meme_papier(self):
        lignes = [dict(name=n, mode="Chèque", montant=50, jour=jour(4), caisse=n) for n in ("A", "B")]
        G._pieces_aramex(lignes, {"A": "lot", "B": "lot"})
        self.assertTrue(all(not p.get("caisse") and "à vérifier" in p["motif"] for p in lignes))
