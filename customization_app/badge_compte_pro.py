"""Badge de paiement selon le profil applicable à chaque livraison ou facture."""
from datetime import date, timedelta
from functools import cache

import frappe
from frappe.utils import add_months, flt, getdate, nowdate

from customization_app import perte_dette, politique_paiement as PP
from customization_app.accord_commande import accords_valides
from customization_app.credit_facture import (PAR_NOM, PROFIL_INITIAL, cartes_encaissees, comptes_bancaires_reglement,
                                             facture_pour_suivi, lire as lire_factures)
from customization_app.dette_livree_lecture import lire_commandes
from customization_app.echeances_paiement import projeter_tiers
from customization_app.plafonds_b2b import EXCLUS
from customization_app.pertes_prime_lecture import COMPTE_ECONOMIQ
from customization_app.profils_paiement import presentation_condition
from customization_app.rapprochement_liens import CHAMPS_LIENS, charger_liens_factures
from customization_app.relance_retenue import detecter as detecter_retenues, ressemble_a_une_retenue
from customization_app.retenue_source import RAS_MODE

RETARD = "En retard"
TOLERANCE_RETARD = 5  # Jours calendaires, uniquement pour le badge de paiement.
RAPPROCHER = "À rapprocher"
DEBUT_RAPPROCHEMENT = date(2026, 1, 1)


def _reglements_directs(ventes, client, jour):
    """Compléter les preuves du badge sans modifier la ventilation comptable du BL."""
    candidates = [c for c, v in ventes.items() if not v["fifo_fiable"] or v.get("bls_avec_retour")
                  or flt(v["total"] - sum(p["montant"] for p in v["couvertures"])
                         - sum(d["montant"] for d in v["dettes"]), 3) > 0]
    if not candidates:
        return
    params = {"commandes": tuple(candidates), "client": client, "jour": jour}
    avoirs = frappe.db.sql("""
        select so.name commande, so.base_grand_total ttc, je.name piece, je.posting_date jour, a.credit montant
        from `tabJournal Entry Account` a
        join `tabSales Order` so on a.reference_type='Sales Order' and a.reference_name=so.name
        join `tabJournal Entry` je on je.name=a.parent and je.company=so.company
        join `tabAccount` compte on compte.name=a.account and compte.account_type='Receivable'
        where so.name in %(commandes)s and so.customer=%(client)s and a.party=so.customer and a.party_type='Customer'
          and je.docstatus=1 and je.posting_date<=%(jour)s and je.voucher_type='Credit Note'
          and je.mode_of_payment='Avoir client' and je.user_remark=concat('Avoir client utilisé pour la commande ',so.name)
          and a.credit>0 and a.debit=0 and exists (
              select 1 from `tabJournal Entry Account` d where d.parent=je.name and d.account=a.account
              and d.party_type=a.party_type and d.party=a.party and d.debit=a.credit and d.credit=0
              and coalesce(d.reference_name,'')='')
        """, params, as_dict=True)
    for a in avoirs:
        v = ventes[a.commande]
        v["couvertures"].append(dict(piece=a.piece, piece_type="Journal Entry", jour=str(a.jour),
                                      cibles=[], montant=flt(a.montant, 3)))
        # Le paiement de la commande entière précède le retour physique. Le retour ne crée pas de retard.
        if (v["fifo_fiable"] and v.get("bls_avec_retour") and not v["dettes"] and len(v["couvertures"]) == 1
                and flt(a.montant - a.ttc, 3) == 0 and all(getdate(l["jour"]) >= a.jour for l in v["livraisons"])):
            v["reglee_avant_livraison"] = True
    especes = [c for c in candidates if (not ventes[c]["fifo_fiable"] or ventes[c].get("bls_avec_retour"))
               and not ventes[c]["dettes"]
               and len(ventes[c]["couvertures"]) == 1]
    if not especes:
        return
    for r in frappe.db.sql("""
        select so.name commande, pe.name piece, so.transaction_date jour, so.base_grand_total ttc
        from `tabPayment Entry Reference` ref
        join `tabSales Order` so on ref.reference_doctype='Sales Order' and so.name=ref.reference_name
        join `tabPayment Entry` pe on pe.name=ref.parent and pe.company=so.company and pe.party=so.customer
        join `tabAccount` caisse on caisse.name=pe.paid_to and caisse.account_type='Cash'
        where so.name in %(commandes)s and so.customer=%(client)s and pe.docstatus=1 and pe.party_type='Customer'
          and pe.payment_type='Receive' and pe.mode_of_payment='Espèces' and pe.posting_date=so.transaction_date
          and pe.posting_date<=%(jour)s and pe.paid_from_account_currency=so.currency and so.base_grand_total>0
          and pe.paid_to not in %(comptes_exclus)s
          and round(ref.allocated_amount*pe.source_exchange_rate-so.base_grand_total,3)=0
        """, dict(params, commandes=tuple(especes), comptes_exclus=tuple(EXCLUS)), as_dict=True):
        v = ventes[r.commande]
        couverture = v["couvertures"][0]
        if (couverture["piece"] == r.piece and flt(couverture["montant"] - r.ttc, 3) == 0
                and all(getdate(l["jour"]) >= r.jour for l in v["livraisons"])):
            v["reglee_avant_livraison"] = True


