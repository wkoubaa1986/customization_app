"""Retrouver les liens facture/BL/commande par leurs identifiants natifs.

Aucune écriture, aucun rapprochement par montant, article ou date. Une référence
existante contradictoire n'est jamais remplacée. Une facture n'est utilisable
pour affecter un règlement que si toutes ses lignes ont été résolues.
"""
from __future__ import annotations

from collections import defaultdict


CHAMPS_LIENS = ("sales_order", "so_detail", "delivery_note", "dn_detail")


def _valeur(row, champ):
    return str((row or {}).get(champ) or "").strip()


def resoudre_liens_factures(factures, lignes_facture, commandes, lignes_commande,
                            livraisons, lignes_livraison):
    """PURE. Les six arguments sont des dictionnaires indexés par ``name``.

    ``commandes`` et ``livraisons`` de sortie ne contiennent que les factures
    entièrement fiables. ``lignes`` conserve les preuves locales, y compris si
    une autre ligne de la même facture manque. Les entrées ne sont pas modifiées.
    """
    resultat = {"commandes": {}, "livraisons": {}, "lignes": {},
                "factures_fiables": {}, "preuves": [], "anomalies": {}}
    par_facture, par_bl = defaultdict(list), defaultdict(list)
    for nom, ligne in lignes_facture.items():
        par_facture[_valeur(ligne, "parent")].append((nom, ligne))
    for nom, ligne in lignes_livraison.items():
        par_bl[_valeur(ligne, "parent")].append((nom, ligne))

    def document(nom, documents, type_doc, facture, problemes):
        doc = documents.get(nom)
        if not doc:
            problemes.append(f"{type_doc} {nom or 'non renseigné'} introuvable.")
            return None
        if doc.get("docstatus") != 1:
            problemes.append(f"{type_doc} {nom} non validé ou annulé.")
        for champ, libelle in (("customer", "client"), ("company", "société"), ("currency", "devise")):
            if not _valeur(doc, champ) or _valeur(doc, champ) != _valeur(facture, champ):
                problemes.append(f"{type_doc} {nom} : {libelle} différent ou manquant.")
        return doc

    def ligne_bl(nom, facture):
        problemes, chemins = [], []
        ligne = lignes_livraison.get(nom)
        if not ligne:
            return "", "", [], [f"Ligne de livraison {nom} introuvable."]
        bl = _valeur(ligne, "parent")
        document(bl, livraisons, "Livraison", facture, problemes)
        explicite, detail = _valeur(ligne, "against_sales_order"), _valeur(ligne, "so_detail")
        candidats = set()
        if explicite:
            document(explicite, commandes, "Commande", facture, problemes)
            candidats.add(explicite)
            chemins.append([f"Delivery Note Item:{nom}.against_sales_order", f"Sales Order:{explicite}"])
        if detail:
            source = lignes_commande.get(detail)
            if not source:
                problemes.append(f"Ligne de commande {detail} introuvable.")
            else:
                commande = _valeur(source, "parent")
                document(commande, commandes, "Commande", facture, problemes)
                candidats.add(commande)
                chemins.append([f"Delivery Note Item:{nom}.so_detail", f"Sales Order Item:{detail}.parent",
                                f"Sales Order:{commande}"])
        if len(candidats) > 1:
            problemes.append(f"Ligne de livraison {nom} : commandes contradictoires.")
        if not candidats:
            problemes.append(f"Ligne de livraison {nom} : commande non identifiable.")
        commande = next(iter(candidats)) if len(candidats) == 1 else ""
        return commande, detail, chemins, problemes

    for nom_facture, facture in sorted(factures.items()):
        anomalies = []
        document(nom_facture, factures, "Facture", facture, anomalies)
        rows = sorted(par_facture.get(nom_facture, []))
        if not rows:
            anomalies.append(f"Facture {nom_facture} sans ligne identifiable.")
        problemes_entete = list(anomalies)
        commandes_resolues, bls_resolus = set(), defaultdict(set)
        for nom_ligne, ligne in rows:
            problemes = list(problemes_entete)
            valeurs = {champ: _valeur(ligne, champ) for champ in CHAMPS_LIENS}
            candidats, chemins = set(), []
            propositions = {}
            so, detail, bl, dn_detail = (valeurs[k] for k in CHAMPS_LIENS)
            if so:
                document(so, commandes, "Commande", facture, problemes)
                candidats.add(so)
                chemins.append([f"Sales Invoice Item:{nom_ligne}.sales_order", f"Sales Order:{so}"])
            if detail:
                source = lignes_commande.get(detail)
                if not source:
                    problemes.append(f"Ligne de commande {detail} introuvable.")
                else:
                    commande = _valeur(source, "parent")
                    document(commande, commandes, "Commande", facture, problemes)
                    candidats.add(commande)
                    chemins.append([f"Sales Invoice Item:{nom_ligne}.so_detail",
                                    f"Sales Order Item:{detail}.parent", f"Sales Order:{commande}"])
            if bl:
                document(bl, livraisons, "Livraison", facture, problemes)
            if dn_detail:
                source = lignes_livraison.get(dn_detail)
                if source:
                    bl_source = _valeur(source, "parent")
                    if bl and bl != bl_source:
                        problemes.append(f"Ligne de facture {nom_ligne} : livraison différente de sa ligne liée.")
                    elif not bl:
                        bl = bl_source
                        propositions["delivery_note"] = (bl, [f"Sales Invoice Item:{nom_ligne}.dn_detail",
                                                              f"Delivery Note Item:{dn_detail}.parent",
                                                              f"Delivery Note:{bl}"])
                commande, detail_bl, liens, erreurs = ligne_bl(dn_detail, facture)
                problemes.extend(erreurs)
                if commande:
                    candidats.add(commande)
                    chemins.extend([[f"Sales Invoice Item:{nom_ligne}.dn_detail", *chemin] for chemin in liens])
                if detail and detail_bl and detail != detail_bl:
                    problemes.append(f"Ligne de facture {nom_ligne} : ligne de commande différente de celle du BL.")
                elif not detail and detail_bl:
                    propositions["so_detail"] = (detail_bl, [f"Sales Invoice Item:{nom_ligne}.dn_detail",
                                                            f"Delivery Note Item:{dn_detail}.so_detail",
                                                            f"Sales Order Item:{detail_bl}"])
            elif bl:
                # Sans identité de ligne, seul un BL dont TOUTES les lignes
                # désignent une même commande permet d'en retrouver la commande.
                ordres_bl, liens_bl = set(), []
                rows_bl = sorted(par_bl.get(bl, []))
                if not rows_bl:
                    problemes.append(f"Livraison {bl} sans ligne identifiable.")
                for nom_bl_ligne, _ in rows_bl:
                    commande, _, liens, erreurs = ligne_bl(nom_bl_ligne, facture)
                    problemes.extend(erreurs)
                    if commande:
                        ordres_bl.add(commande)
                        liens_bl.extend(liens)
                if len(ordres_bl) == 1:
                    candidats.update(ordres_bl)
                    chemins.append([f"Sales Invoice Item:{nom_ligne}.delivery_note", f"Delivery Note:{bl}",
                                    *[etape for lien in liens_bl for etape in lien]])
                elif candidats and candidats <= ordres_bl:
                    # La facture identifie déjà sa commande dans ce BL partagé.
                    pass
                elif len(ordres_bl) > 1:
                    problemes.append(f"Livraison {bl} liée à plusieurs commandes : ligne de facture non attribuable.")
            if len(candidats) > 1:
                problemes.append(f"Ligne de facture {nom_ligne} : commandes contradictoires.")
            if not candidats:
                problemes.append(f"Ligne de facture {nom_ligne} : commande non identifiable.")
            commande = next(iter(candidats)) if len(candidats) == 1 else ""
            preuves = []
            if not problemes:
                if not so:
                    propositions["sales_order"] = (commande, min(chemins, key=lambda x: (len(x), x)))
                for champ, (apres, chemin) in sorted(propositions.items()):
                    valeurs[champ] = apres
                    preuves.append({"facture": nom_facture, "ligne": nom_ligne, "champ": champ,
                                    "avant": "", "apres": apres, "chemin": chemin,
                                    "regle": "reference_native_transitive"})
                commandes_resolues.add(commande)
                if bl:
                    bls_resolus[commande].add(bl)
            ligne_sortie = dict(valeurs, facture=nom_facture, fiable=not problemes,
                                preuves=preuves, problemes=sorted(set(problemes)))
            resultat["lignes"][nom_ligne] = ligne_sortie
            resultat["preuves"].extend(preuves)
            anomalies.extend(problemes)
        fiable = not anomalies
        resultat["factures_fiables"][nom_facture] = fiable
        resultat["commandes"][nom_facture] = sorted(commandes_resolues) if fiable else []
        resultat["livraisons"][nom_facture] = {c: sorted(bls) for c, bls in sorted(bls_resolus.items())} if fiable else {}
        resultat["anomalies"][nom_facture] = sorted(set(anomalies))
    return resultat


