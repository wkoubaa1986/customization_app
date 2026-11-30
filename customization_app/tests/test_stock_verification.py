"""Stock par entrepôt — réapprovisionnement (seuils) et vérification des stocks d'employés (01/10/2026).
Règles pures d'abord ; puis le circuit complet dans un savepoint (le cron commite : on le contourne)."""
from __future__ import annotations

import json
import unittest

from customization_app import stock_entrepots as S


class TestRegles(unittest.TestCase):
    def test_prochaine_date(self):
        self.assertEqual(S.prochaine_date("Jeudi", "2026-10-01"), "2026-10-01")     # jeudi → aujourd'hui
        self.assertEqual(S.prochaine_date("Vendredi", "2026-10-01"), "2026-10-02")
        self.assertEqual(S.prochaine_date("Mercredi", "2026-10-01"), "2026-10-07")  # la semaine suivante
        self.assertEqual(S.prochaine_date("Lundi", "2026-10-04"), "2026-10-05")

    def test_heure(self):
        import datetime
        self.assertEqual(S._heure(datetime.timedelta(hours=9)), "09:00")           # Time lu en base
        self.assertEqual(S._heure(datetime.timedelta(hours=10, minutes=30)), "10:30")
        self.assertEqual(S._heure("9:00:00"), "09:00")
        self.assertEqual(S._heure(None), "08:45")                                   # une heure à partir de 8 h 45 (20/11/2026)
        self.assertEqual((S.HEURE_VERIFICATION, S.DUREES_MIN[S.DUREE_VERIFICATION]), ("08:45", 60))

    def test_ecarts(self):
        lignes = [{"qte_systeme": 10, "qte_comptee": 8, "taux": 2.5},      # −2 × 2,5 = −5 (manquant)
                  {"qte_systeme": -1, "qte_comptee": 0, "taux": 10},       # +1 × 10 = +10
                  {"qte_systeme": 3, "qte_comptee": 3, "taux": 1},         # juste
                  {"qte_systeme": 3, "qte_comptee": None, "taux": 1},      # pas compté : ignoré
                  {"qte_systeme": 3, "qte_comptee": "", "taux": 1}]
        b = S.calculer_ecarts(lignes)
        self.assertEqual((b["nb_comptes"], b["nb_ecarts"], b["valeur_ecarts"], b["valeur_manquants"]), (3, 2, 5.0, 5.0))
        self.assertEqual([l["ecart"] for l in lignes], [-2, 1, 0, None, None])


class TestEtapeSurLaTache(unittest.TestCase):
    """Ce que la tâche du calendrier écrit tant que la vérification n'est pas acceptée par les deux."""

    def test_libelle_etape(self):
        self.assertEqual(S.libelle_etape("En cours", "Sadok", "Hedi"), "à compter par Sadok")
        self.assertEqual(S.libelle_etape("En cours"), "à compter")
        self.assertEqual(S.libelle_etape("À valider", "Sadok", "Hedi"), "comptée — à valider par Hedi")
        self.assertEqual(S.libelle_etape("À valider", "Sadok", ""), "comptée — à valider par le responsable")
        self.assertEqual(S.libelle_etape("À confirmer", "Sadok", "Hedi"), "validée — à confirmer par Sadok")
        self.assertEqual(S.libelle_etape("Terminée", "Sadok", "Hedi"), "")          # terminée : plus d'étape, la tâche est verte
        self.assertEqual(S.libelle_etape("Annulée", "Sadok", "Hedi"), "")

    def test_fiche_renvoyee_dit_combien_recompter(self):
        # 24/11/2026 : la fiche de Radhouan renvoyée pour 2 articles disait « à compter », comme une fiche neuve.
        self.assertEqual(S.libelle_etape("En cours", "Radhouan", "Hedi", 2), "2 article(s) à recompter par Radhouan")
        self.assertEqual(S.libelle_etape("En cours", "", "", 1), "1 article(s) à recompter")
        self.assertEqual(S.libelle_etape("À valider", "Radhouan", "Hedi", 2), "comptée — à valider par Hedi")

    def test_liste_courte(self):
        self.assertEqual(S._liste_courte(["a", "b"]), "a, b")
        self.assertEqual(S._liste_courte(["a", "b", "c", "d"], 2), "a, b et 2 autre(s)")
        self.assertEqual(S._liste_courte(["a", None, ""]), "a")

    def test_sans_tache(self):
        self.assertEqual(S.etapes_des_taches([]), {})
        self.assertEqual(S.etapes_des_taches([None, ""]), {})


