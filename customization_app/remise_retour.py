"""Un retour déjà facturé, ou un avoir utilisé, devient une remise sur la facture suivante (Wassim, 31/12/2026).

Sa règle : pas de facture d'avoir. « Si j'ai annulé des dettes, facturer les futures commandes avec la valeur des
dettes annulées comme remise ; pareil si on utilise un avoir sur une commande et que la commande est facturée ;
la facturation auto ne prend pas les articles retournés. »

Une facture faite par articles (mensuelle, « Créer > Facture ») porte donc en remise :
  1. l'avoir utilisé sur SES commandes ;
  2. les dettes du client diminuées par un avoir sur des ventes DÉJÀ facturées, depuis `DEPUIS`.
La commande ne change pas : le client la paie en entier, sa dette ou son avoir a déjà été compté.

Une seule fois par retour. Un article rendu AVANT la facture n'y est pas (`quantites_rendues`) : son avoir reste
alors un règlement ordinaire, sinon la TVA serait déduite deux fois. Il en va de même d'un crédit né d'argent reçu
(retenue à la source, avance). La Facturation Auto suit l'argent arrivé en banque : la part payée par un avoir n'y
est jamais facturée, il n'y a rien à y déduire.

Rien n'est écrit ailleurs que sur la facture (`CHAMP`). L'annuler rend la remise disponible pour la suivante.
"""
import json
from collections import defaultdict

import frappe
from frappe.utils import flt

from customization_app import avoir_client as AC, avoir_retour as A

CHAMP = "custom_remise_retour"
# Les dettes annulées avant le suivi des retours ont été soldées à la main : ne pas les ressortir.
DEPUIS = A.RAPPEL_DEPUIS
REFERENCE_AVOIR = "Avoir client "
dt = A._millimes


# ───────────────────────────── Décisions pures ─────────────────────────────

def lire(valeur):
    """L'état posé sur une facture. {} s'il n'y en a pas."""
    return json.loads(valeur) if valeur else {}


def par_articles(lignes):
    """La facture reprend-elle des lignes de commande ou de BL ? Celles de la Facturation Auto ne portent que la commande."""
    return any(l.get("so_detail") or l.get("dn_detail") or l.get("delivery_note") for l in lignes or [])


def repartir_sources(utilisations, sources, groupes):
    """-> {utilisation: [(source, montant)]}. Un règlement de retour nomme son avoir ; les autres
    utilisations prennent les avoirs du plus ancien au plus récent. Ce qui dépasse est de l'argent reçu."""
    reste = {s["name"]: s["montant"] for s in sources}
    parts = {}

    def prendre(u, noms):
        du = dt(u["montant"] - sum(m for _s, m in parts.get(u["cle"], [])))
        for nom in noms:
            pris = min(du, reste.get(nom, 0))
            if pris > 0:
                parts.setdefault(u["cle"], []).append((nom, pris))
                reste[nom], du = dt(reste[nom] - pris), dt(du - pris)

    for u in utilisations:
        if u["avoir"] in reste:
            prendre(u, groupes.get(u["avoir"], [u["avoir"]]))
    for u in utilisations:
        prendre(u, reste)
    return parts


def part_facturee(lignes_rendues, livre, rendu, facture, par_paiement):
    """Quelle part de ce retour (0 à 1) a été facturée ? `livre`, `rendu`, `facture` : {ligne de commande: quantité}."""
    total = valeur = 0.0
    for l in lignes_rendues:
        montant, cle = abs(flt(l["amount"])), l.get("so_detail")
        total += montant
        if facture.get(cle) and rendu.get(cle):
            en_trop = facture[cle] - (livre.get(cle, 0) - rendu[cle])
            valeur += montant * min(max(en_trop / rendu[cle], 0), 1)
        elif par_paiement:
            valeur += montant
    return valeur / total if total else 0.0


def composer(candidats, plafonds, plafond):
    """Prendre les candidats dans l'ordre, sans dépasser ni l'avoir d'origine ni le total de la facture."""
    parts, libres = [], dict(plafonds)
    for c in candidats:
        montant = dt(min(c["montant"], libres.get(c["avoir"], 0), plafond))
        if montant > 0:
            parts.append(dict(c, montant=montant))
            libres[c["avoir"]] = dt(libres[c["avoir"]] - montant)
            plafond = dt(plafond - montant)
    return parts


# ─────────────────────────────── Lecture ───────────────────────────────────

