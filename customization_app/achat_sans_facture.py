"""« Achat sans facture » : une commande d'achat reçue pour laquelle aucune facture fournisseur ne viendra.

Demande du 30/11/2026 : « sur des commandes d'achat, un bouton achat sans facture qui permet de ne pas compter un BL
ou autre à facturer, et il ne se voit pas comme à traiter dans l'assistant (Stock et achats) ». Ce jour-là la
commande JEGHAM PUR-ORD-2026-00007 (11/09/2026, reçue, payée par avance) et sa réception revenaient toutes deux en
rappel « Préparer la facture fournisseur ».

CE QUE FAIT LE BOUTON
  · la commande est marquée « Achat sans facture » (champ coché, qui et quand en commentaire) ;
  · la commande et ses réceptions validées non facturées sont FERMÉES — le geste d'ERPNext pour « plus rien à
    attendre » : elles quittent « À facturer » dans les listes et les rapports ; aucune écriture comptable, aucun
    mouvement de stock ;
  · l'assistant Stock & achats ne les rappelle plus (`stock_achats_assistant_tools._pending`).
« Remettre à facturer » défait exactement cela : rouvre la commande et les réceptions que le bouton avait fermées.

CE QU'IL NE FAIT PAS
  · aucune écriture : ce que la réception a crédité en « Stock reçus mais non facturés », et l'avance versée au
    fournisseur, restent tels quels en comptabilité — c'est une décision de comptable, pas un bouton ;
  · il ne s'applique pas à une commande pas encore entièrement réceptionnée : le stock doit d'abord entrer.

Les contrôles sont une fonction pure (`controle`), sans `frappe.utils.flt` : hors site, il rend 0.
"""
from __future__ import annotations

import frappe
from frappe import _

CHAMP = "custom_achat_sans_facture"
#: Les réceptions que le bouton a fermées, une par ligne : « Remettre à facturer » ne rouvre que celles-là.
CHAMP_RECUS = "custom_sans_facture_recus"
COMMANDE, RECEPTION = "Purchase Order", "Purchase Receipt"


def _n(valeur) -> float:
    try:
        return float(valeur or 0)
    except (TypeError, ValueError):
        return 0.0


def controle(commande: dict, receptions: list[dict]) -> dict:
    """Peut-on marquer cette commande « sans facture » ? PUR.

    `commande` : {docstatus, status, per_received, per_billed, sans_facture}.
    `receptions` : [{name, docstatus, status, per_billed, is_return, autres_commandes}] — celles de la commande.
    -> {"possible", "motif" (si refus), "a_fermer": [réceptions], "laissees": [(réception, pourquoi)]}"""
    refus = lambda motif: {"possible": False, "motif": motif, "a_fermer": [], "laissees": []}
    if commande.get(CHAMP) or commande.get("sans_facture"):
        return refus(_("Cette commande est déjà marquée « Achat sans facture »."))
    if int(commande.get("docstatus") or 0) != 1:
        return refus(_("La commande doit d’abord être validée."))
    if commande.get("status") == "Closed":
        return refus(_("Cette commande est déjà fermée : rien n’y est plus attendu."))
    if _n(commande.get("per_billed")) >= 100:
        return refus(_("Cette commande est déjà entièrement facturée."))
    if _n(commande.get("per_received")) < 100:
        return refus(_("Cette commande n’est réceptionnée qu’à {0} % : réceptionnez d’abord ce qui est arrivé (le stock "
                       "doit entrer), puis revenez.").format(round(_n(commande.get("per_received")))))
    a_fermer, laissees = [], []
    for r in receptions:
        if int(r.get("docstatus") or 0) != 1 or r.get("is_return"):
            continue
        if r.get("status") == "Closed":
            laissees.append((r["name"], _("déjà fermée")))
        elif _n(r.get("per_billed")) >= 100:
            laissees.append((r["name"], _("déjà facturée")))
        elif r.get("autres_commandes"):
            laissees.append((r["name"], _("elle porte aussi une autre commande")))
        else:
            a_fermer.append(r["name"])
    return {"possible": True, "motif": None, "a_fermer": a_fermer, "laissees": laissees}


def _receptions(commande: str) -> list[dict]:
    """Les réceptions validées qui portent des lignes de la commande, avec ce qu'il faut pour `controle`."""
    noms = frappe.get_all("Purchase Receipt Item", filters={"purchase_order": commande, "docstatus": 1},
                          pluck="parent", distinct=True)
    out = []
    for nom in sorted(set(noms)):
        r = frappe.db.get_value(RECEPTION, nom, ["name", "docstatus", "status", "per_billed", "is_return", "posting_date"],
                                as_dict=True)
        r["autres_commandes"] = bool(frappe.db.exists("Purchase Receipt Item", {
            "parent": nom, "purchase_order": ["not in", [commande, ""]]}))
        out.append(r)
    return out


