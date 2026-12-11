"""Qui relance la dette de quel client (sa demande du 07/12/2026).

Règle : la dette d'un client est relancée par SON VENDEUR (l'équipe de vente de la fiche client).
Les clients de certains vendeurs sont confiés à quelqu'un d'autre (ceux de Néjib → Salma), et un
client sans vendeur va à la personne réglée (Salma). Tout se règle dans « Config Prime », onglet
« Suivi des paiements ». La page « Relance paiements » montre le responsable de chaque dette et
un résumé par personne (`completer`).

Depuis le 07/12/2026 (sa demande) : un client peut aussi être AFFECTÉ à une personne, depuis la page
« Relance paiements » ou « Retenue à la source » (champ `custom_relance_par` de la fiche client) ;
cette affectation passe avant toute la règle, pour la dette comme pour la retenue à la source.
Pour la retenue, un client non affecté va à la personne réglée pour les retenues, sinon à la
règle de la dette. Les deux pages se filtrent par personne.

Depuis le 10/12/2026 (sa demande) : une COMMANDE dont la valeur livrée dépasse le seuil réglé (500 DT TTC depuis le 11/12/2026, 1 000 avant) est
relancée par la personne qui l'a créée — pour les clients HORS B2B seulement (les groupes Technicien, Quincaillerie,
Compte Pro, Pro Grand Rayon de `clients_b2b.GROUPES_B2B` gardent la règle du client) ; les commandes de certains créateurs sont confiées à quelqu'un d'autre (celles
de Néjib → Salma). La règle se juge commande par commande : un client peut avoir plusieurs responsables, chacun pour
sa part (`repartir`). Un client affecté à la main garde sa personne pour tout. Et on ne relance que ce qui est LIVRÉ :
la dette sur des produits pas encore livrés reste visible (« Pas livré ») mais ne compte ni dans la part à relancer
ni dans le résumé par personne. La part « à rapprocher » (dette qu'on ne sait pas rattacher à une livraison) se
relance, selon la règle du client.

Les fonctions marquées PURE ne lisent rien : elles se testent sans site.
"""

from __future__ import annotations

from collections import defaultdict

import frappe
from frappe.utils import cint, flt, getdate, nowdate

JOURS_RELANCE_DEFAUT = 15
MARQUEUR_PAIEMENT = "[RELANCE-PAIEMENT]"
SANS_RESPONSABLE = "Personne (à régler)"
CHAMP_CLIENT = "custom_relance_par"
SEUIL_CREATEUR_DEFAUT = 500.0
RAISON_CREATEUR = "createur"                # a créé la grosse commande
RAISON_CREATEUR_CONFIE = "createur_confie"  # grosse commande d'un créateur dont les relances sont confiées
MILLIEME = 0.0005


def responsable_de(vendeurs, renvois: dict, employes_des_vendeurs: dict, defaut: str | None, affecte: str | None = None) -> dict:
    """PURE. Le responsable de la dette d'un client → {"employee", "vendeur", "raison"}.
    `affecte` : la personne à qui CE client a été affecté à la main ; elle passe avant tout.
    `vendeurs` : l'équipe de vente du client, dans l'ordre ; `renvois` : {vendeur: employé à qui
    ses clients sont confiés} ; `employes_des_vendeurs` : {vendeur: sa fiche Employé active} ;
    `defaut` : l'employé des clients sans vendeur. Le premier vendeur qui mène à quelqu'un gagne."""
    if affecte:
        return {"employee": affecte, "vendeur": (vendeurs or [None])[0], "raison": "client"}
    for vendeur in vendeurs or []:
        if renvois.get(vendeur):
            return {"employee": renvois[vendeur], "vendeur": vendeur, "raison": "confie"}
        if employes_des_vendeurs.get(vendeur):
            return {"employee": employes_des_vendeurs[vendeur], "vendeur": vendeur, "raison": "vendeur"}
    premier = (vendeurs or [None])[0]
    # Sans vendeur, ou vendeur sans fiche Employé active (parti) : la personne par défaut.
    return {"employee": defaut or None, "vendeur": premier, "raison": "sans_vendeur" if not premier else "vendeur_parti"}


