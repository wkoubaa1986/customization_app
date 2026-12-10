"""Ventilation de soldes de dette nets entre livraisons, non-livré et rapprochement.

Ce module est pur : aucune lecture Frappe, aucune écriture comptable. Les montants
sont calculés en millimes. Une pièce de dette est déjà un solde net ; les
couvertures servent seulement à trouver où reste ce solde, jamais à le réduire.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MILLIEME = Decimal("0.001")
ZERO = Decimal("0.000")


def _montant(value, champ):
    try:
        value = Decimal(str(value or 0))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Montant invalide : {champ}") from exc
    if not value.is_finite() or value < 0:
        raise ValueError(f"Montant négatif ou non fini : {champ}")
    return value.quantize(MILLIEME, rounding=ROUND_HALF_UP)


def _jour(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def _lignes_uniques(rows, identifiant, nature):
    """Les références doivent être agrégées par le lecteur, pas comptées deux fois."""
    out, vus = [], set()
    for raw in rows or []:
        row = dict(raw)
        key = str(row.get(identifiant) or "").strip()
        if not key or key in vus:
            raise ValueError(f"Identifiant {nature} absent ou dupliqué : {key!r}")
        vus.add(key)
        row[identifiant] = key
        row["montant"] = _montant(row.get("montant"), f"{nature} {key}")
        if identifiant == "piece":
            cibles = row.get("cibles") or []
            if isinstance(cibles, str):
                cibles = [cibles]
            row["cibles"] = sorted({str(x) for x in cibles if x})
        out.append(row)
    return sorted(out, key=lambda r: r[identifiant])


def ventiler_commande(donnees: dict, aujourdhui=None) -> dict:
    """Ventiler les dettes nettes d'une commande, sans inventer de livraison.

    ``donnees`` fournit ``total`` commercial net, ``montant_non_livre``, les
    ``livraisons`` ({bl, jour, montant}), ``dettes`` et ``couvertures``
    ({piece, montant, cibles: [bl], preuve/nature facultatives). ``complet``
    atteste une livraison totale vérifiée par quantités. ``fifo_fiable=False``
    interdit la convention FIFO lorsque les sources sont incomplètes.

    Les références BL uniques passent avant toute convention. Pour une dette
    générique sur plusieurs livraisons ou une commande partiellement livrée,
    FIFO n'est permis que si les deux rapprochements se tiennent au millime :
    total = couvertures + dettes = livraisons nettes + non-livré. Les paiements
    ciblés sont affectés avant les paiements génériques. Un reliquat peut ensuite
    être reconnu sur sa commande entièrement livrée si son TTC est rapproché
    exactement, frais compris : il rejoint ``livree``, avec ``livree_non_datee``
    comme sous-total sans BL ni date inventés. Le reste demeure « à rapprocher ».
    """
    today = _jour(aujourdhui) if aujourdhui is not None else date.today()
    if today is None:
        raise ValueError("Date d'analyse invalide")
    total = _montant(donnees.get("total"), "total commercial")
    non_livre = _montant(donnees.get("montant_non_livre"), "non-livré")
    lots = _lignes_uniques(donnees.get("livraisons"), "bl", "BL")
    dettes = _lignes_uniques(donnees.get("dettes"), "piece", "dette")
    couvertures = _lignes_uniques(donnees.get("couvertures"), "piece", "couverture")
    if {r["piece"] for r in dettes} & {r["piece"] for r in couvertures}:
        raise ValueError("Une même pièce ne peut être à la fois dette et couverture")

    anomalies = {str(x) for x in donnees.get("anomalies") or [] if x}
    somme_dettes = sum((r["montant"] for r in dettes), ZERO)
    somme_couvertures = sum((r["montant"] for r in couvertures), ZERO)
    valeur_lots = sum((r["montant"] for r in lots), ZERO)
    connus, capacites, dates, types = {}, {}, {}, {}
    for lot in lots:
        bl, jour = lot["bl"], _jour(lot.get("jour"))
        connus[bl] = lot
        dates[bl] = jour
        if jour is None:
            types[bl] = "inconnu"
            if lot["montant"]:
                anomalies.add(f"BL {bl} : date de livraison absente ou invalide")
        else:
            types[bl] = "futur" if jour > today else "livre"
            capacites[bl] = lot["montant"]
    # None désigne la partie de commande sans livraison, jamais un BL fictif.
    capacites[None] = non_livre
    types[None] = "non_livre"
    dates[None] = None

    def ordre(bl):
        return (0 if types[bl] == "livre" else 1, dates[bl] or date.max, bl or "")

    ordre_lots = sorted((bl for bl in capacites if bl is not None), key=ordre)
    livres = [bl for bl in ordre_lots if types[bl] == "livre" and capacites[bl] > 0]
    futurs = [bl for bl in ordre_lots if types[bl] == "futur" and capacites[bl] > 0]
    date_inconnue = any(types[r["bl"]] == "inconnu" and r["montant"] > 0 for r in lots)
    rapprochement_valeur = abs(total - valeur_lots - non_livre) <= MILLIEME
    rapprochement_solde = abs(total - somme_couvertures - somme_dettes) <= MILLIEME
    fifo = bool(donnees.get("fifo_fiable", True)) and rapprochement_valeur and rapprochement_solde and not date_inconnue
    if not rapprochement_valeur:
        anomalies.add("Valeur des livraisons et du non-livré différente du total commercial")
    if not rapprochement_solde:
        anomalies.add("Couvertures et dette nette non rapprochées du total commercial")
    if not donnees.get("fifo_fiable", True):
        anomalies.add("Sources insuffisantes pour une répartition FIFO fiable")

    simple = bool(donnees.get("complet")) and len(livres) == 1 and not futurs and not date_inconnue and non_livre <= MILLIEME
    aucune_livraison = (bool(donnees.get("fifo_fiable", True)) and not livres and not futurs
                       and not date_inconnue and valeur_lots == 0 and rapprochement_valeur)
    affectations, a_rapprocher, en_attente = [], ZERO, []

    def affecter(dette, bl, montant, methode):
        montant = min(montant, capacites[bl])
        if montant <= 0:
            return ZERO
        capacites[bl] -= montant
        affectations.append({"bl": bl, "jour": dates[bl], "montant": montant,
                             "piece": dette["piece"], "jour_dette": dette.get("jour"), "nature": dette.get("nature") or "Dettes",
                             "methode": methode, "preuve": dette.get("preuve") or ""})
        return montant

    def cibles_valides(ligne):
        return all(bl in capacites and bl is not None for bl in ligne["cibles"])

    # Réserver d'abord les soldes explicitement rattachés, puis l'inférence sûre
    # d'une commande intégralement livrée avec un seul BL.
    for dette in dettes:
        montant, cibles = dette["montant"], dette["cibles"]
        if montant <= 0:
            continue
        if cibles and not cibles_valides(dette):
            a_rapprocher += montant
            anomalies.add(f"Dette {dette['piece']} : référence BL absente ou non datée")
            continue
        if len(cibles) == 1:
            bl = cibles[0]
            if types[bl] == "futur" and not fifo:
                a_rapprocher += montant
                anomalies.add(f"Dette {dette['piece']} : livraison future non rapprochée")
                continue
            preuve = str(dette.get("preuve") or "").strip().casefold()
            methode = "facture_bl" if preuve.startswith("facture") else "reference_bl"
            reste = montant - affecter(dette, bl, montant, methode)
            if reste:
                a_rapprocher += reste
                anomalies.add(f"Dette {dette['piece']} : {reste:.3f} dépasse la valeur disponible du BL {bl}")
        else:
            en_attente.append(dette)

    # Un rattachement unique prouvé ne doit pas être consommé par l'inférence
    # d'une autre pièce générique, quel que soit l'ordre d'entrée des pièces.
    restantes = []
    for dette in en_attente:
        if not dette["cibles"] and simple:
            bl = livres[0]
            reste = dette["montant"] - affecter(dette, bl, dette["montant"], "bl_unique")
            if reste:
                a_rapprocher += reste
                anomalies.add(f"Dette {dette['piece']} : {reste:.3f} dépasse la valeur du BL unique")
        else:
            restantes.append(dette)

    def consommer_couverture(couverture, cibles, conflit=False):
        """Un paiement précis contradictoire rend la portion de dette ambiguë."""
        nonlocal a_rapprocher
        restant = couverture["montant"]
        for bl in cibles:
            pris = min(restant, capacites[bl])
            capacites[bl] -= pris
            restant -= pris
            if not restant:
                return ZERO
        if restant and conflit:
            for ligne in sorted(affectations, key=lambda x: (ordre(x["bl"]), x["piece"])):
                bl = ligne["bl"]
                if bl not in cibles or ligne["montant"] <= 0:
                    continue
                retire = min(restant, ligne["montant"])
                ligne["montant"] -= retire
                restant -= retire
                a_rapprocher += retire
                anomalies.add(f"BL {bl} : conflit entre couverture {couverture['piece']} et dette {ligne['piece']}")
                # La capacité libérée par la dette est aussitôt consommée par
                # la couverture ; elle ne revient pas aux autres dettes.
                if not restant:
                    return ZERO
        return restant

    # Les couvertures à BL unique peuvent révéler une contradiction même si
    # l'historique de la commande ne permet pas une répartition générale.
    couverture_impossible = False
    uniques = [x for x in couvertures if len(x["cibles"]) == 1]
    autres_ciblees = [x for x in couvertures if len(x["cibles"]) > 1]
    libres = [x for x in couvertures if not x["cibles"]]
    for couverture in uniques:
        if not cibles_valides(couverture):
            couverture_impossible = True
            anomalies.add(f"Couverture {couverture['piece']} : référence BL absente ou non datée")
            continue
        cible = couverture["cibles"][0]
        if types[cible] == "futur" and not fifo:
            couverture_impossible = True
            continue
        reste = consommer_couverture(couverture, [cible], conflit=True)
        if reste:
            couverture_impossible = True
            anomalies.add(f"Couverture {couverture['piece']} : {reste:.3f} hors valeur du BL ciblé")

    if fifo and not couverture_impossible:
        for couverture in autres_ciblees + libres:
            if couverture["cibles"] and not cibles_valides(couverture):
                couverture_impossible = True
                anomalies.add(f"Couverture {couverture['piece']} : référence BL absente ou non datée")
                break
            cibles = sorted(couverture["cibles"], key=ordre) if couverture["cibles"] else ordre_lots + [None]
            reste = consommer_couverture(couverture, cibles, conflit=bool(couverture["cibles"]))
            if reste > MILLIEME:
                couverture_impossible = True
                anomalies.add(f"Couverture {couverture['piece']} : montant impossible à affecter dans son périmètre")
                break

    # Les dettes résiduelles occupent les lots que les couvertures n'ont pas
    # couverts. C'est l'imputation FIFO des paiements, pas le rajeunissement de
    # toute la dette au jour du dernier paiement.
    for dette in restantes:
        montant = dette["montant"]
        if fifo and not couverture_impossible:
            cibles = sorted(dette["cibles"], key=ordre) if dette["cibles"] else ordre_lots + [None]
            for bl in cibles:
                montant -= affecter(dette, bl, montant, "fifo")
                if not montant:
                    break
        elif aucune_livraison and not dette["cibles"]:
            montant -= affecter(dette, None, montant, "non_livre")
        if montant:
            a_rapprocher += montant
            anomalies.add(f"Dette {dette['piece']} : {montant:.3f} sans affectation fiable à une livraison")

    livree = sum((x["montant"] for x in affectations if types[x["bl"]] == "livre"), ZERO)
    non_livree = sum((x["montant"] for x in affectations if types[x["bl"]] != "livre"), ZERO)
    assert somme_dettes == livree + non_livree + a_rapprocher, "Ventilation non conservatrice"
    lignes = []
    for ligne in sorted(affectations, key=lambda x: (ordre(x["bl"]), x["piece"], x["methode"])):
        if ligne["montant"] > 0 and types[ligne["bl"]] == "livre":
            lignes.append(dict(ligne, jour=str(ligne["jour"]), montant=float(ligne["montant"])))
    resultat = {"commande": donnees.get("commande"), "client": donnees.get("client"),
                "total": float(somme_dettes), "livree": float(livree), "non_livree": float(non_livree),
                "a_rapprocher": float(a_rapprocher), "livraisons": lignes, "anomalies": sorted(anomalies)}
    # Une commande entièrement livrée et rapprochée TTC peut porter un reliquat
    # certain même si les règlements ne désignent pas un BL précis. Ce montant
    # reste sur sa commande source impayée, sans créer de date ni déplacer de paiement.
    from customization_app.rapprochement_commandes import affecter_reliquat
    rattachement = affecter_reliquat(donnees, resultat, today)
    reconnu = _montant(rattachement["montant"], "reliquat affecté à la commande")
    assert ZERO <= reconnu <= a_rapprocher
    resultat.update(livree=float(livree + reconnu), a_rapprocher=float(a_rapprocher - reconnu),
                    livree_non_datee=float(reconnu), affectations_commandes=rattachement["affectations"])
    assert somme_dettes == sum((_montant(resultat[k], k) for k in ("livree", "non_livree", "a_rapprocher")), ZERO)
    from customization_app.rapprochement_montants import expliquer_rapprochement
    resultat["rapprochement"] = expliquer_rapprochement(donnees, resultat)
    return resultat