def _titres_collectes_economiq(pieces, client, jour):
    """Un débit au compte de collecte du partenaire solde le crédit client sur la même pièce."""
    candidats = tuple(p.name for p in pieces.values() if p.paid_to == COMPTE_ECONOMIQ and PP.est_papier(p.mode_of_payment))
    if not candidats:
        return set()
    return set(frappe.db.sql_list("""
        select distinct pe.name from `tabPayment Entry` pe
        join `tabGL Entry` g on g.voucher_type='Payment Entry' and g.voucher_no=pe.name
          and g.company=pe.company and g.posting_date=pe.posting_date and g.is_cancelled=0
          and g.account=pe.paid_to and g.debit>0 and g.credit=0
        join `tabGL Entry` c on c.voucher_type=g.voucher_type and c.voucher_no=g.voucher_no
          and c.company=g.company and c.posting_date=g.posting_date and c.is_cancelled=0
          and c.account=pe.paid_from and c.party_type=pe.party_type and c.party=pe.party
          and c.credit=g.debit and c.debit=0
        where pe.name in %s and pe.docstatus=1 and pe.payment_type='Receive' and pe.party_type='Customer'
          and pe.party=%s and pe.posting_date<=%s and g.debit=pe.base_received_amount
          and c.credit=pe.base_paid_amount
        """, (candidats, client, jour)))


def clients_sous_profil(config, client=None):
    """Le badge selon les conditions de vente s'applique désormais à toutes les fiches."""
    if client:
        return {client} if frappe.db.exists("Customer", client) else set()
    return set(frappe.get_all("Customer", pluck="name", limit_page_length=0))


def clients_avec_achat(client=None, jour=None):
    """Clients ayant réalisé un achat à la date donnée, sur tout l’historique."""
    date = ["<=", jour or nowdate()]
    sources = (
        ("Delivery Note", {"is_return": 0, "posting_date": date}),
        ("Sales Invoice", {"is_return": 0, "is_opening": ["!=", "Yes"], "posting_date": date}),
        ("POS Invoice", {"is_return": 0, "is_opening": ["!=", "Yes"], "posting_date": date}),
        ("Sales Order", {"custom_type_de_transaction": "Vente directe sans BL et Facture",
                         "custom_retour_colis": 0, "transaction_date": date}),
    )
    acheteurs = set()
    for doctype, filtres in sources:
        filtres.update(docstatus=1, base_grand_total=[">", 0])
        if client:
            filtres["customer"] = client
        acheteurs.update(frappe.get_all(doctype, filters=filtres, pluck="customer", distinct=True, order_by="",
                                        limit_page_length=1 if client else 0))
        if client and acheteurs:
            break
    return acheteurs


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
    jours = (jour - limite).days
    if montant <= 0 or jours <= TOLERANCE_RETARD:
        return
    terme["tardif"] += montant
    if ouvert:
        terme["ouvert"] += montant
        terme["retard_ouvert"] = max(terme.get("retard_ouvert", 0), jours)
    terme["retard"] = max(terme["retard"], jours)
    if not terme["premier_retard"] or limite < terme["premier_retard"]:
        terme["premier_retard"] = limite


