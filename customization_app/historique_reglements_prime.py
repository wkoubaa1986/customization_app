"""Date de réception des chèques/traites malgré leur remplacement à l'encaissement.

Les archives ne fournissent JAMAIS de montant à la prime. Seules les affectations
du paiement actuellement validé sont comptées ; l'historique fournit sa date de
création initiale. La date de référence peut être une échéance future.
"""
from collections import defaultdict
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
from functools import wraps
import json
import re

import frappe
from frappe.utils import getdate

from customization_app.politique_paiement import COMPTES_DETTE, PORTEFEUILLES, est_papier

SUFFIXE_BANQUE = re.compile(r"\s*/\s*(?:BR|RE)\s*:", re.I)
IMPAYES = ('Chèques sans provision - A&S', 'Traite Bancaire sans provision - A&S')
_CACHE = ContextVar('cycle_reglements_prime', default=None)


def avec_cache_cycles(fonction):
    """Cache borné à UN calcul : jamais partagé entre utilisateurs/requêtes."""
    @wraps(fonction)
    def calcul(*args, **kwargs):
        if _CACHE.get() is not None:
            return fonction(*args, **kwargs)
        jeton = _CACHE.set({})
        try:
            return fonction(*args, **kwargs)
        finally:
            _CACHE.reset(jeton)
    return calcul


def jour(value):
    if not value:
        return None
    try:
        return str(getdate(value))
    except (ValueError, TypeError):
        return None


def identite(row):
    """Identité complète : jamais de rapprochement sur le seul montant."""
    ref = SUFFIXE_BANQUE.split((row.get('reference_no') or '').strip(), maxsplit=1)[0].strip()
    try:
        montant = Decimal(str(row.get('montant_piece') or 0)).quantize(Decimal('.001'))
        if not montant.is_finite() or montant <= 0:
            return None
    except (InvalidOperation, ValueError, TypeError):
        return None
    champs = (row.get('company'), row.get('client'), row.get('mode'), ref,
              jour(row.get('date_piece')), row.get('devise'))
    return (*champs, montant, row.get('impaye_origine') or '') if all(champs) else None


def resoudre(courants, historiques, clients_commandes=None):
    """PURE. Une seule réception par instrument, montants laissés aux PE actives.

    Les copies d'encaissement sont reconnaissables au suffixe BR/RE. Les
    régénérations à l'identique peuvent laisser plusieurs archives : la première
    création du même instrument est retenue. Un doublon encore actif est signalé
    plutôt que compté deux fois. Aucun retour à l'ancien chèque pour un impayé.
    """
    index = defaultdict(list)
    actifs = defaultdict(set)
    # Un renommage du client ne réécrit pas les archives supprimées. L'UID de
    # l'échéance source ET sa commande, contrôlée contre le client actuel,
    # permettent ce rapprochement sans accepter un autre client au même montant.
    aliases = defaultdict(set)
    for r in courants:
        source, uid = r.get('source_sales_order'), r.get('source_uid')
        if uid and source and (clients_commandes or {}).get(source) == r.get('client'):
            aliases[r.get('company'), source, uid].add(r['client'])
    for r in historiques:
        alias = aliases.get((r.get('company'), r.get('source_sales_order'), r.get('source_uid')), set())
        if len(alias) == 1:
            r = dict(r, client=next(iter(alias)))
        cle = identite(r)
        if cle and jour(r.get('creation')) and r.get('compte') in PORTEFEUILLES:
            index[cle].append(r)
    for r in courants:
        cle = identite(r)
        if cle:
            actifs[cle].add(r['piece'])
    out = {}
    for r in courants:
        piece, cle = r['piece'], identite(r)
        if piece in out:
            continue
        valeur = {'date_encaissement': jour(r.get('date_comptable'))
                  if r.get('compte_type') == 'Bank' and r.get('compte') not in PORTEFEUILLES else None}
        if cle and len(actifs[cle]) > 1:
            out[piece] = dict(valeur, erreur_cycle='instrument_duplique')
            continue
        conservee = jour(r.get('reception_conservee'))
        if conservee:
            out[piece] = dict(valeur, date_reception=conservee,
                              origine_reception=r.get('origine_conservee') or piece,
                              source_date_reception='conservee')
            if valeur.get('date_encaissement') and valeur['date_encaissement'] < conservee:
                out[piece]['note_reception'] = "Date bancaire antérieure à la première création retrouvée dans l’historique."
            continue
        candidats = index.get(cle, []) if cle else []
        # L'ancienne création doit précéder la copie actuelle. La date comptable
        # bancaire peut en revanche être antidatée lors d'une régénération.
        creation = jour(r.get('creation'))
        candidats = [h for h in candidats if not creation or jour(h.get('creation')) <= creation]
        if candidats:
            origine = min(candidats, key=lambda h: (str(h['creation']), h['piece']))
            out[piece] = dict(valeur, date_reception=jour(origine['creation']),
                              origine_reception=origine['piece'], source_date_reception='historique')
        elif SUFFIXE_BANQUE.search(r.get('reference_no') or ''):
            out[piece] = dict(valeur, erreur_cycle='origine_reception_introuvable')
        else:
            out[piece] = dict(valeur, date_reception=creation or jour(r.get('date_comptable')),
                              origine_reception=piece, source_date_reception='creation_initiale')
        resultat = out[piece]
        if (resultat.get('date_encaissement') and resultat.get('date_reception')
                and resultat['date_encaissement'] < resultat['date_reception']):
            resultat['note_reception'] = "Date bancaire antérieure à la première création retrouvée dans l’historique."
    return out


