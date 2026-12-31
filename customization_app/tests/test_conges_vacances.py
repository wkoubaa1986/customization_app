"""Report N-1 et cycle de vie d'une demande. Hors site, sans base ni notifications."""
from __future__ import annotations

import unittest
from datetime import date, timedelta
from inspect import unwrap
from unittest.mock import Mock, patch

import frappe
from hrms.hr.doctype.leave_application import leave_application as hrms

from customization_app import conges_recuperations as cr
from customization_app import conges_vacances as cv
from customization_app import depart_employe, recuperation_jours as recup, rh_technicien as rh

N, REPORT = cv.VACANCES, cv.REPORT
DU, AU = "2027-01-02", "2027-01-04"
jour = date.fromisoformat


def droit(type_, reste, du="2027-01-01", au="2027-12-31"):
    return cv.Droit(type_, jour(du), jour(au), reste)


def vacances(report=1.5, solde=18):
    return [droit(N, solde), droit(REPORT, report, au="2027-03-31")]


class TestPartage(unittest.TestCase):
    def calcul(self, du=DU, au=AU, demi=None, droits=None, **kw):
        return cv.repartir(jour(du), jour(au), jour(demi) if demi else None,
                           vacances() if droits is None else droits, **kw)

    def test_trois_jours_dont_un_dimanche(self):
        parts, jours, manque = self.calcul()
        self.assertEqual((jours, manque), (3, 0))
        self.assertEqual(parts, [cv.part(REPORT, DU, "2027-01-03", "2027-01-03", 1.5),
                                 cv.part(N, "2027-01-03", AU, "2027-01-03", 1.5)])

    def test_un_jour_deux_moities(self):
        parts, jours, manque = self.calcul(au=DU, droits=vacances(0.5))
        self.assertEqual((jours, manque), (1, 0))
        self.assertEqual(parts, [cv.part(t, DU, DU, DU, 0.5) for t in (REPORT, N)])

    def test_reliquat_et_report_epuise(self):
        for reste in (0, 0.25, -1):
            self.assertEqual(self.calcul(droits=vacances(reste)), ([cv.part(N, DU, AU, None, 3)], 3, 0))
        self.assertEqual(self.calcul(droits=vacances(0.75, 0.25))[1:], (3, 2.5))

    def test_deux_attributions_du_meme_type_ne_fusionnent_pas(self):
        droits = [droit(N, 3, "2026-01-01", "2026-12-31"), droit(N, 18)]
        parts, jours, manque = self.calcul("2026-12-30", "2027-01-03", droits=droits)
        self.assertEqual((jours, manque), (5, 0))
        self.assertEqual(parts, [cv.part(N, "2026-12-30", "2026-12-31", None, 2),
                                 cv.part(N, "2027-01-01", "2027-01-03", None, 3)])
        droits[0] = droit(N, 1, "2026-01-01", "2026-12-31")
        self.assertEqual(self.calcul("2026-12-30", "2027-01-03", droits=droits)[2], 1)

    def test_mars_expiration_inclusive(self):
        parts, jours, manque = self.calcul("2027-03-30", "2027-04-02", droits=vacances(7))
        self.assertEqual((jours, manque), (4, 0))
        self.assertEqual(parts, [cv.part(REPORT, "2027-03-30", "2027-03-31", None, 2),
                                 cv.part(N, "2027-04-01", "2027-04-02", None, 2)])

    def test_priorite_a_lexpiration_puis_au_report(self):
        droits = [droit(N, 5, au="2027-01-31"), droit(REPORT, 2, au="2027-01-31")]
        self.assertEqual(self.calcul(droits=droits)[0][0]["leave_type"], REPORT)
        droits[1] = droit(REPORT, 8, au="2027-03-31")
        self.assertEqual(self.calcul(droits=droits)[0][0]["leave_type"], N)

    def test_demi_journee_et_troncon_avec_deux_moities(self):
        self.assertEqual(self.calcul(au=DU, demi=DU), ([cv.part(REPORT, DU, DU, DU, 0.5)], 0.5, 0))
        parts, jours, manque = self.calcul(demi=AU, droits=vacances(0.5))
        self.assertEqual((jours, manque), (2.5, 0))
        self.assertEqual(parts, [cv.part(REPORT, DU, DU, DU, 0.5), cv.part(N, DU, "2027-01-03", DU, 1.5),
                                 cv.part(N, AU, AU, AU, 0.5)])

    def test_calendrier_hrms_si_ferie_exclu(self):
        parts, jours, manque = self.calcul(feries={jour("2027-01-03")}, hors_feries={N, REPORT})
        self.assertEqual((jours, manque), (2, 0))
        self.assertEqual(parts, [cv.part(REPORT, DU, AU, AU, 1.5), cv.part(N, AU, AU, AU, 0.5)])


