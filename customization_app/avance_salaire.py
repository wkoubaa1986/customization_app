"""Avance sur salaire (demande du 26/12/2026).

Le parcours :
1. l'employé demande depuis « Mes congés et ma paie » (ou le responsable saisit pour lui) ;
2. Néjib accorde, change le montant ou refuse, dans « Contrôle de la paie ». Personne ne traite SA propre demande :
   celles de Néjib vont à la direction ;
3. l'employé confirme qu'il a reçu l'argent : c'est là que l'écriture est passée, Espèces → « Avances versées aux
   employés », dans la caisse de celui qui a donné l'argent ;
4. la direction SEULE décide ensuite : sur la fiche de paie du mois (l'avance se retire du net et du virement), petit à
   petit (un montant par mois jusqu'à zéro, avance_mois), ou hors fiche (elle se déduit du complément payé en espèces). Rien ne va sur une fiche sans cette décision
   (« l'idée de mettre ou pas le salaire ça doit venir de moi »).
À chaque étape, l'autre est prévenu : notification, téléphone et barre en haut de l'écran.

Une avance donnée avant cet outil, saisie en « Dépenses non déclarées », peut être reprise par la direction : la
dépense devient une avance, sans toucher à la caisse.
"""
import json

import frappe
from frappe import _
from frappe.utils import cint, flt, get_first_day, getdate, now_datetime, nowdate

from customization_app import avance_mois
from customization_app.avance_mois import PETIT_A_PETIT

DOCTYPE = "Avance sur Salaire"
DEMANDEE, ACCORDEE, RECUE, REFUSEE, ANNULEE = "Demandée", "Accordée", "Reçue", "Refusée", "Annulée"
SUR_FICHE, HORS_FICHE = "Sur la fiche", "Hors fiche"
COMPOSANT = "Avance sur salaire"
TYPE = "Avance sur salaire"            # la ligne « Type : … » de la remarque, lue par le rapport de caisse
COMPTE_AVANCES = "Avances versées aux employés - A&S"
COMPTE_SALAIRE = "Salaire - A&S"
EVENEMENT = "avance_salaire"
LIEN_EMPLOYE, LIEN_RESPONSABLE = "/app/rh-technicien", "/app/controle-paie"
# Les dépenses de caisse qui ressemblent à une avance (« Avance Med Amine… », « Somme donné à Radouan »).
MOTS_AVANCE = "avance|acompte|somme donn"
# Dans la remarque de la sortie d'argent : qui a accordé l'avance. L'écriture naît du clic de l'EMPLOYÉ ; pour la caisse,
# c'est celui qui a accordé et donné l'argent qui compte (rapport_caisse_journaliere).
MENTION_ACCORD = "Accordée par : "


# ── Qui fait quoi ──────────────────────────────────────────────────────────────────────────────────────────────────

def _direction() -> str:
    from customization_app.paie import RESPONSABLES
    return RESPONSABLES[0]


def _gerant() -> str:
    from customization_app.paie import RESPONSABLES
    return RESPONSABLES[1]


def est_decideur(user=None) -> bool:
    return (user or frappe.session.user) in (_direction(), "Administrator")


def valideur_de(user_employe) -> str:
    """Le gérant ; pour sa propre demande, la direction. PURE au choix des deux comptes près."""
    return _direction() if user_employe == _gerant() else _gerant()


def _exiger_decideur(message=None):
    if not est_decideur():
        frappe.throw((message or _("Seul {0} décide si une avance va sur la fiche de paie.")).format(
            frappe.utils.get_fullname(_direction())), frappe.PermissionError)


def _exiger_valideur(doc):
    from customization_app.paie import est_responsable
    if not est_responsable():
        frappe.throw(_("Réservé au responsable de la paie."), frappe.PermissionError)
    if _user_de(doc.employe) == frappe.session.user:
        frappe.throw(_("Vous ne pouvez pas traiter votre propre demande : elle attend {0}.").format(
            frappe.utils.get_fullname(valideur_de(frappe.session.user))), frappe.PermissionError)


def _user_de(employe) -> str | None:
    return frappe.db.get_value("Employee", employe, "user_id")


def _lire(name, statut) -> "frappe.model.document.Document":
    """La demande, verrouillée : deux clics ne passent pas deux écritures."""
    doc = frappe.get_doc(DOCTYPE, name, for_update=True)
    if doc.statut != statut:
        frappe.throw(_("Cette avance est déjà « {0} » : actualisez la page.").format(doc.statut))
    return doc


def _montant(valeur) -> float:
    m = flt(valeur, 3)
    if m <= 0:
        frappe.throw(_("Indiquez un montant."))
    return m


