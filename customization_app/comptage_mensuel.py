"""Contrôle mensuel pour la prime stock. Les validations ne créent aucune écriture de stock."""
from collections import defaultdict
from datetime import timedelta
import json
import math
import random

import frappe
from frappe.utils import flt, get_datetime, get_first_day, getdate, now_datetime, nowdate

from customization_app import pertes_stock_defectueux as defectueux
from customization_app import inventaire_magasin as inventaire
from customization_app import inventaires_comptage
from customization_app import stock_entrepots as stock
from customization_app import zones_magasin as emplacements

DOCTYPE = "Controle Stock Mensuel"
DEBUT = "2026-12-01"
OUVERT, SOUMIS, VALIDE = "À compter", "À valider", "Validé"


MENSUEL, TRIMESTRIEL, ANNUEL = "Mensuel", "Trimestriel", "Annuel"
OBJECTIFS = {MENSUEL: 30, TRIMESTRIEL: 70, ANNUEL: 100}


def type_comptage(mois):
    mois = getdate(mois)
    if mois.month == 12 and mois.year >= 2027:
        return ANNUEL
    return TRIMESTRIEL if mois.month % 3 == 0 else MENSUEL


def date_publication(employee, mois):
    # Un seul tirage reproductible par site, mois et employé, même sans tâche planifiée.
    mois = get_first_day(mois)
    if type_comptage(mois) == ANNUEL:
        dix = mois.replace(day=10)
        return dix + timedelta(days=(-dix.weekday()) % 7)
    hasard = random.Random(f"{frappe.local.site}/{employee}/{mois:%Y-%m}/publication")
    return mois.replace(day=hasard.randint(20, 25))


def annonce_publication(employee, mois):
    if type_comptage(mois) == ANNUEL:
        return f"Comptage annuel disponible le {date_publication(employee, mois):%d/%m/%Y}."
    return "Publication prévue entre le 20 et le 25."


def _publie(employee, mois, publie_le=None):
    return getdate(nowdate()) >= (getdate(publie_le) if publie_le else date_publication(employee, mois))


def _verifier_publication(employee, mois, publie_le=None):
    if not _publie(employee, mois, publie_le):
        frappe.throw(annonce_publication(employee, mois))


def _direction():
    from customization_app.rapport_prime import voit_tout
    return voit_tout()


def _employe():
    return frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")


def _beneficiaires():
    return frappe.get_all("Config Prime Employe", filters={"parent": "Config Prime", "mode": "Stock & achats"},
                          pluck="employee")


def _interdit():
    frappe.throw("Ce contrôle est réservé au compteur, au validateur désigné et à la direction.", frappe.PermissionError)


def _identite(doc):
    emp = _employe()
    return {"direction": _direction(), "compteur": bool(emp and emp == doc.employee),
            "validateur": bool(emp and emp == doc.validateur)}


def _charger(name, verrou=False):
    doc = frappe.get_doc(DOCTYPE, name, for_update=verrou)
    droits = _identite(doc)
    if not any(droits.values()):
        _interdit()
    _verifier_publication(doc.employee, doc.mois, doc.publie_le)
    return doc, droits


def accessible():
    controles = liste()
    return bool(controles["fiches"] or controles["beneficiaires"])


@frappe.whitelist()
def liste():
    emp = _employe()
    direction = _direction()
    beneficiaires = [e for e in _beneficiaires() if direction or e == emp]
    champs = ["name", "employee", "mois", "statut", "validateur", "publie_le"]
    if direction:
        fiches = frappe.get_all(DOCTYPE, fields=champs, order_by="mois desc, employee")
    elif emp:
        fiches = frappe.get_all(DOCTYPE, or_filters={"employee": emp, "validateur": emp},
                                fields=champs, order_by="mois desc, employee")
    else:
        fiches = []
    fiches = [f for f in fiches if _publie(f.employee, f.mois, f.publie_le)]
    for f in fiches:
        f.type_comptage = type_comptage(f.mois)
    mois = get_first_day(nowdate())
    ouverts = {f.employee for f in fiches if getdate(f.mois) == mois}
    en_attente = next((annonce_publication(e, mois) for e in beneficiaires if e not in ouverts and not _publie(e, mois)), None)
    beneficiaires = [e for e in beneficiaires if e not in ouverts and _publie(e, mois)]
    participants = set(beneficiaires) | {f.employee for f in fiches}
    noms = dict(frappe.get_all("Employee", filters={"name": ["in", list(participants)]},
                               fields=["name", "employee_name"], as_list=True)) if participants else {}
    return {"fiches": fiches, "beneficiaires": beneficiaires, "noms": noms, "publication_en_attente": en_attente}


