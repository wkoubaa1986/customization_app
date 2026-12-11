"""Alerte du lundi : « vous avez des clients à relancer cette semaine » (sa demande du 11/12/2026).

Ses mots : « les employés qui sont responsables, autres que Salma, de relance de dette reçoivent une alerte tous les
lundis sur leurs sessions pour relancer ; comment la relance doit s'éteindre ? »

Qui : chaque employé qui a une PART de dette à relancer dans « Relance paiements » (`relance_responsable.completer` :
client affecté à la main, vendeur du client, créateur d'une grosse commande) — sauf la personne réglée pour les clients
sans vendeur (Salma) : relancer est son travail de tous les jours, elle a la page.

Quand : la barre s'allume le lundi et reste jusqu'à ce qu'elle s'éteigne ; elle passe au rouge le jeudi.

COMMENT ELLE S'ÉTEINT (mon choix, annoncé à lui, non confirmé) : TOUTE SEULE, client par client. Un client sort du
compte dès qu'une relance est tracée sur sa fiche depuis lundi (bouton 📞 / SMS / e-mail de « Relance paiements » :
commentaire `[RELANCE-PAIEMENT]`, par n'importe qui), ou dès que sa dette livrée est réglée, ou qu'il n'est plus à cet
employé. Quand il ne reste aucun client, la barre disparaît jusqu'au lundi suivant. Pas de bouton « fermer » : on ne
peut pas l'éteindre sans relancer.

Seul le LIVRÉ se relance (règle du 10/12/2026) : une dette « Pas livré » ne compte pas.

`debut_de_semaine` et `a_relancer_cette_semaine` sont PURES.
"""
from __future__ import annotations

import frappe
from frappe.utils import add_days, flt, getdate, nowdate

CLE = "relance_alerte:parts"
DUREE = 15 * 60          # la répartition des dettes (lourde) est gardée 15 min ; les relances, elles, sont lues à chaque fois
JOUR_ROUGE = 3           # jeudi (lundi = 0)
MINIMUM = 0.009


def debut_de_semaine(jour=None):
    """Le lundi de la semaine de `jour`. PURE."""
    jour = getdate(jour or nowdate())
    return add_days(jour, -jour.weekday())


def a_relancer_cette_semaine(parts: list[dict], dernieres: dict, lundi) -> dict:
    """PURE. `parts` : les clients d'UN employé ({customer, customer_name, montant}) ; `dernieres` : {client: date de sa
    dernière relance tracée}. Rend {"a_faire": [clients sans relance depuis `lundi`, la plus grosse part d'abord],
    "faits": combien sont déjà relancés cette semaine, "montant": la somme de ce qui reste à relancer}."""
    lundi = getdate(lundi)
    a_faire, faits = [], 0
    for p in parts or []:
        if flt(p.get("montant")) <= MINIMUM:
            continue
        derniere = dernieres.get(p.get("customer"))
        if derniere and getdate(derniere) >= lundi:
            faits += 1
        else:
            a_faire.append(p)
    a_faire.sort(key=lambda p: -flt(p.get("montant")))
    return {"a_faire": a_faire, "faits": faits, "montant": flt(sum(flt(p.get("montant")) for p in a_faire), 3)}


def _parts(rafraichir: bool = False) -> dict:
    """{employé: [{customer, customer_name, montant}]} — la part à relancer de chacun, comme la page (même calcul)."""
    cache = frappe.cache()
    parts = None if rafraichir else cache.get_value(CLE)
    if parts is None:
        from customization_app import api

        parts = {}
        for c in (api.get_relance_clients() or {}).get("clients") or []:
            for p in c.get("parts") or []:
                if p.get("employee") and flt(p.get("montant")) > MINIMUM:
                    parts.setdefault(p["employee"], []).append({
                        "customer": c["customer"], "customer_name": c.get("customer_name") or c["customer"],
                        "montant": flt(p.get("montant"), 3)})
        cache.set_value(CLE, parts, expires_in_sec=DUREE)
        frappe.local.cache[cache.make_key(CLE)] = parts          # piège : set_value(expires) n'écrit pas le cache de la requête
    return parts


def pour(employee: str, jour=None, rafraichir: bool = False) -> dict | None:
    """Ce que la barre de cet employé montre aujourd'hui ; None : rien à relancer cette semaine, ou personne non concernée."""
    from customization_app import relance_responsable as RR

    if not employee or employee == RR.reglage().get("defaut"):
        return None
    siens = _parts(rafraichir).get(employee) or []
    if not siens:
        return None
    jour = getdate(jour or nowdate())
    r = a_relancer_cette_semaine(siens, RR._dernieres_relances([p["customer"] for p in siens]), debut_de_semaine(jour))
    if not r["a_faire"]:
        return None
    return {"employee": employee, "n": len(r["a_faire"]), "montant": r["montant"], "faits": r["faits"],
            "total": len(r["a_faire"]) + r["faits"], "rouge": jour.weekday() >= JOUR_ROUGE,
            "clients": [p["customer_name"] for p in r["a_faire"][:3]]}


@frappe.whitelist()
def ma_barre(rafraichir=0):
    """Pour la barre de l'utilisateur connecté. Une panne ici ne doit jamais gêner le Desk : None."""
    if frappe.session.user == "Guest":
        return None
    try:
        employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")
        return pour(employee, rafraichir=bool(frappe.utils.cint(rafraichir))) if employee else None
    except Exception:
        frappe.log_error(title="Alerte du lundi (relance des dettes)", message=frappe.get_traceback())
        return None
