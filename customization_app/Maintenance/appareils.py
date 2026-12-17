"""Une unité de main-d’œuvre désigne un appareil (échéancier + article), jamais toute une famille."""
from collections import Counter, defaultdict
import json

import frappe
from frappe.utils import getdate

from customization_app import relances_config as RC
from customization_app.Maintenance import accessoires as ACC

CONTROLE = "À contrôler"
QUANTITE = "Quantité à contrôler"
SOLDE = "Entretien soldé"
PIECES = "Pièces achetées"


def services(fams):
    correspondance = {f["article_entretien"]: f["code"] for f in fams if f.get("article_entretien")}
    correspondance["M-E-PF"] = "PF"
    return correspondance


def installe(ligne, jour):
    debut = ligne.get("start_date")
    return not debut or getdate(debut) <= getdate(jour)


def deja_equipe(lignes, jour):
    """Une machine achetée ce jour empêche une devinette, même si sa visite n’est pas à solder."""
    return any(i["famille"] and installe(i, jour) for i in lignes)


def parc(client, jour, fams, commande=None, lignes=None):
    """Même parc pour la proposition du technicien et le contrôle de nuit.
    L’accessoire du n° 85 partage la visite de l’osmoseur. Une vente du jour
    ne justifie pas l’entretien de la machine qu’elle vient de créer.
    """
    if lignes is None:
        lignes = ACC.parc(client, fams)
    lies = {}
    disponibles = defaultdict(list)
    for i in lignes:
        # Le lien seul ne prouve pas une vente. Une fiche type porte la commande
        # d’entretien, mais aucune quantité du modèle n’y a été vendue.
        if commande and i["sales_order"] == commande and i.get("quantite", 1) is not None:
            continue
        if not i["famille"] or not installe(i, jour):
            continue
        ms, code = i["parent"], i["item_code"]
        if code in ACC.ACCESSOIRES:
            if ms not in lies:
                lies[ms] = ACC.liaison(frappe.get_doc("Maintenance Schedule", ms), fams)[1]
            if code in lies[ms]:
                continue
        disponibles[i["famille"]].append(i)
    return disponibles


def options(par_famille, fams):
    """Tous les appareils identifiables. Seule la famille facturée donne une présélection."""
    possibles = {}
    lignes = [i for groupe in par_famille.values() for i in groupe]
    nombre = Counter((i["parent"], i["item_code"]) for i in lignes)
    identifiables = [i for i in lignes if i.get("quantite") in (None, 1)
                     and nombre[i["parent"], i["item_code"]] == 1]
    for service, famille in services(fams).items():
        possibles[service] = [
            dict(ms=i["parent"], code=i["item_code"], debut=str(i["start_date"] or ""),
                 unique=i["famille"] == famille and len(par_famille[famille]) == 1)
            for i in sorted(identifiables, key=lambda ligne: ligne["famille"] != famille)
        ]
    return possibles


def proposer(client, jour):
    fams = RC.familles()
    return options(parc(client, jour, fams), fams)


def _sans_choix(selection):
    return selection is None or (isinstance(selection, list) and all(p is None for p in selection))


def _paires_valides(selection, offres, quantite, parc, famille):
    """Conserver le surplus du n° 91 si tous les appareils de la famille sont déjà désignés."""
    if not isinstance(selection, list) or len(selection) > quantite:
        return []
    paires = []
    for paire in selection:
        if paire is None:
            continue
        if not isinstance(paire, (list, tuple)) or tuple(paire) not in offres:
            return []
        paires.append(tuple(paire))
    if not paires or len(set(paires)) != len(paires):
        return []
    if len(paires) == quantite or len(paires) == sum(map(len, parc.values())):
        return paires
    memes = parc.get(famille, ())
    if len(paires) == len(memes) and all((i["parent"], i["item_code"]) in paires for i in memes):
        return paires
    return []


def repartir(quantites, choix, par_famille, fams):
    """La sélection doit être complète dans la limite du parc. Une sélection périmée
    ne bascule jamais automatiquement sur l’autre appareil. Une même paire
    ne peut servir deux fois, même sur une commande de quantité deux.
    """
    retenus, controles, vus = {}, set(), set()
    familles = services(fams)
    possibles = options(par_famille, fams)
    # Un choix exprès prime sur une correspondance automatique d’une autre ligne.
    for service in sorted(quantites, key=lambda s: (_sans_choix(choix.get(s)), s)):
        qte = quantites[service]
        famille = familles.get(service)
        if not famille or qte <= 0 or int(qte) != qte:
            controles.add(service)
            continue
        if service not in choix and not par_famille:
            # Aucune machine connue. Seule la nuit peut créer la fiche type sous conditions.
            if qte != 1:
                controles.add(service)
            continue
        offres = [(v["ms"], v["code"]) for v in possibles[service]]
        selection = choix.get(service)
        if _sans_choix(selection):
            selection = [(v["ms"], v["code"]) for v in possibles[service] if v["unique"]]
        paires = _paires_valides(selection, offres, qte, par_famille, famille)
        if not paires or vus.intersection(paires):
            controles.add(service)
            continue
        retenus[service] = paires
        vus.update(paires)
    return retenus, controles


def memoriser(so, choix, jour):
    fams = RC.familles()
    quantites = Counter()
    connus = services(fams)
    for ligne in so.items:
        if ligne.item_code in connus or ligne.item_code.startswith("M-E-"):
            quantites[ligne.item_code] += ligne.qty
    if not quantites:
        return
    retenus, controles = repartir(quantites, choix, parc(so.customer, jour, fams), fams)
    if controles:
        # Seule une absence de choix peut être résolue automatiquement à la livraison.
        # Un appareil explicitement choisi puis retiré du parc nécessite le bureau.
        so.custom_suivi_entretien = CONTROLE
        for code in controles:
            retenus[code] = [] if _sans_choix(choix.get(code)) else {"a_revoir": True}
    so.custom_appareils_entretien = json.dumps(retenus)


def livrees(commande, codes):
    """Quantités des services effectivement livrés, indépendantes du nombre
    d’articles de la commande et du nombre de bons de livraison.
    """
    return dict(frappe.db.sql("""
        select i.item_code, sum(i.qty)
        from `tabDelivery Note Item` i join `tabDelivery Note` d on d.name=i.parent
        where d.docstatus=1 and d.status!='Closed' and i.against_sales_order=%s and i.item_code in %s
        group by i.item_code""", (commande, tuple(codes))))


def tracer_pieces(ms, code, jour, commande, ambigu=False):
    """Journal sur la visite ouverte, indépendant des preuves d’entretien et des marques de relance."""
    visites = ACC.ouvertes(ms, code)
    if not visites:
        return False
    ref = visites[0]
    trace = f"{jour} · {commande} · {PIECES}" + (" (appareil à confirmer)" if ambigu else "")
    if any(f" · {commande} · " in (r.get("custom_pieces_achetees") or "")
           for r in ms.schedules if r.item_code == code):
        return None  # Déjà tracée, ne pas reporter cet achat sur la famille suivante.
    anciennes = (ref.get("custom_pieces_achetees") or "").splitlines()
    ref.custom_pieces_achetees = "\n".join(anciennes + [trace])
    frappe.db.set_value("Maintenance Schedule Detail", ref.name, "custom_pieces_achetees",
                        ref.custom_pieces_achetees, update_modified=False)
    return True