def _stock_par_case(entrepot, espace, integral=False, codes=None):
    zones = {r.name for r in inventaire.zones_de_l_espace(espace)}
    if not espace or not zones:
        frappe.throw("Configurez les zones de l’entrepôt avant le tirage.")
    lies = defaultdict(list)
    filtres = {"parenttype": "Item", "zone": ["in", list(zones)]}
    if codes:
        # À la saisie, relire toutes les zones de l'article, sans recalculer le dépôt entier.
        filtres["parent"] = ["in", list(codes)]
    for r in frappe.get_all(emplacements.DOCTYPE_LIEN, filters=filtres,
                            fields=["parent", "zone"], order_by="parent, idx"):
        if r.zone not in lies[r.parent]:
            lies[r.parent].append(r.zone)
    articles = frappe.db.sql("""
        select i.name code, i.item_name libelle, i.stock_uom unite, i.item_group groupe,
               b.actual_qty qte, b.valuation_rate taux, b.stock_value valeur
        from tabItem i left join tabBin b on b.item_code=i.name and b.warehouse=%s
        where i.is_stock_item=1 and (%s or i.disabled=0 or b.actual_qty < 0)
          and (b.actual_qty != 0 or i.name in %s) and (%s or i.name in %s)
        order by i.name""", (entrepot, int(integral), tuple(lies) or ("",), int(not codes),
                             tuple(codes or ("",))), as_dict=True)
    historique = inventaire.derniers_comptages_par_zone([a.code for a in articles], [entrepot])
    cases = []
    for a in articles:
        places = [{"zone": z, "libelle": z} for z in lies.get(a.code, [inventaire.SANS_ZONE])]
        precedent = historique.get((a.code, entrepot), {"zones": [], "total_compte": 0})
        repartition = stock.repartir_solde_zones(precedent, flt(a.qte), places)["zones"]
        taux = flt(a.valeur) / flt(a.qte) if a.qte and a.valeur else flt(a.taux)
        for r in repartition:
            cases.append(dict(code=a.code, libelle=a.libelle, unite=a.unite, groupe=a.groupe,
                              zone=r["zone"], entrepot=entrepot, attendu=r["qte"], solde_depot=flt(a.qte), taux=taux))
    return cases


def _accessoires():
    # Inclure les descendants des familles d'accessoires, sans inclure toute la famille Pompes.
    return {r[0] for r in frappe.db.sql("""select distinct g.name from `tabItem Group` g
        join `tabItem Group` a on g.lft between a.lft and a.rgt
        where a.name like 'Accessoires%%' or a.name='Consommables & Accessoires'""")}


def _derniers_controles(employee, mois):
    """Dernier mois validé pour chaque article dans son entrepôt, y compris les anciens tirages."""
    derniers = {}
    docs = frappe.get_all(DOCTYPE, filters={"employee": employee, "statut": VALIDE, "mois": ["<", mois]},
                          fields=["mois", "feuille"], order_by="mois desc")
    for doc in docs:
        for ligne in json.loads(doc.feuille)["lignes"]:
            derniers.setdefault((ligne["entrepot"], ligne["code"]), getdate(doc.mois).toordinal())
    return derniers


def _tirer_zones(cases, derniers, hasard, *, objectif=None, nombre=None):
    """Zones entières. Favoriser les références distinctes, jamais ou peu récemment contrôlées."""
    articles, valeurs = defaultdict(set), defaultdict(float)
    for l in cases:
        articles[l["zone"]].add((l["entrepot"], l["code"]))
        valeurs[l["zone"]] += l["attendu"] * l["taux"]
    total = sum(valeurs.values())
    if objectif is not None and total <= 0:
        frappe.throw("La valeur du Magasin doit être positive pour tirer les zones.")
    restantes = list(articles)
    hasard.shuffle(restantes)
    rangs = {date: rang for rang, date in enumerate(sorted(set(derniers.values())), start=1)}
    deja_retenus, selection, couvert = set(), [], 0.0
    while restantes:
        def priorite(zone):
            refs = articles[zone]
            recentes = sum(rangs.get(derniers.get(ref), 0) for ref in refs)
            # Une référence déjà dans ce tirage passe après les dates historiques.
            penalite = (len(rangs) + 1) * len(refs & deja_retenus)
            return (recentes + penalite) / len(refs)

        zone = min(restantes, key=priorite)
        restantes.remove(zone)
        selection.append(zone)
        deja_retenus.update(articles[zone])
        couvert += valeurs[zone]
        if len(selection) == nombre or (objectif is not None and couvert >= total * objectif / 100):
            break
    return selection, couvert, total