def accordee_par(remarque) -> str | None:
    """Qui a accordé l'avance, lu dans la remarque de la sortie d'argent ; None pour une autre dépense. PURE."""
    return next((l[len(MENTION_ACCORD):].strip() for l in (remarque or "").splitlines() if l.startswith(MENTION_ACCORD)), None)


def dinars(x) -> str:
    """« 100 DT », « 118,077 DT ». PURE."""
    t = ("%.3f" % flt(x, 3)).rstrip("0").rstrip(".")
    return t.replace(".", ",") + " DT"


def _enregistrer(doc):
    doc.flags.ignore_permissions = True
    doc.save()
    frappe.publish_realtime(EVENEMENT, {}, after_commit=True)


def _prevenir(users, texte, lien, doc):
    """Notification du Desk, notification du téléphone, et la barre (temps réel, `_enregistrer`)."""
    for user in dict.fromkeys(u for u in users if u and u != frappe.session.user):
        if not frappe.db.get_value("User", user, "enabled"):
            continue
        frappe.get_doc({"doctype": "Notification Log", "for_user": user, "type": "Alert", "subject": texte, "link": lien,
                        "from_user": frappe.session.user}).insert(ignore_permissions=True)
        frappe.get_doc({"doctype": "PWA Notification", "from_user": frappe.session.user, "to_user": user, "message": texte,
                        "reference_document_type": DOCTYPE, "reference_document_name": doc.name}).insert(ignore_permissions=True)


# ── 1. La demande ──────────────────────────────────────────────────────────────────────────────────────────────────

def _creer(employe, montant, motif):
    if frappe.db.exists(DOCTYPE, {"employe": employe, "statut": ["in", [DEMANDEE, ACCORDEE]]}):
        frappe.throw(_("Une avance est déjà en cours : attendez la réponse ou confirmez la réception."))
    nom = frappe.db.get_value("Employee", employe, "employee_name")
    return frappe.get_doc({"doctype": DOCTYPE, "employe": employe, "nom_employe": nom, "statut": DEMANDEE,
                           "montant_demande": _montant(montant), "motif": (motif or "").strip()[:300]})


@frappe.whitelist(methods=["POST"])
def demander(montant, motif=None) -> dict:
    from customization_app.rh_technicien import _mon_employe
    doc = _creer(_mon_employe().name, montant, motif)
    _enregistrer(doc)
    _prevenir([valideur_de(frappe.session.user)], _("💶 {0} demande une avance de {1}").format(
        doc.nom_employe, dinars(doc.montant_demande)), LIEN_RESPONSABLE, doc)
    return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def retirer(name) -> dict:
    from customization_app.rh_technicien import _mon_employe
    doc = _lire(name, DEMANDEE)
    if doc.employe != _mon_employe().name:
        frappe.throw(_("Cette demande n'est pas la vôtre."), frappe.PermissionError)
    doc.statut = ANNULEE
    _enregistrer(doc)
    return {"name": doc.name}


# ── 2. L'accord ────────────────────────────────────────────────────────────────────────────────────────────────────

def _accorder(doc, montant, message, caisse):
    from customization_app import caisse_depenses as CD
    doc.update({"statut": ACCORDEE, "montant": _montant(montant), "traite_par": frappe.session.user,
                "traite_le": now_datetime(), "reponse": (message or "").strip()[:300],
                "caisse": CD.caisse_payeuse_valide(caisse) or CD.caisse_de_l_utilisateur()})
    _enregistrer(doc)
    qui = frappe.utils.get_fullname(frappe.session.user)
    if flt(doc.montant, 3) == flt(doc.montant_demande, 3):
        texte = _("✅ {0} a accordé votre avance de {1}.").format(qui, dinars(doc.montant))
    else:
        texte = _("✅ {0} vous accorde {1} (vous aviez demandé {2}).").format(qui, dinars(doc.montant), dinars(doc.montant_demande))
    _prevenir([_user_de(doc.employe)], texte + " " + _("Confirmez dès que vous avez l’argent."), LIEN_EMPLOYE, doc)
    return {"name": doc.name, "montant": doc.montant}


@frappe.whitelist(methods=["POST"])
def accorder(name, montant, message=None, caisse=None) -> dict:
    doc = _lire(name, DEMANDEE)
    _exiger_valideur(doc)
    return _accorder(doc, montant, message, caisse)


@frappe.whitelist(methods=["POST"])
def saisir_pour(employe, montant, motif=None, caisse=None) -> dict:
    """Le responsable donne une avance sans demande écrite : l'employé confirme la réception comme les autres."""
    if frappe.db.get_value("Employee", employe, "status") != "Active":
        frappe.throw(_("Choisissez un employé actif."))
    doc = _creer(employe, montant, motif)
    _exiger_valideur(doc)
    return _accorder(doc, montant, None, caisse)


