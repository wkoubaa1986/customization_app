"""Retours par commande. Le BL protège le stock, son avoir protège le règlement.

Le suivi et l’aperçu lisent les mêmes montants, y compris les paiements passés sur
une facture mensuelle. Le règlement est réalisé par reglement_retour. Les anciens
avoirs partiels restent déductibles et les avoirs libres sont signalés au bureau.

Vente payée par un chèque ou une traite pas encore encaissé (Wassim, 31/12/2026) : les dettes du
client diminuent tout de suite, l’avoir attend l’encaissement. Ce reste est montré dans le suivi et
redevient « À régler » de lui-même quand la pièce arrive en banque.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt

CHAMP = "custom_bl_retour"
PREFIXE_COMMANDE = "Avoir de retour · commande "
PREFIXE_IMPUTATION = "Règlement du retour · commande "
TOLERANCE = 0.0005
COMPTE_PERTE = "Perte de non paiement - A&S"
# Le rappel sur la commande (« retour sans avoir ») ne remonte pas avant le module : les retours
# d'avant ont été soldés à la main, sans lien, et un rappel inviterait à créer l'avoir deux fois.
RAPPEL_DEPUIS = "2026-12-29"
ATTEND = "Attend l’encaissement"


# ───────────────────────────── Décisions pures ─────────────────────────────
# Appelables sans site (tests unitaires) : pas de `_()`, pas de `flt(x, 3)`.

def _millimes(valeur):
    return round(float(valeur or 0) + 0.0, 3)


def lignes_de_la_commande(lignes, sales_order, commandes_origine=()):
    """Les lignes d'un BL de retour qui reviennent à cette commande.

    Une ligne porte en général sa commande. Une ligne SANS commande compte pour celle-ci seulement
    si le retour ne concerne qu'elle : toutes ses lignes rattachées la désignent, ou bien aucune
    n'est rattachée et le BL rendu n'a livré que cette commande (`commandes_origine`).
    """
    nommees = {l.get("against_sales_order") for l in lignes if l.get("against_sales_order")}
    if nommees:
        seule = nommees == {sales_order}
    else:
        seule = set(commandes_origine or ()) == {sales_order}
    return [l for l in lignes
            if l.get("against_sales_order") == sales_order
            or (seule and not l.get("against_sales_order"))], seule


def prix_vente(tarif, facteur, facteur_vente):
    return flt(tarif) * (flt(facteur) or 1) / (flt(facteur_vente) or 1)


def valeur_du_retour(lignes, sales_order, total, grand_total, commandes_origine=()):
    """-> {rendu, plafond} : ce que valent les articles rendus pour cette commande, et le plus
    qu'un avoir puisse atteindre (le TTC du BL, timbre compris, quand le retour est tout à elle)."""
    miennes, seule = lignes_de_la_commande(lignes, sales_order, commandes_origine)
    rendu = _millimes(sum(abs(float(l.get("amount") or 0)) for l in miennes))
    # Un BL peut avoir été livré moins cher que la commande. Son plafond historique
    # continue à s’appliquer même si la proposition repart du tarif de la commande.
    montant_bl = _millimes(sum(abs(flt(l.get("montant_bl", l.get("amount")))) for l in miennes))
    supplement = max(abs(float(grand_total or 0)) - abs(float(total or 0)), 0.0) if seule else 0.0
    return {"rendu": rendu, "plafond": _millimes(montant_bl + supplement) if rendu > 0 else 0.0}


def reste_et_proposition(rendu, plafond, deja, *, ttc=None, recu=0, cumul_rendu=None, dette=0):
    """Plafond restant et part payée de ce retour. Le cumul va jusqu'à lui, dans l'ordre des BL.

    Ainsi, sur deux retours de 100 avec 150 impayés, le premier réduit la dette de 100 et le
    second de 50. Seul le second propose 50 d'avoir. Un avoir partiel ne recrée pas de dette.
    Sans contexte de commande, conserver le calcul de la valeur résiduelle des articles.

    `dette` : ce que le client doit encore sur la commande (« Dette non payée »). « À diminuer » est
    ce qui dépasse le TTC conservé : une vente entièrement à crédit en a donc une aussi, et elle
    disparaît d'elle-même quand le bureau a corrigé la dette.
    """
    resultat = {"reste": _millimes(max(plafond - deja, 0.0))}
    part = rendu
    if ttc is not None:
        if cumul_rendu is None:
            cumul_rendu = rendu
        part = _millimes(min(rendu, max(0, recu - (ttc - cumul_rendu)))) if recu > 0 else 0

        def en_trop(cumul):
            conserve = ttc - cumul
            return max(0, recu + dette - conserve) - max(0, recu - conserve)

        de_ce_retour = en_trop(cumul_rendu) - en_trop(cumul_rendu - rendu)
        resultat["dette"] = _millimes(max(0, min(de_ce_retour, rendu - max(part, deja))))
    resultat["propose"] = _millimes(max(0, part - deja))
    return resultat


