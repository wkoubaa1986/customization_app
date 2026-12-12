"""Optimisation des tournées : lecture des liens, solveur, proposition et application sur une journée fabriquée.
Sans réseau (drapeau `tournee_sans_reseau` : distances à vol d'oiseau, liens courts non résolus)."""
from __future__ import annotations

import unittest

from customization_app import tournee_optimisation as T


class TestLiens(unittest.TestCase):
    def test_formats(self):
        c = T.coordonnees_du_lien
        self.assertEqual(c("https://maps.google.com/?q=36.8821509,10.252777"), (36.8821509, 10.252777))
        self.assertEqual(c("https://www.google.com/maps/place/X/@36.85,10.15,17z/data=!3m1"), (36.85, 10.15))
        self.assertEqual(c("https://www.google.com/maps/place/Rue/data=!4m6!3m5!1s0x12f:0x65!7e2!8m2!3d36.8505196!4d10.1578101?x=1"), (36.8505196, 10.1578101))
        self.assertEqual(c("https://www.google.com/maps/search/36.877016,+10.257761?entry=tts&shorturl=1"), (36.877016, 10.257761))   # goo.gl/maps
        self.assertEqual(c("https://consent.google.com/ml?continue=https://www.google.com/maps/search/36.877016,%2B10.257761?shorturl%3D1"), (36.877016, 10.257761))
        self.assertIsNone(c("https://maps.app.goo.gl/RRiBiumdXDYQ2wXUA"))      # lien court : à résoudre
        self.assertIsNone(c("https://maps.google.com/?cid=7227648310640122990"))
        self.assertIsNone(c(None))

    def test_vol_d_oiseau(self):
        mn, km, source = T.matrice_haversine([(36.80, 10.18), (36.80, 10.18), (36.89, 10.25)])
        self.assertEqual((mn[0][1], km[0][1], source), (0, 0.0, "vol d’oiseau"))
        self.assertTrue(10 < km[0][2] < 20 and mn[0][2] == int(round(km[0][2] / 30 * 60)))


class TestHorsRoute(unittest.TestCase):
    def test_osrm_est_limite_au_temps_restant(self):
        import frappe
        from unittest.mock import patch
        points = [(36.80, 10.18), (36.89, 10.25)]
        budget = T.BudgetCalcul(0, 60)
        with patch.object(frappe, "flags", frappe._dict()), patch.object(T.requests, "get") as get, \
                patch.object(T, "monotonic", return_value=59.75) as horloge:
            get.return_value.json.return_value = {"code": "Ok", "durations": [[0, 60], [60, 0]],
                                                  "distances": [[0, 500], [500, 0]]}
            self.assertEqual(T.matrice(points, T.OSRM_DEFAUT, budget=budget)[2], "osrm")
            self.assertEqual(get.call_args.kwargs["timeout"].total, 0.25)
            horloge.return_value = 60
            self.assertEqual(T.matrice(points, T.OSRM_DEFAUT, budget=budget)[2], "vol d’oiseau")
            self.assertEqual(get.call_count, 1)

    """18/10/2026 : un point géocodé dans le lac (Fondation Kamel LAZA, 314 m de la route) → OSRM contourne, 45 min au lieu de 17."""

    def test_point_loin_de_la_route(self):
        self.assertEqual(T.hors_route([5, 1, 19, 9, 314], [1, 2, 3, 4]), [4])
        self.assertEqual(T.hors_route([5, 1, 19, 9, 314], [1, 2, 3]), [])            # le dépôt n'est pas jugé
        self.assertEqual(T.hors_route([0.0] * 5, [1, 2, 3, 4]), [])                 # sans OSRM (vol d'oiseau) : rien
        self.assertEqual(T.hors_route([5, 250], [1, 7]), [1])                       # nœud au-delà de la liste : ignoré

    def test_matrice_sans_reseau_rend_des_ecarts_nuls(self):
        import frappe
        frappe.flags.tournee_sans_reseau = True
        try:
            ecarts = [999]
            mn, km, src = T.matrice([(36.80, 10.18), (36.89, 10.25)], T.OSRM_DEFAUT, ecarts)
        finally:
            frappe.flags.tournee_sans_reseau = False
        self.assertEqual((src, ecarts), ("vol d’oiseau", [0.0, 0.0]))


class TestPositionGrossiere(unittest.TestCase):
    def test_grille_du_reseau_reconnue(self):
        self.assertTrue(T.position_grossiere((36.810811, 10.284844)))       # La Goulette, 36.810811 × 37 = 1362.000007
        self.assertTrue(T.position_grossiere((36.783784, 10.17)))           # 1362 − 1 = 1361 / 37
        self.assertFalse(T.position_grossiere((36.8821509, 10.252777)))     # vrai GPS
        self.assertFalse(T.position_grossiere((36.842016, 10.142024)))
        self.assertFalse(T.position_grossiere(None))
        self.assertFalse(T.position_grossiere((0, 0)))                       # adresse sans position

    def test_lien_grossier_donne_une_position_approchee_sans_memoriser(self):
        import frappe
        frappe.flags.tournee_sans_reseau = True
        try:
            t = frappe._dict(google_map="https://maps.google.com/?q=36.810811,10.284844", select_address=None, secteur=None)
            self.assertEqual(T.coordonnees_tache(t, {})[2], T.GROSSIERE)
            t.google_map = "https://maps.google.com/?q=36.8821509,10.252777"
            self.assertEqual(T.coordonnees_tache(t, {})[2], "tâche")
        finally:
            frappe.flags.tournee_sans_reseau = False


class TestPlusCode(unittest.TestCase):
    """Lien d'un LIEU partagé depuis l'appli Google Maps : pas de coordonnées, un Plus Code (08/10/2026, Faleh Wajdi)."""

    def test_lien_de_lieu_sans_coordonnees(self):
        u = ("https://www.google.com/maps/place/V59C%2B242+R%C3%A9sidence+La+Princesse,+Av.+Mohamed+Rached+El+Baji,+Ariana"
             "/data=!4m2!3m1!1s0x12e2cd18cafb8a3f:0x8036cdcc3a94f233?utm_source=mstt_1&entry=gps")
        self.assertIsNone(T.coordonnees_du_lien(u))
        self.assertEqual(T.coordonnees_plus_code(u), (36.867512, 10.170266))            # Cité Ennasr 2, pas Mateur

    def test_codes_complet_et_court(self):
        lat, lng = T.decoder_plus_code("8F8GV59C+242")
        self.assertAlmostEqual(lat, 36.86751, places=4)
        self.assertAlmostEqual(lng, 10.17027, places=4)
        self.assertEqual(T.decoder_plus_code("V59F+GR"), (36.868812, 10.174563))        # le point de Google, à 10 m près
        self.assertIsNone(T.decoder_plus_code("CFFV+22"))                              # court, trop loin de Tunis : ambigu
        self.assertIsNone(T.decoder_plus_code("V59+242"))                              # longueur impaire : invalide

    def test_pas_de_faux_positif(self):
        for u in ("https://www.google.com/maps/place/R%C3%A9sidence+La+Princesse/", "https://maps.google.com/?q=RUE+DE+PARIS",
                  "https://www.google.com/maps/place/CAFE+VERT/"):
            self.assertIsNone(T.coordonnees_plus_code(u), u)


