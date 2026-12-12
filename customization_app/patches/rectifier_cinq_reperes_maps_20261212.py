"""Reprendre hors ligne les cinq épingles vérifiées sur le DEV le 12/12/2026.

Chaque entrée associe l'empreinte (fiche, lien) à l'ancien point et au repère
lu dans ce lien. La clé dérivée des données de la fiche lie la correction au
client, au texte, au lien et au secteur d'origine. Le dépôt ne contient ainsi
ni identité, ni lien, ni coordonnées en clair. Le sixième lien, dont l'adresse
avait changé, est exclu. Pour prévisualiser, appeler appliquer() sans argument.
"""
import hashlib
import json
from base64 import urlsafe_b64encode

import frappe
from cryptography.fernet import Fernet, InvalidToken

from customization_app import geocodage_adresses as geo
from customization_app import tournee_optimisation as tournee


REPERES = {
    "3e907ee8179257cd8cc84e641d2cba6dad32dcee8b99563c2aa21aca92652da1": "gAAAAABrHZGxWF8YsoEwsooK8O9X5dYyY1PwJdvdm2yR52OlopDYtebPzKlbtzE1oNdzYAkAbfH75YZmK76-Rn1-sGzRmMAgtBgrFmxMh7r_whzpa2nKAd5pD5uQLkSzQhCz_JchHXeCFP4qQH-z_MHxZeQd3OAOnfNgGuTzX9ix_CsGJT90EX0CFK4q_Uv749HrZawZC1Oa",
    "4642b9d7593d33ed24990a4a3c80cbb9c0a1a95d99314ddaad67664e0f39cbad": "gAAAAABrHZGxvGntI-m7bczXSwhR57RbOslwC9T6ebEI3kayNYF9dE9rxKJG2jo6f_X6eKpc7dL-XPA3PzN4gmKiDopHqCcIU2yE92njrwjoghzuCw38QKlJyOXxPbSOGvwwnSKJdN16hMdHEHNWpQOVoQxOmeByUksWIBXypxHs0rhk7UCis_8=",
    "5ea13b0732761fdaf70c7470c992f44b81c2e69a2d186e0470b134949d38a815": "gAAAAABrHZGxOW_uW7rLT0Srz2LByy7W20sUBPpndRZu9NgiIpUw2mpdTo2aFnaUarWJmHiVj8fIRRRTsTuRyEgrI1JwauULaSC75vBYmeGNbkynN2JOTuQQOZdVMK5OR9eExXmZ98Kjng3CkpRsurKNTnAkNKxmt-hf90-SLK6WgPcNAxE_EcI=",
    "62c2f92e04bb4a5719ba8e9739792c557d0f52d67bd935b67b0901f834668b40": "gAAAAABrHZGx44XKc-Sa7BsgthprCBWIO8as_xhCVYAFypj9ZV7NGxm9mX73hhz0m3nIyaXvwn2LAwQg_yCqFvBwEacG3MjcSfSWLHWhE9CgsdGjouTp3qUSqH_xtpB-2RYoMNb1xMH0fIS0QQMwTzvUrg1A1Efr93bssoG2PBpQ04wNSkkoACA=",
    "d44863af5a7976d1420a0c767a89dc95ec1b88b252bfbe6a0625e1418d47c4be": "gAAAAABrHZGxDZEuS6N5M8D_H1vTR860io9powfqNfnhrs7lQRVEUaHlHxffCGkf_mlQ0UZISd_VImQ5jHEZjWFMsX12pKd0NYme1WYeLftdK8bZhIry1DRNddmuiazbZKQZcUJ2NnwRjzOH-ti18hKnJuEp_P5haz4Ht9u1DaIeh2z1oceuERA="
}


def _empreinte(*valeurs):
    contenu = json.dumps(valeurs, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(contenu.encode()).hexdigest()


def _cible(a):
    return _empreinte("maps-20261212", a.name, a.custom_lien_google_map)


def _cle(a, client):
    empreinte = _empreinte("repere-20261212", client, a.name, geo.signature(a), a.custom_secteur)
    return urlsafe_b64encode(bytes.fromhex(empreinte))


def _cibles():
    champs = ("custom_lien_google_map", "custom_secteur", "custom_latitude", "custom_longitude",
              "custom_geocode_source", *geo.CHAMPS_ETAT)
    if not all(frappe.db.has_column("Address", champ) for champ in champs):
        return []
    adresses = frappe.get_all("Address", filters={"custom_lien_google_map": ["is", "set"]},
                              fields=["name", "custom_lien_google_map"], order_by="name asc",
                              limit_page_length=0)
    return [a.name for a in adresses if _cible(a) in REPERES]


def _correction(a, centres, ecrire):
    # Relire le lien sous verrou et respecter toute correction plus récente.
    jeton = REPERES.get(_cible(a))
    if (not jeton or a.disabled or a.country != "Tunisia" or a.custom_geocode_valide_par
            or a.custom_geocode_statut != "À vérifier" or a.custom_geocode_source != "texte google estimé"
            or a.custom_geocode_motif == "Adresse modifiée : position à vérifier."
            or a.custom_geocode_signature != geo.signature(a)):
        return
    clients = {l.link_name for l in a.links if l.link_doctype == "Customer"}
    if len(clients) != 1:
        return
    client = clients.pop()
    if not client or frappe.db.get_value("Customer", client, "disabled", for_update=ecrire) != 0:
        return
    try:
        donnees = json.loads(Fernet(_cle(a, client)).decrypt(jeton.encode()))
    except InvalidToken:
        return
    if geo.position(a.custom_latitude, a.custom_longitude) != tuple(donnees["old"]):
        return

    point = geo.position(*donnees["point"])
    secteur = a.custom_secteur
    if (not point or tournee.position_grossiere(point) or not secteur or secteur == "Hors Secteur"
            or not centres.get(secteur) or not tournee.plausible(point, secteur, centres)):
        return
    return dict(custom_latitude=point[0], custom_longitude=point[1],
                custom_geocode_statut="Fiable", custom_geocode_source="lien adresse",
                custom_geocode_motif="Repère explicite relu dans le lien Google Maps de l’adresse.",
                custom_geocode_signature=geo.signature(a), custom_geocode_expire_le=None,
                custom_geocode_valide_par=None)


def appliquer(ecrire=False):
    noms = _cibles()
    centres = tournee._centres_secteurs() if noms else {}
    retenues = 0
    for nom in noms:
        try:
            adresse = frappe.get_doc("Address", nom, for_update=ecrire)
        except frappe.DoesNotExistError:
            continue
        valeurs = _correction(adresse, centres, ecrire)
        if not valeurs:
            continue
        if ecrire:
            frappe.db.set_value("Address", nom, valeurs)
        retenues += 1
    return {"attendues": len(REPERES), "retrouvees": len(noms), "eligibles": retenues,
            "corrigees": retenues if ecrire else 0}


def execute():
    bilan = appliquer(ecrire=True)
    print("Repères Maps du 12/12/2026 — {corrigees} correction(s) sur {attendues} prévues, "
          "{retrouvees} lien(s) retrouvé(s).".format(**bilan))
