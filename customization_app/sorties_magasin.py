"""Sorties du Magasin — approbation des BL par le MAGASINIER PRINCIPAL (demande du 27/10/2026).

Un BL qui contient des articles du Magasin (Server Script « Verif BL du magasin » → `custom_requires_store_approval`)
reste « En attente validation magasin » (workflow « Validation Magasin », en base) jusqu'à son approbation.
Jusqu'ici n'importe qui pouvait approuver (patch workflow_bl_approve_tous du 27/08). Désormais :
- APPROUVER et REJETER sont réservés au rôle « Magasinier principal » (Hedi ibidhii et Wassim Koubaa, posés par le
  patch ensure_sorties_magasin) ;
- le magasinier EN TITRE (employé du réglage « responsable magasin », Hedi) est PRÉVENU de façon intrusive : cloche du
  Desk, événement temps réel, et un bandeau rouge en haut de toutes ses pages tant qu'un BL attend
  (public/js/bl_magasin_alerte.js), plus une relance quotidienne — les autres magasiniers principaux approuvent sans
  être alertés ;
- en son absence, n'importe quel employé peut faire une « Sortie exceptionnelle » (action du workflow ouverte à tous,
  bouton de l'onglet BL de la page Stock) : le BL est validé, le stock sort, et la sortie est TRACÉE sur le BL
  (`custom_sortie_verification` = « À vérifier », sorti par, le). Le magasinier retrouve ces sorties dans l'onglet BL
  et les vérifie à son retour : « Conforme » ou « Écart » (note), l'employé étant prévenu d'un écart.
Un BL approuvé par un magasinier principal n'est pas à vérifier.

RETOURS (31/12/2026, « si moi je fais un retour, comment Hedi valide derrière ? ») : un BL de retour dont les articles
rentrent au local, validé par quelqu'un d'autre que le magasinier en titre, passe par la même vérification : le stock
rentre tout de suite, le magasinier compte, puis « Conforme » ou « Écart ». Tout suit le POSTE, jamais un nom : le
remplaçant de Hedi = le rôle Magasinier principal + l'employé du réglage « responsable magasin ».
"""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe import _
from frappe.model.workflow import apply_workflow, get_transitions
from frappe.utils import add_days, cint, flt, get_datetime, now_datetime

from customization_app import stock_entrepots as S

ROLE_PRINCIPAL = "Magasinier principal"
PRINCIPAUX_DEFAUT = ("hedi.ibidhi@gmail.com", "koubaawassim@gmail.com")
WORKFLOW = "Validation Magasin"
EN_ATTENTE, APPROUVE, REJETE = "En attente validation magasin", "Approved", "Rejected"
ACTION_APPROUVER, ACTION_REJETER, ACTION_EXCEPTIONNELLE = "Approve", "Reject", "Sortie exceptionnelle"
A_VERIFIER, CONFORME, ECART = "À vérifier", "Conforme", "Écart"
CHAMP_FLAG = "custom_requires_store_approval"
CHAMP_VERIF = "custom_sortie_verification"
CHAMP_SORTI_PAR, CHAMP_SORTI_LE = "custom_sorti_par", "custom_sorti_le"
CHAMP_VERIFIE_PAR, CHAMP_VERIFIE_LE, CHAMP_NOTE = "custom_verifie_par", "custom_verifie_le", "custom_verification_note"
EVENEMENT = "sm_bl_magasin"
LIMITE_HISTO = 30
RELANCE_APPROBATION_H = 4      # relance quotidienne : BL en attente depuis plus de 4 h
RELANCE_VERIFICATION_J = 2     # sorties exceptionnelles non vérifiées depuis plus de 2 jours


# ── Accès ─────────────────────────────────────────────────────────────────────

def principaux() -> list[str]:
    """Les utilisateurs actifs qui portent le rôle Magasinier principal."""
    porteurs = frappe.get_all("Has Role", filters={"role": ROLE_PRINCIPAL, "parenttype": "User"}, pluck="parent")
    if not porteurs:
        return []
    return frappe.get_all("User", filters={"name": ["in", porteurs], "enabled": 1}, pluck="name", order_by="name")


