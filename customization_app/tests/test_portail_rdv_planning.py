"""Tests du choix de l'employé par le portail de rendez-vous.

Convention : `unittest.TestCase` pur, aucune base — on n'éprouve ici que la
RÈGLE D'AFFECTATION, celle qui décide qui prend le rendez-vous.

Contexte (02/09/2026) : l'utilisateur constatait plus d'employés servis que le
nombre réglé, et une charge très inégale — le 14/09, Akram avait 7 rendez-vous
quand Sadok en avait 2. Deux mécanismes distincts l'expliquaient : le
remplacement d'un employé plein par le suivant de la liste, et le fait que le
moteur EMPILE sur le premier éligible au lieu de répartir. Le second est
désormais un réglage.
"""
from __future__ import annotations

import unittest
from datetime import datetime

from customization_app import portail_rdv_planning as PL


def _creneau(h_debut, minutes):
    debut = datetime(2026, 9, 14, h_debut, 0)
    return (debut, debut.replace(hour=h_debut + minutes // 60,
                                 minute=minutes % 60))


class TestChargeDemiJournee(unittest.TestCase):
    """La charge se compte par DEMI-JOURNÉE : c'est l'unité que le client
    réserve, et un technicien chargé le matin peut être le plus libre
    l'après-midi."""

    def test_sans_rien_la_charge_est_nulle(self):
        self.assertEqual(PL._charge_demi(None, "matin"), 0)
        self.assertEqual(PL._charge_demi({}, "matin"), 0)

    def test_un_creneau_compte_ses_minutes(self):
        entree = {"matin": [_creneau(9, 30)]}
        self.assertEqual(PL._charge_demi(entree, "matin"), 30)

    def test_les_creneaux_s_additionnent(self):
        entree = {"matin": [_creneau(9, 30), _creneau(10, 75)]}
        self.assertEqual(PL._charge_demi(entree, "matin"), 105)

    def test_l_autre_demi_journee_n_est_pas_comptee(self):
        entree = {"matin": [_creneau(9, 30)], "apres_midi": [_creneau(14, 120)]}
        self.assertEqual(PL._charge_demi(entree, "matin"), 30)
        self.assertEqual(PL._charge_demi(entree, "apres_midi"), 120)


class TestReglageRepartition(unittest.TestCase):
    """Le mode vit dans Config Portail RDV : c'est un RÉGLAGE, pas un choix
    figé dans le code (demande de l'utilisateur)."""

    def test_par_defaut_on_garde_la_priorite_de_la_liste(self):
        """Réglage absent = comportement historique. Un correctif qui
        redistribuerait la charge de tout le monde sans qu'on l'ait demandé
        serait une mauvaise surprise."""
        self.assertFalse(PL._repartir({}))
        self.assertFalse(PL._repartir(None))

    def test_le_libelle_du_reglage_declenche_la_repartition(self):
        self.assertTrue(PL._repartir({"mode_affectation": PL.MODE_REPARTITION}))

    def test_un_libelle_inconnu_ne_repartit_pas(self):
        """Si quelqu'un renomme l'option, on retombe sur l'ancien
        comportement — jamais sur un comportement indéterminé."""
        self.assertFalse(PL._repartir({"mode_affectation": "Autre chose"}))

    def test_la_priorite_reste_le_libelle_de_l_autre_option(self):
        self.assertFalse(PL._repartir(
            {"mode_affectation": "Priorité à l'ordre de la liste"}))


class TestOrdreDeChoix(unittest.TestCase):
    """Ce que produit le tri, à partir des charges — le cœur de la demande."""

    def _ordonner(self, charges, demi="matin"):
        taches = {(e, "J"): {demi: [_creneau(9, m)] if m else []}
                  for e, m in charges.items()}
        pool = list(charges)
        return sorted(pool, key=lambda e: PL._charge_demi(taches.get((e, "J")), demi))

    def test_le_moins_charge_passe_devant(self):
        self.assertEqual(self._ordonner({"A": 150, "B": 0, "C": 75}),
                         ["B", "C", "A"])

    def test_a_charge_egale_l_ordre_de_la_liste_est_conserve(self):
        """Le tri est STABLE : à égalité, la priorité historique reprend la
        main. On ne perd pas l'ordre de la liste, on ne l'applique qu'ensuite."""
        self.assertEqual(self._ordonner({"A": 60, "B": 60, "C": 60}),
                         ["A", "B", "C"])

    def test_un_employe_vide_passe_devant_un_employe_charge(self):
        """Cas réel du 07/09/2026 : la priorité donnait le rendez-vous à Sadok
        (75 min déjà posées), la répartition le donne à Jamel (0)."""
        self.assertEqual(self._ordonner({"Sadok": 75, "Jamel": 0})[0], "Jamel")


