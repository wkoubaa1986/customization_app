"""Calculs de clôture sur projections autorisées. Aucun accès au site dans ce module."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

VERSION = "cloture-1.0"
RUBRIQUES = ("anomalies", "numerotation", "ventes", "paiements", "mensuels", "factures",
             "charges", "justificatifs", "envois", "changements")
ZERO = Decimal(0)
PRO = frozenset(("Compte Pro", "Quincaillerie", "Technicien", "Pro Grand Rayon"))
EXCLUS = {"Livraison", "Main d'œuvre", "Main d’œuvre", "Echange", "Contrats de maintenance"}


def montant(x):
    if x is None or isinstance(x, bool):
        raise ValueError("montant absent")
    try:
        n = Decimal(str(x))
        if not n.is_finite() or abs(n) >= 10**14:
            raise ValueError("montant invalide")
        return n
    except InvalidOperation:
        raise ValueError("montant invalide") from None


def arr(x):
    return montant(x).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def dt(x):
    return str(arr(x))


def bornes(mois, au):
    if not isinstance(mois, str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", mois):
        raise ValueError("Mois attendu au format AAAA-MM.")
    debut = date.fromisoformat(mois + "-01")
    if debut >= au.replace(day=1) or mois < "2026-07":
        raise ValueError("Mois clos requis, depuis juillet 2026.")
    fin = (debut.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return debut.isoformat(), fin.isoformat()


def ref(nom):
    # Seules les séries documentaires, jamais les noms de tiers, fichiers ou libellés.
    return nom if isinstance(nom, str) and re.fullmatch(
        r"(?:[A-Za-z0-9]{1,14}[-_]){1,5}[0-9]{2,12}(?:-[0-9]+)?", nom) else "référence masquée"


class Rapport:
    def __init__(self, mois, au):
        self.mois = mois
        self.debut, self.fin = bornes(mois, au)
        self.lignes = {r: [] for r in RUBRIQUES}
        self.totaux = {}
        self.limites = ["Visibilité du compte MCP uniquement. Exhaustivité non certifiée.",
                        "Aucune preuve Gmail ou de réception par le comptable.",
                        "Diagnostic théorique sans fabrication de factures."]

    def ajouter(self, rubrique, **ligne):
        self.lignes[rubrique].append(ligne)

    def alerte(self, code, nom=None, **details):
        if nom:
            details["reference"] = ref(nom)
        self.ajouter("anomalies", code=code, **details)

    def resultat(self, rubrique=None, page=1, taille=25):
        anomalies = Counter(x["code"] for x in self.lignes["anomalies"])
        res = {"mois": self.mois, "debut": self.debut, "fin": self.fin,
               "decision": "BLOQUE" if anomalies else "A_VERIFIER",
               "effectifs": {k: len(v) for k, v in self.lignes.items()},
               "anomalies": dict(sorted(anomalies.items())), "limites": self.limites}
        if rubrique is None:
            res["synthese"] = self.totaux
        else:
            rows = self.lignes[rubrique]
            debut = (page - 1) * taille
            res.update(rubrique=rubrique, page=page, taille=taille,
                       total=len(rows), lignes=rows[debut:debut + taille],
                       suivante=page + 1 if debut + taille < len(rows) else None)
        return res


def numerotation(r, serie):
    """Série annuelle avec les réservations, y compris les brouillons hors mois."""
    vus, mois, avant, apres, brouillons = {}, [], [], [], set()
    for f in serie:
        jour = str(f["posting_date"])
        if jour[:4] != r.mois[:4] or f["docstatus"] not in (0, 1):
            continue
        num = str(f["custom_numero_facture"] or "").strip()
        if not re.fullmatch("[0-9]{1,15}", num) or int(num) < 1:
            r.alerte("numero_invalide", f["name"])
            continue
        n = int(num)
        if n in vus:
            r.alerte("doublon_annuel", f["name"], numero=n, autre=ref(vus[n]["name"]))
        vus[n] = f
        if f["docstatus"] == 0:
            brouillons.add(n)
            if jour <= r.fin:
                r.alerte("brouillon", f["name"], numero=n)
        elif jour < r.debut:
            avant.append(n)
        elif jour > r.fin:
            apres.append(n)
        else:
            mois.append(n)
    bas = max(avant, default=0)
    haut = max(mois + [bas, min(apres) - 1 if apres else 0])
    precedent, date_precedente, trous = 0, "", 0
    for n in sorted(vus):
        f = vus[n]
        jour = str(f["posting_date"])
        if precedent < haut and n > precedent + 1:
            fin = min(haut, n - 1)
            trous += fin - precedent
            r.ajouter("numerotation", type="trou", debut=precedent+1, fin=fin)
            r.alerte("trou_annuel", debut=precedent+1, fin=fin)
        precedent = n
        if n in brouillons or (n > bas and not r.debut <= jour <= r.fin):
            r.ajouter("numerotation", type="reservation", numero=n, date=jour,
                      brouillon=n in brouillons, reference=ref(f["name"]))
        if n in brouillons:
            if n <= haut:
                r.alerte("reservation_non_validee", f["name"], numero=n)
        else:
            if jour < date_precedente:
                r.alerte("inversion_dates", f["name"], numero=n)
            date_precedente = max(date_precedente, jour)
    if not mois:
        r.alerte("aucune_facture_numerotee")
    r.totaux["serie"] = dict(annee=r.mois[:4], dernier_avant=bas, premier=min(mois, default=None),
                             dernier=max(mois, default=None), premier_apres=min(apres, default=None),
                             trous=trous, brouillons=len(brouillons),
                             reserves=sum(x["type"] == "reservation" for x in r.lignes["numerotation"]))


def categorie(client, fiches):
    fiche = fiches.get(client)
    if not fiche or not fiche.get("customer_group") or not client or client.upper() == "PASSAGER":
        return "ambigu"
    flag = fiche.get("custom_generation_facture_mensuelle")
    pro = fiche["customer_group"] in PRO
    if flag == "Oui" and pro:
        return "mensuel"
    if flag == "Non" and not pro:
        return "ordinaire"
    return "ambigu"


def diagnostic(r, lignes, prix):
    base = ZERO
    for l in lignes:
        if l["item_group"] in EXCLUS or l["item_code"] == "F-km":
            continue
        tarifs = prix.get(l["item_code"], [])
        if len(tarifs) > 1 or (tarifs and (tarifs[0]["uom"] != l["uom"] or tarifs[0]["currency"] != "TND")):
            r.alerte("tarif_ambigu", l["parent"])
            return None
        valeur = montant(tarifs[0]["price_list_rate"]) if tarifs else montant(l["rate"]) * Decimal("0.6")
        if not l["item_group"] or valeur <= 0 or montant(l["qty"]) <= 0:
            r.alerte("ligne_inexploitable", l["parent"])
            return None
        base += arr(valeur * montant(l["qty"]))
    return base


def rapprochement(r, data, comptes, ventiler):
    """Affectations explicites. Une avance ou un lien ambigu retire la vente du calcul."""
    clients, commandes, factures = data["clients"], data["commandes"], data["factures"]
    pe_par_client, paiement_so, facture_so = set(), Counter(), Counter()
    pe_factures, hors_base, commandes_facture = Counter(), set(), defaultdict(set)
    liens, vendu, livre, facture = defaultdict(list), {}, Counter(), Counter()
    for so, lignes in data["articles"].items():
        for l in lignes:
            vendu[so, l["name"], l["item_code"]] = l
    for l in data["bons"]:
        so, bl = l["against_sales_order"], data["bl"][l["parent"]]
        k = so, l["so_detail"], l["item_code"]
        if (k not in vendu or bl["is_return"] or bl["customer"] != commandes[so]["customer"]
                or montant(l["qty"]) <= 0):
            r.alerte("ligne_livraison_ambigue", l["parent"])
            hors_base.add(so)
        else:
            livre[k] += montant(l["qty"])
    for k, article in vendu.items():
        if k[0] in data["cibles"] and livre[k] != montant(article["qty"]):
            r.alerte("quantite_non_livree_ou_hors_mois", k[0])
            hors_base.add(k[0])
    for it in data["lignes_facture"]:
        liens[it["parent"]].append(it)
        so = it["sales_order"]
        if so:
            commandes_facture[it["parent"]].add(so)
            hors_base.add(so)
    for it in data.get("liens_externes", []):
        if it["sales_order"]:
            commandes_facture[it["parent"]].add(it["sales_order"])
            hors_base.add(it["sales_order"])
    sommes = Counter()
    ventes_mensuelles_liees = set()
    for nom, pe in data["paiements"].items():
        client = pe["party"]
        cat = categorie(client, clients)
        mode = (pe["mode_of_payment"] or "").casefold()
        moyen = next((x for x in ("cheque", "virement", "traite", "carte", "banc")
                      if x in mode.replace("è", "e").replace("é", "e")), None)
        bancaire = pe["paid_to"] in comptes or bool(moyen)
        total, non_affecte = montant(pe["paid_amount"]), montant(pe["unallocated_amount"])
        dette = "dette" in mode or pe["paid_to"] == "Dettes - A&S"
        refs = data["references"].get(nom, [])
        affecte = ZERO
        avance = non_affecte
        liees = set()
        valide = (pe["payment_type"] == "Receive" and pe["paid_from_account_currency"] == "TND"
                  and pe["paid_to_account_currency"] == "TND" and bool(mode) and total > 0
                  and non_affecte >= 0 and not dette and cat != "ambigu")
        for a in refs:
            cible, type_doc = a["reference_name"], a["reference_doctype"]
            valeur = montant(a["allocated_amount"])
            affecte += valeur
            if type_doc == "Sales Order":
                liees.add(cible)
                avance += valeur
                doc = commandes.get(cible)
            elif type_doc == "Sales Invoice":
                liees.update(commandes_facture[cible])
                doc = factures.get(cible)
                if not doc and cible in data.get("autres", {}):
                    doc = data["autres"][cible]
                    r.alerte("paiement_facture_hors_mois", nom, facture=ref(cible))
                if not commandes_facture[cible]:
                    pe_par_client.add(client)
                    r.alerte("paiement_sans_lien_vente", nom)
            else:
                doc = None
            if valeur <= 0 or not doc or doc["customer"] != client or doc["docstatus"] != 1:
                valide = False
        hors_base.update(liees)
        if abs(affecte + non_affecte - total) >= Decimal("0.0005"):
            valide = False
        if non_affecte or not refs or not valide:
            pe_par_client.add(client)
        if not valide:
            r.alerte("dette_ou_paiement_ambigu", nom)
        else:
            for a in refs:
                serie = paiement_so if a["reference_doctype"] == "Sales Order" else pe_factures
                serie[a["reference_name"]] += montant(a["allocated_amount"])
        if non_affecte > 0:
            r.alerte("avance_non_affectee", nom)
        anterieur = str(pe["posting_date"]) < r.debut
        if anterieur and not non_affecte and not liees.intersection(data["cibles"]) and not any(
                a["reference_name"] in factures for a in refs):
            continue
        ligne = dict(type="reglement", reference=ref(nom), montant=dt(total), bancaire=bancaire,
                     mode=moyen or ("banque" if bancaire else "autre"), date=str(pe["posting_date"])[:10],
                     avance=dt(avance), non_affecte=dt(non_affecte), categorie=cat, anterieur=anterieur,
                     commandes=[ref(x) for x in sorted(liees)[:5]], nb_commandes=len(liees),
                     etat="rapproche" if valide and not non_affecte else "a_verifier")
        r.ajouter("paiements", **ligne)
        if cat == "mensuel":
            ventes_mensuelles_liees.update(liees)
            r.ajouter("mensuels", **ligne)
            if bancaire:
                if anterieur:
                    sommes["avances_anterieures_mensuelles"] += avance
                else:
                    if valide:
                        sommes["banque_mensuels"] += total
                        sommes["avances_mensuelles"] += avance
                    else:
                        sommes["banque_mensuels_a_verifier"] += total
        if str(pe["posting_date"]) >= r.debut and valide:
            sommes["reglements_mois"] += total

    for nom, f in factures.items():
        items = liens.get(nom, [])
        interne = (str(f["status"]).startswith("G-Auto") or f["customer"] == "PASSAGER"
                   or f["is_return"] or f["currency"] != "TND" or not items)
        if f["docstatus"] != 1 or not r.debut <= str(f["posting_date"]) <= r.fin:
            continue
        ht, taxes, ttc, reste = map(montant, (f["net_total"], f["total_taxes_and_charges"],
                                               f["grand_total"], f["outstanding_amount"]))
        v = ventiler(items, data["taxes"].get(nom, []), net_total=ht, total_taxes=taxes)
        if interne:
            r.alerte("facture_interne_ou_ambigue", nom)
        if v["source"] != "detail" or v["ecart_base"] or v["ecart_tva"] or arr(ht + taxes) != arr(ttc):
            r.alerte("ecart_tva_ou_ttc", nom)
        if arr(ttc - pe_factures[nom] - reste) != 0:
            r.alerte("reglement_non_explique", nom)
        if reste:
            r.alerte("solde_facture", nom)
        if not commandes_facture[nom]:
            r.alerte("facture_sans_commande", nom)
        for it in items:
            so = it["sales_order"]
            k = so, it["so_detail"], it["item_code"]
            if not so or k not in vendu or commandes[so]["customer"] != f["customer"]:
                r.alerte("liaison_facture_inconnue", nom)
            elif not interne:
                article = vendu[k]
                q = montant(it["qty"])
                if (q <= 0 or montant(article["qty"]) <= 0 or
                        arr(montant(article["net_amount"]) * q / montant(article["qty"])) != arr(it["net_amount"])):
                    r.alerte("prix_ou_quantite_differents", nom)
                facture[k] += q
                facture_so[so] += montant(it["net_amount"])
        r.ajouter("factures", reference=ref(nom), ht=dt(ht), tva=dt(v["total_tva"]),
                  autres_taxes=dt(v["autres_taxes"]), ttc=dt(ttc), affecte=dt(pe_factures[nom]),
                  reste=dt(reste), interne=bool(interne))
        sommes["factures_ttc"] += ttc
        sommes["tva"] += montant(v["total_tva"])

    for k in sorted(set(vendu) | set(facture)):
        if (k[0] in data["cibles"] or facture[k]) and livre[k] != facture[k]:
            r.alerte("quantites_facturees_differentes", k[0])
    incertains = set(data["clients_incertains"])
    for so in sorted(data["cibles"]):
        c = commandes.get(so)
        if not c:
            r.alerte("commande_invisible", so)
            continue
        client = c["customer"]
        cat = categorie(client, clients)
        ht, ttc = montant(c["net_total"]), montant(c["grand_total"])
        solde = ht - facture_so[so]
        articles = data["articles"].get(so, [])
        ambiguous = (cat == "ambigu" or client in incertains or client in pe_par_client
                     or c["currency"] != "TND" or c["delivery_status"] != "Fully Delivered"
                     or c["status"] == "Closed" or c["docstatus"] != 1 or not articles
                     or so not in data["livrees"] or ht <= 0)
        if ambiguous:
            r.alerte("vente_a_verifier", so)
        if solde:
            r.alerte("couverture_vente", so, ecart_ht=dt(solde))
        ligne = dict(type="vente", reference=ref(so), categorie=cat, ttc=dt(ttc),
                     avance=dt(paiement_so[so]), facture_ht=dt(facture_so[so]), ecart_ht=dt(solde))
        if cat == "mensuel":
            ligne["reste_apres_avance"] = dt(ttc - paiement_so[so])
            if paiement_so[so] > ttc or arr(c["advance_paid"]) != arr(paiement_so[so]):
                r.alerte("avance_commande_a_rapprocher", so)
            r.ajouter("mensuels", **ligne)
            sommes["ventes_mensuelles_ttc"] += ttc
            sommes["restes_mensuels_ht"] += solde
        elif (not ambiguous and so not in hors_base and not montant(c["advance_paid"])
              and not montant(c["per_billed"]) and solde == ht):
            base = diagnostic(r, articles, data["prix"])
            if base is not None:
                ligne["base_theorique"] = dt(base)
                sommes["base_theorique"] += base
        r.ajouter("ventes", **ligne)
    for so in sorted(ventes_mensuelles_liees - data["cibles"]):
        commande = commandes.get(so)
        if commande and categorie(commande["customer"], clients) == "mensuel":
            r.ajouter("mensuels", type="commande_hors_mois", reference=ref(so),
                      avance=dt(paiement_so[so]), ttc=dt(commande["grand_total"]),
                      reste_apres_avance=dt(montant(commande["grand_total"]) - paiement_so[so]))
            r.alerte("commande_liee_hors_mois", so)
    if not data["cibles"]:
        r.alerte("ventes_non_etablies")
    r.totaux["montants_tnd"] = {k: dt(sommes[k]) for k in (
        "factures_ttc", "tva", "reglements_mois", "banque_mensuels", "avances_mensuelles",
        "avances_anterieures_mensuelles", "banque_mensuels_a_verifier",
        "ventes_mensuelles_ttc", "restes_mensuels_ht", "base_theorique")}
    r.totaux["diagnostic_0_5"] = dt(sommes["base_theorique"] / 2) if data["cibles"] else None
    r.limites.append("Base indicative des lignes non couvertes sans paiement connu. "
                     "Mensuels et cas incertains exclus. Le reste après avance ne déduit pas les factures réglées.")
