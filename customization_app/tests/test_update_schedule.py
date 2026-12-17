"""Échéanciers de maintenance (revue 03/10/2026) : prolongation, décalage par famille, familles cibles — règles pures,
puis une prolongation sur un document en mémoire."""
from __future__ import annotations

import datetime
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import relances_config as RC
from customization_app.Maintenance import update_schedule as U

FAMS = RC.familles() if False else [  # défauts, sans base
    {"code": f["code"], "libelle_sms": f["libelle_sms"], "article_entretien": f["article_entretien"], "article_type": f["article_type"],
     "groupes_machines": RC.liste(f["groupes_machines"]), "groupes_consommables": RC.liste(f["groupes_consommables"])} for f in RC.DEFAUT_FAMILLES]


def setUpModule():
    if not getattr(frappe.local, "site", None):
        unittest.enterModuleContext(patch.object(U, "log"))


def _ligne(code, date, actual=None, so=None, statut="Pending", idx=0):
    return frappe._dict(item_code=code, scheduled_date=datetime.date.fromisoformat(date), actual_date=actual,
                        custom_sales_order=so, completion_status=statut, idx=idx)


class TestProlongation(unittest.TestCase):
    def test_prochaines_dates_sautent_le_retard(self):
        d = U.prochaines_dates("2024-01-01", 6, 2, "2026-10-03")           # dernière visite il y a presque 3 ans
        self.assertEqual(d, [datetime.date(2026, 7, 1), datetime.date(2027, 1, 1)])   # au plus une période de retard
        self.assertEqual(U.prochaines_dates("2026-09-01", 6, 2, "2026-10-03"), [datetime.date(2027, 3, 1), datetime.date(2027, 9, 1)])

    def test_slots_et_extension_en_memoire(self):
        import types
        ms = types.SimpleNamespace(name="MS-TEST", items=[frappe._dict(item_code="A", periodicity="Half Yearly")],
                                   schedules=[frappe._dict(item_code="A", item_name="Osmoseur", scheduled_date=datetime.date(2026, 1, 1),
                                                           custom_sms_1=datetime.date(2026, 1, 2), custom_sms_2=datetime.date(2026, 1, 9), sales_person="X")])
        ajout = []
        ms.append = lambda champ, valeurs: ajout.append(valeurs) or ms.schedules.append(frappe._dict(valeurs))
        self.assertFalse(U.has_free_sms_slots(ms, "2026-10-03"))
        n = U.extend_schedule_for_sms(ms, extra_visits_per_item=2, aujourd_hui="2026-10-03")
        self.assertEqual(n, 2)
        self.assertEqual([a["scheduled_date"] for a in ajout], [datetime.date(2026, 7, 1), datetime.date(2027, 1, 1)])
        self.assertEqual({a["completion_status"] for a in ajout}, {"Pending"})                 # plus « En Attente »
        self.assertEqual(ajout[0]["item_name"], "Osmoseur")
        self.assertTrue(U.has_free_sms_slots(ms, "2026-10-03"))   # daté : la règle dépend du jour depuis le 25/11/2026
        self.assertEqual(U.extend_schedule_for_sms(ms, 2, "2026-10-03"), 0)                     # plus rien à ajouter


