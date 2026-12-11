"""Crédit rattaché à une facture de vente, y compris les prestations sans commande ou BL."""
from collections import defaultdict

import frappe
from frappe.utils import add_days, date_diff, flt, getdate, nowdate

from customization_app import historique_reglements_prime
from customization_app.profils_paiement import MODELES_FACTURE, PROFILS, _regle_actuelle, verifier_client_mensuel
from customization_app.politique_paiement import PORTEFEUILLES, est_papier
from customization_app.plafonds_b2b import EXCLUS
from customization_app.relance_retenue import ressemble_a_une_retenue

PAR_NOM = {nom: cle for cle, nom in MODELES_FACTURE.items()}
PROFIL_INITIAL = "custom_profil_initial_echeance"


def facture_pour_suivi(facture):
    """Dates contractuelles du premier paramétrage, sans réécrire l'échéancier comptabilisé."""
    profil = facture.get(PROFIL_INITIAL)
    if profil not in MODELES_FACTURE or facture.payment_terms_template in PAR_NOM:
        return facture
    return frappe._dict(dict(facture, payment_terms_template=MODELES_FACTURE[profil],
                             due_date=add_days(facture.posting_date, PROFILS[profil]["jours_banque"])))


def cartes_encaissees(pieces, jour):
    """Paiements par carte tenus pour encaissés à leur date, parmi `pieces`.

    Un paiement par carte attend sur le compte d'attente du terminal (« Cartes à encaisser ») que la remise de la
    banque soit rapprochée : ce compte n'est ni une banque ni un portefeuille de titres. Le client, lui, a payé au
    terminal. Sont retenus : le paiement que la banque a relevé (une transaction de remise le porte), et le paiement
    trop récent pour l'être déjà. Un paiement ancien que la banque n'a jamais relevé (saisi « par carte » sans passer
    au terminal ?) reste un doute, comme dans le suivi des remises.
    """
    try:
        from bank_retenue_sync.bank import monetique
    except ImportError:
        return set()
    attente = monetique.compte_attente()
    cartes = {nom: p for nom, p in pieces.items() if attente and p.get("paid_to") == attente}
    if not cartes:
        return set()
    releves = set(frappe.get_all(monetique.DOCTYPE_TRANSACTION, filters={"paiement": ["in", list(cartes)]},
                                 pluck="paiement", limit_page_length=0))
    jour = getdate(jour)
    recents = {nom for nom, p in cartes.items()
               if p.get("posting_date") and 0 <= (jour - getdate(p.posting_date)).days <= monetique.DELAI_SANS_RELEVE}
    return releves | recents


def comptes_bancaires_reglement():
    """Comptes bancaires de la société utilisés pour dater les encaissements."""
    banques = set(frappe.get_all("Bank Account", filters={"is_company_account": 1}, pluck="account"))
    # Tawfir reçoit des dépôts directs, mais son compte comptable n'a pas de fiche Bank Account.
    # D'autres comptes de type Bank servent à suivre des créances ou des titres en portefeuille.
    tawfir = {"name": "Compte TAWFIR - Banque Zitouna - A&S", "account_type": "Bank", "is_group": 0}
    banques.update(frappe.get_all("Account", filters=tawfir, pluck="name"))
    return banques.difference(EXCLUS, {None, ""})


def appliquer_echeance(doc, method=None):
    if doc.is_return or doc.is_pos or doc.is_opening == "Yes" or not doc.customer or not doc.posting_date:
        return
    from customization_app.accord_commande import accords_pour_facture
    cfg = frappe.get_cached_doc("Config Prime")
    groupe = frappe.get_cached_value("Customer", doc.customer, "customer_group")
    heritee = _regle_actuelle(cfg, doc.customer, groupe, doc.posting_date) or {}
    accords = accords_pour_facture(doc)
    profils = {(r if r is not None else heritee).get("profil_paiement") for r in accords}
    if len(profils) > 1 and any(p in MODELES_FACTURE for p in profils):
        frappe.throw("Ces commandes ont des échéances différentes. Facturez chaque accord séparément.")
    explicite = PAR_NOM.get(doc.payment_terms_template)
    profil = next(iter(profils)) if len(profils) == 1 else heritee.get("profil_paiement")
    if explicite and PROFILS[explicite].get("mensuel") and explicite != profil and accords:
        frappe.throw("Le profil sur facture mensuelle doit correspondre à l’accord des commandes facturées.")
    if profil == "comptant":
        if explicite or doc.payment_terms_template in ("Dette sur 3 fois", "3 fois par chèques"):
            frappe.throw("Le client est au comptant. Un paiement différé nécessite un accord sur la commande ou sur le client.")
        doc.due_date = doc.posting_date
        for terme in doc.get("payment_schedule") or []:
            if terme.mode_of_payment == "Dette non payée":
                terme.due_date = doc.posting_date
        return
    if not accords and explicite:
        profil = explicite
    if profil not in MODELES_FACTURE:
        return
    if not accords or not all(accords):
        verifier_client_mensuel(PROFILS[profil], doc.customer)
    # Une seule échéance sur le solde. ERPNext déduit lui-même les avances imputées
    # et les écritures restent sur leurs pièces d'origine.
    doc.payment_terms_template = MODELES_FACTURE[profil]
    doc.due_date = add_days(doc.posting_date, PROFILS[profil]["jours_banque"])
    doc.set("payment_schedule", [])
    doc.append("payment_schedule", dict(due_date=doc.due_date, invoice_portion=100, mode_of_payment="Dette non payée"))


