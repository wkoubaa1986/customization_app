"""Comparaison hors écran des réceptions physiques avec les comptages individuels (travaux 79 et 83).

À lancer côté serveur, en lecture seule. La règle proposée n'alimente aucun calcul de caisse. Elle prédit
la première caisse et le premier jour disponible, sans connaître la prise du paiement. Un accord avec la
clôture ne prouve ni la réception physique ni une éventuelle remise entre collègues.
"""
from collections import Counter, defaultdict
from datetime import timedelta
import json

import frappe
from frappe.utils import flt, get_datetime, getdate

from customization_app import caisse_impayes as CI
from customization_app import caisse_paiements as CP
from customization_app import caisse_pointage as PP
from customization_app import historique_reglements_prime as HIST
from customization_app import rapport_caisse_journaliere as R
from customization_app import reception_reglement as RR
from customization_app.politique_paiement import PORTEFEUILLES


def prevoir(source, commandes, ventes, taches, auteurs, fermetures, *, transfert=False, compte_propre=None):
    """Fonction pure. Les noms de caisse sont les mêmes que dans les clôtures. Aucune priorité d'itération.

    ventes[commande] = {transaction_date, owner, creation, lignes (UID de l'échéancier)}.
    taches[commande] = tâches avec leur caisse. fermetures[(caisse, jour ISO)] = heure de fin du comptage.
    """
    entree = get_datetime(source["creation"])
    jour = entree.date()
    commandes = set(commandes)
    vente = ventes.get(next(iter(commandes))) if len(commandes) == 1 else None
    commande = source.get("custom_source_sales_order")
    uid = source.get("custom_source_row_uid")
    echeancier = (vente and uid and commande in commandes and uid in vente["lignes"] and vente.get("creation")
                  and get_datetime(vente["creation"]) <= entree)
    auteur = auteurs.get(source.get("owner"))
    caisse, motif = auteur, "encaisseur"
    if compte_propre:
        caisse, motif = compte_propre, "compte du sous-traitant"
    elif transfert or source.get("payment_type") == "Internal Transfer" or "Aramex" in (source.get("reference_no") or ""):
        motif = "réception"
    elif echeancier:
        connues = [t for t in taches.get(commande, ()) if t.get("creation")
                   and get_datetime(t["creation"]) <= entree and t.get("status") != "Cancelled"
                   and t.get("docstatus") != 2]
        possibles = {t.get("caisse") for t in connues if t.get("starts_on") and getdate(t["starts_on"]) == jour}
        if possibles:
            caisse = next(iter(possibles)) if len(possibles) == 1 else None
            motif = "visite" if caisse else "intervenant incertain"
        elif not connues and vente.get("transaction_date") and getdate(vente["transaction_date"]) == jour:
            caisse, motif = auteurs.get(vente["owner"]), "vente"
        else:
            motif = "avance ou autre jour"
    if not caisse:
        return {"caisse": None, "jour": None, "motif": motif + " à vérifier"}
    # La même saisie ne peut être placée sur une journée déjà comptée. Ne jamais utiliser le jour
    # de la clôture qui a pris la pièce comme réponse à cette question.
    while (fin := fermetures.get((caisse, jour.isoformat()))) and get_datetime(fin) < entree:
        jour += timedelta(days=1)
    return {"caisse": caisse, "jour": jour.isoformat(), "motif": motif}


def _papier(pe):
    return dict(piece=pe.name, company=pe.company, client=pe.client, mode=pe.mode_of_payment,
                compte=pe.paid_to, compte_origine=pe.paid_from, creation=pe.creation,
                date_piece=pe.reference_date, date_comptable=pe.posting_date, reference_no=pe.reference_no,
                montant_piece=pe.paid_amount, devise=pe.paid_from_account_currency,
                source_sales_order=pe.custom_source_sales_order, source_uid=pe.custom_source_row_uid,
                impaye_origine=pe.custom_impaye_origine, payment_type=pe.payment_type, amended_from=pe.amended_from,
                reception_conservee=pe.get(RR.DATE), origine_conservee=pe.get(RR.ORIGINE))