def responsable_commande(createur: str | None, valeur_livree, seuil, renvois_createurs: dict) -> dict | None:
    """PURE. Qui relance UNE commande : celui qui l'a créée (`createur` = sa fiche Employé ACTIVE), ou la personne à
    qui ses commandes sont confiées (`renvois_createurs` : {créateur: employé}), si sa valeur livrée dépasse le seuil.
    None : la commande suit la règle du client (règle arrêtée, commande au seuil ou en dessous, créée par un compte qui
    n'est pas un employé actif)."""
    if not createur or flt(seuil) <= 0 or flt(valeur_livree, 3) <= flt(seuil):
        return None
    if (renvois_createurs or {}).get(createur):
        return {"employee": renvois_createurs[createur], "raison": RAISON_CREATEUR_CONFIE, "createur": createur}
    return {"employee": createur, "raison": RAISON_CREATEUR, "createur": createur}


def regle_commande_applicable(groupe: str | None) -> bool:
    """PURE. La règle « grosse commande → celui qui l'a créée » vaut pour les clients HORS B2B (sa précision du
    10/12/2026 : pas pour Pro Grand Rayon, Compte Pro, Quincaillerie, Technicien) ; un client sans groupe en relève."""
    from customization_app.clients_b2b import GROUPES_B2B

    return (groupe or "") not in GROUPES_B2B


def repartir(relancable, commandes, qui_client: dict, seuil, renvois_createurs: dict, b2b: bool = False) -> list[dict]:
    """PURE. Les parts de la dette À RELANCER d'un client, la plus grosse d'abord :
    [{"employee", "montant", "raison", "commandes", "createurs", "regle_client"}].
    `relancable` : sa dette livrée + à rapprocher (le non livré ne se relance pas) ; `commandes` : ses commandes en
    dette [{"commande", "livree", "valeur_livree", "createur"}] ; `qui_client` : son responsable (`responsable_de`).
    Une grosse commande va à son créateur (ou à qui ses commandes sont confiées), pour sa part LIVRÉE ; le reste
    (petites commandes, part à rapprocher) suit la règle du client. Un client affecté à la main garde tout, et un
    client B2B (`b2b`) aussi suit la règle du client pour tout.
    `raison` d'une part : celle de sa plus grosse portion ; `regle_client` : la raison de la règle du client si la part
    en contient (sinon None)."""
    reste = max(flt(relancable, 3), 0.0)
    parts: dict[str, dict] = {}

    def ajouter(employee, montant, raison, commande=None, createur=None):
        p = parts.setdefault(employee or "", {"employee": employee or "", "montant": 0.0, "raison": raison, "_max": 0.0,
                                              "commandes": [], "createurs": [], "regle_client": None})
        p["montant"] = flt(p["montant"] + montant, 3)
        if montant > p["_max"]:
            p["_max"], p["raison"] = montant, raison
        if commande and commande not in p["commandes"]:
            p["commandes"].append(commande)
        if createur and createur not in p["createurs"]:
            p["createurs"].append(createur)
        if not commande:
            p["regle_client"] = raison

    if (qui_client or {}).get("raison") != "client" and not b2b:
        for c in sorted(commandes or [], key=lambda c: str(c.get("commande") or "")):
            qui = responsable_commande(c.get("createur"), c.get("valeur_livree"), seuil, renvois_createurs)
            montant = min(flt(c.get("livree"), 3), reste)
            if not qui or montant <= MILLIEME:
                continue
            ajouter(qui["employee"], montant, qui["raison"], c.get("commande"), qui["createur"])
            reste = flt(reste - montant, 3)
    if reste > MILLIEME:
        ajouter((qui_client or {}).get("employee"), reste, (qui_client or {}).get("raison"))
    out = sorted(parts.values(), key=lambda p: (-p["montant"], p["employee"]))
    for p in out:
        p.pop("_max", None)
    return out


def commande_pas_livree(v: dict) -> bool:
    """PURE. Une commande en dette dont RIEN de la dette n'est livré : tout est « non livré » (ni livré, ni à
    rapprocher). `v` : sa ventilation ({"livree", "non_livree", "a_rapprocher"})."""
    return (flt(v.get("non_livree"), 3) > 0.009 and flt(v.get("livree"), 3) <= 0.009
            and flt(v.get("a_rapprocher"), 3) <= 0.009)


def piece_pas_livree(commandes_de_la_piece, pas_livrees) -> bool:
    """PURE. Une dette (pièce de paiement) ne se relance pas si elle porte sur des commandes, et que TOUTES ne sont pas
    livrées. Une dette sans commande connue (ou dont une commande est livrée) se relance."""
    commandes = [c for c in commandes_de_la_piece or [] if c]
    return bool(commandes) and all(c in pas_livrees for c in commandes)