@frappe.whitelist(methods=["POST"])
def refuser(name, message=None) -> dict:
    """Refuser une demande, ou revenir sur un accord tant que l'employé n'a pas confirmé."""
    statut = frappe.db.get_value(DOCTYPE, name, "statut")
    doc = _lire(name, ACCORDEE if statut == ACCORDEE else DEMANDEE)
    _exiger_valideur(doc)
    doc.update({"statut": REFUSEE, "traite_par": frappe.session.user, "traite_le": now_datetime(),
                "reponse": (message or "").strip()[:300]})
    _enregistrer(doc)
    texte = _("❌ {0} n’a pas accordé votre avance de {1}.").format(
        frappe.utils.get_fullname(frappe.session.user), dinars(doc.montant_demande))
    _prevenir([_user_de(doc.employe)], texte + (" " + doc.reponse if doc.reponse else ""), LIEN_EMPLOYE, doc)
    return {"name": doc.name}


# ── 3. La réception : l'argent sort de la caisse ───────────────────────────────────────────────────────────────────

def _lignes(debit, credit, montant, employe=None) -> list[dict]:
    """Les deux lignes d'une écriture ; l'employé est porté par la ligne du compte d'avances. PURE."""
    from customization_app.caisse_depenses import CC
    out = [{"account": debit, "debit_in_account_currency": montant, "cost_center": CC},
           {"account": credit, "credit_in_account_currency": montant, "cost_center": CC}]
    for ligne in out:
        if employe and ligne["account"] == COMPTE_AVANCES:
            ligne.update({"party_type": "Employee", "party": employe})
    return out


@frappe.whitelist(methods=["POST"])
def confirmer(name) -> dict:
    from customization_app import caisse_depenses as CD
    from customization_app.rh_technicien import _mon_employe
    doc = _lire(name, ACCORDEE)
    if doc.employe != _mon_employe().name:
        frappe.throw(_("Seul l’employé confirme qu’il a reçu l’argent."), frappe.PermissionError)
    titre = _("Avance sur salaire — {0}").format(doc.nom_employe)
    je = CD._ecriture(_lignes(COMPTE_AVANCES, CD.COMPTE_ESPECES, flt(doc.montant, 3), doc.employe), titre, [
        titre, "Type : " + TYPE, CD.MENTION_PAYEUR + doc.caisse,
        MENTION_ACCORD + (CD.caisse_de_l_utilisateur(doc.traite_par) or doc.traite_par),
        _("Réception confirmée par {0} ({1})").format(doc.nom_employe, doc.name)])
    doc.update({"statut": RECUE, "recue_le": now_datetime(), "recue_par": frappe.session.user, "ecriture": je.name})
    _enregistrer(doc)
    texte = _("💶 {0} confirme avoir reçu {1}").format(doc.nom_employe, dinars(doc.montant))
    _prevenir([doc.traite_par], texte, LIEN_RESPONSABLE, doc)
    if doc.traite_par != _direction():
        _prevenir([_direction()], texte + _(" d’avance : à mettre sur la fiche de paie ou non ?"), LIEN_RESPONSABLE, doc)
    return {"name": doc.name, "ecriture": je.name}


# ── 4. La décision de la direction ─────────────────────────────────────────────────────────────────────────────────

def _fiche_du(employe, mois):
    return frappe.db.get_value("Salary Slip", {"employee": employe, "start_date": mois, "docstatus": ["<", 2]},
                               ["name", "docstatus"], as_dict=True, order_by="creation desc")


def _defaire_decision(doc):
    """Retire l'avance de la fiche en brouillon, ou annule l'écriture « hors fiche »."""
    if doc.decision == SUR_FICHE and doc.ecriture_solde:
        frappe.throw(_("La fiche {0} est déjà validée avec cette avance : annulez d’abord la fiche.").format(doc.fiche))
    ancien = (doc.decision, doc.mois)
    if doc.ecriture_solde:
        _annuler_ecriture(doc.ecriture_solde)
    doc.update({"decision": "", "mois": None, "fiche": None, "ecriture_solde": None, "par_mois": 0, "retenues": []})
    return ancien


def _decider_le_reste(doc, decision):
    """Une avance déjà retirée en partie (petit à petit) : les mois faits ne bougent plus. Le reste peut passer hors fiche,
    et en revenir ; pour finir en une fois, c'est le montant par mois qu'on change (avance_mois.regler)."""
    if decision == HORS_FICHE and doc.decision == PETIT_A_PETIT:
        du = avance_mois.reste(doc.montant, doc.retenues)
        if du <= avance_mois.RIEN:
            frappe.throw(_("Cette avance est déjà entièrement retirée."))
        doc.ecriture_solde = _ecriture_hors_fiche(doc, du)
        doc.set("retenues", [l for l in doc.retenues if l.ecriture])
    elif not decision and doc.decision == HORS_FICHE:
        _annuler_ecriture(doc.ecriture_solde)
        doc.ecriture_solde, decision = None, PETIT_A_PETIT
    else:
        frappe.throw(_("Une partie est déjà retirée des fiches validées : changez le montant par mois, ou passez le reste hors fiche."))
    doc.update({"decision": decision, "decide_par": frappe.session.user, "decide_le": now_datetime()})
    _enregistrer(doc)
    _recalculer_brouillons(doc.employe)
    return {"name": doc.name, "decision": doc.decision, "net": None}