class TestProlongationParArticle(unittest.TestCase):
    """25/11/2026 : un article se prolonge dès qu'il n'a plus de visite à venir — les SMS n'y sont plus pour rien."""

    def test_une_visite_faite_sans_sms_ne_bloque_plus(self):
        # Le cas des 1 511 : un entretien fait en avance (aucun SMS) comptait comme « reste à relancer ».
        lignes = [_ligne("A", "2026-03-01", actual="2026-02-20", statut="Fully Completed"), _ligne("A", "2026-09-01")]
        self.assertEqual(U.articles_a_prolonger(lignes, "2026-11-26"), ["A"])

    def test_une_vieille_visite_jamais_relancee_ne_bloque_plus(self):
        # Depuis le 02/11, seule la visite échue la plus récente est relancée : les plus anciennes restent sans SMS.
        lignes = [_ligne("A", "2025-03-01"), _ligne("A", "2025-09-01"), _ligne("A", "2026-03-01")]
        lignes[2].update(custom_sms_1=datetime.date(2026, 3, 3), custom_sms_2=datetime.date(2026, 3, 10))
        self.assertEqual(U.articles_a_prolonger(lignes, "2026-11-26"), ["A"])

    def test_par_article_et_ce_qui_compte_comme_a_venir(self):
        lignes = [_ligne("A", "2027-03-01"), _ligne("B", "2026-09-01")]
        self.assertEqual(U.articles_a_prolonger(lignes, "2026-11-26"), ["B"])             # A a encore une visite
        fait = [_ligne("A", "2027-03-01", actual="2026-11-20", statut="Fully Completed")]
        self.assertEqual(U.articles_a_prolonger(fait, "2026-11-26"), ["A"])               # à venir mais déjà faite
        self.assertEqual(U.articles_a_prolonger([_ligne("A", "2026-11-26")], "2026-11-26"), ["A"])   # aujourd'hui : échue demain
        self.assertEqual(U.articles_a_prolonger([_ligne("A", "2026-11-27")], "2026-11-26"), [])
        sans_date = frappe._dict(item_code="C", scheduled_date=None, actual_date=None, completion_status="Pending")
        self.assertEqual(U.articles_a_prolonger([sans_date], "2026-11-26"), [])           # rien à partir de quoi prolonger
        self.assertEqual(U.articles_a_prolonger([], "2026-11-26"), [])

    def test_seul_l_article_epuise_est_prolonge(self):
        import types
        rows = [frappe._dict(item_code="A", item_name="Osmoseur", scheduled_date=datetime.date(2027, 3, 1), completion_status="Pending"),
                frappe._dict(item_code="B", item_name="Adoucisseur", scheduled_date=datetime.date(2026, 3, 1), completion_status="Fully Completed",
                             actual_date=datetime.date(2026, 2, 20), sales_person="X")]
        ms = types.SimpleNamespace(name="MS", items=[frappe._dict(item_code="A", periodicity="Half Yearly"),
                                                     frappe._dict(item_code="B", periodicity="Yearly")], schedules=rows)
        ms.append = lambda champ, v: rows.append(frappe._dict(v))
        self.assertFalse(U.has_free_sms_slots(ms, "2026-11-26"))
        self.assertEqual(U.extend_schedule_for_sms(ms, 2, "2026-11-26"), 2)
        ajoutees = [(r.item_code, str(r.scheduled_date)) for r in rows[2:]]
        self.assertEqual(ajoutees, [("B", "2027-03-01"), ("B", "2028-03-01")])           # A ne bouge pas ; B au pas annuel
        self.assertTrue(U.has_free_sms_slots(ms, "2026-11-26"))
        self.assertEqual(U.extend_schedule_for_sms(ms, 2, "2026-11-26"), 0)


