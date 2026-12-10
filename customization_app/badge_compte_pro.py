"""Badge de paiement selon le profil applicable à chaque livraison ou facture."""
from datetime import timedelta

import frappe
from frappe.utils import add_months, flt, getdate, nowdate

from customization_app import politique_paiement as PP
from customization_app.accord_commande import CHAMP, FIGE, accords_valides
from customization_app.clients_b2b import GROUPES_B2B
from customization_app.credit_facture import PAR_NOM, lire as lire_factures
from customization_app.dette_livree_lecture import lire_commandes
from customization_app.echeances_paiement import projeter_tiers
from customization_app.plafonds_b2b import EXCLUS
from customization_app.profils_paiement import presentation_condition

RETARD = "En retard"
RAPPROCHER = "À rapprocher"


def clients_sous_profil(config, client=None):
    """Même périmètre à l'ouverture d'une fiche et pour le recalcul des listes."""
    accords = config.get("accords") or {}
    if client:
        if client in accords or frappe.get_cached_value("Customer", client, "customer_group") in GROUPES_B2B:
            return {client}
        suivis = set()
    else:
        suivis = set(accords)
        suivis.update(frappe.get_all("Customer", filters={"customer_group": ["in", GROUPES_B2B]}, pluck="name"))

    filtre = "AND customer = %(client)s" if client else ""
    params = {"client": client, "modeles": tuple(PAR_NOM)}
    if frappe.get_meta("Sales Order").has_field(FIGE):
        # Le choix explicite et l'accord client figé survivent au retrait du profil sur la fiche.
        suivis.update(frappe.db.sql_list(f"""
            SELECT DISTINCT customer FROM `tabSales Order`
            WHERE docstatus = 1 {filtre} AND (COALESCE({CHAMP}, '') != ''
                OR JSON_VALUE({FIGE}, '$.accord') IN ('true', '1')
                OR JSON_VALUE({FIGE}, '$.accord_commande') IN ('true', '1'))
        """, params))
    suivis.update(frappe.db.sql_list(f"""
        SELECT DISTINCT customer FROM `tabSales Invoice`
        WHERE docstatus = 1 AND is_return = 0 AND payment_terms_template IN %(modeles)s {filtre}
    """, params))
    return suivis


def _profil_echeance(regle):
    condition = presentation_condition(regle)
    return {"profil": condition["condition_paiement"],
            "source": "Accord de la commande" if regle.get("accord_commande") else condition["source_condition"]}


def echeances_bl(lot, regle):
    jour = getdate(lot["jour"])
    montant = lot["montant"]
    if regle.get("type_profil") == "tiers":
        tiers = projeter_tiers(regle, jour, montant, montant, fiable=True, aujourdhui=jour)["echeances"]
        termes = [(getdate(t["limite"]), getdate(t["limite"]), t["montant_initial"]) for t in tiers]
    else:
        remise = int(regle["jours_dette"])
        banque = int(regle.get("jours_echeance") or remise)
        termes = [(jour + timedelta(days=remise), jour + timedelta(days=banque), montant)]
    profil = _profil_echeance(regle)
    return [dict(bl=lot["bl"], numero=i, limite=date, banque=banque, reste=valeur,
                 ouvert=0., tardif=0., retard=0, premier_retard=None, **profil)
            for i, (date, banque, valeur) in enumerate(termes, 1)]


def noter(terme, montant, limite, jour, ouvert):
    if montant <= 0 or jour <= limite:
        return
    terme["tardif"] += montant
    if ouvert:
        terme["ouvert"] += montant
        terme["retard_ouvert"] = max(terme.get("retard_ouvert", 0), (jour - limite).days)
    terme["retard"] = max(terme["retard"], (jour - limite).days)
    if not terme["premier_retard"] or limite < terme["premier_retard"]:
        terme["premier_retard"] = limite


