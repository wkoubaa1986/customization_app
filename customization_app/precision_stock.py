"""Écarts de quantité documentés pour la prime annuelle de précision du stock."""

import json
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP

import frappe

from customization_app import inventaire_magasin as inventaire
from customization_app import zones_magasin as zones

INDICATEUR = "Précision des inventaires"
MILLIME = Decimal("0.001")
TOLERANCE_QTE = Decimal("0.000001")


def _decimal(valeur):
    return Decimal(str(valeur or 0))


def _dt(valeur):
    return float(_decimal(valeur).quantize(MILLIME, rounding=ROUND_HALF_UP))


def valeur_physique(ligne):
    """Valeur signée au coût avant correction. None signifie que la quantité est indéterminée."""
    emplacements = set(filter(None, (ligne.zones or "").split(zones.SEPARATEUR))) or {inventaire.SANS_ZONE}
    cases = inventaire._charger_cases(ligne)
    if set(cases) != emplacements or any(q < 0 for q in cases.values()):
        return None
    observe = _decimal(ligne.qte_comptee)
    attendu = _decimal(ligne.qte_systeme)
    if min(attendu, observe) < 0 or abs(sum(map(_decimal, cases.values())) - observe) > TOLERANCE_QTE:
        return None
    ecart = observe - attendu
    if not ligne.piece_article:
        return Decimal(0) if not ecart else None
    avant, apres = _decimal(ligne.current_qty), _decimal(ligne.qty)
    if min(avant, apres) < 0 or abs((apres - avant) - ecart) > TOLERANCE_QTE:
        return None
    if not ecart:
        return Decimal(0)
    cout = _decimal(ligne.current_valuation_rate)
    return ecart * cout if cout > 0 and not ligne.sans_taux else None


def verifier_justifications(config):
    cumuls_ligne, cumuls_piece = defaultdict(Decimal), defaultdict(Decimal)
    ancien = config.get_doc_before_save()
    precedents = {r.name: r for r in (ancien.get("justifications_precision") or [])} if ancien else {}
    champs = ("inventaire", "article", "quantite", "type_piece", "piece")
    a_verifier = []
    for r in config.get("justifications_precision") or []:
        qte = _decimal(r.quantite)
        if not qte.is_finite() or qte <= 0 or r.type_piece not in ("Delivery Note", "Stock Entry"):
            frappe.throw(f"Justification de stock, ligne {r.idx} : vérifiez la quantité et le type de pièce.")
        depot = frappe.db.get_value("Inventaire Magasin", {"name": r.inventaire, "statut": "Terminé"}, "entrepot")
        ecart = _decimal(frappe.db.get_value("Inventaire Magasin Ligne", {"parent": r.inventaire, "item_code": r.article}, "ecart"))
        cle_ligne = (r.inventaire, r.article)
        cle_piece = (r.type_piece, r.piece, r.article, depot)
        cumuls_ligne[cle_ligne] += qte
        cumuls_piece[cle_piece] += qte
        precedent = precedents.get(r.name)
        if precedent and all(precedent.get(c) == r.get(c) for c in champs):
            continue
        a_verifier.append((r, depot, ecart, cle_ligne, cle_piece))
    for r, depot, ecart, cle_ligne, cle_piece in a_verifier:
        mouvement = _decimal(frappe.db.sql("""select sum(actual_qty) from `tabStock Ledger Entry`
            where voucher_type=%s and voucher_no=%s and item_code=%s and warehouse=%s and is_cancelled=0""", cle_piece)[0][0])
        if not depot or mouvement * ecart <= 0 or cumuls_ligne[cle_ligne] > abs(ecart) or cumuls_piece[cle_piece] > abs(mouvement):
            frappe.throw(f"Justification de stock, ligne {r.idx} : vérifiez l’article, le dépôt, le sens et la quantité de la pièce.")


def _justifications(depots):
    rows = frappe.db.sql("""
        select j.inventaire, j.article, j.quantite, j.type_piece, j.piece, v.entrepot, l.ecart,
               (select coalesce(sum(s.actual_qty),0) from `tabStock Ledger Entry` s
                where s.voucher_type=j.type_piece and s.voucher_no=j.piece and s.item_code=j.article
                  and s.warehouse=v.entrepot and s.is_cancelled=0) mouvement
        from `tabConfig Prime Ecart Justifie` j join `tabInventaire Magasin` v on v.name=j.inventaire
        join `tabInventaire Magasin Ligne` l on l.parent=v.name and l.item_code=j.article
        where j.parent='Config Prime' and v.entrepot in %s order by j.idx
    """, (depots,), as_dict=True)
    sommes, utilise = defaultdict(Decimal), defaultdict(Decimal)
    for r in rows:
        cle = (r.type_piece, r.piece, r.article, r.entrepot)
        mouvement = _decimal(r.mouvement)
        if mouvement * _decimal(r.ecart) <= 0:
            continue
        qte = max(0, min(_decimal(r.quantite), abs(mouvement) - utilise[cle]))
        sommes[r.inventaire, r.article] += qte
        utilise[cle] += qte
    return sommes