def _date_encaissement(m, compte, banques):
    depot = getdate(m.posting_date)
    if compte in banques:
        if m.clearance_date:
            return getdate(m.clearance_date)
        if est_papier(m.mode_of_payment):
            return max(depot, getdate(m.reference_date or depot))
    return depot


def bilan(facture, mouvements, banques, caisses, jour, *, cartes=frozenset(), avec_dates=False, tolerance=0):
    """Le grand livre d'imputation est en devise du compte client (avances réconciliées incluses)."""
    limite = getdate(facture.due_date)
    jour = getdate(jour)
    profil = PROFILS.get(PAR_NOM.get(facture.payment_terms_template), {})
    remise = add_days(getdate(facture.posting_date), profil["jours_remise"]) if profil.get("mensuel") else None
    limite_toleree = add_days(limite, tolerance)
    remise_toleree = add_days(remise, tolerance) if remise else None
    remis_en_attente = retard_remise_seule = montant_rejete = 0.0
    premier_retard = None
    courant = ponctuel = tardif = attente = ajustements = avances = 0.0
    dernier_retard = 0
    doute = False
    reception_manquante = None
    impaye = False
    origine = False
    recus = set()
    encaissements = []
    for m in mouvements:
        montant = -flt(m.amount_in_account_currency)
        if m.voucher_type == "Sales Invoice" and m.voucher_no == facture.name:
            origine = True
            courant -= montant
            continue
        if (m.voucher_type == "Sales Invoice" and m.avoir) or m.voucher_type == "Journal Entry":
            ajustements += montant
            continue
        if m.voucher_type != "Payment Entry" or m.payment_type not in ("Receive", "Pay"):
            doute = True
            continue
        compte = m.paid_to if m.payment_type == "Receive" else m.paid_from
        ajustement = m.mode_of_payment in ("Perte de paiement", "Avoir client", "Retenue a la source vente")
        carte = m.payment_type == "Receive" and m.voucher_no in cartes
        encaisse = carte or compte in banques or (compte in caisses and m.mode_of_payment == "Espèces")
        if ajustement:
            ajustements += montant
        elif encaisse:
            recu = getdate(m.posting_date) if carte else _date_encaissement(m, compte, banques)
            if avec_dates and recu <= jour:
                encaissements.append((recu, montant))
            recus.add(m.voucher_no)
            if recu > getdate(jour):
                attente += montant
            elif recu <= limite_toleree:
                ponctuel += montant
                if recu < getdate(facture.posting_date):
                    avances += montant
            else:
                tardif += montant
                dernier_retard = max(dernier_retard, date_diff(recu, limite))
                premier_retard = min(premier_retard or limite, limite)
        elif compte in EXCLUS or m.mode_of_payment == "Espèces":
            # Titres encore en portefeuille, dettes caisse ou fonds à verser.
            attente += montant
            if "sans provision" in (compte or "").lower():
                impaye = True
                montant_rejete += montant
        else:
            doute = True
        if remise and not ajustement:
            portefeuille = compte in PORTEFEUILLES and est_papier(m.mode_of_payment)
            if portefeuille or encaisse:
                date_banque = recu if encaisse else None
                reception = m.get("custom_reception_reglement_le") if est_papier(m.mode_of_payment) else date_banque
                if portefeuille:
                    reception = reception or m.posting_date
                if not reception and date_banque and date_banque <= remise_toleree:
                    reception = date_banque
                en_attente = not date_banque or date_banque > jour
                if reception and getdate(reception) <= jour:
                    if en_attente:
                        remis_en_attente += montant
                    if getdate(reception) > remise_toleree:
                        premier_retard = min(premier_retard or remise, remise)
                        dernier_retard = max(dernier_retard, date_diff(reception, remise))
                        if (en_attente and jour <= limite_toleree) or (not en_attente and date_banque <= limite_toleree):
                            retard_remise_seule += montant
                elif not reception and jour > remise_toleree and (not date_banque or date_banque <= limite_toleree or jour <= limite_toleree):
                    doute = True
                    if montant > 0 and m.payment_type == "Receive" and date_banque and est_papier(m.mode_of_payment):
                        exemple = (date_banque, m.voucher_no)
                        reception_manquante = max(reception_manquante or exemple, exemple)
        if m.regularisation:
            # L'imputation d'un recouvrement au client ne prouve pas sa part par facture.
            doute = True
    reste = flt(max(0, courant - ajustements - ponctuel - tardif), 3)
    # Le badge peut isoler la part fiscale après confirmation sur la pièce native.
    # Les autres lecteurs conservent le solde et l'échéance du grand livre.
    hors_retenue = None
    if (origine and not doute and not ajustements and not impaye and len(recus) == 1
            and abs(flt(attente - reste, 3)) <= 0.001 and ressemble_a_une_retenue(courant, reste)):
        hors_retenue = dict(tardif=flt(tardif + retard_remise_seule, 3),
                            premier_retard=premier_retard, retard=dernier_retard)
    age = date_diff(jour, limite)
    a_remettre = flt(max(0, reste - remis_en_attente), 3) if remise else 0
    hors = reste if age > tolerance or (impaye and not remise) else min(reste, montant_rejete)
    if remise and jour > remise_toleree:
        hors = max(hors, a_remettre)
    retard_ouvert = max(0, age) if hors else 0
    if hors:
        premiere = limite
        if remise and a_remettre and jour > remise_toleree:
            premiere = remise
            retard_ouvert = max(retard_ouvert, date_diff(jour, remise))
        premier_retard = min(premier_retard or premiere, premiere)
    if doute or not origine or min(ponctuel, tardif, attente, ajustements) < -.001:
        etat = "a_rapprocher"
    elif reste > 0:
        etat = "hors" if hors else "retard" if retard_remise_seule > 0 else "delai"
    elif tardif > 0 or retard_remise_seule > 0:
        etat = "retard"
    elif ponctuel > 0 and not ajustements:
        etat = "ok"
    else:
        etat = "soldee_avec_ajustement"
    return dict(type_profil="facture", depart_delai="facture", facture=facture.name,
                libelle_profil=facture.payment_terms_template, depart=str(facture.posting_date),
                limite=str(limite), limite_banque=str(limite), etat=etat, motif="impaye" if impaye else etat,
                reception_manquante=(dict(piece=reception_manquante[1], date_banque=str(reception_manquante[0]))
                                     if reception_manquante else None),
                limite_remise=str(remise) if remise else None, reste_a_remettre=a_remettre if remise else None,
                montant_hors=hors, montant_retard_total=flt(hors + tardif + retard_remise_seule, 3),
                premier_retard=str(premier_retard) if premier_retard else None,
                retard=retard_ouvert if etat == "hors" else dernier_retard if etat == "retard" else 0,
                a_couvrir=flt(courant, 3) if origine else None, avances=flt(avances, 3),
                a_temps=flt(ponctuel, 3), tardif=flt(tardif, 3), ajustements=flt(ajustements, 3),
                solde=None if etat == "a_rapprocher" else reste, hors_retenue=hors_retenue,
                **({"encaissements": sorted(encaissements)} if avec_dates else {}))