def _commande(nom: str, verrou: bool = False):
    return frappe.db.get_value(COMMANDE, nom, ["name", "docstatus", "status", "per_received", "per_billed", CHAMP,
                                               CHAMP_RECUS, "supplier_name"], as_dict=True, for_update=verrou)


def _droit(nom: str) -> None:
    # Fermer une commande, c'est la modifier : le même droit que le menu « Statut > Fermer » d'ERPNext.
    frappe.has_permission(COMMANDE, "write", doc=nom, throw=True)


def champs_poses() -> bool:
    return frappe.db.has_column(COMMANDE, CHAMP)


def sans_facture(doc) -> bool:
    """La pièce (commande ou réception) relève-t-elle d'un achat marqué « sans facture » ? Pour l'assistant
    Stock & achats : une telle pièce n'est plus « à traiter ». Une réception l'est par l'une de ses commandes."""
    if not champs_poses():
        return False
    if doc.doctype == COMMANDE:
        return bool(doc.get(CHAMP))
    if doc.doctype == RECEPTION:
        commandes = {l.get("purchase_order") for l in (doc.get("items") or []) if l.get("purchase_order")}
        return bool(commandes) and bool(frappe.db.exists(COMMANDE, {"name": ["in", sorted(commandes)], CHAMP: 1}))
    return False


@frappe.whitelist()
def apercu(commande):
    """Ce que le bouton ferait, avant de le faire : possible ou non (et pourquoi), réceptions fermées avec elle."""
    _droit(commande)
    c = _commande(commande)
    if not c:
        frappe.throw(_("Commande introuvable."))
    return dict(controle(c, _receptions(commande)), commande=commande, fournisseur=c.supplier_name)


@frappe.whitelist(methods=["POST"])
def marquer(commande, motif=None):
    """Marque la commande « Achat sans facture » et la ferme, avec ses réceptions validées non facturées."""
    _droit(commande)
    if not champs_poses():
        frappe.throw(_("Les champs « Achat sans facture » ne sont pas encore installés (migration à lancer)."))
    c = _commande(commande, verrou=True)
    if not c:
        frappe.throw(_("Commande introuvable."))
    verdict = controle(c, _receptions(commande))
    if not verdict["possible"]:
        frappe.throw(verdict["motif"], title=_("Achat sans facture"))
    for nom in verdict["a_fermer"]:
        pr = frappe.get_doc(RECEPTION, nom)
        pr.flags.ignore_permissions = True          # le droit a été contrôlé sur la commande
        pr.update_status("Closed")
    po = frappe.get_doc(COMMANDE, commande)
    po.update_status("Closed")
    frappe.db.set_value(COMMANDE, commande, {CHAMP: 1, CHAMP_RECUS: "\n".join(verdict["a_fermer"])})
    motif = " ".join(str(motif or "").split())[:300]
    texte = _("🧾 Achat sans facture : aucune facture fournisseur n’est attendue. Commande fermée{0}. Aucune écriture "
              "comptable n’a été passée.{1}").format(
        _(" avec {0}").format(", ".join(verdict["a_fermer"])) if verdict["a_fermer"] else "",
        _(" Motif : {0}").format(motif) if motif else "")
    po.add_comment("Comment", texte)
    for nom in verdict["a_fermer"]:
        frappe.get_doc(RECEPTION, nom).add_comment("Comment", _(
            "🧾 Fermée avec la commande {0}, marquée « Achat sans facture » : aucune facture n’est attendue.").format(commande))
    return {"commande": commande, "receptions_fermees": verdict["a_fermer"], "laissees": verdict["laissees"]}


@frappe.whitelist(methods=["POST"])
def remettre(commande):
    """Défait `marquer` : la commande et les réceptions qu'il avait fermées redeviennent « à facturer »."""
    _droit(commande)
    c = _commande(commande, verrou=True)
    if not c or not c.get(CHAMP):
        frappe.throw(_("Cette commande n’est pas marquée « Achat sans facture »."))
    rouvertes = []
    for nom in [n for n in (c.get(CHAMP_RECUS) or "").split("\n") if n.strip()]:
        if frappe.db.get_value(RECEPTION, nom, ["docstatus", "status"]) == (1, "Closed"):
            pr = frappe.get_doc(RECEPTION, nom)
            pr.flags.ignore_permissions = True
            pr.update_status("Submitted")
            rouvertes.append(nom)
    po = frappe.get_doc(COMMANDE, commande)
    if po.status == "Closed":
        po.update_status("Submitted")
    frappe.db.set_value(COMMANDE, commande, {CHAMP: 0, CHAMP_RECUS: ""})
    po.add_comment("Comment", _("↩ « Achat sans facture » retiré : la commande est de nouveau à facturer{0}.").format(
        _(", avec {0}").format(", ".join(rouvertes)) if rouvertes else ""))
    return {"commande": commande, "receptions_rouvertes": rouvertes}