def evaluer_vente(vente, regle_lot, pieces, jour, ventilation=None, retenue_attendue=0):
    if vente.get("reglee_avant_livraison"):
        return [], False
    non_datee = flt((ventilation or {}).get("livree_non_datee"), 3) > 0
    termes = []
    for lot in vente["livraisons"]:
        regle = regle_lot(lot["jour"])
        if not regle or regle.get("aramex") or regle.get("type_profil") == "facture":
            continue
        termes.extend(echeances_bl(lot, regle))
    if not any(t["reste"] > 0 for t in termes):
        return [], False
    # Une pièce ancienne non rapprochée n'est pas un incident. Un BL de décembre
    # dont la remise ou l'encaissement est dû en janvier reste à examiner.
    ecart_a_juger = bool(vente["dettes"]) or any(max(t["limite"], t["banque"]) >= DEBUT_RAPPROCHEMENT for t in termes)
    if not vente["fifo_fiable"] or vente.get("bls_avec_retour"):
        # Si la direction neutralise la vente entière, aucune date de règlement n'est à reconstituer.
        couvertures = vente["couvertures"]
        if (couvertures and not vente["dettes"]
                and all((pieces.get(c["piece"]) or {}).get("perte_neutre") for c in couvertures)
                and flt(sum(c["montant"] for c in couvertures) - vente["total"], 3) == 0):
            return [], False
        return [], ecart_a_juger
    couvertures = sorted(vente["couvertures"], key=lambda x: (x["jour"], x["piece"]))
    couvert = sum(x["montant"] for x in couvertures)
    dette = sum(x["montant"] for x in vente["dettes"])
    # Un paiement manquant ou une écriture non affectée ne prouve aucun retard.
    if not non_datee and abs(vente["total"] - couvert - dette) >= PP.SEUIL:
        return [], ecart_a_juger
    remise_inconnue = False
    for c in couvertures:
        # Le rapprochement au niveau commande ne prouve pas l'échéance du
        # reliquat. Garder seulement les dates de règlements explicitement
        # rattachés à un BL, sans dater les paiements génériques par FIFO.
        if non_datee and len(c["cibles"]) != 1:
            continue
        piece = pieces.get(c["piece"])
        journal = c.get("piece_type") == "Journal Entry"
        mode = piece.mode_of_payment if piece is not None and not journal else None
        ajustement = (mode == RAS_MODE or (mode == perte_dette.MODE_PERTE and piece.get("perte_neutre"))
                      or (mode in ("Perte de paiement", "Dette non payée") and 0 < c["montant"] < PP.SEUIL))
        if not (journal or ajustement) and (piece is None or mode in PP.MODES_HORS):
            if non_datee:
                continue
            return [], ecart_a_juger
        collecte = bool(piece and piece.get("collecte_economiq"))
        papier = PP.est_papier(mode) and not collecte
        # Le partenaire a repris la créance à la date de la pièce ; son délai bancaire ne revient pas au client.
        date_piece = journal or collecte or mode == "Espèces" or bool(piece and piece.get("carte_encaissee"))
        if not (ajustement or date_piece or piece.en_banque or (papier and piece.paid_to in PP.PORTEFEUILLES)):
            return [], ecart_a_juger
        recu = getdate(piece.custom_reception_reglement_le) if papier and piece.custom_reception_reglement_le else None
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
            if ajustement:
                # La part imputée réduit le net exigible sans dater un encaissement.
                continue
            if papier:
                # Remise tardive et entrée tardive du même papier ne forment qu’un incident.
                regle_banque = en_attente or banque > jour
                if regle_banque:
                    t["a_encaisser"] = t.get("a_encaisser", 0) + part
                fin = jour if regle_banque else banque
                if (fin - t["banque"]).days > TOLERANCE_RETARD:
                    noter(t, part, t["banque"], fin, regle_banque)
                elif recu and recu <= jour:
                    noter(t, part, t["limite"], recu, False)
                elif (min(fin, jour) - t["limite"]).days > TOLERANCE_RETARD:
                    remise_inconnue = True
            else:
                encaisse = getdate(c["jour"] if date_piece else piece.clearance_date or c["jour"])
                if encaisse > jour:
                    t["a_encaisser"] = t.get("a_encaisser", 0) + part
                noter(t, part, t["limite"], min(encaisse, jour), encaisse > jour)
        if not non_datee and c["cibles"] and reste >= PP.SEUIL:
            return [], ecart_a_juger
    if remise_inconnue and not ecart_a_juger:
        return [], False
    if non_datee:
        # Les retards de règlements prouvés ci-dessus restent exploitables.
        # La dette courante sera ajoutée uniquement par les BL datés du moteur.
        for t in termes:
            t["reste"] = 0
        return termes, remise_inconnue or not retenue_attendue
    if retenue_attendue and flt(sum(t["reste"] for t in termes) - retenue_attendue, 3) == 0:
        return termes, remise_inconnue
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


def _retenue_attendue(vente, ventilation, pieces, jour, retenues_du_client, liens):
    """Isoler le reliquat fiscal d'une vente livrée dont le règlement net est effectivement encaissé."""
    if not ventilation or not vente["fifo_fiable"] or vente.get("bls_avec_retour") or len(vente["couvertures"]) != 1:
        return 0.
    reste = ventilation.get("livree", 0)
    if reste <= 0 or reste != ventilation.get("total"):
        return 0.
    couverture = vente["couvertures"][0]
    if not ressemble_a_une_retenue(couverture["montant"] + reste, reste):
        return 0.
    piece = pieces.get(couverture["piece"])
    if not piece or piece.mode_of_payment in PP.MODES_HORS:
        return 0.
    if not (piece.en_banque or piece.carte_encaissee or piece.mode_of_payment == "Espèces"):
        return 0.
    if PP.est_papier(piece.mode_of_payment) and not piece.custom_reception_reglement_le:
        return 0.
    banque = None if piece.carte_encaissee or piece.mode_of_payment == "Espèces" else piece.clearance_date
    if PP.est_papier(piece.mode_of_payment):
        banque = banque or piece.reference_date
    if banque and getdate(banque) > jour:
        return 0.
    for r in retenues_du_client():
        reference = r["piece"]
        rattachee = (reference == vente["commande"] if r["piece_doctype"] == "Sales Order" else
                     reference in vente.get("factures", []) and set(liens.get(reference, {})) == {vente["commande"]})
        if (rattachee and not r.get("certificat_recu") and flt(r["montant"] - reste, 3) == 0
                and abs(flt(r["ttc"] - couverture["montant"] - reste, 3)) <= 0.001):
            return reste
    return 0.