def charger_liens_factures(noms):
    """Lire les identifiants nécessaires en lots, sans modifier les documents."""
    import frappe

    if isinstance(noms, str):
        noms = [noms]
    noms = tuple(sorted(set(n for n in noms or [] if n)))

    def lire(doctype, champs, noms=None, parents=None):
        if not noms and not parents:
            return {}
        clauses, params = [], []
        if noms:
            clauses.append("name IN %s")
            params.append(tuple(sorted(set(noms))))
        if parents:
            clauses.append("parent IN %s")
            params.append(tuple(sorted(set(parents))))
        # doctype et champs sont des constantes internes, jamais des arguments d'API.
        rows = frappe.db.sql(f"SELECT {champs} FROM `tab{doctype}` WHERE " + " OR ".join(clauses),
                             tuple(params), as_dict=True)
        return {r.name: dict(r) for r in rows}

    entete = "name, customer, company, currency, docstatus"
    factures = lire("Sales Invoice", entete, noms=noms)
    # Une facture demandée absente reste explicitement non fiable dans la sortie.
    for nom in noms:
        factures.setdefault(nom, {})
    lignes_facture = lire("Sales Invoice Item", "name, parent, sales_order, so_detail, delivery_note, dn_detail", parents=noms)
    dn_details = {_valeur(r, "dn_detail") for r in lignes_facture.values()} - {""}
    bls = {_valeur(r, "delivery_note") for r in lignes_facture.values()} - {""}
    lignes_bl = lire("Delivery Note Item", "name, parent, against_sales_order, so_detail", noms=dn_details, parents=bls)
    bls.update(_valeur(r, "parent") for r in lignes_bl.values())
    livraisons = lire("Delivery Note", entete, noms=bls)
    details = ({_valeur(r, "so_detail") for r in lignes_facture.values()}
               | {_valeur(r, "so_detail") for r in lignes_bl.values()}) - {""}
    lignes_commande = lire("Sales Order Item", "name, parent", noms=details)
    ordres = ({_valeur(r, "sales_order") for r in lignes_facture.values()}
              | {_valeur(r, "against_sales_order") for r in lignes_bl.values()}
              | {_valeur(r, "parent") for r in lignes_commande.values()}) - {""}
    commandes = lire("Sales Order", entete, noms=ordres)
    return resoudre_liens_factures(factures, lignes_facture, commandes, lignes_commande, livraisons, lignes_bl)
