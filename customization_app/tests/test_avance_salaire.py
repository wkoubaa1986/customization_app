"""Avance sur salaire (26/12/2026) : les règles pures. Le parcours complet (écritures, fiche, virement) a été essayé dans
le site sans trace le 26/12/2026.

Lancer dans le site : `unittest customization_app.tests.test_avance_salaire` depuis frappe-bench/sites."""
import unittest
from unittest import mock

import frappe
from frappe.utils import getdate

from customization_app import avance_mois as M
from customization_app import avance_salaire as A
from customization_app import caisse_cloture as CL
from customization_app import caisse_revue as R
from customization_app.paie import RESPONSABLES

DIRECTION, GERANT = RESPONSABLES


class Fiche(dict):
    """Juste ce que `poser_sur_fiche` lit d'une fiche de paie."""

    def __init__(self, avance=0.0, decidees=0.0):
        super().__init__(employee="E1", start_date="2026-12-01", custom_avances_decidees=decidees, deductions=[
            frappe._dict(salary_component="Retenue CNSS", amount=79.395)])
        if avance:
            self["deductions"].append(frappe._dict(salary_component=A.COMPOSANT, amount=avance))

    __getattr__ = dict.__getitem__
    __setattr__ = dict.__setitem__

    def set(self, champ, valeur):
        self[champ] = valeur

    def append(self, champ, valeur):
        self[champ].append(frappe._dict(valeur))
        return self[champ][-1]

    @property
    def lignes(self):
        return [d.amount for d in self["deductions"] if d.salary_component == A.COMPOSANT]


def poser(fiche, *montants):
    with mock.patch.object(A, "_sur_fiche", return_value=[frappe._dict(name="A%d" % i, montant=m) for i, m in enumerate(montants)]):
        A.poser_sur_fiche(fiche)
    return fiche.lignes


