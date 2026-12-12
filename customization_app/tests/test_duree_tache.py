"""Durée des tâches selon la machine, renfort sur une tâche, partage de la main-d'œuvre d'une commande (08/12/2026)."""
import unittest

from customization_app import duree_tache as DT
from customization_app import rapport_prime as RP
from customization_app import renfort as RF
from customization_app.calendrier_equipe import tuiles_renfort

LIGNES = [DT.ligne(*d) for d in DT.DEFAUT]


def cat(code, groupe):
    l = DT.categorie_de(code, groupe, LIGNES)
    return l and l["categorie"]


class TestCategorie(unittest.TestCase):
    """Ses lignes du 08/12/2026 : les motifs d'abord, la ligne « tout le groupe » ensuite."""

    def test_osmoseurs_commerciaux_10_et_20_pouces(self):
        self.assertEqual(cat("AP-SM-5-200GPD", "Appareils commerciaux"), "Osmoseur commercial 10\"")
        self.assertEqual(cat("AP-STDS-5-800GPD", "Appareils commerciaux"), "Osmoseur commercial 20\"")
        self.assertEqual(cat("AP-BF-TDS2-5-1500GPD", "Appareils commerciaux"), "Osmoseur commercial 20\"")

    def test_bi_osmose_et_industriels(self):
        self.assertEqual(cat("AP-SM-6-Bi2-75GPD", "Bi-osmose"), "Bi-osmose 10\"")
        self.assertEqual(cat("AP-SM-6-Bi2-300GPD", "Bi-osmose"), "Bi-osmose 20\"")
        self.assertEqual(cat("OsI-Bi-1500 GPD", "Bi-osmose"), "Bi-osmose industrielle")
        self.assertEqual(cat("Osl-30000GPD", "Osmoseurs Industriels"), "Osmoseur industriel gros débit")
        self.assertEqual(cat("OsI-3000GPD-V", "Osmoseurs Industriels"), "Osmoseur industriel")
        self.assertEqual(cat("Ad-FRP-3072-450L", "Adoucisseurs Industriels"), "Adoucisseur industriel gros")
        self.assertEqual(cat("Ad-FRP-1465-100L-R4", "Adoucisseurs Industriels"), "Adoucisseur industriel")

    def test_porte_filtres_et_uv(self):
        self.assertEqual(cat("F-S-FRP-1054-A", "Porte-filtres"), "Filtre FRP à vanne automatique")
        self.assertEqual(cat("F-DMB-FRP-835-M", "Porte-filtres"), "Filtre FRP à vanne manuelle")
        self.assertEqual(cat("F-D-1'", "Porte-filtres"), "Filtre à disque ou à tamis")
        self.assertEqual(cat("P-F-T-10'-O-v2", "Porte-filtres"), "Porte-filtre 10\" double ou triple")
        self.assertEqual(cat("P-F-10'-B-1", "Porte-filtres"), "Porte-filtre 20\" ou BIG")
        self.assertEqual(cat("P-F-S-10'-T-v2", "Porte-filtres"), "Porte-filtre 5\" ou 10\" simple")
        self.assertEqual(cat("F-UV-6w", "Filtres UV"), "UV sur osmoseur")
        self.assertEqual(cat("F-UV-55W", "Filtres UV"), "UV toute la maison")
        self.assertIsNone(cat("Rob-LC", "Robinets"))


