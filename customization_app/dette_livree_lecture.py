"""Lecture des dettes, couvertures et livraisons pour leur ventilation (08/12/2026).

Aucune écriture comptable. Les taxes/frais non attribuables et les références ambiguës
rendent la reconstruction FIFO indisponible ; une référence de dette à un BL fiable
reste exploitable. Les montants des dettes viennent du même GL que Relance paiements.
"""
from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal

import frappe
from frappe.utils import flt, getdate, nowdate
from customization_app.affectations_factures_prime import montants_mentionnes
from customization_app.rapprochement_liens import charger_liens_factures


DETTE_ACCOUNTS = {"Dettes - A&S", "Chèques sans provision - A&S", "Traite Bancaire sans provision - A&S", "Livraison Aramex - A&S"}
EPS = 0.001


def _n(value):
    return float(value or 0)


def _json(value):
    try:
        decoded = json.loads(value or "{}") if isinstance(value, str) else (value or {})
        return decoded if isinstance(decoded, dict) else {}
    except (TypeError, ValueError):
        return {}


def _documents(doctype, names):
    """Documents validés et leurs lignes/taxes complètes, nécessaires aux taxes par article."""
    names = tuple(set(names or ()))
    if not names:
        return {}, {}, {}
    dates = "transaction_date" if doctype == "Sales Order" else "posting_date"
    extra = ", per_delivered, per_billed" if doctype == "Sales Order" else ", is_return, return_against"
    headers = {r.name: r for r in frappe.db.sql(
        f"SELECT name, customer, company, {dates} AS jour, currency, conversion_rate, base_grand_total, "
        f"base_net_total, base_total_taxes_and_charges{extra} FROM `tab{doctype}` "
        "WHERE docstatus = 1 AND name IN %s", (names,), as_dict=True)}
    links = {"Sales Order": "", "Delivery Note": ", against_sales_order, so_detail, against_sales_invoice, si_detail, dn_detail",
             "Sales Invoice": ", sales_order, so_detail, delivery_note, dn_detail"}[doctype]
    items, taxes = defaultdict(list), defaultdict(list)
    for r in frappe.db.sql(
        f"SELECT name, parent, idx, item_code, qty, stock_qty, conversion_factor, base_amount, base_net_amount{links} "
        f"FROM `tab{doctype} Item` WHERE parent IN %s ORDER BY parent, idx", (names,), as_dict=True):
        if r.parent in headers:
            items[r.parent].append(r)
    for r in frappe.db.sql(
        "SELECT parent, idx, charge_type, account_head, description, base_tax_amount_after_discount_amount, item_wise_tax_detail "
        "FROM `tabSales Taxes and Charges` WHERE parenttype=%s AND parent IN %s ORDER BY parent,idx",
        (doctype, names), as_dict=True):
        if r.parent in headers:
            taxes[r.parent].append(r)
    return headers, items, taxes


def _meme_identite_commerciale(document, commande):
    """Aucun lien certain sans client, société et devise identiques et renseignés."""
    return all(document.get(champ) and commande.get(champ)
               and document.get(champ) == commande.get(champ)
               for champ in ("customer", "company", "currency"))


