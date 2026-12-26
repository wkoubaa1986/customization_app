"""Avance retirée PETIT À PETIT des fiches de paie (demande du 26/12/2026 : « 50 dinars sur ce mois et ainsi de suite »).

Troisième décision possible de la direction, à côté de « Sur la fiche » (en une fois) et « Hors fiche » (avance_salaire) :
un montant par mois à partir d'une fiche, jusqu'à zéro. Rien n'est écrit d'avance : l'échéancier se calcule, et une ligne
`Avance sur Salaire Retenue` ne naît que pour un mois retiré (fiche validée, avec son écriture) ou réglé à part par la
direction (0 = mois sauté). Un mois sans fiche ne compte pas : ce qui n'a pas été retiré glisse au mois suivant.
"""
import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, get_first_day, getdate, nowdate

LIGNE = "Avance sur Salaire Retenue"
PETIT_A_PETIT = "Petit à petit"
MAX_MOIS = 36
RIEN = 0.0005


def premier_du(mois):
    return getdate(get_first_day(getdate(mois)))


# ── L'échéancier (PUR) ─────────────────────────────────────────────────────────────────────────────────────────────

def reste(montant, lignes) -> float:
    """Ce qui n'a pas encore été retiré d'une fiche validée. PURE."""
    return max(0.0, flt(flt(montant) - sum(flt(l.get("montant")) for l in lignes if l.get("ecriture")), 3))


def echeancier(montant, par_mois, debut, lignes, courant, avec_fiche=()) -> list[dict]:
    """[{mois, montant, faite, regle}] de `debut` à la fin. `lignes` : les mois retirés ou réglés à part ; `courant` : le
    mois d'aujourd'hui ; `avec_fiche` : les mois passés qui ont une fiche en brouillon (les autres glissent). PURE."""
    a_retirer, par_mois = reste(montant, lignes), flt(par_mois, 3)
    connues = {getdate(l["mois"]): l for l in lignes}
    dernier = max([m for m, l in connues.items() if l.get("ecriture")], default=None)
    m, out = getdate(debut), []
    if par_mois <= 0:
        return out
    while (a_retirer > RIEN or (dernier and m <= dernier)) and len(out) < 4 * MAX_MOIS:
        l = connues.get(m)
        if l and l.get("ecriture"):
            out.append({"mois": m, "montant": flt(l["montant"], 3), "faite": True, "regle": False})
        elif m >= courant or m in avec_fiche:
            x = min(flt(l["montant"], 3) if l else par_mois, a_retirer)
            a_retirer = flt(a_retirer - x, 3)
            out.append({"mois": m, "montant": x, "faite": False, "regle": bool(l)})
        m = getdate(add_months(m, 1))
    return out


# ── Lecture ────────────────────────────────────────────────────────────────────────────────────────────────────────

def lignes_de(noms) -> dict[str, list]:
    out = {n: [] for n in noms}
    if out:
        for l in frappe.get_all(LIGNE, filters={"parent": ["in", list(out)], "parenttype": "Avance sur Salaire"},
                                fields=["name", "parent", "mois", "montant", "fiche", "ecriture"], order_by="mois"):
            out[l.parent].append(l)
    return out


def _brouillons(employe) -> set:
    return {getdate(d) for d in frappe.get_all("Salary Slip", filters={"employee": employe, "docstatus": 0}, pluck="start_date")}


def plan(a, lignes, mois=None) -> list[dict]:
    """L'échéancier d'une avance lue en base. `mois` : la fiche qu'on est en train de calculer existe, même pas encore
    enregistrée."""
    avec_fiche = _brouillons(a.employe) | ({premier_du(mois)} if mois else set())
    return echeancier(a.montant, a.par_mois, a.mois, lignes, premier_du(nowdate()), avec_fiche)


def dus(mois, employe=None) -> list[dict]:
    """Ce que les avances « petit à petit » retirent de la ou des fiches de `mois`, dans la forme de
    `avance_salaire._sur_fiche` ; compris le mois d'une fiche annulée, que sa correction doit reprendre."""
    mois = premier_du(mois)
    champs = ["name", "employe", "nom_employe", "montant", "par_mois", "mois", "decision"]
    filtres = {"statut": "Reçue", **({"employe": employe} if employe else {})}
    avances = {a.name: a for a in frappe.get_all("Avance sur Salaire", filters={**filtres, "decision": PETIT_A_PETIT}, fields=champs)}
    a_part = frappe.get_all(LIGNE, filters={"mois": mois, "parenttype": "Avance sur Salaire", "parent": ["not in", list(avances) or [""]]}, pluck="parent")
    if a_part:
        avances.update({a.name: a for a in frappe.get_all("Avance sur Salaire", filters={**filtres, "name": ["in", a_part]}, fields=champs)})
    toutes, out = lignes_de(avances), []
    for a in sorted(avances.values(), key=lambda a: a.name):
        du_mois = next((l for l in toutes[a.name] if getdate(l.mois) == mois), None)
        if du_mois and (du_mois.ecriture or a.decision != PETIT_A_PETIT):
            montant = flt(du_mois.montant, 3)
        else:
            montant = next((e["montant"] for e in plan(a, toutes[a.name], mois) if e["mois"] == mois), 0.0) \
                if a.decision == PETIT_A_PETIT else 0.0
        if montant:
            out.append(frappe._dict(name=a.name, employe=a.employe, nom_employe=a.nom_employe, montant=montant,
                                    ecriture_solde=du_mois.ecriture if du_mois else None, petit=True))
    return out


