"""Avoir lié à un BL de retour (demande de Wassim, 29/12/2026).

POURQUOI
--------
Un client rend un article : le BL de retour fait rentrer le stock, puis « Avoir > Créer un avoir »
sur la commande d'origine crédite le client. Jusqu'ici les deux gestes s'ignoraient : le montant
de l'avoir se tapait à la main, rien ne disait quel retour il soldait, et rien n'empêchait d'en
créer deux pour le même retour (28 BL de retour validés en 2026, aucun avoir rattaché).

CE QUE CE MODULE AJOUTE
-----------------------
  1. « Créer un avoir » sur la commande propose les BL de retour VALIDÉS de cette commande, avec
     ce qui a été rendu, l'avoir déjà fait et ce qui reste à faire.
  2. L'avoir créé pour un retour porte son nom (`custom_bl_retour` sur l'écriture de journal) ; le
     BL de retour et la commande reçoivent un commentaire qui y mène.
  3. Un retour ne donne jamais plus d'avoir que sa valeur : articles rendus, plus le timbre du BL
     si on choisit de le rendre aussi (plafond = TTC du BL de retour).
  4. Un BL de retour qui a donné un avoir ne s'annule pas tant que l'avoir est là : sinon le client
     garderait un crédit pour une marchandise qu'il n'a pas rendue.

CE QUI NE CHANGE PAS
--------------------
L'écriture de l'avoir est la même qu'avant (crédit « Débiteurs » du client, débit du compte
temporaire, sans référence) : le solde « Avoirs disponibles » et « Utiliser un avoir » ne voient
aucune différence. Un avoir sans retour (geste commercial) se crée toujours comme avant.

MONTANT PROPOSÉ
---------------
Pour chaque commande, le reçu qui dépasse le TTC conservé, dans la limite des articles de ce retour.
Le timbre reste hors proposition. Le bureau peut ajuster le montant dans la limite du TTC du BL.

Les avoirs d'avant ce module ne sont rattachés à rien : pour un ancien retour, la fenêtre montre les
avoirs « libres » du client créés depuis la date du retour, pour ne pas en refaire un par erreur.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt

CHAMP = "custom_bl_retour"
PREFIXE_COMMANDE = "Avoir de retour · commande "
TOLERANCE = 0.0005
COMPTE_PERTE = "Perte de non paiement - A&S"
# Le rappel sur la commande (« retour sans avoir ») ne remonte pas avant le module : les retours
# d'avant ont été soldés à la main, sans lien, et un rappel inviterait à créer l'avoir deux fois.
RAPPEL_DEPUIS = "2026-12-29"


# ───────────────────────────── Décisions pures ─────────────────────────────
# Appelables sans site (tests unitaires) : pas de `_()`, pas de `flt(x, 3)`.

def _millimes(valeur):
    return round(float(valeur or 0) + 0.0, 3)


def lignes_de_la_commande(lignes, sales_order, commandes_origine=()):
    """Les lignes d'un BL de retour qui reviennent à cette commande.

    Une ligne porte en général sa commande. Une ligne SANS commande compte pour celle-ci seulement
    si le retour ne concerne qu'elle : toutes ses lignes rattachées la désignent, ou bien aucune
    n'est rattachée et le BL rendu n'a livré que cette commande (`commandes_origine`).
    """
    nommees = {l.get("against_sales_order") for l in lignes if l.get("against_sales_order")}
    if nommees:
        seule = nommees == {sales_order}
    else:
        seule = set(commandes_origine or ()) == {sales_order}
    return [l for l in lignes
            if l.get("against_sales_order") == sales_order
            or (seule and not l.get("against_sales_order"))], seule


def valeur_du_retour(lignes, sales_order, total, grand_total, commandes_origine=()):
    """-> {rendu, plafond} : ce que valent les articles rendus pour cette commande, et le plus
    qu'un avoir puisse atteindre (le TTC du BL, timbre compris, quand le retour est tout à elle)."""
    miennes, seule = lignes_de_la_commande(lignes, sales_order, commandes_origine)
    rendu = _millimes(sum(abs(float(l.get("amount") or 0)) for l in miennes))
    supplement = max(abs(float(grand_total or 0)) - abs(float(total or 0)), 0.0) if seule else 0.0
    return {"rendu": rendu, "plafond": _millimes(rendu + supplement) if rendu > 0 else 0.0}


