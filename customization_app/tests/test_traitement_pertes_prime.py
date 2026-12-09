"""Décisions sur les pertes : faits signés, choix explicite et déduction figée."""
from copy import deepcopy
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import frappe

from customization_app import rapport_prime as RP
from customization_app import traitement_pertes_prime as T


A, B = "SAL-ORD-2026-02707", "SAL-ORD-2026-04789"


def evenement(commande=A, montant=175, **kw):
    return dict({"commande": commande, "montant": montant, "jour": "2026-07-31", "piece": "JE-1",
                 "piece_type": "Journal Entry", "ligne_source": "JA-1", "origine": "journal_client",
                 "motif": "Perte documentée, motif à examiner"}, **kw)


def perte(commande=A, montant=175):
    return T.grouper([evenement(commande, montant)])[commande]


def vente(commande=A, prime=2.786, trimestre="Q3", **kw):
    return dict({"commande": commande, "type": "", "prime": prime, "ht_e": 139.3,
                 "trimestre": trimestre, "perte": perte(commande)}, **kw)


def ligne_perte(commande=A, **kw):
    valeurs = dict(prime=0, type="Perte", ht_e=0, prime_anterieure=0)
    valeurs.update(kw)
    return vente(commande, **valeurs)


def decision(choix="sans_effet", deduction=0, commande=A, **kw):
    return dict({"name": "DEC-1", "decision": choix, "deduction_montant": deduction,
                 "source_empreinte": perte(commande)["source_empreinte"], "trimestre": "Q3",
                 "decide_par": "direction", "decide_le": "2026-12-09 10:00:00", "remarque": "Décision explicite"}, **kw)


def synthese(montants=(100, 100, 100, 100), verses=(10, 20, 30, 40), ouvert=4):
    return {"trimestres": [{"code": f"Q{i + 1}", "calcule": m, "verse": verses[i],
                            "reste": m - verses[i], "ouvert": i < ouvert} for i, m in enumerate(montants)],
            "total_verse": sum(verses[:ouvert]), "total_calcule": sum(montants[:ouvert]),
            "reste": sum(montants[:ouvert]) - sum(verses[:ouvert]),
            "total_annuelle": 550, "annuelle": {"montant": 550, "assiette": 100000},
            "annuelle_verse": 50, "annuelle_reste": 500, "total_vente": 400, "total_brut": 800}


class _SansBase(unittest.TestCase):
    def setUp(self):
        if getattr(frappe.local, "site", None):
            return  # Le runner Frappe utilise la vraie préférence du site.
        # flt(..., précision) lit cette préférence même pour un calcul pur.
        # Sans site, Frappe absorbe l'erreur et renvoie 0 : fixer la préférence
        # permet de tester les vrais calculs, sans connexion ni substitution de flt.
        arrondi = patch("frappe.get_system_settings", return_value="Banker's Rounding")
        arrondi.start()
        self.addCleanup(arrondi.stop)


class TestSourcesDePerte(_SansBase):
    def test_seuil_strict_inferieur_5_et_credits_sur_meme_commande(self):
        rows = [evenement(A, 10), evenement(A, -5, piece="JE-2", ligne_source="JA-2", jour="2026-08-01"),
                evenement(B, 4.999)]
        out = T.grouper(rows)
        self.assertEqual(list(out), [A])
        self.assertEqual((out[A]["montant"], out[A]["pieces"], out[A]["jour"]), (5, 2, "2026-08-01"))
        rows[1]["montant"] = -5.001
        self.assertEqual(T.grouper(rows), {})

    def test_aucun_motif_ne_decide_de_leffet_sur_prime(self):
        for motif in ("Retour", "TVA", "Timbre", "Accord commercial", "perte client"):
            out = T.grouper([evenement(motif=motif)])[A]
            self.assertEqual(out["montant"], 175)
            self.assertNotIn("decision", out)
            self.assertEqual(out["justificatifs"][0]["motif"], motif)

    def test_empreinte_independante_ordre_et_sources_non_modifiees(self):
        rows = [evenement(), evenement(montant=5, piece="JE-2", ligne_source="JA-2", jour="2026-08-01")]
        avant = deepcopy(rows)
        self.assertEqual(T.grouper(rows), T.grouper(list(reversed(rows))))
        self.assertEqual(rows, avant)
        changees = deepcopy(rows)
        changees[0]["montant"] += 1
        self.assertNotEqual(T.grouper(rows)[A]["source_empreinte"], T.grouper(changees)[A]["source_empreinte"])

    def test_source_dupliquee_ne_double_pas_montant_ni_empreinte(self):
        row = evenement()
        self.assertEqual(T.grouper([row, deepcopy(row)]), T.grouper([row]))

    def test_reprise_modifie_empreinte_et_derniere_piece_sans_ignorer_signe(self):
        origine = evenement()
        ancien = T.grouper([origine])[A]
        nouveau = T.grouper([origine, evenement(montant=-25, piece="JE-REPRISE", ligne_source="JA-REPRISE", jour="2026-09-01")])[A]
        self.assertEqual((nouveau["montant"], nouveau["piece"]), (150, "JE-REPRISE"))
        self.assertNotEqual(ancien["source_empreinte"], nouveau["source_empreinte"])


