"""Assistant du portail /rdv (12/12/2026) : réflexion bornée des modèles récents, mêmes créneaux que la grille, et
appareils qui se réservent par téléphone.

Essai réel du 12/12/2026 (7 questions, deux clients) qui a motivé ces règles :
- gpt-6-luna brûlait ses 400 jetons à réfléchir sur 2 questions sur 7 → « Je n'ai pas bien compris » ;
- pour un client à adoucisseur, tous les modèles proposaient des créneaux et pré-remplissaient l'entretien, que la
  réservation refuse ensuite ; la durée annoncée était celle du type (30 min) au lieu de celle de la machine (1 h 45).
"""
import unittest
from unittest import mock

from customization_app import portail_rdv as P
from customization_app import portail_rdv_assistant as PA


class _Reponse:
    def __init__(self, status, texte="", corps=None):
        self.status_code, self.text, self._corps = status, texte, corps or {}

    def json(self):
        return self._corps

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def _ok(contenu, fin="stop"):
    return _Reponse(200, corps={"choices": [{"message": {"content": contenu}, "finish_reason": fin}]})


class TestRequeteOpenAI(unittest.TestCase):
    def test_reflexion_courte_et_marge_d_abord(self):
        c = PA._corps_requete("gpt-6-luna", [], 0)
        self.assertEqual(c["reasoning_effort"], "low")
        self.assertEqual(c["max_completion_tokens"], PA.MAX_TOKENS + PA.MARGE_REFLEXION)
        self.assertEqual(c["response_format"], {"type": "json_object"})

    def test_sans_reflexion_puis_ancien_plafond(self):
        self.assertNotIn("reasoning_effort", PA._corps_requete("gpt-4o-mini", [], 1))
        self.assertEqual(PA._corps_requete("gpt-4o-mini", [], 1)["max_completion_tokens"], PA.MAX_TOKENS)
        c = PA._corps_requete("vieux", [], 2)
        self.assertEqual(c["max_tokens"], PA.MAX_TOKENS)
        self.assertNotIn("max_completion_tokens", c)

    def test_essai_suivant(self):
        refus_effort = _Reponse(400, "Unrecognized request argument supplied: reasoning_effort")
        refus_plafond = _Reponse(400, "Unsupported parameter: 'max_completion_tokens'")
        self.assertEqual(PA._essai_suivant(0, refus_effort), 1)
        self.assertEqual(PA._essai_suivant(0, refus_plafond), 2)
        self.assertEqual(PA._essai_suivant(1, refus_plafond), 2)
        self.assertIsNone(PA._essai_suivant(2, refus_plafond))          # pas de boucle
        self.assertIsNone(PA._essai_suivant(0, _Reponse(401, "clé")))
        self.assertIsNone(PA._essai_suivant(0, _ok("{}")))

    def test_gpt_4o_mini_repasse_sans_reflexion(self):
        envoyes = []
        reponses = [_Reponse(400, "Unrecognized request argument supplied: reasoning_effort"), _ok('{"reponse": "oui"}')]

        def post(url, headers=None, json=None, timeout=None):
            envoyes.append(json)
            return reponses.pop(0)
        with mock.patch("requests.post", post):
            self.assertEqual(PA._appeler_openai("k", "gpt-4o-mini", []), '{"reponse": "oui"}')
        self.assertIn("reasoning_effort", envoyes[0])
        self.assertNotIn("reasoning_effort", envoyes[1])

    def test_reponse_vide_au_plafond_journalisee(self):
        with mock.patch("requests.post", lambda *a, **k: _ok("", "length")), \
                mock.patch.object(PA.frappe, "log_error") as journal:
            self.assertEqual(PA._appeler_openai("k", "gpt-6-luna", []), "")
        journal.assert_called_once()