def _rendues(colonne, condition, valeur):
    return {r[0]: flt(r[1]) for r in frappe.db.sql(f"""
        SELECT i.{colonne}, -SUM(i.qty) FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` d ON d.name=i.parent
        WHERE d.docstatus=1 AND d.is_return=1 AND IFNULL(i.{colonne}, '')!='' AND {condition}
        GROUP BY i.{colonne}
    """, (valeur,))}


@frappe.whitelist()
def quantites_rendues(bl):
    """{ligne du BL: quantité rendue}, pour ne facturer que ce que le client garde."""
    frappe.has_permission("Delivery Note", "read", doc=bl, throw=True)
    return _rendues("dn_detail", "d.return_against=%s", bl)


@frappe.whitelist()
def quantites_rendues_commande(sales_order):
    """{ligne de commande: quantité rendue}, pour la Facturation Auto."""
    frappe.has_permission("Sales Order", "read", doc=sales_order, throw=True)
    return _rendues("so_detail", "i.against_sales_order=%s", sales_order)


def _utilisations(client):
    return [dict(u, cle=u.ligne, montant=dt(u.montant), date=str(u.date),
                 avoir=(u.cheque_no or "").removeprefix(REFERENCE_AVOIR)) for u in frappe.db.sql("""
        SELECT a.name AS ligne, je.name AS ecriture, je.posting_date AS date, je.cheque_no, a.user_remark,
               a.reference_type AS type, a.reference_name AS document, a.credit_in_account_currency AS montant
        FROM `tabJournal Entry` je JOIN `tabJournal Entry Account` a ON a.parent=je.name
        WHERE je.docstatus=1 AND je.mode_of_payment=%s AND a.party_type='Customer' AND a.party=%s AND a.account=%s
          AND a.credit_in_account_currency>0 AND IFNULL(a.reference_name, '')!=''
        ORDER BY je.posting_date, je.creation, a.idx
    """, (AC.MODE_AVOIR, client, AC.RECEIVABLE_ACCOUNT), as_dict=True)]


def _sources(client):
    """Les avoirs créés par une écriture, du plus ancien au plus récent, et ceux d'un même règlement."""
    from customization_app.dette_reglement_retour import lire_trace
    lignes = frappe.db.sql(f"""
        SELECT je.name, je.{A.CHAMP} AS bl, a.user_remark, a.credit_in_account_currency AS montant,
               (SELECT d.user_remark FROM `tabJournal Entry Account` d WHERE d.parent=je.name AND d.account=%s
                ORDER BY d.idx LIMIT 1) AS trace
        FROM `tabJournal Entry` je JOIN `tabJournal Entry Account` a ON a.parent=je.name
        WHERE je.docstatus=1 AND a.party_type='Customer' AND a.party=%s AND a.account=%s
          AND a.credit_in_account_currency>0 AND IFNULL(a.reference_name, '')=''
          AND EXISTS (SELECT 1 FROM `tabJournal Entry Account` b WHERE b.parent=je.name AND b.account=%s)
        ORDER BY je.posting_date, je.creation
    """, (AC.DEFAULT_DEBIT_ACCOUNT, client, AC.RECEIVABLE_ACCOUNT, AC.DEFAULT_DEBIT_ACCOUNT), as_dict=True)
    sources, groupes = [], {}
    for l in lignes:
        remarque = l.user_remark or ""
        sources.append(dict(name=l.name, bl=l.bl, montant=dt(l.montant), commande=(
            remarque.removeprefix(A.PREFIXE_COMMANDE) if remarque.startswith(A.PREFIXE_COMMANDE) else None)))
        trace = lire_trace(l.trace)
        if trace:
            groupes[l.name] = list(trace["parts"])
    return sources, groupes


def _deja_deduit(client, sauf):
    """{avoir: montant}, {(écriture d'utilisation, avoir): montant} sur les factures validées."""
    par_avoir, par_utilisation = defaultdict(float), defaultdict(float)
    for (etat,) in frappe.db.sql(f"""
        SELECT {CHAMP} FROM `tabSales Invoice` WHERE customer=%s AND docstatus=1 AND name!=%s AND IFNULL({CHAMP}, '')!=''
    """, (client, sauf or "")):
        for p in lire(etat).get("parts", []):
            par_avoir[p["avoir"]] = dt(par_avoir[p["avoir"]] + p["montant"])
            cle = p["ecriture"], p["avoir"]
            par_utilisation[cle] = dt(par_utilisation[cle] + p["montant"])
    return par_avoir, par_utilisation


