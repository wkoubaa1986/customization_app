"""Stock par entrepôt · le responsable reçoit la marchandise. L'avoir est un autre geste, avec un autre
droit (`avoir_client.peut_creer_avoir`) : le magasinier ne le fait pas, un employé sans le stock le peut.

La recherche et la validation relisent les mêmes BL. La seconde lecture, sous verrou, refait
le calcul des quantités et des destinations et vérifie que le récapitulatif est encore valable.
"""
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, nowdate, nowtime

from customization_app import aramex_stock, avoir_client, avoir_retour, stock_entrepots as S
from customization_app.sous_traitant import sous_traitant_courant


def acces_retours():
    return S.est_responsable() and not sous_traitant_courant()


def _responsable():
    if not acces_retours():
        frappe.throw(_("Retours réservés au responsable magasin."), frappe.PermissionError)


@frappe.whitelist()
def suivi(historique=0, compteur=0):
    """Le badge couvre tous les retours à régler. Ce qui reste dû au client s’affiche quelle que soit la période."""
    bureau = avoir_client.peut_creer_avoir()
    if not bureau:
        _responsable()
    if cint(compteur) and not bureau:
        return {}
    liste, _paye = avoir_retour.lire_retours(S._societe())
    resultat = {}
    if bureau:
        resultat["a_faire"] = sum(r["etat"] == "À régler" for r in liste)
    if not cint(compteur):
        depuis = "" if cint(historique) else str(add_days(nowdate(), -89))
        resultat["retours"] = [r for r in reversed(liste)
                               if r["date"] >= depuis or r["etat"] in ("À régler", avoir_retour.ATTEND)]
        _verifications(resultat["retours"])
    return resultat


def _verifications(retours):
    """Le magasinier a-t-il compté les articles ? (sorties_magasin, posé à la validation du retour)"""
    from customization_app import sorties_magasin as V
    if not retours or not V._champs():
        return
    faits = {b.name: b for b in frappe.get_all("Delivery Note", filters={
        "name": ["in", list({r["name"] for r in retours})], V.CHAMP_VERIF: ["in", [V.A_VERIFIER, V.CONFORME, V.ECART]]},
        fields=["name", V.CHAMP_VERIF, V.CHAMP_VERIFIE_PAR, V.CHAMP_NOTE])}
    for r in retours:
        if b := faits.get(r["name"]):
            par = b.get(V.CHAMP_VERIFIE_PAR)
            r["verification"] = dict(etat=b.get(V.CHAMP_VERIF), par=frappe.utils.get_fullname(par) if par else None,
                                     note=b.get(V.CHAMP_NOTE))


def _aramex(commandes):
    """Comme « Retour reçu », par paiement sur commande OU facture. Aucun appel au transporteur."""
    from customization_app.livraison_aramex import COMPTE_ARAMEX, _sans_accent, reference_aramex
    from customization_app.retour_aramex import _MOTS_RETOUR

    if not commandes:
        return set(), set()
    par_bordereau = defaultdict(set)
    # Plusieurs colis peuvent appartenir à la même commande. Un retour sur le premier
    # ne doit pas être caché par la livraison du dernier.
    for p in frappe.db.sql("""
            SELECT DISTINCT COALESCE(i.sales_order, r.reference_name) AS commande, pe.reference_no
            FROM `tabPayment Entry` pe JOIN `tabPayment Entry Reference` r ON r.parent=pe.name
            LEFT JOIN `tabSales Invoice Item` i ON r.reference_doctype='Sales Invoice' AND i.parent=r.reference_name
            WHERE pe.docstatus=1 AND pe.paid_to=%(compte)s
              AND ((r.reference_doctype='Sales Order' AND r.reference_name IN %(noms)s)
                   OR i.sales_order IN %(noms)s)
        """, {"compte": COMPTE_ARAMEX, "noms": tuple(commandes)}, as_dict=True):
        ref = reference_aramex(p.reference_no)
        if ref:
            par_bordereau[ref].add(p.commande)
    bloques = set()
    if par_bordereau:
        for s in frappe.get_all("Suivi Aramex", filters={"name": ["in", list(par_bordereau)]},
                                fields=["name", "statut", "derniere_description", "retour_recu_le"]):
            texte = _sans_accent(f"{s.statut or ''} {s.derniere_description or ''}")
            if not s.retour_recu_le and any(m in texte for m in _MOTS_RETOUR):
                bloques.update(par_bordereau[s.name])
    return aramex_stock.commandes_aramex(commandes), bloques


