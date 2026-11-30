"""Coûts du chatbot depuis son journal natif, sans appel IA ni écriture.

Les détails d'un échange proviennent uniquement de la référence créée par le
serveur. Les réservations dont la consommation est inconnue restent séparées
des coûts estimés à partir des compteurs du fournisseur.
"""
from __future__ import annotations

from decimal import Decimal
from urllib.parse import quote, urlencode

import frappe
from frappe.utils import now_datetime

FEATURE = "Assistant pilotage stock achats"


def unavailable():
    return {"currency": "USD", "request": None, "month": None, "unavailable": True,
            "links": {"journal_url": None, "settings_url": None}}


def _money(value):
    amount = Decimal(str(value if value is not None else 0))
    if not amount.is_finite() or amount < 0:
        raise ValueError("Invalid recorded assistant cost")
    return float(amount.quantize(Decimal("0.0001")))


def _request_usage(trace):
    name = trace.get("journal") if isinstance(trace, dict) else None
    if not isinstance(name, str) or not name or len(name) > 140:
        return None
    row = frappe.db.get_value("Journal IA", name,
        ["fonctionnalite", "utilisateur", "cout_estime", "usage_inconnu", "statut"], as_dict=True)
    if not row or row.get("fonctionnalite") != FEATURE or row.get("utilisateur") != frappe.session.user:
        return None
    amount = _money(row.get("cout_estime"))
    unknown = bool(row.get("usage_inconnu"))
    url = ("/app/journal-ia/" + quote(name, safe="")
           if frappe.has_permission("Journal IA", "read", doc=name) else None)
    return {"estimated_usd": None if unknown else amount,
            "provisional_usd": amount if unknown else 0.0,
            "accounted_usd": amount, "usage_unknown": unknown,
            "status": "provisional" if unknown else "recorded",
            "journal_url": url}


def get_usage(settings, trace=None):
    """Appelé uniquement derrière l'accès Pilotage de status/ask ; jamais de paramètre client."""
    manager = "System Manager" in frappe.get_roles()
    start = now_datetime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    values = [FEATURE, start, end]
    user_filter = ""
    if not manager:
        user_filter = " AND utilisateur = %s"
        values.append(frappe.session.user)
    rows = frappe.db.sql("""SELECT
        COALESCE(SUM(CASE WHEN COALESCE(usage_inconnu,0)=0 THEN cout_estime ELSE 0 END),0) AS estimated_usd,
        COALESCE(SUM(CASE WHEN COALESCE(usage_inconnu,0)<>0 THEN cout_estime ELSE 0 END),0) AS provisional_usd,
        COUNT(*) AS request_count,
        COALESCE(SUM(CASE WHEN COALESCE(usage_inconnu,0)<>0 THEN 1 ELSE 0 END),0) AS provisional_count
        FROM `tabJournal IA`
        WHERE fonctionnalite = %s AND horodatage >= %s AND horodatage < %s""" + user_filter,
        values, as_dict=True)
    if not rows:
        raise ValueError("Assistant cost summary unavailable")
    row = rows[0]
    known, provisional = _money(row["estimated_usd"]), _money(row["provisional_usd"])
    filters = {"fonctionnalite": FEATURE}
    if not manager:
        filters["utilisateur"] = frappe.session.user
    journal_url = ("/app/journal-ia?" + urlencode(filters)
                   if frappe.has_permission("Journal IA", "read") else None)
    settings_url = ("/app/assistant-pilotage-reglages"
                    if manager and frappe.has_permission("Assistant Pilotage Reglages", "read") else None)
    return {"currency": "USD", "unavailable": False, "request": _request_usage(trace),
        "month": {"period": start.strftime("%Y-%m"), "scope": "assistant" if manager else "user",
                  "estimated_usd": known, "provisional_usd": provisional,
                  "accounted_usd": _money(Decimal(str(known)) + Decimal(str(provisional))),
                  "request_count": int(row["request_count"]), "provisional_count": int(row["provisional_count"]),
                  "budget_usd": _money(settings["monthly_budget_usd"]) if manager else None},
        "links": {"journal_url": journal_url, "settings_url": settings_url}}
