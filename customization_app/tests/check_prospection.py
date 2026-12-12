"""Depuis le bench, env/bin/python -m customization_app.tests.check_prospection. Aucun site ni serveur."""
import json
from pathlib import Path
import subprocess
import unittest

from frappe.build import html_to_js_template

from customization_app import prospection as P
from customization_app.tests import test_prospection_db as memoire
from customization_app.tests.test_prospection_import import excel


class TestEcran(unittest.TestCase):
	def test_clients_pro_saisie_excel_et_appels(self):
		base = memoire.TestParcours()
		base.setUp()
		self.addCleanup(base.doCleanups)
		tests = Path(__file__).resolve().parent
		pages = tests.parent / "customize_erpnext/page"
		template = "".join(html_to_js_template(f"{nom}.html", (pages / nom / f"{nom}.html").read_text())
		                   for nom in ("clients_b2b", "prospection"))
		f = excel(["Client", "Contact", "Fixe", "Mobile", "Adresse", "Courriel", "Groupe"],
		          ["Entreprise", "Contact Test", "31000000", "45000000 / 99000001", "Rue <test>", "info@example.org", "Atelier"],
		          ["Refus", None])
		longue = excel(["Nom", "Téléphone"], *[[f"Test {i}", 92000000 + i] for i in range(57)])
		with subprocess.Popen(["node", str(tests / "check_prospection.js")], text=True,
		                      stdin=subprocess.PIPE, stdout=subprocess.PIPE) as node:
			def repondre(obj):
				print(json.dumps(obj, default=str), file=node.stdin, flush=True)
			repondre(dict(template=template, fichier=f, longue=longue))
			for ligne in node.stdout:
				methode, args = json.loads(ligne)
				self.assertIn(methode, ("choix", "apercu", "creer", "ouvrir", "noter", "cloturer", "accueil"))
				repondre(getattr(P, methode)(**args))
			self.assertEqual(node.wait(timeout=5), 0)
		self.assertEqual(base.tables[P.TACHE]["1"].rapport_visite, "Bilan modifié")
		self.assertEqual(base.tables[P.TACHE]["1"].ends_on.strftime("%H:%M"), "10:15")
		self.assertEqual(base.tables[P.TACHE]["2"].ends_on.strftime("%H:%M"), "13:15")
		self.assertEqual(base.tables[P.APPEL]["1"].produits, "Filtres\nEntretien")
		self.assertEqual([base.tables[P.APPEL][i].groupe for i in ("1", "2", "3")], ["Pro", "Pro", "Industriel"])
		self.assertEqual(base.tables[P.APPEL]["3"].produits, "Machines industrielles")
		self.assertEqual(len(base.tables["Comment"]), 1)


if __name__ == "__main__":
	unittest.main()
