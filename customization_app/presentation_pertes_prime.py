"""Une ligne d'affichage par commande en perte, sans modifier le calcul."""
from collections import defaultdict
from copy import deepcopy
from numbers import Real
from math import isfinite

MONTANTS = ('ttc', 'ttc_e', 'ht', 'ht_e', 'prime')
ATTENTE = ('prime', 'ht_e', 'prime_a_verifier', 'ht_a_verifier', 'prime_livraison',
           'ht_livraison', 'prime_reglement', 'ht_reglement', 'montant_a_verifier', 'du')


def _union(*listes):
    resultat = []
    for liste in listes:
        for valeur in liste or []:
            if valeur not in resultat:
                resultat.append(valeur)
    return resultat


def _aplatir(lignes):
    resultat = []
    for ligne in lignes:
        resultat.extend(ligne['lignes_sources'] if ligne.get('regroupement_perte')
                        and ligne.get('lignes_sources') else [ligne])
    return resultat


def _somme(lignes, champ):
    valeurs = [l.get(champ) for l in lignes]
    if any(not isinstance(v, Real) or isinstance(v, bool) or not isfinite(v) for v in valeurs):
        return None
    return sum(valeurs)


def _origine(ligne):
    return ligne.get('type') not in ('Perte', 'Retour') and not ligne.get('retour') and not ligne.get('complement')


def _date_perte(ligne):
    info, perte = ligne.get('decision_perte') or {}, ligne.get('perte') or {}
    return (str(perte.get('jour') or info.get('jour') or ligne.get('date_livraison') or ''),
            str(info.get('decide_le') or ''), str(info.get('decision_name') or ''))


def _attente(attentes):
    if not attentes:
        return None
    resultat = deepcopy(attentes[0])
    for champ in ATTENTE:
        presentes = [a for a in attentes if champ in a]
        if presentes:
            resultat[champ] = _somme(presentes, champ)
    etats = {a.get('etat') for a in attentes}
    resultat['etat'] = 'a_verifier' if 'a_verifier' in etats else 'reportee' if etats == {'reportee'} else 'attente'
    if len(attentes) > 1:
        for champ in ('part', 'part_a_verifier'):
            resultat.pop(champ, None)
        for champ in ('annee', 'prevue_le', 'payee_le'):
            if len({a.get(champ) for a in attentes}) > 1:
                resultat.pop(champ, None)
    return resultat


def _preuves(lignes):
    resultat = {}
    for ligne in lignes:
        for champ, valeur in (ligne.get('preuves_paiement') or {}).items():
            if isinstance(valeur, list):
                resultat[champ] = _union(resultat.get(champ), valeur)
            elif champ not in resultat:
                resultat[champ] = valeur
    return resultat


def _pieces(lignes, date_vente):
    resultat = {}
    for ligne in lignes:
        perte = ligne.get('perte') or {}
        sources = list(perte.get('justificatifs') or [])
        if perte.get('piece') or ligne.get('type') == 'Perte':
            sources.append({'piece': perte.get('piece') or ligne.get('retour'),
                            'piece_type': perte.get('piece_type'),
                            'jour': perte.get('jour') or ligne.get('date_livraison')})
        for source in sources:
            if source.get('piece'):
                resultat[(source.get('piece_type'), source['piece'])] = {
                    'piece': source['piece'], 'piece_type': source.get('piece_type'),
                    'jour': source.get('jour'), 'date_vente': ligne.get('date_vente') or date_vente}
    return sorted(resultat.values(), key=lambda p: (str(p.get('jour') or ''), str(p['piece'])))