def _choisir(magasin, hall, familles, derniers, hasard, type_fiche):
    objectif = OBJECTIFS[type_fiche]
    if type_fiche == ANNUEL:
        selection = sorted({l["zone"] for l in magasin})
        zones_hall = sorted({l["zone"] for l in hall})
        total = couvert = sum(l["attendu"] * l["taux"] for l in magasin)
        accessoires, lignes = [], magasin + hall
    else:
        selection, couvert, total = _tirer_zones(magasin, derniers, hasard, objectif=objectif)
        rangees = [l for l in hall if l["zone"] not in ("Hall", inventaire.SANS_ZONE)]
        zones_hall, _, _ = _tirer_zones(rangees, derniers, hasard, nombre=3)
        candidats = sorted({(l["entrepot"], l["code"]) for l in hall if l["groupe"] in familles and l["attendu"] > 0})
        if len(zones_hall) < 3 or len(candidats) < 5:
            frappe.throw("Le Hall doit contenir au moins trois zones avec articles et cinq références accessoires en stock.")
        hasard.shuffle(candidats)
        deja_retenus = {l["code"] for l in hall if l["zone"] in zones_hall}
        candidats.sort(key=lambda ref: (derniers.get(ref, 0), ref[1] in deja_retenus))
        accessoires = [code for _, code in candidats[:5]]
        lignes = [l for l in magasin if l["zone"] in selection]
        lignes.extend(l for l in hall if l["zone"] in zones_hall or l["code"] in accessoires)
    lignes.sort(key=lambda l: (l["entrepot"], l["zone"], l["libelle"], l["code"]))
    return dict(type_comptage=type_fiche, objectif=objectif, magasin=selection, hall=zones_hall,
                accessoires=accessoires, valeur=total, couverture=couvert, lignes=lignes,
                entrepot_hall=hall[0]["entrepot"] if hall else None)


def _completer_negatifs(feuille, cases):
    """Ajouter une fois les cases de chaque article en négatif au dépôt, ou sa case de zone négative."""
    index = {(l["entrepot"], l["code"], l["zone"]): l for l in feuille["lignes"]}
    changements = False
    constats = {}
    for case in cases:
        solde = case["solde_depot"]
        if solde >= 0 and case["attendu"] >= 0:
            continue
        cle = (case["entrepot"], case["code"], case["zone"])
        ligne = index.get(cle)
        if ligne is None:
            ligne = dict(case)
            feuille["lignes"].append(ligne)
            index[cle] = ligne
        precedent = ligne.get("negatif")
        if precedent and (precedent["depot"] < 0 or solde >= 0):
            continue
        piece = None
        if solde < 0:
            article = cle[:2]
            if article not in constats:
                constats[article] = _passage_negatif(*article)
            piece = constats[article]
        ligne["negatif"] = {"depot": solde, "zone": case["attendu"], "le": nowdate(), "piece": piece}
        changements = True
    return changements


def _completer_emplacements(feuille, cases):
    """Étendre le contrôle aux autres zones des articles retenus dans le même dépôt."""
    changements = _completer_negatifs(feuille, cases)
    zones_ajoutees = _completer_zones_articles(feuille, cases)
    defectueux_ajoutes = defectueux.completer(feuille)
    return changements or zones_ajoutees or defectueux_ajoutes


def _completer_zones_articles(feuille, cases):
    changements = False
    zones = defaultdict(set)
    for ligne in feuille["lignes"]:
        zones[ligne["entrepot"], ligne["code"]].add(ligne["zone"])
    for case in cases:
        retenues = zones.get((case["entrepot"], case["code"]))
        if retenues is not None and case["zone"] not in retenues:
            feuille["lignes"].append(dict(case))
            retenues.add(case["zone"])
            changements = True
    premiere_completion = not feuille.get("emplacements_complets")
    feuille["emplacements_complets"] = True
    return changements or premiere_completion


def _passage_negatif(entrepot, code):
    # Dernier passage de zéro ou d'un solde positif à un solde négatif, hors mouvements annulés ou futurs.
    piece = frappe.db.sql("""
        select voucher_type type, voucher_no numero, posting_date jour, actual_qty mouvement,
               qty_after_transaction apres
        from `tabStock Ledger Entry`
        where warehouse=%s and item_code=%s and is_cancelled=0 and docstatus=1
          and timestamp(posting_date, posting_time) <= %s
          and qty_after_transaction < 0 and qty_after_transaction - actual_qty >= 0
        order by posting_date desc, posting_time desc, creation desc limit 1
        """, (entrepot, code, now_datetime()), as_dict=True)
    if not piece:
        return None
    r = piece[0]
    return {"type": r.type, "numero": r.numero, "jour": str(r.jour), "mouvement": flt(r.mouvement),
            "avant": flt(r.apres - r.mouvement), "apres": flt(r.apres)}


def _cases_controle(integral=False):
    hall = frappe.db.get_single_value(stock.CONFIG, "entrepot_hall")
    if not hall or hall == stock.magasin():
        frappe.throw("Configurez un entrepôt Hall distinct du Magasin.")
    return _stock_par_case(stock.magasin(), inventaire.espace(), integral), _stock_par_case(hall, "Hall", integral)