class TestFluxEnDouble(unittest.TestCase):
    """26/11/2026 (relecture du lot 1) : un flux qui en double un autre chez le même client ne repart pas."""

    FAM = {"AP-5": "RO_DOM", "AP-6": "RO_DOM", "PF-10": "PF", "ADOU": "ADOU"}.get

    @staticmethod
    def _f(ms, code, realisees, a_venir=False, creation="2024-01-01"):
        return {"ms": ms, "item_code": code, "realisees": realisees, "a_venir": a_venir, "creation": creation}

    def test_couvert_par(self):
        self.assertTrue(U.couvert_par(["SO1", "SO2"], ["SO1", "SO2"]))        # Ben Salem : les mêmes commandes
        self.assertTrue(U.couvert_par(["SO1"], ["SO1", "SO2"]))
        self.assertFalse(U.couvert_par(["SO1", "SO2"], ["SO1"]))              # il a une visite de plus : son histoire
        self.assertFalse(U.couvert_par(["SO_A"], ["SO_B"]))                   # deux machines vendues séparément
        self.assertFalse(U.couvert_par(["SO_A", "SO_C"], ["SO_B", "SO_C"]))   # puis un achat commun : toujours deux machines
        self.assertFalse(U.couvert_par([], ["SO1"]))                          # rien ne le prouve
        self.assertTrue(U.couvert_par(["SO1", "main:2025-01-15"], ["SO1", "main:2025-01-15"]))   # Ambassade de Turky
        self.assertFalse(U.couvert_par(["SO1", "main:2025-01-15"], ["SO1", "main:2025-02-01"]))  # faite à la main, seul

    def test_flux_en_memoire_date_les_visites_faites_a_la_main(self):
        import types
        ms = types.SimpleNamespace(name="MS", creation="2024-01-01", schedules=[
            frappe._dict(item_code="A", scheduled_date=datetime.date(2025, 1, 1), actual_date=datetime.date(2025, 1, 15), custom_sales_order=None),
            frappe._dict(item_code="A", scheduled_date=datetime.date(2025, 7, 1), actual_date=datetime.date(2025, 7, 2), custom_sales_order="SO1"),
            frappe._dict(item_code="A", scheduled_date=datetime.date(2027, 1, 1))])
        f = U.flux_de_l_echeancier(ms, "2026-11-26")
        self.assertEqual(f, [{"ms": "MS", "item_code": "A", "creation": "2024-01-01", "a_venir": True,
                              "realisees": ["main:2025-01-15", "SO1"]}])

    def test_jumeau_d_un_flux_vivant_reste_gele(self):
        moi = self._f("MS-OLD", "AP-6", ["SO1", "SO2"])
        autre = self._f("MS-NEW", "AP-6", ["SO1", "SO2"], a_venir=True)
        g = U.articles_a_garder_geles("MS-OLD", ["AP-6"], [moi], [autre], self.FAM)
        self.assertIn("MS-NEW", g["AP-6"])

    def test_deux_jumeaux_geles_seul_le_plus_recent_repart(self):
        vieux = self._f("MS-1", "AP-5", ["SO1"], creation="2023-01-01")
        recent = self._f("MS-2", "AP-5", ["SO1"], creation="2023-06-01")
        self.assertIn("AP-5", U.articles_a_garder_geles("MS-1", ["AP-5"], [vieux], [recent], self.FAM))
        self.assertEqual(U.articles_a_garder_geles("MS-2", ["AP-5"], [recent], [vieux], self.FAM), {})

    def test_un_doublon_gele_laisse_repartir_celui_qui_a_plus_d_histoire(self):
        petit = self._f("MS-1", "AP-5", ["SO1"], creation="2025-01-01")
        grand = self._f("MS-2", "AP-5", ["SO1", "SO2"], creation="2023-01-01")
        self.assertIn("MS-2", U.articles_a_garder_geles("MS-1", ["AP-5"], [petit], [grand], self.FAM)["AP-5"])
        self.assertEqual(U.articles_a_garder_geles("MS-2", ["AP-5"], [grand], [petit], self.FAM), {})

    def test_deux_vraies_machines_repartent_toutes_les_deux(self):
        a = self._f("MS-A", "AP-5", ["SO_A", "SO_C"])
        b = self._f("MS-B", "AP-5", ["SO_B", "SO_C"], a_venir=True)
        self.assertEqual(U.articles_a_garder_geles("MS-A", ["AP-5"], [a], [b], self.FAM), {})

    def test_autre_famille_ne_compte_pas(self):
        moi = self._f("MS-1", "ADOU", ["SO1"])
        autre = self._f("MS-2", "AP-5", ["SO1"], a_venir=True)
        self.assertEqual(U.articles_a_garder_geles("MS-1", ["ADOU"], [moi], [autre], self.FAM), {})

    def test_porte_filtre_suit_la_machine(self):
        # Nizar Ayadi : le porte-filtre de l'échéancier de l'osmoseur ; KEMVET : un échéancier porte-filtre seul.
        pf = self._f("MS-1", "PF-10", ["SO1"])
        machine = self._f("MS-1", "AP-5", ["SO1"], a_venir=True)
        self.assertIn("porte-filtre", U.articles_a_garder_geles("MS-1", ["PF-10"], [pf, machine], [], self.FAM)["PF-10"])
        seul = self._f("MS-PF", "PF-10", ["SO9"])
        self.assertIn("MS-1", U.articles_a_garder_geles("MS-PF", ["PF-10"], [seul], [machine], self.FAM)["PF-10"])
        # Un porte-filtre sans machine chez le client repart.
        self.assertEqual(U.articles_a_garder_geles("MS-PF", ["PF-10"], [seul], [], self.FAM), {})

    def test_porte_filtre_a_cote_d_un_adoucisseur_seul_repart(self):
        # Relecture finale du 26/11/2026 : seul une machine qui le PROTÈGE (pf_protege) gèle le porte-filtre.
        pf = self._f("MS-PF", "PF-10", ["SO9"])
        adou = self._f("MS-A", "ADOU", ["SO1"], a_venir=True)
        protege = lambda fm: fm == "RO_DOM"
        self.assertEqual(U.articles_a_garder_geles("MS-PF", ["PF-10"], [pf], [adou], self.FAM, protege=protege), {})
        osmo = self._f("MS-O", "AP-5", ["SO1"], a_venir=True)
        self.assertIn("MS-O", U.articles_a_garder_geles("MS-PF", ["PF-10"], [pf], [adou, osmo], self.FAM, protege=protege)["PF-10"])

    def test_extension_saute_les_articles_geles(self):
        import types
        ms = types.SimpleNamespace(name="MS-T", flags=frappe._dict(), items=[frappe._dict(item_code="A", periodicity="Half Yearly"),
                                                                             frappe._dict(item_code="B", periodicity="Half Yearly")],
                                   schedules=[frappe._dict(item_code="A", scheduled_date=datetime.date(2026, 1, 1)),
                                              frappe._dict(item_code="B", scheduled_date=datetime.date(2026, 1, 1))])
        ajout = []
        ms.append = lambda champ, valeurs: ajout.append(valeurs) or ms.schedules.append(frappe._dict(valeurs))
        n = U.extend_schedule_for_sms(ms, 2, "2026-10-03", exclus={"B": "jumeau"})
        self.assertEqual((n, {a["item_code"] for a in ajout}), (2, {"A"}))
        self.assertEqual(ms.flags.articles_geles, {"B": "jumeau"})
        self.assertEqual(U.extend_schedule_for_sms(ms, 2, "2026-10-03", exclus={"B": "jumeau"}), 0)