def _ecriture_hors_fiche(doc, montant) -> str:
    from customization_app import caisse_depenses as CD
    return CD._ecriture(_lignes(CD.COMPTE_DEPENSE_DEFAUT, COMPTE_AVANCES, montant, doc.employe), doc.nom_employe,
                        [_("Avance hors fiche — {0}").format(doc.nom_employe),
                         _("Déduite du complément payé en espèces ({0})").format(doc.name)], prefixe=_("Avance hors fiche — ")).name


def _annuler_ecriture(nom):
    je = frappe.get_doc("Journal Entry", nom)
    if je.docstatus == 1:
        je.flags.ignore_permissions = True
        je.flags.avance_salaire = True
        je.cancel()


def _recalculer(employe, mois, enlever=0.0):
    """Le brouillon de fiche du mois, recalculé avec les avances décidées. `enlever` : part saisie à la main (✏️) que
    cette avance remplace. Rend le net, ou None s'il n'y a pas encore de fiche (elle les prendra à sa création)."""
    fiche = _fiche_du(employe, mois)
    if not fiche or fiche.docstatus:
        return None
    slip = frappe.get_doc("Salary Slip", fiche.name)
    if enlever:
        for r in slip.deductions:
            if r.salary_component == COMPOSANT:
                r.amount = max(0.0, flt(flt(r.amount) - enlever, 3))
                break
    slip.flags.ignore_permissions = True
    slip.save()
    return flt(slip.net_pay, 3)


def _recalculer_brouillons(employe):
    """Avance petit à petit : tous les brouillons de l'employé, du plus ancien au plus récent (un mois change le reste)."""
    from customization_app.paie import libelle_mois
    for mois in sorted(avance_mois._brouillons(employe)):
        net = _recalculer(employe, mois)
        if net is not None and net < 0:
            frappe.throw(_("L’avance dépasse le net de {0} : retirez moins ce mois-là.").format(libelle_mois(mois)))


@frappe.whitelist(methods=["POST"])
def decider(name, decision=None, mois=None, remplace_manuel=0, par_mois=None) -> dict:
    """`decision` : « Sur la fiche » (avec `mois`), « Petit à petit » (`mois` = première fiche, `par_mois`), « Hors fiche »,
    ou vide pour remettre en attente.
    `remplace_manuel` : l'avance déjà saisie à la main sur la fiche (✏️) est la même, ne pas la compter deux fois ;
    c'est aussi le seul cas où une fiche déjà VALIDÉE est acceptée (elle ne change pas, l'avance est soldée)."""
    from customization_app.paie import libelle_mois
    _exiger_decideur()
    if decision not in (None, "", SUR_FICHE, PETIT_A_PETIT, HORS_FICHE):
        frappe.throw(_("Décision inconnue."))
    doc = _lire(name, RECUE)
    if any(l.ecriture for l in doc.retenues):
        return _decider_le_reste(doc, decision)
    petit = decision == PETIT_A_PETIT
    remplace_manuel = 0 if petit else cint(remplace_manuel)
    avant, mois_avant = _defaire_decision(doc)
    montant, validee = flt(doc.montant, 3), None
    premier = getdate(get_first_day(getdate(mois or nowdate()))) if decision == SUR_FICHE or petit else None
    if petit:
        doc.par_mois = avance_mois.verifier(montant, par_mois)
        if premier < getdate(get_first_day(getdate(nowdate()))) and not _fiche_du(doc.employe, premier):
            frappe.throw(_("{0} est passé et n’a pas de fiche : choisissez un autre premier mois.").format(libelle_mois(premier)))
    if premier:
        fiche = _fiche_du(doc.employe, premier)
        validee = fiche.name if fiche and fiche.docstatus == 1 else None
        if validee and not (cint(remplace_manuel) and part_manuelle(*_avance_de_la_fiche(validee)) >= montant - 0.0005):
            frappe.throw(_("La fiche de {0} est déjà validée : choisissez le mois suivant, ou annulez-la d’abord.").format(
                libelle_mois(premier)))
    doc.update({"decision": decision or "", "mois": premier, "decide_par": frappe.session.user if decision else None,
                "decide_le": now_datetime() if decision else None})
    if decision == HORS_FICHE:
        doc.ecriture_solde = _ecriture_hors_fiche(doc, montant)
    _enregistrer(doc)
    if avant == SUR_FICHE and mois_avant and getdate(mois_avant) != premier:
        _recalculer(doc.employe, getdate(mois_avant))
    net = None
    if petit or avant == PETIT_A_PETIT:
        _recalculer_brouillons(doc.employe)
    if validee:
        slip = frappe.get_doc("Salary Slip", validee)
        slip.db_set("custom_avances_decidees", flt(flt(slip.custom_avances_decidees) + montant, 3), update_modified=False)
        fiche_validee(slip)
    elif premier:
        net = _recalculer(doc.employe, premier, montant if cint(remplace_manuel) else 0.0)
        if net is not None and net < 0:
            frappe.throw(_("L’avance dépasse le net de {0} : choisissez un autre mois, ou hors fiche.").format(libelle_mois(premier)))
    return {"name": doc.name, "decision": doc.decision, "net": net}


