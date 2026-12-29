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
La somme des lignes rendues pour CETTE commande, TTC, sans le timbre fiscal du BL — c'est ce qui a
été fait à la main jusqu'ici (Patrick Patrickav, 14/09/2026 : BL de retour de 121,000, avoir de
120,000). Le timbre peut être ajouté à la main, dans la limite du TTC du BL.

Les avoirs d'avant ce module ne sont rattachés à rien : pour un ancien retour, la fenêtre montre les
avoirs « libres » du client créés depuis la date du retour, pour ne pas en refaire un par erreur.
"""

import frappe
from frappe import _
from frappe.utils import flt

CHAMP = "custom_bl_retour"
TOLERANCE = 0.0005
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


def reste_et_proposition(rendu, plafond, deja):
    """-> {reste, propose} : ce qu'un avoir peut encore valoir, et le montant mis dans la fenêtre."""
    return {"reste": _millimes(max(plafond - deja, 0.0)),
            "propose": _millimes(max(rendu - deja, 0.0))}


def erreur_avoir(retour, montant):
    """Pourquoi cet avoir ne peut pas être créé pour ce retour ; None si tout va bien."""
    if not retour:
        return ("Ce bon de livraison n'est pas un retour validé de cette commande : "
                "l'avoir ne peut pas lui être lié.")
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


def _avoirs_lies(noms_bl, customer):
    """{bl: [{journal_entry, date, montant}]} — les avoirs VALIDÉS rattachés à ces retours."""
    if not noms_bl or not champ_pose():
        return {}
    lignes = frappe.db.sql("""
        SELECT je.{champ} AS bl, je.name AS journal_entry, je.posting_date AS date,
               SUM(jea.credit_in_account_currency) AS montant
        FROM `tabJournal Entry` je
        JOIN `tabJournal Entry Account` jea ON jea.parent = je.name
        WHERE je.docstatus = 1 AND je.{champ} IN %(bls)s
          AND jea.party_type = 'Customer' AND jea.party = %(client)s
          AND jea.credit_in_account_currency > 0
        GROUP BY je.name
        ORDER BY je.posting_date, je.name
    """.format(champ=CHAMP), {"bls": tuple(noms_bl), "client": customer}, as_dict=True)
    lies = {}
    for l in lignes:
        lies.setdefault(l.bl, []).append({"journal_entry": l.journal_entry, "date": str(l.date or ""),
                                         "montant": _millimes(l.montant)})
    return lies


def _avoirs_libres(customer):
    """Les avoirs du client rattachés à AUCUN retour (dont tous ceux d'avant le module)."""
    from customization_app.avoir_client import DEFAULT_DEBIT_ACCOUNT, RECEIVABLE_ACCOUNT
    condition = "AND (je.{0} IS NULL OR je.{0} = '')".format(CHAMP) if champ_pose() else ""
    return frappe.db.sql("""
        SELECT je.name AS journal_entry, je.posting_date AS date,
               jea.credit_in_account_currency AS montant
        FROM `tabJournal Entry` je
        JOIN `tabJournal Entry Account` jea ON jea.parent = je.name
        WHERE je.docstatus = 1 AND jea.party_type = 'Customer' AND jea.party = %s
          AND jea.account = %s AND jea.credit_in_account_currency > 0
          AND (jea.reference_name IS NULL OR jea.reference_name = '')
          AND EXISTS (SELECT 1 FROM `tabJournal Entry Account` j2
                      WHERE j2.parent = je.name AND j2.account = %s)
          {condition}
        ORDER BY je.posting_date, je.name
    """.format(condition=condition), (customer, RECEIVABLE_ACCOUNT, DEFAULT_DEBIT_ACCOUNT), as_dict=True)