def erreur(texte, exc=frappe.ValidationError):
    raise exc(texte)


def ligne(nom, type_, debut, fin, jours, demi=None, groupe="G"):
    return frappe._dict(name=nom, employee="E", employee_name="Employé", leave_type=type_, from_date=debut, to_date=fin,
                        total_leave_days=jours, docstatus=0, status="Open", half_day=int(bool(demi)), half_day_date=demi,
                        creation=nom, flags=frappe._dict(), **{cv.CHAMP: groupe})


class HorsSite(unittest.TestCase):
    def remplacer(self, objet, nom, **kw):
        p = patch.object(objet, nom, **kw)
        self.addCleanup(p.stop)
        return p.start()

    def setUp(self):
        self.db = self.remplacer(frappe, "db", new=Mock())
        self.db.get_value.return_value = 1  # Les deux types de vacances comptent les dimanches.
        self.db.get_values.return_value = []
        self.remplacer(frappe, "get_system_settings", return_value="Banker's Rounding")
        self.remplacer(frappe, "throw", side_effect=erreur)
        self.remplacer(frappe, "session", new=frappe._dict(user="rh"))
        self.remplacer(rh, "_mon_employe", return_value=frappe._dict(name="E", leave_approver="rh"))
        self.remplacer(rh, "nowdate", return_value="2026-12-31")
        self.remplacer(frappe, "get_meta").return_value.has_field.return_value = True
        self.lire = self.remplacer(frappe, "get_all", return_value=[])
        self.doc = self.remplacer(frappe, "get_doc")
        self.gardes = self.remplacer(recup, "gardes", return_value=[])
        self.remplacer(hrms, "get_number_of_leave_days", new=unwrap(hrms.get_number_of_leave_days))