def _facturees(commandes):
    """Les commandes déjà facturées par articles, et celles facturées sur leurs paiements."""
    if not commandes:
        return set(), set()
    articles, paiements = set(), set()
    for commande, detail in frappe.db.sql("""
        SELECT i.sales_order, MAX(IFNULL(i.so_detail, '')!='' OR IFNULL(i.dn_detail, '')!='')
        FROM `tabSales Invoice Item` i JOIN `tabSales Invoice` f ON f.name=i.parent
        WHERE f.docstatus=1 AND f.is_return=0 AND i.sales_order IN %s GROUP BY f.name, i.sales_order
    """, (tuple(commandes),)):
        (articles if detail else paiements).add(commande)
    return articles, paiements


def _part_du_retour(source, doc):
    lignes = frappe.db.sql("""
        SELECT so_detail, amount, against_sales_order FROM `tabDelivery Note Item` WHERE parent=%s
    """, (source["bl"],), as_dict=True)
    if source["commande"]:
        lignes = [l for l in lignes if (l.against_sales_order or source["commande"]) == source["commande"]]
    details = tuple({l.so_detail for l in lignes if l.so_detail})
    livre, rendu, facture = {}, {}, defaultdict(float)
    if details:
        for d, brut, retour in frappe.db.sql("""
            SELECT i.so_detail, SUM(IF(d.is_return, 0, i.qty)), -SUM(IF(d.is_return, i.qty, 0))
            FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` d ON d.name=i.parent
            WHERE d.docstatus=1 AND i.so_detail IN %s GROUP BY i.so_detail
        """, (details,)):
            livre[d], rendu[d] = flt(brut), flt(retour)
        for d, qte in frappe.db.sql("""
            SELECT i.so_detail, SUM(i.qty) FROM `tabSales Invoice Item` i JOIN `tabSales Invoice` f ON f.name=i.parent
            WHERE f.docstatus=1 AND f.is_return=0 AND f.name!=%s AND i.so_detail IN %s GROUP BY i.so_detail
        """, (doc.name or "", details)):
            facture[d] += flt(qte)
        # Un article rendu laissé sur CETTE facture est déduit par la remise.
        for l in doc.get("items"):
            if l.get("so_detail") in rendu:
                facture[l.so_detail] += flt(l.qty)
    commandes = {l.against_sales_order for l in lignes if l.against_sales_order} or {source["commande"]} - {None}
    return part_facturee(lignes, livre, rendu, facture, bool(_facturees(commandes)[1]))


def calculer(doc, plafond):
    """-> {montant, parts, regles_ailleurs}. `regles_ailleurs` : {écriture: montant} à ne pas compter en plus comme
    règlement de cette facture (l'avoir y est une remise, ou l'article rendu n'y figure pas)."""
    vide = dict(montant=0, parts=[], regles_ailleurs={})
    if (doc.get("is_opening") == "Yes" or not par_articles(doc.get("items")) or doc.currency != "TND"
            or not frappe.db.has_column("Sales Invoice", CHAMP) or not A.champ_pose()):
        return vide
    # Deux factures du même client ne doivent pas prendre la même remise.
    frappe.db.get_value("Customer", doc.customer, "name", for_update=True)
    utilisations = _utilisations(doc.customer)
    if not utilisations:
        return vide
    from customization_app import badges_client
    ici = {l.sales_order for l in doc.get("items") if l.get("sales_order")}
    comptoir = doc.customer in badges_client.clients_de_passage()
    deja_facturees, _ = _facturees({u["document"] for u in utilisations if u["type"] == "Sales Order"} - ici)

    def concerne(u):
        if u["type"] == "Sales Order" and u["document"] in ici:
            return True
        # Compte partagé du comptoir : le retour d'une personne ne baisse pas la facture d'une autre.
        return (not comptoir and u["date"] >= DEPUIS and u["document"] != doc.name
                and (u["type"] == "Sales Invoice" or u["document"] in deja_facturees))

    sources, groupes = _sources(doc.customer)
    par_nom = {s["name"]: s for s in sources}
    deduit, deduit_par = _deja_deduit(doc.customer, doc.name)
    origine = repartir_sources(utilisations, sources, groupes)
    candidats, parts_retour = [], {}
    for u in sorted(filter(concerne, utilisations), key=lambda u: u["document"] not in ici):
        for avoir, montant in origine.get(u["cle"], []):
            s = par_nom[avoir]
            if avoir not in parts_retour:
                parts_retour[avoir] = _part_du_retour(s, doc) if s["bl"] else 1.0
            cle = u["ecriture"], avoir
            pris = min(montant, deduit_par[cle])
            deduit_par[cle] = dt(deduit_par[cle] - pris)
            candidats.append(dict(ecriture=u["ecriture"], avoir=avoir, bl=s["bl"], document=u["document"],
                                  montant=dt(montant - pris)))
    plafonds = {n: dt(max(0, par_nom[n]["montant"] * part - deduit[n])) for n, part in parts_retour.items()}
    parts = composer(candidats, plafonds, plafond)
    ailleurs = defaultdict(float)
    for p in parts:
        if p["document"] in ici:
            ailleurs[p["ecriture"]] += p["montant"]
    for c in candidats:
        # Rendu avant la facture et réglé sur la même vente : ni l'article ni son avoir n'y sont.
        if c["document"] in ici and par_nom[c["avoir"]]["commande"] == c["document"] and not parts_retour[c["avoir"]]:
            ailleurs[c["ecriture"]] += c["montant"]
    return dict(montant=dt(sum(p["montant"] for p in parts)), parts=parts,
                regles_ailleurs={k: dt(v) for k, v in ailleurs.items()})