def erreur_avoir(retour, montant):
    """Pourquoi cet avoir ne peut pas être créé pour ce retour ; None si tout va bien."""
    if not retour:
        return ("Ce bon de livraison n'est pas un retour validé de cette commande : "
                "l'avoir ne peut pas lui être lié.")
    if retour["reste"] <= TOLERANCE:
        return ("Le retour %s a déjà donné tout son avoir (%s sur %s)."
                % (retour["name"], montant_lisible(retour["deja"]), montant_lisible(retour["plafond"])))
    if montant - retour["reste"] > TOLERANCE:
        return ("L'avoir demandé (%s) dépasse ce qui reste à rendre pour le retour %s : %s%s."
                % (montant_lisible(montant), retour["name"], montant_lisible(retour["reste"]),
                   (" (déjà %s d'avoir)" % montant_lisible(retour["deja"])) if retour["deja"] > 0 else ""))
    return None


def montant_lisible(valeur):
    """1234.5 -> « 1 234,500 »."""
    entier, _sep, decimales = ("%.3f" % _millimes(valeur)).partition(".")
    signe, entier = ("-", entier[1:]) if entier.startswith("-") else ("", entier)
    groupes = []
    while entier:
        groupes.insert(0, entier[-3:])
        entier = entier[:-3]
    return "%s%s,%s" % (signe, " ".join(groupes), decimales)


def resume_articles(lignes, maximum=4):
    """« 2 × Acc020-A, 1 × Filtre » — ce qui est rendu, en une ligne."""
    morceaux = []
    for l in lignes:
        qte = abs(float(l.get("qty") or 0))
        nom = (l.get("item_name") or l.get("item_code") or "").strip()
        if qte and nom:
            morceaux.append("%s × %s" % (("%g" % qte), nom))
    suite = len(morceaux) - maximum
    return ", ".join(morceaux[:maximum]) + ((" … (+%d)" % suite) if suite > 0 else "")


# ─────────────────────────────── Lecture ───────────────────────────────────

def champ_pose():
    """Le champ de lien existe-t-il ? Entre le déploiement et la migration, non : le module se tait."""
    return bool(frappe.db.has_column("Journal Entry", CHAMP))


def _avoirs_lies(noms_bl, verrou):
    """Les avoirs validés par BL et client. Lecture courante après l'attente du verrou."""
    lies = defaultdict(list)
    if not noms_bl or not champ_pose():
        return lies
    from customization_app.dette_reglement_retour import lire_trace
    lignes = frappe.db.sql(f"""
        SELECT je.{CHAMP} AS bl, je.name AS journal_entry, je.posting_date AS date,
               a.party AS client, a.user_remark, a.credit_in_account_currency AS montant,
               (SELECT d.user_remark FROM `tabJournal Entry Account` d WHERE d.parent=je.name
                AND d.debit_in_account_currency>0 ORDER BY d.idx LIMIT 1) AS trace
        FROM `tabJournal Entry` je JOIN `tabJournal Entry Account` a ON a.parent = je.name
        WHERE je.docstatus = 1 AND je.{CHAMP} IN %s
          AND a.party_type = 'Customer' AND a.credit_in_account_currency > 0
        ORDER BY je.posting_date, je.name
        {"FOR UPDATE" if verrou else ""}
    """, (tuple(noms_bl),), as_dict=True)
    for l in lignes:
        marque = l.user_remark or ""
        commande = marque.removeprefix(PREFIXE_COMMANDE) if marque.startswith(PREFIXE_COMMANDE) else None
        entree = dict(journal_entry=l.journal_entry, date=str(l.date), montant=_millimes(l.montant), commande=commande)
        trace = lire_trace(l.trace)
        if trace and l.journal_entry in trace["parts"]:
            part = trace["parts"][l.journal_entry]
            entree.update(dette_diminuee=part["dette"], cible=part.get("cible"))
        lies[l.bl, l.client].append(entree)
    return lies