def _compte_actif(employee):
    if employee:
        user = frappe.db.get_value("Employee", {"name": employee, "status": "Active"}, "user_id")
        if user and frappe.db.get_value("User", user, "enabled"):
            return user


def _alerter(doc, employee, action):
    user = _compte_actif(employee)
    if not user:
        frappe.throw("Le destinataire du comptage doit avoir un compte employé actif.")
    mois = getdate(doc.mois).strftime("%m/%Y")
    titre = {"compter": "Comptage du stock à faire", "valider": "Comptage du stock à vérifier",
             "reprendre": "Comptage du stock à reprendre", "recompter": "Articles en écart à recompter"}[action]
    consigne = {"compter": "Comptez les articles du Magasin, du Hall et du dépôt défectueux, puis soumettez votre saisie.",
                "valider": "Le comptage est soumis. Vérifiez la saisie pour valider le calcul des écarts.",
                "reprendre": "Le validateur vous a renvoyé la saisie. Vérifiez les quantités avant de la soumettre à nouveau.",
                "recompter": "Ouvrez le contrôle validé pour retrouver les inventaires des articles en écart."}[action]
    frappe.get_doc({"doctype": "Notification Log", "type": "Alert", "for_user": user,
                    "subject": f"{titre} · {type_comptage(doc.mois)} · {mois}", "description": consigne,
                    "document_type": DOCTYPE, "document_name": doc.name,
                    "link": f"/app/comptage-mensuel?fiche={doc.name}"}).insert(ignore_permissions=True)


def _publier_fiche(doc):
    if doc.publie_le or doc.statut != OUVERT:
        return
    if not doc.validateur:
        defaut = frappe.db.get_single_value("Config Prime", "validateur_comptage")
        if defaut != doc.employee and _compte_actif(defaut):
            doc.validateur = defaut
    doc.publie_le = nowdate()
    doc.save(ignore_permissions=True)
    _alerter(doc, doc.employee, "compter")


@frappe.whitelist(methods=["POST"])
def ouvrir(employee):
    if employee not in _beneficiaires() or not (_direction() or employee == _employe()):
        _interdit()
    return _ouvrir_mois(employee)


def _ouvrir_mois(employee, publication_immediate=False):
    mois = get_first_day(nowdate())
    if str(mois) < DEBUT:
        frappe.throw("Le comptage commence en décembre 2026.")
    # Verrou stable, même avant la première création de la fiche du mois.
    frappe.db.sql("select name from tabEmployee where name=%s for update", employee)
    cle = f"{employee}-{mois:%Y-%m}"
    existante = frappe.db.get_value(DOCTYPE, cle, ["name", "publie_le"], as_dict=True, for_update=True)
    if not publication_immediate:
        _verifier_publication(employee, mois, existante.publie_le if existante else None)
    if existante:
        if not existante.publie_le:
            _publier_fiche(frappe.get_doc(DOCTYPE, cle, for_update=True))
        return cle
    type_fiche = type_comptage(mois)
    integral = type_fiche == ANNUEL
    magasin, hall = _cases_controle(integral)
    derniers = {} if integral else _derniers_controles(employee, mois)
    feuille = _choisir(magasin, hall, set() if integral else _accessoires(), derniers, random.SystemRandom(), type_fiche)
    _completer_emplacements(feuille, magasin + hall)
    doc = frappe.get_doc(dict(doctype=DOCTYPE, cle=cle, employee=employee, mois=mois, statut=OUVERT,
                        feuille=json.dumps(feuille, ensure_ascii=False))).insert(ignore_permissions=True)
    _publier_fiche(doc)
    return cle


def preparer_mois():
    if nowdate() < DEBUT:
        return
    for employee in _beneficiaires():
        if _publie(employee, nowdate()) and frappe.db.get_value("Employee", employee, "status") == "Active":
            ouvrir(employee)


@frappe.whitelist(methods=["POST"])
def consulter(name):
    doc, droits = _charger(name, True)
    feuille = json.loads(doc.feuille)
    if doc.statut == OUVERT:
        magasin, hall = _cases_controle(type_comptage(doc.mois) == ANNUEL)
        if _completer_emplacements(feuille, magasin + hall):
            doc.feuille = json.dumps(feuille, ensure_ascii=False)
            doc.save(ignore_permissions=True)
    elif doc.statut == VALIDE and feuille.get("emplacements_complets") and (
        "recomptages" not in feuille or any(r.get("attend") for r in feuille["recomptages"].values())
    ):
        avant = doc.feuille
        crees = inventaires_comptage.preparer(doc, feuille)
        doc.feuille = json.dumps(feuille, ensure_ascii=False)
        if doc.feuille != avant:
            doc.save(ignore_permissions=True)
        if crees:
            _alerter(doc, doc.employee, "recompter")
    return _detail(doc, droits, feuille)