def responsable_ras(dette: dict, ras: str | None) -> dict:
    """PURE. Qui réclame le certificat de retenue d'un client : la personne à qui le client est
    affecté, sinon la personne réglée pour les retenues, sinon le responsable de sa dette."""
    if dette.get("raison") == "client" or not ras:
        return dette
    return {"employee": ras, "vendeur": dette.get("vendeur"), "raison": "ras"}


def jours_sans_relance(derniere, jour) -> int | None:
    """PURE. Nombre de jours depuis la dernière relance ; None si le client n'a jamais été relancé."""
    if not derniere:
        return None
    return max((getdate(jour) - getdate(derniere)).days, 0)


def a_relancer(jours: int | None, rythme: int) -> bool:
    """PURE. Jamais relancé, ou dernière relance plus vieille que le rythme réglé."""
    return jours is None or jours > cint(rythme)


def resume_par_responsable(clients: list[dict]) -> list[dict]:
    """PURE. Le résumé par personne, la plus grosse dette d'abord : dette, clients, combien sont à
    relancer (et pour combien), combien n'ont jamais été relancés. `clients` : lignes complétées
    (`responsable`, `responsable_nom`, `total`, `a_relancer`, `jours_sans_relance`)."""
    par = {}
    for c in clients:
        # Depuis le 10/12/2026 un client peut avoir plusieurs responsables (`parts`), chacun compté pour sa part ; un
        # client sans part (tout « Pas livré ») n'est chez personne. Sans `parts` : tout le client à son responsable.
        parts = c.get("parts")
        if parts is None:
            parts = [{"employee": c.get("responsable") or "", "nom": c.get("responsable_nom"), "montant": c.get("total")}]
        for p in parts:
            cle = p.get("employee") or ""
            r = par.setdefault(cle, {"employee": cle, "employee_name": p.get("nom") or SANS_RESPONSABLE,
                                     "dette": 0.0, "clients": 0, "a_relancer": 0, "dette_a_relancer": 0.0, "jamais": 0})
            r["dette"] += flt(p.get("montant"))
            r["clients"] += 1
            if c.get("a_relancer"):
                r["a_relancer"] += 1
                r["dette_a_relancer"] += flt(p.get("montant"))
            if c.get("jours_sans_relance") is None:
                r["jamais"] += 1
    out = sorted(par.values(), key=lambda r: -r["dette"])
    for r in out:
        r["dette"], r["dette_a_relancer"] = flt(r["dette"], 3), flt(r["dette_a_relancer"], 3)
    return out


# --------------------------------------------------------------------------- accès données

def reglage() -> dict:
    """Le réglage de « Config Prime » : {defaut, ras, renvois {vendeur: employé}, jours}."""
    if not frappe.db.exists("DocType", "Config Prime"):
        return {"defaut": None, "ras": None, "renvois": {}, "jours": JOURS_RELANCE_DEFAUT, "seuil_createur": 0.0,
                "renvois_createurs": {}}
    cfg = frappe.get_cached_doc("Config Prime")
    # Champ jamais enregistré (avant la migration qui le pose) : le seuil qu'il a dit, 500 DT (11/12/2026).
    seuil = cfg.get("seuil_commande_createur")
    return {"defaut": cfg.get("paiements_defaut") or None, "ras": cfg.get("paiements_ras") or None,
            "renvois": {l.sales_person: l.employee for l in cfg.get("paiements_renvois") or [] if l.sales_person and l.employee},
            "jours": cint(cfg.get("jours_relance")) or JOURS_RELANCE_DEFAUT,
            "seuil_createur": SEUIL_CREATEUR_DEFAUT if seuil is None else flt(seuil),
            "renvois_createurs": {l.createur: l.employee for l in cfg.get("paiements_renvois_createurs") or []
                                  if l.createur and l.employee}}


def _employes_des_vendeurs() -> dict[str, str]:
    """{vendeur (Sales Person): sa fiche Employé ACTIVE} — par le lien de la fiche vendeur, sinon
    par le nom (la fiche « Sadok Bouziri » n'a pas de lien)."""
    rows = frappe.db.sql("""
        SELECT sp.name AS vendeur, e.name AS employee
        FROM `tabSales Person` sp
        JOIN `tabEmployee` e ON e.status = 'Active' AND (e.name = sp.employee OR (IFNULL(sp.employee, '') = '' AND e.employee_name = sp.name))
        WHERE sp.is_group = 0""", as_dict=True)
    return {r.vendeur: r.employee for r in rows}