class TestDureeInstallation(unittest.TestCase):

    def test_une_machine(self):
        r = DT.duree_installation([("Osmoseur domestique", 75)], 25)
        self.assertEqual((r["minutes"], r["journee"], r["depasse"]), (75, False, False))
        self.assertEqual(r["detail"], "Osmoseur domestique : 1 h 15")

    def test_la_plus_longue_entiere_les_autres_pour_un_quart(self):
        r = DT.duree_installation([("Osmoseur domestique", 75), ("UV sur osmoseur", 60)], 25)
        self.assertEqual(r["minutes"], 90)                                    # 75 + 15
        r = DT.duree_installation([("Osmoseur domestique", 75), ("Osmoseur domestique", 75)], 25)
        self.assertEqual(r["minutes"], 95)                                    # 75 + 18,75 → arrondi aux 5 min
        r = DT.duree_installation([("Osmoseur domestique", 75), ("Porte-filtre", 180)], 25)
        self.assertEqual(r["minutes"], 200)                                   # le porte-filtre (3 h) mène
        self.assertIn("Porte-filtre : 3 h + 25 % de Osmoseur domestique", r["detail"])

    def test_plus_d_une_journee(self):
        r = DT.duree_installation([("Adoucisseur industriel", 240), ("Osmoseur industriel", 360)] +
                                  [("Porte-filtre", 180)] * 4, 25)
        self.assertEqual((r["minutes"], r["journee"], r["depasse"], r["total"]), (420, True, True, 600))
        self.assertIn("Porte-filtre × 4", r["detail"])

    def test_rien_a_installer(self):
        self.assertIsNone(DT.duree_installation([], 25))
        self.assertIsNone(DT.duree_installation([("X", 0)], 25))

    def test_machine_du_client_pour_un_entretien(self):
        prio = ("OI", "OC", "OD", "AD_IND", "AD", "UV_G", "UV", "PF")
        self.assertEqual(DT.choisir_machine([("AD", "Adoucisseur", 105), ("OD", "Osmoseur domestique", 30)], prio)[1],
                         "Osmoseur domestique")                              # la machine de la main d'œuvre
        self.assertEqual(DT.choisir_machine([("OC", "Commercial 10", 45), ("OC", "Commercial 20", 105)], prio)[1],
                         "Commercial 20")                                    # même rang : la plus longue
        self.assertIsNone(DT.choisir_machine([("OD", "x", 0)], prio))

    def test_textes(self):
        self.assertEqual([DT.texte_duree(m) for m in (30, 60, 75, 420)], ["30 min", "1 h", "1 h 15", "7 h"])
        self.assertEqual(DT.duree_actuelle("2026-12-08 09:30:00", "2026-12-08 10:45:00", 0), 75)
        self.assertEqual(DT.duree_actuelle("2026-12-08 09:30:00", "2026-12-08 10:45:00", 1), DT.JOURNEE)


class TestRenfort(unittest.TestCase):

    def test_equipe(self):
        self.assertEqual(RF.nettoyer("CHEF", ["A", "CHEF", "A", None, "B"]), ["A", "B"])
        self.assertEqual(RF.equipe_de("CHEF", ["A", "CHEF"]), ["CHEF", "A"])
        self.assertEqual(RF.equipe_de(None, ["A"]), ["A"])

    def test_tuiles_du_calendrier(self):
        ev = {"id": "Tache de travail|T1", "name": "T1", "genre": "tache", "employes": ["CHEF"], "custom_employé": "Sadok"}
        tuiles = tuiles_renfort(ev, ["J", "CHEF"], {"J": "Jamel"})
        self.assertEqual(ev["renforts"], ["Jamel", "CHEF"])
        self.assertEqual(len(tuiles), 1)                                     # pas de tuile pour le chef lui-même
        self.assertEqual((tuiles[0]["id"], tuiles[0]["employes"], tuiles[0]["name"]), ("Tache de travail|T1|renfort|J", ["J"], "T1"))
        self.assertEqual(tuiles[0]["renfort"]["chef_nom"], "Sadok")
        self.assertEqual(tuiles_renfort({"genre": "reunion", "employes": ["A"]}, ["B"], {}), [])

    def test_la_tuile_du_renfort_a_sa_couleur(self):
        couleurs = {"CHEF": "#FF0000", "J": "#0000FF"}
        ev = {"id": "Tache de travail|T1", "name": "T1", "genre": "tache", "employes": ["CHEF"], "couleur": "#ff0000"}
        tuile = tuiles_renfort(ev, ["J"], {}, couleurs)[0]
        self.assertEqual((ev["couleur"], tuile["couleur"]), ("#ff0000", "#0000FF"))   # chacun la sienne
        for commune in ("#32CD32", "#DCDCDC", "#29def2"):                             # terminée, annulée, partenaire
            ev = {"id": "Tache de travail|T1", "name": "T1", "genre": "tache", "employes": ["CHEF"], "couleur": commune}
            self.assertEqual(tuiles_renfort(ev, ["J"], {}, couleurs)[0]["couleur"], commune)