def magasinier_en_titre() -> str | None:
    """L'utilisateur du poste : l'employé du réglage « responsable magasin », s'il porte le rôle."""
    emp = frappe.db.get_single_value(S.CONFIG, "responsable_verification")
    user = frappe.db.get_value("Employee", emp, "user_id") if emp else None
    return user if user and user in principaux() else None


def alertes_pour() -> list[str]:
    """Qui reçoit le bandeau, la cloche et les relances : le MAGASINIER EN TITRE seulement — l'employé du réglage
    « responsable magasin » (Config Stock Entrepot, Hedi), s'il porte le rôle. Wassim, lui aussi magasinier principal,
    garde le droit d'approuver sans être alerté (« pour moi je veux pas avoir ça », 27/10). Réglage vide ou employé
    sans le rôle : tous les magasiniers principaux."""
    user = magasinier_en_titre()
    return [user] if user else principaux()


def est_principal(user: str | None = None) -> bool:
    """Rôle réellement posé sur la fiche User (pas `frappe.get_roles`, qui donne TOUS les rôles à Administrator :
    « seulement Hedi et moi », 27/10) — Administrator est donc un employé comme un autre ici."""
    return bool(frappe.db.exists("Has Role", {"parent": user or frappe.session.user, "parenttype": "User",
                                              "role": ROLE_PRINCIPAL}))


def _principal():
    if not est_principal():
        frappe.throw(_("Réservé au magasinier principal ({0}).").format(ROLE_PRINCIPAL), frappe.PermissionError)


def _champs() -> bool:
    return frappe.db.has_column("Delivery Note", CHAMP_VERIF)


# ── Hooks Delivery Note ───────────────────────────────────────────────────────

def _concerne(doc) -> bool:
    return bool(cint(doc.get(CHAMP_FLAG))) and not cint(doc.get("is_return")) and _champs()


def delivery_note_on_update(doc, method=None):
    """after_insert / on_update : un BL du Magasin qui ENTRE en attente d'approbation → le magasinier est prévenu."""
    if doc.docstatus != 0 or doc.get("workflow_state") != EN_ATTENTE or not _concerne(doc):
        return
    avant = doc.get_doc_before_save() if method == "on_update" else None
    if avant is not None and avant.get("workflow_state") == EN_ATTENTE:
        return
    _prevenir(alertes_pour(), _("🧾 BL {0} ({1}) à approuver : {2} article(s) du Magasin")
              .format(doc.name, doc.get("customer_name") or doc.customer, len(doc.items)), doc.name)


def delivery_note_on_submit(doc, method=None):
    """on_submit : qui a fait sortir les articles. Un magasinier principal = approbation normale ; quelqu'un
    d'autre (sortie exceptionnelle, ou validation automatique de la caisse / d'un retour Aramex) = sortie À VÉRIFIER."""
    if cint(doc.get("is_return")):
        return _retour_rentre(doc)
    if not _concerne(doc):
        return
    user = frappe.session.user
    valeurs = {CHAMP_SORTI_PAR: user, CHAMP_SORTI_LE: now_datetime()}
    if est_principal(user):
        valeurs[CHAMP_VERIF] = None
        doc.db_set(valeurs, update_modified=False)
        return
    valeurs[CHAMP_VERIF] = A_VERIFIER
    doc.db_set(valeurs, update_modified=False)
    doc.add_comment("Comment", _("Sortie exceptionnelle : BL validé par {0} sans le magasinier principal — à vérifier.")
                    .format(frappe.utils.get_fullname(user)))
    _prevenir([u for u in alertes_pour() if u != user],
              _("⚠️ Sortie exceptionnelle {0} par {1} : {2} article(s) à vérifier")
              .format(doc.name, frappe.utils.get_fullname(user), len(doc.items)), doc.name)