def _receptions_archivees(factures, groupes, banques, jour):
    """Retrouver la remise en portefeuille avant la copie bancaire d'un titre mensuel."""
    candidats = defaultdict(list)
    for f in factures:
        profil = PROFILS.get(PAR_NOM.get(f.payment_terms_template), {})
        if not profil.get("mensuel"):
            continue
        remise = add_days(getdate(f.posting_date), profil["jours_remise"])
        if jour <= remise:
            continue
        for m in groupes[f.name]:
            if (m.payment_type == "Receive" and m.paid_to in banques and est_papier(m.mode_of_payment)
                    and not m.custom_reception_reglement_le and _date_encaissement(m, m.paid_to, banques) > remise):
                candidats[m.voucher_no].append(m)
    if not candidats:
        return
    champs = ["name as piece", "company", "party as client", "mode_of_payment as mode", "reference_no",
              "reference_date as date_piece", "posting_date as date_comptable", "creation",
              "paid_amount as montant_piece", "paid_from_account_currency as devise", "paid_to as compte",
              "amended_from", "payment_type"]
    for champ, alias in (("custom_source_sales_order", "source_sales_order"), ("custom_source_row_uid", "source_uid"),
                         ("custom_impaye_origine", "impaye_origine")):
        if frappe.db.has_column("Payment Entry", champ):
            champs.append(f"{champ} as {alias}")
    pieces = frappe.get_all("Payment Entry", filters={"name": ["in", list(candidats)], "docstatus": 1}, fields=champs)
    for piece, cycle in historique_reglements_prime.lire(pieces).items():
        if cycle.get("source_date_reception") == "historique":
            reception = getdate(cycle["date_reception"])
            for m in candidats[piece]:
                if reception <= min(jour, _date_encaissement(m, m.paid_to, banques)):
                    m.custom_reception_reglement_le = reception