def _vendeurs_des_clients(clients: list[str]) -> dict[str, list[str]]:
    if not clients:
        return {}
    out = defaultdict(list)
    for r in frappe.db.sql("""SELECT parent, sales_person FROM `tabSales Team`
                              WHERE parenttype = 'Customer' AND parent IN %s ORDER BY parent, idx""", (tuple(clients),), as_dict=True):
        out[r.parent].append(r.sales_person)
    return out


def _affectations(clients: list[str]) -> dict[str, str]:
    """{client: l'employé ACTIF à qui il a été affecté à la main}. Un employé parti ne compte plus :
    le client retombe dans la règle."""
    if not clients or not frappe.db.has_column("Customer", CHAMP_CLIENT):
        return {}
    return dict(frappe.db.sql(f"""SELECT c.name, c.`{CHAMP_CLIENT}` FROM `tabCustomer` c
                                  JOIN `tabEmployee` e ON e.name = c.`{CHAMP_CLIENT}` AND e.status = 'Active'
                                  WHERE c.name IN %s""", (tuple(clients),)))


def _createurs(commandes) -> dict[str, str]:
    """{commande: la fiche Employé ACTIVE du compte qui l'a créée}. Une commande du site, ou créée par un compte sans
    fiche Employé active (employé parti), n'y figure pas : elle suit la règle du client."""
    commandes = tuple({c for c in commandes or [] if c})
    if not commandes:
        return {}
    return dict(frappe.db.sql("""SELECT so.name, e.name FROM `tabSales Order` so
                                 JOIN `tabEmployee` e ON e.user_id = so.owner AND e.status = 'Active'
                                 WHERE so.name IN %s""", (commandes,)))


def valeurs_livrees(commandes) -> dict[str, float]:
    """{commande: valeur livrée TTC} — ses BL validés, retours déduits, comme la ventilation de la dette livrée
    (`dette_livree_lecture.lire_commandes`), y compris pour une commande déjà soldée."""
    commandes = [c for c in dict.fromkeys(commandes or []) if c]
    if not commandes:
        return {}
    from customization_app.dette_livree_lecture import lire_commandes

    lues = lire_commandes(commandes=commandes, inclure_soldees=True)
    return {c: flt(sum(flt(l.get("montant")) for l in (d.get("livraisons") or [])), 3) for c, d in lues.items()}


def responsables_commandes(commandes, valeurs: dict | None = None) -> dict[str, dict]:
    """{commande: {"employee", "raison", "createur"}} pour les seules commandes au-dessus du seuil réglé, créées par
    un employé actif, d'un client HORS B2B ; les autres suivent la règle du client. `valeurs` : valeurs livrées déjà
    connues (sinon lues). Ne tient pas compte d'un client affecté à la main : à l'appelant de le faire passer avant."""
    r = reglage()
    if flt(r["seuil_createur"]) <= 0:
        return {}
    commandes = tuple({c for c in commandes or [] if c})
    groupes = dict(frappe.db.sql("""SELECT so.name, cu.customer_group FROM `tabSales Order` so
                                    LEFT JOIN `tabCustomer` cu ON cu.name = so.customer
                                    WHERE so.name IN %s""", (commandes,))) if commandes else {}
    createurs = _createurs([c for c in commandes if regle_commande_applicable(groupes.get(c))])
    if not createurs:
        return {}
    valeurs = valeurs if valeurs is not None else valeurs_livrees(list(createurs))
    out = {}
    for c, createur in createurs.items():
        qui = responsable_commande(createur, valeurs.get(c), r["seuil_createur"], r["renvois_createurs"])
        if qui:
            out[c] = qui
    return out


def commandes_pas_livrees(commandes) -> set[str]:
    """Parmi ces commandes, celles en dette dont rien n'est livré (`commande_pas_livree`), selon la ventilation de la
    dette livrée (`politique_paiement.dettes_livrees`)."""
    commandes = tuple({c for c in commandes or [] if c})
    if not commandes:
        return set()
    from customization_app.politique_paiement import dettes_livrees

    return {c for c, d in dettes_livrees(commandes).items() if commande_pas_livree(d.get("ventilation") or {})}


