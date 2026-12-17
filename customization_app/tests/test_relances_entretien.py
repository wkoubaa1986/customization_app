"""Listes et contacts du travail 86, en mémoire, sans SMS ni site."""
from datetime import date, datetime
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import liste_appels as A, liste_validation as V
from customization_app.Maintenance import contacts, creation_liste_appelle as L

JOUR = date(2026, 12, 17)
HEURE = datetime(2026, 12, 17, 9)


def ligne(**champs):
    valeurs = dict(name="L", client="C", idx=1, échéancier_dentretien="E1",
                   detail_articles='{"A":"2026-10-12"}', custom_appareils_relance='[["E1","A"],["E2","A"]]')
    return frappe._dict(dict(valeurs, **champs))


class TestSaisie(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.get_value.return_value = None
        self.enterContext(patch.object(V, "nowdate", return_value=JOUR))
        self.enterContext(patch.object(V, "now_datetime", return_value=HEURE))
        self.enterContext(patch.object(V, "_rendez_vous", return_value=1))
        self.avertir = self.enterContext(patch.object(frappe, "msgprint"))

        def refuser(message, *args):
            raise ValueError(message)
        self.enterContext(patch.object(frappe, "throw", side_effect=refuser))

    def test_case_et_compteurs_sur_toute_reponse(self):
        l = ligne(resume_appel=A.NE_REPOND_PAS, custom_tentative_le="2000-01-01")
        doc = frappe._dict(clients=[l, ligne(name="autre", client="D")], get_doc_before_save=lambda: None)
        V.controle_saisie(doc)
        self.assertEqual((l.a_été_appelé, l.custom_tentative_le, doc.nb_appels_restant, doc.nb_2_r), (1, HEURE, 1, 1))
        self.assertIn("Ligne 1", self.avertir.call_args.args[0])
        self.db.set_value.assert_called_once_with("Customer", "C", "custom_contact_entretien_le", JOUR)
        self.assertTrue(self.db.get_value.call_args.kwargs["for_update"])

    def test_rendez_vous_case_oubliee_signalee_et_reparee(self):
        self.db.get_value.side_effect = [frappe._dict(status="Open", custom_client="C", custom_type_dintervention="Entretien"), None]
        l = ligne(tache_de_travail="T", resume_appel=V.RDV_PRIS)
        doc = frappe._dict(clients=[l], get_doc_before_save=lambda: None)
        V.controle_saisie(doc)
        self.assertEqual((doc.nb_r_p, doc.nb_r_c, doc.nb_appels_restant), (1, 1, 0))
        self.assertIn("Ligne 1", self.avertir.call_args.args[0])

    def test_liaison_depuis_les_deux_ecrans(self):
        for portail in (False, True):
            l = ligne()
            doc = frappe._dict(clients=[l], name="liste", get_doc_before_save=lambda: None)
            doc.save = Mock(side_effect=lambda **kw: V.controle_saisie(doc))
            t = frappe._dict(name="T", custom_type_dintervention="Entretien", custom_client="C", status="Open")
            self.db.get_value.side_effect = [t, None]
            self.assertEqual(V.lier_rdv(doc, l, t, portail), {"liste_appelle": "liste", "ligne": "L"})
            self.assertEqual((l.tache_de_travail, l.resume_appel, l.a_été_appelé, doc.nb_appels_restant), ("T", V.RDV_PRIS, 1, 0))
            doc.save.assert_called_once_with(ignore_permissions=portail)
        self.db.commit.assert_not_called()

    def test_rendez_vous_refuse_si_la_liste_ne_peut_pas_etre_sauvee(self):
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(in_test=True), create=True))
        l = ligne()
        doc = SimpleNamespace(name="liste", docstatus=0, clients=[l], save=Mock(side_effect=ValueError("échec liste")))
        tache = SimpleNamespace(name="T", custom_type_dintervention="Entretien", set=Mock(), save=Mock())
        with patch.object(frappe, "get_doc", return_value=doc), patch.object(frappe, "new_doc", return_value=tache), \
                patch.object(frappe, "has_permission", return_value=True), patch.object(frappe, "session", frappe._dict(user="agent")):
            with self.assertRaisesRegex(ValueError, "Ligne 1"):
                V.enregistrer_rdv("liste", "L", {"custom_client": "Autre"})
            tache.save.assert_not_called()
            with self.assertRaisesRegex(ValueError, "échec liste"):
                V.enregistrer_rdv("liste", "L", {"custom_client": "C", "owner": "interdit"})
            tache.set.assert_called_once_with("custom_client", "C")
            tache.save.assert_called_once()
            self.db.commit.assert_not_called()

    def test_desaccord_tache_et_reponse(self):
        l = ligne(tache_de_travail="T", resume_appel=A.NE_REPOND_PAS)
        with self.assertRaisesRegex(ValueError, "Ligne 17"):
            V._controle_ligne(l, 17, {})
        l.resume_appel = V.RDV_PRIS
        self.db.get_value.return_value = frappe._dict(custom_client="Autre")
        with self.assertRaisesRegex(ValueError, "Ligne 17"):
            V._controle_ligne(l, 17, {})

    def test_deux_contacts_interdits_meme_sur_autre_machine(self):
        self.db.get_value.return_value = JOUR
        with self.assertRaisesRegex(ValueError, "Ligne 3"):
            V._controle_ligne(ligne(resume_appel=A.MAGASIN, échéancier_dentretien="E2"), 3, {})
        self.assertFalse(contacts.reserver("C", JOUR))
        self.db.set_value.assert_not_called()
        self.assertTrue(contacts.reserver("C", "2026-12-18"))

    def test_corriger_la_reponse_ne_compte_pas_deux_fois(self):
        avant = ligne(a_été_appelé=1, resume_appel=A.MAGASIN, custom_tentative_le=HEURE)
        apres = ligne(a_été_appelé=1, resume_appel=A.FAIT_LUI_MEME)
        V._controle_ligne(apres, 1, avant)
        self.assertEqual(apres.custom_tentative_le, HEURE)
        self.assertEqual(json.loads(apres.custom_appareils_confirmes), [["E1", "A"]])
        self.db.set_value.assert_not_called()

    def test_appareils_identiques_selection_independante(self):
        l = ligne(resume_appel=A.FAIT_LUI_MEME)
        self.assertEqual(A.appareils_confirmes(l), [("E1", "A")])
        l.custom_appareils_confirmes = '[["E2","A"]]'
        self.assertEqual(A.appareils_confirmes(l), [("E2", "A")])
        l.custom_appareils_confirmes = l.custom_appareils_relance
        self.assertEqual(A.appareils_confirmes(l), [("E1", "A"), ("E2", "A")])
        for choix in ('[["E3","A"]]', '[]', 'invalide'):
            l.custom_appareils_confirmes = choix
            with self.assertRaisesRegex(ValueError, "Ligne 4"):
                V._controle_ligne(l, 4, {})

    def test_une_seule_visite_soldee(self):
        def fiche():
            return SimpleNamespace(docstatus=1, customer="C", flags=frappe._dict(), save=Mock(),
                                   schedules=[frappe._dict(item_code="A", scheduled_date=date(2026, 1, 1))])
        fiches = {k: fiche() for k in ("E1", "E2")}
        with patch.object(frappe, "get_doc", side_effect=lambda dt, nom, **kw: fiches[nom]), \
                patch.object(A, "_deja_traite", return_value=False), patch.object(A, "_commenter_client"), \
                patch.object(A, "_tracer_echeancier"), patch("customization_app.Maintenance.update_schedule.extend_schedule_for_sms"):
            A._fait_lui_meme("C", [("E2","A")], "LISTE", JOUR)
        self.assertIsNone(fiches["E1"].schedules[0].actual_date)
        self.assertEqual(fiches["E2"].schedules[0].actual_date, JOUR)

    def test_priorite_aux_appels_du_matin(self):
        self.db.sql_list.side_effect = [["SMS"], ["APPEL"]]
        self.assertEqual(contacts.disponibles([{"client": c} for c in ("SMS","APPEL","LIBRE")], JOUR), [{"client":"LIBRE"}])
        self.db.set_value.assert_not_called()


