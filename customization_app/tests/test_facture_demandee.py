"""Facture demandée après un entretien ou une réparation (facture_demandee) : les règles, sans base."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from customization_app import facture_demandee as F


class TestMatriculeFiscal(unittest.TestCase):
    def test_matricules_reconnus(self):
        for v in ("1547742 / B/M/A/000", "1922751W", "169369 B/A/M/000", "1451627XMA000", "24385/L/P/M/000",
                  "0750352/W/A/M/000", " 1843149 / R / A / M / 000 ", "000960132 /D / A / C / 000"):
            self.assertTrue(F.est_matricule(v), v)

    def test_un_cin_n_est_pas_un_matricule(self):
        for v in ("CIN : 00499691", "CIN:01341421", "cin :05351510", "C I N° 08389624", "C- I : 00301302", "C I - N° 07401504"):
            self.assertFalse(F.est_matricule(v), v)

    def test_le_reste_non_plus(self):
        for v in ("", None, "0000", "07460922", "B02171942015", "client@exemple.tn", "inconnu"):
            self.assertFalse(F.est_matricule(v), v)


class TestIdentiteSaisie(unittest.TestCase):
    """La case unique du technicien : matricule fiscal OU CIN."""

    def test_un_matricule_est_garde_tel_quel(self):
        self.assertEqual(F.identite(" 1234567  A/B/M/000 "), ("matricule", "1234567 A/B/M/000"))
        self.assertEqual(F.identite("1922751W"), ("matricule", "1922751W"))

    def test_un_cin_prend_la_forme_de_la_fiche(self):
        for v in ("01234567", "cin 01234567", "CIN : 01234567", "CIN:01234567", "C I N° 01234567", "cin n° 01234567"):
            self.assertEqual(F.identite(v), ("cin", "CIN : 01234567"), v)

    def test_le_reste_est_refuse(self):
        for v in ("", None, "1234", "abc", "123456789012", "0123456", "client@exemple.tn", "CIN", "cin 1234"):
            self.assertEqual(F.identite(v), ("", ""), v)

    def test_ce_qui_est_ecrit_sur_la_fiche_reste_lisible_par_le_passage(self):
        self.assertTrue(F.est_matricule(F.identite("1234567 A/B/M/000")[1]))
        self.assertFalse(F.est_matricule(F.identite("01234567")[1]))


class TestCanal(unittest.TestCase):
    def test_sans_matricule_rien_ne_part(self):
        self.assertEqual(F.canal(False, "a@b.tn", "98000000"), "matricule")

    def test_e_mail_d_abord(self):
        self.assertEqual(F.canal(True, "a@b.tn", "98000000"), "email")

    def test_sans_e_mail_un_sms_une_seule_fois(self):
        self.assertEqual(F.canal(True, None, "98000000"), "sms")
        self.assertEqual(F.canal(True, None, "98000000", sms_deja=True), "attente_email")

    def test_ni_e_mail_ni_mobile(self):
        self.assertEqual(F.canal(True, None, None), "rien")
        self.assertEqual(F.canal(True, "", ""), "rien")


class TestMessages(unittest.TestCase):
    def test_le_sms_tient_en_un_message(self):
        lien = "https://aquaworldservicing.opssync.pro/facture-email?c=" + "A" * F.LONGUEUR_JETON
        texte = F.texte_sms(lien)
        self.assertLessEqual(len(texte), 160)
        self.assertIn(lien, texte)
        self.assertTrue(texte.isascii())                     # aucun accent : un SMS accentué coûte le double

    def test_e_mail_avec_reste_a_regler(self):
        sujet, page = F.contenu_email("PYXIS IT", "2688", "2026-11-16", 86, 86, "entretien", "71 000 000", "Aqua World")
        self.assertEqual(sujet, "Votre facture Aqua World n° 2688")
        self.assertIn("16/11/2026", page)
        self.assertIn("86,000 DT", page)
        self.assertIn("Reste à régler", page)
        self.assertIn("RIB", page)

    def test_e_mail_d_une_facture_reglee(self):
        _sujet, page = F.contenu_email("Khalil", "2780", "2026-12-07", 50, 0)
        self.assertIn("Cette facture est réglée", page)
        self.assertNotIn("Reste à régler", page)

    def test_le_nom_du_client_est_echappe(self):
        _sujet, page = F.contenu_email("<b>X</b>", "1", "2026-12-07", 50, 0)
        self.assertNotIn("<b>X</b>", page)

    def test_a_faire_dit_quoi_faire(self):
        self.assertIn("matricule fiscal", F.a_faire(F.SANS_MATRICULE))
        self.assertIn("Le technicien a noté", F.a_faire(F.SANS_MATRICULE, "Le technicien a noté : 123456 A."))
        self.assertIn("Facture remise", F.a_faire(F.SANS_COORDONNEES))
        self.assertEqual(F.a_faire(F.ENVOYEE), "")
        self.assertEqual(F.a_faire(F.SANS_FACTURE), "")
        for etat in F.OUVERTS:
            self.assertTrue(F.a_faire(etat), etat)


class TestPerimetre(unittest.TestCase):
    def test_un_client_pro_est_hors_perimetre(self):
        with patch.object(F.frappe.db, "get_value", return_value="Compte Pro"):
            self.assertFalse(F.hors_b2b("X"))
        with patch.object(F.frappe.db, "get_value", return_value="Individuel"):
            self.assertTrue(F.hors_b2b("X"))
        self.assertFalse(F.hors_b2b(None))

    def test_le_jeton_n_accepte_que_son_alphabet(self):
        with patch.object(F.frappe.db, "get_value", return_value=None) as lecture:
            self.assertIsNone(F._par_jeton(""))
            self.assertIsNone(F._par_jeton("abc"))
            self.assertIsNone(F._par_jeton("A" * (F.LONGUEUR_JETON - 1) + "'"))
            self.assertIsNone(F._par_jeton("0" * F.LONGUEUR_JETON))          # 0 n'est pas dans l'alphabet
            lecture.assert_not_called()
            self.assertIsNone(F._par_jeton("A" * F.LONGUEUR_JETON))           # bien formé, inconnu
            lecture.assert_called_once()


class TestCommandeSupprimee(unittest.TestCase):
    def ligne(self, commande):
        doc = SimpleNamespace(name="SAL-ORD-1", commande=commande, client="C", origine=F.O_REPRISE, etat=F.ECHEC,
                              a_faire="", detail="", flags=SimpleNamespace(), save=Mock(), db_set=Mock())
        return doc

    def traiter(self, doc, commande_lue=None):
        with patch.object(F.frappe.db, "get_value", return_value=commande_lue) as lecture, \
                patch.object(F, "simulation", return_value=False), patch.object(F, "_poser") as poser:
            return F.traiter(doc, "2027-01-02"), lecture, poser

    def test_la_ligne_se_ferme_sans_sa_commande(self):
        doc = self.ligne(None)
        resultat, lecture, poser = self.traiter(doc)
        self.assertEqual((resultat["etat"], resultat["commande"]), (F.SANS_FACTURE, "SAL-ORD-1"))
        self.assertIn("supprimée", poser.call_args.args[3])
        lecture.assert_not_called()                                           # jamais « la première commande venue »
        doc.save.assert_not_called()                                          # le champ obligatoire est vide
        self.assertEqual(set(doc.db_set.call_args.args[0]), {"etat", "a_faire", "detail"})

    def test_une_commande_annulee_s_enregistre_comme_avant(self):
        doc = self.ligne("SAL-ORD-1")
        resultat, _lecture, poser = self.traiter(doc, SimpleNamespace(docstatus=2, status="Cancelled", customer="C"))
        self.assertEqual(resultat["etat"], F.SANS_FACTURE)
        self.assertIn("annulée", poser.call_args.args[3])
        doc.save.assert_called_once_with()
        doc.db_set.assert_not_called()


if __name__ == "__main__":
    unittest.main()
