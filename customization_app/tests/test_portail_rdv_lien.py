"""Lien du site vers le portail RDV (03/12/2026) : la séance ouverte sans code SMS ne voit que SA commande.
À lancer dans le contexte du site (frappe.throw), jamais par `bench run-tests` sur le site de dev."""
import unittest

import frappe

from customization_app import portail_rdv as P

LIEN = {"client": "C", "commande_seule": "SO-1", "adresses_seules": ["ADR-1"]}


class TestPorteeDuLien(unittest.TestCase):
    def test_seance_normale_sans_limite(self):
        P._verifier_portee({"client": "C"}, adresse="X", commande="Y", type_intervention="Entretien", compte=True)

    def test_sa_commande_son_adresse_son_installation(self):
        P._verifier_portee(LIEN, adresse="ADR-1", commande="SO-1", type_intervention="Installation")

    def test_tout_le_reste_refuse(self):
        for kw in ({"commande": "SO-2"}, {"adresse": "ADR-2"}, {"type_intervention": "Entretien"},
                   {"type_intervention": "Réparation"}, {"compte": True}):
            with self.subTest(**kw), self.assertRaises(frappe.PermissionError):
                P._verifier_portee(LIEN, **kw)


if __name__ == "__main__":
    unittest.main()
