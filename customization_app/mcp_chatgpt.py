"""Plugin ChatGPT = serveur MCP (Streamable HTTP) qui expose les outils de l'assistant (02/11/2026).

OpenAI retire les GPT personnalisés le 11 décembre 2026 ; leurs « actions » ne migrent pas. Les remplaçants, les
« plugins », sont des applications MCP branchées en mode développeur (Paramètres → Sécurité et connexion → Mode
développeur → « + » → application MCP distante). Ce module parle ce protocole, dans ERPNext même : un seul point
d'entrée, JSON-RPC 2.0 sur HTTP, méthodes initialize / tools/list / tools/call / ping.

Authentification : ChatGPT ne sait envoyer ni clé ni en-tête à une application « sans authentification » — le secret
voyage donc dans l'URL : `…/mcp_chatgpt.serveur?cle=<clé>:<secret>`, la clé API de l'utilisateur technique
assistant.chatgpt@aquaworld.local (la même que pour le GPT). Clé fausse ou absente → 401, rien d'autre. Une fois la clé
reconnue, la requête s'exécute SOUS cet utilisateur : mêmes gardes, mêmes outils, mêmes traces que par le GPT.

Un serveur = un CATALOGUE (nom, version, consignes, outils) servi sous un utilisateur. La mécanique (`traiter`, `servir`)
est partagée : mcp_articles expose un second plugin, séparé (autre URL, autre clé, autres outils), avec le même code.
"""
from __future__ import annotations

import json
import inspect
import logging
import traceback
import uuid

import frappe
from frappe.utils.password import get_decrypted_password
from werkzeug.wrappers import Response

from customization_app import assistant_chatgpt as A
from customization_app import verrou_chatgpt as V
from customization_app.mcp_fichiers import FichierMCP, ImagesMCP

VERSION_PROTOCOLE = "2025-06-18"
NOM_SERVEUR = "aqua-world-erp"

#: Le catalogue de CE serveur : les outils de l'assistant (dépenses, versements, rendez-vous…). « verrou » : contrôle fait
#: avant chaque outil (verrou_chatgpt : jeton exigé pour les écritures quand un code est posé) ; il rend les arguments
#: à passer à l'outil, ou lève — l'erreur revient à ChatGPT en clair, comme une erreur métier.
CATALOGUE = {"nom": NOM_SERVEUR, "version": "1.3.0", "instructions": A.INSTRUCTIONS_GPT, "outils": A.OUTILS,
             "liste": lambda: V.avec_jeton(A.outils_mcp()), "verrou": V.controler}


# ── Règles pures ─────────────────────────────────────────────────────────────

class ArgumentsInvalides(ValueError):
    pass


def executer(fn, arguments):
    """Distinguer une mauvaise signature d'une panne à l'intérieur de l'outil."""
    args = {k: v for k, v in arguments.items() if v is not None and v != ""}
    try:
        inspect.signature(fn).bind(**args)
    except TypeError:
        raise ArgumentsInvalides("Arguments manquants ou inconnus. Consulter le schéma de cet outil.") from None
    return fn(**args)


def diagnostic(exc, action):
    """Action du catalogue uniquement. Les drapeaux Frappe peuvent contenir des noms et des données privées."""
    if not isinstance(exc, frappe.PermissionError):
        return f"{type(exc).__name__} · Échec de l’action « {action} »."
    cible = ""
    # has_permission(..., throw=True) lève sans texte. Ne reconnaître que le
    # message générique du DocType, jamais celui d’un document individuel.
    indication = getattr(frappe.local, "flags", {}).get("error_message")
    if indication:
        modele = frappe._("No permission for {0}")
        for dt in ("Manuel Article", "Letter Head", "Dossier Produit", "Document Produit", "Format Fiche", "Item", "Brand", "File"):
            if indication == modele.format(frappe._(dt)):
                cible = f" sur « {dt} »"
                break
    return f"PermissionError · Accès refusé{cible} pendant l’action « {action} »."