class TestPerteExpliquee(_SansBase):
    def ligne(self, montant=175, autre=None):
        anomalies = [{"code": "solde_sans_preuve", "montant": montant},
                     {"code": "echeancier_sans_preuve", "montant": montant}]
        if autre:
            anomalies.append(autre)
        return vente(a_verifier=anomalies, attente={"etat": "a_verifier", "montant_a_verifier": montant,
                     "prime_a_verifier": 1.84, "ht_a_verifier": 92, "part_a_verifier": .4,
                     "prime": 1.84, "ht_e": 92, "part": .4, "du": 0},
                     preuves_paiement={"reglements": [{"montant": 265, "jour": "2026-08-12"}]})

    def test_175_connus_enlevent_faux_inconnu_sans_creer_cash_ni_prime(self):
        l = self.ligne()
        avant = deepcopy(l)
        T.expliquer_perte(l, perte())
        self.assertEqual(l["a_verifier"], [])
        self.assertNotIn("attente", l)
        self.assertEqual(l["part_perdue"], {"montant": 175, "prime": 1.84, "ht_e": 92, "part": .4})
        self.assertEqual((l["prime"], l["ht_e"], l["preuves_paiement"]),
                         (avant["prime"], avant["ht_e"], avant["preuves_paiement"]))

    def test_perte_partielle_laisse_vrai_inconnu_residuel(self):
        l = self.ligne(montant=350)
        T.expliquer_perte(l, perte())
        self.assertEqual([a["montant"] for a in l["a_verifier"]], [175, 175])
        self.assertEqual(l["attente"]["montant_a_verifier"], 175)
        self.assertEqual(l["attente"]["etat"], "a_verifier")
        self.assertEqual((l["attente"]["prime"], l["attente"]["part"]), (.92, .2))

    def test_perte_ne_leve_pas_anomalie_livraison_ni_identite(self):
        for code in ("livraison_partielle", "client_incoherent", "instrument_duplique"):
            l = self.ligne(autre={"code": code, "montant": 175})
            attente = deepcopy(l["attente"])
            T.expliquer_perte(l, perte())
            self.assertEqual(l["a_verifier"], [{"code": code, "montant": 175}])
            self.assertEqual(l["attente"], attente)
            self.assertNotIn("part_perdue", l)

    def test_attente_du_reste_ou_annee_future_conservee(self):
        l = self.ligne()
        l["attente"].update(du=100, prime=2.84, ht_e=142, part=.6)
        T.expliquer_perte(l, perte())
        self.assertEqual(l["attente"]["du"], 100)
        self.assertEqual(l["attente"]["etat"], "attente")
        self.assertEqual(l["attente"]["prime"], 1)
        l = self.ligne()
        l["attente"].update(annee=2027, prime=2.84, ht_e=142, part=.6)
        T.expliquer_perte(l, perte())
        self.assertEqual(l["attente"]["etat"], "reportee")
        self.assertEqual(l["attente"]["annee"], 2027)


class TestDecisionAttachee(_SansBase):
    def test_nouvelle_decision_expose_cible_et_base_annuelle_confirmees(self):
        lignes = [vente(), ligne_perte()]
        T.attacher(lignes, {A: decision("ht_moins_perte", -13.5,
                                       base_annuelle_montant=825, prime_cible_montant=16.5)})
        for ligne in lignes:
            info = ligne["decision_perte"]
            self.assertEqual((info["decision"], info["deduction_confirmee"],
                              info["base_annuelle_confirmee"], info["prime_cible_confirmee"]),
                             ("ht_moins_perte", -13.5, 825, 16.5))

    def test_seule_ligne_perte_actionnable_avec_dernier_montant_fige(self):
        lignes = [vente(), ligne_perte()]
        T.attacher(lignes, {A: decision("annuler_prime", 2.786, name="DEC-DERNIERE", trimestre="Q4")})
        self.assertFalse(lignes[0]["decision_perte"]["actionnable"])
        i = lignes[1]["decision_perte"]
        self.assertTrue(i["actionnable"])
        self.assertEqual((i["decision_name"], i["deduction_confirmee"], i["trimestre_decision"]),
                         ("DEC-DERNIERE", 2.786, "Q4"))
        self.assertFalse(lignes[1].get("a_verifier"))

    def test_source_changee_met_a_decider_sans_reactiver_ancienne_decision(self):
        l = ligne_perte()
        T.attacher([l], {A: decision("deduire_perte", 175, source_empreinte="ancienne")})
        info = l["decision_perte"]
        self.assertTrue(info["source_modifiee"])
        self.assertIsNone(info["decision"])
        self.assertIsNone(info["deduction_confirmee"])
        self.assertIsNone(info["base_annuelle_confirmee"])
        self.assertIsNone(info["prime_cible_confirmee"])
        self.assertIsNone(info["decide_par"])
        self.assertEqual(l["a_verifier"][0]["code"], "perte_a_decider")
        s = T.appliquer([l], {}, synthese())
        self.assertEqual(s["total_deduction_pertes"], 0)

    def test_sans_decision_prime_suspendue_et_visible_a_la_direction(self):
        lignes = [vente(), ligne_perte()]
        T.attacher(lignes, {})
        self.assertEqual(lignes[1]["decision_perte"]["decision_label"], "À décider par la direction")
        self.assertEqual(lignes[1]["a_verifier"][0]["montant"], 175)
        self.assertFalse(lignes[0].get("a_verifier"))
        self.assertEqual(lignes[0]["prime"], 0)
        self.assertEqual(lignes[0]["blocage_perte"]["prime"], 2.786)
        self.assertTrue(lignes[0]["decision_perte"]["bloquee"])

    def test_meme_commande_decisions_separees_selon_employe(self):
        jamel, autre = [vente(), ligne_perte()], [vente(prime=.8), ligne_perte()]
        T.attacher(jamel, {A: decision("deduire_perte", 175)})
        T.attacher(autre, {})  # Le lecteur API transmet seulement les décisions de l'employé demandé.
        s1, s2 = T.appliquer(jamel, {}, synthese()), T.appliquer(autre, {}, synthese())
        self.assertEqual((s1["total_deduction_pertes"], s2["total_deduction_pertes"]), (175, 0))
        self.assertEqual(autre[1]["decision_perte"]["prime_commande"], .8)


