"""Projection pure des trois tiers d'une livraison, sans créer de règlement.

La dette reste celle du moteur de ventilation. Une couverture signifie seulement
que cette portion ne figure plus dans la dette native, jamais une entrée en banque.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MILLIEME = Decimal('0.001')
ZERO = Decimal('0.000')
A_VERIFIER = "La répartition du solde entre les échéances reste à vérifier."


def _montant(value):
    if value is None:
        return None
    try:
        result = Decimal(str(value))
        if result.is_finite() and result >= 0:
            return result.quantize(MILLIEME, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        pass
    return None


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except (ValueError, TypeError):
        return None


def contexte_par_bl(donnees, ventilation):
    """Assiette originale et fiabilité des imputations, sans recalculer la dette.

    FIFO entre échéances est une convention de lecture, permise seulement lorsque
    les livraisons, couvertures et soldes sont complètement rapprochés. Un retour
    ne permet pas de deviner quelle échéance il annule.
    """
    lots = donnees.get('livraisons') or []
    total = _montant(donnees.get('total'))
    non_livre = _montant(donnees.get('montant_non_livre', 0))
    valeurs = [_montant(l.get('montant')) for l in lots]
    dettes = [_montant(l.get('montant')) for l in donnees.get('dettes') or []]
    couvertures = [_montant(l.get('montant')) for l in donnees.get('couvertures') or []]
    valides = total is not None and non_livre is not None and all(x is not None for x in valeurs + dettes + couvertures)
    fiable = bool(valides and donnees.get('fifo_fiable', True)
                  and not ventilation.get('anomalies') and not ventilation.get('a_rapprocher')
                  and total == sum(valeurs, ZERO) + non_livre
                  and total == sum(dettes + couvertures, ZERO))
    uniques = len({l.get('bl') for l in lots}) == len(lots) and all(l.get('bl') for l in lots)
    retours = set(donnees.get('bls_avec_retour') or [])
    out = {}
    for lot in lots:
        bl = lot.get('bl')
        if bl:
            out[bl] = {'montant_initial': float(_montant(lot.get('montant'))) if _montant(lot.get('montant')) is not None else None,
                       'jour': str(_date(lot.get('jour'))) if _date(lot.get('jour')) else None,
                       'fiable': bool(fiable and uniques and bl not in retours),
                       'motif': A_VERIFIER}
    return out


def projeter_tiers(regle, livree_le, montant_initial, montant_restant, *, fiable=False,
                   aujourdhui=None, seuil=.001):
    """Trois tiers exacts au millime ; imputation des couvertures aux premières échéances.

    Le montant restant est déjà net. T-R donne uniquement la place occupée par les
    couvertures ; aucune couverture n'est soustraite une deuxième fois du solde.
    """
    livree, jour = _date(livree_le), _date(aujourdhui) if aujourdhui is not None else date.today()
    base, reste = _montant(montant_initial), _montant(montant_restant)
    if jour is None:
        raise ValueError('Date d’analyse invalide')
    depart = regle.get('depart_delai') or 'livraison'
    reference = (livree.replace(day=calendar.monthrange(livree.year, livree.month)[1])
                 if livree and depart == 'fin_mois' else livree)
    delais = list(regle.get('delais_tranches') or [30, 60, 90])
    if delais != [30, 60, 90] or depart not in ('livraison', 'fin_mois'):
        raise ValueError('Profil en trois tiers invalide')
    fiable = bool(fiable and livree and livree <= jour and base is not None and reste is not None and reste <= base)
    parts = [None] * 3
    if base is not None:
        tiers = (base / 3).quantize(MILLIEME, rounding=ROUND_HALF_UP)
        parts = [tiers, tiers, base - 2 * tiers]
    couvert = base - reste if fiable else ZERO
    lignes = []
    petit = fiable and ZERO < reste < Decimal(str(seuil))
    for index, (part, delai) in enumerate(zip(parts, delais), 1):
        limite = reference + timedelta(days=delai) if reference else None
        restant = None
        if fiable:
            couvert_ici = min(couvert, part)
            couvert -= couvert_ici
            restant = part - couvert_ici
        retard = max(0, (jour - limite).days) if limite and restant else 0
        etat = ('a_rapprocher' if restant is None else 'couverte' if not restant else
                'sous_seuil' if petit else 'hors' if retard else 'delai')
        lignes.append({'numero': index, 'limite': str(limite) if limite else None,
                       'montant_initial': float(part) if part is not None else None,
                       'montant_restant': float(restant) if restant is not None else None,
                       'etat': etat, 'retard': retard})
    if fiable:
        assert sum((Decimal(str(l['montant_restant'])) for l in lignes), ZERO) == reste
    hors = [l for l in lignes if l['etat'] == 'hors']
    ouvertes = [l for l in lignes if l['montant_restant']]
    etat = 'a_rapprocher' if not fiable else 'hors' if hors else 'delai' if ouvertes and not petit else 'sous_seuil' if petit else 'couverte'
    limite = min((l['limite'] for l in ouvertes), default=None)
    return {'etat': etat, 'motif': 'echeances_a_rapprocher' if not fiable else 'dette' if ouvertes else None,
            'retard': max((l['retard'] for l in hors), default=0), 'limite': limite, 'limite_banque': None,
            'montant_hors': float(sum((Decimal(str(l['montant_restant'])) for l in hors), ZERO)),
            'echeances': lignes, 'echeances_fiables': fiable, 'motif_echeances': '' if fiable else A_VERIFIER,
            'type_profil': 'tiers', 'profil': regle.get('profil'), 'libelle_profil': regle.get('libelle_profil'),
            'depart_delai': depart, 'delais_tranches': delais,
            'date_base_echeances': str(reference) if reference else None}