class TestFichesCouvertes(unittest.TestCase):
    """30/11/2026 — « Hedhi et Sadok ont fait la vérification et la tâche n'est pas terminée » : leur comptage, accepté
    à 09:50, avait fermé la fiche du 23/11 restée ouverte ; celle du jour restait « à compter ». Un comptage accepté
    clôt aussi les rendez-vous échus et jamais commencés du même stock."""

    SADOK, BADIS = "Stock Sadok Bouziri - A&S", "Stock Badis Nasri - A&S"

    def fiche(self, nom, date, statut=S.EN_COURS, entrepot=None, nb_comptes=0):
        return {"name": nom, "entrepot": entrepot or self.SADOK, "statut": statut, "date": date, "nb_comptes": nb_comptes}

    def couvertes(self, autres, jour="2026-11-30"):
        return S.fiches_couvertes({"name": "VERIF-21", "entrepot": self.SADOK}, autres, jour)

    def test_la_fiche_du_jour_jamais_commencee_est_couverte(self):
        self.assertEqual(self.couvertes([self.fiche("VERIF-23", "2026-11-30")]), ["VERIF-23"])
        # Plusieurs semaines en retard : tous les rendez-vous échus du stock, pas seulement le dernier.
        self.assertEqual(self.couvertes([self.fiche("VERIF-22", "2026-11-23"), self.fiche("VERIF-23", "2026-11-30")]),
                         ["VERIF-22", "VERIF-23"])

    def test_ce_qui_n_est_pas_couvert(self):
        autres = [
            self.fiche("VERIF-21", "2026-11-23"),                                # la fiche acceptée elle-même
            self.fiche("VERIF-24", "2026-12-07"),                                # rendez-vous de la semaine prochaine
            self.fiche("VERIF-25", "2026-11-30", entrepot=self.BADIS),           # un autre stock
            self.fiche("VERIF-26", "2026-11-30", nb_comptes=12),                 # déjà commencée : des quantités saisies
            self.fiche("VERIF-27", "2026-11-30", statut=S.A_VALIDER),            # comptée, attend une signature
            self.fiche("VERIF-28", "2026-11-30", statut=S.A_CONFIRMER),
            self.fiche("VERIF-29", "2026-11-30", statut=S.TERMINEE),
            self.fiche("VERIF-30", None),                                        # sans date : on n'y touche pas
        ]
        self.assertEqual(self.couvertes(autres), [])

    def test_le_jour_compte_pas_l_heure(self):
        # Acceptée un mardi : la fiche du lundi (échue la veille) est couverte, celle du lundi suivant non.
        autres = [self.fiche("VERIF-23", "2026-11-30"), self.fiche("VERIF-24", "2026-12-07")]
        self.assertEqual(self.couvertes(autres, "2026-12-01"), ["VERIF-23"])
        self.assertEqual(self.couvertes(autres, "2026-11-29"), [])              # comptée la veille du rendez-vous


class TestModeleCible(unittest.TestCase):
    def test_fusion(self):
        existant = {"A": 2.0, "B": 5.0}
        modele = {"B": 3.0, "C": 4.0}
        self.assertEqual(S.fusionner_cible(existant, modele), {"A": 2.0, "B": 5.0, "C": 4.0})            # B garde sa quantité
        self.assertEqual(S.fusionner_cible(existant, modele, remplacer=True), {"A": 2.0, "B": 3.0, "C": 4.0})
        self.assertEqual(S.fusionner_cible({}, modele), modele)
        self.assertEqual(S.fusionner_cible(existant, {}), existant)


