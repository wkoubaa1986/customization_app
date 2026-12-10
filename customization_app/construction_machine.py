"""
Tâche « 🔧 Construction » d'une machine (10/12/2026).

Ses décisions :
- la construction des machines (bi-osmose, osmoseurs industriels, armoires de commande, appareils commerciaux
  transformés — les familles de Config Prime, onglet « Construction de machines ») se suit par une tâche du
  calendrier ;
- la tâche se clôt sur 3 photos de la machine, prises par Sadok (le chef de la tâche), ET sur la transformation
  (reconditionnement : les composants sortent du stock, la machine y entre), faite par Hedi (en renfort) ;
- le délai de la prime de construction court de la commande à la CLÔTURE de cette tâche (rapport_prime) ;
- machine déjà prête : construite d'avance par nous (tâche « Construction » sans commande) → payée quand elle
  est vendue, prime entière ; achetée toute faite → ni tâche ni prime de construction.

La transformation n'est PAS une preuve qu'un code superviseur peut lever : c'est le stock lui-même (même règle
que l'état de la commande dans cloture_tache). Les photos, elles, suivent la règle commune (code possible).

Choix de moi, non confirmés : la tâche naît à la validation de la commande, le jour ouvré suivant à 8 h 30, 2 h ;
seules les familles sans « seulement si transformée » la créent seules (les appareils commerciaux partent souvent
du stock tels quels : tâche créée à la main) ; le stock « prêt » = tout entrepôt, moins ce que les autres
commandes réservent ; qui fait la transformation est noté, pas imposé.
"""
from __future__ import annotations

import datetime as _dt
import re

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime

TYPE = "Construction"
DOCTYPE_TACHE = "Tache de travail"
CHAMP_TRANSFORMATION = "transformation"
CHAMP_MACHINES = "machines_a_construire"
CHAMP_FIN = "construction_finie_le"
PURPOSE = "Repack"
ROLE_CHEF = "Construction"
ROLE_RENFORT = "En renfort"
HEURE_DEBUT = _dt.time(8, 30)
DUREE_MINUTES = 120
PAGE_TRANSFORMATION = "transformation-articles"

#: les photos de clôture (cloture_tache.EXIGENCES) : 3 de la machine finie, prises par le constructeur.
EXIGENCE_PHOTOS = {
    "avant": 0, "apres": 3,
    "slots": [
        {"label": "Machine finie — vue de face", "champ": "apres"},
        {"label": "Machine finie — raccordements (côté / arrière)", "champ": "apres"},
        {"label": "Machine en marche — manomètre ou TDS visible", "champ": "apres"},
    ],
}


# --------------------------------------------------------------------------- règles pures


def a_construire(demandees: dict, disponibles: dict) -> dict:
    """PURE. Ce qu'il reste à construire pour une commande : {article: quantité demandée − déjà prête}.
    `disponibles` : la quantité prête pour CETTE commande (le stock moins ce que les autres commandes réservent).
    Les articles entièrement couverts sont absents."""
    out = {}
    for code, qte in (demandees or {}).items():
        manque = flt(qte) - max(flt((disponibles or {}).get(code)), 0.0)
        if manque > 0:
            out[code] = flt(manque, 3)
    return out


def texte_machines(machines: dict) -> str:
    """PURE. {"OsI-Bi-800": 1.0} → « 1 × OsI-Bi-800 » (une ligne par machine, quantités sans décimales inutiles)."""
    return "\n".join(f"{_qte(q)} × {code}" for code, q in (machines or {}).items() if flt(q) > 0)


def lire_machines(texte: str | None) -> dict:
    """PURE. L'inverse de `texte_machines` ; les lignes illisibles sont ignorées."""
    out = {}
    for ligne in (texte or "").splitlines():
        m = re.match(r"\s*([\d.,]+)\s*[×x]\s*(\S.*?)\s*$", ligne)
        if m:
            code = m.group(2)
            out[code] = flt(out.get(code)) + flt(m.group(1).replace(",", "."))
    return out


