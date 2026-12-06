"""« Entretien proposé » sur l'écran de commande du technicien (06/12/2026) : la main d'œuvre selon la machine du
client, les filtres dus avec un article réel, de préférence celui qu'il a dans son stock."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from customization_app import entretien_propose as EP


class TestMainOeuvre(unittest.TestCase):
    def test_selon_la_machine(self):
        self.assertEqual(EP.main_oeuvre_selon_machine("Entretien", {"osmoseur"}), "M-E-OD")
        self.assertEqual(EP.main_oeuvre_selon_machine("Entretien", {"adoucisseur"}), "M-E-Ad")
        self.assertEqual(EP.main_oeuvre_selon_machine("Entretien", {"uv"}), "M-E-UV")
        self.assertEqual(EP.main_oeuvre_selon_machine("Entretien", {"porte_filtre"}), "M-E-PF")
        self.assertEqual(EP.main_oeuvre_selon_machine("Réparation", {"adoucisseur"}), "M-R-Ad")

    def test_l_osmoseur_l_emporte(self):
        self.assertEqual(EP.main_oeuvre_selon_machine("Entretien", {"porte_filtre", "osmoseur", "adoucisseur"}), "M-E-OD")
        self.assertEqual(EP.main_oeuvre_selon_machine("Entretien", ["uv", "adoucisseur"]), "M-E-Ad")

    def test_sinon_le_defaut_reste(self):
        self.assertIsNone(EP.main_oeuvre_selon_machine("Entretien", set()))          # machine inconnue
        self.assertIsNone(EP.main_oeuvre_selon_machine("Installation", {"osmoseur"}))   # la machine n'est pas encore là
        self.assertIsNone(EP.main_oeuvre_selon_machine(None, {"osmoseur"}))
        self.assertIsNone(EP.main_oeuvre_selon_machine("Entretien", {"fontaine"}))

    def test_il_rachete_des_post_filtres_il_a_un_osmoseur(self):
        self.assertEqual(EP.machines_du_client([{"achat": {"t33"}}]), {"osmoseur"})
        self.assertEqual(EP.machines_du_client([{"machine": {"type": "adoucisseur"}}, {"achat": {"pp"}}]), {"adoucisseur"})
        self.assertEqual(EP.machines_du_client([]), set())

    def test_une_panne_ou_un_code_desactive_laisse_le_defaut(self):
        import frappe
        frappe.set_user("Administrator")
        with patch.object(EP, "_lecture", side_effect=RuntimeError("panne")), patch("frappe.log_error"):
            self.assertIsNone(EP.main_oeuvre("CLIENT-X", "Entretien"))
        with patch.object(EP, "_lecture", return_value={"machines": {"osmoseur"}}), patch("frappe.db.exists", return_value=None):
            self.assertIsNone(EP.main_oeuvre("CLIENT-X", "Entretien"))


class TestQuand(unittest.TestCase):
    def test_les_mots_du_technicien(self):
        self.assertEqual(EP.quand("retard", 95), "en retard de 3 mois")
        self.assertEqual(EP.quand("retard", 12), "à changer")
        self.assertEqual(EP.quand("bientot", 0), "à changer dans le mois")
        self.assertEqual(EP.quand("ancien", 900), "très ancien : à vérifier sur place")


class TestChoisirArticle(unittest.TestCase):
    CANDIDATS = [{"code": "T33-A"}, {"code": "T33-B"}, {"code": ""}]

    def test_celui_qu_il_a_dans_son_stock(self):
        self.assertEqual(EP.choisir_article(self.CANDIDATS, {"T33-B": 2})["code"], "T33-B")

    def test_sinon_le_premier_du_catalogue(self):
        self.assertEqual(EP.choisir_article(self.CANDIDATS, {})["code"], "T33-A")
        self.assertEqual(EP.choisir_article(self.CANDIDATS, {"T33-B": 0})["code"], "T33-A")
        self.assertEqual(EP.choisir_article(self.CANDIDATS, None)["code"], "T33-A")

    def test_aucun_article_connu(self):
        self.assertIsNone(EP.choisir_article([], {"X": 1}))
        self.assertIsNone(EP.choisir_article(None, None))
        self.assertIsNone(EP.choisir_article([{"code": ""}], None))


class TestCouvrir(unittest.TestCase):
    """Essai du 06/12/2026 sur un vrai client : « UDF + CTO » sans pack ne proposait que la cartouche CTO — le bon
    « entretien complet » attendait encore l'UDF après « Tout ajouter »."""

    def test_le_pack_seul_s_il_couvre_tout(self):
        candidats = [{"code": "C-PP", "pieces": ["pp"]}, {"code": "PACK", "pieces": ["cto", "pp", "udf"]}]
        articles, reste = EP.couvrir(candidats, ["pp", "udf", "cto"], {"C-PP": 4})
        self.assertEqual(([a["code"] for a in articles], reste), (["PACK"], []))

    def test_sans_pack_un_article_par_filtre(self):
        candidats = [{"code": "C-CTO", "pieces": ["cto"]}, {"code": "C-UDF", "pieces": ["udf"]}]
        articles, reste = EP.couvrir(candidats, ["udf", "cto"], {})
        self.assertEqual(([a["code"] for a in articles], reste), (["C-UDF", "C-CTO"], []))        # dans l'ordre de l'osmoseur

    def test_a_egalite_celui_de_son_stock(self):
        candidats = [{"code": "T33-A", "pieces": ["t33"]}, {"code": "T33-B", "pieces": ["t33"]}]
        self.assertEqual([a["code"] for a in EP.couvrir(candidats, ["t33"], {"T33-B": 1})[0]], ["T33-B"])
        self.assertEqual([a["code"] for a in EP.couvrir(candidats, ["t33"], {})[0]], ["T33-A"])      # jamais les deux

    def test_ce_qui_reste_sans_article_est_dit(self):
        articles, reste = EP.couvrir([{"code": "C-CTO", "pieces": ["cto"]}], ["udf", "cto"], {})
        self.assertEqual(([a["code"] for a in articles], reste), (["C-CTO"], ["udf"]))
        self.assertEqual(EP.couvrir([], ["pp"], None), ([], ["pp"]))
        self.assertEqual(EP.couvrir(None, [], None), ([], []))