class TestDecalage(unittest.TestCase):
    FAM = {"OSMO": "RO_DOM", "ADOU": "ADOUCISSEUR"}.get

    def test_vise_la_famille_et_la_plus_ancienne_en_retard(self):
        lignes = [_ligne("OSMO", "2026-03-01", actual="2026-03-02", so="SO-1", statut="Fully Completed", idx=1),
                  _ligne("OSMO", "2026-09-01", idx=2), _ligne("ADOU", "2026-09-05", idx=3), _ligne("OSMO", "2027-03-01", idx=4)]
        ref = U.ligne_a_marquer(lignes, "2026-09-04", "RO_DOM", self.FAM, "SO-2")
        self.assertEqual((ref.item_code, str(ref.scheduled_date)), ("OSMO", "2026-09-01"))      # pas l'adoucisseur du 05/09
        self.assertIsNone(U.ligne_a_marquer(lignes, "2026-03-03", "RO_DOM", self.FAM, "SO-1"))  # commande déjà appliquée
        self.assertIsNone(U.ligne_a_marquer([lignes[0]], "2026-03-03", "RO_DOM", self.FAM, "SO-9"))  # rien en attente
        self.assertEqual(U.ligne_a_marquer(lignes, "2026-03-03", "ADOUCISSEUR", self.FAM, "SO-3").item_code, "ADOU")
        # Client en retard de deux visites qui achète enfin : c'est la PLUS ANCIENNE qui est soldée (l'ancienne règle
        # prenait la plus proche, 2027-03-01, et laissait 2026-09-01 ouverte pour toujours).
        tard = [_ligne("OSMO", "2026-09-01", idx=1), _ligne("OSMO", "2027-03-01", idx=2), _ligne("OSMO", "2027-09-01", idx=3)]
        self.assertEqual(str(U.ligne_a_marquer(tard, "2027-02-20", "RO_DOM", self.FAM, "SO-4").scheduled_date), "2026-09-01")
        # Rien en retard : la prochaine à venir
        self.assertEqual(str(U.ligne_a_marquer(tard, "2026-08-01", "RO_DOM", self.FAM, "SO-5").scheduled_date), "2026-09-01")

    def test_sans_famille_toutes_les_lignes(self):
        lignes = [_ligne("OSMO", "2026-09-01"), _ligne("ADOU", "2026-09-05")]
        self.assertEqual(U.ligne_a_marquer(lignes, "2026-09-05", None, self.FAM).item_code, "OSMO")   # la plus ancienne en retard

    def test_decalage_remet_a_neuf_les_visites_repoussees(self):
        import types
        rows = [_ligne("OSMO", "2025-03-01", idx=1), _ligne("OSMO", "2025-09-01", idx=2), _ligne("OSMO", "2026-03-01", idx=3)]
        for r in rows[:2]:
            r.update(custom_sms_1=datetime.date(2025, 3, 3), custom_sms_2=datetime.date(2025, 3, 10), custom_appelle=datetime.date(2025, 4, 1))
        saved = []
        ms = types.SimpleNamespace(name="MS", customer="C", items=[frappe._dict(item_code="OSMO", periodicity="Half Yearly")], schedules=rows,
                                   flags=frappe._dict(), save=lambda: saved.append(True), append=lambda champ, v: rows.append(frappe._dict(v)))
        with patch.object(U, "_famille_de_la_ligne", return_value="RO_DOM"), patch.object(U, "_reactiver_client"):
            ok = U.shift_schedule_for_delivery(ms, "2026-02-20", "SO-7", "RO_DOM", aujourd_hui="2026-10-03")
        self.assertTrue(ok and saved)
        self.assertEqual((str(rows[0].actual_date), rows[0].custom_sales_order, rows[0].completion_status), ("2026-02-20", "SO-7", "Fully Completed"))
        self.assertEqual([str(r.scheduled_date) for r in rows[:3]], ["2026-02-20", "2026-08-23", "2027-02-20"])   # + 356 j
        self.assertIsNone(rows[1].custom_sms_1) ; self.assertIsNone(rows[1].custom_appelle)                      # repoussée → neuve


