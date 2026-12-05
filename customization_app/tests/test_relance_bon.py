"""3e SMS de relance d'entretien, avec ou sans bon (04/12/2026) : fenêtre, visite retenue, tirage équilibré, textes,
et le bilan (venus dans les 30 jours, verdict).

Tests purs : `python -m unittest customization_app.tests.test_relance_bon` dans le contexte du site.
"""
import random
import unittest
from datetime import date

from customization_app import bons_bilan as BB
from customization_app import bons_reduction as B
from customization_app import modeles_sms as M
from customization_app import relance_bon as RB

JOUR = date(2026, 12, 4)


def visite(parent="MS-1", item="AP-5", prevue="2026-11-01", sms2="2026-11-15", faite=None, statut="Pending", client="C1"):
    return {"parent": parent, "customer": client, "item_code": item, "scheduled_date": prevue, "actual_date": faite,
            "completion_status": statut, "custom_sms_1": None, "custom_sms_2": sms2}


class TestFenetre(unittest.TestCase):
    def test_de_14_a_60_jours_apres_le_sms2(self):
        self.assertEqual(RB.fenetre(JOUR, 14, 60), (date(2026, 10, 5), date(2026, 11, 20)))

    def test_reglage_incoherent_la_fenetre_reste_un_jour(self):
        self.assertEqual(RB.fenetre(JOUR, 14, 5), (date(2026, 11, 20), date(2026, 11, 20)))


class TestVisites(unittest.TestCase):
    def _attente(self, lignes):
        return RB.visites_en_attente(lignes, JOUR, *RB.fenetre(JOUR, 14, 60))

    def test_sms2_dans_la_fenetre(self):
        self.assertEqual(len(self._attente([visite()])), 1)

    def test_trop_tot_ou_trop_vieux(self):
        self.assertEqual(self._attente([visite(sms2="2026-11-25")]), [])          # 9 jours : la liste d'appel d'abord
        self.assertEqual(self._attente([visite(sms2="2026-09-20")]), [])          # 75 jours : on ne remonte pas si loin
        self.assertEqual(self._attente([visite(sms2=None)]), [])

    def test_visite_faite_ignoree(self):
        self.assertEqual(self._attente([visite(faite="2026-11-20")]), [])
        self.assertEqual(self._attente([visite(statut="Fully Completed")]), [])

    def test_seule_la_visite_echue_la_plus_recente_compte(self):
        # L'ancienne visite a eu son SMS 2 dans la fenêtre, mais une visite plus récente est échue : c'est elle que la
        # relance suit, et elle n'a pas encore son SMS 2 → rien.
        lignes = [visite(prevue="2026-05-01", sms2="2026-11-10"), visite(prevue="2026-11-20", sms2=None)]
        self.assertEqual(self._attente(lignes), [])

    def test_visite_a_venir_ne_cache_pas_l_echue(self):
        lignes = [visite(), visite(prevue="2027-05-01", sms2=None)]
        self.assertEqual(len(self._attente(lignes)), 1)

    def test_deux_appareils_deux_visites(self):
        self.assertEqual(len(self._attente([visite(item="AP-5"), visite(item="F-UV-6w")])), 2)


class TestSecteurs(unittest.TestCase):
    def test_hors_secteur_seul_ecarte(self):
        self.assertFalse(RB.dans_nos_secteurs("Hors Secteur"))
        self.assertTrue(RB.dans_nos_secteurs("Hors Secteur, Secteur 2"))
        self.assertTrue(RB.dans_nos_secteurs("Secteur 1"))
        self.assertTrue(RB.dans_nos_secteurs(None))                               # sans adresse : « Secteur 1 », comme le matin


class TestFaitLuiMeme(unittest.TestCase):
    """Pas de « dernier rappel » à qui a répondu « Fait lui-même » depuis le 2e SMS (05/12/2026)."""

    def test_derniere_reponse_fait_lui_meme_apres_le_sms_2(self):
        self.assertTrue(RB.a_dit_fait_lui_meme({"date": "2026-11-23", "resume_appel": "Fait lui-même"}, "2026-11-20"))
        self.assertTrue(RB.a_dit_fait_lui_meme({"date": "2026-11-20", "resume_appel": "Fait lui-même"}, "2026-11-20"))

    def test_reponse_d_un_cycle_precedent_ne_compte_pas(self):
        self.assertFalse(RB.a_dit_fait_lui_meme({"date": "2026-05-10", "resume_appel": "Fait lui-même"}, "2026-11-20"))

    def test_autre_reponse_ou_pas_d_appel(self):
        self.assertFalse(RB.a_dit_fait_lui_meme({"date": "2026-11-23", "resume_appel": "Autres reponses"}, "2026-11-20"))
        self.assertFalse(RB.a_dit_fait_lui_meme({"date": "2026-11-23", "resume_appel": "Ne répond pas 2ieme appel"}, "2026-11-20"))
        self.assertFalse(RB.a_dit_fait_lui_meme(None, "2026-11-20"))
        self.assertFalse(RB.a_dit_fait_lui_meme({"date": None, "resume_appel": "Fait lui-même"}, "2026-11-20"))

    def test_le_motif_est_compte_a_part(self):
        self.assertIn("fait_lui_meme", RB.MOTIFS)