def _erreur_outil(exc, nom):
    if getattr(exc, "mcp_detail", None):
        detail = dict(exc.mcp_detail, outil=nom)
        if not (detail.get("message") or "").strip():
            detail["message"] = diagnostic(exc, nom)
        return {"content": [{"type": "text", "text": detail["message"]}], "structuredContent": detail, "isError": True}
    if isinstance(exc, frappe.PermissionError):
        code = "PERMISSION_DENIED"
        message = str(exc).strip() or (
            diagnostic(exc, nom) + " Vérifier les rôles du compte. Les outils articles exigent le rôle Assistant Articles.")
    elif isinstance(exc, ArgumentsInvalides):
        code, message = "INVALID_ARGUMENT", str(exc).strip() or diagnostic(exc, nom)
    elif isinstance(exc, frappe.TimestampMismatchError):
        code = "CONFLICT"
        message = diagnostic(exc, nom) + " La fiche a changé depuis sa lecture. Relire la fiche et refaire l’aperçu."
    elif isinstance(exc, (frappe.ValidationError, frappe.DoesNotExistError)):
        code = "VALIDATION_ERROR"
        message = str(exc).strip() or diagnostic(exc, nom) + " Vérifier les valeurs et les références fournies."
    else:
        code = "INTERNAL_ERROR"
        reference = uuid.uuid4().hex[:12]
        # Ni message d'exception, ni valeurs locales, ni corps/en-têtes : ils peuvent contenir des secrets.
        frames = [(f.filename.rsplit("/", 1)[-1], f.lineno, f.name)
                  for f in traceback.extract_tb(exc.__traceback__)]
        logging.getLogger(__name__).error("MCP %s outil=%s exception=%s trace=%s", reference, nom, type(exc).__name__, frames)
        message = diagnostic(exc, nom) + " Référence de diagnostic ERPNext " + reference + ". Aucune écriture conservée."
    detail = {"error_code": code, "message": message, "outil": nom,
              "origine": "permission" if code == "PERMISSION_DENIED" else "concurrence" if code == "CONFLICT" else "erpnext" if code == "VALIDATION_ERROR" else "connecteur"}
    if isinstance(exc, frappe.PermissionError):
        detail["exception"] = type(exc).__name__
    return {"content": [{"type": "text", "text": message}], "structuredContent": detail, "isError": True}


def traiter(message: dict, appeler, catalogue: dict | None = None) -> dict | None:
    """Réponse JSON-RPC à un message MCP. `appeler(nom, arguments)` exécute l'outil (injecté : testable sans Frappe).
    `catalogue` = {nom, version, instructions, outils, liste} du serveur (celui de l'assistant par défaut).
    None = notification, rien à renvoyer. Pure."""
    c = catalogue or CATALOGUE
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Un objet JSON-RPC est attendu."}}
    ident = message.get("id")
    methode = message.get("method") or ""
    params = message.get("params", {})
    if not isinstance(methode, str) or not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": "method doit être un texte et params un objet."}}
    if methode.startswith("notifications/"):
        return None
    if methode == "initialize":
        res = {"protocolVersion": VERSION_PROTOCOLE, "capabilities": {"tools": {"listChanged": True}},
               "serverInfo": {"name": c["nom"], "version": c["version"]},
               "instructions": c["instructions"]() if callable(c["instructions"]) else c["instructions"]}
        if c.get("resources") and c["resources"]():
            res["capabilities"]["resources"] = {"listChanged": False}
    elif methode == "ping":
        res = {}
    elif methode == "tools/list":
        res = {"tools": c["liste"]()}
    elif methode == "resources/list" and c.get("resources"):
        res = {"resources": c["resources"]()}
    elif methode == "resources/read" and c.get("read_resource"):
        try:
            res = c["read_resource"](params.get("uri"))
        except ValueError:
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": "Ressource inconnue."}}
    elif methode == "tools/call":
        nom = params.get("name")
        if not isinstance(nom, str) or nom not in c["outils"]:
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": "Outil inconnu : %s" % nom}}
        try:
            arguments = params.get("arguments", {})
            if not isinstance(arguments, dict):
                raise ArgumentsInvalides("arguments doit être un objet JSON ; utiliser {} pour un outil sans argument.")
            if c.get("verrou"):
                arguments = c["verrou"](nom, arguments)
            resultat = appeler(nom, arguments)
            fichier = resultat if isinstance(resultat, (FichierMCP, ImagesMCP)) else None
            serialise = frappe.as_json(fichier.informations if fichier else resultat, indent=None, ensure_ascii=False)
            resultat = json.loads(serialise)  # dates, décimaux et lignes enfants deviennent du JSON MCP
            res = {"content": [{"type": "text", "text": serialise}],
                   "structuredContent": resultat if isinstance(resultat, dict) else {"resultat": resultat}, "isError": False}
            if fichier:
                res["content"].extend(fichier.blocs())
        except Exception as e:
            res = _erreur_outil(e, nom)
    else:
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "Méthode inconnue : %s" % methode}}
    return {"jsonrpc": "2.0", "id": ident, "result": res}