def evaluer_vente(vente, regle_lot, pieces, jour, ventilation=None):
    non_datee = flt((ventilation or {}).get("livree_non_datee"), 3) > 0
    termes = []
    for lot in vente["livraisons"]:
        regle = regle_lot(lot["jour"])
        if not regle or regle.get("aramex") or regle.get("type_profil") == "facture":
            continue
        termes.extend(echeances_bl(lot, regle))
    if not any(t["reste"] > 0 for t in termes):
        return [], False
    if not vente["fifo_fiable"] or vente.get("bls_avec_retour"):
        return [], True
    couvertures = sorted(vente["couvertures"], key=lambda x: (x["jour"], x["piece"]))
    couvert = sum(x["montant"] for x in couvertures)
    dette = sum(x["montant"] for x in vente["dettes"])
    # Un paiement manquant ou une écriture non affectée ne prouve aucun retard.
    if not non_datee and abs(vente["total"] - couvert - dette) >= PP.SEUIL:
        return [], True
    remise_inconnue = False
    for c in couvertures:
        # Le rapprochement au niveau commande ne prouve pas l'échéance du
        # reliquat. Garder seulement les dates de règlements explicitement
        # rattachés à un BL, sans dater les paiements génériques par FIFO.
        if non_datee and len(c["cibles"]) != 1:
            continue
        piece = pieces.get(c["piece"])
        if piece is None or piece.mode_of_payment in PP.MODES_HORS:
            if non_datee:
                continue
            return [], True
        papier = PP.est_papier(piece.mode_of_payment)
        especes = piece.mode_of_payment == "Espèces"
        if not piece.en_banque and not especes and not (papier and piece.paid_to in PP.PORTEFEUILLES):
            return [], True
        recu = getdate(piece.custom_reception_reglement_le) if piece.custom_reception_reglement_le else None
        en_attente = papier and not piece.en_banque
        if en_attente and not recu:
            recu = getdate(c["jour"])
        if papier:
            depot = getdate(c["jour"])
            banque = getdate(piece.clearance_date) if piece.clearance_date else max(depot, getdate(piece.reference_date or depot))
        reste = c["montant"]
        for t in termes:
            if reste <= 0:
                break
            if c["cibles"] and t["bl"] not in c["cibles"]:
                continue
            part = min(t["reste"], reste)
            if part <= 0:
                continue
            t["reste"] = flt(t["reste"] - part, 3)
            reste = flt(reste - part, 3)
            if papier:
                # Remise tardive et entrée tardive du même papier ne forment qu’un incident.
                regle_banque = en_attente or banque > jour
                if regle_banque:
                    t["a_encaisser"] = t.get("a_encaisser", 0) + part
                fin = jour if regle_banque else banque
                if fin > t["banque"]:
                    noter(t, part, t["banque"], fin, regle_banque)
                elif recu and recu <= jour:
                    noter(t, part, t["limite"], recu, False)
                elif t["limite"] < min(fin, jour):
                    remise_inconnue = True
            else:
                encaisse = getdate(c["jour"] if especes else piece.clearance_date or c["jour"])
                if encaisse > jour:
                    t["a_encaisser"] = t.get("a_encaisser", 0) + part
                noter(t, part, t["limite"], min(encaisse, jour), encaisse > jour)
        if not non_datee and c["cibles"] and reste >= PP.SEUIL:
            return [], True
    if non_datee:
        # Les retards de règlements prouvés ci-dessus restent exploitables.
        # La dette courante sera ajoutée uniquement par les BL datés du moteur.
        for t in termes:
            t["reste"] = 0
        return termes, True
    if sum(t["reste"] for t in termes) < PP.SEUIL:
        for t in termes:
            t["reste"] = 0
    for t in termes:
        noter(t, t["reste"], t["limite"], jour, True)
    return termes, remise_inconnue


def _ventilation_ouverte(vente, jour):
    from customization_app.dette_livree_moteur import ventiler_commande
    try:
        return ventiler_commande(vente, aujourdhui=jour)
    except ValueError:
        return None


