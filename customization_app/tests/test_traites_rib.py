"""Lecture d'un RIB fictif avec un transport HTTP en mémoire, sans réseau."""
from base64 import b64decode, b64encode
from io import BytesIO
import json
import unittest
from unittest.mock import patch

import httpx
from openai import OpenAI
from PIL import Image

from customization_app import traites_rib as lecture
from customization_app.tests.test_traites_impression import RIB


def photo():
    flux = BytesIO()
    Image.new("RGB", (20, 10), "white").save(flux, "JPEG", exif=b"Exif\x00\x00donnees privees")
    return "data:image/jpeg;base64," + b64encode(flux.getvalue()).decode()


class TestLectureRib(unittest.TestCase):
    def test_requete_sans_identite_et_sans_metadonnees(self):
        appels = []

        def repondre(request):
            appels.append(json.loads(request.content))
            lu = dict(lisible=True, rib="99 001-0000000000001 65", banque="ZITOUNA",
                      agence="  Agence  A  ", titulaire="Ne pas retourner")
            return httpx.Response(200, json={"id": "test", "object": "response", "output": [
                {"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": json.dumps(lu)}]}]})

        with httpx.Client(transport=httpx.MockTransport(repondre)) as http:
            client = OpenAI(api_key="test", http_client=http)
            with patch("bank_retenue_sync.ai.invoice_extract._get_client_model_temp",
                       return_value=(client, "modele-test", 0)):
                resultat = lecture.lire(photo(), ["BIAT", "Banque Zitouna"])
        self.assertEqual(resultat, dict(banque="Banque Zitouna", agence="Agence A", rib=RIB))
        self.assertEqual(len(appels), 1)
        requete = appels[0]
        self.assertIs(requete["store"], False)
        self.assertEqual(requete["model"], "modele-test")
        self.assertNotIn("BIAT", json.dumps(requete))
        image = requete["input"][0]["content"][1]
        self.assertEqual(image["detail"], "high")
        self.assertNotIn(b"donnees privees", b64decode(image["image_url"].split(",")[1]))

    def test_refus_avant_appel(self):
        with patch.object(lecture, "_extraire") as ia, patch.object(lecture, "MAX_OCTETS", 100):
            for invalide in [None, {}, "https://exemple.invalid/image", "data:image/jpeg;base64,%%%",
                             "data:application/pdf;base64,AAAA", "data:image/jpeg;base64,AAAA", photo()]:
                self.assertIn("erreur", lecture.lire(invalide, []))
            ia.assert_not_called()

    def test_illisible_ou_cle_incorrecte_ne_propose_ni_chiffre_ni_banque(self):
        with patch.object(lecture, "_extraire") as ia:
            for lecture_ia in [None, [], {"lisible": False, "rib": RIB}, {"rib": RIB},
                               *[dict(lisible=True, rib=rib, banque="ATB") for rib in
                                 (None, int(RIB), RIB[:-1], RIB[:-1] + "9", "TN00" + RIB)]]:
                ia.return_value = lecture_ia
                self.assertEqual(set(lecture.lire(photo(), ["ATB"])), {"erreur"})
            ia.side_effect = ValueError(RIB)
            self.assertNotIn(RIB, lecture.lire(photo(), [])["erreur"])

    def test_zeros_de_tete_banque_hors_liste_et_agence_absente(self):
        lu = dict(lisible=True, rib="0" * 18 + "97", banque="Banque libre", agence=None)
        with patch.object(lecture, "_extraire", return_value=lu):
            resultat = lecture.lire(photo(), ["BIAT"])
        self.assertEqual(resultat, dict(banque="Banque libre", agence="", rib=lu["rib"]))