@frappe.whitelist()
def detail(name):
    doc, droits = _charger(name)
    return _detail(doc, droits, json.loads(doc.feuille))


_PIECES = {
    "Delivery Note": "Bon de livraison", "Sales Invoice": "Facture de vente",
    "Purchase Receipt": "Bon de réception", "Purchase Invoice": "Facture d’achat",
    "Stock Entry": "Mouvement de stock", "Stock Reconciliation": "Inventaire",
    "POS Invoice": "Ticket de caisse", "Subcontracting Receipt": "Réception de sous-traitance",
}
_TYPES_STOCK = {
    "Material Transfer": "Transfert interne", "Transfer interne": "Transfert interne",
    "Material Receipt": "Entrée de stock", "Material Issue": "Sortie de stock",
    "Repack": "Reconditionnement", "Manufacture": "Fabrication", "Disassemble": "Démontage",
    "Material Transfer for Manufacture": "Transfert pour fabrication",
    "Material Consumption for Manufacture": "Consommation pour fabrication",
    "Send to Subcontractor": "Envoi au sous-traitant",
}


def _libelle_piece(r):
    libelle = _PIECES.get(r.voucher_type, "Pièce de stock")
    if r.voucher_type == "Delivery Note" and r.customer_name:
        libelle += " · " + r.customer_name
    if r.voucher_type == "Stock Entry":
        if r.stock_entry_type:
            libelle += " · " + _TYPES_STOCK.get(r.stock_entry_type, r.stock_entry_type)
        if r.s_warehouse == r.warehouse and r.t_warehouse and r.t_warehouse != r.warehouse:
            libelle += " vers " + r.t_warehouse
        elif r.t_warehouse == r.warehouse and r.s_warehouse and r.s_warehouse != r.warehouse:
            libelle += " depuis " + r.s_warehouse
    return libelle


def _bornes(total, pendant, le=None):
    # Chaque mouvement entre deux saisies peut être déjà compris dans la zone comptée ensuite.
    bas = haut = total
    for m in pendant:
        # Pour revenir à l'instant d'un inventaire, une sortie ultérieure peut
        # avoir réduit une zone comptée ensuite. On remonte alors le mouvement.
        delta = -m["quantite"] if le and m["le"] > le else m["quantite"]
        bas += min(0, delta)
        haut += max(0, delta)
    return flt(bas, 6), flt(haut, 6)


def _inventaires_magasin(ecritures):
    numeros = {r.voucher_no for r in ecritures if r.voucher_type == "Stock Reconciliation"}
    if not numeros:
        return {}
    return {(v.rapprochement, v.entrepot): v for v in frappe.get_all(
        inventaire.INV, filters={"rapprochement": ["in", list(numeros)]},
        fields=["name", "entrepot", "rapprochement", "controle_stock"])}


def _correction(r, le, s, origine):
    # La ligne de la pièce garde les deux quantités. Sans elle, seul le solde
    # après l'écriture est connu. actual_qty ne mesure pas cette correction.
    apres = r.qty if r.qty is not None else r.qty_after_transaction
    return dict(numero=r.voucher_no, le=str(le), par=r.auteur,
                pendant=le <= s["depuis"] or s["total"] is None,
                avant=flt(r.current_qty, 6) if r.current_qty is not None else None,
                apres=flt(apres, 6) if apres is not None else None,
                inventaire=origine.name if origine else None,
                recomptage=bool(origine and origine.controle_stock))


def _comparer_inventaire(inv, s):
    le = inv["le"]
    total = s["total"] + sum(m["quantite"] for m in s["mouvements"] if m["le"] <= le)
    bas, haut = _bornes(total, s["pendant"], le)
    concorde = None
    if inv["apres"] is not None:
        if bas == haut:
            concorde = inv["apres"] == bas
        elif not bas <= inv["apres"] <= haut:
            concorde = False
    inv.update(minimum=bas, maximum=haut, concorde=concorde)