class TestApplicationDecisions(_SansBase):
    def test_trois_choix_retentions_exactes_apres_coefficient(self):
        for choix, retenue in (("sans_effet", 0), ("annuler_prime", 2.786), ("deduire_perte", 177.786)):
            with self.subTest(choix=choix):
                lignes = [vente(prime=5.572), ligne_perte()]
                T.attacher(lignes, {A: decision(choix, retenue)})
                s = synthese()
                avant = deepcopy(s)
                T.appliquer(lignes, {"Q3": {"coefficient": 50}}, s)
                self.assertEqual(lignes[1]["decision_perte"]["prime_commande"], 2.786)
                self.assertEqual(s["trimestres"][2]["calcule"], round(100 - retenue, 3))
                self.assertEqual(s["total_calcule"], round(400 - retenue, 3))
                self.assertEqual(s["total_deduction_pertes"], retenue)
                for cle in ("total_annuelle", "annuelle", "annuelle_verse", "annuelle_reste", "total_vente", "total_brut"):
                    self.assertEqual(s[cle], avant[cle])

    def test_deduire_perte_ufuk_annule_prime_et_retire_toute_la_perte(self):
        justificatif = perte(B, 51.9)
        lignes = [vente(B, prime=39.275, perte=justificatif),
                  ligne_perte(B, perte=justificatif),
                  {"commande": "AUTRE", "trimestre": "Q3", "prime": 6634.796, "ht_e": 1000}]
        T.attacher(lignes, {})
        avant = RP._synthese(lignes, [], "Q4")
        self.assertEqual(avant["total_calcule"], 6634.796)
        T.attacher(lignes, {B: decision("deduire_perte", 91.175, commande=B,
            source_empreinte=justificatif["source_empreinte"],
            prime_cible_montant=0, base_annuelle_montant=0)})
        s = T.appliquer(lignes, {}, RP._synthese(lignes, [], "Q4"))
        self.assertEqual((s["total_calcule"], s["total_deduction_pertes"]), (6582.896, 91.175))
        self.assertAlmostEqual(s["total_calcule"] - avant["total_calcule"], -51.9, places=3)
        self.assertEqual(T.base_annuelle(lignes), 1000)
        self.assertFalse(lignes[1]["decision_perte"]["calcul_evolue"])
        self.assertEqual(lignes[0]["prime"], 39.275, "La ligne garde son calcul ordinaire traçable")
        T.appliquer(lignes, {}, s)
        self.assertEqual(s["total_calcule"], 6582.896)

    def test_deduire_perte_part_employe_et_coefficient_ne_reduisent_pas_la_perte(self):
        lignes = [vente(prime=10, part=.25), ligne_perte(part=.25)]
        T.attacher(lignes, {A: decision("deduire_perte", 180,
            prime_cible_montant=0, base_annuelle_montant=0)})
        coefs = {"Q3": {"coefficient": 50}}
        s = T.appliquer(lignes, coefs, RP._synthese(lignes, [], "Q4", coefs=coefs))
        self.assertEqual((lignes[1]["decision_perte"]["prime_commande"], s["total_calcule"]), (5, -175))
        self.assertFalse(lignes[1]["decision_perte"]["calcul_evolue"])
        self.assertEqual(T.base_annuelle(lignes), 0)

    def test_deduire_perte_reprend_historique_net_une_fois_dans_annee_decision(self):
        lignes = [vente(prime=6, trimestre="Q2"),
                  vente(prime=-2, type="Retour", trimestre="Q2"),
                  ligne_perte(prime_anterieure=20), ligne_perte(prime_anterieure=20)]
        coefs = {"Q2": {"coefficient": 50}}
        T.attacher(lignes, {A: decision("deduire_perte", 197,
            prime_cible_montant=0, base_annuelle_montant=0)})
        s = T.appliquer(lignes, coefs, RP._synthese(lignes, [], "Q4", coefs=coefs))
        self.assertEqual(lignes[2]["decision_perte"]["prime_commande"], 22)
        self.assertEqual([t["deduction_pertes"] for t in s["trimestres"]], [0, 0, 197, 0])
        self.assertEqual(s["total_calcule"], -195)
        self.assertFalse(lignes[2]["decision_perte"]["calcul_evolue"])
        self.assertEqual(lignes[2]["prime_anterieure"], 20)

    def test_ancienne_deduction_perte_figee_reste_appliquee_avec_ecart_signale(self):
        lignes = [vente(), ligne_perte()]
        T.attacher(lignes, {A: decision("deduire_perte", 175,
            prime_cible_montant=2.786, base_annuelle_montant=0)})
        s = T.appliquer(lignes, {}, synthese())
        info = lignes[1]["decision_perte"]
        self.assertEqual((s["total_deduction_pertes"], info["deduction_confirmee"]), (175, 175))
        self.assertTrue(info["calcul_evolue"])

    def test_deduire_perte_confirmee_ne_suit_pas_changement_coefficient(self):
        lignes = [vente(prime=10), ligne_perte()]
        T.attacher(lignes, {A: decision("deduire_perte", 185,
            prime_cible_montant=0, base_annuelle_montant=0)})
        s = T.appliquer(lignes, {"Q3": {"coefficient": 50}}, synthese())
        self.assertEqual(s["total_deduction_pertes"], 185)
        self.assertTrue(lignes[1]["decision_perte"]["calcul_evolue"])

    def test_montant_annulation_fige_malgre_prime_et_coefficient_changes(self):
        lignes = [vente(prime=20), ligne_perte()]
        T.attacher(lignes, {A: decision("annuler_prime", 2.786)})
        s = T.appliquer(lignes, {"Q3": {"coefficient": 80}}, synthese())
        info = lignes[1]["decision_perte"]
        self.assertEqual(info["prime_commande"], 16)
        self.assertEqual(info["deduction"], 2.786)
        self.assertTrue(info["calcul_evolue"])
        self.assertEqual(s["trimestres"][2]["calcule"], 97.214)

    def test_trimestre_fige_ne_suit_pas_deplacement_ligne(self):
        lignes = [vente(), ligne_perte()]
        T.attacher(lignes, {A: decision("deduire_perte", 175, trimestre="Q4")})
        s = T.appliquer(lignes, {}, synthese())
        self.assertEqual([t["deduction_pertes"] for t in s["trimestres"]], [0, 0, 0, 175])

    def test_lignes_perte_dupliquees_ne_doublent_ni_deduction_ni_cumul(self):
        lignes = [vente(), ligne_perte(), ligne_perte()]
        T.attacher(lignes, {A: decision("deduire_perte", 175)})
        s = T.appliquer(lignes, {}, synthese())
        self.assertEqual(s["total_deduction_pertes"], 175)
        self.assertEqual([t["cumul_calcule"] for t in s["trimestres"]], [100, 200, 125, 225])
        self.assertEqual([t["cumul_verse"] for t in s["trimestres"]], [10, 30, 60, 100])
        self.assertEqual([t["cumul_reste"] for t in s["trimestres"]], [90, 170, 65, 125])
        self.assertEqual(s["reste"], 125)

    def test_periode_future_visible_hors_cumul_courant(self):
        lignes = [vente(), ligne_perte()]
        T.attacher(lignes, {A: decision("deduire_perte", 175, trimestre="Q4")})
        s = T.appliquer(lignes, {}, synthese(ouvert=3))
        self.assertEqual(s["trimestres"][3]["calcule"], -75)
        self.assertEqual((s["total_calcule"], s["total_deduction_pertes"], s["reste"]), (300, 0, 240))

    def test_historique_anterieur_nest_ni_multiplie_ni_recoefficiente(self):
        lignes = [vente(prime=10, trimestre="Q2"), vente(prime=-2, trimestre="Q2", type="Retour"),
                  ligne_perte(prime_anterieure=12), ligne_perte(prime_anterieure=12), vente(B, prime=999)]
        self.assertEqual(T.prime_commande(lignes, A, {"Q2": {"coefficient": 50}}), 16)
        T.attacher(lignes, {A: decision("annuler_prime", 16)})
        s = T.appliquer(lignes, {"Q2": {"coefficient": 50}}, synthese())
        self.assertEqual(s["total_deduction_pertes"], 16)

    def test_prime_partagee_utilise_seulement_part_employe_deja_calculee(self):
        jamel = [vente(prime=3, part=.75), ligne_perte()]
        autre = [vente(prime=1, part=.25), ligne_perte()]
        self.assertEqual(T.prime_commande(jamel, A, {"Q3": {"coefficient": 50}}), 1.5)
        self.assertEqual(T.prime_commande(autre, A, {"Q3": {"coefficient": 50}}), .5)

    def test_activation_limitee_au_drapeau_de_configuration(self):
        lignes = [vente(prime=5.572), ligne_perte()]
        T.attacher(lignes, {A: decision("annuler_prime", 2.786)})
        for active in (False, True):
            with self.subTest(active=active), patch.object(T, "appliquer", wraps=T.appliquer) as applique, \
                 patch.object(RP, "a_une_prime", return_value=True), patch.object(RP, "_parts_construction", return_value={}):
                s = RP._synthese_employe(SimpleNamespace(name="EMP-JAMEL"), 2026, deepcopy(lignes), [], "Q4",
                        coefs={"Q3": {"coefficient": 50}},
                        config={"modes": {"EMP-JAMEL": "Ventes"}, "pertes_decision_direction": active}, appliquer_arretes=False)
                self.assertEqual(applique.call_count, int(active))
                self.assertEqual(s["total_calcule"], 0 if active else 2.786)

    def _lignes_historiques(self, date_vente="2025-11-01", retours_data=(("2026-07-01", -100),),
                            coefficients=None, depuis="2026-01-01", annee=2026,
                            au_paiement=None, suivi=None, preuves=None):
        emp = frappe._dict(name="EMP-JAMEL", employee_name="Jamel Aloui", user_id="vendeur")
        commande = frappe._dict(name=A, owner="vendeur", customer="CLIENT", customer_name="Client",
                                date_livraison=date_vente, transaction_date=date_vente, delivery_date=date_vente,
                                grand_total=1190, rounded_total=0, disable_rounded_total=1,
                                livraison_partielle=bool(suivi and suivi.get("part_livree", 0) < 1))
        anciens_retours = [frappe._dict(commande=A, owner="vendeur", customer="CLIENT", customer_name="Client",
                          retour=f"DN-RETOUR-{i}", date_livraison=date_vente, transaction_date=date_vente,
                          date_retour=jour, jour=jour, ht_e=ht, ht=ht, ttc=ht * 1.19, ttc_e=ht * 1.19)
                          for i, (jour, ht) in enumerate(retours_data)]
        def ventes(*args, **kw):
            return [commande] if kw.get("noms") or args[2] <= date_vente <= args[3] else []
        def retours(user, clients, debut, fin, depuis):
            return [r for r in anciens_retours if max(str(debut), str(depuis)) <= r.date_retour <= str(fin)]
        config = {"pertes_decision_direction": True, "pertes": {"depuis": "2026-01-01", "tolerance": 10},
                  "depuis": depuis, "au_paiement": au_paiement, "groupes_nouveau": [],
                  "part_traite": 0, "part_affecte": 0}
        fonctions = {"_clients_de": lambda *_: ("CLIENT",), "_commandes_livrees": ventes,
                     "_retours": retours, "_dettes_ouvertes": lambda: {},
                     "_equipes_de_vente": lambda *_: {A: ["Jamel Aloui"]},
                     "_montants": lambda *_: {A: {"ht_e": 1000, "ht": 1000, "ttc": 1190, "ttc_e": 1190}},
                     "_commandes_er": lambda *_: set(), "_livraisons_des_pros": lambda *_: {},
                     "_retours_a_verifier": lambda *_: [], "_coefficients": lambda annee: (coefficients or {}).get(annee, {})}
        with ExitStack() as stack:
            for nom, fonction in fonctions.items():
                stack.enter_context(patch.object(RP, nom, side_effect=fonction))
            stack.enter_context(patch("customization_app.pertes_prime_lecture.lire", return_value=[evenement(jour=f"{annee}-07-31")]))
            stack.enter_context(patch("customization_app.decision_perte_prime.lire_decisions", return_value={}))
            stack.enter_context(patch("customization_app.politique_paiement.situations", return_value={}))
            stack.enter_context(patch("customization_app.livraisons_prime.lire_commandes", return_value={A: suivi} if suivi else {}))
            stack.enter_context(patch("customization_app.reglements_prime.lire", return_value={A: preuves} if preuves else {}))
            stack.enter_context(patch.object(RP, "nowdate", return_value=f"{annee}-12-08"))
            lignes = RP._lignes_employe(emp, annee, f"{annee}-01-01", f"{annee}-12-31", taux=.02, config=config)
        return lignes

    def test_retour_annee_courante_ne_reduit_pas_deux_fois_prime_anterieure(self):
        """20 gagnés en 2025, retour −2 en 2026 : il reste 18 à annuler."""
        lignes = self._lignes_historiques()
        self.assertEqual(T.prime_commande(lignes, A, {}), 18)

    def test_retours_anterieurs_gardent_coefficient_de_leur_propre_trimestre(self):
        lignes = self._lignes_historiques(date_vente="2024-11-01", depuis="2024-01-01",
            retours_data=(("2025-02-01", -100), ("2026-07-01", -200)),
            coefficients={2024: {("EMP-JAMEL", "Q4"): {"coefficient": 50}},
                          2025: {("EMP-JAMEL", "Q1"): {"coefficient": 25}}})
        # Vente 20 × 50% = 10 ; retour 2025 −2 × 25% = −0,5.
        historique = next(l for l in lignes if l["type"] == "Perte")["prime_anterieure"]
        self.assertEqual(historique, 9.5)
        # Le retour 2026 −4 × 75% = −3 intervient une seule fois.
        self.assertEqual(T.prime_commande(lignes, A, {"Q3": {"coefficient": 75}}), 6.5)

    def test_perte_2027_prime_anterieure_limitee_a_livraison_2026(self):
        for livree_en_2027 in (False, True):
            with self.subTest(livree_en_2027=livree_en_2027):
                evenements = [{"jour": "2026-05-20", "montant": 595, "part_livree_cumulee": .5}]
                if livree_en_2027:
                    evenements.append({"jour": "2027-04-15", "montant": 595, "part_livree_cumulee": 1})
                fraction = 1 if livree_en_2027 else .5
                suivi = {"commande": A, "fiable": True, "fractionnee": True, "part_livree": fraction,
                         "total_commande": 1190, "montant_livre": 1190 * fraction,
                         "frais_fixes_exclus": 0, "base": "ttc_articles_commande", "evenements": evenements,
                         "retours_exclus": [], "informations": []}
                lignes = self._lignes_historiques(date_vente="2026-05-20", retours_data=(), annee=2027,
                    au_paiement="2026-01-01", suivi=suivi,
                    preuves={"reglements": [{"jour": "2026-05-01", "montant": 1190}]})
                historique = next(l for l in lignes if l["type"] == "Perte")["prime_anterieure"]
                # 100 % payés, mais seulement 50 % livrés en 2026 : 20 × 50 %.
                # Une livraison 2027 ne doit jamais grossir l'historique 2026.
                self.assertEqual(historique, 10)