def _entetes(texte, bl, commande=None, verrou=False):
    params = {"societe": S._societe(), "bl": bl}
    if commande:
        params.update(commande=commande.name, client=commande.customer)
        condition = """AND d.customer=%(client)s AND EXISTS (
            SELECT 1 FROM `tabDelivery Note Item` i WHERE i.parent=d.name AND i.against_sales_order=%(commande)s)
            ORDER BY d.name""" + (" FOR UPDATE" if verrou else "")
    elif bl:
        condition = "AND d.name=%(bl)s FOR UPDATE"
    else:
        params["motif"] = f"%{texte}%"
        telephone = re.sub(r"\D", "", texte)
        tel = ""
        if telephone and re.fullmatch(r"[+0-9\s.()/-]+", texte):
            if len(telephone) == 11:
                telephone = telephone.removeprefix("216")
            params["tel"] = f"%{telephone}%"
            tel = """OR REGEXP_REPLACE(d.contact_mobile, '[^0-9]', '') LIKE %(tel)s
                     OR REGEXP_REPLACE(c.mobile_no, '[^0-9]', '') LIKE %(tel)s
                     OR REGEXP_REPLACE(c.custom_liste_telephone, '[^0-9]', '') LIKE %(tel)s
                     OR EXISTS (SELECT 1 FROM `tabDelivery Note Item` di
                                JOIN `tabSales Order` so ON so.name=di.against_sales_order
                                WHERE di.parent=d.name AND (REGEXP_REPLACE(so.contact_mobile, '[^0-9]', '') LIKE %(tel)s
                                    OR REGEXP_REPLACE(so.contact_phone, '[^0-9]', '') LIKE %(tel)s))"""
        condition = f"""
            AND (d.name LIKE %(motif)s OR d.customer LIKE %(motif)s OR d.customer_name LIKE %(motif)s
                 OR c.customer_name LIKE %(motif)s {tel}
                 OR EXISTS (SELECT 1 FROM `tabDelivery Note Item` i WHERE i.parent=d.name
                            AND i.against_sales_order LIKE %(motif)s))
            AND EXISTS (SELECT 1 FROM `tabDelivery Note Item` i WHERE i.parent=d.name
                        AND i.stock_qty > COALESCE(i.returned_qty, 0))
            ORDER BY d.posting_date DESC, d.creation DESC LIMIT {S.LIMITE_RECHERCHE}"""
    return frappe.db.sql(f"""
        SELECT d.name, d.customer_name, d.posting_date, d.custom_echange_de, d.custom_retour_echange
        FROM `tabDelivery Note` d {"" if bl or commande else "LEFT JOIN `tabCustomer` c ON c.name=d.customer"}
        WHERE d.company=%(societe)s AND d.docstatus=1 AND d.is_return=0 {condition}
    """, params, as_dict=True)


def _quantites(lignes, retours):
    """Par dn_detail, en unité de vente. Un ancien retour sans lien réduit aussi le total de l'article."""
    par_ligne, par_code = defaultdict(float), defaultdict(float)
    for l in lignes:
        par_code[l.item_code] += flt(l.stock_qty)
    for r in retours:
        if r.docstatus == 1 and r.item_code:
            qte = abs(flt(r.stock_qty))
            par_ligne[r.dn_detail] += qte
            par_code[r.item_code] -= qte
    for l in lignes:
        disponible = min(flt(l.stock_qty) - par_ligne[l.name], par_code[l.item_code])
        facteur = flt(l.conversion_factor) or 1
        l.maximum = max(0, round(disponible / facteur, 6))
        l.stock_disponible = round(par_code[l.item_code], 6)