class TestCircuit(unittest.TestCase):
    ENTREPOT = "Stock Sadok Bouziri - A&S"

    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        if not frappe.db.exists("Employee", {"custom_warehouse": self.ENTREPOT, "status": "Active"}):
            self.skipTest("pas d'employé pour cet entrepôt")
        frappe.db.savepoint("verif")
        # Pas de fiche « En cours » parasite : le circuit en ouvre une.
        for n in frappe.get_all(S.VERIF, filters={"entrepot": self.ENTREPOT, "statut": "En cours"}, pluck="name"):
            frappe.db.set_value(S.VERIF, n, "statut", "Terminée", update_modified=False)

    def tearDown(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="verif")

    def test_ouverture_comptage_cloture_sans_mouvement(self):
        import frappe
        nom = S.ouvrir_verification(self.ENTREPOT, "2026-10-01", avec_taches=True)
        v = frappe.get_doc(S.VERIF, nom)
        self.assertEqual(v.statut, "En cours")
        self.assertFalse(v.lignes)                                              # pas de photo à la création (rendez-vous d'avance)
        self.assertTrue(v.tache_employe)                                        # l'employé du stock
        self.assertEqual(S.ouvrir_verification(self.ENTREPOT, "2026-10-01"), nom)   # une seule fiche par date
        self.assertEqual(S.commencer_verification(self.ENTREPOT), nom)          # « Compter maintenant » reprend la fiche ouverte
        S.detail_verification(nom)                                              # première ouverture : photographie
        v = frappe.get_doc(S.VERIF, nom)
        self.assertTrue(v.lignes)
        l0, l1 = v.lignes[0], v.lignes[1]
        stock_avant = frappe.db.get_value("Bin", {"item_code": l1.item_code, "warehouse": self.ENTREPOT}, "actual_qty")
        comptes = {l0.item_code: {"qte_comptee": l0.qte_systeme}, l1.item_code: {"qte_comptee": l1.qte_systeme + 2, "commentaire": "en plus"}}
        # L'employé du stock compte lui-même (un responsable qui compte à sa place fait l'autre circuit, cf.
        # TestDoubleValidationVerif.test_compte_par_un_responsable_l_employe_accepte).
        emp = frappe.db.get_value("Employee", {"custom_warehouse": self.ENTREPOT, "status": "Active"}, "user_id")
        frappe.set_user(emp)
        r = S.enregistrer_verification(nom, json.dumps(comptes))
        self.assertEqual((r["nb_comptes"], r["nb_ecarts"]), (2, 1))
        r = S.terminer_verification(nom, json.dumps(comptes), note="test")
        frappe.set_user("Administrator")
        self.assertEqual(r["statut"], "À valider")                              # 1re validation : le comptage
        self.assertAlmostEqual(r["valeur_ecarts"], round(2 * l1.taux, 3), places=3)
        # La tâche du calendrier reste OUVERTE tant que les deux n'ont pas accepté (23/11/2026) : elle dit l'étape,
        # et elle ne se clôture pas à la main.
        self.assertEqual(frappe.db.get_value("Tache de travail", v.tache_employe, "status"), "Open")
        etape = S.etapes_des_taches([v.tache_employe])[v.tache_employe]
        self.assertEqual((etape["verification"], etape["statut"]), (nom, "À valider"))
        self.assertTrue(etape["etape"].startswith("comptée — à valider par "))
        tache = frappe.get_doc("Tache de travail", v.tache_employe)
        tache.status = "Completed"
        with self.assertRaises(frappe.ValidationError):
            tache.save(ignore_permissions=True)
        # le stock ne bouge PAS avant la validation du responsable
        self.assertEqual(frappe.db.get_value("Bin", {"item_code": l1.item_code, "warehouse": self.ENTREPOT}, "actual_qty"), stock_avant)
        r = S.valider_verification(nom)                                         # validation du responsable
        self.assertEqual(r["statut"], "À confirmer")
        self.assertEqual(frappe.db.get_value("Tache de travail", v.tache_employe, "status"), "Open")
        self.assertTrue(S.etapes_des_taches([v.tache_employe])[v.tache_employe]["etape"].startswith("validée — à confirmer par "))
        frappe.set_user(emp)
        r = S.confirmer_verification(nom)                                       # accord de l'employé : rapprochement
        frappe.set_user("Administrator")
        self.assertEqual(r["statut"], "Terminée")
        # l'accord des deux : la tâche est terminée, EN VERT, et ne porte plus d'étape
        from customization_app.api import STATUS_COLORS
        self.assertEqual(frappe.db.get_value("Tache de travail", v.tache_employe, ["status", "color"]), ("Completed", STATUS_COLORS["Completed"]))
        self.assertEqual(S.etapes_des_taches([v.tache_employe]), {})
        self.assertTrue(r["rapprochement"])
        self.assertEqual(frappe.db.get_value("Bin", {"item_code": l1.item_code, "warehouse": self.ENTREPOT}, "actual_qty"), stock_avant + 2)
        self.assertEqual([h["name"] for h in S.historique_verifications(self.ENTREPOT)][0], nom)
        with self.assertRaises(frappe.ValidationError):
            S.terminer_verification(nom)                                        # déjà terminée

    def test_le_cron_cree_la_prochaine_de_chaque_stock_dans_la_semaine(self):
        """Les rendez-vous de la semaine à venir existent d'avance : la prochaine occurrence du jour réglé,
        aujourd'hui compris, avec ses tâches ; rejouer le cron ne crée rien de plus."""
        import frappe
        from frappe.utils import nowdate
        cfg = S.config_verification()
        actives = [l for l in cfg["lignes"] if l["actif"]]
        if not actives:
            self.skipTest("aucune vérification planifiée dans le réglage")
        vrai_commit = frappe.db.commit
        frappe.db.commit = lambda *a, **k: None                                 # le cron commite : pas dans un test
        try:
            manquantes = [l for l in actives if not frappe.db.exists(S.VERIF, {"entrepot": l["entrepot"], "date": S.prochaine_date(l["jour"], nowdate())})]
            crees = S.planifier_verifications()
            self.assertEqual(len(crees), len(manquantes))
            for n in crees:
                v = frappe.get_doc(S.VERIF, n)
                self.assertTrue(v.tache_employe and v.tache_responsable)       # les deux tâches, créées d'avance
                tache = frappe.get_doc("Tache de travail", v.tache_employe)
                self.assertIn("Vérification stock", tache.titre or "")         # pas de « null » au calendrier
                self.assertEqual((tache.ends_on - tache.starts_on).total_seconds(), 3600)   # 1 heure par défaut
                self.assertFalse(v.lignes)                                     # photo du stock au premier comptage
            for l in actives:
                self.assertTrue(frappe.db.exists(S.VERIF, {"entrepot": l["entrepot"], "date": S.prochaine_date(l["jour"], nowdate())}))
            self.assertEqual(S.planifier_verifications(), [])
        finally:
            frappe.db.commit = vrai_commit

    def test_un_employe_ne_voit_que_son_stock(self):
        import frappe
        emp = frappe.db.get_value("Employee", {"custom_warehouse": ["is", "set"], "status": "Active",
                                               "name": ["!=", frappe.db.get_value("Employee", {"custom_warehouse": self.ENTREPOT}, "name")]},
                                  ["user_id", "custom_warehouse"], as_dict=True)
        if not emp or not emp.user_id or S.est_responsable(emp.user_id):
            self.skipTest("pas d'employé non responsable avec un stock")
        frappe.set_user(emp.user_id)
        self.assertEqual([s["entrepot"] for s in S.verifications_etat()["stocks"]], [emp.custom_warehouse])
        with self.assertRaises(frappe.PermissionError):
            S.commencer_verification(self.ENTREPOT)
        with self.assertRaises(frappe.PermissionError):
            S.planifier_maintenant()

    def test_solde_a_reapprovisionner(self):
        import frappe
        seuil = S.seuils().get(self.ENTREPOT)
        if not seuil:
            self.skipTest("pas de seuil réglé pour cet entrepôt")
        res = S.get_solde(self.ENTREPOT, a_reappro=1)
        self.assertTrue(res["articles"])
        cible = S.stock_cible(self.ENTREPOT)
        for a in res["articles"]:
            self.assertTrue(a["a_reappro"])
            if a["item_code"] in cible:                                          # la cible de l'article prime sur le seuil
                self.assertEqual((a["cible"], a["a_transferer"]), (cible[a["item_code"]], max(cible[a["item_code"]] - a["qte"], 0)))
            else:
                self.assertTrue(a["qte"] < seuil["seuil"])
                self.assertEqual(a["a_transferer"], max(seuil["cible"] - a["qte"], 0))
        self.assertEqual(res["a_reappro"], len(res["articles"]))
        sans = S.get_solde(self.ENTREPOT)
        self.assertTrue(all(abs(a["qte"]) > 0 for a in sans["articles"]))     # sans filtre : stock non nul seulement