class TestPlafondDuJour(unittest.TestCase):
    """`nb_employes` est un PLAFOND de personnes mobilisées, pas « les N
    premiers qui ont de la place » (décision utilisateur 02/09/2026).

    La nuance : un employé DÉJÀ engagé ce jour-là occupe une place même s'il
    est plein. Sans elle, il était sauté et le suivant de la liste le
    remplaçait — quatre techniciens sortis pour un réglage à trois.
    """

    JOUR = datetime(2026, 11, 2).date()          # un lundi

    def _pool(self, config, liste, taches):
        return PL._pool_du_jour(config, liste, taches, self.JOUR)

    def _occupe(self, plein=False):
        """Une journée entamée — pleine ou non."""
        return {"matin": [], "apres_midi": [],
                "secteurs": {"matin": set(), "apres_midi": set()},
                "jour_entier": plein}

    def test_sans_plafond_toute_la_liste_est_mobilisable(self):
        liste = ["A", "B", "C", "D"]
        self.assertEqual(len(self._pool({}, liste, {})), 4)

    def test_le_plafond_limite_le_nombre_de_personnes(self):
        liste = ["A", "B", "C", "D"]
        self.assertEqual(self._pool({"nb_employes": 3}, liste, {}), ["A", "B", "C"])

    def test_un_mobilise_PLEIN_garde_sa_place(self):
        """Le cœur de la demande : B est sorti et saturé — il ne prend plus de
        rendez-vous, mais il ne libère pas sa place pour autant."""
        taches = {("A", self.JOUR): self._occupe(),
                  ("B", self.JOUR): self._occupe(plein=True),
                  ("C", self.JOUR): self._occupe()}
        pool = self._pool({"nb_employes": 3}, ["A", "B", "C", "D"], taches)
        self.assertNotIn("D", pool)          # D n'est PAS appelé en renfort
        self.assertNotIn("B", pool)          # B est plein : il ne prend rien
        self.assertEqual(pool, ["A", "C"])

    def test_tous_les_mobilises_pleins_ferment_la_journee(self):
        """Conséquence assumée : plus aucun créneau ce jour-là, et le client se
        voit proposer le lendemain."""
        taches = {e: self._occupe(plein=True)
                  for e in [("A", self.JOUR), ("B", self.JOUR), ("C", self.JOUR)]}
        self.assertEqual(self._pool({"nb_employes": 3}, ["A", "B", "C", "D"], taches), [])

    def test_tant_que_le_plafond_n_est_pas_atteint_on_complete(self):
        """Deux mobilisés seulement : le troisième peut encore être appelé."""
        taches = {("A", self.JOUR): self._occupe(),
                  ("B", self.JOUR): self._occupe()}
        self.assertEqual(self._pool({"nb_employes": 3}, ["A", "B", "C", "D"], taches),
                         ["A", "B", "C"])

    def test_un_conge_ne_consomme_pas_une_place(self):
        """Il n'est pas sorti : sa place revient à quelqu'un d'autre."""
        pool = PL._pool_du_jour({"nb_employes": 3}, ["A", "B", "C", "D"], {},
                                self.JOUR, conges={("A", self.JOUR)})
        self.assertEqual(pool, ["B", "C", "D"])


class TestHorsZoneJourneeEntiere(unittest.TestCase):
    """Sa décision du 03/12/2026 (nuit) : installation hors zone au déplacement payé = la JOURNÉE d'un technicien qui
    n'a encore rien ce jour-là, dans le plafond de personnes du jour ; jamais le dimanche."""

    LUNDI = datetime(2026, 11, 2).date()

    def _occupe(self):
        return {"matin": [], "apres_midi": [], "secteurs": {"matin": set(), "apres_midi": set()}, "jour_entier": False}

    def test_seuls_ceux_qui_n_ont_rien(self):
        taches = {("A", self.LUNDI): self._occupe()}
        self.assertEqual(PL._libres_toute_la_journee({}, ["A", "B"], taches, self.LUNDI, set()), ["B"])

    def test_plafond_atteint_personne(self):
        """A et B déjà sortis, plafond 2 : C n'est pas appelé pour un déplacement."""
        taches = {("A", self.LUNDI): self._occupe(), ("B", self.LUNDI): self._occupe()}
        self.assertEqual(PL._libres_toute_la_journee({"nb_employes": 2}, ["A", "B", "C"], taches, self.LUNDI, set()), [])

    def test_jamais_le_dimanche(self):
        dimanche = datetime(2026, 11, 8).date()
        self.assertEqual(PL._libres_toute_la_journee({"autoriser_dimanche": 1, "employe_dimanche": "A"}, ["A"], {},
                                                     dimanche, set()), [])


