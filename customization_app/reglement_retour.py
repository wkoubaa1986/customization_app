"""Règlement d’un retour, ou geste commercial sans mouvement de stock.

L’aperçu et le POST refont la même lecture. Les lignes viennent du magasin, les prix
de la commande et les affectations des pièces validées. Toute exception remonte à
Frappe pour annuler ensemble les BL, les avoirs et les remplacements de dettes.
"""
import hashlib
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation

import frappe
from frappe.utils import nowdate

from customization_app import avoir_client as AC, avoir_retour as A, dette_reglement_retour as D
from customization_app import retours_magasin as M, stock_entrepots as S

CHANGE = "Le montant a changé depuis votre lecture. Actualisez le retour avant de continuer."
dt = A._millimes


def _commande(nom, *, verrou=False):
    if not isinstance(nom, str) or not nom:
        frappe.throw("Commande manquante.")
    so = frappe.get_doc("Sales Order", nom, for_update=verrou)
    so.check_permission("read")
    if so.docstatus != 1 or so.company != S._societe() or so.currency != "TND":
        frappe.throw("Choisissez une commande validée de la société, en dinars.")
    if verrou:
        D.verrou_client(so.customer)
    if not A.champ_pose():
        frappe.throw("Le lien entre l’avoir et le BL de retour n’est pas encore installé.")
    return so


def _livraisons(so, verrou=False):
    articles = {l.name: l for l in so.items}
    for b in M._livraisons(commande=so, verrou=verrou):
        lignes = []
        for l in b["lignes"]:
            if l.against_sales_order != so.name:
                continue
            vente = articles.get(l.so_detail)
            if vente and vente.item_code == l.item_code:
                l.prix = A.prix_vente(vente.rate, l.conversion_factor, vente.conversion_factor)
            else:
                # Anciens BL sans détail de commande. Ne pas deviner entre deux tarifs différents.
                tarifs = {A.prix_vente(a.rate, l.conversion_factor, a.conversion_factor)
                          for a in so.items if a.item_code == l.item_code}
                if len(tarifs) != 1:
                    b["motif_refus"] = "La ligne de commande et son tarif sont à vérifier sur le BL."
                l.prix = next(iter(tarifs), 0)
            lignes.append(l)
        if not lignes:
            continue
        if b["brouillon"]:
            b["motif_refus"] = "Retour déjà en brouillon sur ce BL."
        elif b["echange"]:
            b["motif_refus"] = "Pour un échange, utilisez la fiche du BL."
        elif b["colis"]:
            b["motif_refus"] = "Utilisez « Retour reçu » dans Livraisons Aramex, avec la photo du colis."
        b["lignes"] = lignes
        yield b


@frappe.whitelist()
def preparer(sales_order):
    recevoir, regler = M.acces_retours(), AC.peut_creer_avoir()
    if not (recevoir or regler):
        frappe.throw("Vous ne pouvez ni recevoir ni régler un retour.", frappe.PermissionError)
    so = _commande(sales_order)
    commandes = A._commandes({so.name})
    vente = commandes[so.name]
    retours, _ = A.lire_retours(so.company, so, commandes=commandes)
    livraisons = []
    if recevoir:
        for b in _livraisons(so):
            lignes = [dict(dn_detail=l.name, item_code=l.item_code, item_name=l.item_name, image=l.image,
                           uom=l.uom, maximum=l.maximum, prix=l.prix, ensemble=l.ensemble, impose=l.impose)
                      for l in b["lignes"]]
            livraisons.append(dict(name=b["name"], date=b["date"], version=b["version"],
                                    motif_refus=b.get("motif_refus"), lignes=lignes))
    return dict(client=so.customer_name or so.customer, commande=so.name, recevoir=recevoir, regler=regler,
                recu=vente.recu, en_main=vente.get("en_main") or 0, dette_client=dt(sum(d["avant"] for d in vente.dettes)),
                magasin=S.magasin() if recevoir else None, factures=vente.factures,
                entrepots=[dict(name=w["name"], libelle=w["libelle"]) for w in S.entrepots()] if recevoir else [],
                livraisons=livraisons, retours=retours)