def _suivi_articles(feuille):
    """Un mouvement concerne l'article du dépôt. Ne jamais le répartir entre ses zones."""
    groupes = defaultdict(list)
    for ligne in feuille["lignes"]:
        groupes[ligne["entrepot"], ligne["code"]].append(ligne)
    suivi = {}
    for cle, cases in groupes.items():
        dates = [get_datetime(l["compte_le"]) for l in cases
                 if l.get("compte") is not None and l.get("compte_le")]
        if not dates:
            continue
        complet = len(dates) == len(cases) and (feuille.get("emplacements_complets") or cases[0].get("defectueux"))
        suivi[cle] = dict(entrepot=cle[0], code=cle[1], debut=min(dates), depuis=max(dates),
                          total=flt(sum(l["compte"] for l in cases), 6) if complet else None,
                          pendant=[], mouvements=[], inventaires=[])
    if not suivi:
        return []
    # Une lecture pour toute la fiche, puis borne stricte propre à chaque article (microsecondes incluses).
    ecritures = frappe.db.sql("""
        select s.warehouse, s.item_code, s.creation, s.voucher_type, s.voucher_no, s.actual_qty,
               bl.customer_name, e.stock_entry_type, d.s_warehouse, d.t_warehouse,
               i.current_qty, i.qty, s.qty_after_transaction, u.full_name auteur
        from `tabStock Ledger Entry` s
        left join `tabDelivery Note` bl on s.voucher_type='Delivery Note' and bl.name=s.voucher_no
        left join `tabStock Entry` e on s.voucher_type='Stock Entry' and e.name=s.voucher_no
        left join `tabStock Entry Detail` d on d.parent=e.name and d.name=s.voucher_detail_no
        left join `tabStock Reconciliation Item` i on s.voucher_type='Stock Reconciliation'
            and i.name=s.voucher_detail_no and i.parent=s.voucher_no
            and i.item_code=s.item_code and i.warehouse=s.warehouse
        left join `tabUser` u on s.voucher_type='Stock Reconciliation' and u.name=s.owner
        where s.is_cancelled=0 and s.docstatus=1 and s.creation > %s
          and s.warehouse in %s and s.item_code in %s
        order by s.creation, s.name""", (min(s["debut"] for s in suivi.values()),
                                        tuple({d for d, _ in suivi}), tuple({c for _, c in suivi})), as_dict=True)
    origines = _inventaires_magasin(ecritures)
    for r in ecritures:
        cle = (r.warehouse, r.item_code)
        s = suivi.get(cle)
        le = get_datetime(r.creation)
        if not s or le <= s["debut"]:
            continue
        if r.voucher_type == "Stock Reconciliation":
            origine = origines.get((r.voucher_no, r.warehouse))
            s["inventaires"].append(_correction(r, le, s, origine))
            continue
        if not r.actual_qty:
            continue
        m = dict(le=str(le), type=r.voucher_type, numero=r.voucher_no, libelle=_libelle_piece(r),
                 quantite=flt(r.actual_qty, 6))
        if le > s["depuis"]:
            s["mouvements"].append(m)
        else:
            m.update(zones_avant=[], zones_apres=[])
            for case in groupes[cle]:
                if case.get("compte") is not None and case.get("compte_le"):
                    avant = get_datetime(case["compte_le"]) < le
                    m["zones_avant" if avant else "zones_apres"].append(case["zone"])
            s["pendant"].append(m)
    for s in suivi.values():
        s.pop("debut")
        s["depuis"] = str(s["depuis"])
        s["variation"] = flt(sum(m["quantite"] for m in s["mouvements"]), 6)
        s["a_trouver"] = flt(s["total"] + s["variation"], 6) if s["total"] is not None else None
        if s["a_trouver"] is not None:
            s["minimum"], s["maximum"] = _bornes(s["a_trouver"], s["pendant"])
            for inv in s["inventaires"]:
                _comparer_inventaire(inv, s)
    return list(suivi.values())


def _saisies(ligne):
    """Ancienne fiche déjà commencée. Conserver la saisie connue sans inventer son auteur."""
    if ligne.get("saisies"):
        return ligne["saisies"]
    if ligne.get("compte") is None:
        return []
    return [dict(compte=ligne["compte"], le=ligne.get("compte_le"), par=None, attendu=ligne["attendu"])]


def _avancement_valeur(lignes):
    """Part de la valeur attendue déjà couverte, indépendante des quantités trouvées."""
    saisie = total = 0.0
    for ligne in lignes:
        if ligne.get("defectueux"):
            continue
        valeur = max(0, ligne["attendu"]) * ligne["taux"]
        total += valeur
        if ligne.get("compte") is not None:
            saisie += valeur
    return dict(saisie=flt(saisie, 3), total=flt(total, 3),
                pourcentage=flt(100 * saisie / total, 1) if total > 0 else None)