# ── Fiche de paie et virement ──────────────────────────────────────────────────────────────────────────────────────

def _sur_fiche(employe, mois) -> list[dict]:
    """Ce que la direction retire de la fiche de ce mois : les avances en une fois, et la part du mois des autres."""
    return frappe.get_all(DOCTYPE, filters={"employe": employe, "statut": RECUE, "decision": SUR_FICHE,
                                            "mois": getdate(get_first_day(getdate(mois)))},
                          fields=["name", "montant", "ecriture_solde"], order_by="creation") + avance_mois.dus(mois, employe)


def part_manuelle(total, decidees) -> float:
    """Ce que la ligne « Avance sur salaire » d'une fiche porte en plus des avances décidées. PURE."""
    return max(0.0, flt(flt(total) - flt(decidees), 3))


def poser_sur_fiche(slip):
    """La ligne « Avance sur salaire » = la part saisie à la main (✏️) + les avances mises sur la fiche par la
    direction. Rejouable : `custom_avances_decidees` garde la part décidée au passage précédent."""
    lignes = [r for r in slip.deductions if r.salary_component == COMPOSANT and not r.get("additional_salary")]
    manuel = part_manuelle(sum(flt(r.amount) for r in lignes), slip.get("custom_avances_decidees"))
    decidees = flt(sum(flt(a.montant) for a in _sur_fiche(slip.employee, slip.start_date)), 3)
    slip.custom_avances_decidees = decidees
    total = flt(manuel + decidees, 3)
    if len(lignes) > (1 if total else 0):
        garder = lignes[:1] if total else []
        slip.set("deductions", [r for r in slip.deductions if r not in lignes or r in garder])
        lignes = garder
    if not total:
        return
    ligne = lignes[0] if lignes else slip.append("deductions", {"salary_component": COMPOSANT, "abbr": "AVANCE"})
    ligne.amount = ligne.default_amount = total
    ligne.additional_amount = ligne.depends_on_payment_days = 0


def fiche_validee(slip, method=None):
    """Salary Slip on_submit : le salaire est dû en entier, l'avance en a payé une part (Salaire / Avances)."""
    from customization_app import caisse_depenses as CD
    from customization_app.paie import libelle_mois
    for a in _sur_fiche(slip.employee, slip.start_date):
        if a.ecriture_solde:
            continue
        titre = _("Avance retenue sur la fiche de {0} — {1}").format(libelle_mois(slip.start_date), slip.employee_name)
        je = CD._ecriture(_lignes(COMPTE_SALAIRE, COMPTE_AVANCES, flt(a.montant, 3), slip.employee), slip.employee_name,
                          [titre, "%s · %s" % (slip.name, a.name)], prefixe=_("Avance retenue — "),
                          date=min(getdate(slip.end_date), getdate(nowdate())))
        if a.get("petit"):
            avance_mois.noter(a.name, slip.start_date, a.montant, slip.name, je.name)
        else:
            frappe.db.set_value(DOCTYPE, a.name, {"fiche": slip.name, "ecriture_solde": je.name})


def fiche_annulee(slip, method=None):
    """Salary Slip on_cancel : l'avance redevient due ; la fiche corrigée la reprendra."""
    for a in frappe.get_all(DOCTYPE, filters={"fiche": slip.name}, fields=["name", "ecriture_solde"]):
        frappe.db.set_value(DOCTYPE, a.name, {"fiche": None, "ecriture_solde": None})
        if a.ecriture_solde:
            _annuler_ecriture(a.ecriture_solde)
    for ecriture in avance_mois.fiche_annulee(slip.name):
        _annuler_ecriture(ecriture)