class TestListeArticles(unittest.TestCase):
    """« Coller une liste » dans un stock cible : lecture pure des lignes, puis résolution contre les articles."""

    def test_parser(self):
        p = S.parser_liste_articles
        self.assertEqual(p("C-10'-CTO 10\nCartouche, UDF 10'\t5\nPF-10' x 3\n- A-C\n\n  "), [
            ("C-10'-CTO", 10.0), ("Cartouche, UDF 10'", 5.0), ("PF-10'", 3.0), ("A-C", 1.0)])
        self.assertEqual(p("C-10'-CTO;2,5\nM-80-V × 4", qte_defaut=7), [("C-10'-CTO", 2.5), ("M-80-V", 4.0)])
        self.assertEqual(p("Pack Filtre 10\" (PP-UDF-CTO)"), [("Pack Filtre 10\" (PP-UDF-CTO)", 1.0)])  # un nom qui finit par « ) »
        self.assertEqual(p(""), [])

    def test_resolution(self):
        import frappe
        frappe.set_user("Administrator")
        suivi = frappe.db.get_value("Item", {"is_stock_item": 1, "disabled": 0, "has_variants": 0}, ["name", "item_name"], as_dict=True)
        service = frappe.db.get_value("Item", {"is_stock_item": 0, "disabled": 0}, "name")
        r = S.resoudre_liste_articles(f"{suivi.name.lower()} 3\n{suivi.item_name}\t4\n{service or ''}\nZZZ-INEXISTANT 2")
        self.assertEqual([(l["item_code"], l["qte"]) for l in r["lignes"]], [(suivi.name, 3.0)])     # dédoublonné, casse ignorée
        self.assertEqual(r["inconnus"], ["ZZZ-INEXISTANT"])
        self.assertEqual(len(r["non_suivis"]), 1 if service else 0)
        self.assertEqual(S.articles_non_suivis([suivi.name] + ([service] if service else [])), [service] if service else [])