# ── Écriture ───────────────────────────────────────────────────────────────────────────────────────────────────────

def noter(name, mois, montant, fiche=None, ecriture=None):
    """La ligne d'un mois, créée ou mise à jour."""
    mois = premier_du(mois)
    ligne = frappe.db.get_value(LIGNE, {"parent": name, "parenttype": "Avance sur Salaire", "mois": mois}, "name")
    valeurs = {"montant": flt(montant, 3), "fiche": fiche, "ecriture": ecriture}
    if ligne:
        frappe.db.set_value(LIGNE, ligne, valeurs)
    else:
        frappe.get_doc({"doctype": LIGNE, "parent": name, "parenttype": "Avance sur Salaire", "parentfield": "retenues",
                        "idx": frappe.db.count(LIGNE, {"parent": name}) + 1, "mois": mois, **valeurs}).db_insert()


def fiche_annulee(slip) -> list[str]:
    """Les mois retirés par cette fiche redeviennent dus ; leur ligne garde le montant, que la fiche corrigée reprendra.
    -> les écritures à annuler."""
    ecritures = []
    for l in frappe.get_all(LIGNE, filters={"fiche": slip}, fields=["name", "ecriture"]):
        frappe.db.set_value(LIGNE, l.name, {"fiche": None, "ecriture": None})
        if l.ecriture:
            ecritures.append(l.ecriture)
    return ecritures


def verifier(a_retirer, par_mois) -> float:
    """Le montant par mois, contrôlé. PURE au message près."""
    from customization_app.avance_salaire import dinars
    par_mois = flt(par_mois, 3)
    if par_mois <= 0:
        frappe.throw(_("Indiquez le montant à retirer chaque mois."))
    if par_mois > a_retirer + RIEN:
        frappe.throw(_("Il ne reste que {0} à retirer.").format(dinars(a_retirer)))
    if a_retirer / par_mois > MAX_MOIS:
        frappe.throw(_("À ce rythme il faudrait plus de {0} mois : augmentez le montant.").format(MAX_MOIS))
    return par_mois


@frappe.whitelist(methods=["POST"])
def regler(name, par_mois=None, mois=None, montant=None, normal=0) -> dict:
    """La direction change le rythme (`par_mois`), ou un seul mois : `montant` pour ce mois-là (0 = sauter), `normal=1` pour
    le remettre au rythme habituel. Un mois déjà validé ne change plus."""
    from customization_app import avance_salaire as A
    A._exiger_decideur()
    doc = A._lire(name, A.RECUE)
    if doc.decision != PETIT_A_PETIT:
        frappe.throw(_("Cette avance n’est pas retirée petit à petit."))
    a_retirer = reste(doc.montant, doc.retenues)
    if a_retirer <= RIEN:
        frappe.throw(_("Cette avance est déjà entièrement retirée."))
    if par_mois is not None:
        doc.par_mois = verifier(a_retirer, par_mois)
    if mois:
        mois = premier_du(mois)
        ligne = next((l for l in doc.retenues if getdate(l.mois) == mois), None)
        if ligne and ligne.ecriture:
            frappe.throw(_("La fiche de ce mois est déjà validée : elle ne change plus."))
        if mois < getdate(doc.mois):
            frappe.throw(_("Le premier mois est après celui-ci."))
        if cint(normal):
            doc.set("retenues", [l for l in doc.retenues if l is not ligne])
        else:
            montant = flt(montant, 3)
            if montant < 0 or montant > a_retirer + RIEN:
                frappe.throw(_("Il reste {0} à retirer.").format(A.dinars(a_retirer)))
            if ligne:
                ligne.montant = montant
            else:
                doc.append("retenues", {"mois": mois, "montant": montant})
    A._enregistrer(doc)
    A._recalculer_brouillons(doc.employe)
    return {"name": doc.name, "par_mois": doc.par_mois}