class TestActivation(unittest.TestCase):
    def test_derniere_nuit_reussie_figee_meme_apres_purge_des_journaux(self):
        from customization_app.patches import suivi_entretien as migration
        heure = datetime.datetime(2026, 12, 17, 16)
        borne = datetime.datetime(2026, 12, 16, 0, 0, 54)
        with patch.object(frappe, "db", Mock()) as db, patch.object(migration, "create_custom_fields") as fields:
            db.get_default.return_value = None
            db.get_value.return_value = heure
            db.sql.return_value = [(datetime.datetime(2026, 12, 17, 1), '{}'),
                                   (datetime.datetime(2026, 12, 17), '{"nuit":{"dernier_passage":{"errors":1}}}'),
                                   (borne, '{"nuit":{"dernier_passage":{"errors":0}}}')]
            migration.execute()
            db.set_default.assert_called_once_with(U.CLE_ACTIVATION, str(borne))
            self.assertIn("Quantité à contrôler", fields.call_args.args[0]["Sales Order"][0]["options"])
            db.get_default.return_value = str(borne)
            migration.execute()
            self.assertEqual(U.debut_suivi(), borne)
            self.assertEqual(db.sql.call_count, 1)
            db.get_default.return_value = None
            db.sql.return_value = [(borne, None)]
            self.assertEqual(U.debut_suivi(), borne)
            db.sql.return_value = []
            self.assertEqual(U.debut_suivi(), datetime.datetime(2026,12,17))

    def test_commande_soldee_au_bureau_pendant_la_nuit(self):
        with patch.object(frappe, "db", Mock()) as db, patch.object(U, "update_maintenance_schedule") as traiter:
            db.get_value.return_value = frappe._dict(docstatus=1, custom_suivi_entretien=U.AP.SOLDE)
            jour = datetime.datetime(2026, 12, 17)
            vente = {"sales_order":"SO", "livraison_creee_le":jour}
            self.assertEqual(U.traiter_commande(vente, {}, FAMS, {}, activation=jour), (False, "rien"))
            self.assertTrue(db.get_value.call_args.kwargs["for_update"])
            traiter.assert_not_called()

    def test_vente_en_attente_sans_reprise_des_anciennes_visites(self):
        vente = {"sales_order":"SO", "livraison_creee_le": datetime.datetime(2026, 12, 16, 17)}
        activation = datetime.datetime(2026, 12, 17, 8)
        with patch.object(frappe, "db", Mock()) as db, \
                patch.object(U, "create_maintenance_for_machines", return_value=True) as creer, \
                patch.object(U, "update_maintenance_schedule", return_value="update") as appliquer:
            db.get_value.return_value = frappe._dict(docstatus=1)
            self.assertEqual(U.traiter_commande(vente, {}, FAMS, {}, activation=activation), (True, "historique"))
            creer.assert_called_once()
            appliquer.assert_not_called()
            vente["livraison_creee_le"] = activation
            self.assertEqual(U.traiter_commande(vente, {}, FAMS, {}, activation=activation), (True, "update"))
            appliquer.assert_called_once()