class TestApercuEtEnvoi(HorsSite):
    def setUp(self):
        super().setUp()
        self.lire.return_value = [frappe._dict(leave_type=d.type, from_date=d.du, to_date=d.au) for d in vacances()]
        self.soldes = {d.type: {"remaining_leaves": d.restants, "leaves_pending_approval": 0} for d in vacances()}
        self.details = self.remplacer(hrms, "get_leave_details",
            return_value={"leave_allocation": self.soldes, "lwps": ["Sans solde"]})
        self.crees = []
        self.doc.side_effect = self.creer

    def creer(self, valeurs):
        d = frappe._dict(valeurs)
        d.set = d.__setitem__
        d.name = str(len(self.crees) + 1)
        d.total_leave_days = hrms.get_number_of_leave_days("E", d.leave_type, d.from_date, d.to_date, d.half_day, d.half_day_date)
        d.get_doc_before_save = lambda: None
        d.insert = Mock(side_effect=lambda: cv.verifier_groupe(d, "before_validate"))
        self.crees.append(d)
        return d

    def test_apercu_a_la_date_demandee_sans_ecriture(self):
        r = unwrap(rh.apercu_demande)(DU, AU)
        self.details.assert_called_once_with("E", jour(DU))
        self.assertEqual(r["types"], [{"type": N, "restants": 19.5, "sans_solde": 0, "detail": [
            {"type": REPORT, "restants": 1.5, "jusqu_au": "2027-03-31"},
            {"type": N, "restants": 18, "jusqu_au": "2027-12-31"}]},
            {"type": "Sans solde", "restants": None, "sans_solde": 1, "detail": []}])
        self.assertEqual((r["jours"], r["manque"], r["message"]), (3, 0, None))
        self.doc.assert_not_called()
        self.db.savepoint.assert_not_called()
        self.db.set_value.assert_not_called()

    def test_attributions_ouvertes_plus_tard_dans_la_periode(self):
        self.lire.return_value.append(frappe._dict(leave_type=N, from_date="2026-01-01", to_date="2026-12-31"))
        self.details.side_effect = [{"leave_allocation": {N: {"remaining_leaves": 2, "leaves_pending_approval": 0}}, "lwps": []},
                                   self.details.return_value]
        r = unwrap(rh.apercu_demande)("2026-12-30", "2027-01-03", leave_type=N)
        self.assertEqual([p["jours"] for p in r["parts"]], [2, 1.5, 1.5])
        self.assertEqual(self.details.call_args.args[1], jour("2027-01-01"))

    def test_demande_ouverte_et_relecture_a_envoi_ancien_ecran(self):
        self.soldes[REPORT]["leaves_pending_approval"] = 1
        a = unwrap(rh.apercu_demande)(DU, leave_type=REPORT)
        self.assertEqual([p["jours"] for p in a["parts"]], [0.5, 0.5])
        self.assertEqual(a["types"][0]["restants"], 18.5)
        self.db.get_values.side_effect = lambda dt, filtres, *args, **kw: [1, 0.5] if filtres["leave_type"] == REPORT else []
        r = unwrap(rh.demander_conge)(REPORT, DU)
        self.assertEqual([p["leave_type"] for p in r["parts"]], [N])
        self.assertTrue(self.db.get_values.call_args.kwargs["for_update"])
        self.assertFalse(self.crees[0].get(cv.CHAMP))

    def test_insuffisant_sans_conversion_en_sans_solde(self):
        self.soldes[N]["remaining_leaves"] = 0
        a = unwrap(rh.apercu_demande)(DU, AU, leave_type=N)
        self.assertEqual(a["manque"], 1.5)
        self.assertIn("1,5", a["message"])
        with self.assertRaisesRegex(frappe.ValidationError, "1,5"):
            unwrap(rh.demander_conge)(N, DU, AU)
        self.doc.assert_not_called()

    def test_envoi_deux_documents_avec_droits_employee(self):
        r = unwrap(rh.demander_conge)(N, DU, AU, motif="repos")
        self.assertEqual((r["name"], r["noms"], r["jours"], r["statut"]), ("1", ["1", "2"], 3, "Open"))
        a, b = self.crees
        self.assertTrue(a[cv.CHAMP])
        self.assertEqual(a[cv.CHAMP], b[cv.CHAMP])
        for doc in self.crees:
            doc.insert.assert_called_once_with()
            self.assertEqual(doc.description, "repos")
        self.db.release_savepoint.assert_called_once()
        self.db.rollback.assert_not_called()

    def test_echec_seconde_insertion_annule_la_premiere(self):
        def inserer(v):
            d = self.creer(v)
            if d.name == "2":
                d.insert.side_effect = ValueError()
            return d
        self.doc.side_effect = inserer
        with self.assertRaises(ValueError):
            unwrap(rh.demander_conge)(N, DU, AU)
        self.db.rollback.assert_called_once_with(save_point=self.db.savepoint.call_args.args[0])
        self.assertIsNone(cv._en_cours.get())

    def test_pas_de_partage_sans_colonne(self):
        frappe.get_meta.return_value.has_field.return_value = False
        with self.assertRaisesRegex(frappe.ValidationError, "Mise à jour"):
            unwrap(rh.demander_conge)(N, DU, AU)
        self.doc.assert_not_called()

    def test_recuperation_gardee_et_sans_solde(self):
        self.gardes.return_value = ["jour"]
        a = unwrap(rh.apercu_demande)(DU, leave_type=cr.TYPE_RECUP)
        self.assertEqual(a["types"][-1]["restants"], 1)
        with patch.object(recup, "preparer_demande", return_value=["jour"]), patch.object(recup, "reserver") as reserver:
            unwrap(rh.demander_conge)(cr.TYPE_RECUP, DU)
            reserver.assert_called_once_with(["jour"], "1")
        self.gardes.return_value = []
        r = unwrap(rh.apercu_demande)(DU, AU, leave_type="Sans solde")
        self.assertNotIn(cr.TYPE_RECUP, [t["type"] for t in r["types"]])
        self.assertEqual((r["jours"], r["manque"]), (3, 0))

    def test_changement_de_date_type_ferme_et_envoi_interdit(self):
        a = unwrap(rh.apercu_demande)(DU, leave_type="Autre")
        self.assertEqual(a["types"][0]["type"], N)
        with self.assertRaises(frappe.ValidationError):
            unwrap(rh.demander_conge)("Autre", DU)
        self.doc.assert_not_called()

    def test_ferie_exclu_selon_le_type(self):
        self.db.get_value.return_value = 0
        dimanche = "2027-01-03"
        with patch("hrms.hr.utils.get_holiday_dates_for_employee", return_value=[dimanche]), \
                patch.object(hrms, "get_holidays", side_effect=lambda e, du, au, **kw: int(str(du) <= dimanche <= str(au))):
            a = unwrap(rh.apercu_demande)(DU, AU, leave_type=N)
            with self.assertRaisesRegex(frappe.ValidationError, "fériée"):
                unwrap(rh.demander_conge)(N, DU, AU, 1, dimanche)
        self.assertEqual(a["jours"], 2)
        self.assertEqual([p["jours"] for p in a["parts"]], [1.5, 0.5])

    def test_decompte_et_chevauchement_hrms_pour_toutes_les_coupures(self):
        """Vraies règles HRMS, seules les lectures des autres documents sont simulées."""
        debut = jour(DU)
        for duree in range(1, 7):
            fin = debut + timedelta(days=duree - 1)
            for position in range(-1, duree):
                demi = debut + timedelta(days=position) if position >= 0 else None
                for unites in range(2 * duree + 1):
                    parts, jours, manque = cv.repartir(debut, fin, demi, vacances(unites / 2))
                    self.assertEqual((jours, manque), (duree - (0.5 if demi else 0), 0))
                    self.assertEqual(sum(p["jours"] for p in parts), jours)
                    for p in parts:
                        d = frappe._dict(p, name="en cours", employee="E", total_leave_days=p["jours"])
                        self.assertEqual(hrms.get_number_of_leave_days("E", d.leave_type, d.from_date, d.to_date,
                                                                       d.half_day, d.half_day_date), d.total_leave_days)
                        autres = [frappe._dict(q) for q in parts if q is not p
                                  and q["to_date"] >= d.from_date and q["from_date"] <= d.to_date]
                        self.db.sql.return_value = autres
                        d.throw_overlap_error = self.fail
                        d.get_total_leaves_on_half_day = lambda: len(autres) * 0.5
                        hrms.LeaveApplication.validate_leave_overlap(d)