class TestDoubleValidationVerif(unittest.TestCase):
    """Double validation (02/10/2026) : l'employé termine son comptage, un responsable AUTRE valide (ou ajuste,
    et l'employé confirme) ; le rapprochement de stock n'est passé qu'alors, sur le véhicule."""
    AKRAM = "morchediakram0@gmail.com"

    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("dv_verif")
        frappe.db.set_single_value("Stock Settings", "allow_negative_stock", 1)
        self.akram = frappe.db.get_value("Employee", {"user_id": self.AKRAM, "status": "Active"}, "name")
        if not self.akram or S.est_responsable(self.AKRAM):
            self.skipTest("pas d'employé simple avec compte")
        societe = S._societe()
        parent = frappe.db.get_value("Warehouse", {"is_group": 1, "company": societe}, "name")
        self.essai = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": "ESSAI DVV", "company": societe,
                                     "parent_warehouse": parent}).insert().name
        frappe.db.set_value("Employee", self.akram, "custom_warehouse", self.essai)
        self.items = frappe.db.sql_list("""select b.item_code from tabBin b join tabItem i on i.name = b.item_code
                                           where b.warehouse = %s and b.actual_qty > 10 and b.valuation_rate > 0
                                             and i.disabled = 0 and i.is_stock_item = 1 and i.has_variants = 0
                                           order by b.item_code limit 2""", S.magasin())
        if len(self.items) < 2:
            self.skipTest("pas assez d'articles au Magasin")
        # Stock de départ du véhicule, hors trajets du réglage (Magasin → véhicule = double validation).
        S.ecriture_transfert(S.magasin(), self.essai, [(self.items[0], 3), (self.items[1], 5)], "essai", ignore_trajets=True)

    def tearDown(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="dv_verif")

    def _qte(self, code):
        import frappe
        return frappe.db.get_value("Bin", {"item_code": code, "warehouse": self.essai}, "actual_qty")

    def _comptage(self, q1, q2):
        """Akram compte et termine → « À valider »."""
        import frappe
        i1, i2 = self.items
        nom = S.ouvrir_verification(self.essai, frappe.utils.nowdate(), avec_taches=False)
        frappe.set_user(self.AKRAM)
        S.detail_verification(nom)
        r = S.terminer_verification(nom, {i1: {"qte_comptee": q1}, i2: {"qte_comptee": q2}})
        self.assertEqual((r["statut"], r["valide_employe_par"], r["actions"]), ("À valider", "Akram", []))
        with self.assertRaises(frappe.PermissionError):
            S.valider_verification(nom)                                         # pas responsable
        frappe.set_user("Administrator")
        return nom

    def test_validation_sans_ajustement_rapproche_le_vehicule(self):
        import frappe
        i1, i2 = self.items
        nom = self._comptage(3, 4)
        self.assertEqual(self._qte(i2), 5)                                      # rien n'a bougé
        self.assertEqual(S.detail_verification(nom)["fiche"]["actions"], ["valider", "renvoyer", "annuler"])   # annuler : responsable magasin
        # une sortie ENTRE le comptage et la validation : à la validation les quantités système sont relues,
        # l'article qui a bougé PERD son comptage et la fiche repart au comptage (décision utilisateur 02/10/2026)
        S.ecriture_transfert(self.essai, S.magasin(), [(i1, 1)], "sortie entre comptage et validation", ignore_trajets=True)
        r = S.valider_verification(nom)
        self.assertEqual((r["statut"], r["renvoye"], r["a_recompter"], r["renvois"]), ("En cours", True, [i1], 1))
        l1 = next(l for l in frappe.get_doc(S.VERIF, nom).lignes if l.item_code == i1)
        self.assertEqual((l1.compte, l1.a_recompter, l1.qte_systeme), (0, 1, 2))
        self.assertIn("3.0 → 2.0", l1.commentaire)
        frappe.set_user(self.AKRAM)
        with self.assertRaises(frappe.ValidationError):                               # pas sans recompter l'article
            S.terminer_verification(nom, {i2: {"qte_comptee": 4}})
        r = S.terminer_verification(nom, {i1: {"qte_comptee": 2}, i2: {"qte_comptee": 4}})
        self.assertEqual((r["statut"], r["nb_a_recompter"]), ("À valider", 0))
        frappe.set_user("Administrator")
        r = S.valider_verification(nom)
        self.assertEqual((r["statut"], r["ajustes"]), ("À confirmer", []))      # toujours vers l'employé
        self.assertEqual(self._qte(i2), 5)
        frappe.set_user(self.AKRAM)
        r = S.confirmer_verification(nom)                                       # d'accord : validation mutuelle
        self.assertEqual((r["statut"], r["changes"]), ("Terminée", []))
        rec = frappe.get_doc("Stock Reconciliation", r["rapprochement"])
        self.assertEqual((rec.docstatus, [(x.item_code, x.qty) for x in rec.items]), (1, [(i2, 4)]))   # seul le vrai écart
        self.assertEqual((self._qte(i1), self._qte(i2)), (2, 4))
        self.assertEqual(frappe.db.get_value(S.VERIF, nom, "valide_responsable_par"), "Administrator")

    def test_la_feuille_de_comptage_montre_le_stock_du_jour(self):
        """Cas réel 06/10/2026 (stock de Mohamed Hedi Chouchane) : fiche ouverte le 02/10 avec 2 adaptateurs, un
        BL du 05/10 en sort un ; le jour du comptage, la feuille doit dire 1, pas 2."""
        import frappe
        i1, i2 = self.items
        nom = S.ouvrir_verification(self.essai, frappe.utils.nowdate(), avec_taches=False)
        frappe.set_user(self.AKRAM)
        lignes = {l["item_code"]: l for l in S.detail_verification(nom)["lignes"]}
        self.assertEqual(lignes[i1]["qte_systeme"], 3)                          # photographie à l'ouverture
        S.enregistrer_verification(nom, {i2: {"qte_comptee": 5}})               # i2 compté avant la sortie
        frappe.set_user("Administrator")
        S.ecriture_transfert(self.essai, S.magasin(), [(i1, 1), (i2, 1)], "sortie pendant le comptage", ignore_trajets=True)
        frappe.set_user(self.AKRAM)
        lignes = {l["item_code"]: l for l in S.detail_verification(nom)["lignes"]}
        self.assertEqual((lignes[i1]["qte_systeme"], lignes[i1]["qte_comptee"], lignes[i1]["a_recompter"]), (2, None, 0))
        # déjà compté puis bougé : son comptage ne vaut plus rien, à recompter
        self.assertEqual((lignes[i2]["qte_systeme"], lignes[i2]["qte_comptee"], lignes[i2]["a_recompter"]), (4, None, 1))
        r = S.terminer_verification(nom, {i1: {"qte_comptee": 2}, i2: {"qte_comptee": 4}})
        self.assertEqual((r["statut"], r["nb_ecarts"]), ("À valider", 0))       # aucun faux écart
        frappe.set_user("Administrator")

    def test_un_article_recu_apres_la_photographie_apparait_sur_la_feuille(self):
        """Cas réel 08/10/2026 (VERIF-2026-00002, stock Akram) : fiche photographiée le 02/10 avec 34 articles, le
        véhicule remis à zéro puis réapprovisionné — 39 articles en stock n'étaient pas sur la feuille."""
        import frappe
        i1, i2 = self.items
        i3 = frappe.db.sql_list("""select b.item_code from tabBin b join tabItem i on i.name = b.item_code
                                   where b.warehouse = %s and b.actual_qty > 10 and b.valuation_rate > 0
                                     and i.disabled = 0 and i.is_stock_item = 1 and i.has_variants = 0
                                     and b.item_code not in %s order by b.item_code limit 1""", (S.magasin(), (i1, i2)))
        if not i3:
            self.skipTest("pas de troisième article au Magasin")
        i3 = i3[0]
        nom = S.ouvrir_verification(self.essai, frappe.utils.nowdate(), avec_taches=False)
        frappe.set_user(self.AKRAM)
        S.enregistrer_verification(nom, {i1: {"qte_comptee": 3}})              # photographie + un comptage
        frappe.set_user("Administrator")
        S.ecriture_transfert(S.magasin(), self.essai, [(i3, 2)], "reçu pendant le comptage", ignore_trajets=True)
        frappe.set_user(self.AKRAM)
        d = S.detail_verification(nom)
        lignes = {l["item_code"]: l for l in d["lignes"]}
        self.assertEqual((lignes[i3]["qte_systeme"], lignes[i3]["qte_comptee"]), (2, None))   # ajouté, pas compté
        self.assertEqual(lignes[i1]["qte_comptee"], 3)                          # le comptage déjà fait reste
        self.assertEqual(d["fiche"]["nb_lignes"], 3)
        noms = [l["item_name"].lower() for l in d["lignes"]]
        self.assertEqual(noms, sorted(noms))                                    # ordre de la photographie
        frappe.set_user("Administrator")

    def test_compte_par_un_responsable_l_employe_accepte(self):
        """Cas réel 06/10/2026 (VERIF-2026-00001) : un responsable magasin compte le stock d'un employé et
        termine. La seconde signature revient à l'employé du stock — avant, la fiche restait « À valider » et
        l'employé ne voyait aucun bouton."""
        import frappe
        i1, i2 = self.items
        nom = S.ouvrir_verification(self.essai, frappe.utils.nowdate(), avec_taches=False)
        S.detail_verification(nom)                                              # Administrator, responsable
        r = S.terminer_verification(nom, {i1: {"qte_comptee": 3}, i2: {"qte_comptee": 4}})
        self.assertEqual((r["statut"], r["valide_responsable_par"]), ("À confirmer", "Administrator"))
        frappe.set_user(self.AKRAM)
        self.assertEqual(S.detail_verification(nom)["fiche"]["actions"], ["confirmer", "recompter"])
        self.assertEqual([x["geste"] for x in S.verifications_a_traiter() if x["name"] == nom], ["accepter"])
        r = S.confirmer_verification(nom)                                       # l'employé accepte : clôture
        self.assertEqual((r["statut"], r["changes"]), ("Terminée", []))
        self.assertEqual(self._qte(i2), 4)                                      # écart rapproché
        frappe.set_user("Administrator")

    HEDI = "hedi.ibidhi@gmail.com"      # responsable magasin, autre qu'Administrator

    def _autre_responsable(self):
        import frappe
        if not frappe.db.exists("User", self.HEDI) or not S.est_responsable(self.HEDI):
            self.skipTest("pas de second responsable magasin")
        return self.HEDI

    def test_un_autre_responsable_accepte_pour_l_employe(self):
        """Employé absent ou parti (cas réel 29/10/2026 : Akram sorti, fiche du 14/10 bloquée) : un responsable
        magasin AUTRE que le validateur accepte à sa place, la fiche le dit, le rapprochement passe."""
        import frappe
        i1, i2 = self.items
        hedi = self._autre_responsable()
        nom = self._comptage(3, 4)
        r = S.valider_verification(nom)                                         # Administrator valide tel quel
        self.assertEqual(r["statut"], "À confirmer")
        self.assertEqual(r["actions"], ["annuler"])                             # le validateur n'accepte pas pour l'employé
        with self.assertRaises(frappe.PermissionError):
            S.confirmer_verification(nom, pour_employe=1)
        frappe.set_user(hedi)
        self.assertEqual(S.detail_verification(nom)["fiche"]["actions"], ["confirmer_pour_employe", "annuler"])
        with self.assertRaises(frappe.PermissionError):
            S.confirmer_verification(nom)                                       # pas l'employé : il faut pour_employe
        r = S.confirmer_verification(nom, pour_employe=1)
        self.assertEqual((r["statut"], r["pour_employe"], r["valide_employe_par"]), ("Terminée", 1, "Hedi ibidhii"))
        self.assertIn("à la place de l’employé", frappe.db.get_value(S.VERIF, nom, "note"))
        self.assertEqual(self._qte(i2), 4)                                      # écart rapproché (5 → 4)
        frappe.set_user("Administrator")

    def test_annulation_par_un_responsable(self):
        import frappe
        i1, i2 = self.items
        nom = self._comptage(3, 4)
        frappe.set_user(self.AKRAM)
        with self.assertRaises(frappe.PermissionError):
            S.annuler_verification(nom, "essai")                                # pas responsable
        frappe.set_user("Administrator")
        r = S.annuler_verification(nom, "employé parti")
        self.assertEqual((r["statut"], r["annule_par"], r["motif_annulation"]), ("Annulée", "Administrator", "employé parti"))
        self.assertEqual(self._qte(i2), 5)                                      # rien rapproché
        self.assertIsNone(frappe.db.get_value(S.VERIF, {"entrepot": self.essai, "statut": ["in", S.OUVERTS]}, "name"))
        with self.assertRaises(frappe.ValidationError):
            S.annuler_verification(nom)                                         # déjà fermée
        noms = [x["name"] for s_ in S.verifications_etat()["stocks"] if s_["entrepot"] == self.essai for x in s_["dernieres"]]
        self.assertIn(nom, noms)                                                # visible dans l'historique du stock

    def test_patch_reprend_une_fiche_comptee_par_un_responsable(self):
        import frappe
        from customization_app.patches import verification_comptee_par_responsable as P
        i1, i2 = self.items
        nom = S.ouvrir_verification(self.essai, frappe.utils.nowdate(), avec_taches=False)
        S.detail_verification(nom)
        v = frappe.get_doc(S.VERIF, nom)                                        # l'état d'avant le correctif
        S._appliquer_comptage(v, {i1: {"qte_comptee": 3}, i2: {"qte_comptee": 5}})
        v.statut, v.valide_employe_par, v.valide_employe_le = S.A_VALIDER, "Administrator", frappe.utils.now_datetime()
        S._sauver(v)
        P.execute()
        v.reload()
        self.assertEqual((v.statut, v.valide_responsable_par, v.valide_employe_par), ("À confirmer", "Administrator", None))

    def test_ajustement_puis_confirmation_de_l_employe(self):
        import frappe
        i1, i2 = self.items
        nom = self._comptage(3, 4)
        r = S.valider_verification(nom, {i2: {"qte_comptee": 5}})               # le responsable corrige : 4 → 5
        self.assertEqual((r["statut"], len(r["ajustes"])), ("À confirmer", 1))
        l = next(x for x in frappe.get_doc(S.VERIF, nom).lignes if x.item_code == i2)
        self.assertEqual((l.ajuste, l.qte_employe, l.qte_comptee), (1, 4, 5))
        self.assertEqual(self._qte(i2), 5)                                      # toujours rien
        with self.assertRaises(frappe.PermissionError):
            S.confirmer_verification(nom)                                       # pas l'employé du stock
        frappe.set_user(self.AKRAM)
        self.assertEqual(S.detail_verification(nom)["fiche"]["actions"], ["confirmer", "recompter"])
        r = S.confirmer_verification(nom, {i2: {"qte_comptee": 4}})            # l'employé maintient 4 → retour au responsable
        self.assertEqual((r["statut"], len(r["changes"]), r["valide_responsable_par"]), ("À valider", 1, None))
        l = next(x for x in frappe.get_doc(S.VERIF, nom).lignes if x.item_code == i2)
        self.assertEqual((l.qte_comptee, l.ajuste), (4, 0))
        self.assertIn("Modifié par l’employé", l.commentaire)
        frappe.set_user("Administrator")
        r = S.valider_verification(nom)                                         # le responsable tranche : 4, tel quel
        self.assertEqual((r["statut"], r["ajustes"]), ("À confirmer", []))
        frappe.set_user(self.AKRAM)
        r = S.confirmer_verification(nom)
        self.assertEqual((r["statut"], r["valide_employe_par"]), ("Terminée", "Akram"))
        self.assertEqual(self._qte(i2), 4)                                      # rapproché sur le mot final : 4

    def test_rapprochement_direct_refuse(self):
        """Le formulaire Stock Reconciliation (ou un script) ne réécrit pas le stock d'un employé : hook
        before_submit ; seul le rapprochement posé par la clôture de la vérification passe."""
        import frappe
        i1 = self.items[0]
        societe = S._societe()
        sr = frappe.get_doc({"doctype": "Stock Reconciliation", "purpose": "Stock Reconciliation", "company": societe,
                             "expense_account": frappe.db.get_value("Company", societe, "stock_adjustment_account"),
                             "cost_center": frappe.db.get_value("Company", societe, "cost_center"),
                             "items": [{"item_code": i1, "warehouse": self.essai, "qty": 1, "valuation_rate": 1}]})
        sr.flags.ignore_permissions = True
        sr.insert()
        with self.assertRaises(frappe.ValidationError) as cm:
            sr.submit()
        self.assertIn("Akram", str(cm.exception))
        self.assertEqual(self._qte(i1), 3)                                          # rien n'a bougé
        sr.flags.depuis_verification = "essai"                                      # le laissez-passer du circuit
        sr.reload()
        sr.flags.depuis_verification = "essai"
        sr.submit()
        self.assertEqual(self._qte(i1), 1)

    def test_fiche_non_modifiable_hors_circuit(self):
        """Le formulaire /app/verification-stock ne force ni le statut, ni le comptage, ni les validations ;
        la note, elle, reste éditable."""
        import frappe
        i1, i2 = self.items
        nom = self._comptage(3, 5)
        v = frappe.get_doc(S.VERIF, nom)
        v.statut = "Terminée"
        v.flags.ignore_permissions = True
        with self.assertRaises(frappe.ValidationError):
            v.save()
        v = frappe.get_doc(S.VERIF, nom)
        next(l for l in v.lignes if l.item_code == i2).qte_comptee = 4
        v.flags.ignore_permissions = True
        with self.assertRaises(frappe.ValidationError):
            v.save()
        v = frappe.get_doc(S.VERIF, nom)
        v.note = "remarque libre"
        v.flags.ignore_permissions = True
        v.save()                                                                    # passe
        self.assertEqual(frappe.db.get_value(S.VERIF, nom, ["statut", "note"]), ("À valider", "remarque libre"))
        self.assertEqual(self._qte(i2), 5)

    def test_renvoi_au_comptage(self):
        import frappe
        i1, i2 = self.items
        nom = self._comptage(3, 4)
        r = S.renvoyer_verification(nom, motif="recompte le carton")
        self.assertEqual((r["statut"], r["renvois"], r["valide_employe_par"]), ("En cours", 1, None))
        self.assertIn("recompte", frappe.db.get_value(S.VERIF, nom, "note"))
        frappe.set_user(self.AKRAM)
        r = S.terminer_verification(nom, {i1: {"qte_comptee": 3}, i2: {"qte_comptee": 5}})
        self.assertEqual((r["statut"], r["nb_ecarts"]), ("À valider", 0))
        frappe.set_user("Administrator")
        r = S.valider_verification(nom)
        self.assertEqual(r["statut"], "À confirmer")
        frappe.set_user(self.AKRAM)
        r = S.confirmer_verification(nom)
        self.assertEqual((r["statut"], r["rapprochement"]), ("Terminée", None))