class TestTirage(unittest.TestCase):
    def test_moitie_moitie_toujours_equilibre(self):
        for graine in range(20):
            g = RB.tirer(["c%d" % i for i in range(20)], 0, 0, 50, random.Random(graine))
            self.assertEqual(sum(1 for v in g.values() if v == RB.AVEC), 10)

    def test_le_hasard_decide_qui(self):
        tirages = {tuple(RB.tirer(["a", "b"], 0, 0, 50, random.Random(g)).values()) for g in range(30)}
        self.assertEqual(tirages, {(RB.AVEC, RB.SANS), (RB.SANS, RB.AVEC)})

    def test_rattrape_le_groupe_en_retard(self):
        g = RB.tirer(["a", "b", "c"], 2, 5, 50, random.Random(1))                 # 2 avec, 5 sans : les 3 suivants avec
        self.assertEqual(set(g.values()), {RB.AVEC})

    def test_tout_le_monde_ou_personne(self):
        self.assertEqual(set(RB.tirer(list("abcd"), 3, 9, 100).values()), {RB.AVEC})
        self.assertEqual(set(RB.tirer(list("abcd"), 3, 0, 0).values()), {RB.SANS})

    def test_un_quart(self):
        g = RB.tirer(["c%d" % i for i in range(40)], 0, 0, 25, random.Random(3))
        self.assertEqual(sum(1 for v in g.values() if v == RB.AVEC), 10)


class TestTextes(unittest.TestCase):
    T = dict(M.DEFAUTS)

    def _sms(self, groupe, segment, lien="https://x.tn/rdv"):
        return RB.texte_sms(self.T, groupe, segment, " Ahmed  Ben Salah ", "votre osmoseur domestique", 15,
                            "2026-12-19", "AWK6VK3", lien, "55 111 222")

    def test_deja_client_avec_bon(self):
        t = self._sms(RB.AVEC, RB.DEJA)
        self.assertIn("Bonjour Ahmed Ben Salah,", t)
        self.assertIn("15 DT de reduction sur la main-d'oeuvre, jusqu'au 19/12/2026. Bon AWK6VK3.", t)
        self.assertIn("https://x.tn/rdv", t)

    def test_premier_entretien_main_d_oeuvre_gratuite(self):
        t = self._sms(RB.AVEC, RB.PREMIER)
        self.assertIn("la main-d'oeuvre de votre entretien gratuite, jusqu'au 19/12/2026", t)
        self.assertNotIn("DT de reduction", t)

    def test_sans_bon_meme_rappel_sans_le_bon(self):
        t = self._sms(RB.SANS, RB.DEJA)
        self.assertIn("L'entretien de votre osmoseur domestique attend toujours.", t)
        for mot in ("Bon ", "reduction", "gratuite", "AWK6VK3", "{"):
            self.assertNotIn(mot, t)

    def test_sans_portail_nos_numeros(self):
        t = self._sms(RB.AVEC, RB.DEJA, lien="")
        self.assertIn("55 111 222", t)
        self.assertNotIn("RDV en ligne", t)

    def test_alphabet_gsm_et_deux_sms_au_plus(self):
        for groupe in (RB.AVEC, RB.SANS):
            for segment in (RB.PREMIER, RB.DEJA):
                a = M.analyser(self._sms(groupe, segment))
                self.assertFalse(a["unicode"], a["hors_gsm"])
                self.assertLessEqual(a["segments"], 2)


def ligne(segment, groupe, envoye, venu=None, marge=0, remise=0):
    return {"segment": segment, "groupe": groupe, "envoye_le": envoye, "venu_le": venu, "marge": marge, "remise": remise}


