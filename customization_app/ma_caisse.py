"""Ce que la session a en main, partagé par l’en-tête du bureau et Ma journée."""

from collections import Counter, defaultdict
from contextlib import suppress
from functools import lru_cache

import frappe
from frappe.utils import add_days, flt, getdate, nowdate

from customization_app import argent_liquide as AL
from customization_app import caisse_cloture as CL
from customization_app import caisse_collecte as CC
from customization_app import caisse_paiements as CP
from customization_app import caisse_pointage as PP
from customization_app import caisse_tiroir as CT
from customization_app import rapport_caisse_journaliere as rapport


def _perimetre(jour):
    user = frappe.session.user
    if not user or user == "Guest" or user.lower().endswith(rapport.DOMAINE_TECHNIQUE):
        return True, []
    restreint = not CC.peut_voir_toutes_les_caisses()
    employes, comptes = rapport._personnel()
    roles = rapport._avec_role_caisse(comptes)
    noms = set(rapport.noms_du_selecteur(employes, comptes, roles, jour))
    noms -= CC.caisses_partenaires() | CC.CAISSES_TECHNIQUES | {CL.CAISSE_GLOBALE}
    if restreint:
        # Ne jamais donner une caisse à un compte sans rôle sous prétexte d'une homonymie.
        mienne = rapport._ma_caisse(employes, [u for u in comptes if u.name in roles])
        noms &= {mienne}
    return restreint, sorted(noms)


def extend_bootinfo(bootinfo):
    """Un booléen pour éviter l’appel sans caisse. Le solde attend l’affichage du bureau."""
    bootinfo["ma_caisse_visible"] = False
    try:
        _, noms = _perimetre(getdate(nowdate()))
        bootinfo["ma_caisse_visible"] = bool(noms)
    except Exception:
        # Le chargement du bureau doit aboutir même si le journal est indisponible.
        with suppress(Exception):
            frappe.log_error(title="Ma caisse — accès indisponible", message=frappe.get_traceback(),
                             defer_insert=True)


def _periodes(noms, cfg, jour):
    """Même comptage que l'ouverture du lendemain. Une collecte peut être signée bien plus tard."""
    departs = {n: CC.plancher_report(jour, CC.date_depart_pour(n, cfg)) for n in noms}
    plancher = min(d or getdate("1900-01-01") for d in departs.values())
    lignes = frappe.db.sql(
        """SELECT name, caisse, date_cloture, collecte_le, collecte_par, statut, docstatus, ecart,
                  fond_conserve, especes_comptees, solde_theorique, especes_remises,
                  pointage_pieces, validation_seule, nb_cheques_recus, nb_traites_recus,
                  nb_cheques_remis, nb_traites_remis, detail_cheques_recus, detail_traites_recus,
                  detail_cheques_remis, detail_traites_remis
           FROM `tabCloture Caisse`
           WHERE caisse IN %s AND date_cloture BETWEEN %s AND %s AND docstatus < 2
           ORDER BY date_cloture DESC, docstatus DESC, creation DESC""",
        (tuple(noms), plancher, jour), as_dict=True)
    periodes = {n: {"debut": d or jour, "comptage": None, "remise": None, "en_main": [], "ecarts": []}
                for n, d in departs.items()}
    for c in lignes:
        if departs[c.caisse] and getdate(c.date_cloture) < departs[c.caisse]:
            continue
        if c.docstatus == 0 and c.statut not in CC.STATUTS_EN_ATTENTE:
            continue
        p = periodes[c.caisse]
        collecte = c.docstatus == 1 and bool(c.collecte_le)
        if not p["comptage"]:
            p["comptage"] = c
            p["debut"] = getdate(add_days(c.date_cloture, 1))
        # Le dernier comptage sans collecte et les enveloppes antérieures non collectées.
        if c.docstatus == 0 or (c is p["comptage"] and not collecte):
            p["en_main"].append(c)
        # Garder l'explication même si un comptage à zéro a suivi l'écart.
        if not p["remise"]:
            if flt(c.ecart, 3):
                p["ecarts"].append({"date": str(c.date_cloture), "montant": flt(c.ecart, 3)})
            if collecte:
                p["remise"] = c
    return periodes