def ecriture_annulee(je, method=None):
    """Journal Entry on_cancel, annulée ailleurs qu'ici (« Défaire » de la caisse, fiche de l'écriture)."""
    if je.flags.get("avance_salaire"):
        return
    a = frappe.db.get_value(DOCTYPE, {"ecriture_solde": je.name}, ["name", "decision"], as_dict=True)
    if a:
        if a.decision == SUR_FICHE:
            frappe.throw(_("Cette écriture vient d’une fiche de paie validée ({0}) : annulez plutôt la fiche.").format(a.name))
        partie = frappe.db.exists(avance_mois.LIGNE, {"parent": a.name, "ecriture": ["is", "set"]})
        frappe.db.set_value(DOCTYPE, a.name, {"decision": PETIT_A_PETIT, "ecriture_solde": None} if partie else
                            {"decision": "", "mois": None, "ecriture_solde": None})
    petit = frappe.db.get_value(avance_mois.LIGNE, {"ecriture": je.name}, "parent")
    if petit:
        frappe.throw(_("Cette écriture vient d’une fiche de paie validée ({0}) : annulez plutôt la fiche.").format(petit))
    for champ in ("ecriture", "ecriture_reprise"):
        for a in frappe.get_all(DOCTYPE, filters={champ: je.name, "statut": RECUE}, fields=["name", "decision", "ecriture_reprise"]):
            if a.decision:
                frappe.throw(_("L’avance {0} est déjà décidée ({1}) : remettez-la d’abord en attente dans « Contrôle de la paie ».").format(
                    a.name, a.decision))
            # Une dépense reprise redevient une simple dépense ; une avance du parcours attend de nouveau sa réception.
            frappe.db.set_value(DOCTYPE, a.name, {"statut": ANNULEE} if a.ecriture_reprise else
                                {"statut": ACCORDEE, "ecriture": None, "recue_le": None, "recue_par": None})
            if champ == "ecriture" and a.ecriture_reprise:
                _annuler_ecriture(a.ecriture_reprise)
    frappe.publish_realtime(EVENEMENT, {}, after_commit=True)


def retenue_du_virement(regle, date) -> float:
    """Ce que le virement du salaire doit perdre : les avances et l'autre retenue portées par la fiche de ce mois (sans
    fiche encore : les avances décidées). Appelée par bank_retenue_sync, dont la dépense récurrente « Salaire … » porte
    un montant fixe — sans cela l'argent serait payé deux fois."""
    from customization_app.depart_employe import lignes_salaire_de
    from customization_app.paie import AUTRE_RETENUE
    mois, dus = getdate(get_first_day(getdate(date))), {}
    for a in frappe.get_all(DOCTYPE, filters={"statut": RECUE, "decision": SUR_FICHE, "mois": mois},
                            fields=["employe", "nom_employe", "montant"]):
        dus[a.employe] = (a.nom_employe, dus.get(a.employe, ("", 0.0))[1] + flt(a.montant))
    for a in avance_mois.dus(mois):
        dus[a.employe] = (a.nom_employe, dus.get(a.employe, ("", 0.0))[1] + flt(a.montant))
    for f in frappe.db.sql("""SELECT s.employee, s.employee_name, SUM(IF(d.salary_component IN %s, d.amount, 0)) montant
                              FROM `tabSalary Slip` s JOIN `tabSalary Detail` d ON d.parent = s.name AND d.parentfield = 'deductions'
                              WHERE s.start_date = %s AND s.docstatus < 2 GROUP BY s.name""",
                           ((COMPOSANT, AUTRE_RETENUE), mois), as_dict=True):
        dus[f.employee] = (f.employee_name, flt(f.montant))
    return flt(sum(m for nom, m in dus.values() if m and lignes_salaire_de(nom, [regle])), 3)


# ── Une dépense de caisse qui était une avance ─────────────────────────────────────────────────────────────────────

def _depenses_ressemblantes(du, au, ecriture=None) -> list[dict]:
    from customization_app import caisse_depenses as CD
    return frappe.db.sql(
        """SELECT je.name, je.posting_date AS date, je.cheque_no AS libelle, SUM(jea.debit) AS montant
           FROM `tabJournal Entry` je INNER JOIN `tabJournal Entry Account` jea ON jea.parent = je.name
           WHERE je.docstatus = 1 AND jea.account = %(compte)s AND jea.debit > 0 AND je.cheque_no LIKE %(prefixe)s
             AND (%(ecriture)s IS NOT NULL AND je.name = %(ecriture)s
                  OR %(ecriture)s IS NULL AND je.posting_date BETWEEN %(du)s AND %(au)s AND je.cheque_no REGEXP %(mots)s)
             AND NOT EXISTS (SELECT 1 FROM `tabAvance sur Salaire` a WHERE a.ecriture = je.name AND a.statut = 'Reçue')
           GROUP BY je.name ORDER BY je.posting_date, je.creation""",
        {"compte": CD.COMPTE_DEPENSE_DEFAUT, "prefixe": CD.PREFIXE_CAISSE.rstrip() + "%", "du": du, "au": au,
         "mots": MOTS_AVANCE, "ecriture": ecriture}, as_dict=True)


