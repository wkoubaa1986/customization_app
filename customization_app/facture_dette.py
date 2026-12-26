"""Facture « Payé » dont l'argent n'est pas encore là (demande du 26/12/2026).

ERPNext écrit « Payé » dès qu'une facture est soldée par une pièce. Deux cas où l'argent n'a pourtant pas bougé :

- VENTE : on a accordé une dette au client. Le règlement « Dette non payée » solde la facture et porte la somme sur
  « Dettes » ; de même un chèque ou une traite revenu impayé reste la pièce qui solde la facture. Tant que cette pièce est
  ouverte dans Relance paiements, le client doit encore la somme.
- ACHAT : une traite émise depuis Caisse → « Factures à payer » solde les factures à l'émission ; l'argent ne sort qu'à
  l'échéance (ordre de paiement « En attente »).

La pastille « Dette restante », à côté de « Payé » dans la liste et sur la fiche, donne ce montant. Elle disparaît toute
seule : dette encaissée (le règlement « Dette non payée » est remplacé), impayé régularisé, traite prise par la banque.
Mêmes sources que Relance paiements (api.get_relance_detail) et que « Traites émises en attente de débit » : rien n'est
recalculé autrement, rien n'est écrit.
"""
import json

import frappe
from frappe.utils import flt, formatdate

RIEN = 0.0005
VENTE, ACHAT = "Sales Invoice", "Purchase Invoice"
LIBELLES = {"Dettes - A&S": "Dette accordée", "Chèques sans provision - A&S": "Chèque impayé",
            "Traite Bancaire sans provision - A&S": "Traite impayée"}


def dt(x) -> str:
    """« 1 253,500 ». PURE."""
    return ("{:,.3f}".format(flt(x, 3))).replace(",", " ").replace(".", ",")


# ── Vente : dettes accordées et impayés (PUR) ──────────────────────────────────────────────────────────────────────

def dettes_vente(references, regularise=None, soldees=()) -> dict:
    """{facture: {"montant", "lignes": [{"texte", "montant", "date", "piece"}]}}. PURE.

    `references` : [{facture, piece, date, compte, net, paye, alloue, numero}] — une ligne par facture réglée par une pièce
    encore portée sur un compte de dette (`net` = ce que la pièce y porte, `paye` = son montant, `alloue` = la part posée
    sur cette facture) ; `regularise` : {pièce: déjà régularisé} ; `soldees` : pièces passées en perte."""
    regularise, groupes = regularise or {}, {}
    for r in references:
        if r["piece"] in soldees:
            continue
        restant = flt(flt(r["net"]) - flt(regularise.get(r["piece"])), 3)
        paye = flt(r["paye"], 3)
        if restant <= RIEN or paye <= RIEN:
            continue
        du = flt(flt(r["alloue"]) * min(1.0, restant / paye), 3)
        if du <= RIEN:
            continue
        libelle = LIBELLES.get(r["compte"], "Dette")
        if r.get("numero") and r["compte"] != "Dettes - A&S":
            libelle += " n° %s" % r["numero"]
        # Une facture du mois est souvent soldée par des dizaines de petites pièces du même jour : une seule ligne.
        g = groupes.setdefault((r["facture"], str(r["date"]), libelle), {"montant": 0.0, "pieces": []})
        g["montant"] = flt(g["montant"] + du, 3)
        g["pieces"].append(r["piece"])
    out = {}
    for (facture, date, libelle), g in sorted(groupes.items()):
        f = out.setdefault(facture, {"montant": 0.0, "lignes": []})
        f["montant"] = flt(f["montant"] + g["montant"], 3)
        n = len(g["pieces"])
        f["lignes"].append({"texte": "%s le %s : %s DT%s" % (libelle, formatdate(date, "dd/MM/yyyy"), dt(g["montant"]),
                                                             " (%d pièces)" % n if n > 1 else ""),
                            "montant": g["montant"], "date": date, "piece": g["pieces"][0], "pieces": n})
    return out


# ── Achat : traites pas encore prises par la banque (PUR) ──────────────────────────────────────────────────────────

def dettes_achat(ordres, lignes) -> dict:
    """Même forme. `ordres` : [{journal_entry, montant, echeance, numero}] en attente ; `lignes` : les lignes « facture
    d'achat » de leurs écritures VALIDÉES [{journal_entry, facture, montant}]. Une écriture solde souvent plusieurs
    factures : chacune garde sa ligne ; si l'écriture porte plus que ce qui attend, la part se répartit au prorata. PURE."""
    par_ecriture, attente = {}, {}
    for l in lignes:
        par_ecriture.setdefault(l["journal_entry"], []).append(l)
    for o in ordres:
        attente[o["journal_entry"]] = flt(attente.get(o["journal_entry"], 0) + flt(o["montant"]), 3)
    out = {}
    for o in sorted(ordres, key=lambda o: (str(o["echeance"]), str(o.get("numero") or ""))):
        siennes = par_ecriture.get(o["journal_entry"]) or []
        total = flt(sum(flt(l["montant"]) for l in siennes), 3)
        if total <= RIEN or flt(o["montant"]) <= RIEN:
            continue
        part = min(1.0, attente[o["journal_entry"]] / total) * (flt(o["montant"]) / attente[o["journal_entry"]])
        for l in siennes:
            du = flt(flt(l["montant"]) * part, 3)
            if du <= RIEN:
                continue
            f = out.setdefault(l["facture"], {"montant": 0.0, "lignes": []})
            f["montant"] = flt(f["montant"] + du, 3)
            f["lignes"].append({"texte": "Traite n° %s : %s DT, échéance du %s" % (
                o.get("numero") or "?", dt(du), formatdate(o["echeance"], "dd/MM/yyyy")),
                "montant": du, "date": str(o["echeance"]), "piece": o["journal_entry"]})
    return out