def echeances_ouvertes_rapprochees(vente, config, accord, jour, ventilation=None, *, groupe):
    """Conserver les BL de dette prouvés même si l'historique soldé est incomplet."""
    from customization_app.echeances_paiement import contexte_par_bl

    ventilation = ventilation if ventilation is not None else _ventilation_ouverte(vente, jour)
    if ventilation is None:
        return []
    ventilation["bases_echeances"] = contexte_par_bl(vente, ventilation)
    PP._situation_ventilee(ventilation, {"groupe": groupe}, config, jour, accord)
    termes = []
    for lot in ventilation["livraisons"]:
        s = lot.get("situation") or {}
        for t in s.get("echeances") or [s]:
            if t.get("etat") not in (PP.HORS, PP.DELAI) or not t.get("limite"):
                continue
            reste = t.get("montant_restant", lot["montant"])
            limite = getdate(t["limite"])
            regle = PP.regle_vente(config, vente["client"], groupe, lot["jour"], accord)
            terme = dict(bl=lot["bl"], numero=t.get("numero", 1), reste=reste, limite=limite,
                         banque=getdate(t.get("limite_banque") or limite),
                         ouvert=0., tardif=0., retard=0, premier_retard=None, **_profil_echeance(regle))
            noter(terme, reste, limite, jour, True)
            termes.append(terme)
    return termes


def _fusionner_echeances(termes):
    """Une échéance payée tard puis encore ouverte reste un seul incident."""
    fusion = {}
    for terme in termes:
        cle = (terme["bl"], terme["numero"])
        if cle not in fusion:
            fusion[cle] = dict(terme)
            continue
        cible = fusion[cle]
        for champ in ("reste", "ouvert", "tardif"):
            cible[champ] = flt(cible.get(champ, 0) + terme.get(champ, 0), 3)
        for champ in ("retard", "retard_ouvert"):
            cible[champ] = max(cible.get(champ, 0), terme.get(champ, 0))
        dates = [d for d in (cible.get("premier_retard"), terme.get("premier_retard")) if d]
        cible["premier_retard"] = min(dates) if dates else None
    return list(fusion.values())


def classer(termes, restant_impaye, doute, dette, jour, rejet_regle=False, perte=0, non_datee=0):
    from customization_app.badges_client import badge_impaye
    if restant_impaye > 0 or perte > 0:
        return badge_impaye(restant_impaye, dette, perte)
    doute = doute or flt(non_datee, 3) > 0
    debut = getdate(add_months(jour, -12))
    tard = [t for t in termes if flt(t["tardif"], 3) >= PP.SEUIL]
    recents = [t for t in tard if t["premier_retard"] and debut < t["premier_retard"] <= jour]
    ouvert = flt(sum(t["ouvert"] for t in tard), 3)
    jours = max((t.get("retard_ouvert", t["retard"]) for t in tard if t["ouvert"] > 0), default=0)
    if len(recents) >= 2:
        badge, texte = "Mauvais payeur", f"{len(recents)} échéances distinctes en retard sur les 12 derniers mois."
    elif ouvert >= PP.SEUIL:
        badge, texte = RETARD, "Échéance convenue dépassée."
    elif recents:
        badge, texte = "À surveiller", "Une échéance réglée en retard sur les 12 derniers mois."
    elif doute:
        badge, texte = RAPPROCHER, "Les pièces disponibles ne permettent pas d’attribuer tous les paiements aux échéances."
    elif dette >= PP.SEUIL or sum(t["reste"] + t.get("a_encaisser", 0) for t in termes) >= PP.SEUIL:
        badge, texte = "Dette en cours", "Dette suivie dans le délai convenu."
    else:
        badge, texte = "", ""
    if rejet_regle:
        badge = "À surveiller"
        texte = ("Un chèque ou une traite rejeté a été intégralement régularisé dans les 12 derniers mois. " + texte).strip()
    if doute and badge and badge != RAPPROCHER:
        texte += " Certaines pièces restent à rapprocher."
    if ouvert >= PP.SEUIL:
        texte += f" Solde en retard de {ouvert:.3f} DT, jusqu’à {jours} jour{'s' if jours > 1 else ''}."
    exemples = [t for t in (tard if ouvert >= PP.SEUIL else recents) if t.get("premier_retard")]
    if exemples:
        t = max(exemples, key=lambda e: (bool(e["ouvert"]), e.get("retard_ouvert", e["retard"])))
        contexte = " · ".join(str(s) for s in (t.get("commande"), t.get("bl") or t.get("facture"),
                                              t.get("source"), t.get("profil")) if s)
        if contexte:
            date = t["premier_retard"]
            libelle = "échéance du"
            if t.get("limite") and t.get("banque") and t["limite"] != t["banque"]:
                libelle = "règlement ou remise du titre attendu le" if date == t["limite"] else "encaissement attendu le"
            texte += f" {contexte} · {libelle} {date:%d/%m/%Y}."
    if flt(non_datee, 3) > 0:
        texte += f" {non_datee:.3f} DT affectés à des commandes livrées ; échéances à vérifier sans BL daté attribué."
    return {"badge": badge, "detail": texte, "dette": dette}