@frappe.whitelist(methods=["POST"])
def reprendre(ecriture, parts) -> list:
    """La dépense `ecriture` était une avance : une avance reçue par employé (`parts` : [{employe, montant}]), et une
    écriture Avances / Dépenses non déclarées à la même date. Les espèces ne bougent pas."""
    from customization_app import caisse_depenses as CD
    _exiger_decideur()
    frappe.db.sql("SELECT name FROM `tabJournal Entry` WHERE name = %s FOR UPDATE", ecriture)
    trouvee = _depenses_ressemblantes(None, None, ecriture)
    if not trouvee:
        frappe.throw(_("Cette dépense est déjà reprise, ou n’est pas une dépense de caisse non déclarée."))
    d = trouvee[0]
    parts = [(p.get("employe"), flt(p.get("montant"), 3)) for p in (json.loads(parts) if isinstance(parts, str) else parts)]
    parts = [p for p in parts if p[0] and p[1] > 0]
    if len({e for e, _m in parts}) != len(parts):
        frappe.throw(_("Chaque employé une seule fois."))
    if not parts or abs(sum(m for _e, m in parts) - flt(d.montant, 3)) > 0.0005:
        frappe.throw(_("Le partage doit faire {0} au total.").format(dinars(d.montant)))
    libelle = (d.libelle or "").replace(CD.PREFIXE_CAISSE, "")
    lignes = [{"account": COMPTE_AVANCES, "debit_in_account_currency": m, "cost_center": CD.CC, "party_type": "Employee",
               "party": e} for e, m in parts]
    lignes.append({"account": CD.COMPTE_DEPENSE_DEFAUT, "credit_in_account_currency": flt(d.montant, 3), "cost_center": CD.CC})
    je = CD._ecriture(lignes, libelle, [_("Dépense de caisse {0} reprise en avance sur salaire").format(d.name), libelle],
                      prefixe=_("Reprise en avance — "), date=d.date)
    noms = []
    for employe, montant in parts:
        doc = frappe.get_doc({"doctype": DOCTYPE, "employe": employe, "statut": RECUE, "montant_demande": montant, "montant": montant,
                              "nom_employe": frappe.db.get_value("Employee", employe, "employee_name"), "motif": libelle[:300],
                              "recue_le": d.date, "ecriture": d.name, "ecriture_reprise": je.name})
        _enregistrer(doc)
        noms.append(doc.name)
    return noms


# ── Lecture : pages et barre ───────────────────────────────────────────────────────────────────────────────────────

CHAMPS = ["name", "employe", "nom_employe", "statut", "montant_demande", "montant", "motif", "reponse", "caisse", "traite_par",
          "traite_le", "recue_le", "decision", "mois", "par_mois", "fiche", "creation"]


def pour_employe(employe) -> list[dict]:
    lignes = frappe.get_all(DOCTYPE, filters={"employe": employe, "statut": ["!=", ANNULEE]}, fields=CHAMPS,
                            order_by="creation desc", limit_page_length=8)
    retirees = avance_mois.lignes_de([a.name for a in lignes if a.decision == PETIT_A_PETIT])
    for a in lignes:
        a["valideur"] = frappe.utils.get_fullname(a.traite_par or valideur_de(_user_de(employe)))
        # L'employé voit ce qui est retiré de sa fiche ; le « hors fiche » reste entre lui et la direction.
        a["retenue_le"] = str(a.mois) if a.decision == SUR_FICHE else None
        petit = a.decision == PETIT_A_PETIT
        a["reste"] = avance_mois.reste(a.montant, retirees[a.name]) if petit else None
        a["par_mois"] = a.par_mois if petit else None
        for champ in ("decision", "mois", "fiche", "traite_par", "caisse"):
            a.pop(champ, None)
    return lignes