def _sources(paiements):
    """Remonter les amendements et les originaux bancaires. Une archive peut porter un numéro réutilisé."""
    cycles = HIST.lire([_papier(p) for p in paiements if p.mode_of_payment in PP.MODE_DU_TYPE.values()])
    candidats = defaultdict(list)
    noms = {c["origine_reception"] for c in cycles.values() if c.get("origine_reception")}
    noms.update(p.amended_from for p in paiements if p.amended_from)
    lus = {p.name for p in paiements}
    while noms - lus:
        lot = tuple(sorted(noms - lus))
        lus.update(lot)
        champs = RR.CHAMPS_SOURCE + list(RR.CHAMPS_OPTIONNELS) + ["owner", "amended_from"]
        for p in frappe.get_all("Payment Entry", filters={"name": ["in", lot], "docstatus": 2}, fields=champs):
            candidats[p.name].append(p)
            if p.amended_from:
                noms.add(p.amended_from)
        for a in frappe.db.sql("""SELECT deleted_name, data FROM `tabDeleted Document`
                WHERE deleted_doctype='Payment Entry' AND deleted_name IN %s""", (lot,), as_dict=True):
            try:
                p = json.loads(a.data)
            except (TypeError, ValueError):
                continue
            if isinstance(p, dict) and p.get("name") == a.deleted_name:
                candidats[a.deleted_name].append(p)
                if p.get("amended_from"):
                    noms.add(p["amended_from"])
    return {p.name: origine(p, cycles.get(p.name, {}), candidats) for p in paiements}


def origine(pe, cycle, candidats):
    """La date, l'auteur et la commande viennent du même original. Ne jamais hériter du comptage."""
    if cycle.get("erreur_cycle"):
        return None
    source = pe
    nom = cycle.get("origine_reception") or pe["name"]
    vus = set()
    while nom != source["name"] or source.get("amended_from"):
        if nom == source["name"]:
            nom = source["amended_from"]
        if nom in vus:
            return None
        vus.add(nom)
        compatibles = [p for p in candidats.get(nom, ()) if p.get("creation")
                       and get_datetime(p["creation"]) <= get_datetime(source["creation"])
                       and RR._concorde(source, p) and p.get("custom_source_sales_order") == pe.get("custom_source_sales_order")
                       and p.get("custom_source_row_uid") == pe.get("custom_source_row_uid")]
        # Plusieurs versions du même numéro ne sont interchangeables que pour une même attribution.
        if len({(p.get("owner"), HIST.jour(p["creation"]), p.get("amended_from"), p.get("paid_to"))
                for p in compatibles}) != 1:
            return None
        source = min(compatibles, key=lambda p: str(p["creation"]))
    if cycle.get("date_reception") and HIST.jour(source["creation"]) != cycle["date_reception"]:
        return None
    return source


def _contexte(commandes):
    """Lire les caisses et les tâches sans passer par le filtre du rapport."""
    employes = frappe.get_all("Employee", filters={"company": R.COMPANY},
                              fields=["name", "employee_name", "user_id", "custom_sous_traitant", "custom_compte_caisse"])
    personnel = {e.name: e.employee_name for e in employes
                 if e.name not in R.EXCLUS_EMPLOYES and e.name != R.ECONOMIQ_EMPLOYE}
    auteurs = {u.name: u.full_name for u in frappe.get_all("User", filters={"user_type": "System User"},
                                                         fields=["name", "full_name"])
               if u.name not in R.EXCLUS_UTILISATEURS | {R.ECONOMIQ_UTILISATEUR, "Administrator", "Guest"}
               and not u.name.endswith(R.DOMAINE_TECHNIQUE)}
    auteurs.update({e.user_id: personnel[e.name] for e in employes if e.user_id in auteurs and e.name in personnel})
    comptes = {e.custom_compte_caisse: personnel[e.name] for e in employes
               if e.name in personnel and e.custom_sous_traitant and e.custom_compte_caisse}
    ventes, taches = {}, defaultdict(list)
    if commandes:
        lot = (tuple(sorted(commandes)),)
        for v in frappe.db.sql("SELECT name, creation, transaction_date, owner FROM `tabSales Order` WHERE name IN %s",
                               lot, as_dict=True):
            ventes[v.name] = dict(v, lignes=set())
        for s in frappe.db.sql("""SELECT parent, custom_row_uid FROM `tabPayment Schedule`
                                 WHERE parent IN %s""", lot, as_dict=True):
            if s.parent in ventes:
                ventes[s.parent]["lignes"].add(s.custom_row_uid)
        for t in frappe.db.sql("""SELECT commande_client, status, docstatus, custom_choix_du_staff, starts_on, creation
                                 FROM `tabTache de travail` WHERE commande_client IN %s""", lot, as_dict=True):
            taches[t.commande_client].append(dict(t, caisse=personnel.get(t.custom_choix_du_staff)))
    return ventes, taches, auteurs, comptes


