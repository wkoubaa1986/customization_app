"""Le compte partenaire ne liste que ses clients ; personne d'autre n'est filtré (21/12/2026).

Sans base : `python -m unittest customization_app.tests.test_partenaire_liste_clients`.
"""
import unittest
from unittest import mock

from customization_app import partenaire_clients as PC


def _echappe(valeur):
    return "'" + str(valeur).replace("'", "''") + "'"


class ListeClientsPartenaire(unittest.TestCase):
    def _condition(self, user, employe="HR-EMP-00007", champs=True):
        with mock.patch.object(PC.frappe, "db", mock.Mock(escape=_echappe), create=True), \
             mock.patch.object(PC, "employe_partenaire", return_value=employe), \
             mock.patch.object(PC, "champs_presents", return_value=champs):
            return PC.permission_query_conditions_client(user)

    def test_un_employe_n_est_pas_filtre(self):
        for user in ("jimmyks007@gmail.com", "Administrator", "koubaawassim@gmail.com"):
            self.assertEqual(self._condition(user), "")

    def test_le_partenaire_ne_liste_que_les_siens(self):
        c = self._condition(PC.PARTNER_USER)
        self.assertTrue(c.startswith("(") and c.endswith(")"))
        self.assertIn("`tabCustomer`.`owner` = '%s'" % PC.PARTNER_USER, c)
        self.assertIn("`tabDocShare`", c)
        self.assertIn("`tabSales Order`", c)
        self.assertIn("`tabCustomer`.`custom_partenaire` = 'HR-EMP-00007'", c)
        self.assertNotIn(" and `tabCustomer`", c)  # les quatre cas s'additionnent, aucun ne restreint l'autre

    def test_sans_fiche_employe_ou_sans_champ(self):
        for kw in ({"employe": None}, {"champs": False}):
            c = self._condition(PC.PARTNER_USER, **kw)
            self.assertNotIn("custom_partenaire", c)
            self.assertIn("`owner`", c)


if __name__ == "__main__":
    unittest.main()