def pour_controle(premier, fin) -> dict:
    """Le bloc « Avances » de « Contrôle de la paie » : à traiter, à confirmer, à décider, décidées ce mois-ci."""
    lignes = frappe.get_all(DOCTYPE, filters={"statut": ["in", [DEMANDEE, ACCORDEE, RECUE]]}, fields=CHAMPS, order_by="creation",
                            limit_page_length=0)
    decideur, moi = est_decideur(), frappe.session.user
    out = {"decideur": decideur, "direction": frappe.utils.get_fullname(_direction()), "a_traiter": [], "a_confirmer": [],
           "a_decider": [], "petit_a_petit": [], "decidees": []}
    retirees = avance_mois.lignes_de([a.name for a in lignes if a.par_mois])
    partis = set(frappe.get_all("Employee", filters={"status": "Left"}, pluck="name"))
    for a in lignes:
        a["reste"] = avance_mois.reste(a.montant, retirees[a.name]) if a.decision == PETIT_A_PETIT else 0.0
        if a.decision == PETIT_A_PETIT:
            a["plan"] = [dict(e, mois=str(e["mois"])) for e in avance_mois.plan(a, retirees[a.name])]
            a["parti"] = a.employe in partis
        elif a.par_mois:            # commencée petit à petit, le reste passé hors fiche
            a["hors_fiche"] = avance_mois.reste(a.montant, retirees[a.name])
    for a in lignes:
        if a.statut == RECUE and a.decision == PETIT_A_PETIT:
            # Tant qu'il reste quelque chose à retirer, et le mois où elle finit.
            if a.reste > avance_mois.RIEN or any(e["mois"] == str(premier) for e in a.plan):
                out["petit_a_petit"].append(a)
            continue
        if a.statut == RECUE and a.decision:
            if getdate(a.mois or a.recue_le) == premier or (not a.mois and premier <= getdate(a.recue_le) <= fin):
                out["decidees"].append(a)
            continue
        fiche = _fiche_du(a.employe, premier)
        a["net"] = flt(frappe.db.get_value("Salary Slip", fiche.name, "net_pay"), 3) if fiche else None
        a["fiche_validee"] = bool(fiche and fiche.docstatus)
        a["manuel"] = part_manuelle(*_avance_de_la_fiche(fiche.name)) if fiche else 0.0
        a["en_cours"] = flt(sum(b.reste or (0.0 if b.decision else flt(b.montant)) for b in lignes
                                if b.employe == a.employe and b.statut == RECUE and b.name != a.name), 3)
        a["user"] = _user_de(a.employe)
        a["mienne"] = a.user == moi
        a["valideur"] = frappe.utils.get_fullname(valideur_de(a.user))
        out[{DEMANDEE: "a_traiter", ACCORDEE: "a_confirmer"}.get(a.statut, "a_decider")].append(a)
    out["depenses"] = [dict(d, date=str(d.date), libelle=(d.libelle or "").split(" — ", 1)[-1])
                       for d in _depenses_ressemblantes(premier, fin)] if decideur else []
    # Donner une avance sans demande : les actifs. Reprendre une dépense : les partis aussi (c'est souvent au départ
    # qu'on cherche ce qui a été avancé).
    out["employes"] = frappe.get_all("Employee", filters={"status": ["!=", "Inactive"]},
                                     fields=["name", "employee_name", "status", "user_id"], order_by="employee_name")
    return out


def _avance_de_la_fiche(nom) -> tuple[float, float]:
    total = frappe.db.sql("""SELECT COALESCE(SUM(amount), 0) FROM `tabSalary Detail` WHERE parent = %s AND salary_component = %s
                             AND parentfield = 'deductions'""", (nom, COMPOSANT))[0][0]
    return flt(total), flt(frappe.db.get_value("Salary Slip", nom, "custom_avances_decidees"))


@frappe.whitelist()
def barre() -> dict | None:
    from customization_app.deploiement import base_en_retard
    try:
        return _barre()
    except frappe.db.ProgrammingError as e:
        if base_en_retard(e):
            return None
        raise


def _barre() -> dict | None:
    """Une seule phrase pour la barre du haut, la plus urgente pour CET utilisateur ; None s'il n'a rien à faire."""
    user = frappe.session.user
    if user == "Guest":
        return None
    employe = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
    if employe:
        a = frappe.db.get_value(DOCTYPE, {"employe": employe, "statut": ACCORDEE}, ["name", "montant", "traite_par"], as_dict=True)
        if a:
            return {"cle": a.name + ACCORDEE, "lien": "rh-technicien", "bouton": _("Confirmer"), "texte": _(
                "{0} vous accorde {1} d’avance : argent reçu ?").format(
                    frappe.utils.get_fullname(a.traite_par), dinars(a.montant))}
    if user not in (_gerant(), _direction()):
        return None
    demandes = [a for a in frappe.get_all(DOCTYPE, filters={"statut": DEMANDEE}, fields=["name", "employe", "nom_employe", "montant_demande"],
                                          order_by="creation") if valideur_de(_user_de(a.employe)) == user]
    if demandes:
        a, reste = demandes[0], len(demandes) - 1
        return {"cle": ",".join(d.name for d in demandes), "lien": "controle-paie", "bouton": _("Voir et répondre"), "texte": _(
            "{0} demande une avance de {1}").format(a.nom_employe, dinars(a.montant_demande))
            + (_(" (+ {0} autre(s))").format(reste) if reste else "")}
    if est_decideur(user):
        n = frappe.db.count(DOCTYPE, {"statut": RECUE, "decision": ["in", ["", None]]})
        if n:
            return {"cle": "decision%d" % n, "lien": "controle-paie", "bouton": _("Décider"), "texte": _(
                "{0} avance(s) donnée(s) : à mettre sur la fiche de paie ou non ?").format(n)}
    return None