def manques(attendues: dict, produites: dict) -> dict:
    """PURE. Les machines attendues que la transformation ne produit pas (ou pas assez) : {article: quantité manquante}."""
    out = {}
    for code, qte in (attendues or {}).items():
        reste = flt(qte) - flt((produites or {}).get(code))
        if reste > 1e-9:
            out[code] = flt(reste, 3)
    return out


def jour_ouvre_suivant(jour) -> _dt.date:
    """PURE. Le lendemain, en sautant le dimanche."""
    j = getdate(jour) + _dt.timedelta(days=1)
    return j + _dt.timedelta(days=1) if j.weekday() == 6 else j


def echeance(date_commande, jours_100) -> _dt.date | None:
    """PURE. Dernier jour pour finir la construction et garder la prime entière (None : pas de délai réglé)."""
    if not date_commande or cint(jours_100) <= 0:
        return None
    return getdate(date_commande) + _dt.timedelta(days=cint(jours_100))


def _qte(q) -> str:
    q = flt(q, 3)
    return str(int(q)) if q == int(q) else str(q).replace(".", ",")


# --------------------------------------------------------------------------- réglages


def _config_prime():
    if not frappe.db.exists("DocType", "Config Prime"):
        return None
    return frappe.get_cached_doc("Config Prime")


def regles_machines() -> dict:
    """{"groupes": {groupe: règle}, "articles": {article: règle}} — les machines « construites chez nous »."""
    from customization_app import rapport_prime as RP

    cfg = _config_prime()
    if not cfg:
        return {"groupes": {}, "articles": {}}
    return RP._config_construction(cfg).get("machines") or {"groupes": {}, "articles": {}}


def equipe() -> tuple[str | None, list[str]]:
    """(le constructeur, ceux en renfort) d'après Config Prime → « Qui est payé » : rôle « Construction » pour le chef
    (le premier), « En renfort » pour l'aide. Seuls les employés actifs."""
    cfg = _config_prime()
    lignes = [l for l in (cfg.get("construction_employes") or []) if l.employee] if cfg else []
    actifs = set(frappe.get_all("Employee", filters={"status": "Active",
                                                      "name": ["in", [l.employee for l in lignes] or [""]]},
                                pluck="name"))
    chef = next((l.employee for l in lignes if l.role == ROLE_CHEF and l.employee in actifs), None)
    renforts = []
    for l in lignes:
        if l.role == ROLE_RENFORT and l.employee in actifs and l.employee != chef and l.employee not in renforts:
            renforts.append(l.employee)
    return chef, renforts


def _regle_de(item_code: str, regles: dict, groupe: str | None = None) -> dict | None:
    from customization_app import rapport_prime as RP

    if groupe is None:
        groupe = frappe.db.get_value("Item", item_code, "item_group")
    return RP.regle_machine(groupe, item_code, regles)


def machines_de_commande(commande, seulement_auto: bool = False) -> tuple[dict, dict]:
    """({article: quantité}, {article: règle}) des machines construites chez nous dans la commande.
    `seulement_auto` : sans les familles « seulement si transformée » (créées à la main)."""
    regles = regles_machines()
    if not (regles.get("groupes") or regles.get("articles")):
        return {}, {}
    lignes = frappe.db.sql("""
        SELECT soi.item_code, COALESCE(it.item_group, soi.item_group) AS item_group, SUM(soi.stock_qty) AS qte
        FROM `tabSales Order Item` soi LEFT JOIN `tabItem` it ON it.name = soi.item_code
        WHERE soi.parent = %s AND IFNULL(it.is_stock_item, 0) = 1
        GROUP BY soi.item_code, COALESCE(it.item_group, soi.item_group) ORDER BY MIN(soi.idx)
    """, (commande,), as_dict=True)
    machines, par_article = {}, {}
    for l in lignes:
        regle = _regle_de(l.item_code, regles, l.item_group)
        if not regle or (seulement_auto and regle.get("transformee")):
            continue
        machines[l.item_code] = flt(machines.get(l.item_code)) + flt(l.qte)
        par_article[l.item_code] = regle
    return machines, par_article


