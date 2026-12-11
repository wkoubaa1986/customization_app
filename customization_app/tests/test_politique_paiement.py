"""Politique de paiement par groupe de clients — customization_app.politique_paiement.

Lancement (jamais `bench run-tests` sur le site de dev) :
    cd sites && ../env/bin/python <lanceur> customization_app.tests.test_politique_paiement
"""
import unittest

from customization_app import politique_paiement as PP

PRO = {"jours_dette": 60, "jours_echeance": 90}          # exemples de délais pour tester le moteur, indépendants du réglage du site
QUINCAILLERIE = {"jours_dette": 15, "jours_echeance": 90}


class TestReglesPures(unittest.TestCase):
    def test_defauts_remise_15_jours_banque_60_ou_90(self):
        defauts = {groupe: {"jours_dette": dette, "jours_echeance": banque}
                   for groupe, dette, banque in PP.REGLES_DEFAUT}
        self.assertEqual(defauts, {
            "Compte Pro": {"jours_dette": 15, "jours_echeance": 90},
            "Quincaillerie": {"jours_dette": 15, "jours_echeance": 90},
            "Technicien": {"jours_dette": 15, "jours_echeance": 60},
            "Pro Grand Rayon": {"jours_dette": 15, "jours_echeance": 60},
        })
        dette = {"montant": 500, "natures": ["Dettes"]}
        pro = defauts["Compte Pro"]
        self.assertEqual(PP.juger(pro, "2026-09-11", dette=dette, aujourdhui="2026-09-26")["etat"], PP.DELAI)
        lendemain = PP.juger(pro, "2026-09-11", dette=dette, aujourdhui="2026-09-27")
        self.assertEqual((lendemain["etat"], lendemain["limite"], lendemain["retard"]),
                         (PP.HORS, "2026-09-26", 1))
        banque = PP.juger(pro, "2026-09-11", entrees_banque=[("2026-12-10", 500)], aujourdhui="2027-01-01")
        self.assertEqual((banque["etat"], banque["limite_banque"]), (PP.OK, "2026-12-10"))

    def test_base_du_plafond_compte_pro_reste_a_30_jours(self):
        from customization_app import plafonds_b2b
        jours = PP.BASE_PLAFOND_COMPTE_PRO
        client = {"name": "A", "customer_group": "Compte Pro"}
        situation = plafonds_b2b.calculer_ligne(client, 1800, 3600, jours, {"livree": 1100})
        self.assertEqual((situation["plafond_brut"], situation["plafond_calcule"]), (600, 1000))
        self.assertTrue(situation["ristourne_suspendue"])
        manuel = plafonds_b2b.calculer_ligne(client, 1800, 3600, jours, {"livree": 1100},
                                            {"manuel_actif": 1, "plafond_manuel": 2000})
        self.assertEqual(manuel["plafond_effectif"], 2000)
        self.assertFalse(manuel["ristourne_suspendue"])

    def test_regle_du_groupe(self):
        regles = {"groupes": {"Compte Pro": PRO}, "defaut": None}
        self.assertEqual(PP.regle_du_groupe(regles, "Compte Pro"), PRO)
        self.assertEqual(PP.regle_du_groupe(regles, "Individuel")["profil"], "comptant")
        for groupe in (None, "", "Autres", "Groupe sans règle"):
            self.assertEqual(PP.regle_du_groupe(dict(regles, defaut=QUINCAILLERIE), groupe)["profil"], "comptant")
        self.assertEqual(PP.regle_du_groupe(dict(regles, defaut=QUINCAILLERIE), "Technicien"), QUINCAILLERIE)
        self.assertEqual(PP.regle_du_groupe(dict(regles, defaut=QUINCAILLERIE), "Compte Pro"), PRO)
        self.assertIsNone(PP.regle_du_groupe(None, "Compte Pro"))

    def test_delai_depuis_livraison_meme_facturation_mensuelle(self):
        """La facture, même tardive ou absente, ne repousse aucune des deux limites après livraison."""
        from frappe.utils import getdate
        d = PP.depart_du_delai
        regle = {"jours_dette": 15, "jours_echeance": 100}
        dette = {"montant": 88.0, "natures": ["Dettes"]}
        for mensuel in (False, True):
            for facture in (None, "2026-09-05", "2026-09-30", "2026-10-20"):
                with self.subTest(mensuel=mensuel, facture=facture):
                    depart = d("2026-09-11", mensuel, facture)
                    self.assertEqual(depart, getdate("2026-09-11"))
                    s = PP.juger(regle, depart, dette=dette, aujourdhui="2026-10-05")
                    self.assertEqual((s["etat"], s["limite"], s["limite_banque"], s["retard"]),
                                     (PP.HORS, "2026-09-26", "2026-12-20", 9))
        self.assertEqual(d("2026-09-11"), getdate("2026-09-11"))
        for mensuel in (False, True):
            self.assertIsNone(d(None, mensuel, "2026-09-30"))
            self.assertIsNone(PP.juger(regle, d(None, mensuel, "2026-09-30"),
                                       dette=dette, aujourdhui="2026-10-05"))

    def test_especes_recues_sans_attendre_la_banque(self):
        """Espèces reçues à temps : payée ; un reliquat ancien reste hors délai après un paiement partiel."""
        self.assertFalse(PP.est_papier("Espèces"))
        for regle, jour_limite, jour_apres in (
                ({"jours_dette": 60, "jours_echeance": 100}, "2026-11-10", "2026-11-11"),
                ({"jours_dette": 15, "jours_echeance": 45}, "2026-09-26", "2026-09-27")):
            with self.subTest(regle=regle):
                depart = PP.depart_du_delai("2026-09-11", True, "2026-09-30")
                s = PP.juger(regle, depart, reglements=[(jour_limite, 500)],
                             entrees_banque=[], aujourdhui="2027-01-01")
                self.assertEqual(s["etat"], PP.OK)
                s = PP.juger(regle, depart, reglements=[(jour_limite, 490)], entrees_banque=[],
                             dette={"montant": 10.0, "natures": ["Dettes"]}, aujourdhui=jour_apres)
                self.assertEqual((s["etat"], s["motif"], s["retard"]), (PP.HORS, "dette", 1))

    def test_delais_banque_100_et_45_jours_depuis_livraison(self):
        """La banque compte depuis la livraison ; la date limite est incluse, le lendemain est tardif."""
        for delai, dernier_jour, lendemain in ((100, "2026-12-20", "2026-12-21"),
                                               (45, "2026-10-26", "2026-10-27")):
            with self.subTest(delai=delai):
                regle = {"jours_dette": 15, "jours_echeance": delai}
                depart = PP.depart_du_delai("2026-09-11", True, "2026-10-20")
                s = PP.juger(regle, depart, entrees_banque=[(dernier_jour, 500)], aujourdhui="2027-01-01")
                self.assertEqual((s["etat"], s["limite_banque"]), (PP.OK, dernier_jour))
                s = PP.juger(regle, depart, entrees_banque=[(lendemain, 500)], aujourdhui="2027-01-01")
                self.assertEqual((s["etat"], s["motif"], s["retard"]), (PP.RETARD, "banque_tard", 1))

    def test_sans_date_de_livraison_pas_de_verdict(self):
        """Une commande sans livraison validée ne démarre pas le délai à sa date de commande."""
        from unittest.mock import patch
        regles = {"groupes": {"Compte Pro": {"jours_dette": 60, "jours_echeance": 100}},
                  "defaut": None, "accords": {}}
        vente = {"commande": "SO-SANS-BL", "client": "Client mensuel", "livree_le": None}
        with patch.object(PP, "_clients", return_value={"Client mensuel": {"groupe": "Compte Pro", "mensuel": True}}), \
                patch.object(PP, "_pieces") as pieces:
            self.assertEqual(PP.situations([vente], aujourdhui="2026-12-08", r=regles), {})
            pieces.assert_not_called()

    def test_accord_de_paiement_d_un_client(self):
        """Le compromis passé avec un client passe avant la règle de son groupe, jusqu'à sa date de fin."""
        accord = {"jours_dette": 45, "jours_echeance": 0, "valable_jusqu_au": "2026-12-31", "remarque": "vu avec lui"}
        regles = {"groupes": {"Quincaillerie": QUINCAILLERIE}, "defaut": None, "accords": {"SCPS.Tn": accord, "Yuri": dict(accord, valable_jusqu_au=None)}}
        r = PP.regle_du_client(regles, "SCPS.Tn", "Quincaillerie", "2026-09-30")
        self.assertEqual((r["jours_dette"], r["accord"]), (45, True))
        self.assertEqual(PP.regle_du_client(regles, "SCPS.Tn", "Quincaillerie", "2026-12-31")["jours_dette"], 45)   # le dernier jour compte
        self.assertEqual(PP.regle_du_client(regles, "SCPS.Tn", "Quincaillerie", "2027-01-05"), QUINCAILLERIE)      # après la fin : son groupe
        self.assertEqual(PP.regle_du_client(regles, "SOMECO", "Quincaillerie", "2026-09-30"), QUINCAILLERIE)       # pas d'accord
        # Un client d'un groupe sans règle est jugé sur son accord ; sans date de fin, l'accord vaut toujours.
        self.assertTrue(PP.regle_du_client(regles, "Yuri", "Individuel", "2030-01-01")["accord"])
        self.assertEqual(PP.regle_du_client(regles, "Autre", "Individuel", "2026-09-30")["profil"], "comptant")
        # Livrée le 11/09, en dette le 15/10 : hors règle à 15 jours, dans le délai avec l'accord à 45.
        dette = {"montant": 88.0, "natures": ["Dettes"]}
        self.assertEqual(PP.juger(QUINCAILLERIE, "2026-09-11", dette=dette, aujourdhui="2026-10-15")["etat"], PP.HORS)
        self.assertEqual(PP.juger(r, "2026-09-11", dette=dette, aujourdhui="2026-10-15")["etat"], PP.DELAI)

    def test_delai_de_relance_sur_une_vente_reprise(self):
        delai = {"jours_dette": 45, "jours_echeance": 60, "valable_jusqu_au": "2026-12-10"}
        regles = {"accords": {"Client": delai}}
        nouveau_profil = {"accords": {"Client": {"profil_paiement": "livraison_30"}}}
        for marque in ("groupe_avant_grille", "parametrage_initial"):
            with self.subTest(marque=marque):
                figee = {marque: True, "profil_paiement": "livraison_7"}
                self.assertEqual(PP.regle_vente(regles, "Client", "Technicien", "2026-12-10", figee),
                                 dict(delai, accord=True))
                self.assertEqual(PP.regle_vente(regles, "Client", "Technicien", "2026-12-11", figee), figee)
                self.assertEqual(PP.regle_vente(nouveau_profil, "Client", "Technicien", "2026-12-10", figee), figee)
                self.assertEqual(PP.regle_vente({}, "Client", "Technicien", "2026-12-10", figee), figee)

        for figee in ({"accord_commande": True}, {"aramex": True}, {"profil_paiement": "livraison_7"}):
            with self.subTest(figee=figee):
                self.assertEqual(PP.regle_vente(regles, "Client", "Technicien", "2026-12-10", figee), figee)

    def test_est_papier(self):
        for mode in ("Chèque", "Traite bancaire LC", "cheque", "Traite"):
            self.assertTrue(PP.est_papier(mode), mode)
        for mode in ("Espèces", "Virement", "Carte de crédit", None, ""):
            self.assertFalse(PP.est_papier(mode), mode)

    def test_dette_encore_ouverte(self):
        j = lambda dette, jour: PP.juger(PRO, "2026-09-01", dette=dette, aujourdhui=jour)
        dette = {"montant": 300.0, "natures": ["Dettes"]}
        s = j(dette, "2026-10-15")                                                  # 44 jours : dans le délai
        self.assertEqual((s["etat"], s["reste"], s["limite"]), (PP.DELAI, 16, "2026-10-31"))
        self.assertEqual(j(dette, "2026-10-31")["etat"], PP.DELAI)                  # le dernier jour compte encore
        s = j(dette, "2026-11-23")
        self.assertEqual((s["etat"], s["motif"], s["retard"]), (PP.HORS, "dette", 23))
        # Un reste de quelques dinars (timbre, arrondi) ne met pas la vente hors règle… et sans autre fait, pas de verdict.
        self.assertIsNone(j({"montant": 0.485, "natures": ["Dettes"]}, "2026-12-31"))
        # Chèque revenu impayé : hors règle tout de suite, même dans le délai.
        s = j({"montant": 300.0, "natures": ["Chèques sans provision"]}, "2026-09-10")
        self.assertEqual((s["etat"], s["motif"], s["retard"]), (PP.HORS, "impaye", 0))

    def test_vente_soldee(self):
        j = lambda regle=QUINCAILLERIE, **k: PP.juger(regle, "2026-03-05", aujourdhui="2026-12-07", **k)
        self.assertEqual(j(reglements=[("2026-03-05", 500)])["etat"], PP.OK)        # comptant
        self.assertEqual(j(reglements=[("2026-03-20", 500)])["etat"], PP.OK)        # pile au 15e jour
        s = j(reglements=[("2026-03-05", 200), ("2026-04-22", 300)])                # le reste réglé 33 jours trop tard
        self.assertEqual((s["etat"], s["motif"], s["retard"]), (PP.RETARD, "paye_tard", 33))
        self.assertEqual(j(reglements=[("2026-03-05", 499), ("2026-06-01", 1.0)])["etat"], PP.OK)   # un timbre payé tard
        # Traite : jugée sur l'entrée en banque (90 jours), pas sur les 15 jours.
        self.assertEqual(j(entrees_banque=[("2026-06-03", 500)])["etat"], PP.OK)
        s = j(entrees_banque=[("2026-06-12", 500)])
        self.assertEqual((s["etat"], s["motif"], s["retard"], s["limite_banque"]), (PP.RETARD, "banque_tard", 9, "2026-06-03"))
        # Sans règle sur les chèques / traites, ils suivent le délai de la dette.
        s = j({"jours_dette": 15, "jours_echeance": 0}, entrees_banque=[("2026-04-01", 500)])
        self.assertEqual((s["etat"], s["retard"]), (PP.RETARD, 12))
        # Le pire des deux retards donne le motif.
        s = j(reglements=[("2026-03-25", 100)], entrees_banque=[("2026-07-03", 400)])
        self.assertEqual((s["motif"], s["retard"]), ("banque_tard", 30))

    def test_pas_de_verdict_sans_fait(self):
        self.assertIsNone(PP.juger(None, "2026-03-05", reglements=[("2026-03-05", 500)]))   # groupe sans règle
        self.assertIsNone(PP.juger(PRO, None, reglements=[("2026-03-05", 500)]))            # pas livrée
        self.assertIsNone(PP.juger(PRO, "2026-03-05"))                                      # aucun règlement retrouvé

    def test_paiement_d_une_facture_de_plusieurs_commandes(self):
        # La facture du mois : quatre commandes, dont une réglée sur elle-même (absente des dettes passées sur la facture).
        dettes = {"SO-1": 161.2, "SO-2": 759.55, "SO-4": 373.45}
        # Chaque paiement du même montant que la dette d'une commande est le sien : il ne repousse pas les autres.
        r = PP.repartir_sur_facture([("a", 161.2), ("b", 759.55), ("c", 373.45)], dettes)
        self.assertEqual(r, {"a": ["SO-1"], "b": ["SO-2"], "c": ["SO-4"]})
        # Le chèque du mois (aucun montant ne correspond) vaut pour toutes les commandes passées sur la facture…
        self.assertEqual(PP.repartir_sur_facture([("cheque", 1294.2)], dettes), {"cheque": ["SO-1", "SO-2", "SO-4"]})
        # … mais plus pour celle qu'un paiement à son montant a déjà réglée.
        r = PP.repartir_sur_facture([("a", 161.2), ("cheque", 1133.0)], dettes)
        self.assertEqual(r, {"a": ["SO-1"], "cheque": ["SO-2", "SO-4"]})
        # Deux dettes du même montant : un paiement chacune, la plus ancienne commande d'abord.
        r = PP.repartir_sur_facture([("a", 50), ("b", 50)], {"SO-9": 50, "SO-3": 50})
        self.assertEqual(r, {"a": ["SO-3"], "b": ["SO-9"]})
        # Aucune commande passée sur la facture : le paiement ne se pose sur aucune, sans rien deviner.
        self.assertEqual(PP.repartir_sur_facture([("a", 80)], {}), {"a": []})
        self.assertEqual(PP.repartir_sur_facture([], dettes), {})

    def test_un_reglement_compte_une_fois(self):
        from datetime import date
        d = lambda x: date.fromisoformat(x)
        # La caisse réécrit l'échéancier ET crée la pièce, parfois à un jour d'écart : on garde le jour de la pièce.
        self.assertEqual(PP.apparier([("2026-08-31", 700), ("2026-11-23", 34)], [("2026-09-01", 700), ("2026-11-23", 34)]),
                         [(d("2026-09-01"), 700), (d("2026-11-23"), 34)])
        self.assertEqual(PP.apparier([("2026-04-21", 775)], []), [(d("2026-04-21"), 775)])      # sans pièce : l'échéancier
        self.assertEqual(PP.apparier([], [("2026-04-21", 775)]), [(d("2026-04-21"), 775)])      # sans échéancier : la pièce
        # Deux règlements du même montant, une seule pièce : l'autre ligne reste.
        self.assertEqual(PP.apparier([("2026-04-30", 500), ("2026-05-30", 500)], [("2026-05-02", 500)]),
                         [(d("2026-05-02"), 500), (d("2026-05-30"), 500)])

    def test_resume_et_clients(self):
        s = lambda etat, **k: dict({"etat": etat}, **k)
        r = PP.resume([s(PP.OK), s(PP.OK), s(PP.DELAI), s(PP.HORS), s(PP.RETARD), None])
        self.assertEqual((r["total"], r["dans_la_regle"], r["hors"], r["retard"], r["taux"]), (5, 3, 1, 1, 60.0))
        self.assertIsNone(PP.resume([])["taux"])
        par = PP.clients_hors_regle([
            {"client": "A", "montant": 100.0, "situation": s(PP.HORS, retard=12, motif="dette")},
            {"client": "A", "montant": 50.5, "situation": s(PP.HORS, retard=40, motif="impaye")},
            {"client": "A", "montant": 900.0, "situation": s(PP.DELAI)},
            {"client": "B", "montant": 70.0, "situation": s(PP.DELAI)},
            {"client": "C", "montant": 70.0, "situation": None}])
        self.assertEqual(par, {"A": {"ventes": 2, "retard": 40, "montant": 150.5, "impaye": True}})