class TestCalculHtMoinsPerte(_SansBase):
    def lignes(self, part=1, taux=.02, hte=1000, montant_perte=175):
        metadata = {"ht_eligible": hte, "ht": hte, "ttc": hte * 1.19}
        return [vente(prime=3, ht_e=150, taux=taux, part=part, montants_commande=dict(metadata),
                      perte=perte(montant=montant_perte)),
                ligne_perte(taux=taux, part=part, montants_commande=dict(metadata),
                            perte=perte(montant=montant_perte))]

    def test_calcul_sur_ht_complet_pas_fraction_deja_payee(self):
        lignes = self.lignes()
        lignes.insert(1, vente(prime=1, ht_e=50, complement={"part": .05},
                              montants_commande={"ht_eligible": 1000}))
        avant = deepcopy(lignes)
        resultat = T.calcul_reduit(lignes, A, {"Q2": {"coefficient": 10}, "Q3": {"coefficient": 80}})
        self.assertEqual({k: resultat[k] for k in ("hte", "ht_eligible", "perte", "base_reduite",
                                                   "part", "taux", "coefficient", "prime_cible", "base_annuelle")},
                         {"hte": 1000, "ht_eligible": 1000, "perte": 175, "base_reduite": 825,
                          "part": 1, "taux": .02, "coefficient": 80, "prime_cible": 13.2, "base_annuelle": 825})
        self.assertEqual(lignes, avant)

    def test_part_salarie_pondere_assiette_une_fois_et_taux_est_deja_partage(self):
        jamel = T.calcul_reduit(self.lignes(part=.75, taux=.015), A, {"Q3": {"coefficient": 50}})
        autre = T.calcul_reduit(self.lignes(part=.25, taux=.005), A, {"Q3": {"coefficient": 50}})
        self.assertEqual((jamel["prime_cible"], autre["prime_cible"]), (6.188, 2.063))
        self.assertEqual((jamel["base_annuelle"], autre["base_annuelle"]), (618.75, 206.25))
        self.assertEqual(jamel["base_annuelle"] + autre["base_annuelle"], 825)

    def test_perte_superieure_au_ht_ne_cree_pas_assiette_negative(self):
        resultat = T.calcul_reduit(self.lignes(hte=100), A, {})
        self.assertEqual((resultat["base_reduite"], resultat["prime_cible"], resultat["base_annuelle"]), (0, 0, 0))

    def test_retour_visible_proratise_est_reconstitue_et_deduplique(self):
        lignes = self.lignes()
        retour = vente(type="Retour", retour="RET-1", ht_e=-100, prime=-2,
                       attente={"ht_e": -100, "prime": -2})
        lignes += [retour, deepcopy(retour)]
        resultat = T.calcul_reduit(lignes, A, {})
        self.assertEqual((resultat["ht_eligible_commande"], resultat["ht_eligible_retourne"], resultat["hte"]),
                         (1000, 200, 800))
        self.assertEqual((resultat["base_reduite"], resultat["prime_cible"]), (625, 12.5))

    def test_total_retours_historique_prime_sans_additionner_retour_visible(self):
        lignes = self.lignes()
        lignes[-1]["ht_eligible_retourne"] = 300
        lignes.append(vente(type="Retour", retour="RET-COURANT", ht_e=-100, prime=-2))
        resultat = T.calcul_reduit(lignes, A, {})
        self.assertEqual((resultat["hte"], resultat["ht_eligible_retourne"], resultat["base_reduite"]), (700, 300, 525))
        self.assertEqual(resultat["prime_cible"], 10.5)

    def test_retours_totaux_ne_ressuscitent_aucune_prime(self):
        lignes = self.lignes()
        lignes[-1]["ht_eligible_retourne"] = 1000
        resultat = T.calcul_reduit(lignes, A, {})
        self.assertEqual((resultat["hte"], resultat["base_reduite"], resultat["prime_cible"]), (0, 0, 0))

    def test_ht_inconnu_ne_devient_pas_zero_confirme(self):
        with self.assertRaisesRegex(ValueError, "HT éligible"):
            T.calcul_reduit([vente(), ligne_perte(taux=.02)], A, {})