# ─────────────────────────────── Écriture ──────────────────────────────────

def poser(doc, etat):
    """L'état sur la facture. Vrai s'il demande de revoir les avances."""
    doc.set(CHAMP, json.dumps(etat, sort_keys=True) if etat["parts"] or etat["regles_ailleurs"] else None)
    return bool(etat["regles_ailleurs"])


def sans_les_avoirs_deduits(doc, avances):
    """`get_advance_entries` et la table des avances : retirer ce que la remise a déjà compté."""
    retirer = lire(doc.get(CHAMP)).get("regles_ailleurs") or {}
    if not retirer:
        return avances
    retirer, gardees = dict(retirer), []
    for a in avances:
        if a.reference_type == "Journal Entry" and retirer.get(a.reference_name):
            champ = "advance_amount" if a.get("advance_amount") is not None else "amount"
            pris = min(flt(a.get(champ)), retirer[a.reference_name])
            retirer[a.reference_name] = dt(retirer[a.reference_name] - pris)
            libre = dt(flt(a.get(champ)) - pris)
            if not libre:
                continue
            if champ == "amount":
                a.amount = libre
            else:
                a.allocated_amount = min(flt(a.allocated_amount), libre)
        gardees.append(a)
    return gardees


def factures_qui_deduisent(client, avoir):
    if not client or not frappe.db.has_column("Sales Invoice", CHAMP):
        return []
    return [f.name for f in frappe.db.sql(f"""
        SELECT name, {CHAMP} AS etat FROM `tabSales Invoice` WHERE customer=%s AND docstatus=1 AND IFNULL({CHAMP}, '')!=''
    """, (client,), as_dict=True) if any(p["avoir"] == avoir for p in lire(f.etat).get("parts", []))]


def proteger_avoir(doc):
    """Un avoir déjà déduit d'une facture ne s'annule pas : le client garderait la remise."""
    for client in {l.get("party") for l in doc.accounts if l.get("party_type") == "Customer"}:
        factures = factures_qui_deduisent(client, doc.name)
        if factures:
            frappe.throw("Cet avoir est déjà en remise sur la facture %s. Annulez d’abord cette facture." % ", ".join(
                frappe.utils.get_link_to_form("Sales Invoice", f) for f in factures))


@frappe.whitelist()
def mention(invoice):
    """« Remise pour retour ou avoir : 343,000 TND (retour MAT-DN-…) », ou vide. Pour l'e-mail de la facture."""
    doc = frappe.get_doc("Sales Invoice", invoice)
    doc.check_permission("read")
    return texte_mention(lire(doc.get(CHAMP)))


def texte_mention(etat):
    if not etat.get("parts"):
        return ""
    retours = sorted({p["bl"] for p in etat["parts"] if p.get("bl")})
    return "Remise pour retour ou avoir : %s TND%s. Ce montant est déjà compté dans vos règlements." % (
        A.montant_lisible(etat["montant"]), " (%s)" % ", ".join(retours) if retours else "")
