"""Clients gérés par le partenaire & zones partenaires (03/10/2026). Règles pures d'abord, puis le marquage, la page et
le hook dans un savepoint (le champ doit exister : patch ensure_partenaire_fields)."""
from __future__ import annotations

import unittest

import frappe

from customization_app import partenaire_clients as PC
from customization_app import modeles_sms as MS
from customization_app.Maintenance import relance_maintenance_sms as REL

ZONES = {"HR-EMP-00007": {"nom": "Economic Aqua Solution", "gouvernorats": {"Sousse", "Monastir", "Mahdia"}}}


class TestRegles(unittest.TestCase):
    def test_classer(self):
        self.assertEqual(PC.classer("Secteur 1", False, None), "secteur")
        self.assertEqual(PC.classer("Hors Secteur, Secteur 3", False, None), "secteur")      # une vraie adresse suffit
        self.assertEqual(PC.classer("Hors Secteur", False, {"nom": "X"}), "zone_partenaire")
        self.assertEqual(PC.classer("Hors Secteur", False, None), "hors_secteur")
        self.assertEqual(PC.classer("", False, None), "hors_secteur")
        self.assertEqual(PC.classer("Secteur 1", True, None), "exclu")                        # géré par lui : toujours exclu

    def test_zone_partenaire(self):
        norm = lambda g: {"monastire": "Monastir", "sousse": "Sousse"}.get((g or "").strip().lower(), (g or "").strip())
        self.assertEqual(PC.zone_partenaire(["Tunis", "Monastire"], ZONES, norm)["nom"], "Economic Aqua Solution")
        self.assertIsNone(PC.zone_partenaire(["Tunis", "Gafsa"], ZONES, norm))
        self.assertIsNone(PC.zone_partenaire([], ZONES, norm))
        self.assertIsNone(PC.zone_partenaire(["Sousse"], {}, norm))

    def test_sms_zone_partenaire_identique_a_nos_secteurs(self):
        """Décision 03/10/2026 : notre client de Sousse reçoit le MÊME message que celui de Tunis (coût + lien), sans
        mention du partenaire ; un vrai hors secteur reste sans coût."""
        T = dict(MS.DEFAUTS)
        kw = dict(nom_client="Ali", appareil="votre osmoseur", cout=40, telephones="98 511 119", lien_boutique="https://b", lien_rdv="https://x/rdv")
        zone = REL.message_relance(T, secteur="Hors Secteur", zone_partenaire=True, **kw)
        self.assertEqual(zone, REL.message_relance(T, secteur="Secteur 1", **kw))
        self.assertIn("Cout main-d'oeuvre: 40 DT", zone) ; self.assertNotIn("partenaire", zone)
        self.assertNotIn("Cout", REL.message_relance(T, secteur="Hors Secteur", **kw))
        self.assertNotIn("relance_zone_partenaire", MS.DEFAUTS)