def lire(factures, jour, *, avec_dates=False, tolerance=0):
    if not factures:
        return {}
    groupes = defaultdict(list)
    for m in frappe.db.sql("""
        select p.against_voucher_no, p.voucher_type, p.voucher_no, p.amount_in_account_currency,
               coalesce(pe.posting_date,p.posting_date) posting_date, pe.payment_type, pe.mode_of_payment,
               pe.paid_to, pe.paid_from, pe.clearance_date, pe.reference_date, pe.custom_reception_reglement_le, av.is_return avoir,
               exists(select 1 from `tabPayment Entry` rec where rec.custom_impaye_origine=pe.name
                      and rec.docstatus=1 and rec.posting_date<=%(jour)s) regularisation
        from `tabPayment Ledger Entry` p
        join `tabSales Invoice` f on f.name=p.against_voucher_no and f.company=p.company
            and f.customer=p.party and f.debit_to=p.account
        left join `tabPayment Entry` pe on p.voucher_type='Payment Entry' and pe.name=p.voucher_no and pe.docstatus=1
        left join `tabSales Invoice` av on p.voucher_type='Sales Invoice' and av.name=p.voucher_no and av.docstatus=1
        where p.against_voucher_type='Sales Invoice' and p.against_voucher_no in %(noms)s
          and p.delinked=0 and p.party_type='Customer' and p.posting_date<=%(jour)s
        """, {"noms": tuple(f.name for f in factures), "jour": jour}, as_dict=True):
        groupes[m.against_voucher_no].append(m)
    banques = comptes_bancaires_reglement()
    _receptions_archivees(factures, groupes, banques, getdate(jour))
    caisses = set(frappe.get_all("Account", filters={"is_group": 0, "account_type": "Cash"}, pluck="name")) - EXCLUS
    recus = {m.voucher_no: m for mouvements in groupes.values() for m in mouvements
             if m.voucher_type == "Payment Entry" and m.payment_type == "Receive"}
    cartes = cartes_encaissees(recus, jour) if recus else set()
    return {f.name: bilan(f, groupes[f.name], banques, caisses, jour, cartes=cartes,
                          avec_dates=avec_dates, tolerance=tolerance) for f in factures}


@frappe.whitelist()
def suivi(client: str = ""):
    from customization_app.profils_paiement import _lecture
    _lecture()
    jour = nowdate()
    filtres = {"docstatus": 1, "is_return": 0, "posting_date": ["<=", jour]}
    if client:
        filtres["customer"] = client
    factures = frappe.get_list("Sales Invoice", filters=filtres,
                               or_filters={"payment_terms_template": ["in", list(PAR_NOM)],
                                           PROFIL_INITIAL: ["in", list(MODELES_FACTURE)]},
                               fields=["name", "customer_name", "posting_date", "due_date", "payment_terms_template",
                                       "currency", "debit_to", PROFIL_INITIAL], order_by="posting_date desc, name desc", limit_page_length=0)
    factures = [facture_pour_suivi(f) for f in factures]
    bilans = lire(factures, jour)
    return [dict(bilans[f.name], client=f.customer_name, devise=frappe.get_cached_value("Account", f.debit_to, "account_currency"))
            for f in factures]