class TestZonePartenaire(unittest.TestCase):
    """Zone partenaire (demandes 03/10/2026) : délai en jours OUVRÉS, un gouvernorat par journée."""

    def test_jours_ouvres(self):
        import datetime
        P = PL
        self.assertEqual(P.ajouter_jours_ouvres(datetime.date(2026, 10, 1), 3), datetime.date(2026, 10, 6))   # jeudi → mardi
        self.assertEqual(P.ajouter_jours_ouvres(datetime.date(2026, 10, 2), 3), datetime.date(2026, 10, 7))   # vendredi → mercredi
        self.assertEqual(P.ajouter_jours_ouvres(datetime.date(2026, 10, 3), 3), datetime.date(2026, 10, 7))   # samedi → mercredi
        self.assertEqual(P.ajouter_jours_ouvres(datetime.date(2026, 10, 5), 1), datetime.date(2026, 10, 6))   # lundi → mardi
        self.assertEqual(P.ajouter_jours_ouvres(datetime.date(2026, 10, 5), 0), datetime.date(2026, 10, 5))

    def test_un_gouvernorat_par_journee(self):
        import datetime
        P = PL
        jour = datetime.date(2026, 10, 6)
        vide = None
        sousse = {"matin": [], "apres_midi": [], "secteurs": {"matin": set(), "apres_midi": set()},
                  "gouvernorats": {"Sousse"}, "jour_entier": False}
        self.assertIsNotNone(P._demi_faisable(vide, jour, "matin", "Hors Secteur", 30, {}, "Monastir"))      # journée libre
        self.assertIsNone(P._demi_faisable(sousse, jour, "apres_midi", "Hors Secteur", 30, {}, "Monastir"))  # déjà Sousse
        self.assertIsNotNone(P._demi_faisable(sousse, jour, "apres_midi", "Hors Secteur", 30, {}, "Sousse"))
        self.assertIsNotNone(P._demi_faisable(sousse, jour, "apres_midi", "Hors Secteur", 30, {}, "sousse "))  # tolérant
        self.assertIsNotNone(P._demi_faisable(sousse, jour, "apres_midi", "Secteur 1", 30, {}))               # hors zone : règle inactive


