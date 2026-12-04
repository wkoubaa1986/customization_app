"""Trace d'une relance de paiement (page /app/relance-paiements) — fonctions PURES.

Une relance (appel, SMS, e-mail) est un commentaire sur la fiche client :

    [RELANCE-PAIEMENT] | Téléphone | <note>

Depuis le 04/12/2026 la trace dit aussi SUR QUELLES DETTES portait la relance et l'état de la dette ce jour-là
(demande : « mieux isoler le commentaire après appel par rapport à quelle facture ») :

    [RELANCE-PAIEMENT] | Téléphone | <note> | Sur : ACC-PAY-2026-01234 (SAL-ORD-2026-04123) 72,000 ; ACC-PAY-… 15,000
        | Dette ce jour : 5 985,460

Le texte reste lisible tel quel dans le fil de la fiche client et dans l'historique client ; `lire` le redécoupe pour
la page. Les anciennes traces (sans « Sur : ») se lisent comme avant, sans dette.
"""
from __future__ import annotations

import re

MARQUEUR = "[RELANCE-PAIEMENT]"
SEUIL = 0.009                       # même seuil que la page : en dessous, ce n'est plus une dette

_SUITE = re.compile(
    r"^(?P<note>.*?)"
    r"(?:\s*\|\s*Sur : (?P<sur>.*?))?"
    r"(?:\s*\|\s*Dette ce jour : (?P<total>[\d\s.,]+))?\s*$", re.S)
_DETTE = re.compile(r"^(?P<piece>\S+)(?: \((?P<refs>[^)]*)\))? (?P<montant>[\d\s.,]+)$")


def nombre(v) -> str:
    """5985.46 → « 5 985,460 »."""
    entier, dec = ("%.3f" % float(v or 0)).split(".")
    signe, entier = ("-", entier[1:]) if entier.startswith("-") else ("", entier)
    groupes = []
    while entier:
        groupes.insert(0, entier[-3:])
        entier = entier[:-3]
    return signe + " ".join(groupes or ["0"]) + "," + dec


def _lire_nombre(t: str | None) -> float | None:
    t = re.sub(r"\s", "", t or "").replace(",", ".")
    try:
        return round(float(t), 3) if t else None
    except ValueError:
        return None


def dettes_du_detail(detail: list) -> list[dict]:
    """Les dettes encore dues parmi les lignes de `get_relance_detail` (même règle que la page) :
    [{piece, date, libelle, refs: [commande / facture…], montant}]."""
    out = []
    for x in detail or []:
        restant = x.get("restant_impaye")
        montant = float(restant if restant is not None else (x.get("debit") or 0) - (x.get("credit") or 0))
        if montant <= SEUIL:
            continue
        refs = [r.get("reference_name") for r in (x.get("references") or [])
                if r.get("reference_doctype") in ("Sales Order", "Sales Invoice") and r.get("reference_name")]
        out.append({"piece": x.get("voucher_no"), "date": x.get("posting_date") or "",
                    "libelle": x.get("account_label") or "", "refs": list(dict.fromkeys(refs)),
                    "montant": round(montant, 3)})
    return out


def composer(type_relance: str, note: str = "", dettes: list | None = None, total: float | None = None) -> str:
    """Le texte de la trace. `dettes` None = relance sans précision (ancien format) ; liste = les dettes dont on a
    parlé (vide : aucune en particulier) ; `total` = toute la dette du client ce jour-là."""
    note = " ".join(str(note or "").replace("|", "/").split())
    texte = f"{MARQUEUR} | {type_relance} | {note}"
    if dettes:
        texte += " | Sur : " + " ; ".join(
            "%s%s %s" % (d["piece"], " (%s)" % ", ".join(d["refs"]) if d.get("refs") else "", nombre(d["montant"]))
            for d in dettes)
    if total is not None:
        texte += " | Dette ce jour : " + nombre(total)
    return texte


def lire(contenu: str) -> dict:
    """{type, note, dettes: [{piece, refs, montant}], total} — `total` None sur une ancienne trace."""
    parts = (contenu or "").split("|", 2)
    type_relance = parts[1].strip() if len(parts) > 1 else "—"
    m = _SUITE.match(parts[2].strip() if len(parts) > 2 else "")
    note, sur, total = (m.group("note"), m.group("sur"), m.group("total")) if m else ("", None, None)
    dettes = []
    for bout in (sur or "").split(" ; "):
        d = _DETTE.match(bout.strip())
        if d:
            dettes.append({"piece": d.group("piece"),
                           "refs": [r.strip() for r in (d.group("refs") or "").split(",") if r.strip()],
                           "montant": _lire_nombre(d.group("montant")) or 0.0})
    if sur and not dettes:
        note = (note + " | Sur : " + sur).strip()       # un « Sur : » tapé à la main dans la note : on ne perd rien
    return {"type": type_relance, "note": (note or "").strip(), "dettes": dettes, "total": _lire_nombre(total)}