class TestTypesAtelier(unittest.TestCase):
    def test_types_enregistres_sans_reactiver_les_types_par_defaut(self):
        from unittest.mock import Mock, patch
        import frappe

        with patch.object(frappe, "db", Mock()) as db:
            db.exists.side_effect = lambda dt, nom: nom == T.CONFIG
            db.sql.return_value = [(1,)]
            for types, attendus in (("Formation\nConstruction", []), ("Construction\nEntretien", ["Entretien"])):
                db.get_single_value.side_effect = lambda dt, champ: types if champ == "types_mobiles" else None
                self.assertEqual(T.config()["types"], attendus)

    def test_le_reglage_ne_peut_pas_rendre_un_atelier_mobile(self):
        cfg = {"types": ["Formation", "Construction", "Entretien"]}
        for type_ in ("Formation", "Construction"):
            t = dict(custom_type_dintervention=type_, select_address="Magasin", secteur="Centre")
            self.assertNotIn(type_, T.TYPES_HORS_JOURNEE)
            self.assertFalse(T.intervention_terrain(t, cfg))
            self.assertFalse(T._visite_rdv(t))
        self.assertTrue(T.intervention_terrain(dict(custom_type_dintervention="Entretien"), cfg))


class TestDurees(unittest.TestCase):
    def test_le_creneau_prime_sur_le_type_et_le_champ_temps(self):
        d = T.duree_retenue
        self.assertEqual(d("Entretien", 30, "15 min"), 30)       # « 15 min » ne raccourcit pas un entretien
        self.assertEqual(d("Entretien", 15, "15 min"), 15)
        self.assertEqual(d("Installation", 30, "1 heure, 15 min"), 30)
        self.assertEqual(d("Entretien", 60, "30 min"), 60)       # planifié nettement plus long : retenu
        self.assertEqual(d("Installation", None, "1 heure, 30 min"), 90)
        self.assertEqual(d("Installation", None, "30 min"), 75)
        self.assertEqual(d("Réparation", 600, None), 600)
        self.assertEqual(d("Réparation", -5, None), 75)
        self.assertEqual(d("Inconnu", None, None), 60)


class TestPointes(unittest.TestCase):
    def test_plage_annoncee_et_seuil(self):
        self.assertEqual(T.plage_annoncee(15 * 60 + 15, 60)["plage"], "14h45 et 15h45")
        self.assertEqual(T.plage_annoncee(15 * 60 + 15, 60)["demi"], "l'après-midi")
        self.assertEqual(T.plage_annoncee(9 * 60, 60), {"debut": "08:30", "fin": "09:30", "plage": "8h30 et 9h30", "demi": "le matin"})
        self.assertEqual(T.plage_annoncee(10 * 60 + 10, 120)["plage"], "9h et 11h")      # borne au quart d'heure inférieur
        self.assertTrue(T.a_prevenir({"deplace": True, "decale": False, "ecart_min": 0}, 15))
        self.assertTrue(T.a_prevenir({"deplace": False, "decale": True, "ecart_min": -20}, 15))
        self.assertFalse(T.a_prevenir({"deplace": False, "decale": True, "ecart_min": 10}, 15))
        self.assertFalse(T.a_prevenir({"deplace": True, "fixe": True}, 0))
        self.assertEqual(T._extras_notification({"debut": "13:30", "ancien_debut": "13:30"}, 60)["au_lieu_de"], "")
        self.assertEqual(T._extras_notification({"debut": "13:30", "ancien_debut": "14:30"}, 60)["au_lieu_de"], " (au lieu de 14h30)")
        self.assertFalse(T.a_prevenir({"deplace": True, "non_place": True}, 0))

    def test_facteur_et_matrice(self):
        pointes = [(7 * 60 + 30, 9 * 60, 30), (12 * 60, 13 * 60 + 30, 20)]
        self.assertEqual(T.facteur_pointe(8 * 60, pointes), 1.3)
        self.assertEqual(T.facteur_pointe(9 * 60, pointes), 1.0)             # borne de fin exclue
        self.assertEqual(T.facteur_pointe(12 * 60 + 30, pointes), 1.2)
        mn = [[0, 10], [10, 0]]
        self.assertEqual(T.matrice_majoree(mn, {0: 8 * 60}, pointes), [[0, 13], [10, 0]])   # seule la ligne « part à 8 h » est majorée
        self.assertEqual(T.matrice_majoree(mn, {0: 8 * 60}, []), mn)