class TestSecteursVoisins(unittest.TestCase):
    """Demande 08/10/2026 : demain et après-demain, une demi-journée qui a encore de la place accepte un secteur VOISIN
    de ceux où le technicien va déjà ; plus loin, la règle « un secteur par demi-journée » reste."""

    VOISINS = {"Secteur 1": {"Secteur 2"}, "Secteur 2": {"Secteur 1", "Secteur 5"}, "Secteur 5": {"Secteur 2"}}

    def setUp(self):
        import frappe
        frappe.local.rdv_voisins = {k: set(v) for k, v in self.VOISINS.items()}    # le cache, sans OSRM

    def tearDown(self):
        import frappe
        frappe.local.rdv_voisins = None

    def test_voisins_depuis_les_temps_de_route(self):
        noms = ["Secteur 1", "Secteur 2", "Secteur 3", "Secteur 8"]
        minutes = [[0, 21, 31, 68],
                   [20, 0, 19, 58],
                   [31, 26, 0, 63],          # 3 → 2 : 26 min, au-dessus du seuil dans CE sens
                   [68, 58, 62, 0]]
        v = PL.voisins_depuis_matrice(noms, minutes, 25)
        self.assertEqual(v, {"Secteur 1": {"Secteur 2"}, "Secteur 2": {"Secteur 1"}, "Secteur 3": set()})   # 8 : jamais
        self.assertEqual(PL.libeller_voisins(v).splitlines()[0], "Secteur 1 : Secteur 2")

    def _faisable(self, secteurs_deja, secteur, decalage, config):
        import datetime
        from frappe.utils import add_days, getdate
        jour = add_days(getdate(), decalage)
        debut = datetime.datetime.combine(jour, datetime.time(9, 30))
        entree = {"matin": [(debut, debut + datetime.timedelta(minutes=30))], "apres_midi": [],
                  "secteurs": {"matin": set(secteurs_deja), "apres_midi": set()}, "gouvernorats": set(), "jour_entier": False}
        return PL._demi_faisable(entree, jour, "matin", secteur, 30, config)

    def test_jours_proches_seulement(self):
        actif = {"voisins_actif": 1}
        self.assertIsNotNone(self._faisable({"Secteur 2"}, "Secteur 1", 1, actif))     # demain : voisin accepté
        self.assertIsNotNone(self._faisable({"Secteur 2"}, "Secteur 1", 2, actif))     # après-demain aussi
        self.assertIsNone(self._faisable({"Secteur 2"}, "Secteur 1", 3, actif))        # J+3 : règle stricte
        self.assertIsNotNone(self._faisable({"Secteur 2"}, "Secteur 1", 3, dict(actif, voisins_jours=3)))   # réglable
        self.assertIsNone(self._faisable({"Secteur 2"}, "Secteur 1", 1, {}))           # case décochée : rien ne change

    def test_chaque_secteur_present_doit_etre_voisin(self):
        actif = {"voisins_actif": 1}
        self.assertIsNone(self._faisable({"Secteur 2", "Secteur 5"}, "Secteur 1", 1, actif))   # 5 n'est pas voisin de 1
        self.assertIsNotNone(self._faisable({"Secteur 1", "Secteur 5"}, "Secteur 2", 1, actif))
        self.assertIsNone(self._faisable({"Secteur 2"}, "Secteur 9", 1, actif))         # lointain : jamais en voisin

    def test_ajustements_a_la_main(self):
        """08/10/2026 : 6 touche 1, 2 et 5 sur la carte (35 min entre centres : le calcul ne les voit pas) ; 7 touche 3 et 4."""
        auto = {"Secteur 1": {"Secteur 2"}, "Secteur 2": {"Secteur 1"}, "Secteur 5": {"Secteur 6"}, "Secteur 6": {"Secteur 5"}}
        ajouts = PL.paires_secteurs("Secteur 6, Secteur 2\n6, 1\nsecteur 7 ; Secteur 3\n7, 4\nSecteur 8, Secteur 9\n")
        v = PL.ajuster_voisins(auto, ajouts, PL.paires_secteurs("Secteur 2, Secteur 1"))
        self.assertEqual(v["Secteur 6"], {"Secteur 1", "Secteur 2", "Secteur 5"})
        self.assertEqual(v["Secteur 7"], {"Secteur 3", "Secteur 4"})
        self.assertNotIn("Secteur 2", v["Secteur 1"])                               # retrait : l'emporte
        self.assertNotIn("Secteur 8", v)                                           # journée entière : jamais ajouté
        self.assertEqual(PL._cle_voisins({"voisins_ajouts": "7, 3"}), PL._cle_voisins({"voisins_ajouts": "Secteur 3, Secteur 7"}))

    def test_secteur_7_voisin_de_3_sur_les_jours_proches(self):
        import frappe
        frappe.local.rdv_voisins = {"Secteur 3": {"Secteur 7"}, "Secteur 7": {"Secteur 3"}}
        actif = {"voisins_actif": 1}
        self.assertIsNotNone(self._faisable({"Secteur 3"}, "Secteur 7", 1, actif))     # demain : 7 rejoint une demi-journée en 3
        self.assertIsNotNone(self._faisable({"Secteur 7"}, "Secteur 3", 2, actif))     # et inversement
        self.assertIsNone(self._faisable({"Secteur 3"}, "Secteur 7", 3, actif))        # J+3 : règle stricte


# ====================================================================== 12/12/2026 : fiable à 1, 2 et 3 techniciens

import collections
import datetime as _dt
import random
from unittest import mock

FENETRES = {"matin": ("09:30:00", "12:30:00"), "apres_midi": ("13:30:00", "18:15:00")}


def _entree(matin=(), apres_midi=(), sect_matin=(), sect_aprem=(), jour_entier=False, sorti=True, absent=False):
    return {"matin": list(matin), "apres_midi": list(apres_midi),
            "secteurs": {"matin": set(sect_matin), "apres_midi": set(sect_aprem)},
            "gouvernorats": set(), "jour_entier": jour_entier, "sorti": sorti, "absent": absent}