def reste_et_proposition(rendu, plafond, deja, *, ttc=None, recu=0, cumul_rendu=None, dette=0):
    """Plafond restant et part payée de ce retour. Le cumul va jusqu'à lui, dans l'ordre des BL.

    Ainsi, sur deux retours de 100 avec 150 impayés, le premier réduit la dette de 100 et le
    second de 50. Seul le second propose 50 d'avoir. Un avoir partiel ne recrée pas de dette.
    Sans contexte de commande, conserver le calcul de la valeur résiduelle des articles.

    `dette` : ce que le client doit encore sur la commande (« Dette non payée »). « À diminuer » est
    ce qui dépasse le TTC conservé : une vente entièrement à crédit en a donc une aussi, et elle
    disparaît d'elle-même quand le bureau a corrigé la dette.
    """
    resultat = {"reste": _millimes(max(plafond - deja, 0.0))}
    part = rendu
    if ttc is not None:
        if cumul_rendu is None:
            cumul_rendu = rendu
        part = _millimes(min(rendu, max(0, recu - (ttc - cumul_rendu)))) if recu > 0 else 0

        def en_trop(cumul):
            conserve = ttc - cumul
            return max(0, recu + dette - conserve) - max(0, recu - conserve)

        de_ce_retour = en_trop(cumul_rendu) - en_trop(cumul_rendu - rendu)
        resultat["dette"] = _millimes(max(0, min(de_ce_retour, rendu - max(part, deja))))
    resultat["propose"] = _millimes(max(0, part - deja))
    return resultat


def erreur_avoir(retour, montant):
    """Pourquoi cet avoir ne peut pas être créé pour ce retour ; None si tout va bien."""
    if not retour:
        return ("Ce bon de livraison n'est pas un retour validé de cette commande : "
                "l'avoir ne peut pas lui être lié.")
    if retour.get("facturee"):
        return "Commande facturée. Corrigez la facture avant de traiter ce retour."
    if retour["reste"] <= TOLERANCE:
        return ("Le retour %s a déjà donné tout son avoir (%s sur %s)."
                % (retour["name"], montant_lisible(retour["deja"]), montant_lisible(retour["plafond"])))
    if montant - retour["reste"] > TOLERANCE:
        return ("L'avoir demandé (%s) dépasse ce qui reste à rendre pour le retour %s : %s%s."
                % (montant_lisible(montant), retour["name"], montant_lisible(retour["reste"]),
                   (" (déjà %s d'avoir)" % montant_lisible(retour["deja"])) if retour["deja"] > 0 else ""))
    return None


def montant_lisible(valeur):
    """1234.5 -> « 1 234,500 »."""
    entier, _sep, decimales = ("%.3f" % _millimes(valeur)).partition(".")
    signe, entier = ("-", entier[1:]) if entier.startswith("-") else ("", entier)
    groupes = []
    while entier:
        groupes.insert(0, entier[-3:])
        entier = entier[:-3]
    return "%s%s,%s" % (signe, " ".join(groupes), decimales)


def resume_articles(lignes, maximum=4):
    """« 2 × Acc020-A, 1 × Filtre » — ce qui est rendu, en une ligne."""
    morceaux = []
    for l in lignes:
        qte = abs(float(l.get("qty") or 0))
        nom = (l.get("item_name") or l.get("item_code") or "").strip()
        if qte and nom:
            morceaux.append("%s × %s" % (("%g" % qte), nom))
    suite = len(morceaux) - maximum
    return ", ".join(morceaux[:maximum]) + ((" … (+%d)" % suite) if suite > 0 else "")


# ─────────────────────────────── Lecture ───────────────────────────────────

def champ_pose():
    """Le champ de lien existe-t-il ? Entre le déploiement et la migration, non : le module se tait."""
    return bool(frappe.db.has_column("Journal Entry", CHAMP))