def montant_en_attente_facture(vente, ventilation, regle_lot):
    """Un BL entièrement attribué peut attendre la première facture prévue par son accord."""
    if vente.get("pourcentage_facture") != 0 or not ventilation or ventilation.get("anomalies"):
        return 0.
    return sum(lot["montant"] for lot in ventilation.get("livraisons", [])
               if lot.get("bl") and lot.get("jour") and (regle_lot(lot["jour"]) or {}).get("type_profil") == "facture")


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


def classer(termes, restant_impaye, doute, dette, jour, rejet_regle=False, perte=0, non_datee=0,
            remises_a_verifier=()):
    from customization_app.badges_client import badge_impaye
    if restant_impaye > 0 or perte > 0:
        return badge_impaye(restant_impaye, dette, perte)
    doute = doute or flt(non_datee, 3) > 0
    debut = getdate(add_months(jour, -12))
    tard = [t for t in termes if flt(t["tardif"], 3) >= PP.SEUIL]
    recents = [t for t in tard if t["premier_retard"] and debut < t["premier_retard"] <= jour]
    ouvert = flt(sum(t["ouvert"] for t in tard), 3)
    jours = max((t.get("retard_ouvert", t["retard"]) for t in tard if t["ouvert"] > 0), default=0)
    motif_remise = ""
    if remises_a_verifier:
        nombre = len(remises_a_verifier)
        motif_remise = f"Date de réception du chèque ou de la traite à vérifier sur {nombre} facture{'s' if nombre > 1 else ''}."
    if len(recents) >= 2:
        badge, texte = "Mauvais payeur", f"{len(recents)} échéances distinctes en retard sur les 12 derniers mois."
    elif ouvert >= PP.SEUIL:
        badge, texte = RETARD, "Échéance convenue dépassée."
    elif recents:
        badge, texte = "À surveiller", "Une échéance réglée en retard sur les 12 derniers mois."
    elif doute:
        badge, texte = RAPPROCHER, motif_remise or "Les pièces disponibles ne permettent pas d’attribuer tous les paiements aux échéances."
    elif dette >= PP.SEUIL or sum(t["reste"] + t.get("a_encaisser", 0) for t in termes) >= PP.SEUIL:
        badge, texte = "Dette en cours", "Dette suivie dans le délai convenu."
    else:
        badge, texte = "", ""
    motifs = [texte] if texte else []
    if rejet_regle:
        badge = "À surveiller"
        motifs.insert(0, "Un chèque ou une traite rejeté a été intégralement régularisé dans les 12 derniers mois.")
        texte = " ".join(motifs)
    infobulle = {"motifs": motifs}
    if doute and badge and badge != RAPPROCHER:
        if not motif_remise:
            texte += " Certaines pièces restent à rapprocher."
        infobulle["a_rapprocher"] = True
    if ouvert >= PP.SEUIL:
        texte += f" Solde en retard de {ouvert:.3f} DT, jusqu’à {jours} jour{'s' if jours > 1 else ''}."
        infobulle.update(solde_en_retard=ouvert, retard_max_jours=jours)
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
            infobulle["echeance"] = {
                "date": date.strftime("%d/%m/%Y"), "libelle": libelle,
                "commande": t.get("commande"), "bl": t.get("bl"), "facture": t.get("facture"),
                "source": t.get("source"), "profil": t.get("profil"),
            }
    if flt(non_datee, 3) > 0:
        texte += f" {non_datee:.3f} DT affectés à des commandes livrées ; échéances à vérifier sans BL daté attribué."
        infobulle["montant_sans_bl_date"] = flt(non_datee, 3)
    if remises_a_verifier:
        f = max(remises_a_verifier, key=lambda ligne: (ligne["depart"], ligne["facture"]))
        exemple = f["reception_manquante"]
        limite = getdate(f["limite_remise"]).strftime("%d/%m/%Y")
        banque = getdate(exemple["date_banque"]).strftime("%d/%m/%Y")
        if motif_remise not in motifs:
            texte += " " + motif_remise
        texte += f" Facture {f['facture']}, règlement {exemple['piece']}. Remise attendue le {limite}. Date bancaire retenue le {banque}."
        infobulle["remise_a_verifier"] = dict(motif=motif_remise, facture=f["facture"], piece=exemple["piece"],
                                              limite=limite, banque=banque)
    resultat = {"badge": badge, "detail": texte, "dette": dette}
    if badge:
        resultat["infobulle"] = infobulle
    return resultat