class TestAbsenceEtSortie(unittest.TestCase):
    """Une seule règle d'absence, et un plafond qui ne compte que les SORTIES (12/12/2026)."""

    JOUR = datetime(2026, 12, 19).date()          # un samedi, hors férié (accepter_feries évite la base)
    CONFIG = {"nb_employes": 1, "accepter_feries": 1}

    def _pool(self, config, liste, taches, conges=frozenset()):
        return PL._pool_du_jour(config, liste, taches, self.JOUR, conges)

    def test_une_recuperation_posee_en_tache_libere_la_place(self):
        """Le défaut constaté : plafond à 1, le premier de la liste en « Jour de récupération » (tâche cochée
        « toute la journée ») gardait la place — le portail fermait le samedi alors que le suivant était libre."""
        taches = {("Badis", self.JOUR): _entree(jour_entier=True, sorti=False, absent=True)}
        self.assertEqual(self._pool(self.CONFIG, ["Badis", "Amine", "Sadok"], taches), ["Amine"])

    def test_conge_approuve_et_recuperation_en_tache_donnent_le_meme_resultat(self):
        liste = ["Badis", "Amine", "Sadok"]
        par_conge = self._pool(self.CONFIG, liste, {}, conges={("Badis", self.JOUR)})
        par_tache = self._pool(self.CONFIG, liste, {("Badis", self.JOUR): _entree(jour_entier=True, sorti=False,
                                                                                 absent=True)})
        self.assertEqual(par_conge, par_tache)

    def test_une_installation_toute_la_journee_garde_sa_place(self):
        """Hors zone, déplacement payé : il est SORTI toute la journée — il compte dans le plafond, on n'appelle
        personne à sa place."""
        taches = {("Badis", self.JOUR): _entree(jour_entier=True, sorti=True)}
        self.assertEqual(self._pool(self.CONFIG, ["Badis", "Amine"], taches), [])

    def test_une_reunion_ne_mobilise_pas(self):
        """Plafond à 2 : le troisième de la liste a une réunion. Il ne prend la place de personne."""
        reunion = _entree(matin=[_creneau(10, 60)], sorti=False)
        pool = self._pool({"nb_employes": 2, "accepter_feries": 1}, ["Badis", "Amine", "Sadok"],
                          {("Sadok", self.JOUR): reunion})
        self.assertEqual(pool, ["Badis", "Amine"])

    def test_celui_qui_est_sorti_passe_devant(self):
        """Plafond à 2 : Sadok est déjà chez un client ce jour-là — il occupe une des deux places."""
        pool = self._pool({"nb_employes": 2, "accepter_feries": 1}, ["Badis", "Amine", "Sadok"],
                          {("Sadok", self.JOUR): _entree(matin=[_creneau(10, 30)], sect_matin={"Secteur 2"})})
        self.assertEqual(pool, ["Sadok", "Badis"])

    def test_une_entree_sans_la_cle_compte_comme_sortie(self):
        """Compatibilité : les entrées construites avant le 12/12 n'ont pas la clé « sorti »."""
        self.assertTrue(PL._est_sorti({"matin": [], "apres_midi": []}))
        self.assertFalse(PL._est_sorti(None))
        self.assertFalse(PL._est_sorti(_entree(jour_entier=True, sorti=False, absent=True)))

    def test_absents_reunit_les_deux_sources(self):
        taches = {("Badis", self.JOUR): _entree(jour_entier=True, sorti=False, absent=True),
                  ("Amine", self.JOUR): _entree(matin=[_creneau(10, 30)]),
                  ("Autre", self.JOUR): _entree(jour_entier=True, sorti=False, absent=True)}
        with mock.patch.object(PL, "_jours_conges", return_value={("Sadok", self.JOUR)}):
            self.assertEqual(PL.absents(["Badis", "Amine", "Sadok"], self.JOUR, self.JOUR, taches=taches),
                             {("Badis", self.JOUR), ("Sadok", self.JOUR)})
        self.assertEqual(PL.absents([], self.JOUR, self.JOUR), set())