class TestAvance(unittest.TestCase):
    def test_qui_repond(self):
        self.assertEqual(A.valideur_de("salma@example.com"), GERANT)
        self.assertEqual(A.valideur_de(GERANT), DIRECTION, "le gérant ne s'accorde pas sa propre avance")

    def test_la_direction_seule_decide(self):
        self.assertTrue(A.est_decideur(DIRECTION))
        self.assertFalse(A.est_decideur(GERANT))

    def test_montant_lisible(self):
        self.assertEqual([A.dinars(x) for x in (100, 118.077, 0.5)], ["100 DT", "118,077 DT", "0,5 DT"])

    def test_rien_sur_la_fiche_sans_decision(self):
        self.assertEqual(poser(Fiche()), [])

    def test_decidee_puis_rejouee_puis_retiree(self):
        f = Fiche()
        self.assertEqual(poser(f, 100), [100])
        self.assertEqual(poser(f, 100), [100], "recalculer la fiche chaque nuit ne double pas l'avance")
        self.assertEqual(poser(f, 100, 50), [150])
        self.assertEqual(poser(f), [])
        self.assertEqual(len(f["deductions"]), 1, "les autres retenues restent")

    def test_la_part_saisie_a_la_main_reste(self):
        f = Fiche(avance=105)
        self.assertEqual(poser(f), [105])
        self.assertEqual(poser(f, 50), [155])
        self.assertEqual(poser(f), [105])

    # ── Petit à petit ────────────────────────────────────────────────────────────────────────────────────────────

    def plan(self, montant, par_mois, *lignes, debut="2026-12-01", courant="2026-12-01", avec_fiche=()):
        lignes = [dict(mois=m, montant=x, ecriture=e) for m, x, e in lignes]
        return [(str(e["mois"])[:7], e["montant"], e["faite"]) for e in M.echeancier(
            montant, par_mois, debut, lignes, getdate(courant), {getdate(d) for d in avec_fiche})]

    def test_par_mois_jusqu_a_zero(self):
        self.assertEqual(self.plan(120, 50), [("2026-12", 50, False), ("2027-01", 50, False), ("2027-02", 20, False)])
        self.assertEqual(self.plan(100, 33.333)[-1], ("2027-03", 0.001, False), "au millime près, jamais plus que l'avance")

    def test_mois_fait_saute_ou_change(self):
        self.assertEqual(self.plan(150, 50, ("2026-12-01", 50, "JE1"), ("2027-01-01", 0, None), ("2027-02-01", 80, None)),
                         [("2026-12", 50, True), ("2027-01", 0, False), ("2027-02", 80, False), ("2027-03", 20, False)])

    def test_un_mois_sans_fiche_glisse(self):
        self.assertEqual(self.plan(100, 50, courant="2027-02-01"), [("2027-02", 50, False), ("2027-03", 50, False)])
        self.assertEqual(self.plan(100, 50, courant="2027-02-01", avec_fiche=["2027-01-01"]),
                         [("2027-01", 50, False), ("2027-02", 50, False)], "un brouillon en retard retire encore sa part")

    def test_rythme_change_apres_un_mois(self):
        self.assertEqual(self.plan(200, 75, ("2026-12-01", 50, "JE1")),
                         [("2026-12", 50, True), ("2027-01", 75, False), ("2027-02", 75, False)])

    def test_tout_retire(self):
        lignes = ("2026-12-01", 60, "JE1"), ("2027-01-01", 40, "JE2")
        self.assertEqual(self.plan(100, 60, *lignes), [("2026-12", 60, True), ("2027-01", 40, True)])
        self.assertEqual(M.reste(100, [dict(montant=60, ecriture="JE1"), dict(montant=40, ecriture=None)]), 40)

    def test_lignes_de_l_ecriture(self):
        d, c = A._lignes(A.COMPTE_AVANCES, "Espèces - A&S", 80, "E1")
        self.assertEqual((d["debit_in_account_currency"], d["party"], c["credit_in_account_currency"], c.get("party")), (80, "E1", 80, None))

    def test_lue_dans_la_remarque(self):
        r = "Avance sur salaire — Salma\nType : Avance sur salaire\nPayée de la caisse de : Nejib\nAccordée par : Nejib\nRéception confirmée par Salma"
        self.assertEqual(A.accordee_par(r), "Nejib")
        self.assertIsNone(A.accordee_par("Gasoil\nType : Dépense non facturée"))
        self.assertIsNone(A.accordee_par(None))

    def test_le_virement_perd_ce_que_la_fiche_retient(self):
        # Décidées : E1 100 (fiche faite : 100 + 50 de sinistre), E2 80 (pas encore de fiche), E3 30 (autre personne).
        decidees = [frappe._dict(employe=e, nom_employe=n, montant=m) for e, n, m in (("E1", "Ali", 60), ("E1", "Ali", 40), ("E2", "Ali", 80), ("E3", "Sami", 30))]
        fiches = [frappe._dict(employee="E1", employee_name="Ali", montant=150), frappe._dict(employee="E4", employee_name="Ali", montant=0)]
        base = mock.Mock()
        base.sql.return_value = fiches
        with mock.patch.object(frappe, "get_all", return_value=decidees), mock.patch.object(frappe, "db", base), \
                mock.patch("customization_app.depart_employe.lignes_salaire_de", side_effect=lambda nom, r: r if nom == "Ali" else []):
            self.assertEqual(A.retenue_du_virement({"cle": "salaire_ali"}, "2026-12-29"), 230)

    def test_autres_retenues_saisies(self):
        from customization_app.paie import lire_retenues
        lire = lambda *l: lire_retenues([{"motif": m, "montant": x} for m, x in l])
        self.assertEqual(lire((" Sinistre ", "120"), ("", 0), ("Clé", 35.5)), [{"motif": "Sinistre", "montant": 120}, {"motif": "Clé", "montant": 35.5}])
        self.assertEqual((lire_retenues(None), lire_retenues("[]")), ([], []))
        for bancale in (("Sinistre", 0), ("", 50), ("Sinistre", -5)):
            with mock.patch.object(frappe, "throw", side_effect=ValueError), self.assertRaises(ValueError):
                lire(bancale)

    def test_au_dela_du_seuil_ce_n_est_pas_une_depense_sans_accord(self):
        ligne = {"name": "JV", "montant": 300, "especes": 300, "date": "2026-12-26", "photos": [], "type": A.TYPE}
        codes = lambda l: {s["code"] for s in R.signaux_depense(l, [], 200)}
        self.assertIn("sans_accord", codes(ligne))
        self.assertNotIn("sans_accord", codes(dict(ligne, par_approbateur=True)))
        self.assertEqual(R.AVANCE, A.TYPE)

    def test_une_seule_confirmation_a_la_caisse(self):
        # Accordée par celui dont la caisse paie : pas de point de contrôle ; payée d'une autre caisse : à confirmer.
        ligne = {"name": "JV", "doctype": "Journal Entry", "saisi_par": "Nejib", "montant": 80, "payee_par_collegue": False}
        self.assertEqual(CL._depenses_collegues({"depenses": {"lignes": [ligne]}}), [])
        self.assertEqual(len(CL._depenses_collegues({"depenses": {"lignes": [dict(ligne, payee_par_collegue=True)]}})), 1)


if __name__ == "__main__":
    unittest.main()