def _liens_factures(factures):
    """Séparer une facture autonome d'une facture dont la commande reste à identifier."""
    if not factures:
        return {}, set()
    resolution = charger_liens_factures([f.name for f in factures])
    noms = {c for commandes in resolution["commandes"].values() for c in commandes}
    taux = dict(frappe.db.sql("SELECT name, per_billed FROM `tabSales Order` WHERE name IN %s",
                              (tuple(noms),))) if noms else {}
    liens = {f: {c: taux.get(c) for c in commandes} for f, commandes in resolution["commandes"].items()}
    avec_reference = {l["facture"] for l in resolution["lignes"].values() if any(l.get(k) for k in CHAMPS_LIENS)}
    incertaines = {f for f in avec_reference if not resolution["factures_fiables"][f]}
    return liens, incertaines


def _couvertes_par_montants(candidates, factures, client, jour):
    """Comparer le net HT après remises, dans la devise commerciale commune des liens vérifiés."""
    if not candidates or not factures:
        return set()
    noms = {f.name for f in factures}
    avoirs = frappe.get_all("Sales Invoice", filters={"customer": client, "docstatus": 1, "is_return": 1,
                            "posting_date": ["<=", jour]}, fields=["name", "return_against"], limit_page_length=0)
    resolution = charger_liens_factures(noms | {a.name for a in avoirs})
    commandes = resolution["commandes"]
    # Un avoir sans lignes attribuables ne prouve pas quelle commande de sa facture a été créditée.
    douteuses = set()
    for avoir in avoirs:
        origine = set(commandes.get(avoir.return_against, []))
        if not resolution["factures_fiables"][avoir.name] or (origine and not set(commandes[avoir.name]) <= origine):
            douteuses.update(origine)
            douteuses.update(l.get("sales_order") for l in resolution["lignes"].values() if l["facture"] == avoir.name)
    fiables = candidates - douteuses
    par_ligne = {nom: l["sales_order"] for nom, l in resolution["lignes"].items()
                 if resolution["factures_fiables"][l["facture"]] and l.get("sales_order") in fiables}
    if not par_ligne:
        return set()
    montants = {}
    for ligne, net in frappe.db.sql("SELECT name, net_amount FROM `tabSales Invoice Item` WHERE name IN %s",
                                     (tuple(par_ligne),)):
        commande = par_ligne[ligne]
        montants[commande] = montants.get(commande, 0) + net
    totaux = frappe.db.sql("SELECT name, net_total FROM `tabSales Order` WHERE name IN %s", (tuple(candidates),))
    # Les arrondis par ligne peuvent écarter les deux bases d'un millime.
    return {c for c, net in totaux if net > 0 and c in montants and abs(flt(net - montants[c], 3)) <= 0.001}


def _factures_groupees_soldees(factures, liens, ventes, client, jour):
    """Dates réelles d'encaissement lorsque la facture couvre exactement toutes ses commandes."""
    from customization_app.affectations_factures_prime import lire_factures as lire_parts

    candidates = []
    for f in factures:
        cs = liens.get(f.name, {})
        if (len(cs) > 1 and f.due_date and not flt(f.outstanding_amount) and
                all(c in ventes and ventes[c].get("motif_facture_groupee") and ventes[c].get("complet")
                    and ventes[c].get("factures") == [f.name] and not ventes[c].get("bls_avec_retour")
                    and not ventes[c]["couvertures"] and not ventes[c]["dettes"] for c in cs)):
            candidates.append(f)
    if not candidates:
        return {}
    parts = lire_parts([f.name for f in candidates])
    bilans = lire_factures(candidates, jour, avec_dates=True, tolerance=TOLERANCE_RETARD)
    resultat = {}
    for f in candidates:
        cs = set(liens[f.name])
        p, b = parts[f.name], bilans[f.name]
        encaissements = b["encaissements"]
        if (p["erreurs"] or frappe.get_cached_value("Account", f.debit_to, "account_currency") != p["currency"]
                or frappe.get_cached_value("Company", f.company, "default_currency") != p["currency"]
                or set(p["poids"]) != cs or set(p["couvertures"]) != cs or b["etat"] not in ("ok", "retard")
                or b["solde"] or b["ajustements"] or any(m <= 0 for _, m in encaissements)
                or flt(sum(m for _, m in encaissements) - p["total"], 3) != 0
                or flt(sum(ventes[c]["total"] for c in cs) - p["total"], 3) != 0
                or any(abs(flt(p["couvertures"][c] - ventes[c]["total"], 3)) > .001 for c in cs)
                or _couvertes_par_montants(cs, [f], client, jour) != cs):
            continue
        resultat.update(dict.fromkeys(cs, encaissements))
    return resultat


def _terme_facture_groupee(vente, regle, encaissements):
    """Borner le retard sans affecter arbitrairement un versement partagé à une commande."""
    if len(vente["livraisons"]) != 1:
        return None
    lot = vente["livraisons"][0]
    profil = regle(lot["jour"])
    if (not profil or profil.get("type_profil") in ("tiers", "facture") or profil.get("aramex")
            or flt(lot["montant"] - vente["total"], 3) != 0):
        return None
    terme, = echeances_bl(lot, profil)
    if terme["limite"] != terme["banque"]:
        return None
    dernier_jour = terme["limite"] + timedelta(days=TOLERANCE_RETARD)
    avant = sum(m for date, m in encaissements if date <= dernier_jour)
    apres = sum(m for date, m in encaissements if date > dernier_jour)
    minimum = max(0, flt(lot["montant"] - avant, 3))
    if minimum < PP.SEUIL <= min(lot["montant"], apres):
        return None
    cumul = 0.
    for date, montant in encaissements:
        cumul = flt(cumul + montant, 3)
        if cumul >= lot["montant"]:
            noter(terme, minimum, terme["limite"], date, False)
            break
    terme["reste"] = 0.
    return terme