class TestDejaDansLeSecteur(unittest.TestCase):
    """« D'abord celui qui est déjà dans le secteur » (12/12/2026)."""

    J = "J"

    def _ordre(self, taches, secteur="Secteur 2", demi="matin", permis=None, repartir=False, pool=("Badis", "Amine", "Sadok")):
        return PL.ordre_affectation(list(pool), {(e, self.J): v for e, v in taches.items()}, self.J, demi, secteur,
                                    permis or {secteur}, repartir)

    def test_personne_n_est_sorti_l_ordre_de_la_liste(self):
        self.assertEqual(self._ordre({}), ["Badis", "Amine", "Sadok"])

    def test_celui_qui_est_dans_le_secteur_passe_devant(self):
        taches = {"Amine": _entree(matin=[_creneau(9, 30)], sect_matin={"Secteur 2"})}
        self.assertEqual(self._ordre(taches)[0], "Amine")

    def test_la_meme_demi_journee_passe_avant_l_autre(self):
        taches = {"Amine": _entree(apres_midi=[_creneau(14, 30)], sect_aprem={"Secteur 2"}),
                  "Sadok": _entree(matin=[_creneau(9, 30)], sect_matin={"Secteur 2"})}
        self.assertEqual(self._ordre(taches), ["Sadok", "Amine", "Badis"])

    def test_un_secteur_voisin_passe_avant_un_technicien_libre(self):
        taches = {"Amine": _entree(matin=[_creneau(9, 30)], sect_matin={"Secteur 1"})}
        self.assertEqual(self._ordre(taches, permis={"Secteur 2", "Secteur 1"})[0], "Amine")

    def test_a_rang_egal_la_liste_decide(self):
        taches = {"Amine": _entree(matin=[_creneau(9, 30)], sect_matin={"Secteur 2"}),
                  "Badis": _entree(matin=[_creneau(11, 30)], sect_matin={"Secteur 2"})}
        self.assertEqual(self._ordre(taches)[:2], ["Badis", "Amine"])

    def test_repartition_le_secteur_d_abord_puis_le_moins_charge(self):
        taches = {"Badis": _entree(matin=[_creneau(9, 75)], sect_matin={"Secteur 5"}),
                  "Amine": _entree(matin=[_creneau(9, 30)], sect_matin={"Secteur 5"}),
                  "Sadok": _entree(matin=[_creneau(9, 75), _creneau(11, 30)], sect_matin={"Secteur 2"})}
        self.assertEqual(self._ordre(taches, repartir=True), ["Sadok", "Amine", "Badis"])

    def test_rangs(self):
        permis = {"Secteur 2", "Secteur 1"}
        self.assertEqual(PL._rang_secteur(None, "matin", "Secteur 2", permis), 4)
        self.assertEqual(PL._rang_secteur(_entree(sect_matin={"Secteur 2"}), "matin", "Secteur 2", permis), 0)
        self.assertEqual(PL._rang_secteur(_entree(sect_aprem={"Secteur 2"}), "matin", "Secteur 2", permis), 1)
        self.assertEqual(PL._rang_secteur(_entree(sect_matin={"Secteur 1"}), "matin", "Secteur 2", permis), 2)
        self.assertEqual(PL._rang_secteur(_entree(sect_matin={"Secteur 5"}), "matin", "Secteur 2", permis), 3)
        self.assertEqual(PL._rang_secteur(_entree(sorti=False), "matin", "Secteur 2", permis), 4)   # une réunion


class _Banc:
    """Rejoue une demande sur le VRAI moteur (`placer`), en mémoire : seules les lectures de la base sont remplacées.
    Les tâches posées s'accumulent ; les absences sont semées avant."""

    EQUIPE = ["Badis", "Amine", "Sadok", "Jamel"]

    def __init__(self, nb, mode="", conges=(), absences=(), reunions=()):
        self.config = {"nb_employes": nb, "accepter_feries": 1, "mode_affectation": mode}
        self.conges = set(conges)
        self.taches = []
        for employe, jour in absences:            # « Jour de récupération » : toute la journée, sans client
            self.taches.append({"employe": employe, "debut": _dt.datetime.combine(jour, _dt.time(10, 0)),
                                "fin": _dt.datetime.combine(jour, _dt.time(12, 0)), "secteur": None, "type": "Jour de récupération",
                                "jour_entier": True, "moteur": False})
        for employe, jour in reunions:            # réunion au magasin : ni client ni secteur
            self.taches.append({"employe": employe, "debut": _dt.datetime.combine(jour, _dt.time(9, 30)),
                                "fin": _dt.datetime.combine(jour, _dt.time(10, 30)), "secteur": None, "type": "Autre",
                                "jour_entier": False, "moteur": False})

    def _taches_periode(self, employes, debut, fin, exclure=None):
        out = {}
        for t in self.taches:
            jour = t["debut"].date()
            if t["employe"] not in employes or not (debut <= jour <= fin):
                continue
            e = out.setdefault((t["employe"], jour), _entree(sorti=False))
            sorti = bool(t["secteur"]) or t["type"] in PL.DUREES
            if sorti:
                e["sorti"] = True
            if t["jour_entier"]:
                e["jour_entier"] = True
                if not sorti:
                    e["absent"] = True
                continue
            for demi, (hd, hf) in FENETRES.items():
                ws = _dt.datetime.combine(jour, _dt.time.fromisoformat(hd))
                we = _dt.datetime.combine(jour, _dt.time.fromisoformat(hf))
                if t["debut"] < we and t["fin"] > ws:
                    e[demi].append((t["debut"], t["fin"]))
                    if t["secteur"]:
                        e["secteurs"][demi].add(t["secteur"])
        return out

    def _lointains(self, debut, fin):
        out = {}
        for t in self.taches:
            if t["secteur"] in PL.SECTEURS_LOINTAINS:
                j = t["debut"].date()
                out.setdefault((str(j - _dt.timedelta(days=j.weekday())), t["secteur"]), set()).add(j)
        return out

    def _patches(self):
        return [mock.patch.object(PL, "_liste_employes", lambda config: list(self.EQUIPE)),
                mock.patch.object(PL, "_jours_conges",
                                  lambda employes, debut, fin: {c for c in self.conges if c[0] in employes
                                                                and debut <= c[1] <= fin}),
                mock.patch.object(PL, "_taches_periode", self._taches_periode),
                mock.patch.object(PL, "_jours_secteurs_lointains", self._lointains),
                mock.patch.object(PL, "fenetres", lambda: FENETRES)]

    def placer(self, jour, demi, secteur, type_i):
        """-> True si le moteur a posé le rendez-vous."""
        import frappe
        try:
            qui, debut, duree = PL.placer(self.config, jour, demi, secteur, type_i)
        except frappe.ValidationError:
            frappe.local.message_log = []
            return False
        self.taches.append({"employe": qui, "debut": debut, "fin": debut + _dt.timedelta(minutes=duree),
                            "secteur": secteur, "type": type_i, "jour_entier": False, "moteur": True})
        return True

    def jouer(self, demandes):
        """Chaque demande prend son créneau voulu, sinon le premier créneau libre des trois semaines suivantes."""
        rates = 0
        for jour, demi, secteur, type_i in demandes:
            essais = [(jour, demi), (jour, "apres_midi" if demi == "matin" else "matin")]
            for k in range(1, 22):
                essais += [(jour + _dt.timedelta(days=k), "matin"), (jour + _dt.timedelta(days=k), "apres_midi")]
            if not any(self.placer(j, d, secteur, type_i) for j, d in essais):
                rates += 1
        return rates

    def __enter__(self):
        self._actifs = self._patches()
        for p in self._actifs:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self._actifs:
            p.stop()