def _especes(nom, periode, data, apports, jour):
    dernier, remise, debut = periode["comptage"], periode["remise"], periode["debut"]
    fond = AL.fond_de(dernier) if dernier else 0
    compte = None
    if dernier and dernier is not remise:
        # L'enveloppe de ce comptage est encore comprise dans les espèces comptées.
        compte = (flt(dernier.especes_comptees, 3) if dernier.especes_comptees is not None
                  else flt(fond + flt(dernier.especes_remises), 3))
    # Les ouvertures successives ne reprennent que le fond. Les enveloppes antérieures
    # non collectées restent donc à ajouter, même en cas de collecte dans le désordre.
    attente = sum(flt(c.especes_remises) for c in periode["en_main"] if c is not dernier)
    recu = next((flt(e["par_mode"].get("Espèces")) for e in data.get("recap", {}).get("par_employe", [])
                 if e["employe"] == nom), 0)
    depenses = sum(flt(l["montant"]) for l in data.get("depenses", {}).get("lignes", [])
                   if l["mode"] == "Espèces" and (l.get("caisse") or l.get("saisi_par")) == nom)
    apport = sum(a["montant"] for a in apports if a["caisse"] == nom and getdate(a["date"]) >= debut)
    collecteur = remise.collecte_par if remise else None
    return {
        "caisse": nom, "du": str(min(debut, jour)), "au": str(jour),
        "comptage": str(dernier.date_cloture) if dernier else None, "compte": compte,
        "collecte_le": str(remise.collecte_le)[:16] if remise else None,
        "collecteur": frappe.db.get_value("User", collecteur, "full_name") if collecteur else None,
        "fond": fond, "attente": flt(attente, 3), "recu": flt(recu, 3), "ecarts": periode["ecarts"],
        "apports": flt(apport, 3), "depenses": flt(depenses, 3),
        "especes": flt((compte if compte is not None else fond) + attente + recu + apport - depenses, 3),
    }


def _gardes(remise, type_piece, montants):
    """Pièces encore au portefeuille que le dernier collecteur n'a pas reçues."""
    if not montants:
        return []
    suffixe = "cheques" if type_piece == "Chèque" else "traites"
    geste = "remis" if remise.validation_seule else "recus"
    nb = remise.get(f"nb_{suffixe}_{geste}") or 0
    pointage = (PP.lire(remise.pointage_pieces) or {}).get(type_piece) or {}
    if not nb:
        return montants
    attendues = pointage.get("attendues") or montants
    if nb >= len(attendues):
        return []
    recus, _ = CL.lire_montants(remise.get(f"detail_{suffixe}_{geste}"))
    if not recus:
        # Une ancienne remise au seul nombre ne permet pas de choisir entre deux valeurs.
        return montants[:len(attendues) - nb] if len(set(attendues)) == 1 else []
    # Deux chèques égaux, l'un déjà déposé. Comparer à l'instantané AVANT
    # de ne retenir que les papiers encore présents au portefeuille.
    reste = PP.comparer(attendues, recus)["manquantes"]
    return list((Counter(montants) & Counter(reste)).elements())


def _pieces_pointees(comptage, liees, deposees, cles):
    """Un dépôt retire une seule occurrence du montant, y compris pour deux chèques égaux."""
    pointage = PP.lire(comptage.pointage_pieces) or {}
    depots = PP.par_piece(deposees, cles)
    montants = PP.par_piece(liees, cles)
    for cle in montants:
        # Une liste vide signifie zéro pointé. Sans détail historique, conserver les paiements liés.
        declarees = (pointage.get(cle) or {}).get("declarees")
        if declarees is not None:
            montants[cle] = PP.comparer(declarees, depots[cle])["manquantes"]
    return montants


