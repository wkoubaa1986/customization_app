"""Ventiler les règlements réels d'une facture sur ses lignes de commande.

Le montant encaissé est conservé au millime. La couverture de la commande est
distincte : prix, remises et timbre peuvent différer entre commande et facture.
Une facture marquée Paid ne fournit jamais, à elle seule, une preuve de paiement.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_DOWN
import re

import frappe

UNITE = Decimal('.001')
HORS_COMMANDE = '__hors_commande__'
MENTION = re.compile(r'(?:Montant|Amount)\s+([A-Z]{3})\s+([\d.,]+)\s+(?:pour|allocated to)\s+'
                     r'(?:Sales Order\s+(SAL-ORD-\d{4}-\d+)|Sales Invoice\s+([^\s,;]+))', re.I)


def d(v):
    return Decimal(str(v or 0))


def repartir_montant(montant, poids):
    """Plus forts restes, déterministes : somme des parts = montant au millime."""
    montant = d(montant).quantize(UNITE)
    poids = {k: d(v) for k, v in poids.items() if d(v) > 0}
    total = sum(poids.values(), Decimal(0))
    if montant <= 0 or total <= 0:
        return {}
    exacts = {k: montant * v / total for k, v in poids.items()}
    parts = {k: v.quantize(UNITE, rounding=ROUND_DOWN) for k, v in exacts.items()}
    reste = int((montant - sum(parts.values())) / UNITE)
    ordre = sorted(parts, key=lambda k: (-(exacts[k] - parts[k]), k))
    for k in ordre[:reste]:
        parts[k] += UNITE
    return parts


def montants_mentionnes(remarque, devise_compte):
    """Parts enregistrées par le générateur de remarques ERPNext, en devise du compte client."""
    parts = {"Sales Order": defaultdict(Decimal), "Sales Invoice": defaultdict(Decimal)}
    for devise, montant, commande, facture in MENTION.findall(remarque or ''):
        if devise.upper() != devise_compte:
            continue
        if ',' in montant and '.' in montant:
            montant = montant.replace(',', '') if montant.rfind('.') > montant.rfind(',') else montant.replace('.', '').replace(',', '.')
        else:
            montant = montant.replace(',', '.')
        try:
            parts["Sales Order" if commande else "Sales Invoice"][commande or facture] += d(montant)
        except InvalidOperation:
            continue
    return parts


def mentions(m, facture):
    parts = montants_mentionnes(m.get('remarque'), m.get('devise'))["Sales Order"]
    return {commande: part for commande, part in parts.items() if commande in facture['poids']}


def ventiler(mouvements, factures):
    """PURE. Une PE partagée conserve les montants alloués à CHAQUE facture.

    Les mentions explicites sont privilégiées lorsqu'elles couvrent exactement
    l'affectation courante. Sinon, prorata des lignes TTC après remises et taxes.
    Les parts hors commande restent dans le dénominateur, sans créer une prime.
    """
    groupes, result = defaultdict(list), []
    for i, original in enumerate(mouvements):
        m = dict(original)
        f = factures.get(m.get('reference_name')) or {}
        nb_commandes = len(f.get('commandes') or [c for c in f.get('poids', {}) if c != HORS_COMMANDE])
        if m.get('reference_doctype') != 'Sales Invoice' or nb_commandes < 2 or not f.get('poids') or f.get('erreurs'):
            result.append(m)
            continue
        # Aucun règlement douteux ne consomme la capacité des autres preuves.
        if (m.get('type') in ('remboursement', 'avoir', 'dette_aramex') or d(m.get('montant')) <= 0
                or m.get('erreur_cycle') or not m.get('jour')
                or m.get('client') != f.get('customer') or m.get('devise') != f.get('currency')):
            result.append(m)
            continue
        cle = (m.get('doctype'), m.get('piece'), m['reference_name'])
        groupes[cle].append(m)
    par_facture = defaultdict(list)
    for cle, rows in groupes.items():
        m = dict(rows[0])
        m['montant'] = float(sum((d(r['montant']) for r in rows), Decimal(0)))
        m['ligne'] = '|'.join(sorted(str(r.get('ligne') or '') for r in rows))
        par_facture[m['reference_name']].append(m)
    for nom, rows in par_facture.items():
        f = factures[nom]
        capacites = {c: d(v) for c, v in f['poids'].items()}
        for m in sorted(rows, key=lambda r: (str(r['jour']), r.get('piece') or '', r['ligne'])):
            verse = d(m['montant'])
            montant = min(verse, sum(capacites.values()))
            if verse > montant:
                # Un excédent réel reste dans la preuve de paiement ; il ne
                # crée pas de couverture supplémentaire sur la facture soldée.
                result.append(dict(m, cible_facture=HORS_COMMANDE, source=None,
                    montant=float(verse - montant), montant_couvert=0,
                    ligne=m['ligne'] + ':excedent', ventilation={'methode': 'excedent_facture',
                        'facture': nom, 'commande': None, 'montant_facture': float(f['total']),
                        'montant_affecte': float(verse - montant), 'pourcentage': float((verse - montant) / verse * 100)}))
            if montant <= 0:
                continue
            explicites = mentions(m, f)
            exact = bool(explicites and abs(sum(explicites.values()) - montant) <= UNITE)
            parts = {}
            if exact:
                parts = {c: min(v, capacites[c]) for c, v in repartir_montant(montant, explicites).items() if capacites.get(c, 0) > 0}
            reste = montant - sum(parts.values(), Decimal(0))
            libres = {c: max(Decimal(0), cap - parts.get(c, 0)) for c, cap in capacites.items()}
            for c, v in repartir_montant(reste, libres).items():
                parts[c] = parts.get(c, Decimal(0)) + v
            for c, part in sorted(parts.items()):
                if part <= 0:
                    continue
                capacites[c] -= part
                couverture = Decimal(0) if c == HORS_COMMANDE else d((f.get('couvertures') or {}).get(c, f['poids'][c])) * part / d(f['poids'][c])
                result.append(dict(m, cible_facture=c, source=None, montant=float(part),
                    montant_couvert=float(couverture), ligne=m['ligne'] + ':' + c,
                    ventilation={'methode': 'affectation_explicite' if exact else 'prorata_facture',
                        'facture': nom, 'commande': None if c == HORS_COMMANDE else c,
                        'montant_facture': float(f['total']), 'montant_affecte': float(part),
                        'pourcentage': float(part / montant * 100)}))
    return result


def _totaux_exigibles(doctype, noms):
    """Lecture groupée des totaux natifs, exprimés dans la devise du document."""
    from customization_app.montants_paiement_prime import total_exigible

    if not noms:
        return {}
    return {r.name: d(total_exigible(r)) for r in frappe.get_all(
        doctype, filters={'name': ['in', sorted(noms)], 'docstatus': 1},
        fields=['name', 'grand_total', 'rounded_total', 'disable_rounded_total'])}


def lire_factures(noms):
    """Valorisation comptable des lignes, avec liens natifs SO/DN et TVA réelle."""
    from customization_app.dette_livree_lecture import _documents, _valoriser
    headers, items, taxes = _documents('Sales Invoice', noms)
    totaux_factures = _totaux_exigibles('Sales Invoice', headers)
    dn_ids = tuple({i.dn_detail for ls in items.values() for i in ls if i.get('dn_detail')})
    dn = {r.name: r for r in frappe.get_all('Delivery Note Item', filters={'name': ['in', dn_ids]},
        fields=['name', 'against_sales_order', 'so_detail'])} if dn_ids else {}
    for ls in items.values():
        for i in ls:
            origine = dn.get(i.get('dn_detail')) or {}
            i.sales_order = i.get('sales_order') or origine.get('against_sales_order')
            i.so_detail = i.get('so_detail') or origine.get('so_detail')
    commandes = tuple({i.sales_order for ls in items.values() for i in ls if i.get('sales_order')})
    oh, oi, ot = _documents('Sales Order', commandes)
    totaux_commandes = _totaux_exigibles('Sales Order', oh)
    origines, valeurs = {}, {}
    par_article = defaultdict(list)
    for c, h in oh.items():
        vals, commercial, frais, erreurs = _valoriser(h, oi[c], ot[c])
        if erreurs or commercial <= 0 or c not in totaux_commandes:
            continue
        for i in oi[c]:
            origines[i.name] = i
            par_article[c, i.item_code].append(i)
            # vals/commercial est un ratio en devise société ; l'exigible est
            # déjà dans la devise de la commande, arrondi comptable inclus.
            valeurs[i.name] = d(vals[i.name]) * totaux_commandes[c] / d(commercial)
    result = {}
    for nom, h in headers.items():
        vals, commercial, frais, erreurs = _valoriser(h, items[nom], taxes[nom])
        total = totaux_factures.get(nom, Decimal(0))
        f = result[nom] = {'customer': h.customer, 'currency': h.currency, 'commandes': [],
                            'total': float(total), 'poids': {}, 'couvertures': {}, 'erreurs': erreurs}
        if nom not in totaux_factures:
            f['erreurs'].append('Montant exigible de facture introuvable.')
            continue
        if h.is_return or total <= 0 or commercial <= 0:
            f['erreurs'].append('Facture de retour ou montant non positif.')
            continue
        poids, couvertures, quantites = defaultdict(Decimal), defaultdict(Decimal), defaultdict(Decimal)
        for i in items[nom]:
            c = i.get('sales_order') or HORS_COMMANDE
            poids[c] += d(vals[i.name])
            if c != HORS_COMMANDE and c not in f['commandes']:
                f['commandes'].append(c)
            origine = origines.get(i.get('so_detail'))
            if not i.get('so_detail') and len(par_article[c, i.item_code]) == 1:
                origine = par_article[c, i.item_code][0]
            if c == HORS_COMMANDE:
                continue
            if (not origine or origine.parent != c or oh[c].customer != h.customer
                    or oh[c].currency != h.currency or d(origine.qty) <= 0 or d(i.qty) < 0):
                f['erreurs'].append('Ligne facturée sans origine de commande cohérente.')
                continue
            fraction = d(i.stock_qty) / d(origine.stock_qty) if d(origine.stock_qty) else d(i.qty) / d(origine.qty)
            quantites[origine.name] += fraction
            couvertures[c] += valeurs[origine.name] * fraction
        if any(v > Decimal('1.00001') for v in quantites.values()):
            f['erreurs'].append('Quantité facturée supérieure à la ligne de commande.')
        f['poids'] = {c: float(v) for c, v in repartir_montant(total, poids).items()}
        f['couvertures'] = {c: float(v) for c, v in couvertures.items()}
    return result