def resume(doctype, lignes) -> str:
    """Le bout de phrase de la liste. PURE."""
    dernier = formatdate(max(l["date"] for l in lignes), "dd/MM/yyyy")
    if doctype == ACHAT:
        return "traite du %s" % dernier if len(lignes) == 1 else "%d traites, la dernière le %s" % (len(lignes), dernier)
    return "depuis le %s" % formatdate(min(l["date"] for l in lignes), "dd/MM/yyyy")


# ── Lecture ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _vente(noms) -> dict:
    from customization_app.caisse_impayes import pieces_soldees_par_journal
    comptes = tuple(LIBELLES)
    refs = frappe.db.sql(
        """SELECT r.reference_name AS facture, pe.name AS piece, pe.posting_date AS date, pe.paid_amount AS paye,
                  r.allocated_amount AS alloue, pe.reference_no AS numero, MAX(g.account) AS compte,
                  SUM(g.debit - g.credit) AS net
           FROM `tabPayment Entry Reference` r
           JOIN `tabPayment Entry` pe ON pe.name = r.parent AND pe.docstatus = 1
           JOIN `tabGL Entry` g ON g.voucher_type = 'Payment Entry' AND g.voucher_no = pe.name AND g.is_cancelled = 0
                AND g.account IN %(comptes)s
           WHERE r.reference_doctype = 'Sales Invoice' AND r.reference_name IN %(noms)s AND r.allocated_amount > 0
           GROUP BY r.name HAVING net > 0""", {"comptes": comptes, "noms": tuple(noms)}, as_dict=True)
    if not refs:
        return {}
    pieces = tuple({r.piece for r in refs})
    regularise = dict(frappe.db.sql(
        """SELECT COALESCE(tr.custom_impaye_origine, tr.reference_no), SUM(g.credit - g.debit)
           FROM `tabPayment Entry` tr
           JOIN `tabGL Entry` g ON g.voucher_type = 'Payment Entry' AND g.voucher_no = tr.name AND g.is_cancelled = 0
                AND g.account IN %(comptes)s
           WHERE tr.docstatus = 1 AND tr.payment_type = 'Internal Transfer' AND tr.paid_from IN %(comptes)s
             AND COALESCE(tr.custom_impaye_origine, tr.reference_no) IN %(pieces)s
           GROUP BY 1""", {"comptes": comptes, "pieces": pieces}))
    for r in refs:
        r["numero"] = (r.numero or "").split("/")[0].strip()
    return dettes_vente(refs, regularise, set(pieces_soldees_par_journal()))


def _achat(noms) -> dict:
    from customization_app import caisse_depenses as CD
    if not frappe.db.table_exists(CD.DOCTYPE_ORDRE):
        return {}
    ordres = [{"journal_entry": o.journal_entry, "montant": o.montant, "echeance": o.date_prevue,
               "numero": CD.numero_de_l_ordre(o.periode)}
              for o in frappe.get_all(CD.DOCTYPE_ORDRE, filters={
                  "source_regle": CD.SOURCE_ORDRE_TRAITE, "type_depense": CD.MODE_TRAITE,
                  "statut": CD.STATUT_ORDRE_ATTENTE, "journal_entry": ["is", "set"]},
                  fields=["journal_entry", "montant", "date_prevue", "periode"])]
    if not ordres:
        return {}
    ecritures = frappe.get_all("Journal Entry", filters={"name": ["in", list({o["journal_entry"] for o in ordres})],
                                                          "docstatus": 1}, pluck="name")
    lignes = frappe.get_all("Journal Entry Account", filters={
        "parent": ["in", ecritures or [""]], "parenttype": "Journal Entry", "reference_type": ACHAT,
        "debit_in_account_currency": [">", 0]}, fields=["parent as journal_entry", "reference_name as facture",
                                                        "debit_in_account_currency as montant"])
    tout = dettes_achat([o for o in ordres if o["journal_entry"] in ecritures], lignes)
    return {f: d for f, d in tout.items() if f in noms}


PHRASES = {VENTE: "Facture soldée par une dette : le client doit encore <b>{0} DT</b>.",
           ACHAT: "Facture réglée par traite : <b>{0} DT</b> ne sont pas encore sortis de la banque."}


@frappe.whitelist()
def dettes(doctype, factures) -> dict:
    """Pour la liste et la fiche : {facture: {total, montant, reste, resume, phrase, lignes}} des factures qui portent encore
    une dette. `reste` : ce que la facture elle-même a de non réglé, ajouté au total affiché."""
    if doctype not in (VENTE, ACHAT):
        frappe.throw("Type de facture inconnu.")
    noms = json.loads(factures) if isinstance(factures, str) else list(factures or [])
    noms = [str(n) for n in noms][:500]
    if not noms:
        return {}
    # get_list : seulement les factures que l'utilisateur a le droit de lire.
    lisibles = {f.name: f.outstanding_amount for f in frappe.get_list(
        doctype, filters={"name": ["in", noms], "docstatus": 1}, fields=["name", "outstanding_amount"], limit_page_length=0)}
    if not lisibles:
        return {}
    out = {}
    for facture, d in (_vente if doctype == VENTE else _achat)(set(lisibles)).items():
        if facture not in lisibles:
            continue
        reste = max(0.0, flt(lisibles[facture], 3))
        out[facture] = dict(d, reste=reste, total=flt(d["montant"] + reste, 3), total_texte=dt(d["montant"] + reste),
                            resume=resume(doctype, d["lignes"]), phrase=PHRASES[doctype].format(dt(d["montant"])),
                            reste_texte=("S’y ajoutent %s DT de la facture pas encore réglés." % dt(reste)) if reste > RIEN else "")
    return out
