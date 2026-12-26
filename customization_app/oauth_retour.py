"""Connexion de l'application Raven du téléphone (26/12/2026).

L'application ouvre « oauth2.authorize ». Pour un visiteur pas encore connecté, Frappe renvoie vers /login avec l'adresse
COMPLÈTE où revenir. En production le serveur est derrière un relais : Frappe se croit en « http », la page est en
« https ». Depuis Frappe 15.12x la page de connexion refuse de revenir vers une autre origine (`sanitise_redirect`) et
envoie vers « /apps » : on se connecte, mais on n'arrive jamais sur « Autoriser », et l'application attend sans fin
(4 essais de la direction le 26/12/2026, aucun code d'autorisation créé).

Ici : la même réponse, avec une adresse de retour RELATIVE (chemin + paramètres), bonne quel que soit le relais.
"""
from urllib.parse import parse_qsl, urlencode, urlsplit

import frappe


def retour_relatif(location: str) -> str:
    """« /login?redirect-to=http://site/chemin?x=1 » → « /login?redirect-to=/chemin?x=1 ». Autre chose : inchangé. PURE."""
    debut, separateur, reste = (location or "").partition("?")
    if debut != "/login" or not separateur:
        return location
    params = []
    for cle, valeur in parse_qsl(reste, keep_blank_values=True):
        if cle == "redirect-to":
            u = urlsplit(valeur)
            if u.scheme in ("http", "https") and u.netloc:
                valeur = (u.path or "/") + ("?" + u.query if u.query else "")
        params.append((cle, valeur))
    return "/login?" + urlencode(params)


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def authorize(**kwargs):
    """Remplace `frappe.integrations.oauth2.authorize` (hooks : override_whitelisted_methods) sans rien changer d'autre."""
    from frappe.integrations import oauth2
    reponse = oauth2.authorize(**kwargs)
    r = frappe.local.response
    if r.get("type") == "redirect" and str(r.get("location") or "").startswith("/login?"):
        r["location"] = retour_relatif(r["location"])
    return reponse