def _valoriser(header, items, taxes):
    """TTC de chaque ligne après remises ; taxes Actual/frais restent hors marchandises.

    item_wise_tax_detail est par code article, parfois partagé entre plusieurs lignes.
    Les petites différences de précision sont ramenées au montant fiscal enregistré.
    Aucune répartition d'une taxe inconnue ou de frais fixes n'est inventée.
    """
    values = {r.name: _n(r.base_net_amount) for r in items}
    by_code = defaultdict(list)
    for r in items:
        by_code[r.item_code].append(r)
    errors, fees = [], 0.0
    for tax in taxes:
        amount = _n(tax.base_tax_amount_after_discount_amount)
        if tax.charge_type == "Actual":
            fees += amount
            continue
        if abs(amount) <= 0.0000001:
            continue
        if tax.charge_type != "On Net Total":
            errors.append(f"{header.name} : taxe {tax.charge_type} non attribuable aux lignes")
            continue
        parts = _json(tax.item_wise_tax_detail)
        tax_by_code = {}
        for code, pair in parts.items():
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                tax_by_code[code] = _n(pair[1]) * (_n(header.conversion_rate) or 1.0)
        sum_tax = sum(tax_by_code.values())
        tolerance = max(0.01, len(items) * 0.001)
        if not tax_by_code or abs(sum_tax - amount) > tolerance or abs(sum_tax) < 0.0000001:
            errors.append(f"{header.name} : détail de TVA incohérent avec le total enregistré")
            continue
        for code, code_tax in tax_by_code.items():
            if abs(code_tax) < 0.0000001:
                continue
            code_rows = by_code.get(code, [])
            base = sum(abs(_n(r.base_net_amount)) for r in code_rows)
            if not code_rows or base < 0.0000001:
                errors.append(f"{header.name} : TVA sans ligne identifiable ({code})")
                continue
            for row in code_rows:
                values[row.name] += code_tax * amount / sum_tax * abs(_n(row.base_net_amount)) / base
    commercial = _n(header.base_grand_total) - fees
    tolerance = max(0.01, len(items) * 0.001)
    gap = commercial - sum(values.values())
    if abs(gap) > tolerance:
        errors.append(f"{header.name} : TTC des lignes non rapproché du document ({flt(gap, 3)} DT)")
    elif values and not errors:
        # Un arrondi, pas un frais : garde le total commercial exact à trois décimales.
        last = max(values, key=lambda key: abs(values[key]))
        values[last] += gap
    rounded = {key: flt(value, 3) for key, value in values.items()}
    if rounded and not errors:
        last = max(rounded, key=lambda key: abs(rounded[key]))
        rounded[last] = flt(rounded[last] + flt(commercial, 3) - sum(rounded.values()), 3)
    return rounded, flt(commercial, 3), flt(fees, 3), errors


def _frais_sur_bl_unique(vente, bl, lignes, taxes, commandes_par_ligne):
    """Un frais identique, porté par la commande et son unique BL intégral, a la date de ce BL."""
    frais = vente["frais_fixes"]
    if (not frais or not vente["complet"] or not vente["fifo_fiable"] or vente["montant_non_livre"]
            or vente.get("bls_avec_retour") or len(vente["livraisons"]) != 1):
        return
    lot = vente["livraisons"][0]
    if not lignes or not all(commandes_par_ligne.get(r.so_detail) == vente["commande"] for r in lignes):
        return
    attendus = {(f["compte"], f["montant"]) for f in frais}
    constates = [(r.account_head, flt(r.base_tax_amount_after_discount_amount, 3)) for r in taxes
                 if r.charge_type == "Actual" and r.base_tax_amount_after_discount_amount]
    if (attendus != set(constates) or len(attendus) != len(frais) or len(attendus) != len(constates)
            or any(not compte or montant <= 0 for compte, montant in attendus)):
        return
    ttc = flt(vente["total"] + sum(f["montant"] for f in frais), 3)
    if lot["montant"] != vente["total"] or ttc != flt(bl.base_grand_total, 3):
        return
    lot.update(montant=ttc, frais_fixes=frais)
    vente.update(total=ttc, frais_fixes=[])


