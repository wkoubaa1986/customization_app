"""« Optimiser la journée » : ce qui doit tenir quel que soit le nombre de techniciens (12/12/2026).

Jamais deux tâches qui se chevauchent chez le même technicien, jamais une tâche chez un absent, jamais une heure fixe
ou un employé fixe déplacés, jamais une tâche dans le passé, un message quand rien ne peut être optimisé.

Les journées sont fabriquées dans un point de sauvegarde et annulées : rien ne reste sur le site.
"""
from __future__ import annotations

import datetime
import random
import unittest
from unittest.mock import Mock, patch

from customization_app import tournee_optimisation as T


def _mn(hm: str) -> int:
    return int(hm[:2]) * 60 + int(hm[3:5])


# ───────────────────────────── fonctions pures ─────────────────────────────

class TestPauseEtTacheLongue(unittest.TestCase):
    PAUSE = (12 * 60 + 30, 13 * 60 + 30)

    def test_une_installation_de_quatre_heures_ne_tient_ni_avant_ni_apres(self):
        self.assertTrue(T.pause_ferme_tout((9 * 60, 10 * 60), 240, self.PAUSE))

    def test_un_entretien_garde_des_heures_possibles(self):
        self.assertFalse(T.pause_ferme_tout((9 * 60, 17 * 60), 30, self.PAUSE))
        # fenêtre étroite, mais avant la pause : rien n'est fermé
        self.assertFalse(T.pause_ferme_tout((9 * 60, 9 * 60 + 30), 30, self.PAUSE))

    def test_fenetre_toute_entiere_dans_la_pause(self):
        self.assertTrue(T.pause_ferme_tout((12 * 60 + 40, 13 * 60), 30, self.PAUSE))

    def test_occupation_en_cours_au_depart_ne_bloque_pas_les_autres_vehicules(self):
        # La visite de 09:00 à 10:15 reste sur le calendrier. Le premier véhicule
        # est donc pris dès son départ à 09:30, le second peut rouler tout de suite.
        sol = T.resoudre([[0] * 3 for _ in range(3)], [{"service": 30, "vehicule": v} for v in (0, 1)],
                         2, 570, 1080, limite_s=0.1, occupations={0: [(480, 530), (540, 615)]})
        self.assertEqual(sol["non_places"], [])
        self.assertEqual(sol["routes"], [[(1, 615)], [(2, 570)]])

    def test_la_tache_longue_reste_de_cote_et_les_autres_sont_placees(self):
        # Avant : le domaine vide de la tâche longue rendait TOUT le problème insoluble — plus rien ne bougeait.
        mn = [[0, 10, 10, 10], [10, 0, 5, 5], [10, 5, 0, 5], [10, 5, 5, 0]]
        arrets = [{"service": 240, "fenetre": (9 * 60, 10 * 60), "vehicule": None},
                  {"service": 30, "fenetre": None, "vehicule": None},
                  {"service": 30, "fenetre": None, "vehicule": None}]
        sol = T.resoudre(mn, arrets, 1, 8 * 60, 18 * 60, limite_s=1, premiere=9 * 60, pause=self.PAUSE)
        self.assertEqual(sol["non_places"], [1])
        self.assertEqual(sorted(n for n, _t in sol["routes"][0]), [2, 3])


class TestHeureCourante(unittest.TestCase):
    MAINTENANT = datetime.datetime(2026, 12, 12, 10, 42)

    def test_jour_a_venir(self):
        self.assertIsNone(T.minute_courante("2026-12-13", self.MAINTENANT))

    def test_aujourd_hui(self):
        self.assertEqual(T.minute_courante("2026-12-12", self.MAINTENANT), 10 * 60 + 42)

    def test_jour_passe(self):
        self.assertEqual(T.minute_courante("2026-12-11", self.MAINTENANT), 24 * 60)


def _arret(tache, debut, service=30, de="E1", deplace=False, decale=False, original=None):
    original = _mn(debut) if original is None else original
    return {"tache": tache, "client": "Client %s" % tache, "debut": debut, "fin": T._hm(_mn(debut) + service),
            "starts_on": "2027-03-17 %s:00" % debut, "service": service, "de": de, "deplace": deplace, "decale": decale,
            "debut_min": _mn(debut), "original_min": original, "ecart_min": _mn(debut) - original, "mobile": True}


def _emp(code, *arrets):
    return {"employe": code, "nom": "Nom %s" % code, "apres": {"arrets": list(arrets)}}


class TestPlanRelu(unittest.TestCase):
    def test_le_trafic_ne_peut_pas_repousser_la_fin_hors_promesse_meme_en_heures_libres(self):
        arret = _arret("A", "12:10", deplace=True, decale=True, original=600)
        arret["promesse"] = (570, 750)
        employes = [_emp("E1"), _emp("E2", arret)]

        def recaler(es):
            self.assertEqual(es[1]["apres"]["arrets"], [])
            a, = es[0]["apres"]["arrets"]
            a["debut"] = T._hm(a["debut_min"])
            return {"source": "osrm"}

        retablis, bilan = T.retablir_limite_horaire(employes, 0, recaler)
        self.assertEqual([r["tache"] for r in retablis], ["A"])
        self.assertEqual(bilan, {"source": "osrm"})
        self.assertEqual((arret["debut"], arret["employe"], arret["mobile"]), ("10:00", "E1", False))

    def test_deux_taches_qui_se_suivent_ne_se_chevauchent_pas(self):
        e = _emp("E1", _arret("A", "09:00", decale=True, original=600), _arret("B", "09:30"))
        self.assertEqual(T.chevauchements_proposes([e]), [])

    def test_une_tache_deplacee_sur_une_autre_est_vue(self):
        e = _emp("E1", _arret("A", "09:00"), _arret("B", "09:15", de="E2", deplace=True))
        conflits = T.chevauchements_proposes([e])
        self.assertEqual([(c["a"]["tache"], c["b"]["tache"]) for c in conflits], [("A", "B")])

    def test_un_chevauchement_deja_la_que_le_plan_ne_touche_pas_n_est_pas_de_son_fait(self):
        e = _emp("E1", _arret("A", "09:00"), _arret("B", "09:15"))
        self.assertEqual(T.chevauchements_proposes([e]), [])

    def test_la_tache_deplacee_revient_chez_son_employe_a_son_heure(self):
        b = _arret("B", "09:15", de="E2", deplace=True, original=11 * 60)
        e1, e2 = _emp("E1", _arret("A", "09:00"), b), _emp("E2")
        appels = []
        retablis, dernier, restants = T.retablir_chevauchements([e1, e2], lambda employes: appels.append(1) or {"ok": 1})
        self.assertEqual([r["tache"] for r in retablis], ["B"])
        self.assertEqual(restants, [])
        self.assertEqual([a["tache"] for a in e1["apres"]["arrets"]], ["A"])
        self.assertEqual([(a["tache"], a["debut"], a["deplace"], a["decale"]) for a in e2["apres"]["arrets"]],
                         [("B", "11:00", False, False)])
        self.assertEqual(b["starts_on"], "2027-03-17 11:00:00")
        self.assertEqual((len(appels), dernier), (1, {"ok": 1}))

    def test_rien_a_retablir_rien_n_est_recalcule(self):
        e = _emp("E1", _arret("A", "09:00"), _arret("B", "10:00"))
        self.assertEqual(T.retablir_chevauchements([e], lambda employes: self.fail("recalcul inutile")), ([], None, []))

    def test_un_chevauchement_qui_reste_est_rendu(self):
        # Les deux tâches retrouvent leur place d'origine… qui se chevauchait déjà : plus rien à faire, mais c'est dit.
        a, b = _arret("A", "09:00", decale=True, original=9 * 60 + 10), _arret("B", "09:15", decale=True, original=9 * 60 + 20)
        e = _emp("E1", a, b)
        _retablis, _dernier, restants = T.retablir_chevauchements([e], lambda employes: {})
        self.assertEqual(restants, [])        # revenues à 09:10 et 09:20, sans bouger : le plan n'y est pour rien


def _occ(tache, employe, debut, fin, bouge=False, avant=None):
    j = "2027-03-17 %s:00"
    emp_av, d_av, f_av = avant or (employe, debut, fin)
    return {"tache": tache, "client": tache, "employe": employe, "bouge": bouge,
            "debut": datetime.datetime.fromisoformat(j % debut), "fin": datetime.datetime.fromisoformat(j % fin),
            "employe_avant": emp_av, "debut_avant": datetime.datetime.fromisoformat(j % d_av),
            "fin_avant": datetime.datetime.fromisoformat(j % f_av)}


class TestPlanAvantEcriture(unittest.TestCase):
    def test_plafond_adresse_secteur_type_et_tache_sans_visite(self):
        import frappe
        limites = {"B": T._Plafond(visites=1, maximum=4)}
        lignes = [(frappe._dict(custom_choix_du_staff="A", **champs), "B") for champs in (
            {"select_address": "Adresse"}, {"secteur": "Secteur 1"}, {"custom_type_dintervention": "Entretien"},
            {"custom_type_dintervention": "Autre", "google_map": "lien seul"})]
        recues, cedees, refus = T._bilan_transferts(limites, lignes)
        self.assertEqual((recues, cedees, refus), ({"B": 3}, {"A": 3}, set()))
        # Hors décompte, la tâche reste néanmoins un transfert entrant interdit si B dépasse déjà.
        limites["B"] = T._Plafond(visites=5, maximum=4)
        self.assertEqual(T._bilan_transferts(limites, [lignes[-1]]), ({}, {}, {"B"}))

    def test_une_cession_ne_rouvre_pas_le_plafond_pour_un_echange(self):
        import frappe
        a, b = [frappe._dict(custom_choix_du_staff=e, custom_type_dintervention="Installation") for e in ("A", "B")]
        for visites in (2, 3):
            with self.subTest(visites=visites):
                limites = {"B": T._Plafond(visites=visites, maximum=2)}
                self.assertEqual(T._bilan_transferts(limites, [(b, "A")]), ({"A": 1}, {"B": 1}, set()))
                for echange in ([(b, "A"), (a, "B")], [(a, "B"), (b, "A")]):
                    self.assertEqual(T._bilan_transferts(limites, echange)[2], {"B"})

    def test_une_tache_posee_sur_une_autre(self):
        occ = [_occ("A", "E1", "11:00", "11:30", bouge=True, avant=("E1", "09:00", "09:30")), _occ("C", "E1", "11:00", "11:30")]
        self.assertEqual([(a["tache"], b["tache"]) for a, b in T.chevauchements_du_plan(occ)], [("A", "C")])

    def test_des_taches_qui_se_touchent(self):
        occ = [_occ("A", "E1", "10:30", "11:00", bouge=True, avant=("E1", "09:00", "09:30")), _occ("C", "E1", "11:00", "11:30")]
        self.assertEqual(T.chevauchements_du_plan(occ), [])

    def test_deux_employes_differents(self):
        occ = [_occ("A", "E1", "11:00", "11:30", bouge=True, avant=("E1", "09:00", "09:30")), _occ("C", "E2", "11:00", "11:30")]
        self.assertEqual(T.chevauchements_du_plan(occ), [])

    def test_une_tache_deplacee_ne_peut_pas_aggraver_un_chevauchement(self):
        occ = [_occ("A", "E1", "09:05", "09:35", bouge=True, avant=("E1", "09:00", "09:30")), _occ("C", "E1", "09:15", "09:45")]
        self.assertEqual(T.chevauchements_du_plan(occ), [(occ[0], occ[1])])

    def test_rien_ne_bouge_rien_n_est_reproche(self):
        occ = [_occ("A", "E1", "09:00", "09:30"), _occ("C", "E1", "09:15", "09:45")]
        self.assertEqual(T.chevauchements_du_plan(occ), [])