class TestFamilles(unittest.TestCase):
    def test_familles_cibles_et_priorite(self):
        items = [{"item_code": "C1", "item_name": "Cartouche charbon", "item_group": "Cartouches à charbon"},
                 {"item_code": "S1", "item_name": "Sel adoucisseur 25 kg", "item_group": "Consommables & Accessoires"},
                 {"item_code": "M1", "item_name": "Osmoseur", "item_group": "RO flux direct"}]             # machine : ignorée ici
        cibles, sures = U.familles_cibles(items, FAMS)
        self.assertIn("RO_DOM", cibles) ; self.assertIn("ADOUCISSEUR", cibles) ; self.assertEqual(sures, {"ADOUCISSEUR"})
        self.assertEqual(RC.famille_prioritaire(sures or cibles, FAMS), "ADOUCISSEUR")
        self.assertEqual(RC.famille_prioritaire(cibles, FAMS), "RO_DOM")                       # ordre du réglage, pas du set
        self.assertEqual(U.familles_consommable({"item_name": "Membrane 4040", "item_group": "Inconnu"}, FAMS), ["RO_IND"])
        self.assertEqual(U.familles_consommable({"item_name": "Sac de sel", "item_group": "Autre"}, FAMS), ["ADOUCISSEUR"])
        self.assertEqual(U.famille_machine({"item_group": "Filtres UV"}, FAMS), "UV")
        self.assertEqual(U.familles_consommable({"item_group": "Filtres UV", "item_name": "Lampe UV 6w"}, FAMS), ["UV"])   # indice « uv » du nom
        self.assertFalse(U.est_consommable({"item_group": "Filtres UV", "item_name": "Stérilisateur 6w"}, FAMS))  # plus un consommable

    def test_cout_commun(self):
        fam, _prix = RC.cout_entretien({"RO_IND", "RO_DOM"}, FAMS) if False else (RC.famille_prioritaire({"RO_IND", "RO_DOM"}, FAMS), None)
        self.assertEqual(fam, "RO_DOM")
        self.assertEqual(RC.liste("a, b\nc\n\nb"), ["a", "b", "c"])


