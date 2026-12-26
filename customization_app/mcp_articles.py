"""Plugin ChatGPT « articles » = second serveur MCP (Streamable HTTP), SÉPARÉ du plugin assistant (05/11/2026).

Autre URL (`…/mcp_articles.serveur?cle=<clé>:<secret>`), autre clé (celle de l'utilisateur technique
articles.chatgpt@aquaworld.local), autres outils (assistant_articles : chercher, fiche, créer, modifier, prix, image).
Dans ChatGPT on le branche comme une application MCP distante à part entière : on peut l'activer sans l'autre.
Même protocole et même mécanique que mcp_chatgpt (JSON-RPC 2.0 : initialize / tools/list / tools/call / ping), servie
par `mcp_chatgpt.servir` avec ce catalogue-ci.
"""
from __future__ import annotations

import frappe
from werkzeug.local import LocalProxy

from customization_app import assistant_articles as R
from customization_app import mcp_chatgpt as M
from customization_app import assistant_medias as P, assistant_documents_produit as F
from customization_app import mcp_dev
from customization_app import assistant_editeur_articles as E
from customization_app import assistant_structure_articles as S
from customization_app import assistant_catalogue as C
from customization_app import detecteur_catalogue as D
from customization_app.sessions_articles import fiches, service as T
from customization_app.sessions_articles import interface as UI

NOM_SERVEUR = "aqua-world-articles"

OUTILS_CATALOGUE = {nom: C.OUTILS[nom] for nom in (
    "listes_prix", "groupes_promotions", "rechercher_articles", "rechercher_tarifs", "enregistrer_tarif",
    "schema_promotions", "rechercher_promotions", "fiche_promotion", "enregistrer_promotion", "simuler_promotions",
)}
OUTILS_METIER = {**R.OUTILS, **E.OUTILS, **S.OUTILS, **OUTILS_CATALOGUE, **D.OUTILS}
OUTILS_GARANTIES = {
    "voir_garantie": ("Lire la garantie effective de l’article sur la source publiée, ou dans la copie si session est fournie.",
        {"article": ["string", "Code article exact"]}, False, ["article"]),
    "definir_garantie": ("Créer ou mettre à jour la garantie de cette cible dans la copie ouverte. "
        "Un texte omis est conservé. Une chaîne vide l’efface. La publication passe par la revue humaine.",
        {"cible_type": ["string", "Type de cible ERPNext", {"enum": ["Item", "Item Group"]}],
         "cible": ["string", "Code article ou nom du groupe"], "duree_mois": ["integer", "Durée en mois", {"minimum": 0}],
         "actif": ["boolean", "Publier cette règle comme active"], "couverture": ["string", "Ce qui est couvert"],
         "exclusions": ["string", "Ce qui est exclu"], "conditions": ["string", "Conditions de garantie"]},
        True, ["cible_type", "cible", "duree_mois", "actif"]),
}
OUTILS_MEDIAS = {**P.OUTILS, **F.OUTILS}
OUTILS_COPIE = {**OUTILS_METIER, **OUTILS_GARANTIES, **OUTILS_MEDIAS}
OUTILS = {**OUTILS_COPIE, **T.OUTILS}


def schema_session(outil):
    """Les deux serveurs partagent le même contrat pour les outils du catalogue Articles."""
    nom = outil["name"]
    if fiches.direct(nom):
        outil["inputSchema"]["additionalProperties"] = False
        if nom == "lancer_document_produit":
            outil["description"] = ("Composer le PDF de fiche ou manuel sans IA. Sur demande expresse avec ia_du_site=1, "
                                    "rédaction, traduction ou lecture des photos par le site. Valider via valider_fiches.")
            outil["inputSchema"]["properties"]["action"]["enum"] = ["pdf", "fiche", "photos", "variantes", "traduire"]
            outil["inputSchema"]["properties"]["document"]["description"] = "Version pour PDF ou traduction"
        elif nom == "preparer_dossier_produit":
            outil["description"] = ("Créer ou régler le dossier sur la source, aperçu avant appliquer=1. "
                                    "Fournir modifie_le si modification. Les consignes sont réservées à l’entreprise. " + F.CHOIX_FICHE)
            outil["inputSchema"]["properties"]["valeurs"]["description"] = (
                "format_fiche ou format_manuel seul, ou modèle de fiche, plans, présentation, variantes, sources et images. "
                "Les listes remplacent la sélection. Relire le dossier avant modification.")
        return
    if nom not in OUTILS_COPIE:
        return
    ecriture = OUTILS_COPIE[nom][2]
    schema = outil["inputSchema"]
    schema["properties"]["session"] = {
        "type": "string",
        "description": ("Identifiant de la session Articles ouverte pour cette modification." if ecriture else
                        "Identifiant de la copie à consulter. Omettre pour lire la source publiée sans créer de session."),
    }
    if ecriture:
        schema["required"] = [*schema["required"], "session"]