class TestEquipeCommande(unittest.TestCase):
    """Qui partage la main-d'œuvre d'une commande ; le retour sur la même commande (08/12/2026)."""

    def t(self, jour, typ, *equipe):
        return {"tache": "T-" + jour, "jour": jour, "type": typ, "equipe": list(equipe)}

    def test_renfort_a_parts_egales(self):
        e = RP.equipe_commande([self.t("2026-12-01", "Installation", "SADOK", "JAMEL")], 30)
        self.assertEqual((e["origine"], e["reparateurs"], e["retour"]), (["SADOK", "JAMEL"], [], None))

    def test_un_autre_revient_reparer(self):
        e = RP.equipe_commande([self.t("2026-09-17", "Installation", "AKRAM"), self.t("2026-09-22", "Réparation", "SADOK")], 30)
        self.assertEqual((e["origine"], e["reparateurs"], e["retour"]["jour"]), (["AKRAM"], ["SADOK"], "2026-09-22"))

    def test_il_revient_lui_meme(self):
        e = RP.equipe_commande([self.t("2026-09-17", "Installation", "AKRAM"), self.t("2026-09-20", "Réparation", "AKRAM")], 30)
        self.assertEqual((e["origine"], e["reparateurs"]), (["AKRAM"], []))
        self.assertIsNotNone(e["retour"])                                    # il perd, personne ne récupère

    def test_pas_un_retour(self):
        taches = [self.t("2026-09-08", "Installation", "SADOK"), self.t("2026-09-11", "Installation", "JAMEL")]
        self.assertEqual(RP.equipe_commande(taches, 30)["origine"], ["SADOK", "JAMEL"])      # installation en deux jours
        taches = [self.t("2026-05-04", "Installation", "SADOK"), self.t("2026-11-25", "Réparation", "SADOK", "RADHOUAN")]
        e = RP.equipe_commande(taches, 30)                                   # 205 jours plus tard : hors délai
        self.assertEqual((e["origine"], e["retour"]), (["SADOK", "RADHOUAN"], None))
        taches = [self.t("2026-09-17", "Installation", "AKRAM"), self.t("2026-09-22", "Réparation", "SADOK")]
        self.assertIsNone(RP.equipe_commande(taches, 30, compte=True)["retour"])            # compté quand même
        self.assertIsNone(RP.equipe_commande(taches, 0)["retour"])                          # règles pas encore en vigueur
        same_day = [self.t("2026-09-17", "Installation", "AKRAM"), self.t("2026-09-17", "Réparation", "SADOK")]
        self.assertEqual(RP.equipe_commande(same_day, 30)["origine"], ["AKRAM", "SADOK"])  # le même jour : une équipe


class TestDroitsEtBranchements(unittest.TestCase):
    """Le renfort peut écrire la tâche ; les branchements que Frappe ne ferait pas seul (DocType personnalisé)."""

    def test_le_renfort_peut_ecrire(self):
        from customization_app import tache_lecture as L
        self.assertFalse(L.peut("write", "SADOK", ["HEDI"]))                       # la tâche d'un autre
        self.assertTrue(L.peut("write", "SADOK", ["HEDI"], renforts=["HEDI"]))     # … où il est en renfort
        self.assertFalse(L.peut("write", "SADOK", ["HEDI"], renforts=["JAMEL"]))
        self.assertTrue(L.peut("read", "SADOK", ["HEDI"]))                         # la lecture reste ouverte

    def test_ses_listes_montrent_ses_renforts(self):
        from customization_app import tache_lecture as L
        self.assertNotIn("Tache Renfort", L.condition_liste(["HEDI"], strict=True))
        c = L.condition_liste(["HEDI"], strict=True, avec_renfort=True)
        self.assertIn("`tabTache Renfort`", c)
        self.assertIn("`employe` in ('HEDI')", c)

    def test_branche_avant_l_enregistrement(self):
        import inspect

        from customization_app import api, portail_rdv
        # « Tache de travail » est personnalisé (custom = 1) : son contrôleur Python n'est jamais chargé.
        source = inspect.getsource(api.before_save_tache_de_travail)
        self.assertLess(source.index("_fixer_duree_a_la_creation(doc)"), source.index("renfort.valider(doc)"))
        self.assertIn("renfort.tracer(doc)", source)
        # le portail impose la durée qu'il vient de réserver
        source = inspect.getsource(portail_rdv.reserver)
        self.assertLess(source.index("tache.flags.duree_fixee = True"), source.index("tache.insert()"))