class TestAssietteAnnuellePertes(_SansBase):
    def test_regle_1_compte_base_figee_une_fois_malgre_fragments_et_retours(self):
        lignes = [vente(ht_e=400, part=.75), vente(ht_e=100, part=.75, complement={"part": .1}),
                  ligne_perte(part=.75), ligne_perte(part=.75)]
        T.attacher(lignes, {A: decision("ht_moins_perte", -4, base_annuelle_montant=618.75, prime_cible_montant=12)})
        # Le retour n'a pas decision_perte : la commande doit néanmoins être exclue.
        lignes += [vente(type="Retour", retour="RET-1", ht_e=-50, part=.75),
                   {"commande": B, "ht_e": 100, "part": .25, "trimestre": "Q3"}]
        self.assertEqual(T.base_annuelle(lignes), 643.75)
        self.assertEqual(T.base_annuelle(list(reversed(lignes))), 643.75)

    def test_annulation_deduction_et_attente_excluent_toute_la_commande(self):
        for choix in (None, "annuler_prime", "deduire_perte"):
            with self.subTest(choix=choix):
                lignes = [vente(ht_e=1000), ligne_perte()]
                T.attacher(lignes, {A: decision(choix, 20, base_annuelle_montant=999)} if choix else {})
                lignes.append({"commande": A, "type": "Retour", "retour": "RET-1", "ht_e": -200,
                               "part": 1, "trimestre": "Q3"})
                self.assertEqual(T.base_annuelle(lignes), 0)

    def test_source_changee_ou_base_non_confirmee_ne_rentre_pas_dans_annuelle(self):
        for decision_source in (decision("ht_moins_perte", -4),
                                decision("ht_moins_perte", -4, base_annuelle_montant=825, source_empreinte="ancienne")):
            lignes = [vente(ht_e=1000), ligne_perte()]
            T.attacher(lignes, {A: decision_source})
            self.assertEqual(T.base_annuelle(lignes), 0)

    def test_legacy_sans_effet_et_commandes_normales_gardent_ancien_calcul(self):
        lignes = [vente(ht_e=1000, part=.75), ligne_perte(),
                  vente(type="Retour", retour="RET-1", ht_e=-100, part=.75),
                  {"commande": B, "ht_e": 200, "part": .25, "trimestre": "Q2"},
                  {"commande": "HORS-ANNEE", "ht_e": 9999, "part": 1, "trimestre": None}]
        T.attacher(lignes, {A: decision("sans_effet")})
        self.assertEqual(T.base_annuelle(lignes), 725)

    def test_ancienne_vente_reintroduit_uniquement_base_confirmee_annee_perte(self):
        lignes = [ligne_perte(prime_anterieure=20, montants_commande={"ht_eligible": 1000})]
        T.attacher(lignes, {A: decision("ht_moins_perte", 3.5, base_annuelle_montant=825, prime_cible_montant=16.5)})
        self.assertEqual(T.base_annuelle(lignes), 825)
        self.assertEqual(lignes[0]["prime_anterieure"], 20)