def _avoirs_lies(noms_bl, verrou):
    """Les avoirs validés par BL et client. Lecture courante après l'attente du verrou."""
    lies = defaultdict(list)
    if not noms_bl or not champ_pose():
        return lies
    lignes = frappe.db.sql(f"""
        SELECT je.{CHAMP} AS bl, je.name AS journal_entry, je.posting_date AS date,
               a.party AS client, a.user_remark, a.credit_in_account_currency AS montant
        FROM `tabJournal Entry` je JOIN `tabJournal Entry Account` a ON a.parent = je.name
        WHERE je.docstatus = 1 AND je.{CHAMP} IN %s
          AND a.party_type = 'Customer' AND a.credit_in_account_currency > 0
        ORDER BY je.posting_date, je.name
        {"FOR UPDATE" if verrou else ""}
    """, (tuple(noms_bl),), as_dict=True)
    for l in lignes:
        marque = l.user_remark or ""
        commande = marque.removeprefix(PREFIXE_COMMANDE) if marque.startswith(PREFIXE_COMMANDE) else None
        lies[l.bl, l.client].append(dict(journal_entry=l.journal_entry, date=str(l.date),
                                         montant=_millimes(l.montant), commande=commande))
    return lies


def _avoirs_libres(clients):
    """Les avoirs des clients rattachés à AUCUN retour (dont tous ceux d'avant le module)."""
    from customization_app.avoir_client import DEFAULT_DEBIT_ACCOUNT, RECEIVABLE_ACCOUNT
    condition = "AND (je.{0} IS NULL OR je.{0} = '')".format(CHAMP) if champ_pose() else ""
    libres = defaultdict(list)
    for a in frappe.db.sql("""
        SELECT je.name AS journal_entry, je.posting_date AS date, jea.party AS client,
               jea.credit_in_account_currency AS montant
        FROM `tabJournal Entry` je
        JOIN `tabJournal Entry Account` jea ON jea.parent = je.name
        WHERE je.docstatus = 1 AND jea.party_type = 'Customer' AND jea.party IN %s
          AND jea.account = %s AND jea.credit_in_account_currency > 0
          AND (jea.reference_name IS NULL OR jea.reference_name = '')
          AND EXISTS (SELECT 1 FROM `tabJournal Entry Account` j2
                      WHERE j2.parent = je.name AND j2.account = %s)
          {condition}
        ORDER BY je.posting_date, je.name
    """.format(condition=condition), (tuple(clients), RECEIVABLE_ACCOUNT, DEFAULT_DEBIT_ACCOUNT), as_dict=True):
        libres[a.client].append(dict(journal_entry=a.journal_entry, date=str(a.date), montant=_millimes(a.montant)))
    return libres