def _demandes(n, graine):
    """Une demande plausible : surtout des entretiens, les secteurs proches plus demandés, trois semaines de dates."""
    alea = random.Random(graine)
    lundi = _dt.date(2027, 1, 4)
    secteurs = ["Secteur 1"] * 5 + ["Secteur 2"] * 6 + ["Secteur 3"] * 4 + ["Secteur 4"] * 4 + ["Secteur 5"] * 3 + \
               ["Secteur 6"] * 2 + ["Secteur 7"] * 2 + ["Secteur 8", "Secteur 9"]
    types = ["Entretien"] * 6 + ["Réparation"] * 2 + ["Installation"] * 2
    out = []
    for _i in range(n):
        jour = lundi + _dt.timedelta(days=alea.randrange(0, 20))
        if jour.weekday() == 6:
            jour += _dt.timedelta(days=1)
        out.append((jour, alea.choice(PL.DEMIS), alea.choice(secteurs), alea.choice(types)))
    return out


class TestInvariantsUnDeuxTroisTechniciens(unittest.TestCase):
    """Quoi qu'on demande, à 1, 2 ou 3 techniciens : jamais deux interventions en même temps, 30 min entre deux,
    le plafond de personnes tenu, un secteur par demi-journée, les lointains à leur quota, personne servi un jour
    d'absence, tout dans les fenêtres horaires."""

    LUNDI = _dt.date(2027, 1, 4)

    def _absences(self):
        j = lambda n: self.LUNDI + _dt.timedelta(days=n)
        conges = {("Badis", j(1)), ("Badis", j(2)), ("Amine", j(8))}
        recuperations = [("Badis", j(5)), ("Amine", j(5)), ("Sadok", j(12)), ("Badis", j(12))]
        reunions = [("Sadok", j(0)), ("Jamel", j(3)), ("Sadok", j(7))]
        return conges, recuperations, reunions

    def _verifier(self, banc, nb):
        poses = [t for t in banc.taches if t["moteur"]]
        par = collections.defaultdict(list)
        for t in banc.taches:
            if not t["jour_entier"]:
                par[(t["employe"], t["debut"].date())].append(t)
        for (employe, jour), l in par.items():
            l.sort(key=lambda t: t["debut"])
            for a, b in zip(l, l[1:]):
                self.assertGreaterEqual((b["debut"] - a["fin"]).total_seconds(), PL.BATTEMENT * 60,
                                        "%s le %s : %s puis %s" % (employe, jour, a, b))
        sortis = collections.defaultdict(set)
        absents = set(banc.conges) | {(t["employe"], t["debut"].date()) for t in banc.taches
                                      if t["jour_entier"] and not t["secteur"]}
        demis = collections.defaultdict(set)
        lointains = collections.defaultdict(set)
        for t in poses:
            jour = t["debut"].date()
            sortis[jour].add(t["employe"])
            self.assertNotIn((t["employe"], jour), absents, "servi un jour d'absence : %s" % t)
            self.assertNotEqual(jour.weekday(), 6, "dimanche fermé : %s" % t)
            dans = False
            for demi, (hd, hf) in FENETRES.items():
                ws = _dt.datetime.combine(jour, _dt.time.fromisoformat(hd))
                we = _dt.datetime.combine(jour, _dt.time.fromisoformat(hf))
                if ws <= t["debut"] and t["fin"] <= we:
                    dans = True
                    demis[(t["employe"], jour, demi)].add(t["secteur"])
            self.assertTrue(dans, "hors des fenêtres : %s" % t)
            if t["secteur"] in PL.SECTEURS_LOINTAINS:
                lointains[(jour - _dt.timedelta(days=jour.weekday()), t["secteur"])].add(jour)
        for jour, qui in sortis.items():
            self.assertLessEqual(len(qui), nb, "plafond dépassé le %s : %s" % (jour, sorted(qui)))
        for cle, secteurs in demis.items():
            self.assertEqual(len(secteurs), 1, "deux secteurs sur une demi-journée : %s %s" % (cle, secteurs))
        for cle, jours in lointains.items():
            self.assertEqual(len(jours), 1, "secteur lointain deux jours la même semaine : %s %s" % (cle, sorted(jours)))
        par_jour = collections.defaultdict(lambda: collections.defaultdict(set))
        for t in poses:
            par_jour[(t["employe"], t["debut"].date())]["tous"].add(t["secteur"])
        for (employe, jour), d in par_jour.items():
            if d["tous"] & PL.SECTEURS_JOURNEE_COMPLETE:
                self.assertEqual(len(d["tous"]), 1, "secteur 8/9 mêlé à un autre : %s %s %s" % (employe, jour, d["tous"]))
        return poses

    def test_invariants(self):
        conges, recuperations, reunions = self._absences()
        for nb in (1, 2, 3):
            for mode in ("", PL.MODE_REPARTITION):
                for graine in (1, 2, 3):
                    with self.subTest(techniciens=nb, mode=mode or "liste", graine=graine):
                        with _Banc(nb, mode, conges, recuperations, reunions) as banc:
                            banc.jouer(_demandes(60 * nb, graine))
                            poses = self._verifier(banc, nb)
                            self.assertGreater(len(poses), 30 * nb)

    def test_a_deux_ou_trois_presque_tout_le_monde_est_servi(self):
        """Une demande de taille raisonnable trouve sa place dans les trois semaines."""
        for nb in (2, 3):
            with self.subTest(techniciens=nb), _Banc(nb) as banc:
                rates = banc.jouer(_demandes(40 * nb, 7))
                self.assertLessEqual(rates, 2)

    def test_plafond_a_un_le_premier_absent_est_remplace(self):
        """Le cas réel des samedis 19 et 26/12/2026."""
        samedi = _dt.date(2027, 1, 9)
        with _Banc(1, absences=[("Badis", samedi)]) as banc:
            self.assertTrue(banc.placer(samedi, "matin", "Secteur 2", "Entretien"))
            self.assertEqual(banc.taches[-1]["employe"], "Amine")

    def test_a_deux_le_rendez_vous_rejoint_celui_qui_est_dans_le_secteur(self):
        jour = _dt.date(2027, 1, 5)
        with _Banc(2) as banc:
            banc.placer(jour, "matin", "Secteur 5", "Entretien")       # Badis part en secteur 5
            banc.placer(jour, "matin", "Secteur 2", "Entretien")       # Amine en secteur 2
            banc.placer(jour, "matin", "Secteur 2", "Réparation")
            banc.placer(jour, "apres_midi", "Secteur 2", "Entretien")  # l'après-midi : Amine y est déjà le matin
            qui = [(t["employe"], t["secteur"]) for t in banc.taches]
            self.assertEqual(qui, [("Badis", "Secteur 5"), ("Amine", "Secteur 2"), ("Amine", "Secteur 2"),
                                   ("Amine", "Secteur 2")])

    def test_la_reunion_du_troisieme_ne_ferme_pas_le_deuxieme(self):
        """Plafond à 2, Sadok en réunion le matin : Badis et Amine restent les deux sortis."""
        jour = _dt.date(2027, 1, 6)
        with _Banc(2, reunions=[("Sadok", jour)]) as banc:
            banc.placer(jour, "matin", "Secteur 1", "Entretien")
            banc.placer(jour, "matin", "Secteur 4", "Entretien")
            self.assertEqual([t["employe"] for t in banc.taches if t["moteur"]], ["Badis", "Amine"])