def _choisir(so, lignes, verrou):
    """Regrouper par BL sans faire confiance à un numéro de BL fourni par l’écran."""
    if isinstance(lignes, str):
        lignes = frappe.parse_json(lignes)
    if not isinstance(lignes, list) or not lignes:
        frappe.throw("Cochez les articles à rendre.")
    livraisons = list(_livraisons(so, verrou))
    par_ligne = {l.name: b for b in livraisons for l in b["lignes"]}
    demandes = defaultdict(list)
    for ligne in lignes:
        cle = ligne.get("dn_detail") if isinstance(ligne, dict) else None
        if not isinstance(cle, str) or cle not in par_ligne:
            frappe.throw(CHANGE if verrou else "Ligne inconnue ou déjà rendue sur cette commande.")
        b = par_ligne[cle]
        if b.get("motif_refus"):
            frappe.throw(b["motif_refus"])
        demandes[b["name"]].append(ligne)
    groupes = []
    for b in livraisons:
        if b["name"] not in demandes:
            continue
        choix = M._selection(b, demandes[b["name"]])
        lignes_bl = [dict(dn_detail=n, qty=c["qty"], prix=c["ligne"].prix) for n, c in sorted(choix.items())]
        valeur = dt(sum(dt(l["prix"] * l["qty"]) for l in lignes_bl))
        plafond = dt(sum(dt(c["ligne"].rate * c["qty"]) for c in choix.values()))
        valeur = max(0, min(valeur, plafond))
        groupes.append(dict(bl=b["name"], version=b["version"], lignes=lignes_bl, valeur=valeur))
    return groupes


def _montant(montant):
    try:
        valeur = Decimal(str(montant).replace(",", "."))
    except InvalidOperation:
        valeur = Decimal(0)
    if not valeur.is_finite() or not 0 < valeur < 10**15 or valeur != round(valeur, 3):
        frappe.throw("Indiquez un montant positif au millime près.")
    return float(valeur)


def _repartir(vente, valeur):
    """Une part de dette par pièce et destination : la dette née de cette commande, puis celles de la même
    facture, puis les autres dettes du client ; à chaque rang, la plus ancienne d’abord."""
    documents = {vente.name, *(f["name"] for f in vente.factures)}
    reste, dettes = valeur, []
    def rang(d):
        return 0 if vente.name in (d["document"], d["origine"]) else 1 if d["document"] in documents else 2

    for d in sorted(vente.dettes, key=lambda d: (rang(d), d["date"], d["piece"], d["document"])):
        if not reste:
            break
        diminution = min(reste, d["avant"])
        dettes.append(dict(piece=d["piece"], document=d["document"], commande=d["origine"], date=d["date"],
                           avant=d["avant"], diminution=diminution, apres=dt(d["avant"] - diminution),
                           cette_vente=d["document"] in documents))
        reste = dt(reste - diminution)
    diminuee = dt(valeur - reste)
    avoir = dt(A.reglable(vente, valeur) - diminuee)
    if avoir and vente.get("non_affectee"):
        frappe.throw("Une dette de ce client n’est affectée à aucune vente. Vérifiez-la avant de créer l’avoir.")
    if avoir > vente.recu:
        frappe.throw("Le solde de l’avoir dépasse le montant reçu sur cette vente.")
    # Payé par un chèque pas encore encaissé : ce reste n’est pas écrit, le suivi du retour le garde.
    return dict(dettes=dettes, dette_diminuee=diminuee, avoir=avoir, attend=dt(reste - avoir))