class TestOptimisationTournees(unittest.TestCase):
    """L'optimisation des tournées garde le créneau des renforts (08/12/2026)."""

    def test_arret_fixe_dans_la_tournee_du_renfort(self):
        from customization_app.tournee_optimisation import arrets_renfort
        a = {"noeud": 1, "tache": "T1", "employe": "SADOK", "mobile": False, "heure_fixe": False, "employe_fixe": False,
             "lat": 36.8, "lng": 10.2, "debut": 540, "service": 120}
        b = {"noeud": 2, "tache": "T2", "employe": "HEDI", "mobile": True, "lat": 36.7, "lng": 10.1, "debut": 600, "service": 30}
        points = [(0, 0), (36.8, 10.2), (36.7, 10.1)]
        ajout = arrets_renfort([a, b], {"T1": ["HEDI", "JAMEL"]}, points)     # Jamel n'est pas dans le calcul
        self.assertEqual(len(ajout), 1)
        c = ajout[0]
        self.assertEqual((c["tache"], c["employe"], c["renfort_de"], c["noeud"], c["debut"], c["service"]),
                         ("T1", "HEDI", "SADOK", 3, 540, 120))
        self.assertEqual((c["mobile"], c["heure_fixe"], c["employe_fixe"]), (False, True, True))
        self.assertEqual(points[3], (36.8, 10.2))
        self.assertEqual(a["employe"], "SADOK")                                 # l'arrêt du chef n'est pas touché
        self.assertEqual(arrets_renfort([a, b], {}, points), [])


class TestDureePourRdv(unittest.TestCase):
    """Sa consigne du 12/12/2026 : les durées par machine sont prioritaires à la prise de rendez-vous. Avant, une
    machine de plus de 4 h retombait EN SILENCE sur la durée du type (75 min réservées pour 6 h de travail)."""

    def _avec(self, r):
        from unittest import mock
        return mock.patch.object(DT, "calculer", lambda *a, **k: r)

    def test_la_machine_prime_meme_au_dela_d_une_demi_journee(self):
        with self._avec({"minutes": 360, "journee": False, "depasse": False, "total": 360, "detail": ""}):
            self.assertEqual(DT.pour_rdv("C", "Réparation"), 360)

    def test_une_journee_entiere_reste_une_journee(self):
        with self._avec({"minutes": DT.JOURNEE, "journee": True, "depasse": True, "total": 600, "detail": ""}):
            self.assertEqual(DT.pour_rdv("C", "Installation", "SO-1"), DT.JOURNEE)

    def test_machine_courte(self):
        with self._avec({"minutes": 45, "journee": False, "depasse": False, "total": 45, "detail": ""}):
            self.assertEqual(DT.pour_rdv("C", "Entretien"), 45)

    def test_sans_machine_la_duree_du_type(self):
        with self._avec(None):
            self.assertIsNone(DT.pour_rdv("C", "Entretien"))

    def test_un_reglage_casse_ne_bloque_pas(self):
        from unittest import mock

        def casse(*a, **k):
            raise ValueError("réglage illisible")
        with mock.patch.object(DT, "calculer", casse):
            self.assertIsNone(DT.pour_rdv("C", "Entretien"))


class TestMachinePourRdv(unittest.TestCase):
    """Le portail reçoit la durée ET les machines en jeu (colonne « RDV en ligne » des durées, 12/12/2026)."""

    def test_case_en_ligne_lue_ou_par_defaut(self):
        self.assertTrue(DT.ligne("X", (), (), 1, 1, 1, 1)["en_ligne"])
        self.assertFalse(DT.ligne("Osmoseur domestique", (), (), 1, 1, 1, 0)["en_ligne"])
        self.assertTrue(DT.ligne("Osmoseur domestique", (), (), 1, 1, 1)["en_ligne"])    # ligne par défaut
        self.assertFalse(DT.ligne("Adoucisseur monobloc", (), (), 1, 1, 1)["en_ligne"])

    def test_categories_transmises(self):
        from unittest import mock
        r = {"minutes": 105, "journee": False, "depasse": False, "total": 105, "detail": "",
             "categories": ['Osmoseur commercial 20"']}
        with mock.patch.object(DT, "calculer", lambda *a, **k: r):
            self.assertEqual(DT.machine_pour_rdv("C", "Entretien"),
                             {"minutes": 105, "categories": ['Osmoseur commercial 20"']})

    def test_sans_machine_ni_erreur(self):
        from unittest import mock
        with mock.patch.object(DT, "calculer", lambda *a, **k: None):
            self.assertEqual(DT.machine_pour_rdv("C", "Entretien"), {"minutes": None, "categories": []})

        def casse(*a, **k):
            raise ValueError("x")
        with mock.patch.object(DT, "calculer", casse):
            self.assertEqual(DT.machine_pour_rdv("C", "Entretien"), {"minutes": None, "categories": []})
