"""Tickets du terminal et comptage physique. Tests hors site, sans écriture."""
from inspect import unwrap
import json
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe.utils import getdate

from customization_app import argent_liquide as AL
from customization_app import caisse_cloture as CL
from customization_app import caisse_collecte as CC
from customization_app import caisse_garde as G
from customization_app import caisse_paiements as CP
from customization_app import rapport_caisse_journaliere as R
from customization_app.avoir_client import COMPTES_PARTENAIRE
from customization_app.tests.test_caisse_pdf import _cloture

JOUR = "2026-11-23"
DEMAIN = "2026-11-24"


def carte(nom="PE1", **champs):
    p = frappe._dict(name=nom, owner="a", party="Client", party_name="Client <A>", paid_amount=17.125,
                     mode_of_payment="Carte de crédit", reference_no="001234-", payment_type="Receive",
                     creation=JOUR + " 23:59:59.999999", creation_date=JOUR, posting_date=JOUR,
                     paid_to="Cartes à encaisser - A&S", company=R.COMPANY, docstatus=1,
                     party_type="Customer", custom_exclu_caisse=0)
    p.update(champs)
    return p


class TestCartes(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.sql.return_value = []
        self.db.get_value.return_value = None
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="a")))
        self.enterContext(patch.object(frappe, "flags", frappe._dict()))
        self.enterContext(patch.object(frappe.utils, "get_fullname", side_effect=str.upper))
        self.enterContext(patch.object(frappe, "get_all", side_effect=self.lire))
        self.pieces = []
        self.anciens = []
        self.employes = [frappe._dict(employee_id=u, employee_name=u.upper(), user_email=u,
                                      custom_ecran_simplifie=u == "t", custom_sous_traitant=u == "s")
                         for u in ("a", "b", "s", "t")]
        self.enterContext(patch.object(R, "_personnel", return_value=(self.employes, [])))
        self.toutes = self.enterContext(patch.object(CC, "peut_voir_toutes_les_caisses", return_value=True))
        self.enterContext(patch.object(CC, "perimetre_sous_traitants", return_value=set()))
        self.enterContext(patch.object(R, "_taches", return_value=[]))
        self.ventes = self.enterContext(patch.object(R, "_unbilled_sos", return_value=[]))
        self.enterContext(patch.object(R, "_depenses_caisse", return_value=[]))
        self.enterContext(patch.object(R, "_paiements_anciennes_commandes",
                                       side_effect=lambda *a: {"paiements": list(self.anciens)}))
        self.enterContext(patch.object(CL, "debut_periode", return_value=JOUR))
        self.enterContext(patch.object(AL, "apports", return_value=[]))

    def lire(self, doctype, filters=None, **kw):
        if doctype != "Payment Entry":
            return []
        filtres = filters.copy()
        op, (debut, fin) = filtres.pop("creation")
        inclusion, auteurs = filtres.pop("owner")
        self.assertEqual((op, inclusion), ("between", "in"))
        return [p for p in self.pieces if p.owner in auteurs and debut <= getdate(p.creation) <= fin
                and all(p.get(k) == v for k, v in filtres.items())]

    def mesures(self, caisse="A"):
        return CL._mesures(caisse, JOUR)

    def test_sans_carte(self):
        m = self.mesures()
        self.assertEqual((m["data"]["cartes"], m["total_cartes"], m["total_autres_modes"]), ([], 0, 0))

    def test_commande_du_23_visite_du_24_et_date_comptable_anterieure(self):
        self.pieces = [carte(posting_date="2026-11-10")]
        m = self.mesures()
        self.assertEqual(m["data"]["cartes"], [dict(name="PE1", ticket="001234", montant=17.125,
                                                     client="Client <A>", caisse="A", date=JOUR)])
        self.assertEqual(m["total_autres_modes"], 17.125)
        self.assertEqual(R._rapport(DEMAIN, DEMAIN, "A")["cartes"], [])
        self.assertEqual(CP.pris_par(m["data"], "A"), [])
        self.assertEqual(CC.activite_par_caisse(m["data"]), {})

    def test_annulee_exclue_sortante_brouillon_autre_societe_et_partenaire(self):
        for changement in (dict(docstatus=2), dict(custom_exclu_caisse=1), dict(payment_type="Pay"),
                           dict(docstatus=0), dict(company="Autre"), dict(paid_to=COMPTES_PARTENAIRE[0]),
                           dict(party_type="Supplier"), dict(mode_of_payment="Virement")):
            with self.subTest(changement=changement):
                self.pieces = [carte(**changement)]
                self.assertEqual(self.mesures()["data"]["cartes"], [])

    def test_ticket_par_piece_meme_numero_deux_banques_et_filtres(self):
        self.pieces = [carte(), carte("PE2", owner="b", paid_to="Banque", paid_amount=7.12, custom_exclu_caisse=None)]
        m = self.mesures(CL.CAISSE_GLOBALE)
        self.assertEqual(m["total_cartes"], 24.245)
        self.assertEqual([p["name"] for p in m["data"]["cartes"]], ["PE1", "PE2"])
        self.assertEqual(R._rapport(JOUR, JOUR, employes=["B", "T"])["cartes"][0]["name"], "PE2")
        self.toutes.return_value = False
        self.assertEqual([p["name"] for p in R._rapport(JOUR, JOUR, "B")["cartes"]], ["PE1"])

    def test_caisse_mobile_et_compte_technique(self):
        self.pieces = [carte(u, owner=u) for u in ("Administrator", "robot@aquaworld.local", "t", "s")]
        self.assertEqual(self.mesures(CL.CAISSE_GLOBALE)["data"]["cartes"], [])
        for caisse in ("T", "S"):
            self.assertIsNone(self.mesures(caisse)["total_cartes"])

    def test_vente_du_jour_et_ancienne_dette_une_seule_carte_chez_lauteur(self):
        self.pieces = [carte()]
        self.ventes.side_effect = lambda user, *args: [{"name": "SO"}] if user == "b" else []
        self.db.get_value.return_value = dict(grand_total=10, transaction_date=JOUR, docstatus=1)
        refs = {"PE1": {"lignes": [{"commandes": ["SO"], "montant": 10},
                                    {"commandes": ["DETTE"], "montant": 7.125}]}}
        with patch.object(R, "_links", return_value=([], [], self.pieces)), \
                patch.object(R, "_repartitions", return_value=refs), patch.object(G, "_receptions", return_value=self.pieces):
            data = self.mesures(CL.CAISSE_GLOBALE)["data"]
            self.assertEqual(data["employees"][0]["orders"][0]["total_paid"], 10)
            self.assertEqual(self.mesures("B")["total_cartes"], 0)
            self.assertEqual(self.mesures("A")["total_cartes"], 17.125)
            self.assertEqual(len(data["cartes"]), 1)
            self.assertEqual(CP.pris_par(data, "A") + CP.pris_par(data, "B"), [])

    def test_dette_moitie_especes_moitie_carte_et_virement(self):
        self.pieces = [carte(paid_amount=50, reference_no="Ticket TPE TPE-0421 - Banque")]
        self.anciens = [dict(name="CASH", mode="Espèces", amount=50, saisi_par="A", date=JOUR),
                        dict(name="V", mode="Virement", amount=10.432, saisi_par="A", date=JOUR)]
        # Le virement déjà rattaché à la clôture reste dans les autres modes.
        with patch.object(CP, "liens", return_value={"V": dict(cloture="C", caisse="A", date=JOUR)}):
            m = self.mesures()
        self.assertEqual((m["encaissements_especes"], m["total_cartes"], m["total_autres_modes"]), (50, 50, 60.432))
        self.assertEqual(m["data"]["cartes"][0]["ticket"], "TPE-0421")
        self.assertEqual([p["name"] for p in CP.pris_par(m["data"], "A")], ["CASH", "V"])
        self.assertFalse(m["total_cheques"] or m["total_traites"] or m["repris"])

    def test_carte_deja_prise_la_lecture_figee_reste_intacte(self):
        self.pieces = [carte(paid_amount=35)]
        prise = dict(name="PE1", mode=R.MODE_CARTE, montant=30)
        c = dict(caisse="A", date=JOUR, cloture="C", pris={"PE1": prise}, relus={})
        with patch.object(CP, "_instantanes", return_value={"C": c}):
            m = self.mesures()
        self.assertEqual(m["data"]["recap"]["grand_total"], 30)
        self.assertEqual(CP.pris_par(m["data"], "A"), [prise])
        self.assertEqual((m["total_cartes"], m["total_autres_modes"]), (35, 35))

    def test_comptage_du_bureau_fige_le_ticket_sans_le_verrouiller(self):
        self.pieces = [carte()]
        self.enterContext(patch.object(frappe, "only_for"))
        for nom, resultat in (("_controler_droits", None), ("controle_ordre", None), ("points_controle", []),
                              ("compte_pour_autrui", None), ("_tiroir", None), ("_ouverture", 100)):
            self.enterContext(patch.object(CL, nom, return_value=resultat))
        self.enterContext(patch.object(CC, "mode_validation", return_value="double"))
        self.enterContext(patch.object(CC, "config", return_value={"photo_obligatoire": 0, "date_depart": None}))
        self.enterContext(patch.object(CP, "orphelins", return_value=[]))
        self.enterContext(patch.object(CL, "now_datetime", return_value=JOUR + " 18:00:00"))
        verrouiller = self.enterContext(patch.object(CL, "_verrouiller_paiements"))
        etat = unwrap(CL.etat)("A", JOUR)
        self.assertEqual((etat["solde_theorique"], etat["total_cartes"]), (100, 17.125))
        self.assertEqual(etat["cartes"][0]["ticket"], "001234")

        class AvantInsertion(Exception):
            pass

        with patch.object(frappe, "get_doc", side_effect=AvantInsertion) as inserer:
            for migre in (True, False):
                self.db.has_column.side_effect = lambda dt, champ: migre or champ not in ("total_cartes", "detail_cartes")
                with self.assertRaises(AvantInsertion):
                    unwrap(CL.valider)("A", JOUR, especes_comptees=100, especes_remises=70)
                verrouiller.assert_called_with([], None)
                doc = inserer.call_args.args[0]
                self.assertEqual((doc["total_autres_modes"], doc["ecart"], doc["fond_conserve"]), (17.125, 0, 30))
                if migre:
                    self.assertEqual(doc["total_cartes"], etat["total_cartes"])
                    self.assertNotIn("<", doc["detail_cartes"])
                    self.assertEqual(json.loads(doc["detail_cartes"]), etat["cartes"])
                else:
                    self.assertNotIn("total_cartes", doc)
                    self.assertNotIn("detail_cartes", doc)
        self.db.commit.assert_not_called()

    def pdf(self, doc):
        with patch("booking_ristourne.impression.aqua_identite", return_value=frappe._dict(logo_url="")), \
                patch.object(CL, "_traces", return_value={}):
            return CL._html_instantane(doc, self.mesures()["data"])

    def test_pdf_ancienne_fiche_y_compris_apres_migration(self):
        self.pieces = [carte()]
        for doc in (_cloture(), _cloture(total_cartes=0, detail_cartes=None)):
            self.assertNotIn("Cartes du jour", self.pdf(doc))

    def test_pdf_apres_collecte_et_echappement(self):
        self.pieces = [carte(), carte("PE2", reference_no="<script>", paid_amount=3)]
        doc = _cloture(total_autres_modes=31, total_cartes=20.125,
                       detail_cartes=json.dumps(self.mesures()["data"]["cartes"]))
        self.pieces = [carte("PE3", paid_amount=100)]
        html = self.pdf(doc)
        for texte in ("Cartes du jour · 2 tickets", "20,125", "Autres modes", "10,875", "001234", "PE1", "PE2",
                      "Client &lt;A&gt;", "&lt;script&gt;", "rien dans le tiroir"):
            self.assertIn(texte, html)
        self.assertNotIn("PE3", html)

    def test_pdf_sans_ticket(self):
        html = self.pdf(_cloture(total_cartes=0, total_autres_modes=0, detail_cartes="[]"))
        self.assertIn("Aucun paiement par carte", html)
