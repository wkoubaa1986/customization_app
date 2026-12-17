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
        with patch.object(EP, "_mo_du_client", return_value={"code": "OD", "entretien": "M-E-OD", "reparation": "M-R-OD"}), \
                patch("frappe.db.exists", return_value=None):
            self.assertIsNone(EP.main_oeuvre("CLIENT-X", "Entretien"))      # article désactivé : le défaut reste
        with patch.object(EP, "_mo_du_client", return_value={"code": "OI", "entretien": "M-E-OI", "reparation": "M-R-OI"}), \
                patch("frappe.db.exists", return_value=True):
            self.assertEqual(EP.main_oeuvre("CLIENT-X", "Entretien"), "M-E-OI")
            self.assertEqual(EP.main_oeuvre("CLIENT-X", "Réparation"), "M-R-OI")
            self.assertIsNone(EP.main_oeuvre("CLIENT-X", "Installation"))


# La table des machines telle que « Regles Installation » la pose (installation_commande.DEFAUT_MACHINES).
MACHINES = {
    "OD": {"article_entretien": "M-E-OD", "article_reparation": "M-R-OD"},
    "OC": {"article_entretien": "M-E-OC", "article_reparation": "M-R-OC"},
    "OI": {"article_entretien": "M-E-OI", "article_reparation": "M-R-OI"},
    "AD": {"article_entretien": "M-E-Ad", "article_reparation": "M-R-Ad"},
    "AD_IND": {"article_entretien": "M-E-AdI", "article_reparation": "M-R-AdI"},
    "UV": {"article_entretien": "M-E-UV", "article_reparation": "M-R-UV"},
    "UV_G": {"article_installation": "M-I-UV-G"},
    "PF": {"article_entretien": "M-E-PF", "article_reparation": "M-R-PF"},
    "BIO": {},
}


class TestMachineDuClient(unittest.TestCase):
    """08/12/2026 : « osmoseur industriel → le prix osmoseur industriel ; le commercial comme la logique de
    l'installation »."""

    def test_le_plus_lourd_des_osmoseurs_d_abord(self):
        self.assertEqual(EP.machine_pour(["OD", "OI"], MACHINES), "OI")
        self.assertEqual(EP.machine_pour(["OD", "OC", "PF"], MACHINES), "OC")
        self.assertEqual(EP.machine_pour(["AD", "OD"], MACHINES), "OD")          # l'osmoseur l'emporte, comme avant
        self.assertEqual(EP.machine_pour(["AD", "AD_IND"], MACHINES), "AD_IND")

    def test_une_machine_sans_main_d_oeuvre_d_entretien_laisse_passer_la_suivante(self):
        self.assertEqual(EP.machine_pour(["UV_G", "PF"], MACHINES), "PF")
        self.assertIsNone(EP.machine_pour(["UV_G", "BIO"], MACHINES))
        self.assertIsNone(EP.machine_pour([], MACHINES))

    def test_l_ancienne_detection_complete_l_historique(self):
        # un osmoseur acheté ailleurs (il rachète des post-filtres) : OD, sauf si l'historique a déjà un osmoseur
        self.assertEqual(EP.codes_avec_anciens([], {"osmoseur"}), ["OD"])
        self.assertEqual(EP.codes_avec_anciens(["OI"], {"osmoseur", "adoucisseur"}), ["OI", "AD"])
        self.assertEqual(EP.codes_avec_anciens(["PF", "OC"], set()), ["OC", "PF"])

    def test_correspondance_entretien_reparation(self):
        c = EP.correspondance_reparation(MACHINES)
        self.assertEqual(c["M-E-OI"], "M-R-OI")
        self.assertEqual(c["M-E-OD"], "M-R-OD")
        self.assertNotIn("M-I-UV-G", c)