def disponibles_pour(commande: str, articles: list[str]) -> dict:
    """{article: quantité prête pour CETTE commande} : le stock de tous les entrepôts moins ce que les AUTRES
    commandes réservent (la réservation de cette commande est déjà dans le Bin quand on la valide)."""
    if not articles:
        return {}
    bins = {r.item_code: r for r in frappe.db.sql("""
        SELECT item_code, SUM(actual_qty) AS stock, SUM(reserved_qty) AS reserve
        FROM `tabBin` WHERE item_code IN %s GROUP BY item_code
    """, (tuple(articles),), as_dict=True)}
    a_elle = {r.item_code: flt(r.reste) for r in frappe.db.sql("""
        SELECT soi.item_code, SUM(GREATEST(soi.stock_qty - IFNULL(soi.delivered_qty, 0) * IFNULL(soi.conversion_factor, 1), 0)) AS reste
        FROM `tabSales Order Item` soi JOIN `tabSales Order` so ON so.name = soi.parent
        WHERE soi.parent = %s AND so.docstatus = 1 AND soi.item_code IN %s GROUP BY soi.item_code
    """, (commande, tuple(articles)), as_dict=True)}
    out = {}
    for code in articles:
        b = bins.get(code)
        if not b:
            out[code] = 0.0
            continue
        autres = max(flt(b.reserve) - a_elle.get(code, 0.0), 0.0)
        out[code] = max(flt(b.stock) - autres, 0.0)
    return out


# --------------------------------------------------------------------------- création à la validation de la commande


def taches_de_commande(commande: str) -> list[str]:
    return frappe.get_all(DOCTYPE_TACHE, filters={"commande_client": commande, "custom_type_dintervention": TYPE,
                                                  "status": ["!=", "Cancelled"]}, pluck="name")


def sur_commande_validee(doc, method=None):
    """Sales Order on_submit : une tâche « Construction » pour les machines qui ne sont pas déjà prêtes.
    Ne bloque JAMAIS la vente : une erreur est journalisée et dite, la commande reste validée."""
    try:
        _creer_pour_commande(doc)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "construction_machine.sur_commande_validee")
        frappe.msgprint(_("La tâche de construction de la machine n'a pas pu être créée : créez-la à la main "
                          "dans le calendrier (type « Construction »)."), indicator="orange", alert=True)


def _creer_pour_commande(doc):
    if not frappe.get_meta(DOCTYPE_TACHE).has_field(CHAMP_TRANSFORMATION):
        return None                                  # migration pas encore faite
    machines, regles = machines_de_commande(doc.name, seulement_auto=True)
    if not machines or taches_de_commande(doc.name):
        return None
    prets = disponibles_pour(doc.name, list(machines))
    reste = a_construire(machines, prets)
    servies = {c: min(flt(q), prets.get(c, 0.0)) for c, q in machines.items() if prets.get(c, 0.0) > 0}
    if servies:
        _commenter("Sales Order", doc.name, _("✅ Machine(s) déjà prête(s) en stock : {0} — pas de construction "
                                              "pour celle(s)-ci.").format(", ".join(
                                                  f"{_qte(q)} × {c}" for c, q in servies.items())))
    if not reste:
        return None
    # L'échéance de la prime entière : le délai le plus court parmi les machines à construire (0 : pas de délai réglé).
    delais = [cint(((regles.get(c) or {}).get("delais") or (0,))[0]) for c in reste]
    jours = min([j for j in delais if j > 0], default=0)
    tache = creer_tache(doc, reste, echeance(doc.transaction_date, jours))
    _commenter("Sales Order", doc.name, _("🔧 Tâche de construction créée : {0} ({1}).").format(
        tache, ", ".join(f"{_qte(q)} × {c}" for c, q in reste.items())))
    return tache