class TestRattrapage(unittest.TestCase):
    """15/10/2026 : porte-filtre = pièce de rechange chez un client suivi, pas de décalage par la commande qui crée la
    machine, rattrapage limité aux commandes postérieures à la dernière visite réalisée."""

    def test_porte_filtre_machine_seulement_chez_un_client_sans_echeancier(self):
        items = [{"item_code": "PF1", "item_name": "Porte-filtre 10\"", "item_group": "Porte-filtres"},
                 {"item_code": "C1", "item_name": "Cartouche", "item_group": "Cartouches à charbon"},
                 {"item_code": "PF1", "item_name": "Porte-filtre 10\"", "item_group": "Porte-filtres"}]
        self.assertEqual(U.machines_de_la_commande(items, FAMS, client_suivi=True), [])                 # entretien : pièce
        self.assertEqual([f for _, f in U.machines_de_la_commande(items, FAMS, client_suivi=False)], ["PF"])  # vendu seul : machine, une fois
        osmo = [{"item_code": "M1", "item_name": "Osmoseur", "item_group": "RO flux direct"}] + items
        self.assertEqual([f for _, f in U.machines_de_la_commande(osmo, FAMS, client_suivi=True)], ["RO_DOM"])  # la vraie machine passe

    def test_la_commande_qui_cree_la_machine_ne_la_decale_pas(self):
        from types import SimpleNamespace as NS   # pas frappe._dict : « items » y est la méthode du dict
        neuf = NS(name="MS-NEUF", items=[NS(item_code="M1", sales_order="SO-1")])
        ancien = NS(name="MS-ANCIEN", items=[NS(item_code="M0", sales_order="SO-0")])
        self.assertEqual([m.name for m in U.echeanciers_hors_commande([neuf, ancien], "SO-1")], ["MS-ANCIEN"])
        self.assertEqual([m.name for m in U.echeanciers_hors_commande([neuf, ancien], "SO-9")], ["MS-NEUF", "MS-ANCIEN"])

    def test_commande_rattrapable_et_accessoire(self):
        self.assertTrue(U.commande_rattrapable("2026-02-10", None))
        self.assertTrue(U.commande_rattrapable("2026-02-10", "2025-08-01"))
        self.assertFalse(U.commande_rattrapable("2025-03-01", "2025-08-01"))   # l'échéancier a déjà avancé : historique
        self.assertFalse(U.commande_rattrapable("2025-08-01", "2025-08-01"))
        self.assertTrue(U.est_accessoire({"PF"}))
        self.assertFalse(U.est_accessoire({"PF", "RO_DOM"}))
        self.assertFalse(U.est_accessoire(set()))

    def test_seuls_les_codes_explicites_sont_rattaches(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        def ms(code, commande="VENTE"):
            return SimpleNamespace(items=[frappe._dict(item_code="AP-5", sales_order=commande),
                                          frappe._dict(item_code=code, sales_order="VENTE")])

        with patch.object(U, "_item", return_value={"item_group": "RO flux direct"}):
            apres = ms("F-UV-6w", "ANCIENNE")
            ensemble = ms("F-UV-6w")
            self.assertEqual(U.echeanciers_hors_commande([ensemble, apres], "VENTE", FAMS), [apres])
        for code in ("F-UV-25w", "P-F-T-10'-T-v2", "F-T33-M"):
            self.assertFalse(U.ACC.liaison(ms(code), FAMS)[1])

    def test_main_d_oeuvre_d_entretien_et_doublon_sans_histoire(self):
        cibles, sures = U.familles_cibles([{"item_code": "M-E-OD", "item_name": "Main d’œuvre entretien", "item_group": "Main d’œuvre"}], FAMS)
        self.assertEqual((cibles, sures), ({"RO_DOM"}, {"RO_DOM"}))           # entretien facturé sans consommable : reconnu
        self.assertEqual(U.familles_cibles([{"item_code": "M-I-OD", "item_group": "Main d’œuvre"}], FAMS), (set(), set()))  # installation : non
        self.assertTrue(U.doublon_sans_histoire_propre([], ["SO-1"]))
        self.assertTrue(U.doublon_sans_histoire_propre(["SO-1", "SO-2"], ["SO-1", "SO-2", "SO-3"]))   # tout déjà porté par l'osmoseur
        self.assertFalse(U.doublon_sans_histoire_propre(["SO-1", "SO-9"], ["SO-1"]))                  # SO-9 n'est que sur le doublon
        self.assertFalse(U.doublon_sans_histoire_propre([""], ["SO-1"]))                               # visite faite à la main


class TestUnEcheancierParCommande(unittest.TestCase):
    """ERPNext n'admet qu'un échéancier soumis par commande : le second (machine puis famille devinée depuis un
    consommable de la même commande) se crée sans lien de commande sur sa ligne machine (WEB1-008619, 26-27/10/2026)."""

    def setUp(self):
        if not getattr(frappe.local, "db", None):
            self.skipTest("Cet essai nécessite un site Frappe.")
        frappe.set_user("Administrator")
        frappe.db.savepoint("un_par_commande")

    def tearDown(self):
        frappe.db.rollback(save_point="un_par_commande")

    def test_second_echeancier_sans_lien_de_commande(self):
        cfg = RC.config()
        client = frappe.db.get_value("Customer", {"disabled": 0, "customer_group": ["not in", list(cfg["groupes_b2b_liste"]) or [""]]}, "name")
        so = frappe.db.get_value("Sales Order", {"docstatus": 1, "customer": client}, "name") or frappe.db.get_value("Sales Order", {"docstatus": 1}, "name")
        item = frappe.db.get_value("Item", {"disabled": 0, "is_sales_item": 1}, ["name", "item_name"], as_dict=True)
        if not (client and so and item):
            self.skipTest("données absentes")
        ligne = [{"item_code": item.name, "item_name": item.item_name, "sales_order": so}]
        premier = U._nouvel_echeancier(client, frappe.utils.nowdate(), ligne, cfg)
        self.assertEqual(premier.items[0].sales_order, so)
        self.assertEqual(U._commande_deja_portee(so), premier.name)
        second = U._nouvel_echeancier(client, frappe.utils.nowdate(), ligne, cfg)      # avant : ValidationError
        self.assertEqual(second.docstatus, 1)
        self.assertIsNone(second.items[0].sales_order)
        self.assertEqual(U._commande_deja_portee(so), premier.name)                     # toujours un seul lien