class TestBilan(unittest.TestCase):
    def test_seuls_les_clients_suivis_30_jours_comptent(self):
        lignes = [ligne(RB.DEJA, RB.AVEC, "2026-10-20", "2026-10-28", 40, 15),      # suivi, venu
                  ligne(RB.DEJA, RB.AVEC, "2026-10-20"),                            # suivi, pas venu
                  ligne(RB.DEJA, RB.AVEC, "2026-11-25", "2026-11-30", 40, 15),      # trop récent : pas encore compté
                  ligne(RB.DEJA, RB.SANS, "2026-10-20")]
        deja = [s for s in BB.resumer_essai(lignes, JOUR) if s["segment"] == RB.DEJA][0]
        a = deja["avec"]
        self.assertEqual((a["rappeles"], a["suivis"], a["venus"], a["taux"], a["deja_venus"]), (3, 2, 1, 50.0, 2))
        self.assertEqual((a["marge"], a["remise"], a["marge_par_client"]), (40.0, 15.0, 20.0))
        self.assertEqual(deja["verdict"]["ton"], "attente")

    def test_verdicts(self):
        self.assertEqual(BB.verdict({"suivis": 29, "venus": 20, "marge": 900}, {"suivis": 200, "venus": 10, "marge": 500})["ton"], "attente")
        # 30 % contre 17 %, marge par client 12 contre 9,35 : le bon rapporte
        self.assertEqual(BB.verdict({"suivis": 200, "venus": 60, "marge": 2400}, {"suivis": 200, "venus": 34, "marge": 1870})["ton"], "bon")
        # plus de clients, mais moins de marge par client rappelé
        v = BB.verdict({"suivis": 200, "venus": 60, "marge": 1500}, {"suivis": 200, "venus": 34, "marge": 1870})
        self.assertEqual(v["ton"], "mauvais")
        self.assertIn("coûte plus", v["phrase"])
        # 19 % contre 17 % : dans le hasard
        self.assertEqual(BB.verdict({"suivis": 200, "venus": 38, "marge": 1500}, {"suivis": 200, "venus": 34, "marge": 1870})["ton"], "neutre")
        self.assertEqual(BB.verdict({"suivis": 200, "venus": 20, "marge": 800}, {"suivis": 200, "venus": 40, "marge": 2200})["ton"], "mauvais")

    def test_personne_ne_vient_pas_de_division(self):
        self.assertEqual(BB.verdict({"suivis": 50, "venus": 0, "marge": 0}, {"suivis": 50, "venus": 0, "marge": 0})["ton"], "neutre")

    def test_bons_par_motif_et_par_personne(self):
        bons = [{"motif": B.MOTIF_EXCUSE, "statut": B.UTILISE, "montant_applique": 10, "valable_jusquau": "2027-01-01", "offert_par": "Salma"},
                {"motif": B.MOTIF_EXCUSE, "statut": B.EMIS, "montant_applique": 0, "valable_jusquau": "2027-01-01", "offert_par": "Salma"},
                {"motif": B.MOTIF_RELANCE, "statut": B.EMIS, "montant_applique": 0, "valable_jusquau": "2026-12-01", "offert_par": "Jamel"},   # fini hier
                {"motif": B.MOTIF_RELANCE, "statut": B.UTILISE, "montant_applique": 15, "valable_jusquau": "2026-12-20", "offert_par": "Administrator", "auto": True},
                {"motif": B.MOTIF_RELANCE, "statut": B.ANNULE, "montant_applique": 0, "valable_jusquau": "2026-12-20", "offert_par": "Jamel"}]
        motifs, personnes = BB.resumer_bons(bons, JOUR)
        par = {m["titre"]: m for m in motifs}
        self.assertEqual((par[B.MOTIF_EXCUSE]["offerts"], par[B.MOTIF_EXCUSE]["utilises"], par[B.MOTIF_EXCUSE]["en_cours"],
                          par[B.MOTIF_EXCUSE]["remise"]), (2, 1, 1, 10.0))
        self.assertEqual((par[B.MOTIF_RELANCE]["expires"], par[B.MOTIF_RELANCE]["annules"]), (1, 1))
        self.assertEqual((par[BB.ORIGINE_AUTO]["offerts"], par[BB.ORIGINE_AUTO]["remise"], par[BB.ORIGINE_AUTO]["taux"]), (1, 15.0, 100.0))
        self.assertEqual({p["titre"]: p["offerts"] for p in personnes}, {"Salma": 2, "Jamel": 2})      # l'automatique n'est à personne


if __name__ == "__main__":
    unittest.main()