class TestMarquage(unittest.TestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        frappe.db.savepoint("partenaire_clients")
        if not PC.champs_presents():
            self.skipTest("champs absents (patch ensure_partenaire_fields non joué)")
        if not frappe.db.exists("User", PC.PARTNER_USER):
            self.skipTest("compte partenaire absent")

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="partenaire_clients")

    def _client(self, user):
        frappe.set_user(user)
        c = frappe.get_doc({"doctype": "Customer", "customer_name": "Essai partenaire %s" % frappe.generate_hash(length=5),
                            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
                            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"), "customer_type": "Individual"})
        c.flags.ignore_permissions = True
        c.insert()
        frappe.set_user("Administrator")
        return c

    def test_cree_par_le_partenaire_est_marque_et_exclu(self):
        c = self._client(PC.PARTNER_USER)
        self.assertEqual(c.get(PC.CHAMP), 1)
        self.assertEqual(c.get(PC.CHAMP_PARTENAIRE), PC.employe_partenaire())
        self.assertIn(c.name, PC.clients_geres())
        e = PC.etat(c.name)
        self.assertEqual((e["gere"], e["cree_par_partenaire"]), (1, True))
        self.assertIn(c.name, [l["name"] for l in PC.liste("geres")])
        r = PC.basculer([c.name], 0)                                                             # repris chez nous
        self.assertEqual(r["clients"], [c.name])
        self.assertNotIn(c.name, PC.clients_geres())
        self.assertIn(c.name, [l["name"] for l in PC.liste("a_verifier")])                       # créé par lui, non marqué → à vérifier
        self.assertTrue(frappe.db.exists("Comment", {"reference_doctype": "Customer", "reference_name": c.name, "content": ["like", "%Repris par nous%"]}))

    def test_cree_par_nous_reste_a_nous(self):
        c = self._client("Administrator")
        self.assertFalse(c.get(PC.CHAMP))
        self.assertNotIn(c.name, PC.clients_geres())
        PC.basculer([c.name], 1)
        self.assertIn(c.name, PC.clients_geres())
        self.assertEqual(frappe.db.get_value("Customer", c.name, PC.CHAMP_PARTENAIRE), PC.employe_partenaire())

    def test_resume_et_acces(self):
        r = PC.resume()
        self.assertTrue(r["champs"])
        self.assertTrue(all(k in r for k in ("geres", "a_verifier", "nos_en_zone", "zones")))
        frappe.set_user("Guest")
        with self.assertRaises(frappe.PermissionError):
            PC.resume()


class TestMessageAuPartenaire(unittest.TestCase):
    """💬 Prévenir le partenaire d'un rendez-vous manqué chez SON client (05/12/2026) : le texte. PUR."""

    T = {"client": "Marwen Mokhtar", "tels": "53422689 / 27305805", "type": "Entretien", "quand": "01/12/2026 à 13:45",
         "statut": "Cancelled", "raison": "Retard Aqua World", "technicien": "Badis Nasri",
         "adresse": "083 Av. Farhat Hached, Tunis"}

    def test_rendez_vous_annule(self):
        m = PC.message_rendez_vous_manque(self.T, "https://exemple/app/tache-de-travail/Tache-09581")
        self.assertIn("<b>Rendez-vous manqué chez un de vos clients</b>", m)
        self.assertIn("Client : <b>Marwen Mokhtar</b> — 53422689 / 27305805", m)
        self.assertIn("Entretien du 01/12/2026 à 13:45 : annulé (Retard Aqua World) — technicien : Badis Nasri", m)
        self.assertIn("Adresse : 083 Av. Farhat Hached, Tunis", m)
        self.assertIn("Merci de voir avec lui pour reprendre rendez-vous.", m)
        self.assertIn("<a href='https://exemple/app/tache-de-travail/Tache-09581'>Ouvrir le rendez-vous</a>", m)

    def test_rendez_vous_reste_ouvert_et_mot_ajoute(self):
        m = PC.message_rendez_vous_manque(dict(self.T, statut="Open", raison="", technicien=""), mot=" Il attend ton appel ")
        self.assertIn("Entretien du 01/12/2026 à 13:45 : passé, jamais clôturé<br>", m)
        self.assertIn("<i>Il attend ton appel</i>", m)
        self.assertNotIn("Ouvrir le rendez-vous", m)

    def test_ce_qui_est_tape_ne_devient_pas_du_html(self):
        m = PC.message_rendez_vous_manque(dict(self.T, client="<b>x</b>"), mot="<script>")
        self.assertNotIn("<script>", m)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", m)

    def test_adresse_sur_une_ligne_sans_le_secteur(self):
        self.assertEqual(PC._ligne_adresse("Secteur: Secteur 4\n083 Av. Farhat Hached\nTunis"), "083 Av. Farhat Hached, Tunis")


class TestPrevenirLePartenaire(TestMarquage):
    """Le geste complet, dans un savepoint : droit, trace sur la tâche, carte du rattrapage, pas de bon."""

    test_cree_par_le_partenaire_est_marque_et_exclu = None

    def setUp(self):
        super().setUp()
        self.client = self._client(PC.PARTNER_USER).name                 # client DU partenaire
        self.notre = self._client("Administrator").name                  # client à nous
        hier = frappe.utils.add_days(frappe.utils.nowdate(), -1)
        self.t = self._tache("ESSAI-PART-1", self.client, f"{hier} 10:00:00")
        self.t_notre = self._tache("ESSAI-PART-2", self.notre, f"{hier} 11:00:00")

    def _tache(self, name, client, starts_on):
        frappe.get_doc({"doctype": "Tache de travail", "name": name, "custom_client": client, "nom_client": client,
                        "subject": "Entretien osmoseur", "custom_type_dintervention": "Entretien", "status": "Cancelled",
                        "raison_annulation": "Retard Aqua World", "starts_on": starts_on, "tel": "20000000",
                        "details_adresse": "3 rue des Essais, Tunis"}).db_insert()
        return name

    def _carte(self, tache):
        lignes = frappe.get_doc("Report", "Liste Appels Rattrapage").execute_script_report({})[1]
        return next(l for l in lignes if l["name"] == tache)

    def test_apercu_puis_envoi_simule_sur_le_dev(self):
        a = PC.apercu_rendez_vous_manque(self.t)
        self.assertIn("annulé (Retard Aqua World)", a["message"])
        self.assertIn("20000000", a["message"])
        self.assertIsNone(a["deja"])
        self.assertFalse(self._carte(self.t).get("partenaire_prevenu_le"))
        self.assertEqual(self._carte(self.t)["gere_par_partenaire"], 1)
        r = PC.prevenir_rendez_vous_manque(self.t, mot="Il attend ton appel")
        self.assertEqual(r["canal"], "simulé (dev)")                     # developer_mode : rien ne part
        self.assertIn(self.t, PC.prevenus([self.t, self.t_notre]))
        self.assertNotIn(self.t_notre, PC.prevenus([self.t, self.t_notre]))
        carte = self._carte(self.t)                                      # le client RESTE dans la liste, la carte le dit
        self.assertTrue(carte["partenaire_prevenu_le"])
        self.assertEqual(carte["partenaire_prevenu_par"], frappe.utils.get_fullname("Administrator"))
        self.assertTrue(PC.apercu_rendez_vous_manque(self.t)["deja"])

    def test_un_client_a_nous_n_a_pas_ce_geste(self):
        self.assertFalse(self._carte(self.t_notre).get("gere_par_partenaire"))
        with self.assertRaises(frappe.ValidationError):
            PC.prevenir_rendez_vous_manque(self.t_notre)

    def test_le_partenaire_ne_se_previent_pas_lui_meme(self):
        frappe.set_user(PC.PARTNER_USER)
        with self.assertRaises(frappe.PermissionError):
            PC.prevenir_rendez_vous_manque(self.t)

    def test_en_vrai_le_message_part_sur_raven_au_nom_de_la_personne(self):
        from unittest.mock import patch

        qui = "salmaaquaworldservicing@gmail.com"
        if not (frappe.db.exists("Raven User", {"user": qui}) and frappe.db.exists("Raven User", {"user": PC.PARTNER_USER})):
            self.skipTest("comptes Raven absents")
        frappe.set_user(qui)
        with patch("customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms.simulation_dev", return_value=False), \
                patch("raven.api.raven_channel.create_direct_message_channel", return_value="canal-essai") as canal, \
                patch("raven.api.raven_message.send_message") as envoi:
            r = PC.prevenir_rendez_vous_manque(self.t)
        self.assertEqual(r["canal"], "Raven")
        canal.assert_called_once_with(PC.PARTNER_USER)
        self.assertEqual(envoi.call_args.args[0], "canal-essai")
        self.assertIn("Rendez-vous manqué chez un de vos clients", envoi.call_args.args[1])

    def test_pas_de_bon_pour_un_client_du_partenaire(self):
        from customization_app import bons_reduction as B

        cfg = B.reglages()
        groupe = next(g for g in frappe.get_all("Customer Group", filters={"is_group": 0}, pluck="name")
                      if g not in cfg["groupes_exclus_liste"])           # un groupe de particuliers : les pros sont déjà exclus
        for c in (self.client, self.notre):
            frappe.db.set_value("Customer", c, "customer_group", groupe, update_modified=False)
        self.assertIn("Client du partenaire", B._client_exclu(self.client, cfg))
        self.assertIsNone(B._client_exclu(self.notre, cfg))
        self.assertIn("Client du partenaire", B.preparer(self.client, B.MOTIF_EXCUSE)["exclu"])

    def test_le_rapport_cherche_la_meme_marque_que_le_module(self):
        self.assertIn(PC.MARQUEUR_PREVENU, frappe.db.get_value("Report", "Liste Appels Rattrapage", "report_script"))


class TestBonEnCoursSurLaCarte(TestMarquage):
    """🎁 La carte montre le bon en cours du client à la place du bouton (05/12/2026)."""

    test_cree_par_le_partenaire_est_marque_et_exclu = None

    def test_bon_emis_et_valable_seulement(self):
        from customization_app import bons_reduction as B

        c1, c2, c3 = (self._client("Administrator").name for _ in range(3))
        demain, hier = frappe.utils.add_days(frappe.utils.nowdate(), 1), frappe.utils.add_days(frappe.utils.nowdate(), -1)
        for client, statut, fin in ((c1, B.EMIS, demain), (c2, B.EMIS, hier), (c3, B.UTILISE, demain)):
            frappe.get_doc({"doctype": B.DOCTYPE, "name": "ESSAI" + frappe.generate_hash(length=4).upper(), "client": client,
                            "statut": statut, "motif": B.MOTIF_EXCUSE, "type_reduction": B.MONTANT_FIXE, "montant": 10,
                            "valable_jusquau": fin}).db_insert()
        r = B.bons_des_clients([c1, c2, c3])
        self.assertEqual(set(r), {c1})                                   # ni expiré, ni déjà utilisé
        self.assertEqual(r[c1]["reduction"], "10 DT de réduction")
        self.assertEqual(r[c1]["jusquau"], frappe.utils.formatdate(demain, "dd/MM/yyyy"))
        self.assertEqual(B.bons_des_clients([]), {})
