"""Expliquer une ventilation existante, sans déplacer ni recalculer la dette.

Les frais identifiés sont déjà compris dans le solde de dette. Un paiement
partiel ne permet jamais de supposer que le timbre reste dû. La livraison totale
d'une commande ne suffit pas non plus à dater son reliquat sur un BL arbitraire.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


MILLIEME = Decimal("0.001")
ZERO = Decimal("0.000")


def _montant(value):
    try:
        valeur = Decimal(str(value if value is not None else 0))
        if not valeur.is_finite() or valeur < 0:
            raise ValueError("Montant négatif ou non fini")
        return valeur.quantize(MILLIEME, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Montant de rapprochement invalide") from exc


def _nom(value):
    return str(value or "").strip()


def _date_valide(value):
    if isinstance(value, (date, datetime)):
        return True
    try:
        date.fromisoformat(str(value))
        return True
    except (ValueError, TypeError):
        return False


def _documents(donnees, facture=None, ajouter_livraisons=False):
    """Uniquement les identités natives explicitement présentes dans les sources."""
    documents = []

    def ajouter(doctype, name):
        if _nom(name) and not _nom(name).startswith("solde:"):
            doc = {"doctype": doctype, "name": _nom(name)}
            if doc not in documents:
                documents.append(doc)

    ajouter("Sales Order", donnees.get("commande"))
    if facture:
        ajouter("Sales Invoice", facture)
    for dette in donnees.get("dettes") or []:
        type_piece = dette.get("piece_type") or "Payment Entry"
        if type_piece in ("Payment Entry", "Journal Entry"):
            ajouter(type_piece, dette.get("piece"))
    if ajouter_livraisons:
        for livraison in donnees.get("livraisons") or []:
            ajouter("Delivery Note", livraison.get("bl"))
    return documents


def expliquer_rapprochement(donnees, ventilation):
    """PURE : documenter les certitudes sans modifier les chiffres ni les sources.

    Les frais ne sont prouvés dus que sur une source complète sans couverture,
    avec identité des pièces et égalités exactes au millime. Les anomalies du
    lecteur et du moteur sont toutes conservées dans ``motifs``.
    """
    inconnu = _montant(ventilation.get("a_rapprocher"))
    affecte_commande = _montant(ventilation.get("livree_non_datee"))
    motifs = [str(m) for source in (donnees, ventilation) for m in source.get("anomalies") or []]
    preuves = []
    resultat = {"frais_identifies": 0.0, "frais_a_rapprocher": 0.0, "reste_a_expliquer": float(inconnu),
                "commande_entierement_livree": False, "preuves": preuves, "motifs": motifs}
    commande, client = _nom(donnees.get("commande")), _nom(donnees.get("client"))
    lots = donnees.get("livraisons") or []
    dettes = donnees.get("dettes") or []
    couvertures = donnees.get("couvertures") or []
    frais_sur_bl = lots[0].get("frais_fixes") if len(lots) == 1 else []
    frais = frais_sur_bl or donnees.get("frais_fixes") or []
    identites_valides = bool(commande and client and commande == _nom(ventilation.get("commande"))
                            and client == _nom(ventilation.get("client")))
    noms_bl = [_nom(l.get("bl")) for l in lots]
    pieces_dette = [_nom(d.get("piece")) for d in dettes]
    identites_valides = bool(identites_valides and noms_bl and all(noms_bl)
                            and len(noms_bl) == len(set(noms_bl))
                            and all(_date_valide(l.get("jour")) for l in lots)
                            and (pieces_dette or any(_nom(c.get("piece")) and c.get("montant") for c in couvertures))
                            and all(p and not p.startswith("solde:") for p in pieces_dette)
                            and len(pieces_dette) == len(set(pieces_dette)))
    for ligne in (*dettes, *couvertures):
        cibles = ligne.get("cibles") or []
        if isinstance(cibles, str):
            cibles = [cibles]
        if any(c not in noms_bl for c in cibles):
            identites_valides = False
    if not identites_valides:
        motifs.append("Les identités de commande, livraison ou pièce ne permettent pas de confirmer le rapprochement.")
    try:
        commercial = _montant(donnees.get("total"))
        non_livre = _montant(donnees.get("montant_non_livre"))
        total_lots = sum((_montant(l.get("montant")) for l in lots), ZERO)
        total_dettes = sum((_montant(d.get("montant")) for d in dettes), ZERO)
        total_couvertures = sum((_montant(c.get("montant")) for c in couvertures), ZERO)
        total_frais = sum((_montant(f.get("montant")) for f in frais), ZERO)
        total_ventile = _montant(ventilation.get("total"))
        conserve = (total_ventile == total_dettes
                    == _montant(ventilation.get("livree")) + _montant(ventilation.get("non_livree")) + inconnu)
        valeurs_coherentes = commercial == total_lots + non_livre and conserve
    except ValueError:
        motifs.append("Un montant source est invalide : aucun frais dû ne peut être confirmé.")
        valeurs_coherentes = False
        non_livre, total_couvertures, total_frais = None, None, ZERO

    entierement_livree = bool(identites_valides and donnees.get("complet")
                             and valeurs_coherentes and non_livre == ZERO)
    resultat["commande_entierement_livree"] = entierement_livree
    frais_documentes = bool(frais and all(
        f.get("doctype") == "Sales Order" and _nom(f.get("name")) == commande
        and _nom(f.get("compte")) and _montant(f.get("montant")) > ZERO
        for f in frais)) if valeurs_coherentes else False
    # Sans identité de ligne de taxe, deux entrées strictement identiques ne
    # constituent pas la preuve de deux frais distincts.
    if frais_documentes:
        clefs = [(f["doctype"], f["name"], f["compte"], _nom(f.get("description")),
                  _montant(f.get("montant"))) for f in frais]
        if len(clefs) != len(set(clefs)):
            frais_documentes = False
            motifs.append("Des frais fixes identiques sont répétés : leur montant doit être vérifié.")
    if entierement_livree and frais_documentes and frais_sur_bl:
        lot = lots[0]
        libelles = ", ".join(dict.fromkeys(_nom(f.get("description")) or f["compte"] for f in frais))
        preuves.append({"description": f"{total_frais:.3f} DT de frais ({libelles}) figurent sur la commande "
                        f"et sur le bon de livraison {lot['bl']} du {lot['jour']}. Ils sont inclus dans le TTC du bon.",
                        "documents": _documents(donnees, ajouter_livraisons=True)})
        if not couvertures and total_dettes == commercial:
            resultat["frais_identifies"] = float(total_frais)
    elif (entierement_livree and donnees.get("fifo_fiable", True) and not couvertures and frais_documentes
            and not frais_sur_bl and total_dettes == commercial + total_frais
            and inconnu + affecte_commande >= total_frais):
        resultat["frais_identifies"] = float(total_frais)
        resultat["frais_a_rapprocher"] = float(min(inconnu, total_frais))
        resultat["reste_a_expliquer"] = float(inconnu - min(inconnu, total_frais))
        libelles = list(dict.fromkeys(_nom(f.get("description")) or _nom(f.get("compte")) for f in frais))
        preuves.append({"description": f"{total_frais:.3f} DT de frais fixes ({', '.join(libelles)}) sont identifiés "
                        f"sur la commande {commande}, entièrement impayée. Ils sont déjà compris dans son solde de dette.",
                        "documents": _documents(donnees, ajouter_livraisons=True)})
    elif frais and total_couvertures is not None and total_couvertures > ZERO:
        motifs.append("Des règlements couvrent déjà une partie de la commande : la part des frais restant due n’est pas déterminable.")
    elif frais and not frais_documentes:
        motifs.append("Les frais fixes ne sont pas suffisamment documentés pour être confirmés dans le solde dû.")

    for affectation in ventilation.get("affectations_commandes") or []:
        preuves.append({"description": affectation["preuve"],
                        "documents": _documents(donnees, ajouter_livraisons=True)})

    if entierement_livree and resultat["reste_a_expliquer"] > 0:
        reste = _montant(resultat["reste_a_expliquer"])
        preuves.append({"description": f"Le solde de {reste:.3f} DT est rattaché à la commande {commande}, "
                        "entièrement livrée. Sa répartition entre les livraisons et les frais reste à vérifier.",
                        "documents": _documents(donnees, ajouter_livraisons=True)})

    libelles_champs = {"sales_order": "commande", "so_detail": "ligne de commande",
                       "delivery_note": "livraison", "dn_detail": "ligne de livraison"}
    for preuve in donnees.get("preuves_rapprochement") or []:
        facture = _nom(preuve.get("facture"))
        champ = preuve.get("champ")
        if (preuve.get("regle") == "montant_explicite_reglement" and preuve.get("commande") == commande
                and facture in (donnees.get("factures") or [])
                and any(c.get("piece") == preuve["piece"] for c in couvertures)):
            piece = preuve["piece"]
            montant = _montant(preuve["montant"])
            preuves.append({"description": f"Le règlement {piece} attribue {montant:.3f} {preuve['devise']} "
                            f"à la commande {commande} sur la facture {facture}.",
                            "documents": [{"doctype": "Payment Entry", "name": piece},
                                          {"doctype": "Sales Invoice", "name": facture},
                                          {"doctype": "Sales Order", "name": commande}]})
        if facture and champ in libelles_champs and preuve.get("apres") and preuve.get("chemin"):
            preuves.append({"description": f"Le lien de {libelles_champs[champ]} de la facture {facture} "
                            "est retrouvé par ses références natives.",
                            "documents": _documents(donnees, facture=facture)})
    resultat["motifs"] = list(dict.fromkeys(motifs))
    assert _montant(resultat["frais_a_rapprocher"]) + _montant(resultat["reste_a_expliquer"]) == inconnu
    return resultat