class TestCycle(HorsSite):
    def setUp(self):
        super().setUp()
        self.a = ligne("A", REPORT, DU, "2027-01-03", 1.5, "2027-01-03")
        self.b = ligne("B", N, "2027-01-03", AU, 1.5, "2027-01-03")
        self.docs = [self.a, self.b]
        self.db.get_values.return_value = ["B", "A"]
        self.doc.side_effect = lambda dt, name, **kw: {"A": self.a, "B": self.b}[name]
        self.remplacer(frappe, "get_roles", return_value=[cr.ROLE])
        for d in self.docs:
            d.get_doc_before_save = Mock(return_value=d.copy())
            d.submit = Mock(side_effect=lambda d=d: cv.verifier_groupe(d, "before_validate"))
            d.delete = Mock(side_effect=lambda d=d, **kw: cv.verifier_groupe(d, "on_trash"))
            d.cancel = Mock(side_effect=lambda d=d: cv.annuler_autres_parts(d))
            d.as_dict = d.copy
            d.add_comment = Mock()

    def test_validation_et_compteur_une_seule_ligne(self):
        self.lire.return_value = self.docs[::-1]
        self.remplacer(recup, "annulations_a_valider", return_value=[])
        self.remplacer(cr, "_solde_avant", side_effect=[1.5, 18])
        d, = unwrap(cr.demandes_a_valider)()
        self.assertEqual((d["name"], d["leave_type"], d["from_date"], d["to_date"]), ("A", N, DU, AU))
        self.assertEqual((d["total_leave_days"], d["half_day"]), (3, 0))
        self.assertEqual([p["solde"] for p in d["parts"]], [1.5, 18])
        compte = unwrap(cr.compteur_demandes)()
        self.assertEqual(compte["n"], 1)
        self.assertEqual(compte["apercu"][0]["jours"], 3)

    def test_etat_a_cheval_sur_aujourdhui_et_demande_simple(self):
        self.remplacer(rh, "nowdate", return_value=AU)
        self.remplacer(rh, "soldes", return_value=[])
        self.remplacer(rh, "pour_employe")
        self.remplacer(recup, "pour_employe")
        self.a.status = self.b.status = "Approved"
        self.a.docstatus = self.b.docstatus = 1
        simple = ligne("C", REPORT, DU, DU, 1, groupe=None)
        self.lire.side_effect = lambda dt, **kw: [self.a, simple, self.b] if dt == cv.DEMANDE else []
        r = rh._etat_de(frappe._dict(name="E", holiday_list="liste"))
        c, ab = r["demandes"]
        self.assertEqual((c["groupe"], c["annulable"], len(c["parts"])), ("attente", True, 1))
        self.assertEqual((c["leave_type"], c["parts"][0]["leave_type"]), (N, REPORT))
        self.assertEqual((ab["groupe"], ab["annulable"], len(ab["parts"])), ("avenir", False, 2))

    def test_demi_journee_reelle_sur_trois_parts(self):
        c = ligne("C", N, "2027-01-05", "2027-01-05", 0.5, "2027-01-05")
        d, = cv.regrouper([c, self.b, self.a])
        self.assertEqual((d.half_day, d.half_day_date, d.total_leave_days), (1, "2027-01-05", 3.5))

    def test_retrait_depuis_seconde_part(self):
        r = unwrap(rh.annuler_demande)("B")
        self.assertEqual(r, {"name": "A", "supprimee": True})
        for d in self.docs:
            d.delete.assert_called_once_with(ignore_permissions=True)

    def test_refus_et_motif_unique_pour_toute_la_periode(self):
        prevenir = self.remplacer(cr, "_prevenir_employe")
        r = unwrap(cr.traiter_demande)("B", "Rejected", "motif")
        self.assertEqual(r, {"name": "A", "statut": "Rejected"})
        for d in self.docs:
            self.assertEqual(d.status, "Rejected")
            d.submit.assert_called_once_with()
            d.add_comment.assert_called_once()
        prevenir.assert_called_once()
        demande, motif = prevenir.call_args.args
        self.assertEqual((demande.from_date, demande.to_date, motif), (DU, AU, "motif"))

    def test_accord_deux_moities_presence_entiere_une_tache(self):
        unwrap(cr.traiter_demande)("A", "Approved")
        tache = self.remplacer(cr, "_tache_absence", return_value="T")
        for d in self.docs:
            d.submit.assert_called_once_with()
            self.assertTrue(d.flags.ignore_permissions)
            self.db.exists.return_value = d is self.b
            self.lire.return_value = [frappe._dict(name="P", attendance_date=d.half_day_date,
                                                    custom_lien_in_calendrier="T" if d is self.b else None)]
            cv.completer_presence(d)
            cr.leave_application_on_submit(d)
        tache.assert_called_once_with(self.a, "2027-01-03")
        self.assertEqual(self.db.set_value.call_count, 2)
        dt, filtres, valeurs = self.db.set_value.call_args.args
        self.assertEqual((dt, filtres["leave_application"], filtres["attendance_date"]), ("Attendance", "B", "2027-01-03"))
        self.assertEqual(valeurs, {"status": "On Leave", "half_day_status": None, "modify_half_day_status": 0})

    def test_annulation_par_responsable(self):
        self.a.docstatus = self.b.docstatus = 1
        self.assertEqual(unwrap(cr.annuler_absence)("B"), {"annulees": ["A", "B"]})
        for d in self.docs:
            d.cancel.assert_called_once()
            self.assertTrue(d.flags.ignore_permissions)

    def test_demande_simple_sans_lien(self):
        self.a.pop(cv.CHAMP)
        self.a.leave_type = cr.TYPE_RECUP
        self.a.docstatus = 1
        self.assertEqual(unwrap(cr.annuler_absence)("A"), {"annulees": ["A"]})
        self.db.get_values.assert_not_called()
        self.b.cancel.assert_not_called()

    def test_formulaire_standard_sans_recursion_ni_extension_des_droits(self):
        self.a.docstatus, self.b.docstatus = 1, 2
        cv.verifier_groupe(self.b, "before_cancel")
        cv.annuler_autres_parts(self.b)
        self.b.cancel.assert_not_called()
        self.a.cancel.assert_called_once()
        self.assertFalse(self.a.flags.ignore_permissions)

    def test_insertion_du_lien_ou_decision_isolee_refusee(self):
        with self.assertRaises(frappe.ValidationError):
            cv.verifier_groupe(self.a, "before_validate")
        self.a.get_doc_before_save.return_value = None
        with self.assertRaises(frappe.ValidationError):
            cv.verifier_groupe(self.a, "before_validate")
        self.b[cv.CHAMP] = None
        with self.assertRaises(frappe.ValidationError):
            cv.verifier_groupe(self.b, "before_validate")

    def test_pas_de_retrait_des_conges_d_un_autre(self):
        self.b.employee = "autre"
        for name in ("A", "B"):
            with self.assertRaises(frappe.PermissionError):
                unwrap(rh.annuler_demande)(name)
        self.a.delete.assert_not_called()
        self.b.delete.assert_not_called()

    def test_pas_de_decision_sans_role_ni_sur_demande_deja_traitee(self):
        self.b.docstatus = 1
        with self.assertRaises(frappe.ValidationError):
            unwrap(cr.traiter_demande)("A", "Approved")
        self.a.submit.assert_not_called()
        frappe.get_roles.return_value = []
        with self.assertRaises(frappe.PermissionError):
            unwrap(cr.annuler_absence)("A")
        self.a.cancel.assert_not_called()

    def test_echec_sur_seconde_part_annule_les_ecritures(self):
        for action, methode, args in [(rh.annuler_demande, "delete", ()), (cr.traiter_demande, "submit", ("Approved",)),
                                       (cr.annuler_absence, "cancel", ())]:
            with self.subTest(methode=methode):
                self.a.docstatus = self.b.docstatus = int(methode == "cancel")
                self.a.status = self.b.status = "Open"
                self.b[methode].side_effect = ValueError()
                with self.assertRaises(ValueError):
                    unwrap(action)("A", *args)
                self.a[methode].assert_called_once()
                self.db.rollback.assert_called_once_with(save_point=self.db.savepoint.call_args.args[0])
                self.db.rollback.reset_mock()

    def test_depart_une_annulation_pour_les_deux_parts(self):
        self.a.docstatus = self.b.docstatus = 1
        self.db.exists.return_value = False
        journal = []
        with patch.object(cr, "annuler_planifies", return_value=[]):
            depart_employe._nettoyer_calendrier("E", cv.regrouper(self.docs), journal)
        self.assertTrue(journal[0].startswith("1 congé"))
        for d in self.docs:
            d.cancel.assert_called_once()

    def test_depart_ne_supprime_pas_la_tache_si_annulation_refusee(self):
        self.a.docstatus = self.b.docstatus = 1
        self.b.cancel.side_effect = ValueError()
        self.db.exists.return_value = False
        self.lire.side_effect = [["T", "orpheline"], ["T"]]
        supprimer = self.remplacer(frappe, "delete_doc")
        journal = []
        with patch.object(cr, "annuler_planifies", return_value=[]):
            depart_employe._nettoyer_calendrier("E", cv.regrouper(self.docs), journal)
        self.assertIn("non annulés", journal[0])
        supprimer.assert_called_once_with(depart_employe.DOCTYPE_TACHE, "orpheline", ignore_permissions=True, force=True)

    def test_lecture_avant_migration_et_autres_erreurs(self):
        self.db.ProgrammingError = ValueError
        self.db.OperationalError = RuntimeError
        self.db.is_missing_table_or_column.side_effect = lambda e: e.args[0] == 1054
        simple = ligne("C", N, DU, DU, 1)
        simple.pop(cv.CHAMP)
        self.lire.side_effect = [RuntimeError(1054), [simple], ValueError(1064)]
        self.assertEqual(cr._absences(DU, AU, "E")[0].groupe, "")
        self.assertNotIn(cv.CHAMP, self.lire.call_args.kwargs["fields"])
        with self.assertRaises(ValueError):
            cr._demandes_ouvertes()