def _avoirs_libres(clients):
    """Les avoirs des clients rattachés à AUCUN retour (dont tous ceux d'avant le module)."""
    from customization_app.avoir_client import DEFAULT_DEBIT_ACCOUNT, RECEIVABLE_ACCOUNT
    condition = "AND (je.{0} IS NULL OR je.{0} = '')".format(CHAMP) if champ_pose() else ""
    libres = defaultdict(list)
    for a in frappe.db.sql("""
        SELECT je.name AS journal_entry, je.posting_date AS date, jea.party AS client,
               jea.credit_in_account_currency AS montant
        FROM `tabJournal Entry` je
        JOIN `tabJournal Entry Account` jea ON jea.parent = je.name
        WHERE je.docstatus = 1 AND jea.party_type = 'Customer' AND jea.party IN %s
          AND jea.account = %s AND jea.credit_in_account_currency > 0
          AND (jea.reference_name IS NULL OR jea.reference_name = '')
          AND EXISTS (SELECT 1 FROM `tabJournal Entry Account` j2
                      WHERE j2.parent = je.name AND j2.account = %s)
          {condition}
        ORDER BY je.posting_date, je.name
    """.format(condition=condition), (tuple(clients), RECEIVABLE_ACCOUNT, DEFAULT_DEBIT_ACCOUNT), as_dict=True):
        libres[a.client].append(dict(journal_entry=a.journal_entry, date=str(a.date), montant=_millimes(a.montant)))
    return libres


def _impayes_regularises(pieces, fin):
    """Le chèque impayé reste sur sa pièce d’origine : c’est un transfert qui dit que le client l’a remplacé.
    -> {pièce: [(part réglée, compte)]}"""
    from customization_app.caisse_impayes import IMPAYES
    regles = defaultdict(list)
    if pieces:
        for t in frappe.db.sql("""
            SELECT COALESCE(NULLIF(custom_impaye_origine, ''), reference_no) AS origine, paid_to, paid_amount
            FROM `tabPayment Entry` WHERE docstatus=1 AND payment_type='Internal Transfer' AND paid_from=%s
              AND COALESCE(NULLIF(custom_impaye_origine, ''), reference_no) IN %s
        """ + fin, (IMPAYES, tuple(pieces)), as_dict=True):
            if t.paid_to != COMPTE_PERTE and flt(pieces[t.origine]) > 0:
                regles[t.origine].append((flt(t.paid_amount) / flt(pieces[t.origine]), t.paid_to))
    return regles