def paiement(client, jour=None, *, config=None, groupe=None, decisions_pertes=None):
    jour = getdate(jour or nowdate())
    debut = getdate(add_months(jour, -12))
    from customization_app.api import _repartition_par_compte
    from customization_app.fiabilite_paiement import titres_rejetes
    from customization_app.badges_client import badge_impaye
    soldes = _repartition_par_compte(client)
    dette = flt(soldes.get("total"), 3)
    restant_impaye, perte, regles = titres_rejetes(client, jour)
    if decisions_pertes is None:
        decisions_pertes = perte_dette.decisions(client)
    applicables = {nom: d for nom, d in decisions_pertes.items() if getdate(d["date_perte"]) <= jour}
    perte_decidee = flt(sum(d["montant"] for d in applicables.values() if d["impact"]), 3)
    if restant_impaye or perte or perte_decidee:
        return badge_impaye(restant_impaye, dette, perte, perte_decidee=perte_decidee)
    if config is None:
        config = PP.regles()
    if groupe is None:
        groupe = frappe.get_cached_value("Customer", client, "customer_group")
    # Inclut les BL récents sur d'anciennes commandes et toutes les dettes encore ouvertes.
    commandes = frappe.db.sql_list("""
        select distinct so.name from `tabDelivery Note` bl
        join `tabDelivery Note Item` i on i.parent=bl.name
        left join `tabSales Order Item` oi on oi.name=i.so_detail and coalesce(i.against_sales_order,'')=''
        join `tabSales Order` so on so.name=coalesce(nullif(i.against_sales_order,''),oi.parent) and so.customer=bl.customer
        where bl.customer=%s and bl.docstatus=1 and bl.posting_date<=%s and so.docstatus=1""", (client, jour))
    factures = frappe.get_all("Sales Invoice", filters={"customer":client,"docstatus":1,"is_return":0,
            "is_opening":["!=","Yes"],"posting_date":["<=",jour],"base_grand_total":[">",0]},
            fields=["name","company","posting_date","due_date","payment_terms_template",PROFIL_INITIAL,"debit_to","outstanding_amount","is_pos","is_consolidated"])
    from customization_app.rapport_prime import _dettes_ouvertes
    dettes_clients = _dettes_ouvertes() if dette >= PP.SEUIL else {}
    ouvertes = frappe.db.sql_list("""SELECT name FROM `tabSales Order` WHERE customer=%s AND docstatus=1
                                     AND transaction_date<=%s AND name IN %s""",
                                  (client, jour, tuple(dettes_clients))) if dettes_clients else []
    liens, incertaines = _liens_factures(factures)
    noms_commandes = {c for ventes in liens.values() for c in ventes if c}
    accords = accords_valides(noms_commandes.union(commandes, ouvertes))
    factures_client, sur_facture, facture_mixte = [], {}, False
    for f in factures:
        f = facture_pour_suivi(f)
        # Une facture de décembre peut porter une échéance de janvier.
        ancienne = bool(f.posting_date and max(getdate(f.posting_date), getdate(f.due_date or f.posting_date))
                        < DEBUT_RAPPROCHEMENT)
        if f.name in incertaines:
            facture_mixte |= not ancienne and (flt(f.outstanding_amount) >= PP.SEUIL or getdate(f.posting_date) >= debut)
            continue
        ventes = liens.get(f.name, {})
        profil_facture = PAR_NOM.get(f.payment_terms_template)
        cod = {c for c in ventes if (accords.get(c) or {}).get("aramex")}
        if cod:
            # L'encaissement global d'une facture mixte ne distingue pas la part du transporteur.
            facture_mixte |= not ancienne and len(cod) != len(ventes)
            continue
        if not profil_facture and (ventes or f.is_pos or f.is_consolidated):
            # Une vente liée suit sa commande. Un ticket ou une facture dont le
            # modèle attendu manque ne fournit pas la date contractuelle à lui seul.
            if not ancienne and flt(f.outstanding_amount) >= PP.SEUIL and (
                not ventes or any(c not in commandes or (accords.get(c) or {}).get("type_profil") == "facture" for c in ventes)
            ):
                facture_mixte = True
            continue
        # Une facture avec un autre modèle ne reporte pas le délai fixé sur la commande.
        conflits = {c for c in ventes if (accords.get(c) or {}).get("profil_paiement")
                    and not accords[c].get("parametrage_initial")
                    and accords[c]["profil_paiement"] != profil_facture}
        if conflits:
            if ancienne:
                continue
            facture_mixte |= len(conflits) != len(ventes) or any(
                accords[c].get("type_profil") == "facture" for c in conflits)
            if flt(f.outstanding_amount) >= PP.SEUIL and any(c not in commandes for c in conflits):
                facture_mixte = True
            continue
        if not f.due_date:
            facture_mixte |= not ancienne
            continue
        factures_client.append(f)
        sur_facture.update({c: pct for c, pct in ventes.items() if c and (not ancienne or flt(pct) >= 99.999)})
    commandes = [c for c in dict.fromkeys([*commandes, *ouvertes]) if c not in sur_facture]
    if not dettes_clients and any((accords.get(c) or {}).get("aramex") for c in commandes):
        dettes_clients = _dettes_ouvertes()
    commandes = [c for c in commandes if not (accords.get(c) or {}).get("aramex") or c in dettes_clients]
    ventes = lire_commandes(commandes, aujourdhui=jour, inclure_soldees=True) if commandes else {}
    _reglements_directs(ventes, client, jour)
    groupes_soldes = _factures_groupees_soldees(factures, liens, ventes, client, jour)
    noms = {c["piece"] for v in ventes.values() for c in v["couvertures"]}
    pieces = {p.name:p for p in frappe.get_all("Payment Entry", filters={"name":["in",list(noms)]},
              fields=["name","mode_of_payment","paid_to","posting_date","reference_date","clearance_date","custom_reception_reglement_le"])} if noms else {}
    banques = comptes_bancaires_reglement() if pieces else set()
    cartes = cartes_encaissees(pieces, jour) if pieces else set()
    collectes = _titres_collectes_economiq(pieces, client, jour)
    for piece in pieces.values():
        piece.en_banque = piece.paid_to in banques
        piece.carte_encaissee = piece.name in cartes
        piece.collecte_economiq = piece.name in collectes
        piece.perte_neutre = (piece.mode_of_payment == perte_dette.MODE_PERTE and piece.name in applicables
                              and not applicables[piece.name]["impact"])
    partielles = {c for c, pct in sur_facture.items() if flt(pct) < 99.999}
    termes, doute = [], facture_mixte or bool(partielles - _couvertes_par_montants(partielles, factures_client, client, jour))
    # Avant consolidation, le ticket peut encore porter un solde non repris sur facture.
    if frappe.get_all("POS Invoice", filters={"customer":client, "docstatus":1, "is_return":0,
            "consolidated_invoice":["is","not set"], "posting_date":["<=",jour], "outstanding_amount":[">=",PP.SEUIL]},
            or_filters=[["posting_date", ">=", DEBUT_RAPPROCHEMENT], ["due_date", ">=", DEBUT_RAPPROCHEMENT]],
            pluck="name", limit_page_length=1):
        doute = True
    non_datee = en_attente_facture = non_livree = 0.
    @cache
    def retenues_du_client():
        return detecter_retenues([client]).get(client, [])

    certificats_attendus = {}
    exemples_non_repartis = []
    remises_soldees = []
    dette_dans_le_delai = 0.
    for c, v in ventes.items():
        ventilation = _ventilation_ouverte(v, jour) if any(flt(d.get("montant")) > 0 for d in v["dettes"]) else None
        non_livree += flt((ventilation or {}).get("non_livree"))
        part_non_datee = flt((ventilation or {}).get("livree_non_datee"), 3)
        attendue = 0.
        if dette >= PP.SEUIL and not (accords.get(c) or {}).get("aramex"):
            attendue = _retenue_attendue(v, ventilation, pieces, jour, retenues_du_client, liens)
            if attendue:
                certificats_attendus[c] = attendue
        non_datee = flt(non_datee + max(0, part_non_datee - attendue), 3)
        doute |= part_non_datee > attendue
        if (accords.get(c) or {}).get("aramex"):
            lignes = echeances_ouvertes_rapprochees(v, config, accords[c], jour, ventilation, groupe=groupe)
            termes.extend(lignes)
            dette_transporteur = sum(d["montant"] for d in v["dettes"]) - flt((ventilation or {}).get("non_livree"))
            doute |= flt(dette_transporteur, 3) > 0 and not lignes
            continue
        def regle(date, accord=accords.get(c)):
            return PP.regle_vente(config, client, groupe, date, accord)
        if c in groupes_soldes:
            terme = _terme_facture_groupee(v, regle, groupes_soldes[c])
            if terme is not None:
                termes.append(dict(terme, commande=c, facture=v["factures"][0]))
                continue
        if c not in noms_commandes and not incertaines:
            en_attente_facture += montant_en_attente_facture(v, ventilation, regle)
        lignes, incertain = evaluer_vente(v, regle, pieces, jour, ventilation, attendue)
        if not incertain and v["dettes"] and lignes:
            # La dette née à la livraison reste dans le délai après minuit.
            # Chaque pièce doit être datée et le solde couvert par les échéances encore ouvertes.
            jours_bl = {getdate(l["jour"]) for l in v["livraisons"]}
            dette_datee = all(d.get("nature") == "Dettes" and d.get("jour") and getdate(d["jour"]) <= jour
                              and (getdate(d["jour"]) == jour or getdate(d["jour"]) in jours_bl) for d in v["dettes"])
            montant = sum(d["montant"] for d in v["dettes"])
            dans_le_delai = sum(t["reste"] for t in lignes if (jour - t["limite"]).days <= TOLERANCE_RETARD)
            if dette_datee and flt(dans_le_delai - montant, 3) == 0:
                dette_dans_le_delai += montant
        if incertain and v["dettes"] and (not lignes or part_non_datee > 0):
            ouvertes = echeances_ouvertes_rapprochees(v, config, accords.get(c), jour, ventilation, groupe=groupe)
            lignes = _fusionner_echeances(lignes + ouvertes) if part_non_datee > 0 else ouvertes
        for ligne in lignes:
            ligne["commande"] = c
        termes.extend(lignes)
        if incertain and (bool(v["dettes"]) or any(getdate(l["jour"]) >= add_months(debut,-4) for l in v["livraisons"])):
            if lignes and not ventilation and not v["dettes"] and all(
                    not t["reste"] and not t.get("a_encaisser") for t in lignes):
                remises_soldees.append(c)
                continue
            doute = True
            if v.get("motif_facture_groupee"):
                dernier_bl = max((getdate(l["jour"]) for l in v["livraisons"]), default=debut)
                exemples_non_repartis.append((dernier_bl, c, v["motif_facture_groupee"]))
    remises_a_verifier = []
    for f in lire_factures(factures_client, jour, tolerance=TOLERANCE_RETARD).values():
        if f["etat"] == "a_rapprocher":
            if f.get("limite") and getdate(f["limite"]) < DEBUT_RAPPROCHEMENT:
                continue
            doute = True
            if f.get("reception_manquante"):
                remises_a_verifier.append(f)
            continue
        ouvert = f["montant_hors"]
        source = "Profil sur facture" if f.get("libelle_profil") in PAR_NOM else "Échéance de la facture"
        terme = dict(facture=f.get("facture"), profil=f.get("libelle_profil"), source=source,
                     limite=getdate(f.get("limite_remise") or f["limite"]), banque=getdate(f["limite"]),
                     premier_retard=getdate(f["premier_retard"] or f["limite"]), tardif=f["montant_retard_total"],
                     ouvert=flt(ouvert), reste=flt(f["solde"]), retard=f["retard"])
        if dette >= PP.SEUIL and f.get("hors_retenue") and any(
                r["piece_doctype"] == "Sales Invoice" and r["piece"] == f["facture"] and not r["certificat_recu"]
                and flt(r["montant"] - f["solde"], 3) == 0 and flt(r["ttc"] - f["a_couvrir"], 3) == 0
                for r in retenues_du_client()):
            terme.update(f["hors_retenue"], ouvert=0.)
            certificats_attendus[f["facture"]] = f["solde"]
        termes.append(terme)
    sans_terme = flt(dette - en_attente_facture - non_livree - sum(certificats_attendus.values()), 3)
    if sans_terme >= PP.SEUIL and not any(t["reste"] > 0 or t.get("a_encaisser", 0) > 0 for t in termes):
        doute = True
    solde_date = dette >= PP.SEUIL and flt(dette - dette_dans_le_delai, 3) == 0
    doute |= bool(remises_soldees) and not solde_date
    resultat = classer(termes, 0, doute, dette, jour, rejet_regle=any(i["regle_le"] > debut for i in regles),
                       non_datee=non_datee, remises_a_verifier=remises_a_verifier)
    if solde_date and remises_soldees:
        motif = "Date de remise des titres déjà encaissés à vérifier sur " + ", ".join(sorted(remises_soldees)) + "."
        resultat["detail"] += " " + motif
        resultat["infobulle"]["motifs"].append(motif)
    for reference, montant in certificats_attendus.items():
        motif = f"Retenue à la source attendue sur {reference} ({montant:.3f} DT)."
        resultat["detail"] += " " + motif
        resultat["infobulle"]["motifs"].append(motif)
    if non_livree and resultat["badge"]:
        motif = f"{non_livree:.3f} DT de commande non livrée, sans échéance exigible."
        resultat["detail"] += " " + motif
        resultat["infobulle"]["motifs"].append(motif)
    if en_attente_facture and resultat["badge"]:
        attente = f"{en_attente_facture:.3f} DT livrés en attente de facturation. Le délai de paiement commence à la date de facture."
        resultat["detail"] += " " + attente
        resultat["infobulle"]["motifs"].append(attente)
    if resultat["badge"] == RAPPROCHER and exemples_non_repartis:
        exemple = max(exemples_non_repartis)[2]
        resultat["detail"] += " " + exemple
        resultat["infobulle"]["motifs"].append(exemple)
    return resultat