def _commandes(noms, verrou=False):
    """Uniquement les sommes affectées à la commande. Une avance peut couvrir plusieurs ventes.
    Une utilisation d'avoir est un crédit référencé, distinct de l'avoir créé (sans référence).
    « Dette non payée » : `dette` si le client la doit, `aramex` si l'argent est attendu du transporteur
    (le règlement devient un virement, donc du reçu, quand Aramex verse). Une perte n'est ni l'un ni l'autre.
    """
    from customization_app.livraison_aramex import COMPTE_ARAMEX
    if not noms:
        return {}
    params = (tuple(noms),)
    commandes = {c.name: c for c in frappe.db.sql("""
        SELECT so.name, so.customer, so.grand_total, so.custom_retour_colis, so.per_billed,
               EXISTS (SELECT 1 FROM `tabSales Invoice Item` i JOIN `tabSales Invoice` f ON f.name=i.parent
                       WHERE i.sales_order=so.name AND f.docstatus=1 AND f.is_return=0) AS facture
        FROM `tabSales Order` so WHERE so.docstatus=1 AND so.name IN %s
    """ + (" FOR UPDATE" if verrou else ""), params, as_dict=True)}
    recus = defaultdict(float)
    for r in frappe.db.sql("""
        SELECT ref.reference_name AS commande, SUM(ref.allocated_amount) AS montant
        FROM `tabPayment Entry Reference` ref
        JOIN `tabPayment Entry` pe ON pe.name=ref.parent
        JOIN `tabSales Order` so ON so.name=ref.reference_name AND so.customer=pe.party AND so.company=pe.company
        WHERE ref.reference_doctype='Sales Order' AND ref.reference_name IN %s
          AND pe.docstatus=1 AND pe.payment_type='Receive' AND pe.party_type='Customer'
          AND COALESCE(pe.mode_of_payment, '') NOT IN ('Dette non payée', 'Perte de paiement')
        GROUP BY ref.reference_name
        UNION ALL
        SELECT a.reference_name, SUM(a.credit_in_account_currency)
        FROM `tabJournal Entry Account` a JOIN `tabJournal Entry` je ON je.name=a.parent
        JOIN `tabSales Order` so ON so.name=a.reference_name AND so.customer=a.party AND so.company=je.company
        WHERE a.reference_type='Sales Order' AND a.reference_name IN %s
          AND je.docstatus=1 AND je.mode_of_payment='Avoir client' AND a.party_type='Customer'
          AND a.credit_in_account_currency>0
        GROUP BY a.reference_name
    """, params * 2, as_dict=True):
        recus[r.commande] += flt(r.montant)
    dus = defaultdict(float)
    for d in frappe.db.sql("""
        SELECT ref.reference_name AS commande, pe.paid_to AS compte, SUM(ref.allocated_amount) AS montant
        FROM `tabPayment Entry Reference` ref
        JOIN `tabPayment Entry` pe ON pe.name=ref.parent
        JOIN `tabSales Order` so ON so.name=ref.reference_name AND so.customer=pe.party AND so.company=pe.company
        WHERE ref.reference_doctype='Sales Order' AND ref.reference_name IN %s
          AND pe.docstatus=1 AND pe.payment_type='Receive' AND pe.party_type='Customer'
          AND pe.mode_of_payment='Dette non payée'
        GROUP BY ref.reference_name, pe.paid_to
    """, params, as_dict=True):
        if d.compte != COMPTE_PERTE:
            dus[d.commande, d.compte == COMPTE_ARAMEX] += flt(d.montant)
    for c in commandes.values():
        c.recu = _millimes(recus[c.name])
        c.dette = _millimes(dus[c.name, False])
        c.aramex = _millimes(dus[c.name, True])
        c.facturee = bool(c.facture or flt(c.per_billed) > 0)
    return commandes


def _etat(r):
    if r["date"] < RAPPEL_DEPUIS and not r["avoirs"]:
        return "Avant le suivi"
    if r["facturee"]:
        # La facturation du mois passe souvent APRÈS l'avoir : il est fait, il n'y a rien à corriger.
        return "Avoir fait" if r["avoirs"] else "Facturée"
    if r["propose"] > 0:
        return "Avoir à faire"
    if r["avoirs"]:
        return "Avoir fait"
    if r["dette"] > 0:
        return "Dette à diminuer"
    return "Rien à rendre"


def _bilan(b, lignes, origines, commande, cumul, lies, libres):
    """Une part de BL par commande, sans attribuer une ligne ambiguë à deux ventes."""
    nom = commande.name if commande else None
    if commande:
        lignes_part, _ = lignes_de_la_commande(lignes, nom, origines)
        valeur = valeur_du_retour(lignes, nom, b.total, b.grand_total, origines)
    else:
        lignes_part = lignes
        valeur = dict(rendu=_millimes(sum(abs(flt(l.amount)) for l in lignes)), plafond=0)
    rendu, plafond = valeur["rendu"], valeur["plafond"]
    avoirs = [a for a in lies if not a["commande"] or a["commande"] == nom]
    deja = _millimes(sum(a["montant"] for a in avoirs))
    recu = commande.recu if commande else 0
    dette = flt(commande.get("dette")) if commande else 0
    facturee = bool(commande and commande.facturee)
    raison = ""
    if b.custom_echange_de or not rendu:
        raison = "Reprise d’échange" if b.custom_echange_de else "Articles sans valeur"
    elif not commande:
        raison = "Sans commande unique"
    elif not facturee and not recu and not dette:
        raison = ("Colis refusé" if commande.custom_retour_colis
                  else "Paiement attendu d’Aramex" if flt(commande.get("aramex")) else "Commande non payée")
    date = str(b.posting_date)
    r = dict(name=b.name, date=date, bl_rendu=b.return_against, client=b.customer_name or b.customer,
             commande=nom, rendu=rendu, plafond=plafond, deja=deja, paye=recu, facturee=facturee,
             articles=resume_articles(lignes_part, maximum=len(lignes_part)), avoirs=avoirs, raison=raison,
             libres=[] if avoirs else [a for a in libres if a["date"] >= date])
    r.update(reste_et_proposition(rendu, plafond, deja, ttc=flt(commande.grand_total) if commande else 0,
                                  recu=0 if facturee or raison else recu, cumul_rendu=cumul + rendu,
                                  dette=0 if facturee or raison else dette))
    r["etat"] = _etat(r)
    if r["etat"] == "Rien à rendre" and not raison and dette:
        r["raison"] = "Dette déjà diminuée"
    if r["etat"] == "Avant le suivi":
        r["propose"] = r["dette"] = 0.0
    return r


