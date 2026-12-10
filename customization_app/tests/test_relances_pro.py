"""Relances automatiques des clients pros (05/12/2026) — règles pures, puis le passage en base (simulé, sans trace)."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from customization_app import bons_reduction as B
from customization_app import relances_pro as P

CFG = dict(P.DEFAUTS, groupes_liste=["Technicien", "Quincaillerie", "Compte Pro", "Pro Grand Rayon"])


def ligne(**k):
    base = {"client": "C1", "nom": "Quincaillerie Essai", "groupe": "Quincaillerie", "a_deja_achete": True, "alertes": [],
            "ca_ht_annee": 0.0, "ca_ht": 0.0, "jours_depuis_bl": None, "derniere_bl": None, "rythme": None,
            "ristourne": {"palier": None}, "numero": "20000000", "refus_sms": False, "badge_paiement": "", "bon_en_cours": False}
    base.update(k)
    return base


def palier(manque, seuil=5000, taux=3.0, fin="2026-12-31"):
    return {"palier": {"taux": 0.0, "seuil": 0.0, "prochain": {"taux": taux, "seuil": seuil, "manque": manque, "fin": fin}}}


class TestSituation(unittest.TestCase):
    def test_proche_du_palier(self):
        t, p = P.situation(ligne(ca_ht_annee=4002.4, ristourne=palier(997.6)), CFG)
        self.assertEqual(t, P.PALIER)
        self.assertEqual((p["manque"], p["taux"], p["cle"], p["fin"]), (997.6, 3.0, "2026:5000", "2026-12-31"))
        self.assertEqual(p["detail"], "Il manque 998 DT pour le palier à 3 %")

    def test_avec_un_seuil_on_sait_combien_il_gagne(self):
        """« Avec seuil, ça dit combien il gagne dans le SMS ? » (07/12/2026) — barème « sur tout le montant »."""
        r = palier(4594.0, seuil=50000, taux=5.0)
        r["palier"]["prochain"]["gain"] = 2500.0
        t, p = P.situation(ligne(ca_ht_annee=45406.0, ristourne=r), CFG)
        self.assertEqual((t, p["gain"]), (P.PALIER, 2500.0))
        self.assertEqual(p["detail"], "Il manque 4594 DT pour le palier à 5 % (il aura alors 2500 DT de ristourne)")
        self.assertEqual(P.situation(ligne(ca_ht_annee=4002.4, ristourne=palier(997.6)), CFG)[1]["gain"], 0.0)   # par tranches

    def test_trop_loin_du_palier_ou_rien_achete_cette_annee(self):
        self.assertEqual(P.situation(ligne(ca_ht_annee=1000, ristourne=palier(4000)), CFG)[0], None)   # 80 % à faire
        self.assertEqual(P.situation(ligne(ca_ht_annee=0, ristourne=palier(100)), CFG)[0], None)
        self.assertEqual(P.situation(ligne(ca_ht_annee=4900, ristourne=palier(100)), dict(CFG, palier_actif=0))[0], None)

    def test_le_palier_passe_avant_le_retard(self):
        l = ligne(ca_ht_annee=4500, ristourne=palier(500), alertes=["retard"], jours_depuis_bl=60)
        self.assertEqual(P.situation(l, CFG)[0], P.PALIER)
        self.assertEqual(P.situation(l, dict(CFG, palier_actif=0))[0], P.RETARD)

    def test_jamais_achete_et_perdu(self):
        self.assertEqual(P.situation(ligne(a_deja_achete=False), CFG)[0], P.BIENVENUE)
        self.assertEqual(P.situation(ligne(a_deja_achete=False), dict(CFG, bienvenue_actif=0))[0], None)
        self.assertEqual(P.situation(ligne(alertes=["perdu", "sans_commercial"]), CFG)[0], P.PERDU)
        self.assertEqual(P.situation(ligne(alertes=["perdu"]), dict(CFG, perdu_actif=0))[0], None)

    def test_en_retard_pas_avant_trente_jours(self):
        t, p = P.situation(ligne(alertes=["retard"], jours_depuis_bl=103, rythme=9.0), CFG)
        self.assertEqual((t, p["jours"], p["detail"]), (P.RETARD, 103, "103 jours sans livraison (rythme : 9 j)"))
        self.assertEqual(P.situation(ligne(alertes=["retard"], jours_depuis_bl=8, rythme=5.0), CFG)[0], None)
        self.assertEqual(P.situation(ligne(alertes=["retard"], jours_depuis_bl=103), dict(CFG, retard_actif=0))[0], None)

    def test_client_a_l_heure_rien(self):
        self.assertEqual(P.situation(ligne(alertes=["sans_commercial", "jamais_connecte"]), CFG), (None, {}))


class TestAEnvoyer(unittest.TestCase):
    JOUR = "2027-01-20"

    def _retard(self, passees, **k):
        return P.a_envoyer(P.RETARD, ligne(derniere_bl="2026-10-01", **k), {}, passees, self.JOUR, CFG)

    def test_garde_fous_du_client(self):
        self.assertIsNone(self._retard([]))
        self.assertEqual(self._retard([], badge_paiement="Mauvais payeur"), "paiement")
        self.assertEqual(self._retard([], badge_paiement="Attention impayé"), "paiement")
        self.assertIsNone(self._retard([], badge_paiement="Dette en cours"))           # un pro achète à crédit
        self.assertEqual(self._retard([], refus_sms=True), "refus_sms")
        self.assertEqual(self._retard([], numero=""), "sans_mobile")

    def test_jamais_deux_messages_en_moins_de_trente_jours(self):
        self.assertEqual(self._retard([{"type": P.PALIER, "envoye_le": "2027-01-05 10:15:00", "cle": "2026:5000"}]), "recent")
        self.assertIsNone(self._retard([{"type": P.PALIER, "envoye_le": "2026-12-10 10:15:00", "cle": "2026:5000"}]))

    def test_en_retard_une_fois_par_silence(self):
        dit = [{"type": P.RETARD, "envoye_le": "2026-11-15 10:15:00", "cle": None}]
        self.assertEqual(self._retard(dit), "deja_dit")                               # pas de livraison depuis le message
        self.assertIsNone(P.a_envoyer(P.RETARD, ligne(derniere_bl="2026-12-01"), {}, dit, self.JOUR, CFG))   # livré depuis

    def test_palier_une_fois_par_palier_et_par_annee(self):
        dit = [{"type": P.PALIER, "envoye_le": "2026-10-01 10:15:00", "cle": "2026:5000"}]
        self.assertEqual(P.a_envoyer(P.PALIER, ligne(), {"cle": "2026:5000"}, dit, self.JOUR, CFG), "deja_dit")
        self.assertIsNone(P.a_envoyer(P.PALIER, ligne(), {"cle": "2026:15000"}, dit, self.JOUR, CFG))
        self.assertIsNone(P.a_envoyer(P.PALIER, ligne(), {"cle": "2027:5000"}, dit, self.JOUR, CFG))

    def test_jamais_achete_et_perdu_pas_deux_fois_en_six_mois(self):
        dit = [{"type": P.BIENVENUE, "envoye_le": "2026-09-01 10:15:00", "cle": None}]
        self.assertEqual(P.a_envoyer(P.BIENVENUE, ligne(), {}, dit, self.JOUR, CFG), "deja_dit")
        self.assertIsNone(P.a_envoyer(P.BIENVENUE, ligne(), {}, dit, "2027-03-05", CFG))
        self.assertEqual(P.a_envoyer(P.PERDU, ligne(bon_en_cours=True), {}, [], self.JOUR, CFG), "bon_en_cours")
        self.assertIsNone(P.a_envoyer(P.PERDU, ligne(bon_en_cours=True), {}, [], self.JOUR, dict(CFG, perdu_pourcent=0)))


class TestTextes(unittest.TestCase):
    def setUp(self):
        from customization_app import modeles_sms as M
        self.M, self.T = M, dict(M.DEFAUTS)

    def test_les_quatre_sms(self):
        lien = "https://erp.exemple.tn/client_login"
        offre = P.texte_offre(self.T, 5.0, "AWABC12", "2027-02-01")
        self.assertEqual(offre, "-5% sur votre prochaine commande, code AWABC12, jusqu'au 01/02/2027.")
        self.assertEqual(P.texte_offre(self.T, 0, "AWABC12", "2027-02-01"), "")
        retard = P.texte_sms(self.T, P.RETARD, "Sté  COMOSACC", {"jours": 103}, lien, "Jamel 51511918")
        self.assertEqual(retard, "Bonjour Sté COMOSACC,\nCela fait 103 jours sans commande chez Aqua World. Vos prix pro : %s\nJamel 51511918" % lien)
        sans_contact = P.texte_sms(self.T, P.RETARD, "Sté COMOSACC", {"jours": 103}, lien, "")
        self.assertFalse(sans_contact.endswith("\n"))                                  # la ligne vide est retirée
        self.assertEqual(len(sans_contact.split("\n")), 2)
        pal = P.texte_sms(self.T, P.PALIER, "Ben Sassi", {"manque": 997.6, "taux": 3.0, "fin": "2026-12-31"}, lien)
        for attendu in ("998 DT HT", "31/12/2026", "3% de ristourne", lien):
            self.assertIn(attendu, pal)
        self.assertNotIn("Vous aurez alors", pal)                                      # par tranches : pas de montant à annoncer
        seuil = P.texte_sms(self.T, P.PALIER, "STE TAURUS", {"manque": 4594.0, "taux": 5.0, "fin": "2026-12-31", "gain": 2500.0}, lien)
        self.assertEqual(seuil, "Bonjour STE TAURUS,\nIl vous manque 4594 DT HT d'achats avant le 31/12/2026 pour passer a 5% de "
                                "ristourne Aqua World.\nVous aurez alors 2500 DT de ristourne sur tous vos achats de l'annee.\n" + lien)
        self.assertIn("2500 DT de ristourne</b> sur tous vos achats", P._contenu_email(
            P.PALIER, "STE TAURUS", {"manque": 4594.0, "taux": 5.0, "fin": "2026-12-31", "gain": 2500.0}, lien, "")[1])
        self.assertNotIn("Vous aurez alors", P._contenu_email(P.PALIER, "Ben Sassi", {"manque": 997.6, "taux": 3.0}, lien, "")[1])
        bienvenue = P.texte_sms(self.T, P.BIENVENUE, "Aqua Sud", {}, lien, "", offre)
        self.assertIn("compte pro", bienvenue)
        self.assertIn("AWABC12", bienvenue)
        self.assertNotIn("AWABC12", P.texte_sms(self.T, P.BIENVENUE, "Aqua Sud", {}, lien, "", ""))
        perdu = P.texte_sms(self.T, P.PERDU, "Achraf Gasmi", {}, lien, "", offre)
        for s in (retard, pal, seuil, bienvenue, perdu):
            self.assertNotIn("{", s)
            a = self.M.analyser(s)
            self.assertFalse(a["unicode"])
            self.assertLessEqual(a["segments"], 2)

    def test_modeles_et_reglages(self):
        for t in P.TYPES:
            self.assertIn(P.MODELES[t], self.M.DEFAUTS)
            self.assertIn(P.MODELES[t], self.M.BALISES)
        self.assertEqual((P.DEFAUTS["date_debut"], P.DEFAUTS["jours_entre_messages"], P.DEFAUTS["max_par_jour"],
                          P.DEFAUTS["bienvenue_pourcent"], P.DEFAUTS["perdu_pourcent"], P.DEFAUTS["retard_jours_min"]),
                         ("2027-01-02", 30, 20, 5.0, 5.0, 30))
        from customization_app import badges_client as BC
        self.assertEqual(P.BADGES_SANS_RELANCE, (BC.IMPAYE, BC.MAUVAIS))


class TestEnBase(unittest.TestCase):
    JOUR = "2027-01-12"

    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("relances_pro")
        self.cfg = dict(P.reglages(), actif=1, date_debut="2027-01-02", max_par_jour=20)
        self.pros = frappe.get_all("Customer", filters={"disabled": 0, "customer_group": ["in", ["Technicien", "Quincaillerie"]]},
                                   fields=["name", "customer_name", "customer_group"], limit=3)
        noms = [c.name for c in self.pros]
        frappe.db.delete(B.DOCTYPE, {"client": ["in", noms]})
        frappe.db.delete(P.DOCTYPE, {"client": ["in", noms]})

    def tearDown(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="relances_pro")

    def _choisis(self):
        a, b, c = self.pros
        return [
            {"client": a.name, "nom": a.customer_name, "groupe": a.customer_group, "numero": "20000001", "type": P.RETARD,
             "precisions": {"jours": 103, "detail": "103 jours sans livraison"}},
            {"client": b.name, "nom": b.customer_name, "groupe": b.customer_group, "numero": "20000002", "type": P.BIENVENUE,
             "precisions": {"detail": "N’a jamais acheté"}},
            {"client": c.name, "nom": c.customer_name, "groupe": c.customer_group, "numero": "20000003", "type": P.PALIER,
             "precisions": {"manque": 500.0, "taux": 5.0, "fin": "2027-12-31", "cle": "2027:3000", "detail": "Il manque 500 DT pour le palier à 5 %"}},
        ]

    def _envoyer(self, cfg=None, **k):
        ecartes = dict({m: 0 for m in P.MOTIFS}, en_attente=0)
        with patch.object(P, "candidats", return_value=(self._choisis(), ecartes)), patch("frappe.db.commit"), \
                patch.object(P, "reglages", return_value=cfg or self.cfg), patch.object(B, "refus_paiement", return_value=None):
            return P.envoyer(today=self.JOUR, **k)

    def test_le_passage_ecrit_le_journal_et_offre_le_code_au_pro(self):
        import frappe
        with patch("requests.request") as site, patch("frappe.sendmail") as courriel:
            a_blanc = self._envoyer(dry_run=True)
            self.assertFalse(frappe.get_all(P.DOCTYPE, filters={"client": ["in", [c.name for c in self.pros]]}))
            r = self._envoyer()
        site.assert_not_called()                                    # dev : ni site, ni e-mail, ni SMS
        courriel.assert_not_called()
        self.assertEqual(len(a_blanc["apercu"]), 3)
        self.assertIn("AWXXXXX", a_blanc["apercu"][1]["sms"])
        self.assertEqual((r["envoyes"], r["echecs"], r["simules"]), (3, 0, True))
        lignes = {l.client: l for l in frappe.get_all(P.DOCTYPE, filters={"client": ["in", [c.name for c in self.pros]]},
                                                      fields=["client", "type", "detail", "cle", "numero", "sms_texte", "bon", "groupe"])}
        a, b, c = self.pros
        self.assertEqual((lignes[a.name].type, lignes[a.name].bon, lignes[a.name].numero), (P.RETARD, None, "20000001"))
        self.assertIn("103 jours", lignes[a.name].sms_texte)
        self.assertEqual((lignes[c.name].type, lignes[c.name].cle), (P.PALIER, "2027:3000"))
        # « Jamais acheté » : un code de 5 % pour un client PRO (refusé partout ailleurs), type « site », hors installation.
        bon = frappe.get_doc(B.DOCTYPE, lignes[b.name].bon)
        self.assertEqual((bon.client, bon.type_reduction, bon.montant, bon.motif, bon.liste_appel, str(bon.valable_jusquau), bon.statut),
                         (b.name, B.POURCENT_SITE, 5.0, P.MOTIF_BON, P.ORIGINE, "2027-02-11", B.EMIS))
        self.assertIn(bon.name, lignes[b.name].sms_texte)
        self.assertEqual(B.bons_valides(b.name, self.JOUR, avec_site=True)[0]["name"], bon.name)
        trace = frappe.get_all("Comment", filters={"reference_doctype": "Customer", "reference_name": b.name,
                                                   "content": ["like", "%Relance automatique des pros%"]}, pluck="content")
        self.assertTrue(trace and bon.name in trace[0])

    def test_un_bon_ordinaire_reste_refuse_a_un_pro(self):
        import frappe
        doc = frappe.new_doc(B.DOCTYPE)
        doc.update({"client": self.pros[0].name, "motif": "Geste commercial", "type_reduction": B.MONTANT_FIXE, "montant": 5,
                    "valable_jusquau": "2027-06-01"})
        with patch.object(B, "refus_paiement", return_value=None), self.assertRaises(frappe.ValidationError):
            doc.insert(ignore_permissions=True)

    def test_sans_code_si_le_reglage_est_a_zero(self):
        import frappe
        self._envoyer(cfg=dict(self.cfg, bienvenue_pourcent=0))
        l = frappe.get_all(P.DOCTYPE, filters={"client": self.pros[1].name}, fields=["bon", "sms_texte"])[0]
        self.assertIsNone(l.bon)
        self.assertNotIn("code", l.sms_texte)

    def test_trois_echecs_de_suite_arretent_le_passage(self):
        from customization_app import bons_email
        with patch.object(bons_email, "envoyer", side_effect=RuntimeError("panne")), patch("frappe.log_error"):
            r = self._envoyer()
        self.assertEqual((r["envoyes"], r["echecs"], r.get("arret")), (0, 3, True))

    def test_les_vrais_candidats_sont_des_pros_joignables(self):
        import frappe
        choisis, ecartes = P.candidats(self.JOUR, dict(self.cfg, max_par_jour=1000))
        self.assertTrue(choisis)
        self.assertEqual(len({c["client"] for c in choisis}), len(choisis))
        groupes = set(frappe.get_all("Customer", filters={"name": ["in", [c["client"] for c in choisis]]}, pluck="customer_group"))
        self.assertTrue(groupes <= set(self.cfg["groupes_liste"]))
        for c in choisis:
            self.assertTrue(c["numero"])
            self.assertIn(c["type"], P.TYPES)
            self.assertNotIn(c["badge_paiement"], P.BADGES_SANS_RELANCE)
        limite, e2 = P.candidats(self.JOUR, dict(self.cfg, max_par_jour=5))
        self.assertEqual((len(limite), e2["en_attente"]), (5, len(choisis) - 5))
        self.assertEqual(limite, choisis[:5])                                    # les plus gros clients d'abord

    def test_le_suivi_note_la_livraison_d_apres(self):
        import frappe
        a = self.pros[0]
        ligne_ = frappe.get_doc({"doctype": P.DOCTYPE, "client": a.name, "type": P.RETARD, "envoye_le": "2027-01-05 10:15:00"}).insert()
        bl = frappe._dict(name="ESSAI-BL-1", posting_date=frappe.utils.getdate("2027-01-09"))
        vrai = frappe.get_all

        def get_all(doctype, *x, **k):
            return [bl] if doctype == "Delivery Note" else vrai(doctype, *x, **k)

        with patch("frappe.get_all", side_effect=get_all):
            self.assertGreaterEqual(P.suivre(today="2027-01-12"), 1)
        self.assertEqual(str(frappe.db.get_value(P.DOCTYPE, ligne_.name, "a_commande_le")), "2027-01-09")

    def test_rien_avant_le_jour_regle_ni_si_eteint(self):
        with patch.object(P, "reglages", return_value=dict(self.cfg, date_debut="2999-01-01")), patch.object(P, "envoyer") as envoi, \
                patch("frappe.db.commit"):
            self.assertTrue(P.passage_du_matin()["attente"])
            envoi.assert_not_called()
        with patch.object(P, "reglages", return_value=dict(self.cfg, date_debut="2020-01-01", actif=0)), patch.object(P, "envoyer") as envoi, \
                patch("frappe.db.commit"):
            self.assertFalse(P.passage_du_matin()["actif"])
            envoi.assert_not_called()

    def test_le_cron_du_matin_les_lance(self):
        from customization_app import bon_fidelite as BF
        from customization_app import offre_site as OS
        from customization_app import relance_bon as RB

        with patch.object(OS, "passage_du_matin", return_value={}), patch.object(BF, "passage_du_matin", return_value={}), \
                patch.object(RB, "passage_du_matin", return_value={}), patch.object(OS, "passage_campagne", return_value={}), \
                patch.object(P, "passage_du_matin", return_value={}) as pros:
            RB.run_cron()
        pros.assert_called_once()

    def test_le_reglage_depuis_l_ecran(self):
        import frappe
        self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func.get(P.regler), ["POST"])
        r = P.regler({"max_par_jour": 0, "bienvenue_pourcent": 0, "perdu_pourcent": 80, "groupes": ["Technicien", "Individuel"],
                      "jours_entre_messages": 45, "actif": 0, "date_debut": "2027-02-01"})
        rg = r["reglage"]
        self.assertEqual((rg["max_par_jour"], rg["bienvenue_pourcent"], rg["perdu_pourcent"], rg["jours_entre_messages"], rg["actif"],
                          rg["date_debut"]), (0, 0, 50, 45, 0, "2027-02-01"))        # 0 reste 0 ; 80 % plafonné à 50
        self.assertEqual(r["groupes"], ["Technicien"])                              # un groupe qui n'est pas pro est refusé
        self.assertFalse(r["actif"])
        autre = next((u for u in frappe.get_all("User", filters={"enabled": 1, "user_type": "System User",
                                                                 "name": ["not in", ["Administrator", "Guest"]]}, pluck="name")
                      if "System Manager" not in frappe.get_roles(u)), None)
        if autre:
            frappe.set_user(autre)
            with self.assertRaises(frappe.PermissionError):
                P.regler({"actif": 1})

    def test_les_demandes_du_site(self):
        import frappe
        from customization_app import demandes_site as D
        if not frappe.db.exists("Lead Source", D.SOURCE_LEAD):
            frappe.get_doc({"doctype": "Lead Source", "source_name": D.SOURCE_LEAD}).insert(ignore_permissions=True)
        lead = frappe.get_doc({"doctype": "Lead", "first_name": "Essai Demandeur", "company_name": "Quincaillerie Essai Demande",
                               "mobile_no": "29999991", "source": D.SOURCE_LEAD, "state": "Sfax"})
        lead.flags.ignore_mandatory = True
        lead.insert(ignore_permissions=True)
        cand = frappe.get_doc({"doctype": D.DOCTYPE_CANDIDATURE, "nom": "Essai Technicien", "telephone": "29999992",
                               "gouvernorat": "Sousse", "metier": "Plombier", "statut": "Nouvelle"}).insert(ignore_permissions=True)
        r = P.demandes()
        par_nom = {d["nom"]: d for d in r["demandes"]}
        self.assertEqual((par_nom[lead.name]["genre"], par_nom[lead.name]["qui"], par_nom[lead.name]["nouvelle"]),
                         ("Client pro", "Quincaillerie Essai Demande", True))
        self.assertEqual((par_nom[cand.name]["genre"], par_nom[cand.name]["nouvelle"], par_nom[cand.name]["jours"]),
                         ("Technicien partenaire", True, 0))
        self.assertGreaterEqual(r["nouvelles"], 2)
        r = P.demande_appelee("Lead", lead.name)
        self.assertFalse({d["nom"]: d for d in r["demandes"]}[lead.name]["nouvelle"])
        P.demande_appelee(D.DOCTYPE_CANDIDATURE, cand.name)
        self.assertEqual(frappe.db.get_value(D.DOCTYPE_CANDIDATURE, cand.name, "statut"), "Appelé")
        with self.assertRaises(frappe.ValidationError):
            P.demande_appelee("Customer", self.pros[0].name)


class TestClientsProLignes(unittest.TestCase):
    def test_la_ligne_porte_le_badge_paiement_et_la_derniere_relance(self):
        import frappe
        from customization_app import clients_b2b as C
        frappe.set_user("Administrator")
        frappe.db.savepoint("lignes_pro")
        try:
            c = frappe.get_all("Customer", filters={"disabled": 0, "customer_group": "Technicien"}, pluck="name", limit=1)[0]
            frappe.db.set_value("Customer", c, {"custom_badge_paiement": "Mauvais payeur", "custom_badge_paiement_detail": "Doit 120 DT"},
                                update_modified=False)
            frappe.get_doc({"doctype": P.DOCTYPE, "client": c, "type": P.RETARD, "envoye_le": "2026-12-01 10:15:00",
                            "detail": "60 jours sans livraison"}).insert()
            l = C._charger(["Technicien"], client=c)["lignes"][0]
            self.assertEqual(l["badge_paiement"], {"badge": "Mauvais payeur", "detail": "Doit 120 DT"})
            self.assertEqual((l["relance_auto"]["type"], l["relance_auto"]["le"]), (P.RETARD, "2026-12-01"))
        finally:
            frappe.db.rollback(save_point="lignes_pro")

    def test_au_seuil_d_un_bareme_sur_tout_le_montant_le_gain_se_dit_en_dinars(self):
        from customization_app import clients_b2b as C
        sur_tout = [{"minimum": 0, "taux": 0, "mode": C.MODE_SUR_TOUT}, {"minimum": 50000, "taux": 5, "mode": C.MODE_SUR_TOUT, "fin": "2026-12-31"}]
        self.assertEqual(C.palier(45406, sur_tout)["prochain"], {"taux": 5.0, "seuil": 50000.0, "manque": 4594.0, "gain": 2500.0, "fin": "2026-12-31"})
        par_tranches = [{"minimum": 0, "taux": 0, "mode": "Par tranches"}, {"minimum": 50000, "taux": 5, "mode": ""}]
        self.assertNotIn("gain", C.palier(45406, par_tranches)["prochain"])
        # Le mode n'est lu que si le champ existe déjà (booking_ristourne migré ou non).
        with patch("frappe.db.has_column", return_value=False):
            self.assertEqual(C._colonne_mode(), "''")

    def test_un_bareme_propre_hors_des_groupes_ne_recoit_que_le_palier(self):
        """STE TAURUS, groupe « Autres », 5 % sur tout dès 50 000 DT : le message « palier », jamais « perdu » / « en retard »."""
        from customization_app import clients_b2b as C
        cfg = dict(CFG, max_par_jour=1000)
        r = palier(4594.0, seuil=50000, taux=5.0)
        proche = ligne(client="ESSAI-HORS-GROUPE", groupe="Autres", ca_ht_annee=45406.0, ristourne=r)
        perdu = ligne(client="ESSAI-HORS-GROUPE", groupe="Autres", alertes=["perdu"])
        with patch.object(C, "_charger", return_value={"lignes": []}), patch.object(P, "baremes_propres_hors_groupes", return_value=[proche]) as hors:
            choisis, ecartes = P.candidats("2026-12-07", cfg)
        hors.assert_called_once()
        self.assertEqual((choisis, ecartes["sans_mobile"]), ([], 1))             # retenu pour le palier (ici sans numéro en base)
        with patch.object(C, "_charger", return_value={"lignes": []}), patch.object(P, "baremes_propres_hors_groupes", return_value=[perdu]):
            choisis, ecartes = P.candidats("2026-12-07", cfg)
        self.assertEqual((choisis, sum(ecartes.values())), ([], 0))               # « perdu » : pas pour lui
        with patch.object(C, "_charger", return_value={"lignes": []}), \
                patch.object(P, "baremes_propres_hors_groupes", side_effect=AssertionError("pas cherché")):
            P.candidats("2026-12-07", dict(cfg, palier_actif=0))                      # palier éteint : on ne les cherche même pas

    def test_le_palier_donne_la_fin_de_la_periode(self):
        from customization_app import clients_b2b as C
        p = C.palier(4000, [{"minimum": 0, "taux": 0}, {"minimum": 5000, "taux": 3, "fin": "2026-12-31"}])
        self.assertEqual(p["prochain"], {"taux": 3.0, "seuil": 5000.0, "manque": 1000.0, "fin": "2026-12-31"})