def constats(employee, debut, fin, depots):
    auteur = frappe.db.get_value("Employee", employee, "user_id")
    lignes = frappe.db.sql("""
        select v.name inventaire, l.name ligne, l.item_code, l.zones, l.comptes, l.qte_systeme,
               l.qte_comptee, l.sans_taux, i.name piece_article, i.current_qty, i.qty, i.current_valuation_rate,
               r.name piece
        from `tabInventaire Magasin` v join `tabInventaire Magasin Ligne` l on l.parent=v.name
        left join `tabControle Stock Mensuel` c on c.name=v.controle_stock
        left join `tabStock Reconciliation` r on r.name=v.rapprochement
        left join `tabStock Reconciliation Item` i on i.parent=r.name and i.item_code=l.item_code and i.warehouse=v.entrepot
        where v.statut='Terminé' and l.compte=1 and v.entrepot in %(depots)s
          and coalesce(r.posting_date,date(v.termine_le)) between %(debut)s and %(fin)s
          and (r.docstatus=1 or coalesce(v.rapprochement,'')='')
          and ((c.employee=%(employee)s and c.statut='Validé') or (coalesce(v.controle_stock,'')=''
               and l.compte_par=%(auteur)s and (r.name is null or r.owner=%(auteur)s)))
        order by v.name, l.idx, i.idx
    """, dict(employee=employee, auteur=auteur, debut=debut, fin=fin, depots=depots), as_dict=True)
    occurrences = Counter(l.ligne for l in lignes)
    pieces = Counter(l.piece_article for l in lignes if l.piece_article)
    justifications = _justifications(depots)
    surplus = manques = Decimal(0)
    controles = 0
    preuves = []
    for ligne in lignes:
        if occurrences[ligne.ligne] != 1 or (ligne.piece_article and pieces[ligne.piece_article] != 1):
            continue
        valeur = valeur_physique(ligne)
        if valeur is None:
            continue
        controles += 1
        if valeur:
            explique = justifications.get((ligne.inventaire, ligne.item_code), 0)
            initial = valeur
            valeur = max(0, abs(initial) - explique * _decimal(ligne.current_valuation_rate))
            if initial < 0:
                valeur = -valeur
            surplus += max(valeur, 0)
            manques += max(-valeur, 0)
            preuves.append(dict(inventaire=ligne.inventaire, piece=ligne.piece, article=ligne.item_code,
                                valeur=_dt(valeur), justifie=_dt(abs(initial - valeur))))
    # Un contrôle entièrement juste peut être validé sans ouvrir un inventaire de recomptage.
    if not controles:
        from customization_app.inventaires_comptage import articles_en_ecart
        for doc in frappe.get_all("Controle Stock Mensuel", filters={"employee": employee, "statut": "Validé",
                                  "valide_le": ["between", [debut, fin + " 23:59:59.999999"]]}, fields=["feuille"]):
            feuille = json.loads(doc.feuille)
            refs = [l for l in feuille["lignes"] if l["entrepot"] in depots and not l.get("defectueux")]
            if feuille.get("emplacements_complets") and refs and not articles_en_ecart(refs):
                controles = len({(l["entrepot"], l["code"]) for l in refs})
                break
    return dict(surplus=_dt(surplus), manques=_dt(manques), observations=controles, preuves=preuves)


def calcul(paliers, base, volume, surplus, manques):
    from customization_app.prime_stock_achats import appliquer_bareme_ecarts

    brut = _dt(_decimal(surplus) + _decimal(manques)) if surplus is not None and manques is not None else None
    resultat = appliquer_bareme_ecarts(paliers, brut, base)
    bonus = resultat["montant"]
    theorique = _dt(_decimal(manques) / 100) if bonus is not None else None
    deduction = min(theorique, _dt(_decimal(volume) + _decimal(bonus))) if bonus is not None else None
    effet = _dt(_decimal(bonus) - _decimal(deduction)) if bonus is not None else None
    return dict(resultat, precision_stock=True, bonus=bonus, deduction=deduction, deduction_theorique=theorique,
                surplus=surplus, manques=manques, montant=effet)