def _detail(doc, droits, feuille):
    aveugle = droits["compteur"] and doc.statut != VALIDE
    revue = not aveugle and (droits["validateur"] or droits["direction"])
    feuille.pop("dernier_envoi", None)
    if aveugle:
        # Liste fermée avant validation, y compris si le compteur cumule plusieurs rôles.
        feuille = {k: feuille[k] for k in ("type_comptage", "objectif", "magasin", "hall", "accessoires",
                   "entrepot_hall", "entrepot_defectueux", "emplacements_complets", "lignes") if k in feuille}
        champs = ("code", "libelle", "unite", "entrepot", "zone", "defectueux", "compte",
                  "compte_le", "observation", "observation_le")
        feuille["lignes"] = [dict({k: l[k] for k in champs if k in l}, negatif=bool(l.get("negatif")))
                             for l in feuille["lignes"]]
    elif revue:
        feuille["avancement_valeur"] = _avancement_valeur(feuille["lignes"])
        feuille["suivi_articles"] = _suivi_articles(feuille)
    codes = {l["code"] for l in feuille["lignes"]}
    photos = dict(frappe.get_all("Item", filters={"name": ["in", list(codes)]},
                                 fields=["name", "image"], as_list=True)) if codes else {}
    for ligne in feuille["lignes"]:
        ligne["image"] = photos.get(ligne["code"])
        if aveugle:
            continue
        if revue:
            ligne["saisies"] = [dict(compte=s["compte"], le=s["le"], par=s["par"]) for s in _saisies(ligne)]
        else:
            ligne.pop("saisies", None)
            ligne.pop("observations", None)
        ligne.pop("solde_depot", None)
        ligne.pop("attendu")
        ligne.pop("taux")
        ligne.pop("groupe")
    type_fiche = feuille.get("type_comptage") or type_comptage(doc.mois)
    peut_creer_perte = doc.statut == VALIDE and frappe.session.user == defectueux.DECIDEUR and bool(feuille.get("entrepot_defectueux"))
    return dict(feuille, peut_creer_perte=peut_creer_perte,
                inventaires=inventaires_comptage.detail(doc.name, feuille.get("recomptages", {})),
                acces_inventaires=inventaire.est_autorise(),
                reste_defectueux=defectueux.reste_valide(feuille) if peut_creer_perte else {},
                type_comptage=type_fiche, objectif=feuille.get("objectif", OBJECTIFS[type_fiche]),
                entrepot_hall=feuille.get("entrepot_hall") or frappe.db.get_single_value(stock.CONFIG, "entrepot_hall"),
                droits=droits, version=str(doc.modified), statut=doc.statut, employee=doc.employee,
                nom=frappe.db.get_value("Employee", doc.employee, "employee_name"), validateur=doc.validateur,
                nom_validateur=frappe.db.get_value("Employee", doc.validateur, "employee_name") if doc.validateur else None,
                valide_par=doc.valide_par, valide_le=doc.valide_le,
                ecart_net=doc.ecart_net if doc.statut == VALIDE else None)


@frappe.whitelist(methods=["POST"])
def designer(name, validateur):
    doc, droits = _charger(name, True)
    if not droits["direction"]:
        _interdit()
    if doc.statut == VALIDE:
        frappe.throw("Le contrôle a déjà été validé.")
    user = frappe.db.get_value("Employee", {"name": validateur, "status": "Active"}, "user_id")
    if validateur == doc.employee or not user or not frappe.db.get_value("User", user, "enabled"):
        frappe.throw("Choisissez un autre employé actif avec un compte ouvert.")
    if doc.validateur != validateur:
        doc.validateur = validateur
        doc.save(ignore_permissions=True)
        if doc.statut == SOUMIS:
            _alerter(doc, validateur, "valider")


def _enregistrer_quantites(lignes, changements, integral, le):
    par_depot = defaultdict(list)
    for indice, valeur in changements.items():
        try:
            i = int(indice)
            qte = None if valeur in ("", None) else float(valeur)
        except (ValueError, TypeError, OverflowError):
            frappe.throw("Quantité ou ligne invalide.")
        if not 0 <= i < len(lignes) or isinstance(valeur, bool) or (
            qte is not None and (not math.isfinite(qte) or abs(qte) > 1e12)
        ):
            frappe.throw("Quantité ou ligne invalide.")
        l = lignes[i]
        if l.get("defectueux") and qte is not None and qte < 0:
            frappe.throw("Saisissez la quantité physique de pièces défectueuses, zéro ou plus.")
        par_depot[l["entrepot"]].append((l, flt(qte, 6) if qte is not None else None))
    for depot, cases in par_depot.items():
        if cases[0][0].get("defectueux"):
            actuelles = {(r.code, depot): r for r in defectueux.references(depot)}
        else:
            espace = "Hall" if depot != stock.magasin() else inventaire.espace()
            codes = {l["code"] for l, _ in cases}
            actuelles = {(r["code"], r["zone"]): r for r in _stock_par_case(depot, espace, integral, codes)}
        for l, qte in cases:
            ref = actuelles.get((l["code"], l["zone"]))
            attendu = ref["attendu"] if ref else 0
            l["saisies"] = _saisies(l)
            l["saisies"].append(dict(compte=qte, le=le, par=frappe.session.user, attendu=attendu))
            l.update(compte=qte, compte_le=le, attendu=attendu,
                     taux=ref["taux"] if ref and ref["taux"] else l["taux"])


def _confirmation(doc, lignes, changements, le):
    return dict(statut=doc.statut, version=str(doc.modified), le=le,
                quantites={i: lignes[int(i)]["compte"] for i in changements})