def _commandes(noms, verrou=False):
    """Lecture commune au suivi et à l’aperçu, par lots quel que soit le nombre de retours.

    Les pièces de la facture du mois ne sont lues qu’une fois, même si dix lignes de facture
    visent les mêmes commandes. Ne jamais donner le reçu de toute la facture à chaque commande.
    """
    from customization_app import avoir_client as AC, badges_client, perte_dette, relance_retenue
    from customization_app.caisse_impayes import IMPAYES
    from customization_app.livraison_aramex import COMPTE_ARAMEX
    from customization_app.politique_paiement import PORTEFEUILLES

    if not noms:
        return {}
    fin = " FOR UPDATE" if verrou else ""
    commandes = {c.name: c for c in frappe.db.sql("""
        SELECT name, customer, company, grand_total, custom_retour_colis, per_billed
        FROM `tabSales Order` WHERE docstatus=1 AND name IN %s
    """ + fin, (tuple(noms),), as_dict=True)}
    if not commandes:
        return {}
    clients = tuple({c.customer for c in commandes.values()})
    retenues = {(client, d["piece_doctype"], d["piece"])
                for client, pieces in relance_retenue.detecter(clients).items() for d in pieces}
    factures = defaultdict(dict)
    for f in frappe.db.sql("""
        SELECT i.sales_order, f.name, f.custom_numero_facture AS numero, f.grand_total, i.amount
        FROM `tabSales Invoice Item` i JOIN `tabSales Invoice` f ON f.name=i.parent
        JOIN `tabSales Order` so ON so.name=i.sales_order AND so.customer=f.customer AND so.company=f.company
        WHERE i.sales_order IN %s AND f.docstatus=1 AND f.is_return=0 ORDER BY f.name
    """ + fin, (tuple(commandes),), as_dict=True):
        info = factures[f.sales_order].setdefault(f.name, dict(
            numero=f.numero, ttc=flt(f.grand_total), part=0))
        info["part"] += flt(f.amount)

    docs = tuple(set(commandes) | {f for fs in factures.values() for f in fs})
    params = dict(clients=clients, docs=docs, dette=AC.MODE_DETTE, compte=perte_dette.COMPTE_DETTE,
                  avoir=AC.MODE_AVOIR, prefixe=PREFIXE_COMMANDE + "%")
    pieces = frappe.db.sql("""
        SELECT pe.party, pe.company, pe.name AS piece, pe.posting_date AS date, pe.modified,
               pe.mode_of_payment, pe.paid_to, pe.paid_amount, pe.custom_source_sales_order AS source,
               pe.reference_no, (SELECT so.name FROM `tabSales Order` so
                   WHERE so.name=COALESCE(NULLIF(pe.custom_source_sales_order, ''), pe.reference_no)) AS origine,
               r.reference_doctype AS type, r.reference_name AS document,
               r.allocated_amount AS montant
        FROM `tabPayment Entry` pe LEFT JOIN `tabPayment Entry Reference` r ON r.parent=pe.name
        WHERE pe.party IN %(clients)s AND pe.docstatus=1 AND pe.payment_type='Receive' AND pe.party_type='Customer'
          AND (r.reference_name IN %(docs)s OR (pe.mode_of_payment=%(dette)s AND pe.paid_to=%(compte)s))
        ORDER BY pe.posting_date, pe.name, r.idx, r.name
    """ + fin, params, as_dict=True)
    # `couverts` : le reçu, plus les chèques et traites que nous tenons sans les avoir encore encaissés.
    recus, couverts, aramex, dus = (defaultdict(float) for _i in range(4))

    def verser(cle, origine, montant, encaisse=True):
        for sommes in (recus, couverts) if encaisse else (couverts,):
            sommes[cle] += montant
            sommes[cle, origine] += montant

    regularises = _impayes_regularises({p.piece: p.paid_amount for p in pieces if p.paid_to == IMPAYES}, fin)
    dettes, non_affectees = defaultdict(dict), set()
    for p in pieces:
        cle = p.party, p.company, p.document
        montant = _millimes(p.montant)
        if p.type not in relance_retenue.PIECES or not p.document:
            if p.mode_of_payment == AC.MODE_DETTE and p.paid_to == perte_dette.COMPTE_DETTE and flt(p.paid_amount) > 0:
                non_affectees.add((p.party, p.company))
            continue
        if p.paid_to == COMPTE_ARAMEX:
            aramex[cle] += montant
        elif p.mode_of_payment == AC.MODE_DETTE:
            if (p.paid_to != perte_dette.COMPTE_DETTE or montant <= 0
                    or (p.party, p.type, p.document) in retenues):
                continue
            dus[cle] += montant
            # Dix références sur la même facture forment une seule diminution. Une pièce
            # partagée entre plusieurs factures garde une part par destination.
            ligne = dettes[p.party, p.company].setdefault((p.piece, p.type, p.document), dict(
                piece=p.piece, document=p.document, type=p.type, origine=p.origine, date=str(p.date), avant=0,
                version=str(p.modified), total=_millimes(p.paid_amount)))
            ligne["avant"] = _millimes(ligne["avant"] + montant)
        elif (p.mode_of_payment != perte_dette.MODE_PERTE and p.paid_to != COMPTE_PERTE
              and p.paid_to != perte_dette.COMPTE_DETTE and not (
                  p.mode_of_payment in ("Chèque", "Traite bancaire LC")
                  and p.paid_to not in (AC.COMPTE_PAR_DEFAUT, "BIAT - A&S"))):
            verser(cle, p.source or p.reference_no, montant)
        elif p.paid_to in PORTEFEUILLES:
            verser(cle, p.source or p.reference_no, montant, encaisse=False)
        elif p.paid_to == IMPAYES:
            for part, compte in regularises[p.piece]:
                verser(cle, p.source or p.reference_no, montant * part, encaisse=compte not in PORTEFEUILLES)

    emis, imputations = defaultdict(dict), defaultdict(float)
    for j in frappe.db.sql("""
        SELECT a.party, je.company, je.name, je.mode_of_payment, a.user_remark, a.reference_name,
               a.credit_in_account_currency AS montant, je.custom_source_sales_order AS source
        FROM `tabJournal Entry Account` a JOIN `tabJournal Entry` je ON je.name=a.parent
        WHERE je.docstatus=1 AND a.party_type='Customer' AND a.party IN %(clients)s
          AND a.credit_in_account_currency>0 AND ((je.mode_of_payment=%(avoir)s
            AND a.reference_type IN ('Sales Order', 'Sales Invoice') AND a.reference_name IN %(docs)s)
            OR a.user_remark LIKE %(prefixe)s)
    """ + fin, params, as_dict=True):
        if (j.user_remark or "").startswith(PREFIXE_COMMANDE):
            emis[j.party, j.company, j.user_remark[len(PREFIXE_COMMANDE):]][j.name] = _millimes(j.montant)
        else:
            cle = j.party, j.company, j.reference_name
            if (j.user_remark or "").startswith(PREFIXE_IMPUTATION):
                origine = j.user_remark[len(PREFIXE_IMPUTATION):]
                # L’utilisation sur la vente d’origine remplace sa dette sans
                # augmenter ce que le client a réellement versé.
                imputations[j.party, j.company, origine] += flt(j.montant)
                continue
            verser(cle, j.source, flt(j.montant))

    comptoir = badges_client.clients_de_passage()
    for c in commandes.values():
        fs = factures[c.name]
        c.factures = [dict(name=nom, numero=f["numero"]) for nom, f in fs.items()]
        c.facturee = bool(fs or flt(c.per_billed) > 0)
        cle = c.customer, c.company, c.name

        def part_de_la_vente(sommes):
            paye = sommes[cle]
            for nom, f in fs.items():
                ref = c.customer, c.company, nom
                # Sans commande d’origine, seule la part qui dépasse le reste de la facture est certaine.
                part = min(f["ttc"], max(0, f["part"]))
                paye += min(part, max(sommes[ref, c.name], sommes[ref] - (f["ttc"] - part), 0))
            return paye

        c.recu = _millimes(part_de_la_vente(recus))
        c.en_main = _millimes(part_de_la_vente(couverts) - c.recu)
        c.emis = emis[cle]
        c.compense = _millimes(imputations[cle])
        c.dettes = list(dettes[c.customer, c.company].values())
        c.non_affectee = c.customer not in comptoir and (c.customer, c.company) in non_affectees
        if c.customer in comptoir:
            # Compte partagé : une facture du mois y réunit des personnes différentes.
            c.dettes = [d for d in c.dettes if c.name in (d["document"], d["origine"])]
        c.dette = _millimes(sum(dus[c.customer, c.company, n] for n in [c.name, *fs]))
        c.aramex = _millimes(sum(aramex[c.customer, c.company, n] for n in [c.name, *fs]))
    return commandes