def _papiers(periodes, prises, principal, jour, cfg, comptes_propres):
    """Les pièces pointées encore en main, puis celles du rapport depuis le comptage."""
    pieces = [p for p in AL._portefeuille(jour, cfg)["pieces"] if not p["sans_caisse"]]
    liens = CP.liens([p["name"] for p in pieces])
    cles = PP._cles_aramex([p["name"] for p in pieces if "Aramex" in p["numero"]])
    par_caisse, a_la_remise = defaultdict(list), defaultdict(list)
    # Le principal pointe tout son portefeuille. Pour les autres, chaque enveloppe
    # en attente est distincte, et une validation seule ne transfère aucune pièce.
    pointages = {c.name: c for nom, p in periodes.items() if nom != principal for c in p["en_main"]}
    liees, deposees = defaultdict(list), defaultdict(list)
    remises = {p["remise"].name: nom for nom, p in periodes.items() if p["remise"]}
    for piece in pieces:
        nom = piece["name"]
        cloture = liens.get(nom, {}).get("cloture")
        if cloture in pointages:
            (deposees if piece["depose_le"] else liees)[cloture].append(piece)
        elif piece["depose_le"]:
            continue
        elif cloture in remises and remises[cloture] != principal:
            a_la_remise[remises[cloture]].append(piece)
        elif nom in prises:
            par_caisse[prises[nom]].append(piece)
        elif piece["chez_principal"] and principal:
            par_caisse[principal].append(piece)

    montants = {n: PP.par_piece(par_caisse[n], cles) for n in periodes}
    montants.update(comptes_propres)
    for ref, c in pointages.items():
        for cle, valeurs in _pieces_pointees(c, liees[ref], deposees[ref], cles).items():
            montants[c.caisse][cle].extend(valeurs)
    for caisse, lignes in a_la_remise.items():
        for cle, valeurs in PP.par_piece(lignes, cles).items():
            gardes = _gardes(periodes[caisse]["remise"], cle, valeurs)
            montants[caisse][cle].extend(gardes)
            if principal:
                montants[principal][cle].extend(PP.comparer(valeurs, gardes)["manquantes"])
    return {n: PP.totaux(m) for n, m in montants.items()}


def _calcul(restreint, noms, jour):
    cfg = CC.config()
    periodes = _periodes(noms, cfg, jour)
    sous_traitants = CC.caisses_sous_traitants()
    principal = None if restreint else CT.principal(cfg)[1]
    if principal not in noms or not CT.en_service():
        principal = None

    @lru_cache(maxsize=None)
    def lire_rapport(d1, d2, employe):
        return rapport._rapport(d1, d2, employe=employe, sans_detail_ventes=not sous_traitants)

    groupes = defaultdict(list)
    for nom, p in periodes.items():
        groupes[p["debut"]].append(nom)
    premier = min(groupes)
    if principal:
        premier = min(premier, getdate(cfg.get("date_depart") or jour))
    apports = AL.apports(premier, jour) if premier <= jour else []
    lignes, verifier, prises, comptes_propres = {}, {}, {}, {}
    # Un rapport par période distincte, à partir du lendemain du dernier comptage.
    for debut, caisses in groupes.items():
        data = lire_rapport(str(debut), str(jour), employe=caisses[0] if restreint else "") if debut <= jour else {}
        for nom in caisses:
            lignes[nom] = _especes(nom, periodes[nom], data, apports, jour)
            if nom in sous_traitants:
                # Sur son compte propre jusqu'au transfert vers le portefeuille à la collecte.
                comptes_propres[nom] = PP.attendu_pour(nom, {"data": data})
                continue
            for p in CP.pris_par(data, nom):
                if p["mode"] in PP.MODE_DU_TYPE.values():
                    prises[p["name"]] = nom
        if not restreint:
            for p in data.get("a_verifier", []):
                verifier[p["name"]] = p

    # Comme dans le dialogue de comptage, le tiroir du principal inclut les
    # collectes des autres, les passations et les versements au coffre ou en banque.
    if principal:
        employes = AL._employes(jour, cfg, apports, lire_rapport=lire_rapport)
        tiroir = CT.etat_tiroir(cfg, jour, employes=employes)
        lignes[principal].update(especes=tiroir["attendu"], tiroir=True, ecarts=[], compte=None)
    papiers = _papiers(periodes, prises, principal, jour, cfg, comptes_propres)
    for nom, ligne in lignes.items():
        ligne.update(cheques=papiers[nom]["Chèque"], traites=papiers[nom]["Traite"])

    def total(ligne):
        return flt(ligne["especes"] + ligne["cheques"]["total"] + ligne["traites"]["total"], 3)

    return {
        "restreint": restreint,
        "caisses": sorted(lignes.values(), key=total, reverse=True),
        "a_verifier": list(verifier.values()),
    }


@frappe.whitelist()
def resume():
    """Aucun nom ni filtre du navigateur. Les droits sont relus avant le cache."""
    try:
        jour = getdate(nowdate())
        restreint, noms = _perimetre(jour)
        if not noms:
            return None
        cle = f"ma_caisse|comptage|{frappe.session.user}|{jour}|{restreint}|{CL._est_direction()}|{noms!r}"
        cache = frappe.cache()
        resultat = cache.get_value(cle)
        if resultat is None:
            resultat = _calcul(restreint, noms, jour)
            cache.set_value(cle, resultat, expires_in_sec=60)
        return resultat
    except Exception:
        frappe.log_error(title="Ma caisse — résumé indisponible", message=frappe.get_traceback())
        return None