def _parts_explicites_factures(paiement, refs, factures, commandes, fiables):
    """Lire les montants par commande conservés sur le règlement après facturation mensuelle."""
    if (paiement.payment_type != "Receive" or paiement.custom_remarks
            or not paiement.remarks or not paiement.paid_from_account_currency):
        return {}
    totaux, origines = defaultdict(Decimal), defaultdict(set)
    for r in refs:
        ref = r.reference_name
        if not r.allocated_amount:
            continue
        if r.allocated_amount < 0:
            return {}
        if r.reference_doctype == "Sales Order":
            origines[ref].add(("Sales Order", ref))
            continue
        facture = factures.get(ref)
        if (r.reference_doctype != "Sales Invoice" or not facture or facture.is_return
                or facture.customer != paiement.party or facture.company != paiement.company
                or facture.currency != paiement.paid_from_account_currency):
            return {}
        totaux[ref] += Decimal(str(r.allocated_amount))
    if not any(len(commandes[f]) > 1 for f in totaux):
        return {}
    mentions = montants_mentionnes(paiement.remarks, paiement.paid_from_account_currency)
    a_repartir = {}
    for ref, total in totaux.items():
        sur_facture = mentions["Sales Invoice"].get(ref)
        if sur_facture == total:
            # Cette part est déjà justifiée sur sa facture. Elle ne consomme
            # aucune des lignes de remarque qui nomment une commande.
            continue
        if sur_facture or not fiables.get(ref):
            return {}
        a_repartir[ref] = total
        for c in commandes[ref]:
            origines[c].add(("Sales Invoice", ref))
    montants = mentions["Sales Order"]
    result = {}
    for f, total in a_repartir.items():
        # La commande d’origine reste prioritaire sur sa propre facture. Elle
        # ne décrit pas le reliquat de ce règlement affecté à une autre facture.
        if len(commandes[f]) < 2 or paiement.custom_source_sales_order in commandes[f]:
            continue
        parts = {c: montants[c] for c in commandes[f] if c in montants}
        if (parts and sum(parts.values()) == total and all(m > 0 for m in parts.values())
                and all(len(origines[c]) == 1 for c in parts)):
            result[f] = parts
    return result


