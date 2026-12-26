"""Retour vers « Autoriser » après la connexion de l'application Raven (26/12/2026)."""
import unittest
from urllib.parse import parse_qs, urlsplit

from customization_app.oauth_retour import retour_relatif

AUTORISER = ("/api/method/frappe.integrations.oauth2.authorize?client_id=abc&response_type=code&scope=all+openid"
             "&redirect_uri=raven.thecommit.company%3A%2F%2Foauth&state=S&code_challenge=C&code_challenge_method=S256")


def login(retour):
    from urllib.parse import urlencode
    return "/login?" + urlencode({"redirect-to": retour})


class TestRetour(unittest.TestCase):
    def test_adresse_complete_devient_relative(self):
        for base in ("http://site.example", "https://site.example", "http://site.example:8000"):
            retour = parse_qs(urlsplit(retour_relatif(login(base + AUTORISER))).query)["redirect-to"][0]
            self.assertEqual(retour, AUTORISER, "le chemin et tous les paramètres, à l'identique")

    def test_deja_relative_ou_autre_page(self):
        self.assertEqual(parse_qs(urlsplit(retour_relatif(login(AUTORISER))).query)["redirect-to"][0], AUTORISER)
        for ailleurs in ("raven.thecommit.company://oauth?code=X&state=S", "/api/method/x?redirect-to=http://a/b", "", None):
            self.assertEqual(retour_relatif(ailleurs), ailleurs)

    def test_hook(self):
        from customization_app import hooks
        self.assertEqual(hooks.override_whitelisted_methods["frappe.integrations.oauth2.authorize"],
                         "customization_app.oauth_retour.authorize")