def _au_local(doc) -> int:
    """Combien d'articles suivis en stock rentrent là où le magasinier travaille (Magasin, Hall, défectueux).
    Un retour vers un véhicule ne passe pas devant lui."""
    lignes = [*doc.items, *(doc.get("packed_items") or [])]
    local = {w for w in {l.warehouse for l in lignes if l.warehouse}
             if S.categorie(w) in (S.CAT_MAGASIN, S.HALL, S.DEFECTUEUX)}
    codes = {l.item_code for l in lignes if l.warehouse in local}
    return frappe.db.count("Item", {"name": ["in", list(codes)], "is_stock_item": 1}) if codes else 0


def _retour_rentre(doc):
    """on_submit d'un BL de retour : à vérifier s'il n'est pas fait par le magasinier en titre. La pièce reprise d'un
    échange n'est pas concernée : il l'a confirmée en approuvant le BL (ou le BL est lui-même à vérifier)."""
    if not _champs():
        return
    user, titulaires = frappe.session.user, alertes_pour()
    echange = doc.get("custom_echange_de") or doc.flags.retour_echange
    nb = 0 if echange or not titulaires or user in titulaires else _au_local(doc)
    # ERPNext recopie ces champs depuis le BL livré : toujours les réécrire.
    doc.db_set({CHAMP_VERIF: A_VERIFIER if nb else None, CHAMP_SORTI_PAR: user if nb else None,
                CHAMP_SORTI_LE: now_datetime() if nb else None, CHAMP_VERIFIE_PAR: None, CHAMP_VERIFIE_LE: None,
                CHAMP_NOTE: (doc.get("instructions") or "").strip() or None if nb else None}, update_modified=False)
    if nb:
        _prevenir(titulaires, _("↩️ Retour {0} ({1}) enregistré par {2} : {3} article(s) à vérifier")
                  .format(doc.name, doc.get("customer_name") or doc.customer, frappe.utils.get_fullname(user), nb), doc.name)


def _prevenir(users: list[str], sujet: str, name: str):
    """Cloche du Desk + rafraîchissement en direct (bandeau et onglet BL). Jamais bloquant."""
    for user in users:
        try:
            log = {"doctype": "Notification Log", "for_user": user, "type": "Alert", "subject": sujet}
            if name:
                log.update({"document_type": "Delivery Note", "document_name": name})
            frappe.get_doc(log).insert(ignore_permissions=True)
            frappe.publish_realtime(EVENEMENT, {"name": name}, user=user, after_commit=True)
        except Exception:
            frappe.log_error(frappe.get_traceback(), "sorties_magasin: notification")


# ── Lecture ───────────────────────────────────────────────────────────────────

def _lignes(names: list[str]) -> dict[str, list[dict]]:
    if not names:
        return {}
    rows = frappe.get_all("Delivery Note Item", filters={"parent": ["in", names]},
                          fields=["parent", "item_code", "item_name", "qty", "uom", "warehouse", "against_sales_order"],
                          order_by="parent, idx")
    codes = list({r.item_code for r in rows})
    images = S._images(codes)
    # Stock de l'entrepôt de sortie, pour les articles suivis en stock : « stock après la sortie » (le BL validé a
    # déjà sorti la quantité ; pour un BL en attente, on montre stock actuel → après).
    suivis = set(frappe.get_all("Item", filters={"name": ["in", codes], "is_stock_item": 1}, pluck="name"))
    stocks = {(b.item_code, b.warehouse): flt(b.actual_qty, 6) for b in frappe.get_all(
        "Bin", filters={"item_code": ["in", list(suivis) or [""]], "warehouse": ["in", list({r.warehouse for r in rows if r.warehouse}) or [""]]},
        fields=["item_code", "warehouse", "actual_qty"])} if suivis else {}
    out = {}
    for r in rows:
        suivi = r.item_code in suivis
        out.setdefault(r.parent, []).append({"item_code": r.item_code, "item_name": r.item_name, "qte": flt(r.qty, 6),
                                             "uom": r.uom, "entrepot": r.warehouse, "image": images.get(r.item_code),
                                             "commande": r.against_sales_order, "suivi": suivi,
                                             "stock": stocks.get((r.item_code, r.warehouse), 0.0) if suivi else None})
    return out