class TestSurLeSite(unittest.TestCase):
    """Sur la copie du site : les verdicts se tiennent avec les dettes de « Relance paiements »."""

    def setUp(self):
        import frappe
        if not frappe.db or not frappe.db.exists("DocType", "Config Prime Politique Paiement"):
            self.skipTest("réglage absent de ce site")
        frappe.flags.pop("_prime_dettes", None)

    def test_ventes_en_dette_jugees(self):
        import frappe
        from customization_app import rapport_prime as RP
        regles = PP.regles()
        if not PP.a_des_regles(regles):
            self.skipTest("aucune politique de paiement réglée sur ce site")
        dettes = RP._dettes_ouvertes()
        ventes = PP.ventes_en_dette()
        self.assertEqual({v["commande"] for v in ventes}, set(dettes))
        groupes = dict(frappe.db.sql("SELECT name, customer_group FROM `tabCustomer`"))
        for v in ventes:
            s, ventilation = v["situation"], v["ventilation"]
            regle = PP.regle_du_client(regles, v["client"], groupes.get(v["client"]))
            self.assertLessEqual(abs(ventilation["total"] - dettes[v["commande"]]["montant"]), .0011)
            self.assertAlmostEqual(ventilation["total"], sum(ventilation[k] for k in ("livree", "non_livree", "a_rapprocher")), places=3)
            self.assertAlmostEqual(ventilation["livree"], ventilation.get("livree_non_datee", 0)
                                   + sum(l["montant"] for l in ventilation["livraisons"]), places=3)
            if not regle and not ventilation.get("livree_non_datee"):
                self.assertIsNone(s)
            else:
                self.assertIn(s["etat"], (PP.DELAI, PP.HORS, "a_rapprocher", "a_verifier", "non_livree",
                                          "sous_seuil", "suivi_facture"))
                if s["etat"] == "suivi_facture":
                    self.assertEqual((s["type_profil"], s["montant_hors"]), ("facture", 0))
                self.assertLessEqual(s["montant_hors"], sum(l["montant"] for l in ventilation["livraisons"]) + .001)
            for lot in ventilation["livraisons"]:
                self.assertEqual(str(frappe.db.get_value("Delivery Note", lot["bl"], "posting_date")), str(lot["jour"]))
        clients = [{"customer": c} for c in {v["client"] for v in ventes}]
        PP.completer_relance(clients)
        hors = {c["customer"]: c["hors_regle"] for c in clients if c["hors_regle"]}
        self.assertEqual(hors, PP.clients_hors_regle(ventes))

    def test_paiement_porte_par_la_facture(self):
        """« Il y a des commandes liées à des factures, le paiement devient lié à une facture » : le paiement d'une
        facture de plusieurs commandes, sans commande notée, est retrouvé pour les commandes passées sur la facture."""
        import frappe
        from frappe.utils import add_days, flt
        from customization_app import rapport_prime as RP

        if not frappe.db.has_column("Payment Entry", "custom_source_sales_order"):
            self.skipTest("champ absent de ce site")
        exclus = tuple(set(PP.PORTEFEUILLES) | set(PP.COMPTES_DETTE)
                       | set(frappe.get_all("Account", filters={"account_name": RP.COMPTE_PERTE}, pluck="name")))
        pieces = frappe.db.sql("""
            SELECT pe.name, pe.party, pe.posting_date, pe.remarks, r.reference_name AS facture, r.allocated_amount AS montant
            FROM `tabPayment Entry` pe JOIN `tabPayment Entry Reference` r ON r.parent = pe.name
            WHERE pe.docstatus = 1 AND pe.payment_type = 'Receive' AND pe.party_type = 'Customer'
              AND r.reference_doctype = 'Sales Invoice' AND IFNULL(pe.custom_source_sales_order, '') = ''
              AND IFNULL(pe.mode_of_payment, '') NOT IN %s AND pe.paid_to NOT IN %s AND r.allocated_amount >= %s
            ORDER BY pe.posting_date DESC LIMIT 300""", (PP.MODES_HORS, exclus, PP.SEUIL), as_dict=True)
        vues = 0
        for piece in pieces:
            commandes = frappe.db.sql_list("""SELECT DISTINCT sales_order FROM `tabSales Invoice Item`
                                              WHERE parent = %s AND IFNULL(sales_order, '') != ''""", piece.facture)
            if len(commandes) < 2 or RP.commande_d_une_dette(None, piece.remarks, commandes):
                continue
            sur_facture = set(frappe.db.sql_list("""
                SELECT parent FROM `tabPayment Schedule` WHERE parenttype = 'Sales Order' AND parent IN %s
                  AND mode_of_payment = 'Dette non payée' GROUP BY parent HAVING SUM(payment_amount) >= %s""",
                                                 (tuple(commandes), PP.SEUIL)))
            payes, papiers = PP._pieces(tuple(commandes), (piece.party,), add_days(piece.posting_date, -PP.AVANCE_JOURS))
            recues = {c for c in commandes
                      if any(abs(flt(l[1]) - flt(piece.montant)) < 0.005 for l in payes.get(c, []) + papiers.get(c, []))}
            self.assertLessEqual(recues, sur_facture, piece.name)     # jamais sur une commande réglée sur elle-même
            if sur_facture:
                self.assertTrue(recues, piece.name)                   # le paiement n'est plus perdu
                regles = PP.derniers_reglements(tuple(recues), (piece.party,), add_days(piece.posting_date, -PP.AVANCE_JOURS))
                self.assertEqual(set(regles), recues)
                vues += 1
            if vues >= 5:
                break
        if not vues:
            self.skipTest("aucune facture de plusieurs commandes payée sans commande notée sur ce site")

    def test_accorder_puis_retirer(self):
        """Sur le site, SANS TRACE : l'accord posé change le verdict du client, le retirer le remet à la règle du groupe."""
        import frappe
        ventes = [v for v in PP.ventes_en_dette() if (v["situation"] or {}).get("etat") == PP.HORS and not v["situation"]["accord"]]
        if not ventes:
            self.skipTest("aucune vente hors règle sur ce site")
        impayes = {v["client"] for v in ventes if v["situation"].get("motif") == "impaye"}
        negociables = [v for v in ventes if v["client"] not in impayes
                       and not v["ventilation"]["a_rapprocher"] and not v["ventilation"].get("livree_non_datee")
                       and v["situation"].get("motif") == "dette"]
        if not negociables:
            self.skipTest("aucune dette sans incident bancaire pour tester un délai négociable")
        v = max(negociables, key=lambda x: x["situation"]["retard"])
        frappe.db.savepoint("essai_accord")
        try:
            a = PP.accorder(v["client"], 9999, 0, None, "essai du test")
            self.assertEqual((a["jours_dette"], a["remarque"]), (9999, "essai du test"))
            self.assertTrue(a["accorde_par"])
            apres = next(x for x in PP.ventes_en_dette() if x["commande"] == v["commande"])["situation"]
            self.assertEqual((apres["etat"], apres["accord"]), (PP.DELAI, True))
            clients = [{"customer": v["client"]}]
            PP.completer_relance(clients)
            self.assertTrue(clients[0]["accord"]["actif"])
            self.assertIsNone(clients[0]["hors_regle"])
            self.assertRaises(frappe.ValidationError, PP.accorder, v["client"], 30, 0, None, "  ")      # sans explication : refusé
            PP.retirer_accord(v["client"])
            retour = next(x for x in PP.ventes_en_dette() if x["commande"] == v["commande"])["situation"]
            self.assertEqual((retour["etat"], retour["accord"]), (PP.HORS, False))
        finally:
            frappe.db.rollback(save_point="essai_accord")
            frappe.clear_cache(doctype="Config Prime")

    def test_sans_regle_rien_n_est_juge(self):
        vide = {"groupes": {}, "defaut": None}
        self.assertEqual(PP.situations([{"commande": "X", "client": "Y", "livree_le": "2026-01-01"}], r=vide), {})


if __name__ == "__main__":
    unittest.main()