class TestApplicationHtMoinsPerte(_SansBase):
    def lignes(self, prime=3, trimestre="Q3"):
        metadata = {"ht_eligible": 1000}
        return [vente(prime=prime, trimestre=trimestre, taux=.02, part=1, montants_commande=dict(metadata)),
                ligne_perte(taux=.02, part=1, montants_commande=dict(metadata))]

    def decision_reduite(self, deduction=-13.5, **kw):
        return decision("ht_moins_perte", deduction, base_annuelle_montant=825, prime_cible_montant=16.5, **kw)

    def test_credit_remplace_prime_partielle_par_prime_cible(self):
        lignes = self.lignes()
        T.attacher(lignes, {A: self.decision_reduite()})
        s = T.appliquer(lignes, {}, synthese(montants=(0, 0, 3, 0), verses=(0, 0, 0, 0)))
        info = lignes[1]["decision_perte"]
        self.assertEqual((info["prime_commande"], info["deduction"], info["calcul_evolue"]), (3, -13.5, False))
        self.assertEqual((s["trimestres"][2]["calcule"], s["total_calcule"], s["total_deduction_pertes"]), (16.5, 16.5, -13.5))
        self.assertEqual(lignes[0]["prime"], 3)

    def test_deduction_positive_du_choix_reduit_garde_exactement_cible(self):
        lignes = self.lignes(prime=20)
        T.attacher(lignes, {A: self.decision_reduite(3.5)})
        s = T.appliquer(lignes, {}, synthese(montants=(0, 0, 20, 0), verses=(0, 0, 0, 0)))
        self.assertEqual(s["total_calcule"], 16.5)
        self.assertFalse(lignes[1]["decision_perte"]["calcul_evolue"])

    def test_credit_confirme_reste_fixe_apres_evolution_coefficient(self):
        lignes = self.lignes(prime=20)
        T.attacher(lignes, {A: self.decision_reduite(trimestre="Q4")})
        s = T.appliquer(lignes, {"Q3": {"coefficient": 80}}, synthese())
        info = lignes[1]["decision_perte"]
        self.assertEqual((info["prime_commande"], info["deduction"], info["prime_cible_confirmee"]), (16, -13.5, 16.5))
        self.assertTrue(info["calcul_evolue"])
        self.assertEqual([t["deduction_pertes"] for t in s["trimestres"]], [0, 0, 0, -13.5])
        self.assertEqual(s["total_calcule"], 413.5)

    def test_derniere_decision_remplace_sans_cumuler_ancienne_deduction(self):
        lignes = self.lignes()
        lignes.append(deepcopy(lignes[-1]))
        s = synthese(montants=(0, 0, 3, 0), verses=(0, 0, 0, 0))
        T.attacher(lignes, {A: decision("annuler_prime", 3)})
        T.appliquer(lignes, {}, s)
        self.assertEqual(s["total_calcule"], 0)
        T.attacher(lignes, {A: self.decision_reduite(name="DEC-REMPLACE")})
        T.appliquer(lignes, {}, s)
        self.assertEqual(s["total_calcule"], 16.5)
        T.appliquer(lignes, {}, s)
        self.assertEqual(s["total_calcule"], 16.5)

    def test_coefficient_perte_change_signale_evolution_meme_si_prime_origine_identique(self):
        lignes = self.lignes(trimestre="Q2")
        T.attacher(lignes, {A: self.decision_reduite()})
        s = T.appliquer(lignes, {"Q2": {"coefficient": 100}, "Q3": {"coefficient": 50}},
                        synthese(montants=(0, 3, 0, 0), verses=(0, 0, 0, 0)))
        info = lignes[-1]["decision_perte"]
        self.assertEqual((info["prime_commande"], info["prime_cible_confirmee"], info["deduction"]), (3, 16.5, -13.5))
        self.assertTrue(info["calcul_evolue"])
        self.assertEqual(s["total_calcule"], 16.5)

    def test_base_annuelle_evolue_sans_changement_cible_signale_evolution(self):
        lignes = self.lignes(trimestre="Q2")
        T.attacher(lignes, {A: decision("ht_moins_perte", 3, base_annuelle_montant=725, prime_cible_montant=0)})
        T.appliquer(lignes, {"Q2": {"coefficient": 100}, "Q3": {"coefficient": 0}}, synthese())
        self.assertTrue(lignes[-1]["decision_perte"]["calcul_evolue"])
        self.assertEqual(lignes[-1]["decision_perte"]["base_annuelle_confirmee"], 725)