def disponible(c, encaisse=True):
    """Les utilisations sur cette vente remplacent la dette à montant constant. En déduire
    les règlements déjà émis (y compris les gestes sans BL), pour ne jamais les rendre deux fois.
    `encaisse=False` : en comptant aussi les chèques et traites pas encore encaissés."""
    if not c:
        return 0.0
    couverture = flt(c.recu) + flt(c.dette) + flt(c.get("compense")) + (0 if encaisse else flt(c.get("en_main")))
    return max(0.0, _millimes(min(flt(c.grand_total), couverture) - sum((c.get("emis") or {}).values())))


def reglable(c, valeur):
    """Ce qui se règle tout de suite sur cette valeur. Une dette du client diminue toujours ; un avoir
    demande de l’argent encaissé. Le reste attend le chèque ou la traite."""
    if not flt(c.get("en_main")):
        return valeur
    return min(valeur, max(_millimes(sum(d["avant"] for d in c.get("dettes") or [])), disponible(c)))


def raison_sans_valeur(c):
    if c.custom_retour_colis:
        return "Colis refusé"
    if c.get("aramex"):
        return "Paiement attendu d’Aramex"
    if c.get("emis"):
        return "Vente déjà réglée par un avoir"
    if c.get("en_main"):
        return "Payée par un chèque ou une traite pas encore encaissé"
    return "Commande non payée"