# ── Point d'entrée HTTP ──────────────────────────────────────────────────────

def _reponse(corps, statut=200):
    r = Response(json.dumps(corps, ensure_ascii=False) if corps is not None else "", status=statut,
                 mimetype="application/json" if corps is not None else None)
    r.headers["MCP-Protocol-Version"] = VERSION_PROTOCOLE
    return r


def _authentifier(cle: str, utilisateur: str = A.UTILISATEUR) -> bool:
    """`clé:secret` de l'utilisateur technique, comparés en clair avec le secret déchiffré de sa fiche."""
    if not cle or ":" not in cle:
        return False
    api_key, secret = cle.split(":", 1)
    u = frappe.db.get_value("User", utilisateur, ["api_key", "enabled"], as_dict=True)
    if not u or not u.enabled or not u.api_key or u.api_key != api_key:
        return False
    attendu = get_decrypted_password("User", utilisateur, "api_secret", raise_exception=False)
    return bool(attendu) and secret == attendu


def appeler_dans(module):
    """`appeler(nom, arguments)` qui exécute la fonction `nom` du module, sans les arguments vides."""
    def appeler(nom, arguments):
        fn = getattr(module, nom)
        return executer(fn, arguments)
    return appeler


_appeler = appeler_dans(A)


def servir(cle, utilisateur: str, appeler, catalogue: dict):
    """Le corps d'un serveur MCP : clé de `utilisateur` sur l'URL, un message JSON-RPC en POST, exécuté SOUS cet
    utilisateur avec les outils du `catalogue` ; une écriture réussie est acquise (commit).
    GET : pas de flux SSE ici (405). DELETE : fin de session (204)."""
    if frappe.request.method == "GET":
        return _reponse({"erreur": "Ce serveur MCP répond en POST (Streamable HTTP sans flux)."}, 405)
    if frappe.request.method == "DELETE":
        return _reponse(None, 204)
    # Corps JSON → Frappe ne lit plus la chaîne de requête dans form_dict : la clé se prend sur l'URL elle-même.
    cle = cle or frappe.request.args.get("cle") or frappe.get_request_header("X-Cle")
    if (utilisateur is None and frappe.session.user == "Guest") or (utilisateur is not None and not _authentifier(cle, utilisateur)):
        return _reponse({"erreur": "Clé invalide."}, 401)
    try:
        message = json.loads(frappe.request.get_data(as_text=True) or "{}")
    except ValueError:
        return _reponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON illisible"}}, 400)
    if not isinstance(message, dict):
        return _reponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Un objet JSON-RPC est attendu (pas de lots)."}}, 400)
    if utilisateur is not None:
        frappe.set_user(utilisateur)
    reponse = traiter(message, appeler, catalogue)
    if reponse is None:
        return _reponse(None, 202)
    if "result" in reponse and message.get("method") == "tools/call" and not reponse["result"].get("isError"):
        frappe.db.commit()                 # une écriture passée par ChatGPT est acquise
    elif message.get("method") == "tools/call":
        # Frappe commit automatiquement les POST réussis ; une erreur métier MCP
        # reste un HTTP 200 et doit donc annuler explicitement ses écritures.
        frappe.db.rollback()
    return _reponse(reponse)


@frappe.whitelist(allow_guest=True, methods=["POST", "GET", "DELETE"])
def serveur(cle=None):
    """Le serveur MCP de l'assistant (dépenses, versements, rendez-vous)."""
    from customization_app import mcp_dev
    if mcp_dev.actif():
        return servir(cle, A.UTILISATEUR, mcp_dev.appeler, mcp_dev.CATALOGUE)
    return servir(cle, A.UTILISATEUR, _appeler, CATALOGUE)