class TestEntretienDevientReparation(unittest.TestCase):
    """08/12/2026 : « ça devient une réparation s'il change autre chose que les pièces consommables »."""

    def test_les_consommables_gardent_l_entretien(self):
        for code, groupe in (("C-10'-PP-5m", "Cartouches anti-sédiment"), ("F-T33-C", "Filtres T33"), ("M-75-Pu", "Membranes RO domestiques (≤100 GPD)"),
                             ("P-E-1an-7", "RO Consommables & Kits d’entretien"), ("PF-10'-PP-UDF-CTO", "RO Consommables & Kits d’entretien"),
                             ("L-UV-6w", "Accessoires UV"), ("M-4040-LP-V", "Membranes RO industrielles (4040/8040)"),
                             ("S-S25", "Consommables & Accessoires"), ("C-20'-UDF", "Cartouches à charbon")):
            self.assertFalse(EP.declenche_reparation(code, groupe, False), code)

    def test_une_autre_piece_fait_une_reparation(self):
        for code, groupe in (("Rob-LC", "Robinets"), ("PO-75", "Pompes booster pour osmoseurs"), ("C-3.2", "Réservoirs pressurisés verticaux"),
                             ("Acc017-A", "Presscontrol & pressostats"), ("Ad-24-1.3A", "Adaptateurs pour booster osmoseurs"),
                             ("Acc007-A", "Coudes"), ("P-F-10'-O", "Porte-filtres")):
            self.assertTrue(EP.declenche_reparation(code, groupe, False), code)

    def test_machine_main_d_oeuvre_et_livraison_ne_changent_rien(self):
        self.assertFalse(EP.declenche_reparation("AP-C-EP-5-SM", "RO domestique avec pompe", True))
        self.assertFalse(EP.declenche_reparation("M-E-OD", "Main d’œuvre", False))
        self.assertFalse(EP.declenche_reparation("Liv", "Livraison", False))
        self.assertFalse(EP.declenche_reparation("", "Robinets", False))

    def test_le_reglage_des_groupes(self):
        self.assertEqual(EP.groupes_consommables(""), EP.GROUPES_CONSOMMABLES_DEFAUT)
        self.assertEqual(EP.groupes_consommables("Robinets\n Filtres T33 "), ("Robinets", "Filtres T33"))
        self.assertFalse(EP.declenche_reparation("Rob-LC", "Robinets", False, EP.groupes_consommables("Robinets")))

    def test_bascule_de_la_main_d_oeuvre(self):
        corr = EP.correspondance_reparation(MACHINES)
        lignes = [{"item_code": "M-E-OI", "qty": 1, "service": True}, {"item_code": "Rob-LC", "qty": 1}, {"item_code": "F-T33-C", "qty": 2}]
        out, faits = EP.basculer_en_reparation(lignes, {"Rob-LC"}, corr)
        self.assertEqual([l["item_code"] for l in out], ["M-R-OI", "Rob-LC", "F-T33-C"])
        self.assertEqual(faits, [("M-E-OI", "M-R-OI")])
        self.assertEqual(lignes[0]["item_code"], "M-E-OI")                       # l'entrée n'est pas modifiée
        out, faits = EP.basculer_en_reparation(lignes, set(), corr)              # que des consommables : rien ne change
        self.assertEqual((out, faits), (lignes, []))
        out, faits = EP.basculer_en_reparation([{"item_code": "M-R-OD", "qty": 1}, {"item_code": "PO-75", "qty": 1}], {"PO-75"}, corr)
        self.assertEqual(faits, [])                                              # déjà une réparation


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


class TestLampeOsmoseur(unittest.TestCase):
    def setUp(self):
        self.evts = [
            {"date": "2025-01-01", "code": "AP-5", "echeancier": "MS",
             "machine": EP.PC.machine_de_la_ligne("AP-5", "RO flux direct", [])},
            {"date": "2026-03-17", "code": "F-UV-6w", "echeancier": "MS",
             "machine": EP.PC.machine_de_la_ligne("F-UV-6w", "Filtres UV", [])},
        ]
        self.regles = {p["cle"]: p for p in EP.PC.DEFAUT_PIECES}

    def test_un_appareil_une_lampe_au_bon_rythme(self):
        import frappe
        from customization_app import historique_client as HC

        self.evts.append(dict(self.evts[1], echeancier=None))  # vente et ligne de suivi
        self.assertEqual(EP.machines_du_client(self.evts), {"osmoseur"})
        detail = EP.PC.calculer(self.evts, self.regles, "2026-12-17")
        lampe, = [p for p in detail if p["cle"] == "lampe_uv:6"]
        self.assertEqual((lampe["echeance"], lampe["statut"]), ("2026-12-17", "retard"))
        lu = {"machines": {"osmoseur"}, "detail": detail, "pieces": [lampe]}
        references = [frappe._dict(name=code, item_group="Accessoires UV", item_name=code, disabled=0,
                                    has_variants=0, stock_uom="Unité") for code in ("L-UV-6w", "L-UV-60w")]
        with patch.object(EP, "_lecture", return_value=lu), patch.object(HC, "echeancier", return_value={}), \
                patch.object(HC, "_liens_entretien", return_value={}), patch.object(frappe, "get_all", return_value=references):
            resultat = EP._proposer("CLIENT", {"L-UV-60w": 1}, lambda codes: {}, None)
        self.assertEqual([l["article"]["item_code"] for l in resultat["lignes"]], ["L-UV-6w"])

    def test_lampe_changee_activation_et_autre_puissance(self):
        self.evts.append({"date": "2026-10-01", "code": "L-UV-6w", "achat": {"lampe_uv:6"}})
        lampe, = [p for p in EP.PC.calculer(self.evts, self.regles, "2026-12-17") if p["cle"] == "lampe_uv:6"]
        self.assertEqual((lampe["echeance"], lampe["statut"]), ("2027-07-01", "ok"))
        self.evts.append({"date": "2026-07-01", "code": "F-UV-25w", "echeancier": "AUTRE",
                           "machine": EP.PC.machine_de_la_ligne("F-UV-25w", "Filtres UV", [])})
        self.evts.append({"date": "2026-10-01", "code": "Rel-24V", "auto_uv": True})
        self.assertEqual(EP.machines_du_client(self.evts), {"osmoseur", "uv"})
        self.assertEqual([p["cle"] for p in EP.PC.calculer(self.evts, self.regles, "2026-12-17")
                          if p["cle"].startswith("lampe")], ["lampe_uv:25"])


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