def _etat(r):
    if r["date"] < RAPPEL_DEPUIS and not r["avoirs"]:
        return "Avant le suivi"
    if r["a_regler"] > 0:
        return "À régler"
    if r["attend"] > 0:
        return ATTEND
    if r["avoirs"] and not r["non_solde"]:
        return "Réglé"
    return "Rien à rendre"


def _bilan(b, lignes, origines, commande, cumul, lies, libres):
    """Une part de BL par commande, sans attribuer une ligne ambiguë à deux ventes."""
    nom = commande.name if commande else None
    if commande:
        lignes_part, _ = lignes_de_la_commande(lignes, nom, origines)
        valeur = valeur_du_retour(lignes, nom, b.total, b.grand_total, origines)
    else:
        lignes_part = lignes
        valeur = dict(rendu=_millimes(sum(abs(flt(l.amount)) for l in lignes)), plafond=0)
    rendu, plafond = valeur["rendu"], valeur["plafond"]
    avoirs = [a for a in lies if not a["commande"] or a["commande"] == nom]
    deja = _millimes(sum(a["montant"] for a in avoirs))
    recu = commande.recu if commande else 0
    dette = flt(commande.get("dette")) if commande else 0
    facturee = bool(commande and commande.facturee)
    raison = ""
    if b.custom_echange_de or not rendu:
        raison = "Reprise d’échange" if b.custom_echange_de else "Articles sans valeur"
    elif not commande:
        raison = "Sans commande unique"
    elif not disponible(commande, encaisse=False) and not avoirs:
        raison = raison_sans_valeur(commande)
    date = str(b.posting_date)
    r = dict(name=b.name, date=date, bl_rendu=b.return_against, client=b.customer_name or b.customer,
             commande=nom, rendu=rendu, plafond=plafond, deja=deja, paye=recu, facturee=facturee,
             articles=resume_articles(lignes_part, maximum=len(lignes_part)), avoirs=avoirs, raison=raison,
             libres=[] if avoirs else [a for a in libres if a["date"] >= date])
    # Le montant choisi dans le nouveau circuit solde le BL, même si le bureau l’a baissé. `cible` est ce
    # montant, règlements précédents compris : la part qui attendait le chèque reste due, et annuler l’un
    # des deux règlements ne fait pas oublier l’autre.
    cibles = [deja if a.get("cible") is None else a["cible"] for a in avoirs if "dette_diminuee" in a]
    voulu = max(0, _millimes((min(cibles) if cibles else rendu) - deja))
    restant = max(0, _millimes(disponible(commande, encaisse=False) - cumul))
    maximum = 0 if raison else min(restant, voulu if cibles else max(0, _millimes(plafond - deja)))
    valeur = min(maximum, voulu)
    a_regler = _millimes(reglable(commande, cumul + valeur) - reglable(commande, cumul)) if valeur else 0
    diminuee = _millimes(sum(a.get("dette_diminuee", 0) for a in avoirs))
    r.update(reste=maximum, a_regler=a_regler, attend=_millimes(valeur - a_regler), dette_diminuee=diminuee,
             avoir=_millimes(deja - diminuee), non_solde=bool(cibles and voulu),
             factures=commande.get("factures") or [] if commande else [])
    r["etat"] = _etat(r)
    if r["etat"] == "Rien à rendre" and not raison:
        r["raison"] = ("Chèque ou traite non encaissé : le reste sera dû quand le client aura payé." if r["non_solde"]
                       else "La somme de cette vente est déjà affectée aux autres retours.")
    if r["etat"] == "Avant le suivi":
        r["a_regler"] = r["attend"] = r["reste"] = 0.0
    # Compatibilité avec les lecteurs du n° 175.
    r["dette"] = min(r["a_regler"], max(0, _millimes(dette - cumul)))
    r["propose"] = _millimes(r["a_regler"] - r["dette"])
    return r


def _dossiers(bls, commandes, lignes, origines, lies, libres):
    cumul = defaultdict(float)
    resultat = []
    for b in bls:  # du plus ancien au plus récent, y compris les BL précédant la période affichée
        items = lignes[b.name]
        origine = origines[b.return_against]
        noms = {l.against_sales_order for l in items if l.against_sales_order}
        if not noms and len(origine) == 1:
            noms = origine
        parts = [commandes[n] for n in sorted(noms) if n in commandes and commandes[n].customer == b.customer]
        for c in parts or [None]:
            r = _bilan(b, items, origine, c, cumul[c.name] if c else 0,
                       lies[b.name, b.customer], libres[b.customer])
            if c:
                cumul[c.name] = _millimes(cumul[c.name] + r["a_regler"] + r["attend"])
            resultat.append(r)
    return resultat


