"""Catalogue combiné activé explicitement sur un site developer_mode uniquement."""
import frappe
from werkzeug.local import LocalProxy

from customization_app import assistant_articles as R
from customization_app import assistant_catalogue as C
from customization_app import detecteur_catalogue as D
from customization_app import assistant_chatgpt as A
from customization_app import assistant_valorisation as W
from customization_app import verrou_chatgpt as V
from customization_app import assistant_editeur_articles as E
from customization_app import assistant_structure_articles as S
from customization_app import assistant_medias as P
from customization_app import assistant_documents_produit as F
from customization_app.sessions_articles import fiches, service as T
from customization_app.sessions_articles import interface as UI

OUTILS = {**A.OUTILS, **R.OUTILS, **C.OUTILS, **W.OUTILS, **E.OUTILS, **S.OUTILS, **P.OUTILS, **F.OUTILS, **T.OUTILS, **D.OUTILS}


def actif():
    return bool(frappe.conf and all(frappe.conf.get(key) in (True, "1")
                                    for key in ("developer_mode", "assistant_catalogue_dev")))


def _outils():
    if not T.enabled():
        return OUTILS
    outils = OUTILS
    if fiches.actif():
        outils = {**outils, **F.OUTILS_DIRECTS}
    # Inclure toutes les lectures Articles (dont voir_garantie) sans élargir les écritures du combiné.
    from customization_app.mcp_articles import OUTILS_COPIE
    return {**outils, **{nom: spec for nom, spec in OUTILS_COPIE.items() if not spec[2]}}


def liste():
    from customization_app.mcp_articles import OUTILS_COPIE, schema_session
    mode_sessions = T.enabled()
    catalogue = {k: v for k, v in _outils().items() if k not in T.OUTILS_NON_TRANSFERABLES
                 and not (k in C.OUTILS and v[2] and k not in OUTILS_COPIE)} if mode_sessions else {k: v for k, v in OUTILS.items() if k not in T.OUTILS}
    outils = V.avec_jeton(A.outils_mcp(catalogue))
    for outil in outils:
        ecriture = catalogue[outil["name"]][2]
        outil["annotations"] = {"readOnlyHint": not ecriture, "destructiveHint": bool(ecriture),
                                "openWorldHint": outil["name"] in {"image_article", "creer_rendez_vous", "ajouter_images_article", "generer_fiches_techniques", "lancer_document_produit"}}
        if mode_sessions:
            schema_session(outil)
    return UI.decorate(outils)


def appeler(nom, arguments):
    from customization_app.mcp_chatgpt import executer
    if not actif():
        frappe.throw("Le catalogue combiné est réservé au site DEV configuré.")
    outils = _outils()
    if nom not in outils:
        frappe.throw("Outil inconnu.")
    from customization_app.mcp_articles import OUTILS_COPIE
    mode_sessions = T.enabled()
    if nom == "moi":
        # Conserver les informations de l'assistant général en plus de la lecture Articles.
        identite = executer(A.moi, {} if mode_sessions else arguments)
        if mode_sessions:
            return dict(identite, site=frappe.local.site, actions=list(outils), **T.dispatch(nom, arguments))
        identite.update(executer(R.moi, arguments))
        return dict(identite, environnement="DEV", site=frappe.local.site, actions=list(outils))
    if nom in T.OUTILS or (mode_sessions and (nom in OUTILS_COPIE or nom in F.OUTILS_DIRECTS)):
        return T.dispatch(nom, arguments)
    if not mode_sessions and nom in fiches.ECRITURES and (
            fiches.actif() or nom in ("enregistrer_format_fiche", "enregistrer_fiches")):
        frappe.throw("Utilisez le serveur Articles configuré pour les fiches directes.")
    if nom in D.OUTILS:
        return executer(D.detecter_erreurs_catalogue, arguments)
    if mode_sessions and nom in C.OUTILS and OUTILS[nom][2]:
        frappe.throw("Cette écriture doit passer par le catalogue de la session Articles ; elle n'est pas encore transférable dans un lot.")
    module = F if nom in F.OUTILS else P if nom in P.OUTILS else S if nom in S.OUTILS else E if nom in E.OUTILS else W if nom in W.OUTILS else C if nom in C.OUTILS else R if nom in R.OUTILS else A
    # Les valeurs nulles d'un objet imbriqué restent disponibles pour effacer un champ.
    return executer(getattr(module, nom), arguments)


CATALOGUE = {"nom": "aqua-world-erp-dev", "version": "1.5.0", "outils": LocalProxy(_outils),
             "instructions": "Tu travailles sur le site DEV.\n" + A.INSTRUCTIONS_GPT + "\n" + R.INSTRUCTIONS + "\n" + C.INSTRUCTIONS + "\n" + W.INSTRUCTIONS + "\n" + E.INSTRUCTIONS + "\n" + S.INSTRUCTIONS + "\n" + P.INSTRUCTIONS,
             "liste": liste, "verrou": V.controler}
INSTRUCTIONS = CATALOGUE["instructions"]
CATALOGUE["instructions"] = lambda: (INSTRUCTIONS + "\n" + F.instructions(T.enabled() and fiches.actif())
                                    + ("\n" + T.INSTRUCTIONS if T.enabled() else ""))
CATALOGUE.update(resources=UI.resources, read_resource=UI.read)
