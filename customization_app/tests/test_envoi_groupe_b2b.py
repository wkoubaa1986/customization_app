"""SMS et e-mails groupés d'Activité clients (envoi_groupe_b2b) — les règles pures, sans base."""
import unittest

from customization_app import envoi_groupe_b2b as EG


def fiche(client="C1", **kw):
    base = {"client": client, "nom": "Client " + client, "numeros": ["20123456"], "email": "a@exemple.tn",
            "autorise": True, "refus": False, "inactif": False}
    base.update(kw)
    return base


class TestRepartir(unittest.TestCase):
    def test_un_client_complet_recoit_les_deux(self):
        r = EG.repartir([fiche()])
        self.assertEqual([f["client"] for f in r["sms"]["retenus"]], ["C1"])
        self.assertEqual([f["client"] for f in r["email"]["retenus"]], ["C1"])
        self.assertFalse(any(r["sms"]["ecartes"].values()) or any(r["email"]["ecartes"].values()))

    def test_sans_mobile_il_garde_l_email(self):
        r = EG.repartir([fiche(numeros=[])])
        self.assertEqual(r["sms"]["ecartes"]["sans_mobile"], ["Client C1"])
        self.assertEqual(len(r["email"]["retenus"]), 1)

    def test_sans_email_il_garde_le_sms(self):
        r = EG.repartir([fiche(email=None)])
        self.assertEqual(r["email"]["ecartes"]["sans_email"], ["Client C1"])
        self.assertEqual(len(r["sms"]["retenus"]), 1)

    def test_qui_a_dit_non_ne_recoit_ni_sms_ni_email(self):
        r = EG.repartir([fiche(refus=True)])
        self.assertEqual(r["sms"]["ecartes"]["refus"], ["Client C1"])
        self.assertEqual(r["email"]["ecartes"]["refus"], ["Client C1"])
        self.assertEqual((r["sms"]["retenus"], r["email"]["retenus"]), ([], []))

    def test_une_fiche_desactivee_ne_recoit_rien_et_passe_avant_le_refus(self):
        r = EG.repartir([fiche(inactif=True, refus=True)])
        self.assertEqual(r["sms"]["ecartes"]["inactif"], ["Client C1"])
        self.assertEqual(r["email"]["ecartes"]["inactif"], ["Client C1"])
        self.assertEqual(r["sms"]["ecartes"]["refus"], [])

    def test_sans_acces_fiche_pas_de_sms_mais_l_email_part(self):
        # La campagne SMS ignore ces clients : autant le dire avant.
        r = EG.repartir([fiche(autorise=False)])
        self.assertEqual(r["sms"]["ecartes"]["sans_acces_fiche"], ["Client C1"])
        self.assertEqual(len(r["email"]["retenus"]), 1)

    def test_chaque_client_est_compte_une_fois_par_canal(self):
        fiches = [fiche("A"), fiche("B", numeros=[]), fiche("C", email=None), fiche("D", refus=True), fiche("E", inactif=True)]
        r = EG.repartir(fiches)
        for canal in ("sms", "email"):
            total = len(r[canal]["retenus"]) + sum(len(v) for v in r[canal]["ecartes"].values())
            self.assertEqual(total, len(fiches))


class TestTextes(unittest.TestCase):
    def test_le_nom_du_client_est_remplace(self):
        self.assertEqual(EG.texte_pour("Bonjour {{ nom_client }}, promo.", "Sté X"), "Bonjour Sté X, promo.")
        self.assertEqual(EG.texte_pour("Bonjour {{nom_client}} !", "Y"), "Bonjour Y !")

    def test_sans_variable_le_message_est_rendu_tel_quel(self):
        self.assertEqual(EG.texte_pour("  Bonjour à tous.  ", "X"), "Bonjour à tous.")

    def test_un_nom_avec_antislash_ne_casse_rien(self):
        self.assertEqual(EG.texte_pour("{{ nom_client }}", r"A\1B"), r"A\1B")

    def test_la_page_email_echappe_le_html_et_garde_les_paragraphes(self):
        page = EG.page_email("Bonjour {{ nom_client }},\n\nNouveau <b>tarif</b>.\nÀ bientôt.", "A & B", "Aqua World", "71 000 000")
        self.assertIn("<p>Bonjour A &amp; B,</p>", page)
        self.assertIn("Nouveau &lt;b&gt;tarif&lt;/b&gt;.<br>À bientôt.", page)
        self.assertIn("Aqua World · 71 000 000", page)

    def test_la_page_email_sans_signature(self):
        self.assertNotIn("border-top", EG.page_email("Bonjour", "X"))


if __name__ == "__main__":
    unittest.main()