def lire_retours(societe, so=None, verrou=False, commandes=None, *, client=None):
    """Même lecture groupée pour le stock, la commande et la fiche. Filtrer la période APRÈS les cumuls."""
    restriction = """
        AND EXISTS (
            SELECT 1 FROM `tabDelivery Note Item` i WHERE i.against_sales_order = %(so)s
              AND i.parent IN (dn.name, dn.return_against))
    """ if so else ""
    if so or client is not None:
        restriction += " AND dn.customer = %(client)s"
    bls = frappe.db.sql(f"""
        SELECT dn.name, dn.posting_date, dn.total, dn.grand_total, dn.return_against,
               dn.customer, dn.customer_name, dn.custom_echange_de
        FROM `tabDelivery Note` dn
        WHERE dn.company=%(societe)s AND dn.docstatus=1 AND dn.is_return=1 {restriction}
        ORDER BY dn.posting_date, dn.creation, dn.name
        {"FOR UPDATE" if verrou else ""}
    """, {"so": so.name if so else None, "client": so.customer if so else client, "societe": societe}, as_dict=True)
    if not bls and not so:
        return [], 0.0
    noms = tuple(b.name for b in bls)
    lignes, origines = defaultdict(list), defaultdict(set)
    if noms:
        for l in frappe.db.sql("""
                SELECT i.parent, i.against_sales_order, i.amount, i.amount AS montant_bl, i.qty, i.item_code, i.item_name,
                       s.rate AS tarif, i.conversion_factor AS facteur, s.conversion_factor AS facteur_vente
                FROM `tabDelivery Note Item` i LEFT JOIN `tabSales Order Item` s
                    ON s.name=i.so_detail AND s.parent=i.against_sales_order AND s.item_code=i.item_code
                WHERE i.parent IN %s ORDER BY i.parent, i.idx
            """ + (" FOR UPDATE" if verrou else ""), (noms,), as_dict=True):
            if l.tarif is not None:
                l.amount = _millimes(prix_vente(l.tarif, l.facteur, l.facteur_vente) * flt(l.qty))
            lignes[l.parent].append(l)
    rendus = tuple({b.return_against for b in bls if b.return_against})
    if rendus:
        for o in frappe.db.sql("""
                SELECT DISTINCT parent, against_sales_order FROM `tabDelivery Note Item`
                WHERE parent IN %s AND against_sales_order IS NOT NULL AND against_sales_order != ''
            """, (rendus,), as_dict=True):
            origines[o.parent].add(o.against_sales_order)
    commandes = commandes or _commandes({so.name} if so else (
        {l.against_sales_order for items in lignes.values() for l in items if l.against_sales_order}
        | {c for cs in origines.values() for c in cs}), verrou)
    paye = commandes[so.name].recu if so and so.name in commandes else 0.0
    if not bls:
        return [], paye
    # La fiche ne rapproche jamais un geste commercial d’un BL d’après sa seule date.
    libres = defaultdict(list) if client is not None else _avoirs_libres({b.customer for b in bls})
    liste = _dossiers(bls, commandes, lignes, origines, _avoirs_lies(noms, verrou), libres)
    if client is not None:
        for r in liste:
            if r["commande"]:
                r["ttc_commande"] = flt(commandes[r["commande"]].grand_total)
    if so:
        liste = [r for r in liste if r["commande"] == so.name and r["rendu"] > 0]
    return liste, paye


def retours(so, verrou=False):
    return lire_retours(so.company, so, verrou)[0]


@frappe.whitelist()
def retours_de_la_commande(sales_order):
    """Pour la fenêtre « Avoir > Retour ou avoir » et le rappel de la commande."""
    from customization_app.avoir_client import _commande, peut_creer_avoir
    from customization_app.retours_magasin import acces_retours
    from customization_app.stock_entrepots import _images
    so = _commande(sales_order, "read")
    liste, paye = lire_retours(so.company, so) if champ_pose() else ([], 0.0)
    bureau = peut_creer_avoir()
    return {
        "retours": liste, "paye": paye, "bureau": bureau, "recevoir": acces_retours(),
        # Compatibilité avec les lecteurs du n° 175, qui attendent une liste de noms.
        "factures": frappe.db.sql_list("""
            SELECT DISTINCT f.name FROM `tabSales Invoice Item` i JOIN `tabSales Invoice` f ON f.name=i.parent
            WHERE i.sales_order=%s AND f.docstatus=1 AND f.is_return=0 ORDER BY f.name""", so.name) if bureau else [],
        "images": _images(sorted({l.item_code for l in so.items})) if bureau else {},
        "rappels": [r["name"] for r in liste if r["etat"] == "À régler" and not r["libres"]],
    }