class TestBlocageAvantDecision(_SansBase):
    def calculer(self, lignes, coefs=None):
        return T.appliquer(lignes, coefs or {}, RP._synthese(lignes, [], "Q4", coefs=coefs or {}))

    def test_ufuk_prime_39_275_suspendue_en_totalite_et_apercu_conserve(self):
        lignes = [vente(B, prime=39.275, ht_e=1963.745, part=1), ligne_perte(B)]
        preuve = {"reglements": [{"montant": 2645.9, "jour": "2026-11-23", "preuve": {"piece": "PE-UFUK"}}]}
        lignes[0]["preuves_paiement"] = deepcopy(preuve)
        T.attacher(lignes, {})
        s = self.calculer(lignes)
        self.assertEqual((lignes[0]["prime"], lignes[0]["ht_e"], s["total_calcule"], T.base_annuelle(lignes)), (0, 0, 0, 0))
        info = lignes[1]["decision_perte"]
        self.assertEqual((info["prime_commande"], info["prime_suspendue"], info["deduction"]), (39.275, 39.275, 0))
        self.assertEqual(s["total_deduction_pertes"], 0)
        self.assertEqual(lignes[0]["preuves_paiement"], preuve)

    def test_tous_fragments_et_retours_sans_perte_bloques_avec_coefficients(self):
        lignes = [vente(prime=10, ht_e=500, trimestre="Q2"),
                  vente(prime=6, ht_e=300, trimestre="Q3", complement={"part": .3}),
                  {"commande": A, "type": "Retour", "retour": "RET-1", "prime": -2, "ht_e": -100,
                   "trimestre": "Q3", "part": 1}, ligne_perte(),
                  {"commande": B, "prime": 7, "ht_e": 350, "trimestre": "Q3", "part": 1}]
        coefs = {"Q2": {"coefficient": 100}, "Q3": {"coefficient": 50}}
        T.attacher(lignes, {})
        for ligne in lignes[:-1]:
            self.assertEqual((ligne["prime"], ligne["ht_e"]), (0, 0))
            self.assertTrue(ligne["decision_perte"]["bloquee"])
        self.assertEqual(T.contribution_par_trimestre(lignes, A, coefs), {"Q2": 10, "Q3": 2})
        s = self.calculer(lignes, coefs)
        self.assertEqual(s["total_calcule"], 3.5)
        self.assertEqual(lignes[3]["decision_perte"]["prime_suspendue"], 12)
        self.assertEqual(T.base_annuelle(lignes), 350)

    def test_attente_rangee_sous_blocage_ne_compte_plus_dans_controle(self):
        attente = {"etat": "attente", "prime": 12, "ht_e": 600, "part": .6,
                   "prime_livraison": 12, "ht_livraison": 600}
        lignes = [vente(prime=8, ht_e=400, attente=deepcopy(attente)), ligne_perte()]
        T.attacher(lignes, {})
        self.assertNotIn("attente", lignes[0])
        self.assertEqual(lignes[0]["blocage_perte"]["attente"], attente)
        self.assertEqual(RP._controle_calcul(lignes)["prime_attente"], 0)
        self.assertEqual(RP._controle_calcul(lignes)["prime_a_verifier"], 0)

    def test_reapplication_ne_perd_pas_origine_ni_duplique_diagnostic(self):
        lignes = [vente(prime=8, ht_e=400, attente={"etat": "attente", "prime": 12, "ht_e": 600, "part": .6}),
                  ligne_perte()]
        T.attacher(lignes, {})
        avant = deepcopy(lignes)
        T.attacher(lignes, {})
        self.assertEqual(lignes, avant)
        self.assertEqual(T.prime_commande(lignes, A, {}), 8)
        self.assertEqual(len([a for a in lignes[1]["a_verifier"] if a["code"] == "perte_a_decider"]), 1)

    def test_decision_valide_reactive_origine_sans_perdre_attente(self):
        attente = {"etat": "attente", "prime": 12, "ht_e": 600, "part": .6}
        lignes = [vente(prime=8, ht_e=400, attente=deepcopy(attente)), ligne_perte()]
        T.attacher(lignes, {})
        T.attacher(lignes, {A: decision("annuler_prime", 8)})
        self.assertEqual((lignes[0]["prime"], lignes[0]["ht_e"]), (8, 400))
        self.assertEqual(lignes[0]["attente"], attente)
        self.assertTrue(all("blocage_perte" not in l and not l["decision_perte"]["bloquee"] for l in lignes))
        self.assertFalse(lignes[1]["a_verifier"])
        s = self.calculer(lignes)
        self.assertEqual(s["total_calcule"], 0)
        self.assertEqual(lignes[1]["decision_perte"]["prime_suspendue"], 0)
        self.assertEqual(s["total_deduction_pertes"], 8)

    def test_source_changee_suspend_a_nouveau_sans_rejouer_decision_ancienne(self):
        lignes = [vente(prime=8, ht_e=400), ligne_perte()]
        ancienne = decision("deduire_perte", 175)
        T.attacher(lignes, {A: ancienne})
        nouvelle_perte = T.grouper([evenement(montant=180)])[A]
        for ligne in lignes:
            ligne["perte"] = deepcopy(nouvelle_perte)
        T.attacher(lignes, {A: ancienne})
        s = self.calculer(lignes)
        self.assertEqual((s["total_calcule"], s["total_deduction_pertes"], T.base_annuelle(lignes)), (0, 0, 0))
        self.assertTrue(lignes[1]["decision_perte"]["source_modifiee"])
        self.assertEqual(lignes[1]["decision_perte"]["prime_suspendue"], 8)

    def test_historique_fige_nest_pas_repris_ni_annonce_comme_suspendu(self):
        lignes = [vente(prime=6, ht_e=300, trimestre="Q2"), ligne_perte(prime_anterieure=20)]
        T.attacher(lignes, {})
        s = self.calculer(lignes, {"Q2": {"coefficient": 50}})
        info = lignes[1]["decision_perte"]
        self.assertEqual((info["prime_commande"], info["prime_suspendue"], info["deduction"]), (23, 3, 0))
        self.assertEqual((s["total_calcule"], lignes[1]["prime_anterieure"]), (0, 20))
        T.attacher(lignes, {A: decision("annuler_prime", 23)})
        s = self.calculer(lignes, {"Q2": {"coefficient": 50}})
        self.assertEqual(s["total_calcule"], -20)

    def test_retour_annee_courante_suspendu_sans_reprise_historique_automatique(self):
        lignes = [{"commande": A, "type": "Retour", "retour": "RET-1", "prime": -2, "ht_e": -100,
                   "trimestre": "Q3", "part": 1}, ligne_perte(prime_anterieure=20)]
        T.attacher(lignes, {})
        s = self.calculer(lignes)
        self.assertEqual(s["total_calcule"], 0)
        self.assertEqual(T.contribution_par_trimestre(lignes, A, {}), {"Q3": -2})
        self.assertEqual((lignes[1]["decision_perte"]["prime_commande"], lignes[1]["decision_perte"]["prime_suspendue"]), (18, -2))

    def test_apercu_ht_moins_perte_garde_retour_original_sous_blocage(self):
        lignes = TestCalculHtMoinsPerte().lignes()
        lignes.append({"commande": A, "type": "Retour", "retour": "RET-1", "prime": -2, "ht_e": -100,
                       "attente": {"prime": -2, "ht_e": -100}, "trimestre": "Q3", "part": 1})
        avant = T.calcul_reduit(lignes, A, {})
        T.attacher(lignes, {})
        self.assertEqual(T.calcul_reduit(lignes, A, {}), avant)
        self.assertEqual(avant["base_reduite"], 625)

    def test_decision_valide_initiale_ne_change_aucune_valeur_calculee(self):
        for choix in ("ht_moins_perte", "annuler_prime", "deduire_perte", "sans_effet"):
            with self.subTest(choix=choix):
                lignes = [vente(prime=8, ht_e=400, attente={"prime": 12, "ht_e": 600, "etat": "attente"}), ligne_perte()]
                valeurs = [(l["prime"], l["ht_e"], deepcopy(l.get("attente"))) for l in lignes]
                T.attacher(lignes, {A: decision(choix)})
                self.assertEqual([(l["prime"], l["ht_e"], l.get("attente")) for l in lignes], valeurs)
                self.assertTrue(all(not l["decision_perte"]["bloquee"] for l in lignes))


if __name__ == "__main__":
    unittest.main()