class TestRenfortHorsCalcul(unittest.TestCase):
    def _a(self, tache, employe, debut=600):
        return {"tache": tache, "employe": employe, "debut": debut, "service": 60, "lat": 36.8, "lng": 10.2, "mobile": True,
                "heure_fixe": False, "employe_fixe": False}

    def test_le_renfort_d_un_chef_hors_calcul_a_son_arret_fixe(self):
        # Jamel (chef) est décoché ; Badis, son renfort, est dans le calcul : il est pris à cette heure-là.
        points = [(36.8, 10.18)]
        arrets = [self._a("T1", "BADIS", 540)]
        out = T.arrets_renfort(arrets, {"EQUIPE": ["BADIS"]}, points, hors_calcul=[self._a("EQUIPE", "JAMEL")])
        self.assertEqual([(a["tache"], a["employe"], a["renfort_de"], a["mobile"], a["heure_fixe"], a["employe_fixe"]) for a in out],
                         [("EQUIPE", "BADIS", "JAMEL", False, True, True)])
        self.assertEqual(out[0]["noeud"], len(points) - 1)

    def test_un_technicien_coche_sans_tache_a_lui_recoit_son_arret_de_renfort(self):
        points = [(36.8, 10.18)]
        arrets = [self._a("EQUIPE", "JAMEL")]
        self.assertEqual(T.arrets_renfort(arrets, {"EQUIPE": ["AMINE"]}, list(points)), [])
        out = T.arrets_renfort(arrets, {"EQUIPE": ["AMINE"]}, points, presents={"JAMEL", "AMINE"})
        self.assertEqual([(a["employe"], a["renfort_de"]) for a in out], [("AMINE", "JAMEL")])

    def test_un_renfort_hors_du_calcul_ne_devient_pas_un_vehicule(self):
        self.assertEqual(T.arrets_renfort([self._a("EQUIPE", "JAMEL")], {"EQUIPE": ["SADOK"]}, [(36.8, 10.18)]), [])


class TestCalendriersPortail(unittest.TestCase):
    def test_apercu_des_plages_du_portail_en_lecture_seule(self):
        import frappe
        from customization_app.customize_erpnext.doctype.config_optimisation_tournees.config_optimisation_tournees import horaires_portail

        with patch.object(frappe, "has_permission") as autoriser, patch.object(T, "_employes_rdv", return_value={"A"}), \
                patch.object(T.PL, "fenetres", return_value={"matin": ("09:45", "12:45"), "apres_midi": ("13:55", "17:45")}):
            # La pause commence à la fin de TRAVAIL du matin : 12:45 + 15 min (PL.DEPASSEMENT_FIN, Wassim 12/12/2026).
            self.assertEqual(horaires_portail(), {"debut": "09:15", "premiere": "09:45", "pause": ["13:00", "13:55"],
                                                "fin_visites": "17:45", "employes": ["A"]})
            autoriser.assert_called_once_with(T.CONFIG, "read", throw=True)

    def _lire(self, disponibles, partenaires=(), **reglage):
        import frappe

        def table(doctype, filters, **kwargs):
            self.assertEqual(filters["parent"], "Config Portail RDV")
            if doctype == "Portail RDV Employe":
                return [frappe._dict(employe=e) for e in disponibles]
            self.assertEqual(doctype, "Portail RDV Partenaire")
            return list(partenaires)

        with patch.object(frappe, "db", Mock()) as db, patch.object(frappe, "get_all", side_effect=table):
            db.get_singles_dict.return_value = reglage
            resultat = T._employes_rdv()
            db.get_singles_dict.assert_called_once_with("Config Portail RDV")
            return resultat

    def test_toute_la_liste_plus_dimanche_sans_plafond_ni_partenaire(self):
        liste = self._lire(["A", "B", "C", "D", "B"], partenaires=["P", "D"], nb_employes=2,
                           employe_dimanche="E", employe_defaut="F")
        self.assertEqual(liste, {"A", "B", "C", "E"})

    def test_le_suivant_qui_remplace_les_deux_premiers_est_optimisable(self):
        jour = datetime.date(2027, 3, 17)
        liste = ["A", "B", "C", "D"]
        pris = {(e, jour): {"pris": {"apres_midi"}} for e in ("A", "B", "D")}
        sortants = T.PL._sortants({"nb_employes": 2}, liste, pris, jour, set(), "apres_midi")
        libres = [e for e in sortants if not T.PL._pris(pris.get((e, jour)), "apres_midi")]
        self.assertEqual(libres, ["C"])
        self.assertIn(libres[0], self._lire(liste, nb_employes=2))

    def test_liste_vide_meme_repli_que_le_portail(self):
        self.assertEqual(self._lire([], employe_defaut="A", employe_dimanche="B"), {"A", "B"})
        self.assertEqual(self._lire([], employe_dimanche="B"), {"B"})
        self.assertEqual(self._lire([]), set())


# ───────────────────────────── journées fabriquées ─────────────────────────────

EST, OUEST, NORD = (36.870, 10.300), (36.865, 10.075), (36.905, 10.190)


class _Journee(unittest.TestCase):
    JOUR = "2027-03-17"
    CONFIG = {"equilibre": 1, "pause": (12 * 60 + 30, 13 * 60 + 30), "marge": 10, "rangement": 5}

    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("tournee_invariants")
        self.addCleanup(self._annuler)
        frappe.flags.tournee_sans_reseau = True
        if not (frappe.db.has_column("Tache de travail", "custom_tournee_fixe")
                and frappe.db.has_column("Tache de travail", "custom_employe_fixe")):
            self.skipTest("champs « heure fixe » / « employé fixe » absents")
        if frappe.db.sql("select count(*) from `tabTache de travail` where date(starts_on)=%s and status!='Cancelled'", self.JOUR)[0][0]:
            self.skipTest("le jour d'essai porte déjà des tâches")
        self.emps = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name", order_by="name", limit=4)
        if len(self.emps) < 4:
            self.skipTest("pas quatre employés actifs")
        cfg = {"depot": T.DEPOT_DEFAUT, "departs": {}, "debut": 8 * 60, "premiere": 9 * 60, "fin": 18 * 60,
               "types": list(T.TYPES_MOBILES_DEFAUT), "osrm": T.OSRM_DEFAUT, "equilibre": 0, "exclus": set(),
               "pause": None, "marge": 0, "rangement": 0, "coef": 1.0, "fenetre": 0, "depassement": 0, "horaires": {}, "pointes": [],
               "prevenir": {"sms": 0, "email": 0, "seuil": 15, "plage": 60, "sujet": T.SUJET_EMAIL_DEFAUT,
                            "sms_texte": T.MODELE_SMS_DEFAUT, "email_texte": ""}}
        cfg.update(self.CONFIG)
        self.cfg = cfg
        self._poser(patch.object(T, "config", side_effect=lambda: dict(self.cfg)))
        # Les techniciens du scénario ; aucun rôle réel n'est modifié.
        self.techniciens = set()
        self._poser(patch.object(T, "employes_techniciens", side_effect=lambda employes: {e for e in employes if e in self.techniciens}))
        self.rdv = set(self.emps)
        self.reglage = {}
        self._poser(patch.object(T, "_portail_rdv", side_effect=lambda: (
            self.reglage, [e for e in self.emps if e in self.rdv], set(self.rdv))))
        self.plafonds = {}
        self._poser(patch.object(T.PL, "plafonds_interventions", side_effect=lambda: dict(self.plafonds)))
        self._poser(patch.object(T.PL, "fenetres", return_value={"matin": ("09:30", "12:30"), "apres_midi": ("13:30", "18:15")}))
        self.minute = None                # journée à venir, sauf scénario contraire
        self._poser(patch.object(T, "minute_courante", side_effect=lambda jour, maintenant=None: self.minute))
        self.client = frappe.db.get_value("Customer", {"disabled": 0}, "name")
        self.taches = {}                  # nom → {code, employe, heure, heure_fixe, employe_fixe}

    def _poser(self, p):
        p.start()
        self.addCleanup(p.stop)

    def _annuler(self):
        import frappe
        frappe.flags.tournee_sans_reseau = False
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="tournee_invariants")

    def _tache(self, code, employe, heure, lieu=EST, type_="Entretien", heure_fixe=0, employe_fixe=0, fin=None, **champs):
        import frappe
        doc = frappe.get_doc({"doctype": "Tache de travail", "custom_type_dintervention": type_, "custom_choix_du_staff": employe,
                              "custom_client": self.client if lieu else None, "nom_client": "Client %s" % code,
                              "starts_on": "%s %s:00" % (self.JOUR, heure), "temps": "15 min", "status": "Open",
                              "google_map": "https://maps.google.com/?q=%.4f,%.4f" % lieu if lieu else "",
                              "custom_tournee_fixe": heure_fixe, "custom_employe_fixe": employe_fixe,
                              "subject": "essai invariants %s" % code, **champs})
        if fin:
            doc.ends_on = "%s %s:00" % (self.JOUR, fin)
        doc.flags.ignore_permissions = True
        doc.insert()
        if fin:        # le hook de création pose sa propre durée : la fin voulue est écrite après
            frappe.db.set_value("Tache de travail", doc.name, "ends_on", "%s %s:00" % (self.JOUR, fin), update_modified=False)
        self.taches[doc.name] = {"code": code, "employe": employe, "heure": heure, "heure_fixe": bool(heure_fixe),
                                 "employe_fixe": bool(employe_fixe)}
        return doc.name

    def _absent(self, employe):
        """Un jour de récupération posé au calendrier, comme les vrais : « toute la journée », sans client."""
        return self._tache("RECUP", employe, "08:00", lieu=None, type_="Jour de récupération", **{"toute_la_journée": 1})

    def _proposer(self, employes, fenetre=0):
        return T.proposer(self.JOUR, fenetre=fenetre, employes=[{"employe": e} for e in employes])

    def _arrets(self, p):
        return [a for e in p["employes"] for a in e["apres"]["arrets"]]

    def _invariants(self, p, attendues=None, absents=(), plancher=None, remplacements=()):
        """Ce qui doit tenir dans TOUTE proposition."""
        vues = []
        for e in p["employes"]:
            liste = sorted(e["apres"]["arrets"], key=lambda a: a["debut"])
            for i, a in enumerate(liste):
                for b in liste[i + 1:]:
                    self.assertGreaterEqual(_mn(b["debut"]), _mn(a["debut"]) + a["service"],
                                            "%s : %s %s (%d min) et %s %s se chevauchent" % (e["nom"], a["client"], a["debut"], a["service"], b["client"], b["debut"]))
            for a in liste:
                self.assertEqual(a["employe"], e["employe"])
                if a.get("renfort_de"):
                    continue
                vues.append(a["tache"])
                info = self.taches[a["tache"]]
                if info["heure_fixe"]:
                    self.assertEqual(a["debut"], info["heure"], "heure fixe déplacée : %s" % info["code"])
                if info["employe_fixe"]:
                    self.assertEqual(a["employe"], info["employe"], "employé fixe déplacé : %s" % info["code"])
                if a["deplace"]:
                    self.assertFalse({a["employe"], info["employe"]} & set(absents), "tâche confiée ou retirée à un absent : %s" % info["code"])
                    self.assertIn(info["employe"], self.techniciens)
                    if a["employe"] not in self.techniciens:
                        self.assertIn((a["tache"], a["employe"]), remplacements)
                    self.assertNotEqual(a["employe"], info["employe"])
                else:
                    self.assertEqual(a["employe"], info["employe"])
                if plancher is not None:
                    if a["deplace"] or a["decale"]:
                        self.assertGreaterEqual(_mn(a["debut"]), plancher, "proposée dans le passé : %s" % info["code"])
                        self.assertGreaterEqual(_mn(info["heure"]), plancher, "une tâche déjà commencée a bougé : %s" % info["code"])
                # Les heures écrites sont celles affichées.
                self.assertEqual(a["starts_on"], "%s %s:00" % (self.JOUR, a["debut"]))
        if attendues is not None:
            self.assertEqual(sorted(vues), sorted(attendues), "tâche perdue ou en double")
        self.assertEqual(len(vues), len(set(vues)))
        self.assertTrue(p["applicable"], p.get("non_applicable"))
        self.assertEqual(p["deplacees"] + p["decalees"], sum(1 for a in self._arrets(p) if a["deplace"] or a["decale"]))

    def _plan(self, p):
        return [{"tache": a["tache"], "employe": a["employe"], "starts_on": a["starts_on"], "ends_on": a["ends_on"]}
                for a in self._arrets(p) if a["deplace"] or a["decale"]]

    def _journee_au_hasard(self, employes, graine):
        """Une journée sans chevauchement au départ : par employé, 5 créneaux éparpillés entre l'est, l'ouest et le nord,
        avec des heures fixes, des employés fixes et des épingles complètes."""
        alea = random.Random(graine)
        for i, e in enumerate(employes):
            for k, heure in enumerate(("09:00", "10:15", "11:30", "14:00", "15:30")):
                base = alea.choice((EST, OUEST, NORD))
                lieu = (base[0] + alea.uniform(-0.01, 0.01), base[1] + alea.uniform(-0.015, 0.015))
                tirage = alea.random()
                heure_fixe, employe_fixe = tirage < 0.30, 0.20 < tirage < 0.45
                type_ = "Installation" if k in (1, 3) and alea.random() < 0.4 else alea.choice(("Entretien", "Entretien", "Livraison"))
                self._tache("%d%d" % (i, k), e, heure, lieu, type_, int(heure_fixe), int(employe_fixe))