def _outils_sessions():
    return {**OUTILS, **F.OUTILS_DIRECTS} if fiches.actif() else OUTILS


def liste():
    mode_sessions = T.enabled()
    if not mode_sessions and not mcp_dev.actif():
        return R.outils_mcp()
    catalogue = _outils_sessions() if mode_sessions else OUTILS_METIER
    outils = R.A.outils_mcp(catalogue)
    for outil in outils:
        ecriture = catalogue[outil["name"]][2]
        outil["annotations"] = {"readOnlyHint": not ecriture, "destructiveHint": bool(ecriture),
                                "openWorldHint": outil["name"] in {"image_article", "ajouter_images_article", "generer_fiches_techniques", "lancer_document_produit"}}
        if mode_sessions and outil["name"] in T.OUTILS_NON_TRANSFERABLES:
            outil["description"] += " En session, cet outil signale la migration distincte requise pour un changement de schéma."
        if mode_sessions:
            schema_session(outil)
    return UI.decorate(outils)


def _appeler(nom, arguments):
    if nom not in CATALOGUE["outils"]:
        raise M.ArgumentsInvalides("Outil inconnu.")
    if T.enabled():
        return T.dispatch(nom, arguments)
    if mcp_dev.actif():
        return _appeler_direct(nom, arguments)
    return M.executer(getattr(R, nom), arguments)


def _appeler_direct(nom, arguments):
    if nom in D.OUTILS:
        return M.executer(D.detecter_erreurs_catalogue, arguments)
    R._acces()
    if nom not in OUTILS_METIER:
        raise M.ArgumentsInvalides("Outil inconnu.")
    module = C if nom in OUTILS_CATALOGUE else S if nom in S.OUTILS else E if nom in E.OUTILS else R
    result = M.executer(getattr(module, nom), arguments)
    if nom == "moi":
        result = dict(result, actions=list(OUTILS_METIER))
    return result


INSTRUCTIONS = """Tu gères les ARTICLES d'Aqua World & Servicing (Tunisie), en français.
Pour trouver un article : chercher_article, puis fiche_article ou lire_fiche_article.
Pour les champs et tables : schema_article découvre les noms techniques et leurs restrictions ;
editer_article modifie seulement les valeurs/lignes demandées, avec aperçu et version modifie_le.
creer_fiche_article crée une fiche complète avec champs standards, personnalisés et tables ;
creer_article reste le raccourci métier (TVA 7/19, sortie magasin, prix par liste).
Prix de vente TTC, prix d'achat HT, montants en DT à trois décimales. Utiliser definir_prix pour les tarifs,
jamais les champs de coût calculés pour changer les prix ou le stock comptable.
Les modèles et variantes se créent avec creer_modele / creer_variante. Leur table attributes peut être éditée
avec editer_article sous réserve des validations ERPNext. Les champs système/calculés restent protégés.
Image depuis une URL publique : image_article. Une synchronisation WooCommerce active peut reprendre les champs modifiés.
L'éditeur de fiches et de définitions exige les permissions natives ; rapporter tout refus sans le contourner.
Les outils de tarifs et promotions utilisent le rôle Assistant Articles et les validations métier ERPNext.
""" + E.INSTRUCTIONS + "\n" + S.INSTRUCTIONS + "\n" + C.INSTRUCTIONS_PROMOTIONS


def _catalogue():
    if T.enabled():
        return {"nom": NOM_SERVEUR, "version": "2.3.0", "instructions": lambda: INSTRUCTIONS + "\n" + P.INSTRUCTIONS + "\n" + F.instructions(fiches.actif()) + "\n" + T.INSTRUCTIONS,
                "outils": _outils_sessions(), "liste": liste, "resources": UI.resources, "read_resource": UI.read}
    if mcp_dev.actif():
        return {"nom": NOM_SERVEUR, "version": "2.0.0", "instructions": lambda: INSTRUCTIONS,
                "outils": OUTILS_METIER, "liste": liste}
    return {"nom": NOM_SERVEUR, "version": "1.0.0", "instructions": lambda: R.INSTRUCTIONS,
            "outils": R.OUTILS, "liste": R.outils_mcp}


# Les workers servent plusieurs sites. Résoudre le catalogue dans le contexte de la requête.
CATALOGUE = LocalProxy(_catalogue)


@frappe.whitelist(allow_guest=True, methods=["POST", "GET", "DELETE"])
def serveur(cle=None):
    """Le serveur MCP des articles. POST : un message JSON-RPC. GET : 405. DELETE : 204."""
    # En mode sessions, une authentification ERPNext individuelle (API/OAuth/cookie) est acceptée.
    individuel = T.enabled() and frappe.session.user != "Guest" and not cle and not frappe.get_request_header("X-Cle") and not frappe.request.args.get("cle")
    return M.servir(cle, None if individuel else R.UTILISATEUR, _appeler, CATALOGUE)