def paiement(client, jour=None, *, config=None, groupe=None):
    jour = getdate(jour or nowdate())
    debut = getdate(add_months(jour, -12))
    from customization_app.api import _repartition_par_compte
    from customization_app.fiabilite_paiement import titres_rejetes
    soldes = _repartition_par_compte(client)
    dette = flt(soldes.get("total"), 3)
    restant_impaye, perte, regles = titres_rejetes(client, jour)
    if restant_impaye or perte:
        return classer([], restant_impaye, False, dette, jour, perte=perte)
    if config is None:
        config = PP.regles()
    if groupe is None:
        groupe = frappe.get_cached_value("Customer", client, "customer_group")
    # Inclut les BL récents sur d'anciennes commandes et toutes les dettes encore ouvertes.
    commandes = frappe.db.sql_list("""
        select distinct so.name from `tabSales Order` so inner join `tabDelivery Note Item` i on i.against_sales_order=so.name
        inner join `tabDelivery Note` bl on bl.name=i.parent where so.docstatus=1 and so.customer=%s
        and bl.docstatus=1 and bl.posting_date<=%s""", (client, jour))
    factures = frappe.get_all("Sales Invoice", filters={"customer":client,"docstatus":1,"is_return":0,
            "payment_terms_template":["in",list(PAR_NOM)],"posting_date":["<=",jour]},
            fields=["name","posting_date","due_date","payment_terms_template","debit_to"])
    liens = {}
    if factures:
        for facture, commande, taux in frappe.db.sql("""
            select distinct i.parent, so.name, so.per_billed
            from `tabSales Invoice Item` i left join `tabDelivery Note Item` di on di.name=i.dn_detail
            left join `tabSales Order Item` oi on oi.name=coalesce(nullif(i.so_detail,''),di.so_detail)
            left join `tabSales Order` so on so.name=coalesce(nullif(i.sales_order,''),nullif(di.against_sales_order,''),oi.parent)
            where i.parent in %s""", (tuple(f.name for f in factures),)):
            liens.setdefault(facture, {})[commande] = taux
    noms_commandes = {c for ventes in liens.values() for c in ventes if c}
    accords = accords_valides(noms_commandes.union(commandes))
    factures_client, sur_facture, facture_mixte = [], {}, False
    for f in factures:
        ventes = liens.get(f.name, {})
        cod = {c for c in ventes if (accords.get(c) or {}).get("aramex")}
        if cod:
            # Une facture qui mélange transporteur et crédit client ne permet pas
            # d'imputer la date d'encaissement globale à la part du client.
            facture_mixte |= len(cod) != len(ventes)
            continue
        # Une facture avec un autre modèle ne reporte pas le délai fixé sur la commande.
        profil_facture = PAR_NOM.get(f.payment_terms_template)
        conflits = {c for c in ventes if (accords.get(c) or {}).get("profil_paiement")
                    and accords[c]["profil_paiement"] != profil_facture}
        if conflits:
            facture_mixte |= len(conflits) != len(ventes) or any(
                accords[c].get("type_profil") == "facture" for c in conflits)
            continue
        factures_client.append(f)
        sur_facture.update({c: pct for c, pct in ventes.items() if c})
    commandes = [c for c in commandes if c not in sur_facture]
    from customization_app.rapport_prime import _dettes_ouvertes
    dettes_clients = _dettes_ouvertes()
    commandes = [c for c in commandes if not (accords.get(c) or {}).get("aramex") or c in dettes_clients]
    ventes = lire_commandes(commandes, aujourdhui=jour, inclure_soldees=True)
    noms = {c["piece"] for v in ventes.values() for c in v["couvertures"]}
    pieces = {p.name:p for p in frappe.get_all("Payment Entry", filters={"name":["in",list(noms)]},
              fields=["name","mode_of_payment","paid_to","reference_date","clearance_date","custom_reception_reglement_le"])} if noms else {}
    banques = set(frappe.get_all("Bank Account", filters={"is_company_account":1}, pluck="account")) - EXCLUS
    for piece in pieces.values():
        piece.en_banque = piece.paid_to in banques
    termes, doute = [], facture_mixte or any(flt(pct) < 99.999 for pct in sur_facture.values())
    non_datee = 0.
    for c, v in ventes.items():
        ventilation = _ventilation_ouverte(v, jour) if any(flt(d.get("montant")) > 0 for d in v["dettes"]) else None
        part_non_datee = flt((ventilation or {}).get("livree_non_datee"), 3)
        non_datee = flt(non_datee + part_non_datee, 3)
        doute |= part_non_datee > 0
        if (accords.get(c) or {}).get("aramex"):
            lignes = echeances_ouvertes_rapprochees(v, config, accords[c], jour, ventilation, groupe=groupe)
            termes.extend(lignes)
            doute |= bool(v["dettes"]) and not lignes
            continue
        def regle(date, accord=accords.get(c)):
            return PP.regle_vente(config, client, groupe, date, accord)
        lignes, incertain = evaluer_vente(v, regle, pieces, jour, ventilation)
        if incertain and v["dettes"] and (not lignes or part_non_datee > 0):
            ouvertes = echeances_ouvertes_rapprochees(v, config, accords.get(c), jour, ventilation, groupe=groupe)
            lignes = _fusionner_echeances(lignes + ouvertes) if part_non_datee > 0 else ouvertes
        for ligne in lignes:
            ligne["commande"] = c
        termes.extend(lignes)
        doute |= incertain and (bool(v["dettes"]) or any(getdate(l["jour"]) >= add_months(debut,-4) for l in v["livraisons"]))
    for f in lire_factures(factures_client, jour).values():
        if f["etat"] == "a_rapprocher":
            doute = True
            continue
        ouvert = f["montant_hors"]
        termes.append(dict(facture=f.get("facture"), profil=f.get("libelle_profil"), source="Profil sur facture",
                           limite=getdate(f.get("limite_remise") or f["limite"]), banque=getdate(f["limite"]),
                           premier_retard=getdate(f["premier_retard"] or f["limite"]), tardif=f["montant_retard_total"],
                           ouvert=flt(ouvert), reste=flt(f["solde"]), retard=f["retard"]))
    if dette >= PP.SEUIL and not any(t["reste"] > 0 or t.get("a_encaisser", 0) > 0 for t in termes):
        doute = True
    return classer(termes, 0, doute, dette, jour, rejet_regle=any(i["regle_le"] > debut for i in regles),
                   non_datee=non_datee)