def peut_affecter() -> bool:
    """Affecter un client à quelqu'un : ceux qui règlent les primes (droit d'écrire Config Prime)."""
    return bool(frappe.has_permission("Config Prime", "write"))


def responsables(clients: list[str], pour: str = "dette") -> dict[str, dict]:
    """{client: {"employee", "nom", "raison", "vendeur"}} — qui relance la dette (`pour="dette"`) ou
    réclame le certificat de retenue (`pour="ras"`) de chaque client."""
    clients = sorted({c for c in clients or [] if c})
    r = reglage()
    vendeurs = _vendeurs_des_clients(clients)
    employes = _employes_des_vendeurs()
    affectes = _affectations(clients)
    out = {}
    for c in clients:
        qui = responsable_de(vendeurs.get(c), r["renvois"], employes, r["defaut"], affectes.get(c))
        out[c] = responsable_ras(qui, r["ras"]) if pour == "ras" else qui
    ids = {q["employee"] for q in out.values() if q["employee"]}
    noms = dict(frappe.get_all("Employee", filters={"name": ["in", list(ids)]}, fields=["name", "employee_name"], as_list=True)) if ids else {}
    for q in out.values():
        q["employee"] = q["employee"] or ""
        q["nom"] = noms.get(q["employee"]) or ""
        q["vendeur"] = q["vendeur"] or ""
    return out


def resume_personnes(par_client: dict[str, dict]) -> list[dict]:
    """PURE. Les personnes d'un filtre « Relancé par » : [{employee, nom, clients}], la plus chargée d'abord."""
    par = {}
    for q in par_client.values():
        p = par.setdefault(q.get("employee") or "", {"employee": q.get("employee") or "", "nom": q.get("nom") or SANS_RESPONSABLE, "clients": 0})
        p["clients"] += 1
    return sorted(par.values(), key=lambda p: (-p["clients"], p["nom"]))


@frappe.whitelist()
def pour_clients(customers=None, pour="ras"):
    """Pour une page : le responsable de chaque client de la liste, les personnes du filtre, et si
    l'utilisateur peut affecter un client."""
    if not frappe.has_permission("Customer", "read"):
        frappe.throw(frappe._("Accès non autorisé"), frappe.PermissionError)
    customers = frappe.parse_json(customers) if isinstance(customers, str) else (customers or [])
    pour = "ras" if pour == "ras" else "dette"
    par_client = responsables(list(customers), pour)
    r = reglage()
    defaut = (r["ras"] if pour == "ras" else None) or r["defaut"] or ""
    return {"clients": par_client, "personnes": resume_personnes(par_client), "peut_affecter": peut_affecter(),
            "defaut": {"employee": defaut, "nom": (frappe.db.get_value("Employee", defaut, "employee_name") if defaut else "") or ""}}


@frappe.whitelist()
def affecter(customer, employee=None):
    """Affecte un client à une personne pour ses relances (dette et retenue à la source) ; sans
    `employee`, retire l'affectation : le client revient à la règle de Config Prime."""
    if not peut_affecter():
        frappe.throw(frappe._("Seules les personnes qui règlent les primes peuvent affecter un client."), frappe.PermissionError)
    if not frappe.db.exists("Customer", customer):
        frappe.throw(frappe._("Client introuvable : {0}").format(customer))
    if not frappe.db.has_column("Customer", CHAMP_CLIENT):
        frappe.throw(frappe._("Le champ d'affectation n'existe pas encore sur la fiche client (migration à faire)."))
    employee = (employee or "").strip() or None
    if employee and frappe.db.get_value("Employee", employee, "status") != "Active":
        frappe.throw(frappe._("{0} n'est pas un employé actif.").format(employee))
    frappe.db.set_value("Customer", customer, CHAMP_CLIENT, employee, update_modified=False)
    return {"dette": responsables([customer], "dette")[customer], "ras": responsables([customer], "ras")[customer]}


def _dernieres_relances(clients: list[str]) -> dict[str, object]:
    """{client: date de sa dernière relance de paiement tracée (appel, SMS ou e-mail)}."""
    if not clients:
        return {}
    return dict(frappe.db.sql("""SELECT reference_name, MAX(creation) FROM `tabComment`
                                 WHERE reference_doctype = 'Customer' AND comment_type = 'Comment'
                                   AND reference_name IN %s AND content LIKE %s
                                 GROUP BY reference_name""", (tuple(clients), "%" + MARQUEUR_PAIEMENT + "%")))