# ─────────────────────────────── Création ──────────────────────────────────

def verifier(so, bl_retour, montant, deja_vu=None, propose_vu=None):
    """Le retour auquel l'avoir va être lié, sous verrou ; refuse en clair sinon."""
    if not champ_pose():
        frappe.throw(_("Le lien entre un avoir et un BL de retour n'est pas encore installé sur ce site "
                       "(migration à passer). Créez l'avoir sans choisir de retour."))
    retour = next((r for r in retours(so, verrou=True) if r["name"] == bl_retour), None)
    erreur = erreur_avoir(retour, flt(montant))
    if not erreur and retour.get("attend") and flt(montant) > retour["a_regler"]:
        erreur = "Le chèque ou la traite de cette vente n’est pas encore encaissé : l’avoir attend."
    if erreur:
        frappe.throw(_(erreur), title=_("Avoir refusé"))
    for champ, vu in (("deja", deja_vu), ("propose", propose_vu)):
        if vu is not None and abs(retour[champ] - flt(vu)) > TOLERANCE:
            frappe.throw(_("Le montant a changé depuis votre lecture. Actualisez le retour avant de continuer."))
    return retour


def tracer(journal_entry, montant, so, retour, motif="", dette_diminuee=None, attend=0):
    """La commande (et le BL de retour s'il y en a un) dit quel avoir a été créé, et pour quoi."""
    lien_je = frappe.utils.get_link_to_form("Journal Entry", journal_entry)
    pieces = [("Sales Order", so.name)]
    if retour:
        pieces.append(("Delivery Note", retour["name"]))
        texte = _("Avoir {0} de {1} créé pour le retour {2} (commande {3}).").format(
            lien_je, montant_lisible(montant), frappe.utils.get_link_to_form("Delivery Note", retour["name"]),
            frappe.utils.get_link_to_form("Sales Order", so.name))
    else:
        texte = _("Avoir {0} de {1} créé. {2}").format(
            lien_je, montant_lisible(montant), frappe.utils.escape_html(motif))
    if dette_diminuee is not None:
        texte += _(" Dette diminuée de {0}. Avoir disponible sur ce règlement · {1}.").format(
            montant_lisible(dette_diminuee), montant_lisible(montant - dette_diminuee))
    if attend:
        texte += _(" Reste {0}, dû quand le chèque ou la traite sera encaissé.").format(montant_lisible(attend))
    for doctype, nom in pieces:
        try:
            frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": doctype,
                            "reference_name": nom, "content": texte}).insert(ignore_permissions=True)
        except Exception:               # la trace ne doit jamais faire échouer l'avoir
            frappe.log_error(frappe.get_traceback(), "Avoir de retour : commentaire non posé")


# ─────────────────────────────── Garde-fou ─────────────────────────────────

def before_cancel_bl(doc, method=None):
    """Un BL de retour qui a donné un avoir ne s'annule pas tant que l'avoir existe."""
    if not doc.get("is_return") or not champ_pose():
        return
    avoirs = frappe.db.sql(f"""
        SELECT name, total_credit FROM `tabJournal Entry` WHERE {CHAMP}=%s AND docstatus=1
        ORDER BY posting_date FOR UPDATE
    """, (doc.name,), as_dict=True)
    if not avoirs:
        return
    frappe.throw(
        _("Ce retour a été réglé au client : {0}. Annulez d'abord cette écriture (bouton « Annuler ce règlement » "
          "s'il y est, sinon Annuler) — sinon le client garderait un crédit pour une marchandise qu'il n'a pas "
          "rendue.").format(
            ", ".join("%s (%s)" % (frappe.utils.get_link_to_form("Journal Entry", a.name),
                                   montant_lisible(a.total_credit)) for a in avoirs)),
        title=_("Retour lié à un avoir"))