def _dossiers(bls, commandes, lignes, origines, lies, libres):
    cumul = defaultdict(float)
    resultat = []
    for b in bls:  # du plus ancien au plus récent, y compris les BL précédant la période affichée
        items = lignes[b.name]
        origine = origines[b.return_against]
        noms = {l.against_sales_order for l in items if l.against_sales_order}
        if not noms and len(origine) == 1:
            noms = origine
        parts = [commandes[n] for n in sorted(noms) if n in commandes and commandes[n].customer == b.customer]
        for c in parts or [None]:
            r = _bilan(b, items, origine, c, cumul[c.name] if c else 0,
                       lies[b.name, b.customer], libres[b.customer])
            if c:
                cumul[c.name] = _millimes(cumul[c.name] + r["rendu"])
            resultat.append(r)
    return resultat


def lire_retours(societe, so=None, verrou=False):
    """Même lecture groupée pour l'onglet et la commande. Filtrer la période APRÈS les cumuls."""
    restriction = """
        AND dn.customer = %(client)s AND EXISTS (
            SELECT 1 FROM `tabDelivery Note Item` i WHERE i.against_sales_order = %(so)s
              AND i.parent IN (dn.name, dn.return_against))
    """ if so else ""
    bls = frappe.db.sql(f"""
        SELECT dn.name, dn.posting_date, dn.total, dn.grand_total, dn.return_against,
               dn.customer, dn.customer_name, dn.custom_echange_de
        FROM `tabDelivery Note` dn
        WHERE dn.company=%(societe)s AND dn.docstatus=1 AND dn.is_return=1 {restriction}
        ORDER BY dn.posting_date, dn.creation, dn.name
        {"FOR UPDATE" if verrou else ""}
    """, {"so": so.name if so else None, "client": so.customer if so else None, "societe": societe}, as_dict=True)
    noms = tuple(b.name for b in bls)
    lignes, origines = defaultdict(list), defaultdict(set)
    if noms:
        for l in frappe.db.sql("""
                SELECT parent, against_sales_order, amount, qty, item_code, item_name
                FROM `tabDelivery Note Item` WHERE parent IN %s ORDER BY parent, idx
            """, (noms,), as_dict=True):
            lignes[l.parent].append(l)
    rendus = tuple({b.return_against for b in bls if b.return_against})
    if rendus:
        for o in frappe.db.sql("""
                SELECT DISTINCT parent, against_sales_order FROM `tabDelivery Note Item`
                WHERE parent IN %s AND against_sales_order IS NOT NULL AND against_sales_order != ''
            """, (rendus,), as_dict=True):
            origines[o.parent].add(o.against_sales_order)
    commandes = _commandes({so.name} if so else (
        {l.against_sales_order for items in lignes.values() for l in items if l.against_sales_order}
        | {c for cs in origines.values() for c in cs}), verrou)
    paye = commandes[so.name].recu if so and so.name in commandes else 0.0
    if not bls:
        return [], paye
    liste = _dossiers(bls, commandes, lignes, origines, _avoirs_lies(noms, verrou),
                      _avoirs_libres({b.customer for b in bls}))
    if so:
        liste = [r for r in liste if r["commande"] == so.name and r["rendu"] > 0]
    return liste, paye


def retours(so, verrou=False):
    return lire_retours(so.company, so, verrou)[0]


