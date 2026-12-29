"""Attribution des réceptions physiques et comparaison avec les comptages (travaux 79, 83 et 88).

Le rapport n'attribue que les pièces libres. La comparaison prédit aussi la première caisse et le premier
jour disponible des pièces déjà prises. Un accord ne prouve pas une remise entre collègues.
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

MODES_BANQUE = ("Virement", "Carte de crédit")


def prevoir(source, commandes, ventes, taches, auteurs, fermetures, *, transfert=False, compte_propre=None,
            validation=None):
    """Fonction pure. Les noms de caisse sont les mêmes que dans les clôtures. Aucune priorité d'itération.

    ventes[commande] = {transaction_date, creation, lignes (UID de l'échéancier)}.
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
    if source.get("caisse_reception"):
        caisse, motif = source["caisse_reception"], "encaisseur rectifié"
    elif compte_propre:
        caisse, motif = compte_propre, "compte du sous-traitant"
    elif transfert or source.get("payment_type") == "Internal Transfer" or "Aramex" in (source.get("reference_no") or ""):
        motif = "réception"
    elif validation:
        caisse, motif = R.caisse_du_paiement(auteur, validation), "validation de tâche"
    elif echeancier:
        # Le bouton dettes crée une pièce indépendante de l'échéancier, même quand une vente du jour
        # figure dans ses références. Seul un règlement de la visite suit le technicien.
        connues = [t for t in taches.get(commande, ()) if t.get("creation")
                   and get_datetime(t["creation"]) <= entree and t.get("status") != "Cancelled"
                   and t.get("docstatus") != 2]
        possibles = {t.get("caisse") for t in connues if t.get("starts_on") and getdate(t["starts_on"]) == jour}
        if possibles:
            caisse = next(iter(possibles)) if len(possibles) == 1 else None
            motif = "visite" if caisse else "intervenant incertain"
        elif not connues and vente.get("transaction_date") and getdate(vente["transaction_date"]) == jour:
            motif = "vente magasin"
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
                              fields=["name", "employee_name", "user_id", "custom_sous_traitant", "custom_compte_caisse",
                                      "status", "relieving_date"])
    personnel = {e.name: e.employee_name for e in employes
                 if e.name not in R.EXCLUS_EMPLOYES and e.name != R.ECONOMIQ_EMPLOYE
                 and e.user_id not in R.EXCLUS_UTILISATEURS}
    users = frappe.get_all("User", filters={"enabled": 1, "user_type": "System User"}, fields=["name", "full_name"])
    auteurs = caisses_des_auteurs(employes, personnel, users, R._avec_role_caisse(users))
    comptes = {e.custom_compte_caisse: personnel[e.name] for e in employes
               if e.name in personnel and e.custom_sous_traitant and e.custom_compte_caisse}
    ventes, taches = {}, defaultdict(list)
    if commandes:
        lot = (tuple(sorted(commandes)),)
        for v in frappe.db.sql("SELECT name, creation, transaction_date FROM `tabSales Order` WHERE name IN %s",
                               lot, as_dict=True):
            ventes[v.name] = dict(v, lignes=set())
        for s in frappe.db.sql("""SELECT parent, custom_row_uid FROM `tabPayment Schedule`
                                 WHERE parent IN %s""", lot, as_dict=True):
            if s.parent in ventes:
                ventes[s.parent]["lignes"].add(s.custom_row_uid)
        for t in frappe.db.sql("""SELECT name, commande_client, status, docstatus, custom_choix_du_staff, starts_on, creation
                                 FROM `tabTache de travail` WHERE commande_client IN %s""", lot, as_dict=True):
            taches[t.commande_client].append(dict(t, caisse=personnel.get(t.custom_choix_du_staff)))
    departs = {e.user_id: e.relieving_date for e in employes if e.status == "Left" and e.relieving_date}
    return ventes, taches, auteurs, comptes, departs


def caisses_des_auteurs(employes, personnel, users, roles):
    """Un compte technique, même doté de rôles, ne reçoit jamais de caisse par son nom affiché."""
    exclus = R.EXCLUS_UTILISATEURS | {R.ECONOMIQ_UTILISATEUR, "Administrator", "Guest"}

    def humain(user):
        return user and user not in exclus and not user.lower().endswith(R.DOMAINE_TECHNIQUE)

    fiches = {e.user_id for e in employes}
    auteurs = {u.name: u.full_name for u in users if u.name in roles and u.name not in fiches and humain(u.name)}
    par_compte = defaultdict(set)
    for e in employes:
        if e.name in personnel and humain(e.user_id) and e.status != "Inactive":
            par_compte[e.user_id].add(personnel[e.name])
    for user, caisses in par_compte.items():
        if len(caisses) == 1:
            auteurs[user] = next(iter(caisses))
    return auteurs


def _receptions(debut=None, *, noms=None):
    # Les copies créées après la fin de la période peuvent représenter des réceptions de la période.
    # Les liens de clôture et les montants comptés ne font pas partie de cette sélection.
    if noms is None:
        filtre = "(pe.creation >= %s OR pe.posting_date >= %s)"
        valeurs = (CP.MODES_PHYSIQUES, debut, debut)
    else:
        filtre = "pe.name IN %s"
        valeurs = (CP.MODES_PHYSIQUES + MODES_BANQUE, tuple(noms))
    return frappe.db.sql(f"""
        SELECT pe.name, pe.company, pe.party, pe.party_type, pe.mode_of_payment, pe.paid_from, pe.paid_to,
               pe.creation, pe.owner, pe.posting_date, pe.reference_no, pe.reference_date, pe.payment_type,
               pe.paid_amount, pe.received_amount, pe.paid_from_account_currency, pe.paid_to_account_currency,
               pe.amended_from, pe.custom_source_sales_order, pe.custom_source_row_uid, pe.custom_impaye_origine,
               pe.custom_reception_reglement_le, pe.custom_reception_reglement_origine,
               COALESCE(i.party, pe.party) AS client, i.reference_no AS numero_impaye,
               reg.caisse AS caisse_reception
        FROM `tabPayment Entry` pe
        LEFT JOIN `tabPayment Entry` i ON pe.payment_type='Internal Transfer' AND pe.paid_from IN %s
              AND i.name=COALESCE(NULLIF(pe.custom_impaye_origine,''),pe.reference_no)
              AND i.docstatus=1 AND i.party_type='Customer' AND i.company=pe.company
        LEFT JOIN `tabRegularisation Caisse` reg ON reg.cle=CONCAT('paiement:', pe.name)
              AND reg.nature='Paiement rattaché' AND reg.poche='Caisse'
              AND reg.document_type='Payment Entry' AND reg.document=pe.name
              AND reg.montant=pe.paid_amount AND reg.date_anomalie=DATE(pe.creation)
              AND pe.payment_type='Receive' AND pe.mode_of_payment='Espèces' AND pe.paid_to='Espèces - A&S'
        WHERE pe.docstatus=1 AND pe.company=%s AND pe.mode_of_payment IN %s AND IFNULL(pe.custom_exclu_caisse,0)=0
          AND {filtre}
          AND (pe.payment_type='Receive' OR i.name IS NOT NULL)
        """, (RR.IMPAYES, R.COMPANY, *valeurs), as_dict=True)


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


def _validations(sources, commandes, taches):
    """Bouton Valider sous compte système, y compris le lendemain (08643). Une seule commande prouvée."""
    candidats = {}
    for nom, source in sources.items():
        if not source or len(commandes[nom]) != 1:
            continue
        user = source.get("owner") or ""
        if user == "Administrator" or user.lower().endswith(R.DOMAINE_TECHNIQUE):
            candidats[nom] = next(iter(commandes[nom]))
    if not candidats:
        return {}
    moments = dict(frappe.db.sql("""
        SELECT docname, MIN(creation) FROM `tabVersion`
        WHERE ref_doctype='Sales Order' AND docname IN %s AND data LIKE %s GROUP BY docname""",
        (tuple(set(candidats.values())), '%"docstatus",0,1%')))
    out = {}
    for nom, commande in candidats.items():
        source = sources[nom]
        entree = get_datetime(source["creation"])
        if not moments.get(commande) or not R.ne_de_la_validation(entree, get_datetime(moments[commande])):
            continue
        visites = [t for t in taches.get(commande, ()) if t.get("starts_on") and t.get("status") != "Cancelled"
                   and t.get("docstatus") != 2 and t.get("creation") and get_datetime(t["creation"]) <= entree]
        if not visites:
            continue
        dates = {get_datetime(t["starts_on"]) for t in visites}
        jour = getdate(source.get("posting_date") or entree)
        choix = max((d for d in dates if d.date() <= jour), default=min(dates))
        retenues = [t for t in visites if get_datetime(t["starts_on"]) == choix]
        if len(retenues) == 1 and retenues[0]["caisse"]:
            out[nom] = {"caisse": retenues[0]["caisse"], "tache": retenues[0]["name"]}
    return out


def _tiroir(compte):
    return compte in PORTEFEUILLES or (compte or "").startswith(("Espèces", "Chèques - ", "Traite Bancaire - "))


def attributions(noms):
    """Décisions du rapport, par pièce libre, sans emprunter la caisse d'une vente ou d'une clôture."""
    if not noms:
        return {}
    from customization_app.avoir_client import COMPTES_PARTENAIRE

    paiements = _receptions(noms=noms)
    decisions, physiques = {}, []
    for p in paiements:
        if p.paid_to in COMPTES_PARTENAIRE:
            continue
        if p.mode_of_payment in MODES_BANQUE:
            decisions[p.name] = {"banque": True}
        else:
            physiques.append(p)
    if physiques:
        # La comparaison historique peut remonter un versement en banque à sa réception. Une copie
        # bancaire libre ne doit jamais recréer une entrée de caisse dans le rapport courant.
        decisions.update({p["name"]: p for p in _previsions(physiques, {}, rapport=True)})
    return decisions


def _previsions(paiements, fermetures, *, rapport=False):
    sources = _sources(paiements)
    repartitions = R._repartitions([p.name for p in paiements])
    commandes = {p.name: _commandes(repartitions.get(p.name)) for p in paiements}
    ventes, taches, auteurs, comptes, departs = _contexte(set().union(*commandes.values()))
    validations = _validations(sources, commandes, taches)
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
        if rapport:
            if not _tiroir(p.paid_to) and p.paid_to not in comptes:
                out.append(dict(ligne, banque=True))
                continue
            ligne["compte"] = p.paid_to
        if not rapport and _redepot(p):
            continue
        if not source:
            out.append(dict(ligne, motif="origine à vérifier", caisse=None, jour=None))
            continue
        compte = source.get("paid_to") or ""
        if compte not in comptes and not _tiroir(compte):
            if rapport:
                out.append(dict(ligne, motif="origine à vérifier", caisse=None, jour=None))
            continue
        if p.mode_of_payment in PP.MODE_DU_TYPE.values() and "Aramex" in (p.reference_no or ""):
            aramex.append(p.name)
        depart = departs.get(source.get("owner"))
        eligible = not depart or getdate(source["creation"]) <= getdate(depart)
        validation = validations.get(p.name)
        decision = prevoir(source, commandes[p.name], ventes, taches, auteurs if eligible else {}, fermetures,
                           transfert=source["name"] in transferts, compte_propre=comptes.get(compte),
                           validation=validation)
        if decision["motif"] == "validation de tâche":
            decision["tache"] = validation["tache"]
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