def _livraisons(texte="", bl=None, commande=None, verrou=False):
    """Lectures groupées. En écriture, lire l'état courant après le verrou du BL d'origine."""
    from customization_app.retour_echange import _bundles, bundles_echange

    entetes = _entetes(texte, bl, commande, verrou)
    if not entetes:
        return []
    noms = (tuple(d.name for d in entetes),)
    verrou = " FOR UPDATE" if bl or verrou else ""
    retours, articles = defaultdict(list), defaultdict(list)
    for r in frappe.db.sql("""
            SELECT d.return_against, d.name, d.docstatus, i.dn_detail, i.item_code, i.stock_qty
            FROM `tabDelivery Note` d LEFT JOIN `tabDelivery Note Item` i ON i.parent=d.name
            WHERE d.return_against IN %s AND d.is_return=1 AND d.docstatus<2
            ORDER BY d.name
        """ + verrou, noms, as_dict=True):
        retours[r.return_against].append(r)
    lignes = frappe.db.sql("""
        SELECT l.parent, l.name, l.item_code, l.item_name, l.qty, l.stock_qty, l.conversion_factor, l.uom,
               l.against_sales_order, l.so_detail, l.rate, l.custom_echange_composant
        FROM `tabDelivery Note Item` l WHERE l.parent IN %s ORDER BY l.parent, l.idx
    """ + verrou, noms, as_dict=True)
    packs = defaultdict(list)
    for p in frappe.db.sql("""
            SELECT parent_detail_docname, item_code, qty FROM `tabPacked Item`
            WHERE parenttype='Delivery Note' AND parent IN %s
        """, noms, as_dict=True):
        packs[p.parent_detail_docname].append(p)
    bundles = _bundles({l.item_code for l in lignes})
    echanges = bundles_echange(bundles)
    aramex, bloques = _aramex({l.against_sales_order for l in lignes if l.against_sales_order})
    images = {} if bl or verrou else S._images(sorted({l.item_code for l in lignes}))   # pour l'écran, pas pour valider
    for l in lignes:
        l.image = images.get(l.item_code)
        l.ensemble = bool(packs[l.name] or l.item_code in bundles)
        l.impose = aramex_stock.ENTREPOT_ARAMEX if l.against_sales_order in aramex else None
        articles[l.parent].append(l)

    resultat = []
    for d in entetes:
        items = articles[d.name]
        rendus = retours[d.name]
        _quantites(items, rendus)
        restants = [l for l in items if l.maximum > 0]
        if not restants and not bl:
            continue
        brouillon = next((r.name for r in rendus if r.docstatus == 0), None)
        echange = bool(d.custom_echange_de or d.custom_retour_echange or any(
            l.custom_echange_composant or l.item_code in echanges
            or (l.ensemble and l.item_code.startswith("E-")) for l in items))
        colis = any(l.against_sales_order in bloques for l in items)
        version = "|".join(sorted({r.name for r in rendus})) or "-"
        imposes = sorted(l.name for l in restants if l.impose)
        if imposes:
            version += "|Aramex=" + ",".join(imposes)
        resultat.append(dict(
            name=d.name, date=str(d.posting_date), client=d.customer_name, brouillon=brouillon,
            echange=echange, colis=colis, commandes=sorted({l.against_sales_order for l in items if l.against_sales_order}),
            version=version, lignes=restants,
            **({"packs": packs} if bl else {})))
    return resultat


@frappe.whitelist()
def rechercher(texte):
    _responsable()
    texte = (texte or "").strip()
    return _livraisons(texte=texte) if texte else []


def _selection(livraison, lignes, entrepot=None, actifs=None):
    """Relire les seules clés et quantités demandées. Le navigateur ne fournit ni articles ni tarifs."""
    lignes = frappe.parse_json(lignes) if isinstance(lignes, str) else lignes
    if not isinstance(lignes, list) or not lignes:
        frappe.throw(_("Cochez les articles à rendre."))
    disponibles = {l.name: l for l in livraison["lignes"]}
    choix, cumul = {}, defaultdict(float)
    for demande in lignes:
        cle = demande.get("dn_detail") if isinstance(demande, dict) else None
        if not isinstance(cle, str) or cle not in disponibles or cle in choix:
            frappe.throw(_("Ligne inconnue, répétée ou déjà rendue. Recherchez le BL à nouveau."))
        l = disponibles[cle]
        try:
            qte = Decimal(str(demande.get("qty")).replace(",", "."))
        except InvalidOperation:
            qte = Decimal(0)
        if (not qte.is_finite() or qte <= 0 or qte > Decimal(str(l.maximum))
                or qte != round(qte, 6)):
            frappe.throw(_("Quantité invalide ou supérieure au reste à rendre."))
        if l.ensemble and qte != int(qte):
            frappe.throw(_("Un ensemble se rend entier, avec tous ses composants."))
        destination = l.impose or entrepot
        if actifs is not None and (not isinstance(destination, str) or destination not in actifs):
            frappe.throw(_("Choisissez un entrepôt d’arrivée actif."))
        stock = round(float(qte) * (flt(l.conversion_factor) or 1), 6)
        cumul[l.item_code] += stock
        if stock <= 0 or round(cumul[l.item_code], 6) > l.stock_disponible:
            frappe.throw(_("Le total de cet article dépasse ce qui reste à rendre."))
        choix[cle] = dict(qty=float(qte), stock=stock, entrepot=destination, ligne=l)
    return choix


def ristourne_rendue(doc, items):
    """ERPNext reprend la ristourne ENTIÈRE du BL, même pour un seul article rendu (et refuse alors le retour) :
    la ramener à la part des articles rendus."""
    total = flt(frappe.db.get_value("Delivery Note", doc.return_against, "total"))
    rendu = abs(sum(flt(l.qty) * flt(l.rate) for l in items))
    return round(doc.discount_amount * rendu / total, 3) if total else 0