def _calcul(sales_order, lignes, bl_retour, montant, *, verrou=False):
    if not AC.peut_creer_avoir():
        frappe.throw("Vous ne pouvez pas régler un retour.", frappe.PermissionError)
    if lignes is not None:
        M._responsable()
        if bl_retour:
            frappe.throw("Choisissez un retour existant ou les articles à recevoir.")
    so = _commande(sales_order, verrou=verrou)
    commandes = A._commandes({so.name}, verrou)
    vente = commandes[so.name]
    groupes, retour, proposition = [], None, 0
    maximum = total = A.disponible(vente, encaisse=False)
    if not bl_retour and lignes is None:
        # Sans BL, aucun suivi ne garderait la part qui attend le chèque : seulement ce qui se règle maintenant.
        maximum = A.reglable(vente, total)
    raison = A.raison_sans_valeur(vente) if not maximum else ""
    if bl_retour or lignes is not None:
        retours, _ = A.lire_retours(so.company, so, verrou, commandes)
        if bl_retour:
            retour = next((r for r in retours if r["name"] == bl_retour), None)
            if not retour or retour["etat"] in ("Réglé", "Avant le suivi"):
                frappe.throw(CHANGE if verrou else "Retour inconnu, antérieur au suivi ou déjà réglé.")
            maximum, proposition = retour["reste"], dt(retour["a_regler"] + retour["attend"])
            raison = retour["raison"] or raison
        else:
            groupes = _choisir(so, lignes, verrou)
            libre = dt(maximum - sum(r["a_regler"] + r["attend"] for r in retours))
            maximum = proposition = min(max(libre, 0), dt(sum(g["valeur"] for g in groupes)))
            if not maximum and not raison:
                raison = "Articles sans valeur ou montant déjà réservé à un autre retour."
    elif montant is None:
        frappe.throw("Indiquez le montant de l’avoir sans retour.")
    valeur = _montant(montant) if montant is not None else proposition
    if valeur > maximum:
        frappe.throw(CHANGE if verrou else "La valeur dépasse le plafond de %s.%s" % (
            AC.montant_lisible(maximum), " Le reste attend l’encaissement du chèque ou de la traite."
            if maximum < total and not bl_retour and lignes is None else ""))
    plan = dict(valeur=valeur, maximum=maximum, raison=raison, factures=vente.factures,
                deja=retour["deja"] if retour else 0, **_repartir(vente, valeur))
    # Les émissions sans BL changent aussi le jeton, même si le plafond de la prochaine
    # demande reste le même. Les quantités, versions et prix lient l’aperçu au choix exact.
    contexte = [so.name, so.customer, plan, groupes, bl_retour, vente.emis, vente.recu, vente.dettes]
    plan["empreinte"] = hashlib.sha256(json.dumps(contexte, sort_keys=True, default=str).encode()).hexdigest()
    return so, plan, groupes


@frappe.whitelist()
def apercu(sales_order, lignes=None, bl_retour=None, montant=None):
    return _calcul(sales_order, lignes, bl_retour, montant)[1]


def _parts(groupes, valeur):
    """Ventiler la baisse au prorata des BL, au millime, sans perdre l’arrondi."""
    total = sum(round(g["valeur"] * 1000) for g in groupes)
    cumul = attribue = 0
    for g in groupes:
        cumul += round(g["valeur"] * 1000)
        cible = round(round(valeur * 1000) * cumul / total) if total else 0
        if g["valeur"] and valeur and cible == attribue:
            frappe.throw("Le montant ne permet pas de régler chaque BL. Traitez les BL séparément.")
        yield (cible - attribue) / 1000
        attribue = cible


def _regler_maintenant(parts, fait, baisse):
    """-> {bl: part réglée}, dans l’ordre des BL. Le reste de chaque part attend le chèque."""
    faits = {}
    for bl, part in parts.items():
        faits[bl] = min(part, fait)
        fait = dt(fait - faits[bl])
        if baisse and part and not faits[bl]:
            # Sans écriture, rien ne garderait la valeur baissée de ce BL.
            frappe.throw("Le montant ne permet pas de régler chaque BL. Traitez les BL séparément.")
    return faits