def regrouper(lignes_vue, lignes_contexte=None):
    """Sommes et périodes de la vue ; contexte réservé aux informations."""
    vue = deepcopy(_aplatir(list(lignes_vue)))
    contexte = deepcopy(_aplatir(list(lignes_contexte))) if lignes_contexte is not None else deepcopy(vue)
    par_commande = defaultdict(list)
    for ligne in contexte + vue:
        if ligne.get('commande'):
            par_commande[ligne['commande']].append(ligne)
    avec_perte = {c for c, lignes in par_commande.items() if any(
        l.get('type') == 'Perte' or l.get('perte') or l.get('decision_perte') for l in lignes)}
    groupes = defaultdict(list)
    for ligne in vue:
        if ligne.get('commande') in avec_perte:
            groupes[ligne['commande']].append(ligne)
    resultat, vus = [], set()
    for ligne in vue:
        commande = ligne.get('commande')
        if commande not in groupes:
            resultat.append(ligne)
            continue
        if commande in vus:
            continue
        vus.add(commande)
        sources, complet = groupes[commande], par_commande[commande]
        canonique = next((l for l in sources if _origine(l)), None)
        if canonique is None:
            canonique = next((l for l in complet if _origine(l)), sources[0])
        groupe = deepcopy(canonique)
        groupe.update({champ: _somme(sources, champ) for champ in MONTANTS})
        groupe.update(regroupement_perte=True, regroupement={'nb_lignes': len(sources)}, lignes_sources=deepcopy(sources))
        periodes = _union([l.get('trimestre') for l in sources])
        groupe['trimestres'] = periodes
        groupe['trimestre'] = periodes[0] if len(periodes) == 1 else 'multi'
        groupe['ventilation_trimestres'] = {
            q: {champ: _somme([l for l in sources if l.get('trimestre') == q], champ) for champ in MONTANTS}
            for q in periodes}
        actionnables = [l for l in complet if (l.get('decision_perte') or {}).get('actionnable')]
        porteuses = actionnables or [l for l in complet if l.get('decision_perte') or l.get('perte') or l.get('type') == 'Perte']
        derniere = max(porteuses, key=_date_perte) if porteuses else None
        if derniere is not None:
            for champ in ('perte', 'decision_perte'):
                if champ in derniere:
                    groupe[champ] = deepcopy(derniere[champ])
        date_vente = canonique.get('date_vente') or canonique.get('date_livraison')
        if not _origine(canonique) and canonique.get('date_vente'):
            groupe['date_livraison'] = canonique['date_vente']
        groupe['pertes_liees'] = _pieces(complet, date_vente)
        if groupe['pertes_liees']:
            groupe['perte_liee'] = deepcopy(groupe['pertes_liees'][-1])
        groupe['a_verifier'] = _union(*(l.get('a_verifier') for l in complet))
        groupe['preuves_paiement'] = deepcopy(_preuves(complet))
        # Aucun montant d'attente, blocage ou paiement ne vient du contexte.
        for champ in ('attente', 'blocage_perte', 'complement', 'part_payee', 'payee_le',
                      'part_perdue', 'tolerance_paiement', 'ecart_ignore', 'dette', 'dette_paiement', 'paiement'):
            groupe.pop(champ, None)
            if len(sources) == 1 and champ in sources[0] and champ not in ('attente', 'blocage_perte'):
                groupe[champ] = deepcopy(sources[0][champ])
        attente = _attente([l['attente'] for l in sources if isinstance(l.get('attente'), dict)])
        if attente is not None:
            groupe['attente'] = attente
        bloquees = [l['blocage_perte'] for l in sources if isinstance(l.get('blocage_perte'), dict)]
        if bloquees:
            groupe['blocage_perte'] = {champ: _somme(bloquees, champ) for champ in ('prime', 'ht_e')}
            attente_bloquee = _attente([b['attente'] for b in bloquees if isinstance(b.get('attente'), dict)])
            if attente_bloquee is not None:
                groupe['blocage_perte']['attente'] = attente_bloquee
        if bloquees or (groupe.get('decision_perte') or {}).get('bloquee') or any(l.get('etat_calcul') == 'bloquee' for l in sources):
            groupe['etat_calcul'] = 'bloquee'
        elif groupe['a_verifier']:
            groupe['etat_calcul'] = 'a_verifier'
        elif attente:
            groupe['etat_calcul'] = 'attente'
        else:
            groupe['etat_calcul'] = 'calculee'
        resultat.append(groupe)
    return resultat