class TestSolveur(unittest.TestCase):
    def test_la_demi_journee_du_remplacant_ne_restreint_pas_le_technicien(self):
        # Le premier véhicule ne roule que le matin. Le second remplace l'après-midi seulement.
        visite = {"service": 30, "fenetre": (600, 1050), "vehicules": [0, 1],
                  "fenetres_remplacants": {1: (840, 1050)}}
        for fins, attendu in (([780, 780], [[(1, 600)], []]), ([600, 1080], [[], [(1, 840)]]),
                              ([600, 780], [[], []])):
            with self.subTest(fins=fins):
                sol = T.resoudre([[0, 0], [0, 0]], [visite], 2, 540, 1080, fins=fins, limite_s=0.1)
                self.assertEqual(sol["routes"], attendu)

    def test_equilibrage_avec_un_donneur_sans_place_et_un_receveur_plafonne(self):
        # Le donneur reste dans l'équilibrage. Son collègue a aussi 15 min
        # de charge fixe hors tournée pour départager les deux répartitions à 3 et 4.
        for avant, apres in (((6, 4), (5, 5)), ((7, 0), (4, 3))):
            with self.subTest(avant=avant):
                arrets = [{"service": 30, "origine_visite": v} for v, n in enumerate(avant) for _ in range(n)]
                taille = len(arrets) + 1
                sol = T.resoudre([[0] * taille for _ in range(taille)], arrets, 2, 540, 1080,
                                 places_interventions={0: 0, 1: 5 - avant[1]}, charges_fixes=[0, 15], limite_s=0.2)
                self.assertEqual(sol["non_places"], [])
                self.assertEqual(tuple(map(len, sol["routes"])), apres)
                self.assertTrue(all(arrets[n - 1]["origine_visite"] == 0 for n, _ in sol["routes"][0]))

    def test_plafond_sur_les_visites_recues_seulement(self):
        # Le véhicule 0 est le seul disponible. Une visite à lui, une réunion et une
        # visite d'un collègue doivent tenir, la deuxième visite reçue est interdite.
        arrets = [{"service": 30, "vehicule": 0, "origine_visite": 0}, {"service": 30, "vehicule": 0},
                  {"service": 30, "origine_visite": 1}, {"service": 30, "origine_visite": 1}]
        for places in (0, 1, 2):
            with self.subTest(places=places):
                sol = T.resoudre([[0] * 6 for _ in range(6)], arrets, 2, 540, 1080, depots=[1, 0],
                                 fins=[1080, 540], places_interventions={0: places}, limite_s=0.1)
                self.assertEqual(sol["routes"][1], [])
                self.assertEqual(len(sol["non_places"]), 2 - places)
                self.assertTrue(set(sol["non_places"]) <= {4, 5})

    def test_depart_particulier(self):
        # véhicule 1 part de l'ouest (nœud 1) : il prend naturellement l'arrêt ouest, l'autre l'arrêt est.
        pts = [(36.87, 10.19), (36.87, 10.06), (36.87, 10.30), (36.87, 10.08)]
        mn, km, _s = T.matrice_haversine(pts)
        sol = T.resoudre(mn, [{"service": 30, "fenetre": None, "vehicule": None}, {"service": 30, "fenetre": None, "vehicule": None}],
                         2, 8 * 60, 17 * 60, limite_s=1, depots=[0, 1])
        places = {n: v for v, r in enumerate(sol["routes"]) for n, _t in r}
        self.assertEqual((places[2], places[3]), (0, 1))


    def test_deux_vehicules_et_une_fixe(self):
        # dépôt + 4 arrêts : A/B proches à l'est, C/D proches à l'ouest ; D fixe à 10:00 sur le véhicule 1.
        pts = [(36.87, 10.19), (36.87, 10.30), (36.875, 10.31), (36.87, 10.08), (36.865, 10.07)]
        mn, km, _s = T.matrice_haversine(pts)
        arrets = [{"service": 30, "fenetre": None, "vehicule": None}, {"service": 30, "fenetre": None, "vehicule": None},
                  {"service": 30, "fenetre": None, "vehicule": None}, {"service": 30, "fenetre": (600, 600), "vehicule": 1}]
        sol = T.resoudre(mn, arrets, 2, 8 * 60, 17 * 60, limite_s=2)
        self.assertEqual(sol["non_places"], [])
        places = {n: (v, t) for v, r in enumerate(sol["routes"]) for n, t in r}
        self.assertEqual(places[4][0], 1)                       # D sur le véhicule imposé
        self.assertEqual(places[4][1], 600)                     # à 10:00 exactement
        self.assertEqual(places[3][0], places[4][0])            # C (voisine de D) avec D
        self.assertEqual(places[1][0], places[2][0])            # A et B (voisines) ensemble
        # aucun zigzag : au total, au plus un aller-retour vers chaque côté (≈ 2 × 25 km)
        total = 0.0
        for v, r in enumerate(sol["routes"]):
            ordre = [0] + [n for n, _t in r] + [0]
            total += sum(km[ordre[i]][ordre[i + 1]] for i in range(len(ordre) - 1))
        self.assertLessEqual(total, 60)
        for v, r in enumerate(sol["routes"]):
            self.assertEqual([t for _n, t in r], sorted(t for _n, t in r))   # heures croissantes

    def test_marge_et_pause(self):
        # un arrêt à 10 min du dépôt, service 30, marge 10 : départ 08:00, arrivée possible 08:20 mais pas de visite avant
        # « première » 09:00 → 09:00 ; avec la pause 09:00–10:00 l'intervention ne peut ni commencer ni finir dedans → 10:00.
        pts = [(36.87, 10.19), (36.87, 10.25)]
        mn, km, _s = T.matrice_haversine(pts)
        mn = [[0, 10], [10, 0]]
        sol = T.resoudre(mn, [{"service": 30, "fenetre": None, "vehicule": None}], 1, 8 * 60, 17 * 60, limite_s=1, premiere=9 * 60, marge=10)
        self.assertEqual(sol["routes"][0][0][1], 9 * 60)
        sol = T.resoudre(mn, [{"service": 30, "fenetre": None, "vehicule": None}], 1, 8 * 60, 17 * 60, limite_s=1, premiere=8 * 60, marge=10)
        self.assertEqual(sol["routes"][0][0][1], 8 * 60 + 20)                   # 10 de route + 10 de marge
        sol = T.resoudre(mn, [{"service": 30, "fenetre": None, "vehicule": None}], 1, 8 * 60, 17 * 60, limite_s=1, premiere=9 * 60, marge=10,
                         pause=(9 * 60, 10 * 60))
        self.assertEqual(sol["routes"][0][0][1], 10 * 60)

    def test_tache_au_magasin_au_debut_de_journee(self):
        """Une tâche sans lieu (vérification de stock) est « au Magasin » : pas de marge de stationnement. Fixée à
        09:00 pour une journée qui commence à 09:00, elle tient (Tache-08926, 06/10/2026 : déclarée hors tournée)."""
        mn = [[0, 0, 15], [0, 0, 15], [15, 15, 0]]
        arrets = [{"service": 90, "fenetre": (9 * 60, 9 * 60), "vehicule": 0, "fixe_pause": True, "sans_marge": True},
                  {"service": 30, "fenetre": None, "vehicule": None}]
        sol = T.resoudre(mn, arrets, 1, 9 * 60, 18 * 60, limite_s=1, premiere=9 * 60, marge=20)
        self.assertEqual(sol["non_places"], [])
        self.assertEqual(sol["routes"][0][0], (1, 9 * 60))
        self.assertEqual(sol["routes"][0][1][1], 9 * 60 + 90 + 15 + 20)       # le client suivant garde sa marge
        arrets[0]["sans_marge"] = False                                       # l'ancien comportement : impossible
        self.assertEqual(T.resoudre(mn, arrets, 1, 9 * 60, 18 * 60, limite_s=1, premiere=9 * 60, marge=20)["non_places"], [1])

    def test_vehicule_occupe_hors_tournee(self):
        # le véhicule est pris 09:00–11:00 (tâche gardée telle quelle) : l'arrêt libre (service 30) se cale avant ou après,
        # jamais dessus.
        mn = [[0, 10], [10, 0]]
        for k in range(3):
            sol = T.resoudre(mn, [{"service": 30, "fenetre": (9 * 60 + 15, 12 * 60), "vehicule": None}], 1, 8 * 60, 17 * 60,
                             limite_s=1, premiere=8 * 60, occupations={0: [(9 * 60, 11 * 60)]})
            t = sol["routes"][0][0][1]
            self.assertTrue(t >= 11 * 60, t)

    def test_fusionner_intervalles(self):
        self.assertEqual(T.fusionner_intervalles([(661, 781), (680, 800)]), [(661, 800)])          # chevauchants
        self.assertEqual(T.fusionner_intervalles([(781, 800), (661, 781)]), [(661, 800)])          # contigus, désordonnés
        self.assertEqual(T.fusionner_intervalles([(540, 615), (661, 781)]), [(540, 615), (661, 781)])
        self.assertEqual(T.fusionner_intervalles([(700, 700), (600, 650)]), [(600, 650)])          # vide ignoré

    def test_occupations_chevauchantes_ne_retardent_pas(self):
        # Deux réparations qui se chevauchent (11:01–13:01 et 11:20–13:20, Akram le 03/10/2026) déroutaient OR-Tools :
        # la visite suivante partait à 14:39 au lieu de 13:30. Fusionnées, elles valent un seul créneau 11:01–13:20.
        pts = [(36.87, 10.19), (36.88, 10.22), (36.86, 10.25), (36.85, 10.20)]
        mn, km, _s = T.matrice_haversine(pts)
        arrets = [{"service": 75, "fenetre": (540, 540), "vehicule": 0}, {"service": 30, "fenetre": None, "vehicule": None},
                  {"service": 30, "fenetre": None, "vehicule": None}]
        heures = []
        for occ in ([(661, 781), (680, 800)], [(661, 800)]):
            sol = T.resoudre(mn, arrets, 1, 510, 1080, limite_s=1, premiere=540, marge=15, pause=(750, 810), occupations={0: occ})
            self.assertEqual(sol["non_places"], [])
            heures.append(sorted(t for _n, t in sol["routes"][0]))
        self.assertEqual(heures[0], heures[1])
        self.assertEqual(heures[0][1], 810)                                             # 13:30, juste après le créneau

    def test_equilibre_charge_sans_compter_attente(self):
        # Une visite imposée à 15 h fait finir le premier technicien plus tard.
        # Cette attente ne remplace pas du travail : chacun reçoit 60 min
        # d'intervention même si les heures de fin sont très différentes.
        mn = [[0] * 5 for _ in range(5)]
        arrets = [{"service": 30, "fenetre": (900, 900), "vehicule": 0}]
        arrets += [{"service": 30, "fenetre": None, "vehicule": None} for _ in range(3)]
        sol = T.resoudre(mn, arrets, 2, 480, 1080, equilibre=5,
                         vehicules_equilibres=[0, 1], limite_s=1)
        self.assertEqual(sol["non_places"], [])
        self.assertEqual([len(r) * 30 for r in sol["routes"]], [60, 60])
        self.assertIn((1, 900), sol["routes"][0])
        fins = [max(t + 30 for _n, t in r) for r in sol["routes"]]
        self.assertGreater(fins[0] - fins[1], 180)

    def test_depart_domicile_sans_passage_obligatoire_par_un_magasin_inatteignable(self):
        mn = [[0, 500, 500], [500, 0, 10], [500, 10, 0]]
        sol = T.resoudre(mn, [{"service": 30, "fenetre": (600, 750), "vehicule": 0}],
                         1, 570, 1080, depots=[1], limite_s=0.1)
        self.assertEqual(sol["routes"], [[(2, 600)]])
        self.assertEqual(sol["non_places"], [])

    def test_horaires_par_vehicule(self):
        # véhicule 1 commence à 10:00 : son arrêt (le seul proche de lui) ne peut pas être avant 10:10 + marge.
        pts = [(36.87, 10.19), (36.87, 10.06), (36.87, 10.30), (36.87, 10.08)]
        mn, km, _s = T.matrice_haversine(pts)
        sol = T.resoudre(mn, [{"service": 30, "fenetre": None, "vehicule": None}, {"service": 30, "fenetre": None, "vehicule": 1}],
                         2, 8 * 60, 17 * 60, limite_s=1, premiere=8 * 60, depots=[0, 1], debuts=[8 * 60, 10 * 60], fins=[17 * 60, 12 * 60])
        places = {n: (v, t) for v, r in enumerate(sol["routes"]) for n, t in r}
        self.assertEqual(places[3][0], 1)
        self.assertGreaterEqual(places[3][1], 10 * 60 + mn[1][3])
        self.assertEqual(sol["non_places"], [])

    def test_journee_trop_courte_laisse_de_cote(self):
        pts = [(36.87, 10.19), (36.87, 10.30), (36.875, 10.31)]
        mn, km, _s = T.matrice_haversine(pts)
        # 5 h de journée, retour au dépôt compris : une tâche de 200 min tient (≈ 230 min), pas deux.
        sol = T.resoudre(mn, [{"service": 200, "fenetre": None, "vehicule": None}, {"service": 200, "fenetre": None, "vehicule": None}],
                         1, 8 * 60, 13 * 60, limite_s=1)
        self.assertEqual(len(sol["non_places"]), 1)

    def test_depassement_permis_seulement_si_necessaire(self):
        """12/10/2026 : plutôt que de laisser une tâche de côté, la journée peut finir plus tard — dans la limite permise."""
        pts = [(36.87, 10.19), (36.87, 10.30), (36.875, 10.31)]
        mn, km, _s = T.matrice_haversine(pts)
        deux = [{"service": 200, "fenetre": None, "vehicule": None}, {"service": 200, "fenetre": None, "vehicule": None}]
        fin_reelle = lambda sol: max(t + 200 + mn[n][0] for n, t in sol["routes"][0])      # dernière tâche + retour
        # 3 h permises : les deux tiennent, la journée finit après 13:00 mais avant 16:00
        sol = T.resoudre(mn, deux, 1, 8 * 60, 13 * 60, limite_s=1, depassements=[180])
        self.assertEqual(sol["non_places"], [])
        self.assertTrue(13 * 60 < fin_reelle(sol) <= 16 * 60)
        # 1 h permise ne suffit pas : toujours une de côté
        self.assertEqual(len(T.resoudre(mn, deux, 1, 8 * 60, 13 * 60, limite_s=1, depassements=[60])["non_places"]), 1)
        # une seule tâche : rien à rattraper, la fin de journée est tenue
        self.assertLessEqual(fin_reelle(T.resoudre(mn, deux[:1], 1, 8 * 60, 13 * 60, limite_s=1, depassements=[180])), 13 * 60)