@frappe.whitelist(methods=["POST"])
def enregistrer(name, version, quantites, soumettre=0, observations=None, article_defectueux=None, id_envoi=None):
    doc, droits = _charger(name, True)
    if not droits["compteur"]:
        _interdit()
    if doc.statut != OUVERT:
        frappe.throw("Le contrôle a changé. Rechargez la fiche.")
    feuille = json.loads(doc.feuille)
    lignes = feuille["lignes"]
    changements = frappe.parse_json(quantites)
    if not isinstance(changements, dict):
        frappe.throw("Quantités invalides.")
    notes = frappe.parse_json(observations) if observations else {}
    if not isinstance(notes, dict):
        frappe.throw("Observations invalides.")
    # La page sérialise ses envois. Si seule la réponse a été perdue, confirmer le dernier
    # envoi à l'identique, sans ressaisir ni déplacer l'instant du comptage.
    dernier = feuille.pop("dernier_envoi", None)
    envoi = None
    if id_envoi and not frappe.utils.cint(soumettre) and not article_defectueux:
        if not isinstance(id_envoi, str) or len(id_envoi) > 80:
            frappe.throw("Identifiant de saisie invalide.")
        envoi = dict(id=id_envoi, version=version, par=frappe.session.user, quantites=changements, observations=notes)
        if dernier and dernier["envoi"] == envoi:
            return _confirmation(doc, lignes, changements, dernier["le"])
    if str(doc.modified) != version:
        frappe.throw("Le contrôle a changé. Rechargez la fiche.")
    le = str(now_datetime())
    if envoi:
        feuille["dernier_envoi"] = dict(envoi=envoi, le=le)
    _enregistrer_quantites(lignes, changements, type_comptage(doc.mois) == ANNUEL, le)
    for indice, note in notes.items():
        if not str(indice).isdigit() or not 0 <= int(indice) < len(lignes) or not lignes[int(indice)].get("negatif"):
            frappe.throw("Article négatif introuvable.")
        if not isinstance(note, str) or len(note) > 500:
            frappe.throw("Limitez l’observation à 500 caractères.")
        l = lignes[int(indice)]
        if "observations" not in l and l.get("observation"):
            l["observations"] = [dict(observation=l["observation"], le=l.get("observation_le"), par=None)]
        l.update(observation=note.strip(), observation_le=le)
        l.setdefault("observations", []).append(dict(observation=l["observation"], le=le, par=frappe.session.user))
    if article_defectueux:
        defectueux.ajouter_article(feuille, article_defectueux)
    if frappe.utils.cint(soumettre):
        if not _tout_compte(lignes):
            frappe.throw("Renseignez toutes les quantités avant de soumettre.")
        magasin, hall = _cases_controle(type_comptage(doc.mois) == ANNUEL)
        _completer_emplacements(feuille, magasin + hall)
        if _tout_compte(lignes):
            doc.statut = SOUMIS
    doc.feuille = json.dumps(feuille, ensure_ascii=False)
    doc.save(ignore_permissions=True)
    if doc.statut == SOUMIS and doc.validateur:
        _alerter(doc, doc.validateur, "valider")
    return _confirmation(doc, lignes, changements, le)


def _tout_compte(lignes):
    return bool(lignes) and all(l.get("compte") is not None for l in lignes)


@frappe.whitelist(methods=["POST"])
def verifier(name, version, accepter):
    doc, droits = _charger(name, True)
    if not droits["validateur"]:
        _interdit()
    if doc.statut != SOUMIS or str(doc.modified) != version:
        frappe.throw("Rechargez le contrôle pour vérifier sa dernière saisie.")
    if frappe.utils.cint(accepter):
        feuille = json.loads(doc.feuille)
        lignes = feuille["lignes"]
        magasin, hall = _cases_controle(type_comptage(doc.mois) == ANNUEL)
        _completer_zones_articles(feuille, magasin + hall)
        if _tout_compte(lignes):
            for l in lignes:
                l["ecart"] = flt(l["compte"] - l["attendu"], 6)
            lignes_prime = [l for l in lignes if not l.get("defectueux")]
            doc.ecart_net = flt(sum(l["ecart"] * l["taux"] for l in lignes_prime), 3)
            doc.valeur_comptee = flt(sum(l["compte"] * l["taux"] for l in lignes_prime), 3)
            doc.statut, doc.valide_par, doc.valide_le = VALIDE, frappe.session.user, now_datetime()
            inventaires_comptage.preparer(doc, feuille)
        else:
            doc.statut = OUVERT
        doc.feuille = json.dumps(feuille, ensure_ascii=False)
    else:
        doc.statut = OUVERT
    doc.save(ignore_permissions=True)
    if doc.statut == OUVERT:
        _alerter(doc, doc.employee, "reprendre")
    elif feuille.get("recomptages"):
        _alerter(doc, doc.employee, "recompter")
    return {"statut": doc.statut}