def lire_commandes(commandes=None, aujourdhui=None, inclure_soldees=False):
    """Entrées du moteur pur, une par commande en dette, sans sauvegarde ni rapprochement ERP."""
    from customization_app.rapport_prime import _dettes_ouvertes, _pieces_dettes_ouvertes

    debts = _dettes_ouvertes()
    components = _pieces_dettes_ouvertes()
    if isinstance(commandes, str):
        commandes = [commandes]
    wanted = tuple(dict.fromkeys(c for c in (commandes if commandes is not None else debts) if inclure_soldees or c in debts))
    if not wanted:
        return {}
    today = getdate(aujourdhui or nowdate())
    orders, order_items, order_taxes = _documents("Sales Order", wanted)
    missing = {}
    absent = tuple(c for c in wanted if c not in orders)
    if absent:
        clients_absents = dict(frappe.db.sql(
            "SELECT name, customer FROM `tabSales Order` WHERE name IN %s", (absent,)))
        for c in absent:
            # Une commande annulée/supprimée ne doit jamais faire disparaître son solde GL.
            missing[c] = {"commande": c, "client": clients_absents.get(c), "total": 0.0,
                          "montant_non_livre": 0.0, "livraisons": [], "couvertures": [],
                          "dettes": [{"piece": "solde:" + c, "montant": flt((debts.get(c) or {}).get("montant"), 3),
                                      "cibles": [], "nature": "Dette à rapprocher", "preuve": ""}],
                          "anomalies": ["Commande absente ou non validée : solde conservé à rapprocher"],
                          "complet": False, "fifo_fiable": False}
    if not orders:
        return missing
    out = {c: {"commande": c, "client": h.customer, "company": h.company, "currency": h.currency,
               "total": 0.0, "montant_non_livre": 0.0, "pourcentage_facture": h.get("per_billed"),
               "livraisons": [], "dettes": [], "couvertures": [], "anomalies": [], "complet": False,
               "fifo_fiable": True, "frais_fixes": [], "preuves_rapprochement": [], "factures": []} for c, h in orders.items()}

    def flag(commandes_cibles, message):
        for c in set(commandes_cibles):
            if c in out:
                out[c]["fifo_fiable"] = False
                if message not in out[c]["anomalies"]:
                    out[c]["anomalies"].append(message)

    line_order, order_values, order_qty = {}, {}, {}
    invalid_orders = set()
    for c, h in orders.items():
        vals, total, fees, errors = _valoriser(h, order_items[c], order_taxes[c])
        out[c]["total"] = total
        if fees:
            out[c]["frais_fixes"] = [
                {"doctype": "Sales Order", "name": c, "compte": t.get("account_head"),
                 "description": t.get("description") or t.get("account_head") or "Frais fixes",
                 "montant": flt(t.base_tax_amount_after_discount_amount, 3)}
                for t in order_taxes[c] if t.charge_type == "Actual" and _n(t.base_tax_amount_after_discount_amount)]
        for error in errors:
            flag([c], error)
            invalid_orders.add(c)
        for row in order_items[c]:
            line_order[row.name] = c
            order_values[row.name] = vals.get(row.name, 0.0)
            order_qty[row.name] = _n(row.stock_qty) or _n(row.qty) * (_n(row.conversion_factor) or 1.0)
            if order_qty[row.name] < 0 or order_values[row.name] < -EPS:
                flag([c], f"{c} : ligne de commande négative à rapprocher")
                invalid_orders.add(c)

    dn_names = set(frappe.db.sql_list(
        "SELECT DISTINCT parent FROM `tabDelivery Note Item` WHERE against_sales_order IN %s OR so_detail IN %s",
        (wanted, tuple(line_order) or ("",))))
    if dn_names:
        dn_names.update(frappe.db.sql_list("SELECT name FROM `tabDelivery Note` WHERE docstatus=1 AND is_return=1 AND return_against IN %s", (tuple(dn_names),)))
    dns, dn_items, dn_taxes = _documents("Delivery Note", dn_names)
    # Les pièces rejetées restent citées dans les motifs : leurs droits de lecture
    # doivent aussi être contrôlés avant l'affichage du rapport transversal.
    lecteurs_bl = {name: {c for row in rows for c in (row.against_sales_order, line_order.get(row.so_detail)) if c in out}
                   for name, rows in dn_items.items()}
    for name, h in dns.items():
        concerns = lecteurs_bl.get(name, set()) | lecteurs_bl.get(h.return_against, set())
        for c in concerns:
            out[c].setdefault("documents_consultes", []).append({"doctype": "Delivery Note", "name": name})
    lot_amounts, lot_lines, positive_qty = defaultdict(float), defaultdict(set), defaultdict(float)
    dn_orders, dn_line_order, dn_line_parent = defaultdict(set), {}, {}
    bad_lots = set()
    # Livraison réelle : BL validé à la date d'analyse, jamais date prévue de commande.
    for name, h in dns.items():
        if h.is_return or getdate(h.jour) > today:
            continue
        vals, _total, _fees, errors = _valoriser(h, dn_items[name], dn_taxes[name])
        touched = set()
        for row in dn_items[name]:
            c = row.against_sales_order or line_order.get(row.so_detail)
            if c not in out:
                continue
            touched.add(c)
            if not _meme_identite_commerciale(h, orders[c]) or (row.so_detail and line_order.get(row.so_detail) != c):
                flag([c], f"{name} : client, société, devise ou ligne de commande incohérent ou manquant")
                bad_lots.add((c, name));continue
            dn_orders[name].add(c)
            if not row.against_sales_order and row.so_detail and line_order.get(row.so_detail) == c:
                out[c]["preuves_rapprochement"].append({
                    "livraison": name, "ligne": row.name, "champ": "against_sales_order", "avant": "", "apres": c,
                    "chemin": [f"Delivery Note Item:{row.name}.so_detail", f"Sales Order Item:{row.so_detail}.parent",
                               f"Sales Order:{c}"], "regle": "reference_native_transitive"})
            dn_line_order[row.name] = c
            dn_line_parent[row.name] = name
            if not row.so_detail:
                flag([c], f"{name} : ligne de commande non identifiée")
            else:
                quantity = _n(row.stock_qty) or _n(row.qty) * (_n(row.conversion_factor) or 1.0)
                if quantity < 0:
                    flag([c], f"{name} : quantité négative hors retour")
                    bad_lots.add((c, name));continue
                positive_qty[row.so_detail] += quantity
                lot_lines[c, name].add(row.so_detail)
            lot_amounts[c, name] += vals.get(row.name, 0.0)
        for error in errors:
            flag(touched, error)
            bad_lots.update((c, name) for c in touched)

    # Retours physiques : réduction de la livraison d'origine et du total commercial une seule fois.
    for name, h in dns.items():
        if not h.is_return or getdate(h.jour) > today:
            continue
        vals, _total, _fees, errors = _valoriser(h, dn_items[name], dn_taxes[name])
        touched = set()
        for row in dn_items[name]:
            c = row.against_sales_order or line_order.get(row.so_detail) or dn_line_order.get(row.dn_detail)
            if not c and len(dn_orders.get(h.return_against, ())) == 1:
                c = next(iter(dn_orders[h.return_against]))
            if c not in out:
                origin_orders = dn_orders.get(h.return_against, set())
                flag(origin_orders, f"{name} : retour sans commande identifiable sur le BL d'origine")
                bad_lots.update((source, h.return_against) for source in origin_orders)
                continue
            touched.add(c);key = (c, h.return_against)
            amount = abs(vals.get(row.name, 0.0))
            invalid_origin = ((row.dn_detail and (dn_line_parent.get(row.dn_detail) != h.return_against or dn_line_order.get(row.dn_detail) != c))
                              or (row.so_detail and line_order.get(row.so_detail) != c))
            if errors or invalid_origin or not h.return_against or key not in lot_amounts or amount > lot_amounts[key] + EPS:
                flag([c], f"{name} : retour non rattachable à sa livraison d'origine")
                if key in lot_amounts:bad_lots.add(key)
                continue
            if not _meme_identite_commerciale(h, orders[c]):
                flag([c], f"{name} : client, société ou devise du retour incohérent ou manquant");bad_lots.add(key);continue
            out[c].setdefault("bls_avec_retour", []).append(h.return_against)
            lot_amounts[key] = flt(lot_amounts[key] - amount, 3)
            out[c]["total"] = flt(out[c]["total"] - amount, 3)
        for error in errors:
            flag(touched, error)

    for c in out:
        remaining, complete = 0.0, True
        for row in order_items[c]:
            quantity = order_qty[row.name]
            if quantity <= 0:
                continue
            delivered = positive_qty[row.name]
            if delivered + 0.000001 < quantity:
                complete = False
            if delivered > quantity + 0.000001:
                flag([c], f"{c} : quantité livrée supérieure à la quantité commandée ({row.item_code})")
                complete = False
            remaining += order_values[row.name] * max(0.0, quantity - delivered) / quantity
        out[c]["montant_non_livre"] = flt(max(0, remaining), 3)
        out[c]["complet"] = complete and bool(order_items[c]) and c not in invalid_orders and not any(k[0] == c for k in bad_lots)
        if out[c]["total"] < -EPS:
            flag([c], f"{c} : retours supérieurs au total commercial")
            out[c]["total"] = 0.0
        for (command, name), amount in sorted(lot_amounts.items(), key=lambda p: (str(dns[p[0][1]].jour), p[0][1])):
            if command != c or (command, name) in bad_lots:
                continue
            if amount < -EPS:
                flag([c], f"{name} : valeur livrée négative après retours");continue
            out[c]["livraisons"].append({"bl": name, "jour": str(dns[name].jour), "montant": flt(max(0, amount), 3)})
        if out[c]["frais_fixes"]:
            if len(out[c]["livraisons"]) == 1:
                bl = out[c]["livraisons"][0]["bl"]
                _frais_sur_bl_unique(out[c], dns[bl], dn_items[bl], dn_taxes[bl], line_order)
            if out[c]["frais_fixes"]:
                isoles = sum(f["montant"] for f in out[c]["frais_fixes"])
                out[c]["anomalies"].append(f"Frais fixes de commande isolés : {isoles:.3f} DT")

    piece_names = {d["piece"] for c in out for d in components.get(c, []) if d.get("piece")}
    clients = tuple({v["client"] for v in out.values()})
    payments = {r.name: r for r in frappe.db.sql(
        "SELECT name, party, company, payment_type, posting_date, paid_to, paid_from, mode_of_payment, "
        "source_exchange_rate, paid_from_account_currency, custom_source_sales_order, reference_no, remarks, custom_remarks "
        "FROM `tabPayment Entry` WHERE docstatus=1 AND party_type='Customer' AND party IN %s "
        "AND (posting_date<=%s OR name IN %s)", (clients, today, tuple(piece_names) or ("",)), as_dict=True)}
    payment_refs = defaultdict(list)
    if payments:
        for r in frappe.db.sql("SELECT name,parent,reference_doctype,reference_name,allocated_amount FROM `tabPayment Entry Reference` WHERE parent IN %s", (tuple(payments),), as_dict=True):
            payment_refs[r.parent].append(r)
    invoice_names = {r.reference_name for rr in payment_refs.values() for r in rr if r.reference_doctype == "Sales Invoice"}
    journals = frappe.db.sql(
        "SELECT je.name AS piece, je.company, je.posting_date AS jour, je.voucher_type, a.name AS ligne, a.party, a.account, "
        "a.credit-a.debit AS montant, a.reference_type AS dt, a.reference_name AS dn "
        "FROM `tabJournal Entry` je JOIN `tabJournal Entry Account` a ON a.parent=je.name "
        "WHERE je.docstatus=1 AND je.posting_date<=%s AND a.party_type='Customer' AND a.party IN %s "
        "AND a.reference_type IN ('Sales Order','Sales Invoice')", (today, clients), as_dict=True)
    invoice_names.update(r.dn for r in journals if r.dt == "Sales Invoice")
    sis, si_items, _si_taxes = _documents("Sales Invoice", invoice_names)
    liens = charger_liens_factures(invoice_names)
    invoice_orders, invoice_lots = defaultdict(set), defaultdict(set)
    invoice_bad = set()
    for name, rows in si_items.items():
        for row in rows:
            resolue = liens.get("lignes", {}).get(row.name)
            if resolue and resolue["fiable"]:
                # Compléter la lecture par les identifiants natifs retrouvés ;
                # les documents comptables ne sont pas modifiés ici.
                row = frappe._dict(dict(row))
                for champ in ("sales_order", "so_detail", "delivery_note", "dn_detail"):
                    if not row.get(champ) and resolue.get(champ):
                        row[champ] = resolue[champ]
            c = row.sales_order or line_order.get(row.so_detail) or dn_line_order.get(row.dn_detail)
            if c:
                invoice_orders[name].add(c)
            bl = row.delivery_note or dn_line_parent.get(row.dn_detail)
            if c in out:
                if name not in out[c]["factures"]:
                    out[c]["factures"].append(name)
                if resolue:
                    out[c]["preuves_rapprochement"].extend(resolue.get("preuves") or [])
                inconsistent = ((row.so_detail and line_order.get(row.so_detail) not in (None, c))
                                or (row.dn_detail and dn_line_order.get(row.dn_detail) not in (None, c))
                                or (row.delivery_note and row.dn_detail and dn_line_parent.get(row.dn_detail) not in (None, row.delivery_note))
                                or sis[name].customer != orders[c].customer
                                or (resolue is not None and not resolue["fiable"]))
                if inconsistent:
                    flag([c], f"{name} : lien de facture incohérent avec le BL ou la commande")
                    invoice_bad.add((name, c))
                    continue
                if bl and c in dn_orders.get(bl, ()):
                    invoice_lots[name, c].add(bl)
        if liens.get("factures_fiables", {}).get(name) is False:
            for c in invoice_orders[name]:
                if c in out:
                    flag([c], f"{name} : toutes les lignes de facture ne sont pas rattachées avec certitude")
                    invoice_bad.add((name, c))
            invoice_orders[name] = set()
    valid_lots = {c: {r["bl"] for r in v["livraisons"]} for c, v in out.items()}
    references = tuple({p.reference_no for p in payments.values() if p.reference_no})
    referenced_bls = set(dns)
    if references:
        referenced_bls.update(frappe.db.sql_list(
            "SELECT name FROM `tabDelivery Note` WHERE name IN %s", (references,)))

    def explicit_bl(reference):
        # Le préfixe habituel garde aussi visible une référence vers un BL supprimé.
        return bool(reference and (reference in referenced_bls or reference.startswith("MAT-DN-")))

    def destinations(kind, name, source=None, client=None, piece=None, doctype="Payment Entry"):
        if kind == "Sales Order":
            return [name] if name in out and (not client or out[name]["client"] == client) else []
        choices = invoice_orders.get(name, set())
        if source and source in choices:
            chosen = [source]
        elif len(choices) == 1:
            chosen = list(choices)
        else:
            message = f"La pièce {piece} est affectée à la facture {name}. La part de chaque commande reste à identifier."
            flag(choices, message)
            for c in choices.intersection(out):
                out[c].setdefault("motif_facture_groupee", message)
                out[c].setdefault("documents_consultes", []).append({"doctype": doctype, "name": piece})
            return []
        return [c for c in chosen if c in out and (not client or out[c]["client"] == client)]

    def debt_targets(c, payment, refs):
        if not payment:
            flag([c], "Pièce de dette sans métadonnées de paiement")
            return [], ""
        ref = payment.reference_no
        if ref in valid_lots[c]:
            return [ref], "reference_bl"
        if explicit_bl(ref):
            flag([c], f"{payment.name} : référence BL hors commande ou non valorisable")
            # Conserver la cible contradictoire empêche une inférence BL unique/FIFO.
            return [ref], "reference_bl"
        contradictoires = {r.reference_name for r in refs if r.reference_doctype == "Sales Invoice"
                           and (r.reference_name, c) in invoice_bad}
        if contradictoires:
            return ["facture_incoherente:" + name for name in sorted(contradictoires)], "facture_bl"
        candidates = set()
        for r in refs:
            if r.reference_doctype == "Sales Invoice":
                candidates.update(invoice_lots.get((r.reference_name, c), set()))
        candidates &= valid_lots[c]
        if candidates:
            return sorted(candidates), "facture_bl"
        return [], "commande"

    for c, result in out.items():
        combined = {}
        for d in components.get(c, []):
            name = d.get("piece");amount = _n(d.get("montant"))
            if not name or amount < -EPS:
                flag([c], "Composante de dette invalide")
                continue
            if amount <= 0:
                continue
            p = payments.get(name);targets, evidence = debt_targets(c, p, payment_refs.get(name, []))
            entry = combined.setdefault(name, {"piece": name, "montant": 0.0, "cibles": targets,
                                               "company": p.company if p else None, "client": p.party if p else None,
                                               "nature": d.get("nature") or "Dettes", "preuve": evidence,
                                               "jour": str(d.get("jour") or (p.posting_date if p else ""))})
            entry["montant"] = flt(entry["montant"] + amount, 3)
        result["dettes"] = list(combined.values())
        if abs(sum(x["montant"] for x in result["dettes"]) - _n((debts.get(c) or {}).get("montant"))) > EPS:
            flag([c], "Somme des pièces différente de la dette métier : solde conservé à rapprocher")
            result["complet"] = False
            result["dettes"] = [{"piece": "solde:" + c, "montant": flt((debts.get(c) or {}).get("montant"), 3),
                                 "cibles": [], "nature": "Dette à rapprocher", "preuve": ""}]

    coverage = defaultdict(dict)

    def cover(c, piece, amount, targets, day, company, client, piece_type="Payment Entry"):
        if amount < -EPS:
            flag([c], f"{piece} : remboursement ou débit client à rapprocher")
            return
        if amount <= 0:
            return
        entry = coverage[c].setdefault(piece, {"piece": piece, "piece_type": piece_type,
                                              "company": company, "client": client,
                                              "montant": 0.0, "cibles": set(), "jour": str(day)})
        entry["montant"] += amount
        entry["cibles"].update(targets)

    for name, p in payments.items():
        if p.payment_type not in ("Receive", "Pay") or getdate(p.posting_date) > today:
            continue
        account = p.paid_to if p.payment_type == "Receive" else p.paid_from
        if account in DETTE_ACCOUNTS or name in piece_names:
            # Un chèque devenu impayé porte le même nom que la dette nette native.
            # Le papier initial ne peut aussi couvrir la commande une deuxième fois.
            continue
        refs = payment_refs[name]
        par_facture = ({} if explicit_bl(p.reference_no) else
                       _parts_explicites_factures(p, refs, sis, invoice_orders, liens.get("factures_fiables", {})))
        traites = set()
        for r in refs:
            if not r.allocated_amount or r.reference_doctype not in ("Sales Order", "Sales Invoice"):
                continue
            ref = r.reference_name
            explicites = r.reference_doctype == "Sales Invoice" and ref in par_facture
            if explicites:
                if ref in traites:
                    continue
                traites.add(ref)
                parts = {c: float(m) for c, m in par_facture[ref].items() if c in out and out[c]["client"] == p.party}
            else:
                cs = destinations(r.reference_doctype, ref, p.custom_source_sales_order, p.party, name)
                parts = {c: _n(r.allocated_amount) for c in cs}
            if p.mode_of_payment == "Avoir client":
                flag(parts, f"{name} : avoir utilisé à rapprocher des retours")
                continue
            for c, montant in parts.items():
                targets = ([p.reference_no] if explicit_bl(p.reference_no)
                           else sorted(invoice_lots.get((r.reference_name, c), set()) & valid_lots[c]) if r.reference_doctype == "Sales Invoice" else [])
                base = montant * (_n(p.source_exchange_rate) or 1) * (1 if p.payment_type == "Receive" else -1)
                cover(c, name, base, targets, p.posting_date, p.company, p.party)
                if explicites:
                    out[c]["preuves_rapprochement"].append({"piece": name, "facture": ref, "commande": c,
                        "montant": montant, "devise": p.paid_from_account_currency, "regle": "montant_explicite_reglement"})
    for row in journals:
        if row.voucher_type == "Credit Note":
            # Le retour physique a déjà réduit la valeur livrée/commandée.
            continue
        cs = destinations(row.dt, row.dn, client=row.party, piece=row.piece, doctype="Journal Entry")
        for c in cs:
            targets = sorted(invoice_lots.get((row.dn, c), set()) & valid_lots[c]) if row.dt == "Sales Invoice" else []
            cover(c, row.piece, _n(row.montant), targets, row.jour, row.company, row.party, "Journal Entry")
    for c, v in out.items():
        v["couvertures"] = [dict(x, montant=flt(x["montant"], 3), cibles=sorted(x["cibles"])) for x in coverage[c].values()]
        v["anomalies"] = list(dict.fromkeys(v["anomalies"]))
    out.update(missing)
    return out