class TestJournee(unittest.TestCase):
    """Une journée fabriquée : 2 employés, 5 tâches dont une épinglée et une « Autre » au Magasin."""
    JOUR = "2027-03-10"

    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("tournee")
        frappe.flags.tournee_sans_reseau = True
        # Un réglage FIXE, quel que soit celui enregistré sur le site (heures, exclus, départs).
        self._config = T.config
        T.config = lambda: {"depot": T.DEPOT_DEFAUT, "departs": {}, "debut": 8 * 60, "premiere": 9 * 60, "fin": 17 * 60,
                            "types": list(T.TYPES_MOBILES_DEFAUT), "osrm": T.OSRM_DEFAUT, "equilibre": 0, "exclus": set(),
                            "pause": None, "marge": 0, "rangement": 0, "coef": 1.0, "fenetre": 0, "horaires": {}, "pointes": [],
                            "prevenir": {"sms": 1, "email": 0, "seuil": 15, "plage": 60, "sujet": T.SUJET_EMAIL_DEFAUT,
                                         "sms_texte": T.MODELE_SMS_DEFAUT, "email_texte": ""}}
        if not frappe.db.has_column("Tache de travail", "custom_tournee_fixe"):
            self.skipTest("patch ensure_tournee_fields non joué")
        emps = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name", order_by="name", limit=2)
        if len(emps) < 2:
            self.skipTest("pas deux employés")
        self.e1, self.e2 = emps
        # Les scénarios historiques comparent les trajets sans équilibrage de charge.
        # Deux techniciens simulés ; aucun rôle réel n'est modifié.
        from unittest.mock import patch
        self.enterContext(patch.object(T, "_portail_rdv", return_value=({}, [self.e1, self.e2], {self.e1, self.e2})))
        self.enterContext(patch.object(T.PL, "plafonds_interventions", return_value={}))
        self.enterContext(patch.object(T.PL, "fenetres", return_value={"matin": ("09:00", "12:30"), "apres_midi": ("13:30", "18:15")}))
        roles = patch.object(T, "employes_techniciens", return_value={self.e1, self.e2})
        roles.start(); self.addCleanup(roles.stop)
        client = frappe.db.get_value("Customer", {"disabled": 0}, "name")
        # est (A, B) et ouest (C, D) ; tout est d'abord mal réparti : e1 a A et C, e2 a B et D.
        self.taches = {}
        for code, emp, heure, typ, lien, fixe in (
                ("A", self.e1, "09:00", "Entretien", "https://maps.google.com/?q=36.870,10.300", 0),
                ("C", self.e1, "11:00", "Entretien", "https://maps.google.com/?q=36.870,10.080", 0),
                ("B", self.e2, "09:00", "Installation", "https://maps.google.com/?q=36.875,10.310", 0),
                # D épinglée à 10:00 : un seul véhicule ne peut pas faire l'est avant elle → deux tournées
                ("D", self.e2, "10:00", "Entretien", "https://maps.google.com/?q=36.865,10.070", 1),
                # « Autre » = 2 h par défaut (hook de création) : à 07:00 pour laisser D à 10:00 atteignable
                ("V", self.e2, "07:00", "Autre", "", 0)):
            doc = frappe.get_doc({"doctype": "Tache de travail", "custom_type_dintervention": typ, "custom_choix_du_staff": emp,
                                  "custom_client": client if typ != "Autre" else None, "nom_client": "Client %s" % code,
                                  "starts_on": "%s %s:00" % (self.JOUR, heure), "temps": "15 min", "status": "Open",
                                  "google_map": lien, "custom_tournee_fixe": fixe, "subject": "essai tournée %s" % code,
                                  # « épinglée » = les DEUX cases depuis le 08/10/2026 (heure fixe ET employé fixe)
                                  **({"custom_employe_fixe": fixe} if frappe.db.has_column("Tache de travail", "custom_employe_fixe") else {})})
            doc.flags.ignore_permissions = True
            doc.insert()
            self.taches[code] = doc.name

    def tearDown(self):
        import frappe
        frappe.flags.tournee_sans_reseau = False
        T.config = self._config
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="tournee")

    def test_position_introuvable_ne_fait_pas_disparaitre_les_taches_et_preserve_employe(self):
        from unittest.mock import patch
        coordonnees = T.coordonnees_tache
        with patch.object(T, "controle_localisation_actif", return_value=True), \
                patch.object(T, "coordonnees_tache", side_effect=lambda t, c: None if t.name == self.taches["C"] else coordonnees(t, c)):
            p = T.proposer(self.JOUR)
        self.assertNotIn("positions_a_verifier", p)
        self.assertEqual({a["tache"] for a in p["conservees_sans_position"]}, {self.taches["A"], self.taches["C"]})
        self.assertEqual([e["employe"] for e in p["employes"]], [self.e2])
        self.assertEqual({a["tache"] for e in p["employes"] for a in e["apres"]["arrets"]},
                         {self.taches["B"], self.taches["D"], self.taches["V"]})

    def test_non_techniciens_conservent_leurs_taches_et_leurs_parcours_sont_optimises(self):
        from unittest.mock import patch
        for techniciens in (set(), {self.e1}):
            with patch.object(T, "employes_techniciens", return_value=techniciens):
                p = T.proposer(self.JOUR, fenetre=120)
            self.assertEqual(p["deplacees"], 0)
            self.assertFalse(p["equilibrage"]["actif"])
            for e in p["employes"]:
                self.assertEqual({a["tache"] for a in e["avant"]["arrets"]}, {a["tache"] for a in e["apres"]["arrets"]})
                self.assertIn("charge", e["apres"])
                self.assertTrue(all(abs(a["ecart_min"]) <= 120 for a in e["apres"]["arrets"]))

    def test_changement_role_refuse_transfert_avant_application(self):
        import frappe
        from unittest.mock import patch
        p = T.proposer(self.JOUR)
        c = self._arrets(p)[self.taches["C"]]
        self.assertTrue(c["deplace"])
        plan = [{"tache": c["tache"], "employe": c["employe"], "starts_on": c["starts_on"], "ends_on": c["ends_on"]}]
        avant = frappe.db.get_value(T.TACHE, c["tache"], ["starts_on", "custom_choix_du_staff"])
        with patch.object(T, "employes_techniciens", return_value={self.e1}):
            with self.assertRaises(frappe.ValidationError):
                T.appliquer(self.JOUR, plan, fenetre=0, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        self.assertEqual(frappe.db.get_value(T.TACHE, c["tache"], ["starts_on", "custom_choix_du_staff"]), avant)

    def test_proposition_puis_application(self):
        import frappe
        # Deux techniciens : le mode équilibré garde deux tournées. Avec le seul
        # coût des trajets, une tournée unique peut être légèrement plus courte.
        cfg = T.config()
        T.config = lambda: dict(cfg, equilibre=5)
        p = T.proposer(self.JOUR)
        self.assertEqual([e["employe"] for e in p["employes"]], sorted([self.e1, self.e2]))
        self.assertEqual(p["source"], "vol d’oiseau")
        self.assertEqual(p["non_places"], [])
        arrets = {a["tache"]: a for e in p["employes"] for a in e["apres"]["arrets"]}
        self.assertEqual(set(arrets), set(self.taches.values()))
        d, v = arrets[self.taches["D"]], arrets[self.taches["V"]]
        self.assertTrue(d["fixe"] and d["employe"] == self.e2 and d["debut"] == "10:00")      # épinglée : rien ne bouge
        self.assertTrue(v["fixe"] and v["employe"] == self.e2 and v["debut"] == "07:00")      # « Autre » : fixe
        self.assertEqual(arrets[self.taches["C"]]["employe"], self.e2)                          # C rejoint D à l'ouest
        self.assertEqual(arrets[self.taches["B"]]["employe"], self.e1)                          # B rejoint A à l'est
        self.assertLess(p["total"]["apres_km"], p["total"]["avant_km"])
        for e in p["employes"]:                                                                # pas de visite avant 09:00
            self.assertTrue(all(a["debut"] >= "09:00" for a in e["apres"]["arrets"] if not a["fixe"]), e["apres"]["arrets"])
        self.assertEqual(p["deplacees"], 2)
        # aperçu des messages : les deux tâches qui changent d'employé, texte rendu avec la NOUVELLE heure et sa plage
        notifs = {n["tache"]: n for n in p["notifications"]}
        self.assertTrue({self.taches["B"], self.taches["C"]} <= set(notifs))                 # A peut bouger d'heure aussi
        self.assertNotIn(self.taches["D"], notifs)                                             # épinglée : jamais prévenue
        nc = notifs[self.taches["C"]]
        self.assertEqual(nc["heure"], arrets[self.taches["C"]]["debut"])
        self.assertIn("entre %s" % nc["plage"], nc["sms"])
        self.assertIn("(au lieu de 11h)", nc["sms"])
        self.assertIn("/rdv", nc["sms"])

        # capture de l'envoi en arrière-plan : rien ne part, on vérifie ce qui aurait été mis en file
        envois = []
        enqueue = frappe.enqueue
        frappe.enqueue = lambda *a, **k: envois.append(k)
        try:
            plan = [{"tache": a["tache"], "employe": a["employe"], "starts_on": a["starts_on"], "ends_on": a["ends_on"],
                     "prevenir": 1 if a["tache"] in notifs else 0}
                    for e in p["employes"] for a in e["apres"]["arrets"] if a["deplace"] or a["decale"]]
            r = T.appliquer(self.JOUR, plan, prevenir=1, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        finally:
            frappe.enqueue = enqueue
        self.assertEqual(r["prevenus"], len(notifs))
        envois = [k for k in envois if str(k.get("job_name", "")).startswith("tournee_prevenir_")]   # les hooks de la tâche enfilent aussi
        self.assertEqual(len(envois), 1)
        self.assertEqual(set(envois[0]["taches"]), set(notifs))
        self.assertEqual(envois[0]["extras"][self.taches["C"]]["plage"], nc["plage"])
        self.assertEqual(envois[0]["sms"], 1)
        self.assertIn(self.taches["C"], r["modifiees"])
        t = frappe.get_doc("Tache de travail", self.taches["C"])
        self.assertEqual(t.custom_choix_du_staff, self.e2)
        # Le NOM affiché suit le lien (bug prod 04/10/2026 : il restait l'ancien employé).
        nom_e2 = frappe.db.get_value("Employee", self.e2, "employee_name")
        self.assertEqual(t.get("custom_employé"), nom_e2)
        if t.titre and "\n" in t.titre:
            self.assertEqual(t.titre.split("\n")[-1], nom_e2)
        self.assertEqual(str(t.starts_on)[11:16], arrets[self.taches["C"]]["debut"])
        self.assertEqual((t.ends_on - t.starts_on).total_seconds(), 30 * 60)      # standard Entretien, pas le « 15 min »
        self.assertTrue(frappe.db.exists("Comment", {"reference_name": t.name, "comment_type": "Comment", "content": ["like", "%Optimisation%"]}))
        # une seconde proposition sur la journée appliquée ne déplace plus rien
        p2 = T.proposer(self.JOUR)
        self.assertEqual(p2["deplacees"], 0)

    def test_journee_surchargee_sans_chevauchement(self):
        """Journée voulue trop courte : des tâches restent de côté, mais RIEN ne se pose sur leur créneau
        (bug du 03/10/2026 : une tâche laissée de côté au dernier tour n'était pas réservée)."""
        p = T.proposer(self.JOUR, fenetre=0, employes=[{"employe": self.e1, "depart": "magasin", "debut": "08:30", "fin": "10:00"},
                                                        {"employe": self.e2, "depart": "magasin", "debut": "08:30", "fin": "10:40"}])
        self.assertTrue(p["non_places"], "la journée raccourcie devrait laisser des tâches de côté")

        def paires(cle):
            arrets = [{"employe": e["employe"], "tache": a["tache"], "debut": T._minutes(a["debut"], 0),
                       "service": T._minutes(a["fin"], 0) - T._minutes(a["debut"], 0)} for e in p["employes"] for a in e[cle]["arrets"]]
            return {frozenset((a["tache"], b["tache"])) for a, b in T.chevauchements(arrets)}
        # B (installation 75 min) déborde déjà sur D épinglée à 10:00 dans les données : ce chevauchement-là est
        # d'origine et peut rester ; aucun NOUVEAU ne doit apparaître.
        self.assertTrue(paires("avant"))
        self.assertLessEqual(paires("apres"), paires("avant"), p["employes"])
        self.assertTrue(any("se chevauchent déjà" in w for w in p["avertissements"]))
        self.assertTrue(all(a["fixe"] for e in p["employes"] for a in e["apres"]["arrets"] if a["non_place"]))   # laissée de côté = affichée fixe

    def test_journee_trop_chargee_deborde_au_lieu_de_figer(self):
        """18/10/2026 (journée de Mohamed Hedi du 19/10) : quand tout ne tient pas avant la fin de journée, le moteur
        figeait les tâches « sans place » à leur heure d'origine, SANS leurs trajets — tournée absurde, retards partout,
        et chaque tâche figée en chassait une autre. Désormais la journée déborde (fin relâchée, dite en rouge) et toutes
        les tâches sont placées, dans un ordre cohérent. Une fin SAISIE dans la fenêtre reste stricte (voir
        test_journee_surchargee_sans_chevauchement)."""
        import frappe
        cfg = T.config()
        # Les deux visites tiennent dans les plages du portail, mais pas le retour
        # avant la fin propre de 17:00. Le dernier recours peut décaler ce retour.
        T.config = lambda: dict(cfg, marge=210, horaires={self.e1: (480, 1020)})
        # 12/12/2026 (Wassim) : une visite ne passe plus du matin à l'après-midi. C part donc de l'après-midi : avec
        # 3 h 30 de marge, A le matin et C l'après-midi tiennent, mais le retour déborde 17:00.
        frappe.db.set_value("Tache de travail", self.taches["C"], {"starts_on": "%s 13:30:00" % self.JOUR,
                                                                    "ends_on": "%s 14:00:00" % self.JOUR}, update_modified=False)
        p = T.proposer(self.JOUR, fenetre=0, employes=[{"employe": self.e1, "depart": "magasin"}], depassement=0)
        self.assertEqual(p["non_places"], [], p["avertissements"])
        self.assertTrue(any("trop chargée" in w for w in p["avertissements"]), p["avertissements"])
        e = p["employes"][0]
        arrets = e["apres"]["arrets"]
        self.assertEqual({a["tache"] for a in arrets}, {self.taches["A"], self.taches["C"]})
        self.assertTrue(all(a["mobile"] and not a["non_place"] for a in arrets), arrets)
        # Les deux se suivent sans chevauchement, 2 h de marge respectées, et la journée déborde (affiché en rouge).
        a1, a2 = sorted(arrets, key=lambda a: a["debut"])
        self.assertGreaterEqual(T._minutes(a2["debut"], 0), T._minutes(a1["fin"], 0) + 210)
        self.assertLessEqual(a2["fin"], "18:15")
        self.assertTrue(e["horaires"]["depasse"], e["horaires"])
        self.assertEqual(e["depassement_autorise"], 0)                       # l'écran garde le dépassement DEMANDÉ
        self.assertEqual(p["depassement"], 0)

    def test_fenetre_120_reste_stricte_sur_toutes_les_passes_et_apres_trafic(self):
        from unittest.mock import patch
        cfg = T.config()
        T.config = lambda: dict(cfg, marge=250)
        solveur = T.resoudre
        fenetres = []

        def espion(minutes, arrets, *args, **kwargs):
            fenetres.extend(a["fenetre"] for a in arrets)
            return solveur(minutes, arrets, *args, **kwargs)

        with patch.object(T, "resoudre", side_effect=espion):
            p = T.proposer(self.JOUR, fenetre=120, employes=[{"employe": self.e1, "depart": "magasin"}], depassement=0)
        self.assertTrue(fenetres)
        self.assertTrue(all(f is not None and f[1] - f[0] <= 240 for f in fenetres))
        arrets = self._arrets(p)
        self.assertEqual(set(arrets), {self.taches["A"], self.taches["C"]})
        self.assertTrue(all(abs(a["ecart_min"]) <= 120 for a in arrets.values()))
        self.assertTrue(p["non_places"])
        self.assertFalse(any("Fenêtre élargie" in w for w in p["avertissements"]))

    def test_appliquer_refuse_tout_le_plan_avant_ecriture_si_une_ligne_depasse(self):
        import frappe
        cfg = T.config()
        T.config = lambda: dict(cfg, fenetre=120)
        avant = {c: frappe.db.get_value(T.TACHE, n, "starts_on") for c, n in self.taches.items()}
        instant = frappe.utils.now_datetime()
        version = dict(calcule_le=str(instant), version_journee=T._version_journee(T.getdate(self.JOUR), instant))
        plan = [{"tache": self.taches["A"], "employe": self.e1, "starts_on": self.JOUR + " 10:00:00", "ends_on": self.JOUR + " 10:30:00"},
                {"tache": self.taches["C"], "employe": self.e1, "starts_on": self.JOUR + " 15:00:00", "ends_on": self.JOUR + " 15:30:00"}]
        # Un ancien écran ne fournit pas fenetre : le réglage du serveur protège aussi ce cas.
        with self.assertRaises(frappe.ValidationError):
            T.appliquer(self.JOUR, plan, **version)
        self.assertEqual({c: frappe.db.get_value(T.TACHE, n, "starts_on") for c, n in self.taches.items()}, avant)
        # Une fenêtre plus courte choisie dans le dialogue est contrôlée elle aussi.
        plan[0]["starts_on"] = self.JOUR + " 10:30:00"
        with self.assertRaises(frappe.ValidationError):
            T.appliquer(self.JOUR, plan[:1], fenetre=60, **version)
        self.assertEqual(frappe.db.get_value(T.TACHE, self.taches["A"], "starts_on"), avant["A"])
        # Exactement +2 h reste autorisé… mais pas SUR une autre tâche : C est à 11:00 chez le même employé (12/12/2026).
        plan[0].update(starts_on=self.JOUR + " 11:00:00", ends_on=self.JOUR + " 11:30:00")
        with self.assertRaises(frappe.ValidationError):
            T.appliquer(self.JOUR, plan[:1], fenetre=120, **version)
        self.assertEqual(frappe.db.get_value(T.TACHE, self.taches["A"], "starts_on"), avant["A"])
        plan[1].update(starts_on=self.JOUR + " 12:00:00", ends_on=self.JOUR + " 12:30:00")
        r = T.appliquer(self.JOUR, plan, fenetre=120, **version)
        self.assertEqual(sorted(r["modifiees"]), sorted([self.taches["A"], self.taches["C"]]))

    def _epingler(self, code, heure=0, employe=0):
        import frappe
        if not frappe.db.has_column("Tache de travail", "custom_employe_fixe"):
            self.skipTest("patch ensure_tournee_heure_employe_fixes non joué")
        frappe.db.set_value("Tache de travail", self.taches[code], {"custom_tournee_fixe": heure, "custom_employe_fixe": employe})

    def _arrets(self, p):
        return {a["tache"]: a for e in p["employes"] for a in e["apres"]["arrets"]}

    def test_heure_fixe_seule_l_employe_peut_changer(self):
        """C (ouest, 11:00) chez e1 qui fait l'est : « Heure fixe » seule → elle part chez e2 (ouest), à 11:00 pile."""
        self._epingler("C", heure=1)
        p = T.proposer(self.JOUR)
        c = self._arrets(p)[self.taches["C"]]
        self.assertEqual((c["employe"], c["debut"], c["heure_fixe"], c["fixe"]), (self.e2, "11:00", True, False))
        self.assertTrue(c["deplace"] and not c["decale"])
        avant = {a["tache"]: a for e in p["employes"] for a in e["avant"]["arrets"]}
        self.assertFalse(avant[self.taches["C"]]["fixe"])                       # pas 📌 : seulement 🕘

    def test_employe_fixe_seul_l_heure_peut_bouger(self):
        """C reste chez e1 (« Employé fixe »), même si l'ouest est le secteur de e2 ; son heure peut bouger."""
        self._epingler("C", employe=1)
        p = T.proposer(self.JOUR)
        c = self._arrets(p)[self.taches["C"]]
        self.assertEqual((c["employe"], c["employe_fixe"], c["fixe"], c["deplace"]), (self.e1, True, False, False))
        self.assertEqual(self._arrets(p)[self.taches["B"]]["employe"], self.e1)  # le reste s'organise quand même

    def test_appliquer_respecte_une_epingle_posee_apres_le_calcul(self):
        import frappe
        p = T.proposer(self.JOUR)
        c = self._arrets(p)[self.taches["C"]]
        self.assertEqual(c["employe"], self.e2)
        self._epingler("C", employe=1)                                          # épinglée entre le calcul et « Appliquer »
        with self.assertRaisesRegex(frappe.ValidationError, "La journée a changé"):
            T.appliquer(self.JOUR, [c], calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        self.assertEqual(frappe.db.get_value("Tache de travail", self.taches["C"], "custom_choix_du_staff"), self.e1)

    def test_le_calcul_heures_de_pointe_repart_de_l_etat_initial(self):
        """Bug du 08/10/2026 : les tâches que le 1er calcul n'avait pas su placer (figées) restaient figées au 2e (heures
        de pointe), qui ne tentait plus de les déplacer. Les deux calculs doivent partir des mêmes tâches libres."""
        cfg = T.config()
        T.config = lambda: dict(cfg, pointes=[(0, 24 * 60, 10)])
        appels, serie = [], {"n": 0}
        resoudre, majoree = T.resoudre, T.matrice_majoree

        def espion(minutes, arrets, *a, **k):
            appels.append((serie["n"], tuple(x.get("vehicule") is not None for x in arrets), bool(k.get("occupations"))))
            return resoudre(minutes, arrets, *a, **k)

        def nouvelle_serie(*a, **k):
            serie["n"] += 1
            return majoree(*a, **k)
        T.resoudre, T.matrice_majoree = espion, nouvelle_serie
        try:
            p = T.proposer(self.JOUR, fenetre=0, employes=[{"employe": self.e1, "depart": "magasin", "debut": "08:30", "fin": "10:00"},
                                                            {"employe": self.e2, "depart": "magasin", "debut": "08:30", "fin": "10:40"}])
        finally:
            T.resoudre, T.matrice_majoree = resoudre, majoree
        self.assertTrue(p["non_places"], "il faut une journée qui laisse des tâches de côté")
        premiers = [next(x for x in appels if x[0] == n) for n in (0, 1)]
        self.assertEqual(premiers[0][1], premiers[1][1])                        # mêmes tâches figées au départ des deux calculs
        self.assertFalse(premiers[1][2])

    def test_chevauchements(self):
        a = {"employe": "x", "debut": 600, "service": 75, "client": "A"}
        b = {"employe": "x", "debut": 630, "service": 30, "client": "B"}
        c = {"employe": "x", "debut": 670, "service": 30, "client": "C"}
        d = {"employe": "y", "debut": 630, "service": 30, "client": "D"}
        self.assertEqual([(x["client"], y["client"]) for x, y in T.chevauchements([c, b, a, d])], [("A", "B"), ("A", "C")])

    def test_reserve_aux_superviseurs(self):
        import frappe
        autre = frappe.db.get_value("User", {"enabled": 1, "name": ["not in", ["Administrator", "Guest"]]}, "name")
        if not autre or set(T.ROLES) & set(frappe.get_roles(autre)):
            self.skipTest("pas d'utilisateur simple")
        frappe.set_user(autre)
        with self.assertRaises(frappe.PermissionError):
            T.proposer(self.JOUR)


class TestReaffectation(unittest.TestCase):
    """Changer d'employé à l'application du plan : le titre suit (bug prod 04/10/2026 : le nom restait l'ancien)."""

    def test_derniere_ligne_remplacee(self):
        from customization_app.tournee_optimisation import reaffecter_titre
        titre = "Secteur 1\n🔧 Entretien: Client: Ahmed\nSadok Bouziri"
        self.assertEqual(reaffecter_titre(titre, ("Sadok Bouziri", ""), "Akram"),
                         "Secteur 1\n🔧 Entretien: Client: Ahmed\nAkram")

    def test_ancien_nom_du_champ_texte_suffit(self):
        from customization_app.tournee_optimisation import reaffecter_titre
        # Le lien pointait sur une fiche renommée : le champ texte garde l'ancien libellé du titre.
        titre = "Secteur 2\nInstallation: Client: X\nM. Hedi"
        self.assertEqual(reaffecter_titre(titre, ("Mohamed Hedi Chouchane", "M. Hedi"), "Akram"),
                         "Secteur 2\nInstallation: Client: X\nAkram")

    def test_titre_sans_nom_inchange(self):
        from customization_app.tournee_optimisation import reaffecter_titre
        self.assertEqual(reaffecter_titre("Libre", ("Sadok",), "Akram"), "Libre")
        self.assertIsNone(reaffecter_titre(None, ("Sadok",), "Akram"))