class TestListes(unittest.TestCase):
    def test_serie_en_cours_meme_si_la_date_change(self):
        clients = {"C": dict(echeanciers={"E1":{"PF":1}, "E2":{"PF":3}}, premiere=1)}
        actifs = {("C", "E1", "PF")}
        retenus = L.sans_series_ouvertes(clients, actifs)
        self.assertEqual(retenus["C"], dict(echeanciers={"E2":{"PF":3}}, premiere=3))
        self.assertFalse(L.sans_series_ouvertes(clients, actifs | {("C","E2","PF")}))
        self.assertEqual(L.sans_series_ouvertes(clients, set()), clients)

    def test_requalification_et_rdv(self):
        with patch.object(L, "clients_requalification_a_lister", return_value=["C"]), \
                patch.object(L.RC, "clients_reportes", return_value=set()), \
                patch.object(L.partenaire_clients, "clients_geres", return_value=set()), \
                patch.object(L, "_create_liste_appel_doc") as creer:
            self.assertIsNone(L._generate_requalification_list(JOUR, {"cycles_sans_reponse":3}, {"C"}))
            creer.assert_not_called()

    def test_date_conservee_si_plafond_ou_erreur_insertion(self):
        clients = {c: dict(echeanciers={"E":{"A":JOUR}}, premiere=JOUR, secteurs="1") for c in ("C","D")}
        liste = SimpleNamespace(name="liste", flags=frappe._dict(), clients=[], insert=Mock())
        liste.append = lambda champ, d: liste.clients.append(frappe._dict(d))
        with patch.object(L.RC, "familles", return_value=[]), patch.object(frappe, "new_doc", return_value=liste), \
                patch.object(L, "_adresses"), patch.object(L, "message_info", return_value=""), patch.object(L, "log"), \
                patch.object(frappe, "db", Mock()) as db, patch.object(contacts, "occupes", return_value=set()), \
                patch.object(L, "_solder_rappels") as solder:
            db.get_value.return_value = None
            liste.insert.side_effect = ValueError()
            with self.assertRaises(ValueError):
                L._create_liste_appel_doc(JOUR, clients, L.TYPE_NORMAL, cfg={"plafond_liste":1})
            solder.assert_not_called()
            liste.clients.clear()
            liste.insert.side_effect = None
            L._create_liste_appel_doc(JOUR, clients, L.TYPE_REQUALIFICATION, cfg={"plafond_liste":1})
            solder.assert_called_once_with(["C"], JOUR)

    def test_sql_series_premier_et_second_essais(self):
        import sqlite3
        bd = sqlite3.connect(":memory:")
        self.addCleanup(bd.close)
        bd.row_factory = sqlite3.Row
        bd.executescript("""
            create table `tabListe Appelle Entretien` (name, docstatus, type_liste, liste_2iéme_relance);
            create table `tabAppelle Client` (parent, client, échéancier_dentretien, detail_articles,
                                        custom_appareils_relance, a_été_appelé, resume_appel, custom_transmis);
            insert into `tabListe Appelle Entretien` values
                ('A',0,'Normal',0), ('B',1,'Normal',0), ('C',1,'Relance',0), ('D',1,'Normal',1);
        """)
        for parent, ms, appele, transmis in [
            ("A", "Brouillon", 0, 0), ("B", "Premier", 1, 0), ("B", "Transmis", 1, 1),
            ("C", "A reprendre", 0, 0), ("C", "Terminé", 1, 0), ("D", "Ancien", 1, 0),
        ]:
            bd.execute("insert into `tabAppelle Client` values (?,?,?,?,?,?,?,?)",
                       (parent, "C", ms, ligne().detail_articles, None, appele, A.NE_REPOND_PAS, transmis))

        def requete(sql, params, as_dict):
            noms, relance, exclus, nr = params
            sql = sql.replace("in %s", "in (?)", 1).replace("not in %s", "not in (?,?)").replace("%s", "?")
            return [frappe._dict(dict(r)) for r in bd.execute(sql, (*noms, relance, *exclus, nr))]

        with patch.object(frappe, "db", Mock()) as db:
            db.sql.side_effect = requete
            self.assertEqual(L.series_ouvertes(["C"]), {("C", ms, "A") for ms in ("Brouillon", "Premier", "A reprendre")})

    def test_accessoire_lie_ne_fait_pas_un_deuxieme_choix(self):
        with patch.object(frappe, "db", Mock()) as db, patch.object(frappe, "get_doc"), \
                patch.object(L.ACC, "liaison", return_value=("A", {L.ACC.UV})):
            db.sql.return_value = [frappe._dict(customer="C", parent="E1", item_code=c, premiere=JOUR)
                                   for c in ("A", L.ACC.UV)]
            self.assertEqual(L._clients_depuis_visites_echues(["C"], JOUR)["C"]["echeanciers"], {"E1": {"A": JOUR}})

    def test_patch_du_doctype_personnalise_idempotent(self):
        from customization_app.patches import relances_entretien as patch_relances
        dt = SimpleNamespace(fields=[frappe._dict(fieldname="resume_appel")], save=Mock())
        dt.append = lambda champ, d: dt.fields.append(frappe._dict(d))
        with patch.object(frappe, "get_doc", return_value=dt), patch.object(frappe, "clear_cache"), \
                patch.object(patch_relances, "create_custom_fields") as creer:
            patch_relances.execute()
            patch_relances.execute()
        dt.save.assert_called_once_with(ignore_permissions=True)
        self.assertEqual(len(dt.fields), 5)
        self.assertEqual(set(creer.call_args.args[0]), {"Customer", "Sales Order", "Maintenance Schedule Detail"})

    def test_second_appel_differe_par_un_sms_sans_perdre_la_ligne(self):
        source = frappe._dict(name="S", type_liste=L.TYPE_NORMAL)
        liste = SimpleNamespace(name="liste", flags=frappe._dict(), clients=[], insert=Mock())
        liste.append = lambda champ, d: liste.clients.append(frappe._dict(d))
        lignes = [ligne(name="L1", client="C"), ligne(name="L2", client="D")]
        with patch.object(frappe, "db", Mock()) as db, patch.object(frappe, "new_doc", return_value=liste), \
                patch.object(frappe, "get_all", side_effect=[[source], lignes, [source], lignes]), \
                patch.object(L, "_reprises_relance", return_value=[]), patch.object(L, "log"), \
                patch.object(L, "clients_exclus_du_2e_appel", return_value=set()), \
                patch.object(L, "_toujours_a_appeler", return_value=True), patch.object(L, "_solder_rappels") as solder, \
                patch.object(L, "cases_actuelles_des_clients", return_value={}), \
                patch.object(contacts, "occupes", side_effect=[{"C"}, set()]):
            db.count.return_value = 0
            cfg = {"delai_2e_appel_jours": 3}
            L._generate_second_call_list(JOUR, set(), cfg)
            self.assertEqual([r.client for r in liste.clients], ["D"])
            self.assertEqual(db.sql.call_args.args[1], (("L2",),))
            solder.assert_called_once_with(["D"], JOUR)
            db.set_value.assert_not_called()
            lignes[1].custom_transmis = 1
            L._generate_second_call_list("2026-12-18", set(), cfg)
            self.assertEqual([r.client for r in liste.clients], ["D", "C"])
            db.set_value.assert_called_once_with(L.DOCTYPE, "S", "liste_2iéme_relance", 1, update_modified=False)

    def test_sms_apres_appel_et_succes_sur_un_seul_numero(self):
        from customization_app.Maintenance import relance_maintenance_sms as sms
        envoi = dict(customer="C", principale={"maintenance": "MS"}, visites=[{}], secteur="S")
        client = frappe._dict(customer_name="Exemple", custom_liste_telephone="")
        for nom, resultat in (("simulation_envois", False), ("_config_portail", {}), ("get_relance_config", ("", [])),
                              ("texte_appareil", ""), ("lien_rdv_pour_client", ""), ("message_relance", "Relance"),
                              ("traiter_numero_tel", ["premier", "autre"]), ("emails_du_client", []), ("log", None)):
            self.enterContext(patch.object(sms, nom, return_value=resultat))
        self.enterContext(patch.object(sms.modeles_sms, "textes", return_value={}))
        self.enterContext(patch.object(L.RC, "config", return_value={"familles": [{}]}))
        self.enterContext(patch.object(L.RC, "cout_entretien", return_value=("PF", 1)))
        self.enterContext(patch.object(L.partenaire_clients, "zones_partenaires", return_value=[]))
        with patch.object(frappe, "db", Mock()), patch.object(frappe, "get_doc", return_value=client), \
                patch.object(sms, "marquer_envoi") as marquer, patch.object(sms, "envoyer_sms_winsms") as envoyer, \
                patch.object(contacts, "reserver", side_effect=[False, True]) as reserver:
            envoyer.return_value.json.return_value = {"message": "Successfully Send"}
            sms.envoyer_et_marquer_sms([envoi], ["S"], str(JOUR), dry_run=True)
            reserver.assert_not_called()
            sms.envoyer_et_marquer_sms([envoi], ["S"], str(JOUR))
            envoyer.assert_not_called()
            marquer.assert_not_called()
            sms.envoyer_et_marquer_sms([envoi], ["S"], str(JOUR))
            envoyer.assert_called_once_with("premier", "Relance")
            marquer.assert_called_once()
