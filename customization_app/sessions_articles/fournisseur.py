"""Client réservé au traitement Documents produit d'une copie."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
from unittest.mock import patch


def hote_autorise(host):
    if not isinstance(host, str) or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}", host):
        raise ValueError("Configurer le nom DNS exact du fournisseur IA des Documents produit.")
    return host


def verifier_requete(request, host):
    url = request.url
    if not (request.method == "POST" and url.scheme == "https" and url.host == host
            and url.port in (None, 443) and not url.userinfo and url.path == "/v1/chat/completions"):
        raise ValueError("Destination IA interdite pour cette copie Articles.")


@contextmanager
def client_document(config):
    import httpx
    import openai
    from aquaworld_ia.ia import client

    host = hote_autorise(config.get("document_ai_host"))
    keyfile = config.get("document_ai_key_file")
    if not keyfile or not Path(keyfile).is_absolute():
        raise ValueError("Configurer le fichier privé de la clé IA dédiée aux Documents produit.")
    with os.fdopen(os.open(keyfile, os.O_RDONLY | os.O_NOFOLLOW)) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ValueError("Le fichier de la clé IA doit être privé (0600).")
        key = stream.read().strip()
    if not key:
        raise ValueError("Clé IA de session absente.")
    # Le client natif est aussi utilisé par les threads de lecture de photos.
    # Le transport vérifie chaque requête, même en dehors du contexte Frappe.
    with httpx.Client(trust_env=False, follow_redirects=False,
                      event_hooks={"request": [lambda req: verifier_requete(req, host)]}) as transport:
        transport._articles_document_client = True
        sdk = openai.OpenAI(api_key=key, base_url="https://" + host + "/v1", http_client=transport)
        with patch.object(openai, "OpenAI", return_value=sdk), patch.object(client, "cle_api", return_value=key):
            yield