class TestAnalyseEcarts(unittest.TestCase):
    """Analyse automatique des écarts (20/10/2026) : règles pures, sans base."""

    def _ecart(self, code, ecart, groupe="G", systeme=None, nom=None):
        return {"item_code": code, "item_name": nom or code, "item_group": groupe, "ecart": ecart,
                "qte_systeme": systeme if systeme is not None else max(ecart, 0) - 1}

    def test_substitution_variante_vendue_sans_stock(self):
        # Acc020-B sorti sur BL alors que le stock était à 0 (système −1), Acc020-A manque : paire
        ecarts = [self._ecart("Acc020-B", +1, systeme=-1), self._ecart("Acc020-A", -1, systeme=2)]
        mvts = {"Acc020-B": [{"voucher_type": "Delivery Note", "voucher_no": "MAT-DN-1", "qty": -1, "date": "2026-10-19"}]}
        d = S.diagnostiquer_ecarts(ecarts, mvts, {}, "13/10/2026")
        self.assertEqual((d["Acc020-B"]["code"], d["Acc020-A"]["code"]), (S.SUBSTITUTION, S.SUBSTITUTION))
        self.assertEqual((d["Acc020-B"]["avec"], d["Acc020-A"]["avec"]), ("Acc020-A", "Acc020-B"))
        self.assertIn("MAT-DN-1", d["Acc020-B"]["texte"]); self.assertIn("Acc020-A", d["Acc020-B"]["texte"])
        self.assertIn("Acc020-B", d["Acc020-A"]["texte"])
        self.assertEqual(S.resume_analyse(d), "1 variante substituée")

    def test_substitution_par_groupe_sans_prefixe(self):
        # membranes : préfixe « M » trop court → même groupe d'articles
        ecarts = [self._ecart("M-75-Pu", +1, "Membranes", systeme=-1), self._ecart("M-50-FR", -1, "Membranes", systeme=9),
                  self._ecart("Acc004-C", -1, "Raccords", systeme=2)]
        d = S.diagnostiquer_ecarts(ecarts, {}, {}, "13/10/2026", ventes_90j={"Acc004-C": 0})
        self.assertEqual(d["M-75-Pu"]["avec"], "M-50-FR")
        self.assertEqual(d["Acc004-C"]["code"], S.SANS_DOCUMENT)
        self.assertIn("jamais sorti par BL", d["Acc004-C"]["texte"])

    def test_correction_du_comptage_precedent(self):
        ecarts = [self._ecart("Acc022-A", +3, systeme=0)]
        d = S.diagnostiquer_ecarts(ecarts, {}, {"Acc022-A": -3}, "06/10/2026")
        self.assertEqual(d["Acc022-A"]["code"], S.CORRECTION)
        self.assertIn("06/10/2026", d["Acc022-A"]["texte"])

    def test_manque_malgre_sorties_et_entree_sans_document(self):
        ecarts = [self._ecart("M-50-FR", -1, systeme=9), self._ecart("X-1", +2, "Autre", systeme=0)]
        mvts = {"M-50-FR": [{"voucher_type": "Delivery Note", "voucher_no": f"MAT-DN-{i}", "qty": -1, "date": "2026-10-14"} for i in range(5)]
                + [{"voucher_type": "Stock Reconciliation", "voucher_no": "MAT-RECO-1", "qty": 0, "date": "2026-10-13"}]}
        d = S.diagnostiquer_ecarts(ecarts, mvts, {}, "13/10/2026", ventes_90j={"M-50-FR": 35})
        self.assertEqual(d["M-50-FR"]["code"], S.APRES_SORTIES)
        self.assertIn("5 sortie(s)", d["M-50-FR"]["texte"]); self.assertIn("+2", d["M-50-FR"]["texte"])   # 3 affichés +2
        self.assertEqual(d["X-1"]["code"], S.ENTREE_SANS_DOC)
        self.assertEqual(S.resume_analyse(d), "1 manque malgré des sorties, 1 entrée sans document")

    def test_voisins_et_prefixe(self):
        self.assertEqual(S._prefixe_code("Acc020-A"), "Acc020")
        self.assertEqual(S._prefixe_code("M-50-FR"), "")
        self.assertTrue(S._voisins({"item_code": "Acc020-A", "item_group": "X"}, {"item_code": "Acc020-C", "item_group": "Y"}))
        self.assertFalse(S._voisins({"item_code": "Acc020-A", "item_group": "X"}, {"item_code": "Acc022-A", "item_group": "X"}))
        self.assertTrue(S._voisins({"item_code": "M-50-FR", "item_group": "Membranes"}, {"item_code": "M-75-Pu", "item_group": "Membranes"}))


class TestVerificationsSansObjet(unittest.TestCase):
    """31/10/2026 : une fiche planifiée d'avance restait au calendrier après la désactivation du réglage ou de
    l'utilisateur (Stock Akram) — le cron annule désormais ces fiches prévues, et ne planifie plus pour elles."""

    def test_cablage(self):
        import inspect
        src = inspect.getsource(S.planifier_verifications)
        self.assertLess(src.index("annuler_planifiees_sans_objet(aujourd)"), src.index("crees = []"))
        self.assertIn("if _motif_sans_objet(l):", src)
        for f in (S.annuler_verification, S.annuler_planifiees_sans_objet):
            self.assertIn("_annuler(", inspect.getsource(f))
        src = inspect.getsource(S.annuler_planifiees_sans_objet)
        for attendu in ('"statut": EN_COURS', '"date": [">=", aujourd]', '"nb_comptes": ["in", [0, None]]'):
            self.assertIn(attendu, src)