class TestPerimetrePortail(_Journee):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.hors, self.exclu = self.emps
        self.rdv.remove(self.hors)
        self.cfg["exclus"].add(self.exclu)
        self.techniciens = set(self.emps)

    def test_seuls_les_techniciens_du_portail_non_exclus_sont_proposes_sans_tache(self):
        self.techniciens.remove(self.a)
        ligne, = T.employes_du_jour(self.JOUR)
        self.assertEqual((ligne["employe"], ligne["sans_tache"]), (self.b, True))

    def test_ecran_et_calcul_avec_ou_sans_selection(self):
        self.techniciens.remove(self.a)  # parcours individuel autorisé
        visite = self._tache("A", self.a, "15:00")
        self._tache("H", self.hors, "11:00")
        self._tache("X", self.exclu, "09:00")
        with patch.object(T, "coordonnees_tache", wraps=T.coordonnees_tache) as lire:
            lignes = {e["employe"]: e for e in T.employes_du_jour(self.JOUR)}
            self.assertTrue(lignes[self.hors]["hors_rdv"])
            self.assertFalse(lignes[self.exclu]["hors_rdv"])
            self.assertTrue(lignes[self.exclu]["exclu"])
            self.assertFalse(lignes[self.a]["technicien"])
            self.assertTrue(lignes[self.b]["sans_tache"])
            for e in (self.hors, self.exclu):
                self.assertEqual(lignes[e]["mobiles"], 0)
                self.assertFalse(lignes[e]["liste"][0]["mobile"])
            for p in (T.proposer(self.JOUR), self._proposer([self.a, self.hors, self.exclu])):
                self.assertEqual([e["employe"] for e in p["employes"]], [self.a])
                self._invariants(p, [visite])
            self.assertEqual({appel.args[0].name for appel in lire.call_args_list}, {visite})

    def test_une_selection_devenue_hors_portail_ne_reactive_personne(self):
        self._tache("A", self.a, "09:00")
        with patch.object(T, "matrice") as matrice:
            p = self._proposer([self.hors, self.exclu])
            self.rdv.clear()
            sans_portail = T.proposer(self.JOUR)
        matrice.assert_not_called()
        for r in (p, sans_portail):
            self.assertEqual(r["employes"], [])
            self.assertFalse(r["applicable"])
            self.assertIn("portail RDV", r["message"])

    def test_chef_hors_portail_creneau_du_renfort_bloque_meme_sans_tache_propre(self):
        equipe = self._tache("EQ", self.hors, "10:00", fin="12:00")
        visite = self._tache("A", self.a, "10:15")
        with patch("customization_app.renfort.renforts_des_taches", return_value={equipe: [self.b, self.exclu]}):
            p = self._proposer(self.emps)
        self._invariants(p, [visite])
        self.assertEqual({e["employe"] for e in p["employes"]}, {self.a, self.b})
        renfort, = [a for a in self._arrets(p) if a.get("renfort_de")]
        self.assertEqual((renfort["employe"], renfort["debut"], renfort["fin"], renfort["fixe"]),
                         (self.b, "10:00", "12:00", True))

    def test_application_refuse_origine_cible_ou_decalage_hors_perimetre_sans_ecriture(self):
        import frappe
        premier = self._tache("A", self.a, "09:00")
        second = self._tache("B", self.b, "15:00")
        p = self._proposer([self.a, self.b])
        version = dict(calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        valide = dict(tache=premier, employe=self.a, starts_on=self.JOUR + " 10:00:00")
        # Changement du réglage pendant que le plan est ouvert, sans modifier la journée.
        self.rdv.remove(self.b)
        for nom, cible in ((second, self.b), (second, self.a), (premier, self.b), (premier, self.exclu)):
            plan = [dict(tache=nom, employe=cible, starts_on=self.JOUR + " 14:30:00")]
            if nom == second:
                plan.insert(0, valide)
            with self.subTest(nom=nom, cible=cible), self.assertRaisesRegex(frappe.ValidationError, "hors app RDV"):
                T.appliquer(self.JOUR, plan, fenetre=0, **version)
        self.assertEqual(str(frappe.db.get_value(T.TACHE, premier, "starts_on"))[11:16], "09:00")
        self.assertEqual(str(frappe.db.get_value(T.TACHE, second, "starts_on"))[11:16], "15:00")

    def test_un_plan_force_ne_decale_pas_un_renfort_hors_portail(self):
        import frappe
        nom = self._tache("EQ", self.a, "10:00", renfort=[{"employe": self.hors}])
        instant = frappe.utils.now_datetime()
        version = T._version_journee(T.getdate(self.JOUR), instant)
        with self.assertRaisesRegex(frappe.ValidationError, "tâche d’équipe"):
            T.appliquer(self.JOUR, [dict(tache=nom, starts_on=self.JOUR + " 11:00:00")], fenetre=0,
                        calcule_le=str(instant), version_journee=version)


class TestAtelier(_Journee):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.remplacant, self.chef = self.emps
        self.techniciens = set(self.emps)
        self.plafonds.update({e: 3 for e in self.emps})
        # Des entretiens de 30 min, indépendamment des machines du client du site.
        self._poser(patch("customization_app.duree_tache.calculer", return_value=None))

    def _atelier(self, type_, duree, apprenants):
        import frappe
        from customization_app import formations

        with patch("customization_app.construction_machine.equipe", return_value=(self.chef, [])), \
                patch.object(formations, "getdate", side_effect=lambda d=None: T.getdate(d or self.JOUR)):
            nom = formations.demander(type_, self.JOUR, duree, self.chef, apprenants, sujet="Essai atelier")["tache"]
        heure = str(frappe.db.get_value(T.TACHE, nom, "starts_on"))[11:16]
        self.taches[nom] = dict(code=type_, employe=self.chef, heure=heure, heure_fixe=True, employe_fixe=True)
        return nom

    def _appliquer(self, p, plan):
        return T.appliquer(self.JOUR, plan, fenetre=0, calcule_le=p["calcule_le"], version_journee=p["version_journee"])

    def _deux_premiers(self):
        self.reglage.update(nb_employes=2, mode_plafond=T.PL.MODE_PREMIERS)
        self.techniciens = {self.a, self.b}

    def test_remplacant_sans_role_et_sans_tache_recoit_les_visites_des_deux_formes(self):
        self._deux_premiers()
        self._atelier("Formation", "Après-midi", [self.a, self.b])
        a = self._tache("A", self.a, "14:00", heure_fixe=1)
        b = self._tache("B", self.b, "16:00", heure_fixe=1)
        ligne = next(e for e in T.employes_du_jour(self.JOUR) if e["employe"] == self.remplacant)
        self.assertTrue(ligne["sans_tache"])
        self.assertFalse(ligne["technicien"])
        self.assertEqual(list(ligne["remplacement"]), ["Après-midi"])
        self.assertEqual(len(ligne["remplacement"]["Après-midi"]), 2)
        p = T.proposer(self.JOUR)
        attendus = {(a, self.remplacant), (b, self.remplacant)}
        self._invariants(p, self.taches, remplacements=attendus)
        self.assertNotIn(self.remplacant, p["equilibrage"]["techniciens"])
        plan = self._plan(p)
        self.assertEqual({(x["tache"], x["employe"]) for x in plan}, attendus)
        self.assertCountEqual(self._appliquer(p, plan)["modifiees"], [a, b])

    def test_construction_du_meneur_sans_promesse_le_remplacant_reste_sur_sa_demi_journee(self):
        import frappe
        self._deux_premiers()
        self._tache("ATELIER", self.a, "13:30", lieu=None, type_="Construction", fin="18:15")
        visite = self._tache("A", self.a, "15:00")
        # Le technicien ne peut pas la reprendre le matin, le remplaçant a sa propre visite.
        self._tache("MATIN", self.a, "09:30", lieu=None, type_="Autre", fin="12:45")
        propre = self._tache("PROPRE", self.remplacant, "16:30")
        ligne = next(e for e in T.employes_du_jour(self.JOUR) if e["employe"] == self.remplacant)
        self.assertEqual(ligne["mobiles"], 0)
        p = self._proposer([self.a, self.remplacant])
        self._invariants(p, self.taches, remplacements={(visite, self.remplacant)})
        transfert, = self._plan(p)
        self.assertEqual((transfert["tache"], transfert["employe"]), (visite, self.remplacant))
        self.assertGreaterEqual(transfert["starts_on"][11:16], "13:30")
        self.assertLessEqual(transfert["ends_on"][11:16], "18:15")
        for nom, emp in ((visite, self.remplacant), (propre, self.b), (propre, self.remplacant)):
            with self.subTest(nom=nom, emp=emp), self.assertRaisesRegex(frappe.ValidationError, "remplaçant"):
                self._appliquer(p, [dict(tache=nom, employe=emp, starts_on=self.JOUR + " 10:30:00")])
        self.assertEqual(self._appliquer(p, [transfert])["modifiees"], [visite])

    def test_seules_les_visites_en_conflit_avec_l_atelier_sont_cessibles_au_remplacant(self):
        import frappe
        self._deux_premiers()
        self._tache("FORMATION", self.chef, "14:00", lieu=None, type_="Formation", fin="16:00",
                    renfort=[{"employe": self.a, "apprenant": 1}])
        matin = self._tache("MATIN", self.a, "10:00", heure_fixe=1)
        apres = self._tache("APRES", self.a, "16:00", heure_fixe=1)
        autre = self._tache("B", self.b, "14:00", heure_fixe=1)
        conflit = self._tache("CONFLIT", self.a, "15:00", heure_fixe=1)
        p = self._proposer([self.a, self.b, self.remplacant])
        for nom in (matin, apres, autre):
            with self.subTest(nom=nom), self.assertRaisesRegex(frappe.ValidationError, "remplaçant"):
                self._appliquer(p, [dict(tache=nom, employe=self.remplacant, starts_on=self.JOUR + " 15:00:00")])
        self.assertTrue(all(x["tache"] == conflit for x in self._plan(p) if x["employe"] == self.remplacant))
        plan = [dict(tache=conflit, employe=self.remplacant, starts_on=self.JOUR + " 15:00:00")]
        self.assertEqual(self._appliquer(p, plan)["modifiees"], [conflit])

    def test_plafond_du_remplacant_et_employe_fixe_conflits_signales_sans_bloquer(self):
        import frappe
        self._deux_premiers()
        self._atelier("Formation", "Après-midi", [self.a, self.b])
        self._tache("PROPRE", self.remplacant, "10:30")
        self.plafonds[self.remplacant] = 2
        libres = [self._tache("A", self.a, "14:00", heure_fixe=1), self._tache("B", self.b, "15:30", heure_fixe=1)]
        fixe = self._tache("FIXE", self.a, "17:00", heure_fixe=1, employe_fixe=1)
        p = self._proposer(self.emps)
        self.assertTrue(p["applicable"], p.get("non_applicable"))
        self.assertTrue(any("chevauchent déjà" in m for m in p["avertissements"]))
        ligne = next(e for e in p["employes"] if e["employe"] == self.remplacant)
        self.assertEqual((ligne["visites"], ligne["visites_apres"]), (1, 2))
        transfert, = self._plan(p)
        self.assertIn(transfert["tache"], libres)
        self.assertEqual(transfert["employe"], self.remplacant)
        self.assertFalse(next(x for x in self._arrets(p) if x["tache"] == fixe)["deplace"])
        self.plafonds[self.remplacant] = 1
        with self.assertRaisesRegex(frappe.ValidationError, "plafond"):
            self._appliquer(p, [transfert])

    def test_absence_du_remplacant_et_rang_relu_a_l_application(self):
        import frappe
        self._deux_premiers()
        self._tache("ATELIER", self.a, "09:30", lieu=None, type_="Construction", fin="12:30")
        self._tache("A", self.a, "10:30", heure_fixe=1)
        self._absent(self.remplacant)
        p = self._proposer([self.a, self.remplacant, self.chef])
        transfert, = self._plan(p)
        self.assertEqual(transfert["employe"], self.chef)
        with self.assertRaisesRegex(frappe.ValidationError, "absent"):
            self._appliquer(p, [dict(transfert, employe=self.remplacant)])
        with patch.object(T.PL, "_jours_conges", return_value={(self.chef, T.getdate(self.JOUR))}):
            with self.assertRaisesRegex(frappe.ValidationError, "absent"):
                self._appliquer(p, [transfert])
        self.reglage["nb_employes"] = 1
        with self.assertRaisesRegex(frappe.ValidationError, "remplaçant"):
            self._appliquer(p, [transfert])

    def test_formation_deplacee_ou_annulee_pas_de_transfert_residuel(self):
        import frappe
        self._deux_premiers()
        nom = self._atelier("Formation", "Après-midi", [self.a, self.b])
        visite = self._tache("A", self.a, "14:00", heure_fixe=1)
        p = self._proposer(self.emps)
        transfert, = self._plan(p)
        frappe.db.set_value(T.TACHE, nom, {"starts_on": self.JOUR + " 16:00:00", "ends_on": self.JOUR + " 18:00:00"})
        with self.assertRaisesRegex(frappe.ValidationError, "journée a changé"):
            self._appliquer(p, [transfert])
        frappe.db.set_value(T.TACHE, nom, "status", "Cancelled")
        lignes = T.employes_du_jour(self.JOUR)
        self.assertNotIn(self.remplacant, {e["employe"] for e in lignes})
        with self.assertRaisesRegex(frappe.ValidationError, "remplaçant"):
            self._appliquer(self._proposer(self.emps), [transfert])
        self.assertEqual(frappe.db.get_value(T.TACHE, visite, "custom_choix_du_staff"), self.a)

    def test_remplacant_jour_entier_heures_courtes_et_selection_respectee(self):
        self._deux_premiers()
        self._tache("ATELIER", self.chef, "10:00", type_="Construction", lieu=None, fin="12:00",
                    toute_la_journée=1, renfort=[{"employe": self.a, "apprenant": 1}])
        visite = self._tache("PM", self.a, "15:00", heure_fixe=1)
        sans = self._proposer([self.a])
        self.assertNotIn(self.remplacant, {e["employe"] for e in sans["employes"]})
        self.assertEqual(self._plan(sans), [])
        avec = self._proposer([self.a, self.remplacant])
        e = next(e for e in avec["employes"] if e["employe"] == self.remplacant)
        self.assertEqual(set(e["remplacement"]), {"Matin", "Après-midi"})
        self.assertEqual([(t["tache"], t["employe"]) for t in self._plan(avec)], [(visite, self.remplacant)])
        self.assertEqual(self._appliquer(avec, self._plan(avec))["modifiees"], [visite])

    def test_le_rang_ne_change_pas_quand_un_employe_est_exclu_ou_decoche(self):
        self._deux_premiers()
        self._tache("ATELIER", self.a, "10:00", type_="Formation", lieu=None, fin="12:00")
        self._tache("AM", self.a, "11:00", heure_fixe=1)
        self.cfg["exclus"].add(self.remplacant)
        lignes = T.employes_du_jour(self.JOUR)
        self.assertFalse(any(e["remplacement"] for e in lignes))
        p = self._proposer([self.a, self.remplacant, self.chef])
        self.assertEqual(self._plan(p), [])

    def test_remplacant_du_matin_pas_de_bascule_a_la_reprise_apres_recalage(self):
        from customization_app import tournee_google
        self._deux_premiers()
        self._atelier("Formation", "Matin", [self.a, self.b])
        visite = self._tache("AM", self.a, "10:00")
        recaler = tournee_google.recaler_proposition
        passages = []

        def trajet_allonge(employes, *args, **kwargs):
            for e in employes:
                if e["employe"] == self.remplacant and e["apres"]["arrets"]:
                    a, = e["apres"]["arrets"]
                    passages.append(a["fenetre"])
                    a["debut_min"] = _mn("13:30")
            return recaler(employes, *args, **kwargs)

        with patch.object(tournee_google, "recaler_proposition", side_effect=trajet_allonge):
            p = self._proposer([self.a, self.b, self.remplacant], fenetre=180)
        self.assertEqual(passages, [(_mn("09:30"), _mn("12:15"))])
        self.assertIn(visite, {a["tache"] for a in p["non_places"]})
        self.assertEqual(self._plan(p), [])
        self.assertTrue(p["applicable"], p.get("non_applicable"))

    def test_formation_meneur_et_renforts_cedent_au_remplacant(self):
        import frappe
        visite_chef = self._tache("CHEF", self.chef, "14:30", heure_fixe=1)
        visite_a = self._tache("A", self.a, "16:00", heure_fixe=1)
        self._tache("RDV", self.remplacant, "17:15", heure_fixe=1, employe_fixe=1)
        seance = self._atelier("Formation", "Après-midi", [self.a, self.b])
        lignes = {e["employe"]: e for e in T.employes_du_jour(self.JOUR)}
        for e, n in ((self.a, 1), (self.b, 0), (self.chef, 1)):
            self.assertEqual(lignes[e]["visites"], n)
            bloc, = [t for t in lignes[e]["liste"] if t["tache"] == seance]
            self.assertFalse(bloc["mobile"])
        p = self._proposer(self.emps)
        self._invariants(p, self.taches)
        blocs = [a for a in self._arrets(p) if a["tache"] == seance]
        self.assertCountEqual([a["employe"] for a in blocs], [self.a, self.b, self.chef])
        for bloc in blocs:
            self.assertEqual((bloc["debut"], bloc["fin"], bloc["fixe"]), ("13:30", "18:15", True))
        plan = self._plan(p)
        self.assertEqual({a["tache"]: a["employe"] for a in plan},
                         {visite_chef: self.remplacant, visite_a: self.remplacant})
        for e in (self.chef, self.a, self.b):
            with self.subTest(cible=e), self.assertRaisesRegex(frappe.ValidationError, "chevaucher"):
                visite = visite_chef if e == self.a else visite_a
                self._appliquer(p, [dict(tache=visite, employe=e, starts_on=self.JOUR + " 15:00:00")])
        self.assertCountEqual(self._appliquer(p, plan)["modifiees"], [visite_chef, visite_a])
        self.assertEqual({e["employe"]: e["visites"] for e in T.employes_du_jour(self.JOUR)},
                         {self.chef: 0, self.a: 0, self.b: 0, self.remplacant: 3})

    def test_construction_du_matin_chef_hors_rdv_renfort_disponible_apres(self):
        self.rdv.remove(self.chef)
        seance = self._atelier("Construction", "Matin", [self.a])
        matin = self._tache("AM", self.a, "10:30", heure_fixe=1)
        soir = self._tache("PM", self.remplacant, "15:00", heure_fixe=1)
        self.cfg["horaires"][self.remplacant] = (540, 780)
        p = self._proposer([self.a, self.remplacant])
        self._invariants(p, [matin, soir])
        bloc, = [a for a in self._arrets(p) if a["tache"] == seance]
        self.assertEqual((bloc["employe"], bloc["debut"], bloc["fin"], bloc["fixe"]), (self.a, "09:30", "12:30", True))
        self.assertEqual({a["tache"]: a["employe"] for a in self._plan(p)}, {matin: self.remplacant, soir: self.a})
        self.assertEqual(next(e for e in p["employes"] if e["employe"] == self.a)["visites"], 1)

    def test_journee_entiere_peut_ceder_sans_recevoir(self):
        import frappe
        self._atelier("Formation", "Journée entière", [self.a, self.b])
        jour = T.getdate(self.JOUR)
        # Le portail de réservation continue à les remplacer toute la journée.
        self.assertEqual(T.PL.absents(self.emps, jour, jour), {(e, jour) for e in (self.a, self.b, self.chef)})
        matin = self._tache("AM", self.a, "10:30", heure_fixe=1)
        soir = self._tache("PM", self.chef, "15:00", heure_fixe=1)
        autre = self._tache("AUTRE", self.remplacant, "17:00", heure_fixe=1)
        p = self._proposer(self.emps)
        self._invariants(p, self.taches)
        self.assertEqual({e["employe"] for e in p["employes"] if e["atelier_jour_entier"]}, {self.a, self.b, self.chef})
        self.assertFalse(p["equilibrage"]["actif"])
        plan = self._plan(p)
        self.assertEqual({a["tache"]: a["employe"] for a in plan}, {matin: self.remplacant, soir: self.remplacant})
        for e in (self.chef, self.a, self.b):
            with self.subTest(cible=e), self.assertRaises(frappe.ValidationError):
                self._appliquer(p, [dict(tache=autre, employe=e, starts_on=self.JOUR + " 17:00:00")])
        self.assertCountEqual(self._appliquer(p, plan)["modifiees"], [matin, soir])

    def test_jour_entier_prime_sur_les_heures_saisies_meme_a_l_application(self):
        import frappe
        self._tache("ATELIER", self.chef, "10:00", type_="Construction", lieu=None, fin="12:00",
                    toute_la_journée=1, renfort=[{"employe": self.a, "apprenant": 1}])
        visite = self._tache("PM", self.a, "15:00")
        p = self._proposer([self.chef, self.a, self.remplacant])
        self._invariants(p, self.taches)
        self.assertEqual([(t["tache"], t["employe"]) for t in self._plan(p)], [(visite, self.remplacant)])
        for cible in (self.chef, self.a):
            with self.subTest(cible=cible), self.assertRaisesRegex(frappe.ValidationError, "formation ou de construction"):
                self._appliquer(p, [dict(tache=visite, employe=cible, starts_on=self.JOUR + " 16:00:00")])

    def test_journee_entiere_ne_masque_ni_recuperation_ni_conge_approuve(self):
        self._atelier("Construction", "Journée entière", [self.a, self.b])
        self._absent(self.a)
        self._tache("A", self.a, "10:30")
        self._tache("B", self.b, "14:00")
        with patch.object(T.PL, "_jours_conges", return_value={(self.b, T.getdate(self.JOUR))}):
            lignes = {e["employe"]: e for e in T.employes_du_jour(self.JOUR)}
        self.assertTrue(lignes[self.a]["absent"])
        self.assertTrue(lignes[self.b]["absent"])
        self.assertFalse(lignes[self.chef]["absent"])

    def test_sans_remplacant_le_conflit_existant_est_signale_sans_nouveau_deplacement(self):
        self._atelier("Formation", "Journée entière", [self.a])
        self._tache("AM", self.a, "10:30")
        p = self._proposer([self.a, self.chef])
        self.assertEqual(self._plan(p), [])
        self.assertTrue(any("Formation" in m and "chevauchent déjà" in m for m in p["avertissements"]))

    def test_prospection_reserve_le_creneau_sans_visite_ni_remplacant(self):
        import frappe
        self.cfg["types"].append("Prospection")
        # Simuler aussi un ancien bloc qui aurait gardé un secteur par erreur.
        nom = self._tache("PROSP", self.a, "10:00", type_="Autre", lieu=None, fin="11:15", secteur="Secteur 1")
        frappe.db.set_value(T.TACHE, nom, "custom_type_dintervention", "Prospection", update_modified=False)
        jour = T.getdate(self.JOUR)
        occupation = T.PL._taches_periode([self.a], jour, jour)[self.a, jour]
        self.assertEqual([(a.strftime("%H:%M"), b.strftime("%H:%M")) for a, b in occupation["matin"]],
                         [("10:00", "11:15")])
        self.assertFalse(occupation.get("visites") or occupation["pris"] or occupation["sorti"])
        self._tache("PM", self.a, "15:00")
        p = self._proposer([self.a, self.b])
        self._invariants(p, self.taches)
        bloc, = [a for a in self._arrets(p) if a["tache"] == nom]
        self.assertEqual((bloc["fixe"], bloc["employe"], bloc["debut"]), (True, self.a, "10:00"))
        with self.assertRaisesRegex(frappe.ValidationError, "garder"):
            self._appliquer(p, [dict(tache=nom, employe=self.b, starts_on=self.JOUR + " 16:00:00")])

    def test_atelier_sans_renfort_meme_avec_position_et_type_regle_mobile(self):
        import frappe
        self.cfg["types"].extend(T.PL.TYPES_APPRENTISSAGE)
        for type_, heure in (("Formation", "10:00"), ("Construction", "14:00")):
            self._tache(type_, self.chef, heure, type_=type_)
        ligne = next(e for e in T.employes_du_jour(self.JOUR) if e["employe"] == self.chef)
        self.assertEqual((ligne["mobiles"], ligne["visites"]), (0, 0))
        p = self._proposer(self.emps)
        self._invariants(p, self.taches)
        self.assertTrue(all(a["fixe"] for a in self._arrets(p)))
        for nom in self.taches:
            for cible in (self.chef, self.a):
                with self.subTest(tache=nom, cible=cible), self.assertRaisesRegex(frappe.ValidationError, "garder"):
                    self._appliquer(p, [dict(tache=nom, employe=cible, starts_on=self.JOUR + " 16:00:00")])


class TestPlafondsInterventions(_Journee):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.chef, self.exclu = self.emps
        self.techniciens = set(self.emps)
        self.rdv.remove(self.chef)
        self.cfg["exclus"].add(self.exclu)
        # A part seulement à 13 h 30. B peut prendre ses deux visites du matin,
        # sauf si le plafond s'y oppose. Son renfort compte même si le chef est hors portail.
        self.cfg["horaires"][self.a] = (810, 1095)
        self.matin = [self._tache(code, self.a, heure, heure_fixe=1)
                      for code, heure in (("A1", "10:00"), ("A2", "11:00"))]
        self.fixe = self._tache("B", self.b, "14:00", heure_fixe=1, employe_fixe=1)
        self._tache("EQ", self.chef, "16:00", renfort=[{"employe": self.b}])
        self.stock = self._tache("STOCK", self.b, "17:00", lieu=None, type_="Autre", fin="17:30")
        self._tache("X", self.exclu, "10:00")
        self.plafonds.update({self.chef: 1, self.exclu: 1})

    def _calcul(self):
        p = self._proposer([self.a, self.b])
        self._invariants(p, self.matin + [self.fixe, self.stock])
        return p, next(e for e in p["employes"] if e["employe"] == self.b)

    def test_compte_du_portail_renfort_et_fixe_sans_stock_ni_annulation(self):
        import frappe
        annulee = self._tache("ANN", self.b, "15:00")
        frappe.db.set_value(T.TACHE, annulee, "status", "Cancelled", update_modified=False)
        self.plafonds[self.b] = 2
        lignes = {e["employe"]: e for e in T.employes_du_jour(self.JOUR)}
        self.assertEqual((lignes[self.b]["visites"], lignes[self.b]["plafond_interventions"]), (2, 2))
        for e in (self.a, self.chef, self.exclu):
            self.assertNotIn("plafond_interventions", lignes[e])
        p, b = self._calcul()
        self.assertEqual((b["visites"], b["visites_apres"], p["deplacees"]), (2, 2, 0))
        self.assertTrue(any("plafond" in m and "transfert" in m for m in p["avertissements"]))

    def test_une_seule_place_sur_toutes_les_passes_et_application(self):
        self.plafonds.update({self.a: 1, self.b: 3})
        p, b = self._calcul()
        a = next(e for e in p["employes"] if e["employe"] == self.a)
        self.assertEqual((a["visites"], a["visites_apres"]), (2, 1))
        self.assertEqual((b["visites"], b["visites_apres"], p["deplacees"]), (2, 3, 1))
        self.assertEqual(sum(x["deplace"] for x in b["apres"]["arrets"]), 1)
        r = T.appliquer(self.JOUR, self._plan(p), fenetre=0, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        self.assertEqual(len(r["modifiees"]), 1)
        visites = {e["employe"]: e["visites"] for e in T.employes_du_jour(self.JOUR) if "visites" in e}
        self.assertEqual(visites, {self.a: 1, self.b: 3})

    def test_au_dessus_peut_ceder_sans_jamais_recevoir_en_retour(self):
        import frappe
        self.plafonds[self.a] = 1
        # B cherche aussi à céder une visite, en conflit avec son épingle de 14 h.
        retour = self._tache("B2", self.b, "14:00", heure_fixe=1)
        # À 16 h, même conflit avec son renfort pour une tâche mobile hors décompte.
        self._tache("B3", self.b, "16:00", type_="Visite", heure_fixe=1, fin="16:30")
        p = self._proposer([self.a, self.b])
        b = next(e for e in p["employes"] if e["employe"] == self.b)
        self.assertTrue(p["applicable"], p["non_applicable"])
        a = next(e for e in p["employes"] if e["employe"] == self.a)
        self.assertTrue(a["equilibrage_charge"])
        self.assertEqual((a["visites_apres"], p["deplacees"]), (0, 2))
        self.assertSetEqual({x["tache"] for x in b["apres"]["arrets"] if x["deplace"]}, set(self.matin))
        avertissements = " ".join(p["avertissements"])
        self.assertIn("dépasse déjà son plafond", avertissements)
        self.assertIn("ramène son total à 0", avertissements)
        self.assertNotIn("plafond_interventions", b)
        # Même si A finirait à 1 / 1, les deux cessions ne lui ouvrent pas de place.
        plan = self._plan(p) + [dict(tache=retour, employe=self.a, starts_on=self.JOUR + " 14:00:00")]
        with self.assertRaisesRegex(frappe.ValidationError, "plafond"):
            T.appliquer(self.JOUR, plan, fenetre=0, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        for nom in self.matin:
            self.assertEqual(frappe.db.get_value(T.TACHE, nom, "custom_choix_du_staff"), self.a)

    def test_au_dessus_sans_place_ailleurs_garde_ses_visites(self):
        self.plafonds.update({self.a: 1, self.b: 2})
        p, b = self._calcul()
        a = next(e for e in p["employes"] if e["employe"] == self.a)
        self.assertEqual((a["visites_apres"], b["visites_apres"], p["deplacees"]), (2, 2, 0))
        self.assertSetEqual({x["tache"] for x in a["apres"]["arrets"]}, set(self.matin))
        self.assertIn("dépasse déjà son plafond", " ".join(p["avertissements"]))

    def test_repli_rend_les_visites_au_donneur_meme_au_dessus_du_plafond(self):
        from customization_app import tournee_google
        self.plafonds.update({self.a: 1, self.b: 4})
        recaler = tournee_google.recaler_proposition
        rendues = set()

        def simuler_retard(employes, *args, **kwargs):
            bilan = recaler(employes, *args, **kwargs)
            for e in employes:
                for arret in e["apres"]["arrets"]:
                    if arret["deplace"]:
                        rendues.add(arret["tache"])
                        arret["hors_fenetre"] = True
            return bilan

        with patch.object(tournee_google, "recaler_proposition", simuler_retard):
            p, b = self._calcul()
        self.assertSetEqual(rendues, set(self.matin))
        a = next(e for e in p["employes"] if e["employe"] == self.a)
        self.assertEqual((a["visites_apres"], b["visites_apres"], self._plan(p)), (2, 2, []))
        self.assertIn("Aucune visite n’est cédée ni reçue", " ".join(p["avertissements"]))

    def test_plafond_abaisse_apres_proposition_refus_avant_toute_ecriture(self):
        import frappe
        p, b = self._calcul()
        self.assertNotIn("plafond_interventions", b)
        self.assertEqual(p["deplacees"], 2)
        self.assertFalse(any("plafond" in m for m in p["avertissements"]))
        # La première ligne tient, la deuxième non. Aucune écriture, même partielle.
        for plafond in (3, 1):
            self.plafonds = {self.b: plafond}
            with self.subTest(plafond=plafond), self.assertRaisesRegex(frappe.ValidationError, "plafond"):
                T.appliquer(self.JOUR, self._plan(p), fenetre=0, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
            for nom in self.matin:
                self.assertEqual(frappe.db.get_value(T.TACHE, nom, "custom_choix_du_staff"), self.a)
        # Une baisse chez le donneur ne doit pas interdire ses deux cessions.
        self.plafonds = {self.a: 1}
        r = T.appliquer(self.JOUR, self._plan(p), fenetre=0, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        self.assertCountEqual(r["modifiees"], self.matin)


class TestPlagesPortail(_Journee):
    PLAGES = {"matin": ("10:00", "13:00"), "apres_midi": ("14:00", "18:00")}

    def test_plages_initiales_horaire_propre_et_hors_portail(self):
        a, b, hors = self.emps[:3]
        self.rdv.remove(hors)
        self.cfg["horaires"][b] = (570, 1080)
        for e in (a, b, hors):
            self._tache(e, e, "11:00", T.DEPOT_DEFAUT)
        lignes = {e["employe"]: e for e in T.employes_du_jour(self.JOUR)}
        self.assertEqual((lignes[a]["debut"], lignes[a]["fin"], lignes[a]["fin_visites"]), ("09:00", "", "18:15"))
        self.assertEqual((lignes[b]["debut"], lignes[b]["fin"]), ("09:30", "18:00"))
        self.assertIn("18:15", lignes[b]["alerte_horaire"])
        self.assertEqual((lignes[hors]["debut"], lignes[hors]["fin"]), ("08:00", "18:00"))
        p = self._proposer([a, b, hors])
        self.assertEqual((p["premiere"], p["pause"], p["fin_visites"]), ("09:30", ["12:45", "13:30"], "18:15"))   # matin + 15 min
        self.assertEqual([e["journee"] for e in p["employes"]], [["09:00", "18:20"], ["09:30", "18:00"]])
        self.assertTrue(any("18:00" in m and "18:15" in m for m in p["avertissements"]))
        self.assertEqual(self.cfg["horaires"][b], (570, 1080))
        self.assertEqual([a["debut"] for a in self._arrets(p)], ["09:30", "09:40"])

    def test_plages_envisagees_pause_fin_et_retour_calcule(self):
        self._poser(patch.object(T.PL, "fenetres", return_value=self.PLAGES))
        a, b, c = self.emps[:3]
        self._tache("TOT", a, "09:30", T.DEPOT_DEFAUT)
        self._tache("MIDI", b, "13:15", EST, "Réparation", fin="14:30", dans_local="Non")
        self._tache("SOIR", c, "17:30", EST, fin="18:00")
        p = self._proposer([a, b, c], 45)
        self._invariants(p, list(self.taches))
        self.assertEqual((p["premiere"], p["pause"], p["fin_visites"]), ("10:00", ["13:15", "14:00"], "18:00"))   # matin + 15 min
        tot, midi, soir = self._arrets(p)
        self.assertEqual((tot["debut"], midi["debut"], midi["service"]), ("10:00", "14:00", 75))
        self.assertEqual(soir["fenetre"][1], _mn("17:30"))
        self.assertEqual(p["non_places"], [])
        for e in p["employes"]:
            h = e["horaires"]
            fin = T._hm(_mn("18:00") + 5 + h["retour_trajet"])
            self.assertEqual(e["journee"], ["09:30", fin])
            self.assertEqual(h["fin_journee"], fin)
            self.assertFalse(h["depasse"])
        self.assertGreater(p["journee"][1], "18:05")

    def test_plages_jointives_du_dev_seule_la_promesse_interdit_de_franchir_13h(self):
        import frappe
        self._poser(patch.object(T.PL, "fenetres", return_value={"matin": ("10:00", "13:00"), "apres_midi": ("13:00", "18:00")}))
        a, b = self.emps[:2]
        libre = self._tache("LIBRE", a, "12:45", fin="13:15")
        promis = self._tache("MATIN", b, "12:30", fin="13:00")
        if frappe.db.has_column(T.TACHE, T.PROMESSE):
            frappe.db.set_value(T.TACHE, promis, T.PROMESSE, "Matin")
        else:
            self._poser(patch.object(T, "_promesse", side_effect=lambda t: (600, 780) if t.name == promis else None))
        p = self._proposer([a, b], 5)
        self._invariants(p, [libre, promis])
        self.assertIsNone(p["pause"])
        self.assertEqual(p["non_places"], [])
        visites = {a["tache"]: a for a in self._arrets(p)}
        self.assertEqual((visites[libre]["debut"], visites[libre]["fin"]), ("12:40", "13:10"))
        # Promesse « Matin » : fin de TRAVAIL à 13:15 (PL.DEPASSEMENT_FIN), jamais au-delà.
        self.assertLessEqual(visites[promis]["fin"], "13:15")
        self.assertEqual(visites[promis]["fenetre"], (600, 765))
        r = T.appliquer(self.JOUR, self._plan(p), fenetre=5, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        self.assertIn(libre, r["modifiees"])

    def test_epingle_hors_plages_reste_chez_son_employe(self):
        a, b = self.emps[:2]
        self.techniciens = {a, b}
        fixe = self._tache("FIXE", a, "12:30", heure_fixe=1, fin="13:00")      # au-delà de 12:30 + 15 min
        visite = self._tache("VISITE", b, "16:00")
        ligne = next(e for e in T.employes_du_jour(self.JOUR) if e["employe"] == a)
        self.assertEqual(ligne["mobiles"], 0)
        self.assertIn("hors des plages", ligne["liste"][0]["motif"])
        p = self._proposer([a, b])
        self._invariants(p, [fixe, visite])
        self.assertEqual([x["tache"] for x in self._plan(p)], [visite])

    def test_une_installation_inatteignable_sur_neuf_seule_non_placee(self):
        a, b, c = self.emps[:3]
        self.techniciens = {a, b}
        self.cfg["departs"][c] = OUEST
        loin = self._tache("LOIN", c, "09:00", (35.8, 10.1), "Installation", fin="10:15")
        for e, lieu in ((a, EST), (b, OUEST)):
            for h in ("10:00", "11:15", "14:15", "16:00"):
                self._tache(e + h, e, h, lieu)
        for propre in (True, False):
            with self.subTest(horaire_memorise=propre):
                choix = {"employe": c, "depart": "domicile"}
                if propre:
                    self.cfg["horaires"][c] = (570, 1080)
                else:
                    self.cfg["horaires"].clear()
                    choix["debut"] = "09:30"
                p = T.proposer(self.JOUR, fenetre=120, employes=[{"employe": a}, {"employe": b}, choix])
                self._invariants(p, list(self.taches))
                self.assertEqual([a["tache"] for a in p["non_places"]], [loin])
                visite, = [a for a in self._arrets(p) if a["tache"] == loin]
                self.assertEqual((visite["debut"], visite["employe"], visite["non_place"]), ("09:00", c, True))
                self.assertGreater(visite["retard"], 0)
                self.assertGreater(len(self._plan(p)), 0)

    def test_portail_modifie_avant_application_sans_promesse_ni_ecriture_partielle(self):
        import frappe
        a, b = self.emps[:2]
        premier = self._tache("A", a, "11:00", fin="11:30")
        second = self._tache("B", b, "16:00", fin="16:30")
        p = self._proposer([a, b])
        self._poser(patch.object(T.PL, "fenetres", return_value=self.PLAGES))
        for heure in ("09:55", "12:50", "13:30", "17:30:01"):      # 12:50–13:20 dépasse la fin de travail 13:15
            plan = [dict(tache=premier, starts_on=self.JOUR + " 10:00"),
                    dict(tache=second, starts_on=self.JOUR + " " + heure)]
            with self.subTest(heure=heure), self.assertRaisesRegex(frappe.ValidationError, "plages du portail RDV"):
                T.appliquer(self.JOUR, plan, fenetre=0, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
            self.assertEqual(str(frappe.db.get_value(T.TACHE, premier, "starts_on"))[11:16], "11:00")


class TestProtectionJournee(_Journee):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.emps[:2]
        self.techniciens = {self.a, self.b}

    def _version(self):
        import frappe
        instant = frappe.utils.now_datetime()
        return dict(calcule_le=str(instant), version_journee=T._version_journee(T.getdate(self.JOUR), instant))

    def _ligne(self, nom, heure="11:30"):
        # L'heure de fin de l'écran n'a aucune autorité, y compris si elle est trop courte.
        return {"tache": nom, "employe": self.a, "starts_on": self.JOUR + " " + heure + ":00",
                "ends_on": self.JOUR + " " + heure + ":01"}

    def test_promesse_apres_midi_avec_ou_sans_limite(self):
        import frappe
        from customization_app import portail_rdv_planning as PL
        nom = self._tache("A", self.a, "13:30", fin="14:00")
        # Avant la migration, simuler uniquement la lecture du champ.
        if frappe.db.has_column(T.TACHE, T.PROMESSE):
            frappe.db.set_value(T.TACHE, nom, T.PROMESSE, "Après-midi")
        else:
            promesse = T._promesse
            self._poser(patch.object(T, "_promesse", side_effect=lambda t: promesse({T.PROMESSE: "Après-midi"})))
        self._poser(patch.object(PL, "fenetres", return_value=PL.FENETRES_DEFAUT))
        for limite in (120, 0):
            with self.subTest(limite=limite):
                p = self._proposer([self.a], limite)
                self._invariants(p, [nom])
                arret, = self._arrets(p)
                self.assertGreaterEqual(arret["debut"], "13:30")
                self.assertLessEqual(arret["fin"], "17:30")
                with self.assertRaisesRegex(frappe.ValidationError, "demi-journée promise"):
                    T.appliquer(self.JOUR, [self._ligne(nom)], fenetre=limite,
                                calcule_le=p["calcule_le"], version_journee=p["version_journee"])

    def test_promesse_deja_depassee_ne_bloque_pas_les_autres_deplacements(self):
        import frappe
        tard = self._tache("TARD", self.a, "17:30", fin="18:30")
        tot = self._tache("TOT", self.b, "13:15", fin="13:45")
        libre = self._tache("LIBRE", self.a, "15:30", fin="16:00", employe_fixe=1)
        fenetres = dict(T.PL.FENETRES_DEFAUT, apres_midi=("13:30:00", "18:15:00"))
        self._poser(patch.object(T.PL, "fenetres", return_value=fenetres))
        if frappe.db.has_column(T.TACHE, T.PROMESSE):
            for nom in (tard, tot):
                frappe.db.set_value(T.TACHE, nom, T.PROMESSE, "Après-midi")
        else:
            self._poser(patch.object(T, "_promesse", side_effect=lambda t: (810, 1095) if t.name in (tard, tot) else None))

        ecran = {e["employe"]: e for e in T.employes_du_jour(self.JOUR)}
        self.assertEqual((ecran[self.a]["mobiles"], ecran[self.b]["mobiles"]), (1, 0))
        self.assertIn("promise déjà dépassée", ecran[self.b]["liste"][0]["motif"])

        # Le solveur ne doit pas tenter de corriger les deux visites, même en heures libres.
        sans_limite = self._proposer([self.a, self.b])
        self._invariants(sans_limite, [tard, tot, libre])
        self.assertEqual([x["tache"] for x in self._plan(sans_limite)], [libre])

        # Avec ± 10 min, aucune des deux ne pourrait rentrer dans la promesse.
        p = self._proposer([self.a, self.b], 10)
        self._invariants(p, [tard, tot, libre])
        arrets = {a["tache"]: a for a in self._arrets(p)}
        for nom, emp, debut, fin in ((tard, self.a, "17:30", "18:30"), (tot, self.b, "13:15", "13:45")):
            a = arrets[nom]
            self.assertEqual((a["employe"], a["debut"], a["fin"]), (emp, debut, fin))
            self.assertTrue(a["fixe"])
            self.assertFalse(a["mobile"])
            self.assertTrue(any((a["client"] or nom) in m and "dépasse déjà" in m for m in p["avertissements"]))
        self.assertEqual([x["tache"] for x in self._plan(p)], [libre])
        self.assertTrue(arrets[libre]["decale"])
        self.assertEqual(len([m for m in p["avertissements"] if "dépasse déjà" in m]), 2)
        # Même si l'écran renvoie toutes les lignes, seule la visite décalée est écrite.
        r = T.appliquer(self.JOUR, list(arrets.values()), fenetre=10,
                        calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        self.assertEqual(r["modifiees"], [libre])

    def test_promesse_deja_depassee_interdit_de_forcer_le_deplacement(self):
        import frappe
        nom = self._tache("TARD", self.a, "17:30", fin="18:30")
        doc = frappe.get_doc(T.TACHE, nom)
        with patch.object(T, "_promesse", return_value=(810, 1095)):
            for ligne in (self._ligne(nom, "16:30"), dict(self._ligne(nom, "17:30"), employe=self.b)):
                with self.assertRaisesRegex(frappe.ValidationError, "demi-journée promise"):
                    T._ligne_application(doc, ligne, T.getdate(self.JOUR), 0, None)

    def test_fenetre_vide_apres_arrondi_figee_avant_le_solveur(self):
        # 10:02 ± 1 minute ne contient aucun multiple de cinq minutes.
        nom = self._tache("A", self.a, "10:02", fin="10:32")
        with patch.object(T, "resoudre", wraps=T.resoudre) as solveur:
            p = self._proposer([self.a, self.b], 1)
        self.assertTrue(solveur.called)
        for appel in solveur.call_args_list:
            noeud, = appel.args[1]
            self.assertEqual(noeud["fenetre"], (_mn("10:02"), _mn("10:02")))
            self.assertEqual(p["employes"][noeud["vehicule"]]["employe"], self.a)
        self._invariants(p, [nom])
        self.assertTrue(self._arrets(p)[0]["fixe"])
        self.assertEqual(self._plan(p), [])

    def test_duree_machine_transfert_et_fin_de_promesse_reglable(self):
        import frappe
        from customization_app import portail_rdv_planning as PL
        self._poser(patch.object(PL, "fenetres", return_value=dict(PL.FENETRES_DEFAUT, matin=("09:15:00", "12:15:00"))))
        nom = self._tache("A", self.b, "09:30", type_="Installation", fin="10:00")
        if frappe.db.has_column(T.TACHE, T.PROMESSE):
            frappe.db.set_value(T.TACHE, nom, T.PROMESSE, "Matin")
        else:
            self._poser(patch.object(T, "_promesse", return_value=(555, 735)))
        version = self._version()
        for heure in ("09:10", "12:05"):        # 12:05–12:35 dépasse la fin de travail 12:15 + 15 min
            with self.assertRaisesRegex(frappe.ValidationError, "demi-journée promise"):
                T.appliquer(self.JOUR, [self._ligne(nom, heure)], fenetre=0, **version)
        T.appliquer(self.JOUR, [self._ligne(nom, "11:45")], fenetre=0, **version)
        doc = frappe.get_doc(T.TACHE, nom)
        self.assertEqual((doc.custom_choix_du_staff, str(doc.ends_on)[11:16]), (self.a, "12:15"))
        self.assertEqual(doc.ends_on - doc.starts_on, datetime.timedelta(minutes=30))
        if frappe.db.has_column(T.TACHE, T.PROMESSE):
            self.assertEqual(doc.get(T.PROMESSE), "Matin")

    def test_entretien_machine_de_trente_minutes_deplace(self):
        import frappe
        nom = self._tache("A", self.a, "15:00", type_="Entretien", fin="15:30")
        frappe.db.set_value(T.TACHE, nom, "duree_auto", 30)
        p = self._proposer([self.a], 120)
        self._invariants(p, [nom])
        ligne, = self._plan(p)
        self.assertEqual(T.get_datetime(ligne["ends_on"]) - T.get_datetime(ligne["starts_on"]),
                         datetime.timedelta(minutes=30))
        T.appliquer(self.JOUR, [ligne], fenetre=120, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        doc = frappe.get_doc(T.TACHE, nom)
        self.assertNotEqual(str(doc.starts_on)[11:16], "15:00")
        self.assertEqual(doc.ends_on - doc.starts_on, datetime.timedelta(minutes=30))

    def test_duree_courte_et_longue_conservee_a_la_seconde(self):
        import frappe
        for duree in (30, 600):
            doc = frappe._dict(name="A", status="Open", custom_choix_du_staff="E", custom_type_dintervention="Entretien",
                               starts_on=T.get_datetime(self.JOUR + " 08:15:30"), duree_auto=duree)
            delta = datetime.timedelta(minutes=duree, seconds=17)
            doc.ends_on = doc.starts_on + delta
            self.assertEqual(T._duree(doc), duree + 1)
            ligne = T._ligne_application(doc, self._ligne("A", "09:00"), T.getdate(self.JOUR), 0, None)
            self.assertEqual(ligne["ends_on"] - ligne["starts_on"], delta)

    def test_fin_envoyee_trop_courte_ne_masque_pas_un_conflit(self):
        import frappe
        nom = self._tache("A", self.a, "09:00", fin="09:30")
        self._tache("B", self.a, "11:45")
        with self.assertRaisesRegex(frappe.ValidationError, "chevaucher"):
            T.appliquer(self.JOUR, [self._ligne(nom)], **self._version())

    def test_hors_plan_creation_modification_annulation_et_changement_de_jour(self):
        import frappe
        nom = self._tache("A", self.a, "09:00")
        p = self._proposer([self.a])
        version = dict(calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        autre = self._tache("B", self.b, "14:00")
        for champ, valeur in ((None, None), ("subject", "autre titre"), ("status", "Cancelled"),
                              ("starts_on", "2027-03-18 10:00:00")):
            with self.subTest(champ=champ):
                if champ:
                    frappe.db.set_value(T.TACHE, autre, champ, valeur, update_modified=champ != "starts_on")
                with self.assertRaisesRegex(frappe.ValidationError, "La journée a changé depuis le calcul : recalculez"):
                    T.appliquer(self.JOUR, [self._ligne(nom)], **version)
                self.assertEqual(str(frappe.db.get_value(T.TACHE, nom, "starts_on"))[11:16], "09:00")
                version = self._version()

    def test_ancien_ecran_sans_version_et_plan_du_jour_perime(self):
        import frappe
        nom = self._tache("A", self.a, "10:00")
        with self.assertRaisesRegex(frappe.ValidationError, "La journée a changé"):
            T.appliquer(self.JOUR, [self._ligne(nom)])
        version = self._version()
        for maintenant, debut in ((9 * 60, "09:25"), (10 * 60 + 5, "11:30"), (24 * 60, "11:30")):
            self.minute = maintenant
            with self.assertRaisesRegex(frappe.ValidationError, "préavis"):
                T.appliquer(self.JOUR, [self._ligne(nom, debut)], **version)

    def test_budget_partage_avec_les_pointes_garde_la_meilleure_solution(self):
        nom = self._tache("A", self.a, "11:00", fin="11:30")
        # Le départ permet d’atteindre la solution simulée de 09:30, trafic compris.
        self.cfg.update(budget_calcul_secondes=2.5, pointes=[(0, 1440, 10)], horaires={self.a: (480, 1080)})
        limites = []
        with patch.object(T, "monotonic", return_value=0) as horloge:
            def essai(*args, **kwargs):
                limites.append(kwargs["limite_s"])
                horloge.return_value += kwargs["limite_s"]
                if len(limites) == 1:
                    return {"routes": [[(1, 570)]], "non_places": [], "cout": 50}
                return {"routes": [[]], "non_places": [1], "cout": 0}
            with patch.object(T, "resoudre", side_effect=essai):
                p = self._proposer([self.a])
        self.assertEqual(limites, [2, 0.5])
        self.assertTrue(p["budget_epuise"])
        self.assertEqual(p["non_places"], [])
        self.assertEqual(self._arrets(p)[0]["debut"], "09:30")
        self._invariants(p, [nom])

    def test_budget_epuise_avant_la_premiere_passe(self):
        nom = self._tache("A", self.a, "11:00")
        budget = T.BudgetCalcul(0, 60)
        with patch.object(T, "monotonic", return_value=60), patch.object(T, "resoudre") as solveur, \
                patch.object(T, "BudgetCalcul", return_value=budget):
            p = self._proposer([self.a])
        solveur.assert_not_called()
        self.assertTrue(p["budget_epuise"])
        self.assertEqual(self._plan(p), [])
        self.assertEqual([x["tache"] for x in p["non_places"]], [nom])

    def test_sans_position_un_technicien_coche_ne_redevient_pas_libre(self):
        sans_lieu = self._tache("A", self.a, "09:00")
        visite = self._tache("B", self.b, "09:00")
        lire = T.coordonnees_tache
        with patch.object(T, "controle_localisation_actif", return_value=True), \
                patch.object(T, "coordonnees_tache", side_effect=lambda t, c: None if t.name == sans_lieu else lire(t, c)):
            p = self._proposer([self.a, self.b])
        self.assertEqual([x["employe"] for x in p["employes"]], [self.b])
        self._invariants(p, [visite])


class TestLocalisationTournee(_Journee):
    """Calcul et application sur des visites fictives, sans requête aux cartographes."""

    def setUp(self):
        super().setUp()
        self.a, self.b = self.emps[:2]
        self.techniciens = {self.a, self.b}
        self._poser(patch.object(T, "controle_localisation_actif", return_value=True))
        self._poser(patch("requests.sessions.Session.send", side_effect=AssertionError("Réseau interdit")))

    def _appliquer(self, p, plan):
        return T.appliquer(self.JOUR, plan, fenetre=0, calcule_le=p["calcule_le"], version_journee=p["version_journee"])

    def test_google_estime_signale_et_les_deux_epingles_respectees(self):
        import frappe
        fixe = self._tache("fixe", self.a, "09:00", heure_fixe=1, employe_fixe=1)
        mobile = self._tache("mobile", self.a, "15:00")
        with patch.object(T, "coordonnees_tache", return_value=(*EST, "Google Maps estimé")):
            p = self._proposer([self.a])
            self._invariants(p, [fixe, mobile])
            self.assertEqual({x["tache"] for x in p["positions_estimees"]}, {fixe, mobile})
            plan = self._plan(p)
            self.assertEqual([x["tache"] for x in plan], [mobile])
            plan.append(dict(tache=fixe, employe=self.b, starts_on=self.JOUR + " 16:00:00"))
            r = self._appliquer(p, plan)
        self.assertEqual(r["modifiees"], [mobile])
        doc = frappe.get_doc(T.TACHE, fixe)
        self.assertEqual((doc.custom_choix_du_staff, str(doc.starts_on)), (self.a, self.JOUR + " 09:00:00"))

    def test_position_disparue_au_second_arret_aucune_ecriture_partielle(self):
        import frappe
        un = self._tache("A", self.a, "14:00")
        deux = self._tache("B", self.a, "16:00")
        p = self._proposer([self.a])
        plan = self._plan(p)
        self.assertEqual({x["tache"] for x in plan}, {un, deux})
        with patch.object(T, "coordonnees_tache", side_effect=[(*EST, "adresse"), None]):
            with self.assertRaisesRegex(frappe.ValidationError, "position de " + plan[1]["tache"]):
                self._appliquer(p, plan)
        for nom in (un, deux):
            debut = frappe.db.get_value(T.TACHE, nom, "starts_on")
            self.assertEqual(str(debut), self.JOUR + " " + self.taches[nom]["heure"] + ":00")

    def test_sans_lien_ni_secteur_toute_la_tournee_est_conservee(self):
        import frappe
        sans = self._tache("sans lieu", self.a, "09:00")
        autre = self._tache("même tournée", self.a, "14:00")
        visite = self._tache("autre tournée", self.b, "15:00")
        frappe.db.set_value(T.TACHE, sans, dict(google_map="", select_address=None, secteur=None))
        p = self._proposer([self.a, self.b])
        self.assertEqual({x["tache"] for x in p["conservees_sans_position"]}, {sans, autre})
        self._invariants(p, [visite])
        self.assertEqual([e["employe"] for e in p["employes"]], [self.b])

    def test_estimation_loin_de_la_route_remplacee_et_trajets_recalcules(self):
        import frappe
        nom = self._tache("A", self.a, "14:00")
        frappe.db.set_value(T.TACHE, nom, "secteur", "Secteur 1")
        appels = []

        def matrice(points, osrm, ecarts=None, budget=None):
            appels.append(points[-1])
            if ecarts is not None:
                ecarts[:] = [0, 201]
            mn, km, _ = T.matrice_haversine(points)
            return mn, km, "osrm"

        with patch.object(T, "_centres_secteurs", return_value={"Secteur 1": NORD}), \
                patch.object(T, "coordonnees_tache", return_value=(*EST, "Google Maps estimé")), \
                patch.object(T, "matrice", side_effect=matrice):
            p = self._proposer([self.a])
        self.assertEqual(appels, [EST, NORD])
        arret, = self._arrets(p)
        self.assertEqual((arret["lat"], arret["lng"], arret["position"]), (*NORD, "secteur"))
        self.assertTrue(any("201 m" in w for w in p["avertissements"]))


class TestUnDeuxTroisTechniciens(_Journee):
    def _essai(self, nb, fenetre, graine):
        techs = self.emps[:nb]
        self.techniciens = set(techs)
        self._journee_au_hasard(techs, graine)
        p = self._proposer(techs, fenetre)
        self.assertEqual([e["employe"] for e in p["employes"]], sorted(techs))
        self._invariants(p, attendues=list(self.taches))
        if fenetre:
            for a in self._arrets(p):
                self.assertLessEqual(abs(a["ecart_min"]), fenetre, "limite ± dépassée")
        return p

    def test_un_technicien_heures_libres(self):
        p = self._essai(1, 0, 11)
        self.assertEqual(p["deplacees"], 0)          # personne à qui donner

    def test_un_technicien_limite_d_une_heure(self):
        self._essai(1, 60, 12)

    def test_deux_techniciens_heures_libres(self):
        self._essai(2, 0, 21)

    def test_deux_techniciens_limite_d_une_heure(self):
        self._essai(2, 60, 22)

    def test_trois_techniciens_heures_libres(self):
        self._essai(3, 0, 31)

    def test_trois_techniciens_limite_d_une_heure(self):
        self._essai(3, 60, 32)

    def test_le_plan_propose_s_ecrit_sans_chevauchement(self):
        import frappe
        p = self._essai(2, 0, 23)
        plan = self._plan(p)
        if not plan:
            self.skipTest("rien à écrire dans ce tirage")
        r = T.appliquer(self.JOUR, plan, fenetre=0, calcule_le=p["calcule_le"], version_journee=p["version_journee"])
        self.assertEqual(sorted(r["modifiees"]), sorted(x["tache"] for x in plan))
        self.assertEqual(T.chevauchements_du_plan(T.occupations_apres_plan(self.JOUR, [])), [])
        # Écrites, les tâches sont bien là où la proposition les montrait.
        for a in self._arrets(p):
            self.assertEqual(frappe.db.get_value(T.TACHE, a["tache"], "custom_choix_du_staff"), a["employe"])
            self.assertEqual(str(frappe.db.get_value(T.TACHE, a["tache"], "starts_on")), a["starts_on"])


class TestAbsent(_Journee):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = self.emps[:3]
        self.techniciens = {self.a, self.b, self.c}
        self._journee_au_hasard([self.a, self.b], 41)
        self.du_present = list(self.taches)
        # C est en récupération ; deux interventions sont restées à son nom.
        self._absent(self.c)
        self.de_l_absent = [self._tache("C1", self.c, "09:30", OUEST), self._tache("C2", self.c, "11:00", EST)]

    def test_decoche_il_est_hors_du_calcul_et_c_est_dit(self):
        p = self._proposer([self.a, self.b])
        self.assertEqual([e["employe"] for e in p["employes"]], sorted([self.a, self.b]))
        self._invariants(p, attendues=self.du_present, absents={self.c})
        self.assertEqual(p["absents"], [self.c])
        self.assertTrue(any("absent ce jour-là" in m and "2 tâche(s)" in m for m in p["avertissements"]), p["avertissements"])

    def test_coche_il_garde_ses_taches_et_n_en_recoit_aucune(self):
        # Coché exprès (il travaille quand même) : sa tournée est calculée, mais rien ne lui est confié ni retiré.
        p = self._proposer([self.a, self.b, self.c])
        self._invariants(p, attendues=self.du_present + self.de_l_absent, absents={self.c})
        chez_c = next(e for e in p["employes"] if e["employe"] == self.c)
        self.assertEqual(sorted(a["tache"] for a in chez_c["apres"]["arrets"]), sorted(self.de_l_absent))
        self.assertFalse(chez_c["technicien"])
        self.assertTrue(any("noté absent" in m for m in p["avertissements"]), p["avertissements"])

    def test_l_ecran_le_montre_absent(self):
        ligne = {e["employe"]: e for e in T.employes_du_jour(self.JOUR)}
        self.assertTrue(ligne[self.c]["absent"])
        self.assertFalse(ligne[self.a]["absent"])

    def test_un_plan_qui_lui_confie_une_tache_est_refuse(self):
        import frappe
        tache = self.du_present[0]
        instant = frappe.utils.now_datetime()
        version = T._version_journee(T.getdate(self.JOUR), instant)
        debut = "%s %s:00" % (self.JOUR, self.taches[tache]["heure"])
        with patch.object(T, "verifier_redistribution"):
            with self.assertRaises(frappe.ValidationError) as ctx:
                T.appliquer(self.JOUR, [{"tache": tache, "employe": self.c, "starts_on": debut, "ends_on": debut}],
                            fenetre=0, calcule_le=str(instant), version_journee=version)
        self.assertIn("absent", str(ctx.exception))
        self.assertEqual(frappe.db.get_value(T.TACHE, tache, "custom_choix_du_staff"), self.taches[tache]["employe"])

    def test_seul_l_absent_a_des_taches(self):
        import frappe
        for nom in self.du_present:
            frappe.db.set_value("Tache de travail", nom, "status", "Cancelled", update_modified=False)
        p = self._proposer([self.a, self.b])
        self.assertEqual(p["employes"], [])
        self.assertIn("absent", p["message"])


class TestTechnicienSansTache(_Journee):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.emps[:2]
        self.techniciens = {self.a, self.b}
        # A porte 11 h 15 d'installations : sa journée ne tient pas. B n'a rien.
        for k, heure in enumerate(("09:00", "10:15", "11:30", "13:30", "14:45", "16:00", "17:15", "18:30", "19:45")):
            self._tache("I%d" % k, self.a, heure, (EST, OUEST, NORD)[k % 3], "Installation")

    def test_il_est_propose_decoche(self):
        ligne = {e["employe"]: e for e in T.employes_du_jour(self.JOUR)}
        self.assertTrue(ligne[self.b]["sans_tache"])
        self.assertEqual((ligne[self.b]["taches"], ligne[self.b]["exclu"]), (0, False))
        self.assertFalse(ligne[self.a]["sans_tache"])

    def test_coche_il_recoit_des_taches(self):
        p = self._proposer([self.a, self.b])
        self._invariants(p, attendues=list(self.taches))
        recues = [a for e in p["employes"] if e["employe"] == self.b for a in e["apres"]["arrets"]]
        self.assertTrue(recues, "le technicien libre n'a rien reçu")
        self.assertTrue(all(a["deplace"] and a["de"] == self.a for a in recues))

    def test_decoche_il_reste_hors_du_calcul(self):
        p = self._proposer([self.a])
        self.assertEqual([e["employe"] for e in p["employes"]], [self.a])
        self._invariants(p, attendues=list(self.taches))


class TestJourneeEnCours(_Journee):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.emps[:2]
        self.techniciens = {self.a, self.b}
        self._journee_au_hasard([self.a, self.b], 51)

    def test_rien_ne_bouge_ni_n_est_propose_avant_maintenant(self):
        self.minute = 11 * 60 + 2                      # il est 11:02 → rien avant 11:35
        p = self._proposer([self.a, self.b])
        self._invariants(p, attendues=list(self.taches), plancher=11 * 60 + 35)
        self.assertEqual(p["maintenant"], "11:02")
        self.assertTrue(any("Journée en cours" in m and "11:35" in m for m in p["avertissements"]), p["avertissements"])

    def test_avec_une_limite_d_une_heure(self):
        self.minute = 13 * 60 + 40
        p = self._proposer([self.a, self.b], 60)
        self._invariants(p, attendues=list(self.taches), plancher=14 * 60 + 10)

    def test_une_journee_passee_ne_se_reorganise_pas(self):
        self.minute = 24 * 60
        p = self._proposer([self.a, self.b])
        self.assertEqual((p["employes"], p["applicable"]), ([], False))
        self.assertIn("passée", p["message"])

    def test_en_fin_de_journee_plus_rien_ne_peut_bouger(self):
        self.minute = 17 * 60
        p = self._proposer([self.a, self.b])
        self._invariants(p, attendues=list(self.taches), plancher=17 * 60 + 30)
        self.assertEqual(p["deplacees"] + p["decalees"], 0)
        self.assertIn("Aucune tâche ne peut bouger", p["rien"])


class TestRienAOptimiser(_Journee):
    def test_aucune_tache_ce_jour_la(self):
        self.techniciens = set(self.emps[:2])
        p = self._proposer(self.emps[:2])
        self.assertEqual(p["employes"], [])
        self.assertTrue(p["message"])

    def test_tout_est_epingle(self):
        a, b = self.emps[:2]
        self.techniciens = {a, b}
        for k, (e, heure, lieu) in enumerate(((a, "09:00", EST), (a, "10:30", OUEST), (b, "09:00", OUEST), (b, "10:30", EST))):
            self._tache("P%d" % k, e, heure, lieu, heure_fixe=1, employe_fixe=1)
        p = self._proposer([a, b])
        self._invariants(p, attendues=list(self.taches))
        self.assertEqual(p["deplacees"] + p["decalees"], 0)
        self.assertIn("Aucune tâche ne peut bouger", p["rien"])

    def test_une_journee_deja_dans_le_bon_ordre(self):
        a = self.emps[0]
        self.techniciens = {a}
        self.cfg.update(pause=None, marge=0, rangement=0)
        self._tache("S", a, "09:00", EST)
        p = self._proposer([a], 60)
        self._invariants(p, attendues=list(self.taches))
        if p["deplacees"] + p["decalees"] == 0:
            self.assertIn("Rien à changer", p["rien"])
        else:
            self.assertIsNone(p["rien"])


class TestTacheLongueEtPause(_Journee):
    def test_une_installation_de_quatre_heures_ne_fige_plus_la_journee(self):
        a, b = self.emps[:2]
        self.techniciens = {a, b}
        longue = self._tache("L", a, "09:00", NORD, "Installation", fin="13:00")       # à cheval sur la pause, quoi qu'on fasse
        # B zigzague : est, ouest, est — l'ordre à changer saute aux yeux.
        self._tache("B1", b, "09:00", EST)
        self._tache("B2", b, "10:30", OUEST)
        self._tache("B3", b, "14:00", (EST[0] + 0.004, EST[1] + 0.004))
        self._tache("A2", a, "15:30", OUEST)
        # Limite ± 1 h : 09:00 ± 1 h ne laisse aucune heure où 4 h tiennent hors de la pause — elle reste à 09:00, chez A,
        # et le reste de la journée s'organise autour (avant : plus rien ne bougeait, sans un mot).
        p = self._proposer([a, b], 60)
        self._invariants(p, attendues=list(self.taches))
        arret = next(x for x in self._arrets(p) if x["tache"] == longue)
        self.assertEqual((arret["debut"], arret["employe"], arret["service"]), ("09:00", a, 240))
        self.assertGreater(p["deplacees"] + p["decalees"], 0, "la tâche longue a figé toute la journée")

    def test_en_heures_libres_elle_peut_passer_apres_la_pause(self):
        a = self.emps[0]
        self.techniciens = {a}
        longue = self._tache("L", a, "09:00", NORD, "Installation", fin="13:00")
        self._tache("A1", a, "14:00", EST)
        p = self._proposer([a])
        self._invariants(p, attendues=list(self.taches))
        arret = next(x for x in self._arrets(p) if x["tache"] == longue)
        # soit elle garde 09:00 (à cheval sur la pause, comme aujourd'hui), soit elle commence après la pause
        self.assertTrue(arret["debut"] == "09:00" or _mn(arret["debut"]) >= 13 * 60 + 30, arret["debut"])


class TestRenfortDuChefDecoche(_Journee):
    def test_le_renfort_reste_pris_a_l_heure_de_l_equipe(self):
        a, b, chef = self.emps[:3]
        self.techniciens = {a, b}
        equipe = self._tache("EQ", chef, "10:00", NORD, "Installation", fin="12:00")
        self._tache("A1", a, "09:00", EST)
        self._tache("A2", a, "10:15", OUEST)
        self._tache("A3", a, "11:15", EST)
        self._tache("B1", b, "09:00", OUEST)
        from customization_app import renfort as RF
        with patch.object(RF, "renforts_des_taches", side_effect=lambda taches: {equipe: [b]} if equipe in taches else {}):
            p = self._proposer([a, b])                 # le chef n'est pas coché
        self.assertEqual([e["employe"] for e in p["employes"]], sorted([a, b]))
        chez_b = next(e for e in p["employes"] if e["employe"] == b)["apres"]["arrets"]
        renfort = [x for x in chez_b if x.get("renfort_de")]
        self.assertEqual([(x["tache"], x["debut"], x["fixe"]) for x in renfort], [(equipe, "10:00", True)])
        self._invariants(p)
        # Rien d'autre chez B entre 10:00 et 12:00.
        for x in chez_b:
            if not x.get("renfort_de"):
                self.assertFalse(10 * 60 - x["service"] < _mn(x["debut"]) < 12 * 60, "%s posée sur le renfort" % x["client"])


class TestCorrectionOsrm(_Journee):
    def test_le_repli_a_vol_d_oiseau_n_est_pas_corrige_une_seconde_fois(self):
        a = self.emps[0]
        self.techniciens = {a}
        self.cfg.update(pause=None)
        self._tache("X", a, "09:00", EST, heure_fixe=1, employe_fixe=1)
        self._tache("Y", a, "11:00", OUEST, heure_fixe=1, employe_fixe=1)
        p1 = self._proposer([a])
        self.cfg.update(coef=1.3)
        p2 = self._proposer([a])
        self.assertNotEqual(p1["source"], "osrm")             # sans réseau : le repli
        self.assertEqual(p1["total"]["avant_min"], p2["total"]["avant_min"])
        self.assertGreater(p1["total"]["avant_min"], 0)


class TestDemiJourneeGardee(_Journee):
    """Wassim, 12/12/2026 : « quand il optimise, il ne change pas les tâches du matin au soir, et vice versa ».
    Banc : matin 09:30–12:30 (travail jusqu'à 12:45), après-midi 13:30–18:15, aucune limite ± minutes."""

    def _ligne(self, nom, heure):
        return {"tache": nom, "employe": self.emps[0], "starts_on": "%s %s:00" % (self.JOUR, heure)}

    def test_bornes(self):
        limites = (12 * 60 + 45, 13 * 60 + 30)
        self.assertEqual(T.demi_journee_actuelle(12 * 60, 12 * 60 + 30, limites), (0, 12 * 60 + 45))
        self.assertEqual(T.demi_journee_actuelle(12 * 60 + 40, 13 * 60 + 10, limites), (0, 13 * 60 + 10))
        self.assertEqual(T.demi_journee_actuelle(13 * 60 + 30, 14 * 60, limites), (13 * 60 + 30, 24 * 60))
        self.assertIsNone(T.demi_journee_actuelle(600, 630, None))

    def _scenario(self):
        a = self.emps[0]
        self.techniciens = {a}
        # Une journée creuse : sans la règle, le solveur tasse tout au plus tôt — l'après-midi passerait le matin.
        matin = self._tache("MATIN", a, "11:00", fin="11:30", lieu=EST)
        apres = [self._tache("APM%d" % i, a, h, fin=f, lieu=lieu)
                 for i, (h, f, lieu) in enumerate((("14:00", "14:30", EST), ("15:00", "15:30", NORD), ("16:00", "16:30", OUEST)))]
        return a, matin, apres

    def test_sans_la_regle_le_solveur_changerait_de_demi_journee(self):
        a, matin, apres = self._scenario()
        with patch.object(T, "limites_demi_journees", return_value=None):
            p = self._proposer([a])
        debuts = {x["tache"]: x["debut"] for x in self._arrets(p)}
        self.assertTrue(any(debuts[n] < "13:30" for n in apres), debuts)

    def test_aucune_visite_ne_change_de_demi_journee(self):
        a, matin, apres = self._scenario()
        p = self._proposer([a])
        self._invariants(p, [matin, *apres])
        self.assertTrue(p["applicable"], p.get("non_applicable"))
        debuts = {x["tache"]: (x["debut"], x["fin"]) for x in self._arrets(p)}
        self.assertLessEqual(debuts[matin][1], "12:45")
        for n in apres:
            self.assertGreaterEqual(debuts[n][0], "13:30", debuts)

    def test_appliquer_refuse_un_passage_force(self):
        import frappe
        a, matin, apres = self._scenario()
        p = self._proposer([a])
        for nom, heure in ((apres[0], "11:45"), (matin, "14:00")):
            with self.subTest(nom=nom), self.assertRaisesRegex(frappe.ValidationError, "le matin ou l’après-midi"):
                T.appliquer(self.JOUR, [self._ligne(nom, heure)], fenetre=0,
                            calcule_le=p["calcule_le"], version_journee=p["version_journee"])
            self.assertEqual(str(frappe.db.get_value(T.TACHE, nom, "starts_on"))[11:16], self.taches[nom]["heure"])
        doc = frappe.get_doc(T.TACHE, matin)
        ligne = T._ligne_application(doc, self._ligne(matin, "10:00"), T.getdate(self.JOUR), 0, None)
        self.assertIsNone(T.verifier_demi_journee_application(doc, ligne))
