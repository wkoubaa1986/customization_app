"""D'où vient l'« Impayé » de l'onglet « Activité clients » (/app/clients-b2b).

Demande du propriétaire (11/12/2026) : « analyse ce qui a créé l'impayé, explique-le dans Activité clients ».

Ce que la colonne additionne : le reste ouvert (`outstanding_amount`) des factures validées. Ce n'est PAS la dette
suivie dans Relance paiements : une dette accordée est un règlement « Dette non payée », qui SOLDE la facture.
Sur le dev du 11/12/2026, les 13 factures B2B ouvertes (711,402 DT, 7 clients) datent toutes d'avant 2026 et
aucune n'est une dette connue : le client a payé sa commande, et la facture garde un reste d'écriture.

Ce module explique chaque reste, sans rien écrire :

- « arrondi » : quelques millimes ;
- « timbre » : le timbre fiscal ajouté sur la facture, jamais encaissé ;
- « facture_au_dessus » : la facture est plus élevée que la commande qu'elle facture — le client a payé le prix
  de sa commande ;
- « paye_sur_commande » : un règlement (espèces, avoir du client…) est resté sur la commande, non rattaché à la
  facture ;
- « sans_reglement » : aucun règlement trouvé pour cette part — la seule à vérifier.

Les fonctions `expliquer` et `verdict` sont pures (tests sans base).
"""
import frappe
from frappe.utils import flt

MODES_SANS_ARGENT = ("Dette non payée", "Perte de paiement")
ARRONDI = 0.01          # sous un centime : un arrondi
SEUIL_A_VERIFIER = 1.0  # même seuil que l'alerte « Impayé » de la page (clients_b2b.SEUIL_IMPAYE)


def _m(v) -> str:
    """Montant à la française, trois décimales : 1 253,500."""
    return ("%.3f" % flt(v, 3)).replace(".", ",")


def expliquer(facture: dict) -> dict:
    """Répartit le reste d'une facture entre ses causes. PURE.

    `facture` : {"name", "date", "total", "reste", "timbre", "commandes": [{"name", "total"}],
    "autres_factures": total des autres factures des mêmes commandes,
    "paye_sur_commande": règlements restés sur les commandes, "avoir_sur_commande": dont avoirs du client}.
    Rend {"name", "date", "total", "reste", "parts": [{"code", "montant", "texte"}], "a_verifier"}."""
    total, reste = flt(facture.get("total"), 3), flt(facture.get("reste"), 3)
    timbre = flt(facture.get("timbre"), 3)
    commandes = facture.get("commandes") or []
    parts = []

    def part(code, montant, texte):
        parts.append({"code": code, "montant": flt(montant, 3), "texte": texte})

    a_expliquer = reste
    if reste < ARRONDI:
        part("arrondi", reste, "Arrondi de quelques millimes : rien à réclamer.")
        a_expliquer = 0.0
    elif timbre > 0 and abs(reste - timbre) < ARRONDI:
        part("timbre", reste, "Timbre fiscal de %s DT ajouté sur la facture, jamais encaissé." % _m(timbre))
        a_expliquer = 0.0

    if a_expliquer > 0 and commandes:
        total_commandes = flt(sum(flt(c.get("total")) for c in commandes), 3)
        ecart = flt(total + flt(facture.get("autres_factures")) - total_commandes, 3)
        au_dessus = min(a_expliquer, max(ecart, 0.0))
        if au_dessus >= ARRONDI:
            noms = ", ".join(c.get("name") or "" for c in commandes)
            part("facture_au_dessus", au_dessus,
                 "La facture (%s) dépasse la commande %s (%s) : le client a payé le prix de sa commande."
                 % (_m(total), noms, _m(total_commandes)))
            a_expliquer = flt(a_expliquer - au_dessus, 3)
        sur_commande = min(a_expliquer, max(flt(facture.get("paye_sur_commande")), 0.0))
        if sur_commande >= ARRONDI:
            avoir = flt(facture.get("avoir_sur_commande")) >= sur_commande - ARRONDI
            part("paye_sur_commande", sur_commande,
                 ("%s DT réglés par un avoir du client sur la commande, non rattaché à la facture."
                  if avoir else "%s DT payés sur la commande, non rattachés à la facture.") % _m(sur_commande))
            a_expliquer = flt(a_expliquer - sur_commande, 3)

    if a_expliquer >= ARRONDI:
        part("sans_reglement", a_expliquer,
             "%s DT sans aucun règlement trouvé : à réclamer au client, ou à passer en perte." % _m(a_expliquer))
    return {"name": facture.get("name"), "date": str(facture.get("date") or "")[:10], "total": total, "reste": reste,
            "parts": parts, "a_verifier": flt(a_expliquer if a_expliquer >= ARRONDI else 0.0, 3)}


def verdict(factures: list) -> dict:
    """Une phrase pour le client : y a-t-il quelque chose à réclamer ? PURE."""
    total = flt(sum(flt(f.get("reste")) for f in factures), 3)
    a_verifier = flt(sum(flt(f.get("a_verifier")) for f in factures), 3)
    if not factures or total < ARRONDI:
        return {"total": total, "a_verifier": 0.0, "niveau": "rien", "texte": ""}
    if a_verifier > SEUIL_A_VERIFIER:
        return {"total": total, "a_verifier": a_verifier, "niveau": "a_verifier",
                "texte": "À vérifier : %s DT sans règlement trouvé." % _m(a_verifier)}
    return {"total": total, "a_verifier": a_verifier, "niveau": "explique",
            "texte": "Rien à réclamer : reste d’écriture sur d’anciennes factures."}