class TestCreneauxDeLaGrille(unittest.TestCase):
    ACTION = {"type": "Entretien", "adresse": "A-1"}

    def test_meme_appel_que_la_grille(self):
        grille = {"refus": "", "horaires": {"matin": "09:30 – 12:30", "apres_midi": "13:30 – 18:15"},
                  "jours": [{"date": "2026-12-14", "matin": True, "apres_midi": False},
                            {"date": "2026-12-15", "matin": True, "apres_midi": True}]}
        with mock.patch.object(P, "disponibilites", return_value=grille) as dispo:
            out = PA._creneaux_pour("jeton", dict(self.ACTION, commande="SO-1"), limite=2)
        dispo.assert_called_once_with("jeton", adresse="A-1", type_intervention="Entretien", commande="SO-1")
        self.assertEqual([c["libelle"] for c in out], ["lun 14/12 matin", "mar 15/12 matin"])
        self.assertEqual(out[0]["horaire"], "09:30 – 12:30")

    def test_appareil_refuse_aucun_creneau(self):
        grille = {"refus": "Adoucisseur monobloc : cet appareil ne se réserve pas en ligne",
                  "jours": [{"date": "2026-12-14", "matin": True}]}
        with mock.patch.object(P, "disponibilites", return_value=grille):
            self.assertEqual(PA._creneaux_pour("jeton", self.ACTION), [])

    def test_hors_zone_ou_action_incomplete(self):
        with mock.patch.object(P, "disponibilites", return_value={"hors_zone": True, "jours": [{"date": "2026-12-14"}]}):
            self.assertEqual(PA._creneaux_pour("jeton", self.ACTION), [])
        with mock.patch.object(P, "disponibilites") as dispo:
            self.assertEqual(PA._creneaux_pour("jeton", {"type": "Entretien"}), [])
            self.assertEqual(PA._creneaux_pour("jeton", None), [])
        dispo.assert_not_called()


class TestAppareilsParTelephone(unittest.TestCase):
    CONFIG = {"tel_support": "25511119"}

    def _refus(self, planning, duree, categories=(), employe_fixe=None):
        return "Adoucisseur monobloc : cet appareil ne se réserve pas en ligne" \
            if "Adoucisseur monobloc" in (categories or []) else None

    def test_phrase_avec_le_numero(self):
        with mock.patch.object(P, "_refus_en_ligne", self._refus):
            self.assertIsNone(PA._par_telephone(None, 30, ["Osmoseur domestique"], self.CONFIG))
            self.assertEqual(PA._par_telephone(None, 105, ["Adoucisseur monobloc"], self.CONFIG),
                             "Adoucisseur monobloc : cet appareil ne se réserve pas en ligne. "
                             "Appelez-nous au 25511119 pour l'organiser.")
            self.assertTrue(PA._par_telephone(None, 105, ["Adoucisseur monobloc"], {}).endswith(
                "Appelez-nous pour l'organiser."))
            # Le numéro de la grille (commercial) d'abord : un seul numéro pour le client.
            self.assertIn("51511918", PA._par_telephone(
                None, 105, ["Adoucisseur monobloc"], {"tel_commercial": "51511918", "tel_support": "25511119"}))

    def test_appareil_duree_reelle_et_verdict(self):
        machines = {"Entretien": (105, ["Adoucisseur monobloc"]), "Réparation": (150, ["Adoucisseur monobloc"])}
        with mock.patch.object(P, "_refus_en_ligne", self._refus), \
                mock.patch.object(P, "_machine_rdv", lambda client, t, commande=None: machines[t]):
            out = PA._appareils_du_client("C", None, self.CONFIG)
        self.assertEqual([(a["type"], a["duree_minutes"], a["reservable_en_ligne"]) for a in out],
                         [("Entretien", 105, False), ("Réparation", 150, False)])
        self.assertIn("25511119", out[0]["si_non_reservable"])

    def test_machine_inconnue_rien_a_dire(self):
        with mock.patch.object(P, "_machine_rdv", lambda client, t, commande=None: (None, [])):
            self.assertEqual(PA._appareils_du_client("C", None, self.CONFIG), [])

    def test_bon_de_reduction_meme_texte_que_le_bandeau(self):
        phrase = "Vous avez un bon : 10 DT de réduction sur la main d’œuvre de votre prochain entretien, jusqu’au 31/01/2027."
        with mock.patch.object(P, "_bon_du_client", lambda client, magasin=False: {"code": "B-1", "phrase": phrase}):
            self.assertEqual(PA._bon_client("C"), phrase)
        with mock.patch.object(P, "_bon_du_client", lambda client, magasin=False: None):
            self.assertIsNone(PA._bon_client("C"))
        self.assertIn("son_bon_de_reduction", PA.CONSIGNE)

    def test_consigne_le_dit_au_modele(self):
        self.assertIn("ses_appareils", PA.CONSIGNE)
        self.assertIn("installation_par_telephone", PA.CONSIGNE)


if __name__ == "__main__":
    unittest.main()