def lire(courants):
    """Lecture groupée des anciennes pièces, y compris les copies supprimées."""
    papiers = {r['piece']: r for r in courants if est_papier(r.get('mode'))}
    if not papiers:
        return {}
    cache = _CACHE.get()
    manquants = {p: r for p, r in papiers.items() if cache is None or p not in cache}
    if not manquants:
        return {p: dict(cache[p]) for p in papiers}
    result = _lire_origines(manquants)
    if cache is not None:
        cache.update(result)
        return {p: dict(cache[p]) for p in papiers}
    return result


def _lire_origines(papiers):
    clients = tuple(sorted({r['client'] for r in papiers.values()}))
    clients_impayes = {r['impaye_origine']: r['client'] for r in papiers.values() if r.get('impaye_origine')}
    origines = tuple(clients_impayes) or ('__aucune_origine__',)
    # Lire les autres pièces actives de ces clients évite qu'un filtre sur une
    # seule commande masque un doublon du même instrument.
    source = 'custom_source_sales_order' if frappe.db.has_column('Payment Entry', 'custom_source_sales_order') else 'NULL'
    uid = 'custom_source_row_uid' if frappe.db.has_column('Payment Entry', 'custom_source_row_uid') else 'NULL'
    impaye = 'custom_impaye_origine' if frappe.db.has_column('Payment Entry', 'custom_impaye_origine') else 'NULL'
    champs = f"""name AS piece, company, party AS client, mode_of_payment AS mode,
        reference_no, reference_date AS date_piece, posting_date AS date_comptable,
        creation, paid_amount AS montant_piece, paid_from_account_currency AS devise,
        paid_to AS compte, paid_from AS compte_origine, docstatus, {source} AS source_sales_order,
        {uid} AS source_uid, {impaye} AS impaye_origine, payment_type, amended_from"""
    rows = frappe.db.sql(f"""SELECT {champs} FROM `tabPayment Entry`
        WHERE ((party_type='Customer' AND payment_type='Receive' AND party IN %(clients)s)
          OR (payment_type='Internal Transfer' AND {impaye} IN %(origines)s AND paid_from IN %(impayes)s))
          AND docstatus IN (1,2)""", {'clients': clients, 'origines': origines, 'impayes': IMPAYES}, as_dict=True)
    for r in rows:
        if r.payment_type == 'Internal Transfer':
            r.client = clients_impayes.get(r.impaye_origine)
    anciens = [dict(r) for r in rows if r.docstatus == 2 and est_papier(r.mode)]
    tous_actifs = {r.piece: dict(r) for r in rows if r.docstatus == 1 and est_papier(r.mode)
                  and r.compte not in COMPTES_DETTE}
    tous_actifs.update(papiers)
    projection = {
        'company': 'company', 'client': 'party', 'mode': 'mode_of_payment',
        'reference_no': 'reference_no', 'date_piece': 'reference_date',
        'date_comptable': 'posting_date', 'creation': 'creation',
        'montant_piece': 'paid_amount', 'devise': 'paid_from_account_currency', 'compte': 'paid_to',
        'source_sales_order': 'custom_source_sales_order', 'source_uid': 'custom_source_row_uid',
        'impaye_origine': 'custom_impaye_origine', 'payment_type': 'payment_type', 'compte_origine': 'paid_from',
    }
    # L'encaissement garde explicitement le nom de la pièce remplacée. Partir de
    # ces liens utilise l'index deleted_name ; scanner les JSON de toutes les
    # suppressions du site à chaque vendeur rendait l'onglet trop lent.
    bons = tuple({m.strip() for r in papiers.values()
                  for m in re.findall(r'/\s*(?:BR|RE)\s*:\s*([^/]+)', r.get('reference_no') or '', re.I)}) or ('__aucun_bon__',)
    noms = {r.amended_from for r in rows if r.get('amended_from')}
    noms.update(r.get('amended_from') for r in papiers.values() if r.get('amended_from'))
    for table in ('Liste Cheque', 'Liste Traite Bancaire'):
        if not frappe.db.table_exists(table):
            continue
        noms.update(r.ref_paiement for r in frappe.db.sql(f"""
            SELECT l.ref_paiement FROM `tab{table}` l
            JOIN `tabEncaissement Paiement` e ON e.name=l.parent
            WHERE e.docstatus=1 AND l.statut='Versé'
              AND (l.emmeteur IN %(clients)s OR l.bon_remise IN %(bons)s)
              AND IFNULL(l.ref_paiement,'')!=''
        """, {'clients': clients, 'bons': bons}, as_dict=True))
    archives = []
    lus = set()
    while noms - lus:
        lot = tuple(sorted(noms - lus))
        lus.update(lot)
        archive_lot = frappe.db.sql("""SELECT deleted_name, creation AS supprime_le, data
            FROM `tabDeleted Document` WHERE deleted_doctype='Payment Entry'
              AND deleted_name IN %s""", (lot,), as_dict=True)
        archives.extend(archive_lot)
        # Une réémission peut précéder l'encaissement : remonter ses liens
        # d'amendement sans aller chercher une autre pièce au même montant.
        for a in archive_lot:
            try:
                d = json.loads(a.data)
            except (TypeError, ValueError):
                continue
            if isinstance(d, dict) and d.get('amended_from'):
                noms.add(d['amended_from'])
    vus = {r['piece'] for r in anciens}
    for archive in sorted(archives, key=lambda a: str(a.supprime_le), reverse=True):
        try:
            data = json.loads(archive.data)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get('docstatus') not in (1, 2):
            continue
        if data.get('payment_type') == 'Receive':
            if data.get('party_type') != 'Customer':
                continue
        elif not (data.get('payment_type') == 'Internal Transfer'
                  and data.get('custom_impaye_origine') in clients_impayes and data.get('paid_from') in IMPAYES):
            continue
        r = frappe._dict({alias: data.get(champ) for alias, champ in projection.items()})
        r.piece = archive.deleted_name
        if r.payment_type == 'Internal Transfer':
            r.client = clients_impayes.get(r.impaye_origine)
        if r.piece not in vus and est_papier(r.mode):
            anciens.append(dict(r))
            vus.add(r.piece)
    commandes = {r.get('source_sales_order') for r in papiers.values() if r.get('source_uid') and r.get('source_sales_order')}
    clients_commandes = {r.name: r.customer for r in frappe.get_all('Sales Order',
        filters={'name': ['in', sorted(commandes)]}, fields=['name', 'customer'])} if commandes else {}
    result = resoudre(list(tous_actifs.values()), anciens, clients_commandes)
    return {p: result[p] for p in papiers}