def creer_tache(commande_doc, machines: dict, fin_prime=None) -> str:
    """La tâche « Construction » d'une commande : Sadok chef, Hedi en renfort, au local, le jour ouvré suivant."""
    chef, renforts = equipe()
    if not chef:
        frappe.throw(_("Config Prime → Construction de machines : aucun employé actif au rôle « Construction »."))
    jour = jour_ouvre_suivant(getdate(commande_doc.transaction_date) if getdate(commande_doc.transaction_date)
                              >= getdate() else getdate())
    debut = _dt.datetime.combine(jour, HEURE_DEBUT)
    nom_chef = frappe.db.get_value("Employee", chef, "employee_name") or chef
    client = commande_doc.get("customer_name") or commande_doc.get("customer")
    liste = ", ".join(f"{_qte(q)} × {c}" for c, q in machines.items())
    delai = (_(" — prime entière si finie le {0} au plus tard").format(fin_prime.strftime("%d/%m"))
             if fin_prime else "")
    tache = frappe.get_doc({
        "doctype": DOCTYPE_TACHE,
        "custom_type_dintervention": TYPE,
        "custom_choix_du_staff": chef,
        "custom_client": commande_doc.get("customer"),
        "nom_client": client,
        "commande_client": commande_doc.name,
        "dans_local": "Oui",
        "starts_on": debut,
        "ends_on": debut + _dt.timedelta(minutes=DUREE_MINUTES),
        "status": "Open",
        CHAMP_MACHINES: texte_machines(machines),
        "subject": _("🔧 Construction : {0} — commande {1}{2}").format(liste, commande_doc.name, delai),
        "titre": "%s\n🔧 %s: Client: %s\n%s" % (_("Atelier"), TYPE, client, nom_chef),
        "renfort": [{"employe": e} for e in renforts],
    })
    tache.flags.duree_fixee = True
    tache.flags.ignore_permissions = True
    tache.insert()
    return tache.name


def _commenter(doctype, name, texte):
    frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": doctype,
                    "reference_name": name, "content": texte}).insert(ignore_permissions=True)


# --------------------------------------------------------------------------- transformation et clôture


def machines_attendues(doc) -> dict:
    """Ce que la transformation doit produire : les machines notées sur la tâche, sinon celles de sa commande
    (toutes familles), sinon rien (construction pour le stock : au moins une machine de la liste)."""
    machines = lire_machines(doc.get(CHAMP_MACHINES))
    if not machines and doc.get("commande_client"):
        machines, _r = machines_de_commande(doc.get("commande_client"))
    return machines


def produites_par(stock_entry: str) -> dict:
    """{article: quantité} entrée en stock par ce reconditionnement."""
    out = {}
    for r in frappe.db.sql("""
        SELECT item_code, SUM(transfer_qty) AS qte FROM `tabStock Entry Detail`
        WHERE parent = %s AND IFNULL(t_warehouse, '') != '' AND IFNULL(s_warehouse, '') = '' GROUP BY item_code
    """, (stock_entry,), as_dict=True):
        out[r.item_code] = flt(r.qte)
    return out


def etat_transformation(doc) -> dict:
    """Pour l'écran de clôture : la transformation est-elle faite, produit-elle les machines attendues ?"""
    nom = doc.get(CHAMP_TRANSFORMATION)
    attendues = machines_attendues(doc)
    renforts = [r.employe for r in (doc.get("renfort") or [])]
    qui = ", ".join(frappe.db.get_value("Employee", e, "employee_name") or e for e in renforts) or None
    etat = {"requise": True, "nom": nom, "ok": False, "qui": qui, "par": None,
            "attendues": texte_machines(attendues), "manques": "", "message": ""}
    if not nom:
        etat["message"] = _("à faire")
        return etat
    se = frappe.db.get_value("Stock Entry", nom, ["docstatus", "purpose", "owner"], as_dict=True)
    if not se or se.docstatus != 1 or se.purpose != PURPOSE:
        etat["message"] = _("{0} n'est pas un reconditionnement validé").format(nom)
        return etat
    etat["par"] = frappe.db.get_value("User", se.owner, "full_name") or se.owner
    produites = produites_par(nom)
    if attendues:
        reste = manques(attendues, produites)
        if reste:
            etat["manques"] = texte_machines(reste)
            etat["message"] = _("ne produit pas : {0}").format(etat["manques"].replace("\n", ", "))
            return etat
    elif not _une_machine_parmi(produites):
        etat["message"] = _("ne produit aucune machine de la liste « Construction de machines »")
        return etat
    etat["ok"] = True
    return etat