def _reprises(entetes, lignes: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Par BL EN ATTENTE, les pièces que l'échange reprendra à l'approbation (BL retour automatique,
    cf. retour_echange) : article, quantité, entrepôt d'ENTRÉE et stock avant → après. Vide sans
    article d'échange. C'est ce que le magasinier doit voir et confirmer AVANT d'approuver : la pièce
    remise sort, la pièce reprise rentre, et les deux doivent être physiquement en main (demande du 29/10)."""
    from customization_app import retour_echange as RE
    attente = [e.name for e in entetes if e.docstatus == 0]
    codes = list({l["item_code"] for n in attente for l in lignes.get(n, [])})
    bundles = RE._bundles(codes) if codes else {}
    if not RE.bundles_echange(bundles):
        return {}
    brut = {n: RE.pieces_reprises([{"item_code": l["item_code"], "qty": l["qte"], "warehouse": l["entrepot"]}
                                   for l in lignes.get(n, [])], bundles) for n in attente}
    pieces = list({r["item_code"] for rs in brut.values() for r in rs})
    if not pieces:
        return {}
    infos = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", pieces]},
                                               fields=["name", "item_name", "stock_uom", "is_stock_item"])}
    images = S._images(pieces)
    entrepots = list({r["warehouse"] for rs in brut.values() for r in rs if r["warehouse"]}) or [""]
    stocks = {(b.item_code, b.warehouse): flt(b.actual_qty, 6) for b in frappe.get_all(
        "Bin", filters={"item_code": ["in", pieces], "warehouse": ["in", entrepots]},
        fields=["item_code", "warehouse", "actual_qty"])}
    out = {}
    for n, rs in brut.items():
        for r in rs:
            i = infos.get(r["item_code"]) or frappe._dict()
            suivi = bool(i.get("is_stock_item"))
            out.setdefault(n, []).append({"item_code": r["item_code"], "item_name": i.get("item_name"),
                                          "qte": flt(r["qty"], 6), "uom": i.get("stock_uom"), "entrepot": r["warehouse"],
                                          "image": images.get(r["item_code"]), "suivi": suivi,
                                          "stock": stocks.get((r["item_code"], r["warehouse"]), 0.0) if suivi else None})
    return out


def echange_a_confirmer(reprises: list[dict] | None, confirme) -> bool:
    """Vrai quand l'approbation doit être refusée : le BL reprend une pièce et le magasinier n'a pas
    confirmé (popup de la page Stock : pièce sortie ET pièce reprise)."""
    return bool(reprises) and not cint(confirme)


CHAMPS_BL = ["name", "customer", "customer_name", "posting_date", "creation", "owner", "workflow_state", "docstatus",
             "custom_commande", "custom_livré_par", "is_return", "return_against", CHAMP_VERIF, CHAMP_SORTI_PAR, CHAMP_SORTI_LE,
             CHAMP_VERIFIE_PAR, CHAMP_VERIFIE_LE, CHAMP_NOTE]


def _taches_futures(commandes: list[str]) -> dict[str, dict]:
    """Par commande, sa prochaine tâche OUVERTE dans le futur (starts_on > maintenant) : un BL dont la commande a
    encore une tâche à venir n'est pas urgent — la carte est jaune, pas rouge (demande du 27/10)."""
    if not commandes:
        return {}
    rows = frappe.get_all("Tache de travail", filters={"commande_client": ["in", commandes], "status": "Open",
                                                      "starts_on": [">", now_datetime()]},
                          fields=["name", "commande_client", "starts_on", "custom_choix_du_staff", "custom_type_dintervention"],
                          order_by="starts_on asc")
    out = {}
    for t in rows:
        if t.commande_client not in out:
            out[t.commande_client] = {"name": t.name, "quand": str(t.starts_on)[:16], "type": t.custom_type_dintervention,
                                      "employe": frappe.db.get_value("Employee", t.custom_choix_du_staff, "employee_name")
                                      if t.custom_choix_du_staff else None}
    return out


def _bls(filtres: dict, order_by: str = "creation asc", limite: int | None = None) -> list[dict]:
    entetes = frappe.get_all("Delivery Note", filters=filtres, fields=CHAMPS_BL, order_by=order_by, limit=limite)
    lignes = _lignes([e.name for e in entetes])
    reprises = _reprises(entetes, lignes)
    noms = {}
    def nom(u):
        if u and u not in noms:
            noms[u] = frappe.utils.get_fullname(u)
        return noms.get(u)
    commandes = {e.name: e.custom_commande or next((l["commande"] for l in lignes.get(e.name, []) if l["commande"]), None)
                 for e in entetes}
    futures = _taches_futures(list({c for e, c in commandes.items() if c and
                                    next(x for x in entetes if x.name == e).docstatus == 0})) if entetes else {}
    out = []
    for e in entetes:
        ls = lignes.get(e.name, [])
        if e.is_return:                          # un retour porte des quantités négatives : on montre ce qui rentre
            ls = [{**l, "qte": -l["qte"]} for l in ls]
        commande = commandes[e.name]
        livre = frappe.db.get_value("Employee", e.get("custom_livré_par"), "employee_name") if e.get("custom_livré_par") else None
        quand = e.get(CHAMP_SORTI_LE) or e.creation
        out.append({"name": e.name, "client": e.customer_name or e.customer, "date": str(e.posting_date),
                    "creation": str(e.creation)[:16], "par": nom(e.owner), "commande": commande, "livre_par": livre,
                    "statut": e.workflow_state, "docstatus": e.docstatus,
                    "retour": bool(e.is_return), "retour_de": e.return_against,
                    "tache_future": futures.get(commande) if e.docstatus == 0 else None,
                    "lignes": ls, "nb": len(ls), "unites": flt(sum(l["qte"] for l in ls), 6),
                    "reprises": reprises.get(e.name, []),
                    "verification": e.get(CHAMP_VERIF), "sorti_par": nom(e.get(CHAMP_SORTI_PAR)),
                    "sorti_par_user": e.get(CHAMP_SORTI_PAR), "sorti_le": str(e.get(CHAMP_SORTI_LE) or "")[:16] or None,
                    "verifie_par": nom(e.get(CHAMP_VERIFIE_PAR)), "verifie_le": str(e.get(CHAMP_VERIFIE_LE) or "")[:16] or None,
                    "note": e.get(CHAMP_NOTE),
                    "age_h": round((now_datetime() - get_datetime(quand)).total_seconds() / 3600, 1) if quand else None})
    return out


def _en_attente() -> list[dict]:
    """Les BL à approuver : d'abord ceux sans tâche à venir (urgents), puis ceux dont la tâche est encore à venir."""
    bls = _bls({"docstatus": 0, "workflow_state": EN_ATTENTE, CHAMP_FLAG: 1, "is_return": 0})
    return sorted(bls, key=lambda b: (1, b["tache_future"]["quand"]) if b.get("tache_future") else (0, b["creation"]))


@frappe.whitelist()
def compteur():
    """Pour le bandeau d'alerte du magasinier EN TITRE (toutes les pages du Desk) ; None pour tous les autres,
    y compris les autres magasiniers principaux."""
    if frappe.session.user not in alertes_pour() or not _champs():
        return None
    return {"a_approuver": frappe.db.count("Delivery Note", {"docstatus": 0, "workflow_state": EN_ATTENTE, CHAMP_FLAG: 1,
                                                             "is_return": 0}),
            "a_verifier": frappe.db.count("Delivery Note", {"docstatus": 1, CHAMP_VERIF: A_VERIFIER}),
            "retours": frappe.db.count("Delivery Note", {"docstatus": 1, CHAMP_VERIF: A_VERIFIER, "is_return": 1}),
            "ecarts": frappe.db.count("Delivery Note", {"docstatus": 1, CHAMP_VERIF: ECART})}


@frappe.whitelist()
def etat():
    """Onglet BL de la page Stock : les BL à approuver (tous) ; pour le magasinier principal, les sorties
    exceptionnelles à vérifier, les écarts non réglés et l'historique ; pour les autres, leurs propres sorties."""
    S._lecture()
    if not _champs():
        frappe.throw(_("Champs de vérification absents : lancer le patch ensure_sorties_magasin (bench migrate)."))
    principal = est_principal()
    out = {"principal": principal, "principaux": [frappe.utils.get_fullname(u) for u in principaux()],
           "titulaires": [frappe.utils.get_fullname(u) for u in alertes_pour()],
           "titulaire": frappe.session.user in alertes_pour(),
           "a_approuver": _en_attente(), "a_verifier": [], "ecarts": [], "historique": [], "miennes": []}
    if principal:
        out["a_verifier"] = _bls({"docstatus": 1, CHAMP_VERIF: A_VERIFIER})
        out["ecarts"] = _bls({"docstatus": 1, CHAMP_VERIF: ECART}, "creation desc")
        out["historique"] = _bls({"docstatus": 1, CHAMP_FLAG: 1, "is_return": 0, CHAMP_SORTI_PAR: ["is", "set"],
                                  CHAMP_VERIF: ["in", ["", CONFORME]]}, f"{CHAMP_SORTI_LE} desc", LIMITE_HISTO)
        retours = _bls({"docstatus": 1, "is_return": 1, CHAMP_VERIF: CONFORME}, f"{CHAMP_SORTI_LE} desc", LIMITE_HISTO)
        out["historique"] = sorted(out["historique"] + retours, key=lambda b: b["sorti_le"] or "", reverse=True)[:LIMITE_HISTO]
    else:
        out["miennes"] = _bls({"docstatus": 1, CHAMP_SORTI_PAR: frappe.session.user,
                               CHAMP_VERIF: ["in", [A_VERIFIER, CONFORME, ECART]]}, f"{CHAMP_SORTI_LE} desc", LIMITE_HISTO)
    return out


# ── Actions ───────────────────────────────────────────────────────────────────

def _en_attente_doc(name):
    doc = frappe.get_doc("Delivery Note", name)
    if doc.docstatus != 0 or doc.get("workflow_state") != EN_ATTENTE:
        frappe.throw(_("{0} n’est pas en attente d’approbation du Magasin.").format(name))
    return doc


def actions_possibles(name) -> list[str]:
    return [t.get("action") for t in get_transitions(frappe.get_doc("Delivery Note", name))]


def choix_entrepots(entrepot_sortie, entrepot_reprise, actifs) -> tuple[str | None, str | None]:
    """Les entrepôts choisis dans le popup d'échange, vérifiés : vides = ceux du BL ; sinon un entrepôt
    ACTIF de la société, jamais un groupe ni un entrepôt inconnu (ValueError, nom en message)."""
    out = []
    for e in (entrepot_sortie, entrepot_reprise):
        e = (e or "").strip() or None
        if e and e not in actifs:
            raise ValueError(e)
        out.append(e)
    return out[0], out[1]


@frappe.whitelist(methods=["POST"])
def approuver(name, confirme_echange=0, entrepot_sortie=None, entrepot_reprise=None):
    """Approbation normale par le magasinier principal : le BL est validé, le stock sort, rien à vérifier.
    Un BL d'ÉCHANGE (une pièce remise, une pièce reprise) exige `confirme_echange` : la page a montré au
    magasinier ce qui sort, ce qui rentre et dans quel entrepôt, et il a confirmé les deux. Il peut aussi
    choisir ces entrepôts (`entrepot_sortie` pour les pièces suivies du BL, `entrepot_reprise` pour le BL
    retour) ; le choix est tracé en commentaire du BL."""
    _principal()
    doc = _en_attente_doc(name)
    bl = _bls({"name": name})[0]
    if echange_a_confirmer(bl.get("reprises"), confirme_echange):
        frappe.throw(_("{0} est un échange : confirmez la pièce sortie et la pièce reprise avant d'approuver "
                       "(fenêtre « Échange » de la page Stock).").format(name))
    if bl.get("reprises"):
        try:
            sortie, reprise = choix_entrepots(entrepot_sortie, entrepot_reprise, {w["name"] for w in S.entrepots()})
        except ValueError as e:
            frappe.throw(_("Entrepôt inconnu ou inactif : {0}").format(e))
        if sortie and any(r.warehouse != sortie for r in doc.items):
            # TOUTES les lignes, ligne d'échange « E-… » comprise : retour_echange.poser_composants
            # recrée la ligne de la pièce remise à l'entrepôt de la ligne d'échange, une ligne seule
            # déplacée reviendrait au Magasin. Enregistré AVANT le workflow : apply_workflow recharge
            # le document depuis la base et perdrait une modification en mémoire.
            for r in doc.items:
                r.warehouse = sortie
            doc.set_warehouse = sortie
            doc.save()
        # La reprise rentre dans l'entrepôt choisi, sinon dans celui prévu par le BL — même si la
        # sortie vient d'être déplacée (sans ce flag, le retour suivrait la ligne d'échange).
        doc.flags.entrepot_reprise = reprise or bl["reprises"][0]["entrepot"]
        doc.add_comment("Info", _("Échange approuvé par {0} : pièce remise sortie de {1}, pièce reprise rentrée dans {2}.")
                        .format(frappe.utils.get_fullname(frappe.session.user),
                                sortie or next((l["entrepot"] for l in bl["lignes"] if l["suivi"]), "?"),
                                reprise or bl["reprises"][0]["entrepot"]))
    apply_workflow(doc, ACTION_APPROUVER)
    return _bls({"name": name})[0]


@frappe.whitelist()
def stocks_par_entrepot(codes):
    """{article: {entrepôt: quantité}} sur les entrepôts actifs — pour que le popup d'échange montre le stock
    avant → après de l'entrepôt CHOISI, pas seulement celui du BL."""
    _principal()
    codes = frappe.parse_json(codes) if isinstance(codes, str) else list(codes or [])
    if not codes:
        return {}
    actifs = [w["name"] for w in S.entrepots()]
    out = {c: {} for c in codes}
    for b in frappe.get_all("Bin", filters={"item_code": ["in", codes], "warehouse": ["in", actifs or [""]]},
                            fields=["item_code", "warehouse", "actual_qty"]):
        out.setdefault(b.item_code, {})[b.warehouse] = flt(b.actual_qty, 6)
    return out


@frappe.whitelist(methods=["POST"])
def rejeter(name, motif=None):
    _principal()
    doc = _en_attente_doc(name)
    if (motif or "").strip():
        doc.add_comment("Comment", _("Rejeté par le magasinier principal : {0}").format(motif.strip()))
    apply_workflow(doc, ACTION_REJETER)
    return {"name": name, "statut": REJETE}


@frappe.whitelist(methods=["POST"])
def sortie_exceptionnelle(name, motif=None):
    """Magasinier absent : l'employé valide lui-même le BL (le stock sort) ; la sortie est tracée « À vérifier »
    par le hook on_submit. Un magasinier principal passe par l'approbation normale."""
    S._lecture()
    doc = _en_attente_doc(name)
    if est_principal():
        apply_workflow(doc, ACTION_APPROUVER)
        return _bls({"name": name})[0]
    if (motif or "").strip():
        doc.add_comment("Comment", _("Motif de la sortie exceptionnelle : {0}").format(motif.strip()))
    apply_workflow(doc, ACTION_EXCEPTIONNELLE)
    if (motif or "").strip():
        frappe.db.set_value("Delivery Note", name, CHAMP_NOTE, _("Motif : {0}").format(motif.strip()), update_modified=False)
    return _bls({"name": name})[0]


@frappe.whitelist(methods=["POST"])
def verifier(name, resultat, note=None):
    """Le magasinier principal vérifie une sortie exceptionnelle ou un retour fait par un autre : Conforme, ou Écart
    (note obligatoire) — un écart reste listé jusqu'à ce qu'il soit passé Conforme (réglé). L'employé est prévenu
    d'un écart. Personne ne vérifie son propre retour, sauf le magasinier en titre."""
    _principal()
    if resultat not in (CONFORME, ECART):
        frappe.throw(_("Résultat inconnu : {0}").format(resultat))
    doc = frappe.get_doc("Delivery Note", name)
    if doc.docstatus != 1 or doc.get(CHAMP_VERIF) not in (A_VERIFIER, ECART):
        frappe.throw(_("{0} n’est pas à vérifier.").format(name))
    retour = cint(doc.get("is_return"))
    user = frappe.session.user
    if retour and doc.get(CHAMP_VERIF) == A_VERIFIER and doc.get(CHAMP_SORTI_PAR) == user and user not in alertes_pour():
        frappe.throw(_("Vous avez fait ce retour : c’est au magasinier de le vérifier."))
    objet = _("Retour vérifié") if retour else _("Sortie exceptionnelle vérifiée")
    note = (note or "").strip()
    if resultat == ECART and not note:
        frappe.throw(_("Décrivez l’écart constaté."))
    ancienne = (doc.get(CHAMP_NOTE) or "").strip()
    texte = note if not ancienne or note == ancienne else (f"{ancienne}\n{note}" if note else ancienne)
    doc.db_set({CHAMP_VERIF: resultat, CHAMP_VERIFIE_PAR: frappe.session.user, CHAMP_VERIFIE_LE: now_datetime(),
                CHAMP_NOTE: texte or None}, update_modified=False)
    doc.add_comment("Comment", (_("{0} : conforme.").format(objet) if resultat == CONFORME
                                else _("{0} : ÉCART — {1}").format(objet, note)))
    sorti_par = doc.get(CHAMP_SORTI_PAR)
    if resultat == ECART and sorti_par and sorti_par != frappe.session.user:
        _prevenir([sorti_par], (_("⚠️ Écart sur votre retour {0} : {1}") if retour
                                else _("⚠️ Écart sur votre sortie exceptionnelle {0} : {1}")).format(name, note[:120]), name)
    return _bls({"name": name})[0]


# ── Relance quotidienne ───────────────────────────────────────────────────────

def relance_quotidienne():
    """Cron daily : ce qui attend le magasinier principal depuis trop longtemps lui est rappelé (cloche + direct)."""
    if not _champs():
        return
    users = alertes_pour()
    if not users:
        return
    attente = frappe.db.count("Delivery Note", {"docstatus": 0, "workflow_state": EN_ATTENTE, CHAMP_FLAG: 1, "is_return": 0,
                                                "creation": ["<", now_datetime() - timedelta(hours=RELANCE_APPROBATION_H)]})
    verif = frappe.db.count("Delivery Note", {"docstatus": 1, CHAMP_VERIF: A_VERIFIER,
                                              CHAMP_SORTI_LE: ["<", add_days(now_datetime(), -RELANCE_VERIFICATION_J)]})
    if not attente and not verif:
        return
    morceaux = []
    if attente:
        morceaux.append(_("{0} BL du Magasin à approuver").format(attente))
    if verif:
        morceaux.append(_("{0} sortie(s) exceptionnelle(s) ou retour(s) à vérifier").format(verif))
    _prevenir(users, "⏰ " + " · ".join(morceaux), "")