def _receptions(debut):
    # Les copies créées après la fin de la période peuvent représenter des réceptions de la période.
    # Les liens de clôture et les montants comptés ne font pas partie de cette sélection.
    return frappe.db.sql("""
        SELECT pe.name, pe.company, pe.party, pe.party_type, pe.mode_of_payment, pe.paid_from, pe.paid_to,
               pe.creation, pe.owner, pe.posting_date, pe.reference_no, pe.reference_date, pe.payment_type,
               pe.paid_amount, pe.received_amount, pe.paid_from_account_currency, pe.paid_to_account_currency,
               pe.amended_from, pe.custom_source_sales_order, pe.custom_source_row_uid, pe.custom_impaye_origine,
               pe.custom_reception_reglement_le, pe.custom_reception_reglement_origine,
               COALESCE(i.party, pe.party) AS client, i.reference_no AS numero_impaye
        FROM `tabPayment Entry` pe
        LEFT JOIN `tabPayment Entry` i ON pe.payment_type='Internal Transfer' AND pe.paid_from IN %s
              AND i.name=COALESCE(NULLIF(pe.custom_impaye_origine,''),pe.reference_no)
              AND i.docstatus=1 AND i.party_type='Customer' AND i.company=pe.company
        WHERE pe.docstatus=1 AND pe.company=%s AND pe.mode_of_payment IN %s AND IFNULL(pe.custom_exclu_caisse,0)=0
          AND (pe.creation >= %s OR pe.posting_date >= %s)
          AND ((pe.payment_type='Receive' AND pe.party_type='Customer') OR i.name IS NOT NULL)
        """, (RR.IMPAYES, R.COMPANY, CP.MODES_PHYSIQUES, debut, debut), as_dict=True)


def _commandes(repartition):
    return {so for ligne in (repartition or {}).get("lignes", ()) for so in ligne.get("commandes", ())}


def _redepot(p):
    if p.get("payment_type") != "Internal Transfer" or p.get("mode_of_payment") != "Chèque":
        return False
    ref = CI.reference_transfert(CI.MODE_REDEPOT, p.get("custom_impaye_origine"), p.get("numero_impaye"))
    return RR._numero(p.get("reference_no")) == ref


def _pieces_aramex(lignes, cles):
    """Conserver les montants par écriture, identifier le papier unique sans supposer de remise."""
    groupes = defaultdict(list)
    for p in lignes:
        if p["name"] in cles:
            groupes[cles[p["name"]]].append(p)
    for groupe in groupes.values():
        if len(groupe) < 2:
            continue
        if len({(p.get("caisse"), p.get("jour"), p["mode"]) for p in groupe}) != 1:
            for p in groupe:
                p.update(caisse=None, jour=None, motif="remise Aramex à vérifier")
            continue
        types = {mode: cle for cle, mode in PP.MODE_DU_TYPE.items()}
        lignes_piece = [dict(p, type=types[p["mode"]]) for p in groupe]
        (total,) = PP.par_piece(lignes_piece, cles)[lignes_piece[0]["type"]]
        noms = sorted(p["name"] for p in groupe)
        for p in groupe:
            p.update(portions=noms, montant_piece=total)