def _recevoir(groupes, valeur, versions, entrepot, note):
    if isinstance(versions, str):
        versions = frappe.parse_json(versions)
    if not isinstance(versions, dict) or any(versions.get(g["bl"]) != g["version"] for g in groupes):
        frappe.throw(CHANGE)
    parts = {}
    for g, montant in zip(groupes, _parts(groupes, valeur)):
        retour = M.valider(g["bl"], g["version"], g["lignes"], entrepot, note)
        parts[retour["name"]] = montant
    return parts


def _commenter(factures, commande, journal, annulation=False):
    for f in factures:
        texte = ("Annulation du règlement du retour" if annulation else "Retour à signaler au comptable")
        frappe.get_doc(dict(doctype="Comment", comment_type="Info", reference_doctype="Sales Invoice",
                            reference_name=f["name"], content="%s · commande %s · %s" % (
                                texte, frappe.utils.escape_html(commande), frappe.utils.get_link_to_form(
                                    "Journal Entry", journal)))).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def regler(sales_order, empreinte, lignes=None, bl_retour=None, montant=None, entrepot=None, note=None, motif=None,
           versions=None):
    so, plan, groupes = _calcul(sales_order, lignes, bl_retour, montant, verrou=True)
    if not empreinte or empreinte != plan["empreinte"]:
        frappe.throw(CHANGE)
    if not groupes and not bl_retour and not (isinstance(motif, str) and motif.strip()):
        frappe.throw("Indiquez le motif de cet avoir.")
    parts = (_recevoir(groupes, plan["valeur"], versions, entrepot, note)
             if groupes else {bl_retour: plan["valeur"]})
    plan.update(bl_retours=[bl for bl in parts if bl], journal_entry=None, journal_entries=[])
    fait = dt(plan["dette_diminuee"] + plan["avoir"])
    if not fait:
        return plan  # Stock seul, par exemple un colis refusé, ou un chèque pas encore encaissé.
    faits = _regler_maintenant(parts, fait, plan["valeur"] < dt(sum(g["valeur"] for g in groupes)))
    if groupes:
        retours = {r["name"]: r for r in A.retours(so, verrou=True)}
        for bl, part in parts.items():
            # Pour un groupe baissé au prorata, la réservation du premier BL au
            # tarif entier ne doit pas amputer la part du suivant.
            if part and (bl not in retours or part > retours[bl]["plafond"] or retours[bl].get("deja")):
                frappe.throw(CHANGE)
    avoirs = []
    cibles = {}
    for bl, montant_bl in faits.items():
        if not montant_bl:
            continue
        remarque = "Retour %s · commande %s" % (bl, so.name) if bl else motif.strip()
        je = AC._brouillon(so, montant_bl, {"name": bl} if bl else None, remarque, nowdate(),
                           "Avoir " + so.customer, marquer_commande=True)
        avoirs.append(je)
        if bl:
            cibles[je.name] = dt(plan["deja"] + parts[bl])
    plan["journal_entries"] = [j.name for j in avoirs]
    plan["journal_entry"] = avoirs[0].name
    ventilation = D.enregistrer(so, plan, avoirs, cibles)
    for je in avoirs:
        bl = je.get(A.CHAMP)
        A.tracer(je.name, je.total_credit, so, {"name": bl} if bl else None, je.user_remark,
                 dette_diminuee=ventilation[je.name]["dette"], attend=dt(parts[bl] - faits[bl]) if bl else 0)
    _commenter(plan["factures"], so.name, avoirs[0].name)
    return plan


@frappe.whitelist(methods=["POST"])
def defaire(journal_entry):
    if AC.ROLE_DIRECTION not in frappe.get_roles():
        frappe.throw("Seule la direction peut défaire un règlement.", frappe.PermissionError)
    if not isinstance(journal_entry, str) or not journal_entry:
        frappe.throw("Indiquez l’écriture du règlement.")
    trace = D.trace_du_reglement(journal_entry)
    so = _commande(trace["commande"], verrou=True)
    D.defaire(so, trace)
    _commenter(trace["factures"], so.name, journal_entry, annulation=True)
    return dict(commande=so.name, bl_retours=[p["bl"] for p in trace["parts"].values() if p["bl"]])