def completer(clients: list[dict], jour=None) -> dict:
    """Ajoute à chaque client de la page « Relance paiements » son responsable (`responsable`,
    `responsable_nom`, `responsable_raison`, `vendeur` : celui de la plus grosse part), ses `parts` (qui relance
    quoi, voir `repartir`), `relancable` (sa dette livrée + à rapprocher), `pas_livre`, le nombre de jours depuis sa
    dernière relance et s'il est à relancer (il faut une part à relancer) ; rend {"responsables": résumé par personne,
    "jours": rythme, "seuil_createur", "pas_livre": {clients, montant}, "ras": qui relance les retenues à la source}.
    À appeler APRÈS `politique_paiement.completer_relance` (la ventilation livré / pas livré)."""
    r = reglage()
    jour = jour or nowdate()
    noms = [c["customer"] for c in clients]
    dernieres = _dernieres_relances(noms)
    trouves = responsables(noms, "dette")
    # Les commandes en dette de chaque client, ventilées livré / pas livré par `politique_paiement.completer_relance`
    # (appelé AVANT) : sans cette ventilation (panne), tout le solde se relance, selon la règle du client.
    createurs = _createurs([x.get("commande") for c in clients for x in ((c.get("dette_livree") or {}).get("commandes") or [])])
    seuil = r["seuil_createur"] if r["seuil_createur"] > 0 else 0.0
    parts_par_client = {}
    for c in clients:
        v = c.get("dette_livree")
        if v:
            relancable = flt(flt(v.get("livree")) + flt(v.get("a_rapprocher")), 3)
            pas_livre = flt(v.get("non_livree"), 3)
            commandes = [dict(x, createur=createurs.get(x.get("commande"))) for x in v.get("commandes") or []]
        else:
            relancable, pas_livre, commandes = flt(c.get("total"), 3), 0.0, []
        b2b = not regle_commande_applicable(c.get("customer_group"))
        parts_par_client[c["customer"]] = (relancable, pas_livre,
                                           repartir(relancable, commandes, trouves[c["customer"]], seuil, r["renvois_createurs"], b2b))
    ids = {p["employee"] for _r, _n, parts in parts_par_client.values() for p in parts if p["employee"]}
    ids |= {e for _r, _n, parts in parts_par_client.values() for p in parts for e in p["createurs"]}
    if r["ras"]:
        ids.add(r["ras"])
    noms_employes = {q["employee"]: q["nom"] for q in trouves.values() if q["employee"]}
    manquants = [e for e in ids if e not in noms_employes]
    if manquants:
        noms_employes.update(dict(frappe.get_all("Employee", filters={"name": ["in", manquants]},
                                                 fields=["name", "employee_name"], as_list=True)))
    pas_livre_total = {"clients": 0, "montant": 0.0}
    for c in clients:
        qui = trouves[c["customer"]]
        relancable, pas_livre, parts = parts_par_client[c["customer"]]
        for p in parts:
            p["nom"] = noms_employes.get(p["employee"]) or ""
            p["createurs_noms"] = [noms_employes.get(e) or e for e in p["createurs"]]
        jours = jours_sans_relance(dernieres.get(c["customer"]), jour)
        principal = parts[0] if parts else {"employee": qui["employee"], "nom": qui["nom"], "raison": qui["raison"]}
        c.update({"responsable": principal["employee"], "responsable_nom": principal["nom"],
                  "responsable_raison": principal["raison"], "vendeur": qui["vendeur"], "parts": parts,
                  "relancable": relancable, "pas_livre": pas_livre,
                  "jours_sans_relance": jours, "a_relancer": relancable > 0.009 and a_relancer(jours, r["jours"])})
        if pas_livre > 0.009:
            pas_livre_total["clients"] += 1
            pas_livre_total["montant"] = flt(pas_livre_total["montant"] + pas_livre, 3)
    return {"responsables": resume_par_responsable(clients), "jours": r["jours"], "peut_affecter": peut_affecter(),
            "seuil_createur": seuil, "pas_livre": pas_livre_total,
            "ras": {"employee": r["ras"], "employee_name": noms_employes.get(r["ras"]) or ""} if r["ras"] else None}