class TestProposer(unittest.TestCase):
    def setUp(self):
        import frappe
        frappe.set_user("Administrator")

    def test_une_panne_ne_casse_jamais_l_ecran(self):
        with patch.object(EP, "_proposer", side_effect=RuntimeError("panne")), patch("frappe.log_error"):
            self.assertEqual(EP.proposer("CLIENT-X", {}, lambda codes: {}), {"connu": False, "machines": [], "lignes": [], "controles": []})

    def test_rien_de_du_rien_de_propose(self):
        lu = {"machines": {"osmoseur"}, "detail": [{"cle": "pp", "statut": "ok"}],
              "pieces": [{"cle": "pp", "statut": "ok", "libelle": "PP"}, {"cle": "membrane", "statut": "controle", "libelle": "Membrane",
                                                                          "message": "Mesurer le PPM."}]}
        with patch.object(EP, "_lecture", return_value=lu):
            r = EP.proposer("CLIENT-X", {}, lambda codes: {})
        self.assertEqual((r["connu"], r["machines"], r["lignes"]), (True, ["osmoseur"], []))
        self.assertEqual(r["controles"], [{"libelle": "Membrane", "message": "Mesurer le PPM."}])    # la membrane : un contrôle, jamais une vente

    def test_un_filtre_du_sans_article_reste_propose(self):
        from customization_app import historique_client as HC

        lu = {"machines": {"osmoseur"}, "detail": [], "pieces": [{"cle": "t33", "statut": "retard", "libelle": "T33", "retard_jours": 200}]}
        with patch.object(EP, "_lecture", return_value=lu), patch.object(HC, "echeancier", return_value={}), \
                patch.object(HC, "propositions_entretien", side_effect=RuntimeError("catalogue muet")), patch("frappe.log_error"):
            r = EP.proposer("CLIENT-X", {}, lambda codes: {})
        self.assertEqual(len(r["lignes"]), 1)
        ligne = r["lignes"][0]
        self.assertEqual((ligne["cle"], ligne["quand"], ligne["article"]), ("t33", "en retard de 6 mois", None))
        self.assertTrue(ligne["note"])

    def test_udf_et_cto_sans_pack_deux_lignes_a_ajouter(self):
        import frappe
        from customization_app import historique_client as HC

        codes = frappe.get_all("Item", filters={"disabled": 0, "has_variants": 0, "is_sales_item": 1}, pluck="name", limit=2)
        lu = {"machines": {"osmoseur"}, "detail": [],
              "pieces": [{"cle": "cto+udf", "membres": ["cto", "udf"], "statut": "retard", "libelle": "UDF + CTO", "retard_jours": 40}]}
        articles = [{"code": codes[0], "pieces": ["cto"]}, {"code": codes[1], "pieces": ["udf"]}]
        with patch.object(EP, "_lecture", return_value=lu), patch.object(HC, "echeancier", return_value={}), \
                patch.object(HC, "propositions_entretien", return_value=({"cto+udf": {"articles": articles, "message": ""}}, {})):
            r = EP.proposer("CLIENT-X", {codes[1]: 3}, lambda c: {k: 7.0 for k in c})
        self.assertEqual([(l["libelle"], l["article"]["item_code"]) for l in r["lignes"]], [("UDF", codes[1]), ("CTO", codes[0])])
        self.assertEqual([l["article"]["hors_stock"] for l in r["lignes"]], [False, True])       # l'UDF est dans son stock
        self.assertEqual({l["article"]["prix"] for l in r["lignes"]}, {7.0})


if __name__ == "__main__":
    unittest.main()