def _preparer(doc, choix, note):
    items = []
    destinations = {c["entrepot"] for c in choix.values()}
    doc.set_warehouse = next(iter(destinations)) if len(destinations) == 1 else ""
    doc.issue_credit_note = 0
    doc.set_posting_time = 0
    doc.posting_date, doc.posting_time = nowdate(), nowtime()
    doc.instructions = (note or "").strip()
    for l in doc.items:
        c = choix.get(l.dn_detail)
        if c:
            l.qty, l.stock_qty = -c["qty"], -c["stock"]
            l.warehouse = c["entrepot"]
            l.idx = len(items) + 1
            items.append(l)
    if {l.dn_detail for l in items} != set(choix):
        frappe.throw(_("Le BL a changé. Recherchez-le à nouveau."))
    doc.set("items", items)
    if doc.get("discount_amount"):
        doc.discount_amount = ristourne_rendue(doc, items)
    # La validation native reconstitue la liste depuis les seuls ensembles retenus.
    doc.set("packed_items", [])


def _verifier_bl(doc, livraison, choix):
    """Refuser aussi un kit dont la composition a changé depuis la livraison."""
    attendus, reels = defaultdict(float), defaultdict(float)
    if (not doc.is_return or doc.return_against != livraison["name"] or doc.issue_credit_note
            or len(doc.items) != len(choix) or {l.dn_detail for l in doc.items} != set(choix)):
        frappe.throw(_("Le BL de retour ne correspond plus à la sélection."))
    for l in doc.items:
        c = choix[l.dn_detail]
        source = c["ligne"]
        if (l.warehouse != c["entrepot"] or l.item_code != source.item_code
                or (l.against_sales_order or "") != (source.against_sales_order or "")
                or round(-l.qty, 6) != c["qty"] or round(-l.stock_qty, 6) != c["stock"]):
            frappe.throw(_("L’article, la commande, la quantité ou l’entrepôt a changé. Vérifiez le BL."))
        for p in livraison["packs"].get(l.dn_detail, []):
            attendus[l.name, p.item_code, l.warehouse] += flt(p.qty) * c["qty"] / flt(source.qty)
    for p in doc.packed_items:
        reels[p.parent_detail_docname, p.item_code, p.warehouse] -= flt(p.qty)
    if attendus.keys() != reels.keys() or any(round(q - reels[k], 6) for k, q in attendus.items()):
        frappe.throw(_("Les composants ou leur destination diffèrent du BL livré. Vérifiez la fiche du BL."))


@frappe.whitelist(methods=["POST"])
def valider(bl, version, lignes, entrepot=None, note=None):
    """Un seul BL, soumis par le circuit habituel. Aucun paiement, échéancier de règlement ou avoir."""
    _responsable()
    if not isinstance(bl, str) or not bl:
        frappe.throw(_("Choisissez un BL validé."))
    livraisons = _livraisons(bl=bl)
    if not livraisons:
        frappe.throw(_("Ce BL ne peut plus être rendu."))
    livraison = livraisons[0]
    if livraison["brouillon"]:
        lien = frappe.utils.get_link_to_form("Delivery Note", livraison["brouillon"])
        frappe.throw(_("Il existe déjà un retour en brouillon. Ouvrez {0}.").format(lien))
    if livraison["echange"]:
        frappe.throw(_("Pour un échange, utilisez la fiche du BL."))
    if livraison["colis"]:
        frappe.throw(_("Utilisez « Retour reçu » dans Livraisons Aramex, avec la photo du colis."))
    if livraison["version"] != version:
        frappe.throw(_("Un retour ou son entrepôt a changé depuis votre recherche. Recherchez le BL à nouveau."))
    choix = _selection(livraison, lignes, entrepot, {w["name"] for w in S.entrepots()})

    from erpnext.controllers.sales_and_purchase_return import make_return_doc
    from customization_app.retour_aramex import _valider_bl_retour

    # L'autorisation spécifique de l'onglet s'applique à cette seule création. Le mapper
    # continue à vérifier le droit de lecture sur le BL d'origine.
    cible = frappe.new_doc("Delivery Note")
    cible.flags.ignore_permissions = True
    doc = make_return_doc("Delivery Note", livraison["name"], target_doc=cible)
    # ERPNext décide à la CRÉATION de l'objet de compter les quantités rendues sur la commande. Celui-ci est né BL
    # ordinaire : le refaire en retour, sinon la commande retombe « livrée en partie » (31/12/2026).
    doc = frappe.get_doc(doc.as_dict())
    _preparer(doc, choix, note)
    doc.insert(ignore_permissions=True)
    _verifier_bl(doc, livraison, choix)
    _valider_bl_retour(doc)
    _verifier_bl(doc, livraison, choix)
    return {"name": doc.name}