# ── Lecture ──────────────────────────────────────────────────────────────────

def _factures(noms: list) -> list:
    """Les factures ouvertes de ces clients, avec ce qu'il faut pour les expliquer. Lecture seule."""
    if not noms:
        return []
    factures = frappe.db.sql(
        """select name, customer, posting_date date, grand_total total, outstanding_amount reste
           from `tabSales Invoice`
           where docstatus = 1 and outstanding_amount > 0 and customer in %(c)s
           order by posting_date""", {"c": list(noms)}, as_dict=True)
    if not factures:
        return []
    f_noms = [f.name for f in factures]
    timbres = {r[0]: flt(r[1]) for r in frappe.db.sql(
        """select parent, sum(tax_amount) from `tabSales Taxes and Charges`
           where parenttype = 'Sales Invoice' and parent in %(f)s and charge_type = 'Actual'
             and description like 'Timbre%%' group by parent""", {"f": f_noms})}
    liens = {}
    for parent, commande in frappe.db.sql(
            """select distinct parent, sales_order from `tabSales Invoice Item`
               where parent in %(f)s and ifnull(sales_order, '') != ''""", {"f": f_noms}):
        liens.setdefault(parent, []).append(commande)
    commandes = sorted({c for l in liens.values() for c in l})
    totaux, autres, payes, avoirs = {}, {}, {}, {}
    if commandes:
        totaux = {r[0]: flt(r[1]) for r in frappe.db.sql(
            "select name, grand_total from `tabSales Order` where name in %(s)s", {"s": commandes})}
        # Les autres factures de la même commande (une commande facturée en plusieurs fois).
        for commande, facture, total in frappe.db.sql(
                """select distinct i.sales_order, si.name, si.grand_total
                   from `tabSales Invoice Item` i join `tabSales Invoice` si on si.name = i.parent
                   where si.docstatus = 1 and si.is_return = 0 and i.sales_order in %(s)s""", {"s": commandes}):
            autres.setdefault(commande, {})[facture] = flt(total)
        # Règlements restés SUR la commande : une avance reprise par une facture y est rattachée, elle n'y est plus.
        for commande, montant in frappe.db.sql(
                """select r.reference_name, sum(r.allocated_amount)
                   from `tabPayment Entry Reference` r join `tabPayment Entry` pe on pe.name = r.parent
                   where pe.docstatus = 1 and pe.payment_type = 'Receive' and r.reference_doctype = 'Sales Order'
                     and r.reference_name in %(s)s and pe.mode_of_payment not in %(m)s
                   group by r.reference_name""", {"s": commandes, "m": MODES_SANS_ARGENT}):
            payes[commande] = flt(montant)
        # Avoir du client utilisé sur la commande (écriture de journal qui crédite le client pour cette commande).
        for commande, montant in frappe.db.sql(
                """select a.reference_name, sum(a.credit)
                   from `tabJournal Entry Account` a join `tabJournal Entry` je on je.name = a.parent
                   where je.docstatus = 1 and a.reference_type = 'Sales Order' and a.reference_name in %(s)s
                     and a.party_type = 'Customer' and a.credit > 0
                   group by a.reference_name""", {"s": commandes}):
            avoirs[commande] = flt(montant)
    out = []
    for f in factures:
        cmd = liens.get(f.name) or []
        autres_factures = sum(t for c in cmd for n, t in (autres.get(c) or {}).items() if n != f.name)
        avoir = sum(avoirs.get(c, 0.0) for c in cmd)
        out.append({"name": f.name, "customer": f.customer, "date": f.date, "total": f.total, "reste": f.reste,
                    "timbre": timbres.get(f.name, 0.0),
                    "commandes": [{"name": c, "total": totaux.get(c, 0.0)} for c in cmd],
                    "autres_factures": autres_factures,
                    "paye_sur_commande": sum(payes.get(c, 0.0) for c in cmd) + avoir,
                    "avoir_sur_commande": avoir})
    return out


def pour_clients(noms: list) -> dict:
    """{client: {"total", "a_verifier", "niveau", "texte", "factures": [...]}} pour les clients qui ont un reste
    ouvert sur une facture. Un client absent du dictionnaire n'a rien d'ouvert."""
    par_client = {}
    for f in _factures(noms):
        par_client.setdefault(f["customer"], []).append(expliquer(f))
    return {c: dict(verdict(l), factures=l) for c, l in par_client.items()}


def dette_relance(client: str) -> dict | None:
    """Ce que ce client doit VRAIMENT aujourd'hui, tel que Relance paiements le compte (dettes accordées, chèques
    et traites impayés). None si rien, ou si la lecture échoue : l'explication de l'impayé ne doit jamais casser
    la fiche."""
    try:
        from customization_app.api import get_relance_clients

        for c in (get_relance_clients() or {}).get("clients") or []:
            if c.get("customer") == client and flt(c.get("total")) > 0:
                return {"total": flt(c.get("total"), 3), "dettes": flt(c.get("dettes"), 3),
                        "cheques": flt(c.get("cheques"), 3), "traites": flt(c.get("traites"), 3)}
    except Exception:
        frappe.log_error(title="Impayé expliqué : dette de Relance paiements illisible",
                         message=frappe.get_traceback()[:4000])
    return None