def retours(so, verrou=False):
    """Les BL de retour validés de la commande, avec leur valeur, l'avoir déjà fait et le reste.

    `verrou` : pose un verrou sur les BL lus (création d'un avoir) — deux clics simultanés ne
    peuvent pas donner deux avoirs au même retour.
    """
    bls = frappe.db.sql("""
        SELECT DISTINCT dn.name, dn.posting_date, dn.total, dn.grand_total, dn.return_against
        FROM `tabDelivery Note` dn
        JOIN `tabDelivery Note Item` dni ON dni.parent = dn.name
        WHERE dn.docstatus = 1 AND dn.is_return = 1 AND dn.customer = %(client)s
          AND (dni.against_sales_order = %(so)s
               OR dn.return_against IN (SELECT o.parent FROM `tabDelivery Note Item` o
                                        WHERE o.against_sales_order = %(so)s AND o.docstatus = 1))
        ORDER BY dn.posting_date, dn.name
    """, {"so": so.name, "client": so.customer}, as_dict=True)
    if not bls:
        return []
    noms = [b.name for b in bls]
    if verrou:
        frappe.db.sql("SELECT name FROM `tabDelivery Note` WHERE name IN %s FOR UPDATE", (tuple(noms),))

    lignes = {}
    for l in frappe.db.sql("""
            SELECT parent, against_sales_order, amount, qty, item_code, item_name
            FROM `tabDelivery Note Item` WHERE parent IN %s ORDER BY parent, idx
        """, (tuple(noms),), as_dict=True):
        lignes.setdefault(l.parent, []).append(l)
    origines = {}
    rendus = tuple({b.return_against for b in bls if b.return_against})
    if rendus:
        for o in frappe.db.sql("""
                SELECT DISTINCT parent, against_sales_order FROM `tabDelivery Note Item`
                WHERE parent IN %s AND against_sales_order IS NOT NULL AND against_sales_order != ''
            """, (rendus,), as_dict=True):
            origines.setdefault(o.parent, set()).add(o.against_sales_order)

    lies = _avoirs_lies(noms, so.customer)
    libres = _avoirs_libres(so.customer)
    resultat = []
    for b in bls:
        valeur = valeur_du_retour(lignes.get(b.name, []), so.name, b.total, b.grand_total,
                                  origines.get(b.return_against, ()))
        if valeur["rendu"] <= 0:
            continue                    # reprise d'un échange (0 DT) ou retour d'une autre commande
        avoirs = lies.get(b.name, [])
        deja = _millimes(sum(a["montant"] for a in avoirs))
        miennes, _seule = lignes_de_la_commande(lignes.get(b.name, []), so.name,
                                                origines.get(b.return_against, ()))
        resultat.append(dict(
            name=b.name, date=str(b.posting_date or ""), bl_rendu=b.return_against,
            rendu=valeur["rendu"], plafond=valeur["plafond"], deja=deja,
            articles=resume_articles(miennes), avoirs=avoirs,
            # Un ancien retour a pu être soldé par un avoir sans lien : on montre les candidats.
            libres=[] if avoirs else [
                {"journal_entry": a.journal_entry, "date": str(a.date or ""), "montant": _millimes(a.montant)}
                for a in libres if str(a.date or "") >= str(b.posting_date or "")],
            **reste_et_proposition(valeur["rendu"], valeur["plafond"], deja)))
    return resultat


@frappe.whitelist()
def retours_de_la_commande(sales_order):
    """Pour la fenêtre « Créer un avoir » et le rappel de la commande."""
    from customization_app.avoir_client import _commande
    so = _commande(sales_order, "read")
    if not champ_pose():
        return {"retours": [], "paye": flt(so.advance_paid), "rappels": []}
    liste = retours(so)
    paye = flt(so.advance_paid)
    return {
        "retours": liste,
        "paye": paye,
        # Rappel : un retour récent, payé, qui n'a encore donné aucun avoir. Un colis refusé à la
        # livraison n'a rien encaissé : pas de rappel, il n'y a rien à rendre.
        "rappels": [r["name"] for r in liste
                    if paye > 0 and not r["avoirs"] and not r["libres"] and r["date"] >= RAPPEL_DEPUIS],
    }


# ─────────────────────────────── Création ──────────────────────────────────

def verifier(so, bl_retour, montant):
    """Le retour auquel l'avoir va être lié, sous verrou ; refuse en clair sinon."""
    if not champ_pose():
        frappe.throw(_("Le lien entre un avoir et un BL de retour n'est pas encore installé sur ce site "
                       "(migration à passer). Créez l'avoir sans choisir de retour."))
    retour = next((r for r in retours(so, verrou=True) if r["name"] == bl_retour), None)
    erreur = erreur_avoir(retour, flt(montant))
    if erreur:
        frappe.throw(_(erreur), title=_("Avoir refusé"))
    return retour


def tracer(journal_entry, montant, so, retour):
    """Le BL de retour et la commande disent quel avoir a été créé (commentaires cliquables)."""
    lien_je = frappe.utils.get_link_to_form("Journal Entry", journal_entry)
    lien_bl = frappe.utils.get_link_to_form("Delivery Note", retour["name"])
    texte = _("Avoir {0} de {1} créé pour le retour {2} (commande {3}).").format(
        lien_je, montant_lisible(montant), lien_bl, frappe.utils.get_link_to_form("Sales Order", so.name))
    for doctype, nom in (("Delivery Note", retour["name"]), ("Sales Order", so.name)):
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