def _previsions(paiements, fermetures):
    sources = _sources(paiements)
    repartitions = R._repartitions([p.name for p in paiements])
    commandes = {p.name: _commandes(repartitions.get(p.name)) for p in paiements}
    ventes, taches, auteurs, comptes = _contexte(set().union(*commandes.values()))
    # La trace de transfert existe déjà sur la nouvelle réception. Ne pas utiliser la caisse de l'ancienne vente.
    noms = tuple(p["name"] for p in sources.values() if p)
    transferts = {r[0] for r in frappe.db.sql("""SELECT reference_name FROM `tabComment`
        WHERE reference_doctype='Payment Entry' AND comment_type='Info' AND reference_name IN %s
          AND content LIKE %s""", (noms, "Remis par le sous-traitant %"))} if noms and comptes else set()
    aramex = []
    out = []
    for p in paiements:
        source = sources[p.name]
        ligne = {"name": p.name, "mode": p.mode_of_payment, "montant": flt(p.paid_amount, 3),
                 "date_comptable": str(p.posting_date), "saisie": HIST.jour(p.creation)}
        if _redepot(p):
            continue
        if not source:
            out.append(dict(ligne, motif="origine à vérifier", caisse=None, jour=None))
            continue
        compte = source.get("paid_to") or ""
        if compte not in comptes and compte not in PORTEFEUILLES and not compte.startswith("Espèces"):
            continue
        if p.mode_of_payment in PP.MODE_DU_TYPE.values() and "Aramex" in (p.reference_no or ""):
            aramex.append(p.name)
        decision = prevoir(source, commandes[p.name], ventes, taches, auteurs, fermetures,
                           transfert=source["name"] in transferts, compte_propre=comptes.get(compte))
        out.append(dict(ligne, **decision, origine=source["name"], reception=HIST.jour(source["creation"])))
    _pieces_aramex(out, PP._cles_aramex(aramex))
    return out


def confronter(previsions, prises, liens):
    """Comparer après attribution, y compris les prises sans écriture active et les corrections de montant."""
    reference = defaultdict(list)
    origines = Counter(p["origine"] for p in previsions if p.get("origine"))
    for p in prises:
        reference[p["name"]].append(p)
    vus = set()
    resultats = []
    for p in previsions:
        noms = {p["name"], p.get("origine")} - {None}
        constats = [r for n in sorted(noms) for r in reference.get(n, ())]
        vus.update(noms)
        lien = liens.get(p["name"])
        if origines[p.get("origine")] > 1:
            etat = "origine dupliquée"
        elif not p.get("caisse"):
            etat = "à vérifier"
        elif not constats:
            etat = "lien sans prise" if lien else "libre"
        elif len(constats) != 1:
            etat = "prises multiples"
        else:
            r = constats[0]
            if not lien or lien["cloture"] != r["cloture"]:
                etat = "lien différent"
            elif p["mode"] != r["mode"] or p["montant"] != flt(r["montant"], 3):
                etat = "pièce modifiée"
            elif (p["caisse"], p["jour"]) != (r["caisse"], r["jour"]):
                etat = "caisse ou jour différent"
            else:
                etat = "accord"
        resultats.append(dict(p, etat=etat, prises=constats))
    resultats.extend(dict(p, etat="prise sans réception") for p in prises if p["name"] not in vus)
    return resultats


def comparer(debut, fin):
    """Lecture interne. Les bornes portent sur le jour prévu OU le jour de la prise constatée."""
    debut, fin = str(getdate(debut)), str(getdate(fin))
    if debut > fin:
        raise ValueError("La fin de la période précède son début.")
    fermetures = {(c.caisse, str(c.date_cloture)): c.quand for c in frappe.db.sql("""
        SELECT caisse, date_cloture, IFNULL(compte_le,creation) AS quand FROM `tabCloture Caisse`
        WHERE docstatus<2 AND caisse!=%s AND date_cloture<=%s""", (CP.CAISSE_GLOBALE, fin), as_dict=True)}
    # Remonter au début de la suite de jours fermés pour inclure une reprise à la borne gauche.
    plancher = getdate(debut)
    jours = {j for _, j in fermetures}
    while str(plancher - timedelta(days=1)) in jours:
        plancher -= timedelta(days=1)
    previsions = _previsions(_receptions(str(plancher)), fermetures)
    prises = []
    for c in frappe.db.sql("""SELECT name, caisse, date_cloture, paiements_pris FROM `tabCloture Caisse`
            WHERE docstatus<2 AND caisse!=%s AND date_cloture BETWEEN %s AND %s""",
            (CP.CAISSE_GLOBALE, debut, fin), as_dict=True):
        for p in json.loads(c.paiements_pris or "[]"):
            if p["mode"] in CP.MODES_PHYSIQUES:
                prises.append(dict(p, caisse=c.caisse, jour=str(c.date_cloture), cloture=c.name))
    noms = {r["name"] for r in prises}
    selection = [p for p in previsions if debut <= (p.get("jour") or p.get("reception") or p["saisie"]) <= fin
                 or p.get("origine") in noms or p["name"] in noms]
    resultats = confronter(selection, prises, CP.liens([p["name"] for p in selection]))
    return sorted(resultats, key=lambda p: p["name"])