def _une_machine_parmi(produites: dict) -> bool:
    regles = regles_machines()
    return any(_regle_de(code, regles) for code in produites)


def verifier_cloture(doc):
    """Appelée au PASSAGE à Completed (cloture_tache.verifier_photos_cloture), avant toute dispense : sans
    transformation qui produit la machine, pas de clôture. Pose la date de fin de construction."""
    etat = etat_transformation(doc)
    if not etat["ok"]:
        frappe.throw(
            _("🔄 Transformation de la machine : {0}. Sans elle, la tâche ne se clôt pas — {1} la fait avec le bouton "
              "« 🔄 Faire la transformation » du dialogue de clôture. Le code superviseur ne la remplace pas.")
            .format(etat["message"], etat["qui"] or _("le magasinier")),
            title=_("Transformation manquante"))
    if frappe.get_meta(DOCTYPE_TACHE).has_field(CHAMP_FIN):
        doc.set(CHAMP_FIN, now_datetime())


@frappe.whitelist()
def contexte_transformation(tache):
    """Pour la page Transformation d'articles ouverte depuis la tâche : les machines à obtenir et les composants
    proposés (modèle de transformation de la machine, sinon composants de son bundle). Rien n'est écrit."""
    from customization_app import transformation_articles as TA

    frappe.has_permission(DOCTYPE_TACHE, "read", doc=tache, throw=True)
    TA._verifier_acces()
    doc = frappe.get_doc(DOCTYPE_TACHE, tache)
    if doc.get("custom_type_dintervention") != TYPE:
        frappe.throw(_("{0} n'est pas une tâche de construction.").format(tache))
    attendues = machines_attendues(doc)
    obtenus = [{"item_code": c, "qty": flt(q)} for c, q in attendues.items()]
    consommes, sources = [], []
    modeles = TA.modeles()
    for code, qte in attendues.items():
        modele = next((m for m in modeles if any(o["item_code"] == code for o in m["obtenus"])), None)
        if modele:
            unite = next(flt(o["qty"]) for o in modele["obtenus"] if o["item_code"] == code) or 1.0
            facteur = flt(qte) / unite
            consommes += [{"item_code": l["item_code"], "qty": flt(flt(l["qty"]) * facteur, 3),
                           "warehouse": l.get("warehouse")} for l in modele["consommes"]]
            sources.append(_("modèle « {0} »").format(modele["nom"]))
            continue
        lignes = TA.composants(code)
        if lignes:
            consommes += [{"item_code": l["item_code"], "qty": flt(flt(l["qty"]) * flt(qte), 3)} for l in lignes]
            sources.append(_("composants du bundle {0}").format(code))
    return {"tache": tache, "commande": doc.get("commande_client"), "client": doc.get("nom_client"),
            "obtenus": obtenus, "consommes": consommes, "sources": sources,
            "transformation": doc.get(CHAMP_TRANSFORMATION)}


def lier_transformation(tache: str, stock_entry: str):
    """Après la validation du reconditionnement depuis la page : la tâche le garde, avec une trace nominative."""
    frappe.has_permission(DOCTYPE_TACHE, "read", doc=tache, throw=True)
    if frappe.db.get_value(DOCTYPE_TACHE, tache, "custom_type_dintervention") != TYPE:
        frappe.throw(_("{0} n'est pas une tâche de construction.").format(tache))
    ancien = frappe.db.get_value(DOCTYPE_TACHE, tache, CHAMP_TRANSFORMATION)
    frappe.db.set_value(DOCTYPE_TACHE, tache, CHAMP_TRANSFORMATION, stock_entry, update_modified=False)
    qui = frappe.db.get_value("User", frappe.session.user, "full_name") or frappe.session.user
    texte = _("🔄 Transformation {0} faite par {1}.").format(stock_entry, qui)
    if ancien and ancien != stock_entry:
        texte += " " + _("(remplace {0})").format(ancien)
    _commenter(DOCTYPE_TACHE, tache, texte)