@frappe.whitelist()
def retours_de_la_commande(sales_order):
    """Pour la fenêtre « Créer un avoir » et le rappel de la commande."""
    from customization_app.avoir_client import _commande, peut_creer_avoir
    from customization_app.retours_magasin import acces_retours
    from customization_app.stock_entrepots import _images
    so = _commande(sales_order, "read")
    liste, paye = lire_retours(so.company, so) if champ_pose() else ([], 0.0)
    bureau = peut_creer_avoir()
    return {
        "retours": liste, "paye": paye, "bureau": bureau, "recevoir": acces_retours(),
        # Une commande facturée n'a plus ses règlements : ils sont passés sur la facture (souvent celle du mois).
        "factures": frappe.db.sql_list("""
            SELECT DISTINCT f.name FROM `tabSales Invoice Item` i JOIN `tabSales Invoice` f ON f.name=i.parent
            WHERE i.sales_order=%s AND f.docstatus=1 AND f.is_return=0 ORDER BY f.name""", so.name) if bureau else [],
        "images": _images(sorted({l.item_code for l in so.items})) if bureau else {},
        "rappels": [r["name"] for r in liste if r["etat"] == "Avoir à faire" and not r["libres"]],
    }


# ─────────────────────────────── Création ──────────────────────────────────

def verifier(so, bl_retour, montant, deja_vu=None, propose_vu=None):
    """Le retour auquel l'avoir va être lié, sous verrou ; refuse en clair sinon."""
    if not champ_pose():
        frappe.throw(_("Le lien entre un avoir et un BL de retour n'est pas encore installé sur ce site "
                       "(migration à passer). Créez l'avoir sans choisir de retour."))
    retour = next((r for r in retours(so, verrou=True) if r["name"] == bl_retour), None)
    erreur = erreur_avoir(retour, flt(montant))
    if erreur:
        frappe.throw(_(erreur), title=_("Avoir refusé"))
    for champ, vu in (("deja", deja_vu), ("propose", propose_vu)):
        if vu is not None and abs(retour[champ] - flt(vu)) > TOLERANCE:
            frappe.throw(_("Le montant a changé depuis votre lecture. Actualisez le retour avant de continuer."))
    return retour


def tracer(journal_entry, montant, so, retour, motif=""):
    """La commande (et le BL de retour s'il y en a un) dit quel avoir a été créé, et pour quoi."""
    lien_je = frappe.utils.get_link_to_form("Journal Entry", journal_entry)
    pieces = [("Sales Order", so.name)]
    if retour:
        pieces.append(("Delivery Note", retour["name"]))
        texte = _("Avoir {0} de {1} créé pour le retour {2} (commande {3}).").format(
            lien_je, montant_lisible(montant), frappe.utils.get_link_to_form("Delivery Note", retour["name"]),
            frappe.utils.get_link_to_form("Sales Order", so.name))
    else:
        texte = _("Avoir {0} de {1} créé. {2}").format(
            lien_je, montant_lisible(montant), frappe.utils.escape_html(motif))
    for doctype, nom in pieces:
        try:
            frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": doctype,
                            "reference_name": nom, "content": texte}).insert(ignore_permissions=True)
        except Exception:               # la trace ne doit jamais faire échouer l'avoir
            frappe.log_error(frappe.get_traceback(), "Avoir de retour : commentaire non posé")


# ─────────────────────────────── Garde-fou ─────────────────────────────────

def before_cancel_bl(doc, method=None):
    """Un BL de retour qui a donné un avoir ne s'annule pas tant que l'avoir existe."""
    if not doc.get("is_return") or not champ_pose():
        return
    avoirs = frappe.get_all("Journal Entry", filters={CHAMP: doc.name, "docstatus": 1},
                            fields=["name", "total_credit"], order_by="posting_date")
    if not avoirs:
        return
    frappe.throw(
        _("Ce retour a donné un avoir au client : {0}. Annulez d'abord l'avoir — sinon le client "
          "garderait un crédit pour une marchandise qu'il n'a pas rendue.").format(
            ", ".join("%s (%s)" % (frappe.utils.get_link_to_form("Journal Entry", a.name),
                                   montant_lisible(a.total_credit)) for a in avoirs)),
        title=_("Retour lié à un avoir"))
