"""Double validation de la caisse journalière (décision utilisateur 04/10/2026).

Le circuit :
  1. l'EMPLOYÉ compte sa caisse et déclare ce qu'il REMET (espèces, nombre de
     chèques et de traites) et ce qu'il garde en fond de caisse — la Clôture
     Caisse naît en brouillon, statut « À collecter », signée par lui ;
  2. le RESPONSABLE DE COLLECTE (Config Caisse) reçoit, recompte et saisit ce
     qu'il a reçu : égal -> la clôture est soumise avec les deux signatures ;
     différent -> « Écart de remise », l'employé accepte le chiffre du
     responsable ou maintient le sien, le responsable tranche au tour suivant ;
  3. un DÉLÉGUÉ (Config Caisse) collecte en l'absence du titulaire : chaque
     caisse qu'il collecte entre dans une PASSATION ouverte à son nom, que le
     titulaire confirme à son retour (même boucle d'écart).
  4. le collecteur LIT les justifications des points de contrôle sur la carte de
     collecte et peut les CONTESTER (« Justification contestée », 05/10/2026) :
     l'employé rouvre et corrige ; collecter quand même = les accepter en l'état.

Sans double validation : la propre caisse du titulaire et la caisse globale
« Tous les employés » (direction), marquées `validation_seule`.

Le report du lendemain = espèces comptées − espèces remises (fond conservé).
Une Clôture Caisse ou une Passation ne se soumet QUE par ces API (hook
before_submit) : jamais depuis le formulaire standard.
"""

import base64

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate, now_datetime, nowdate

from customization_app import caisse_cloture as CL
from customization_app.caisse_paiements import a_compter
from customization_app import caisse_revue as CR

STATUT_A_COLLECTER = "À collecter"
STATUT_ECART = "Écart de remise"
STATUT_VALIDEE = "Validée"
STATUT_JUSTIF = "Justification contestée"
STATUTS_EN_ATTENTE = (STATUT_A_COLLECTER, STATUT_ECART, STATUT_JUSTIF)

PAS_OUVERTE = "Ouverte"
PAS_A_REMETTRE = "À remettre"
PAS_ECART = "Écart"
PAS_VALIDEE = "Validée"

EVENEMENT_TEMPS_REEL = "caisse_collecte"


# ── Config et rôles ──────────────────────────────────────────────────────────

def config():
    try:
        doc = frappe.get_cached_doc("Config Caisse")
    except Exception:
        return {"responsable": None, "responsables": [], "delegues": [], "hors_periode": [],
                "photo_obligatoire": 0, "date_depart": None, "departs": {}}
    titulaire = doc.get("responsable") or None
    jour = nowdate()
    lignes_co = [r for r in (doc.get("responsables") or []) if r.user and r.user != titulaire]
    co = [r.user for r in lignes_co if delegation_active(r.get("date_debut"), r.get("date_fin"), jour)]
    lignes_del = [d for d in (doc.get("delegues") or []) if d.user and d.user != titulaire and d.user not in co]
    delegues = [d.user for d in lignes_del if delegation_active(d.get("date_debut"), d.get("date_fin"), jour)]
    # Inscrit avec une période DÉPASSÉE (ou pas encore ouverte) : aucun droit, même membre de la
    # direction codée en dur — la période que l'utilisateur a saisie fait foi (04/10/2026).
    hors_periode = [x.user for x in lignes_co + lignes_del if x.user not in co and x.user not in delegues]
    return {
        "responsable": titulaire,
        # Tous les titulaires (le responsable + les co-titulaires) : collectent sans passation.
        "responsables": ([titulaire] if titulaire else []) + co,
        # Délégués EN PÉRIODE seulement : hors période, simple employé (sa caisse, rien d'autre).
        "delegues": delegues,
        "hors_periode": hors_periode,
        "photo_obligatoire": cint(doc.get("photo_remise_obligatoire")),
        # Remise à zéro : les clôtures antérieures à cette date ne font plus report.
        "date_depart": (str(doc.get("date_depart")) if doc.get("date_depart") else None),
        # Par caisse (prime sur la date générale) : {nom de caisse: date}.
        "departs": {(r.caisse or "").strip(): str(r.date_depart) for r in (doc.get("departs") or [])
                    if r.caisse and r.date_depart},
    }


@frappe.whitelist()
def noms_caisses():
    """Pour le réglage « Date de départ par caisse » : les noms exacts acceptés."""
    frappe.only_for(("System Manager", "Accounts Manager"))
    from customization_app.rapport_caisse_journaliere import noms_caisses as _noms
    return _noms()


def date_depart_pour(caisse, cfg):
    """La date de remise à zéro qui vaut pour CETTE caisse : la sienne si réglée, sinon la générale."""
    return (cfg.get("departs") or {}).get((caisse or "").strip()) or cfg.get("date_depart")


def delegation_active(date_debut, date_fin, jour):
    """Une ligne (délégué ou co-titulaire) vaut pendant sa période ; bornes vides = sans limite."""
    jour = getdate(jour)
    if date_debut and jour < getdate(date_debut):
        return False
    if date_fin and jour > getdate(date_fin):
        return False
    return True


def peut_voir_toutes_les_caisses(user=None):
    """Qui voit les caisses des AUTRES (décision utilisateur 04/10/2026) : les responsables de
    collecte, les délégués en période, la direction, System Manager. Les autres : leur caisse."""
    user = user or frappe.session.user
    if "System Manager" in frappe.get_roles(user):
        return True
    return role_collecte(user) is not None


def est_responsable_sous_traitant(user=None):
    from customization_app.sous_traitant import ROLE_RESPONSABLE
    return ROLE_RESPONSABLE in frappe.get_roles(user or frappe.session.user)


def caisses_sous_traitants() -> set:
    """Les noms de caisse des sous-traitants actifs (= leur nom d'employé)."""
    if not frappe.db.has_column("Employee", "custom_sous_traitant"):
        return set()
    return set(frappe.get_all("Employee", filters={"custom_sous_traitant": 1, "status": "Active"}, pluck="employee_name"))


# Comptes TECHNIQUES : les robots (synchronisation TEJ, régénération des paiements d'une commande…)
# écrivent sous « Administrator ». Une pièce recréée par un robot change d'auteur et tomberait dans une
# caisse fantôme « Administrator » (constaté le 22/10/2026 : traite SCPS de Néjib) — on ne la montre pas.
CAISSES_TECHNIQUES = {"Administrator"}


def caisses_partenaires() -> set:
    """Les caisses des PARTENAIRES (Economiq) : leurs encaissements vont sur LEUR compte (« Economiq Aqua
    Solution - A&S »), jamais dans un tiroir de la société — rien à compter ni à collecter (décision
    utilisateur 10/11/2026). Reconnus par IDENTIFIANT comme pour la visibilité, pas par nom : Economiq a
    deux orthographes (fiche Employé et compte utilisateur), on écarte les deux."""
    from customization_app.rapport_caisse_journaliere import ECONOMIQ_EMPLOYE, ECONOMIQ_UTILISATEUR
    noms = {frappe.db.get_value("Employee", ECONOMIQ_EMPLOYE, "employee_name"),
            frappe.db.get_value("User", ECONOMIQ_UTILISATEUR, "full_name")}
    return {n for n in noms if n}


def perimetre_sous_traitants(user=None) -> set:
    """Les caisses qu'un « Responsable sous-traitant » voit et collecte EN PLUS de la sienne quand il n'est pas
    collecteur par ailleurs (décision utilisateur 31/10/2026) ; vide sinon."""
    user = user or frappe.session.user
    if role_collecte(user) or not est_responsable_sous_traitant(user):
        return set()
    return caisses_sous_traitants()


def role_collecte_pour(caisse, user=None):
    """Le rôle de collecte SUR UNE CAISSE. Un Responsable sous-traitant est « titulaire » sur la caisse d'un
    sous-traitant, quel que soit son rôle de Config Caisse : il valide directement et l'argent entre dans SA caisse
    du jour par le transfert des encaissements (sous_traitant_caisse) — pas de passation, sinon il remettrait deux
    fois (passation + sa propre clôture). Ailleurs : le rôle de Config Caisse."""
    user = user or frappe.session.user
    if caisse and est_responsable_sous_traitant(user) and CL._est_caisse_sous_traitant(caisse):
        return "titulaire"
    return role_collecte(user)


def role_collecte(user=None):
    """« titulaire » (le responsable de collecte), « delegue », « direction »
    (collecte comme un délégué : l'argent passe par ses mains, donc passation)
    ou None. Fonction pure sur (user, config, est_direction)."""
    user = user or frappe.session.user
    c = config()
    return _role(user, c["responsables"], c["delegues"],
                 user in CL.DIRECTION or "System Manager" in frappe.get_roles(user),
                 hors_periode=c["hors_periode"])


def _role(user, responsables, delegues, est_direction, hors_periode=()):
    """`responsables` = le titulaire et ses co-titulaires (liste). `hors_periode` = inscrits dont
    la période est dépassée : aucun droit, la période prime sur la direction codée en dur."""
    if user in (responsables or []):
        return "titulaire"
    if user in (delegues or []):
        return "delegue"
    if user in (hors_periode or ()):
        return None
    if est_direction:
        # Sans titulaire configuré, la direction collecte en titulaire (pas de passation possible :
        # personne pour la recevoir) ; avec un titulaire, l'argent passe par ses mains -> passation.
        return "titulaire" if not responsables else "direction"
    return None


def _exiger_collecteur(caisse=None):
    role = role_collecte_pour(caisse) if caisse else role_collecte()
    if not role:
        frappe.throw(_("La collecte des caisses est réservée au responsable de collecte, "
                       "à ses délégués et à la direction (Config Caisse) — et, pour les caisses des "
                       "sous-traitants, au Responsable sous-traitant."))
    return role


def mode_validation(caisse, user=None):
    """« seule » (titulaire sur SA caisse, direction sur la globale) ou « double »."""
    user = user or frappe.session.user
    if caisse == CL.CAISSE_GLOBALE:
        return "seule"
    if role_collecte(user) == "titulaire" and _caisse_de(user) == caisse:
        return "seule"
    return "double"


def _caisse_de(user):
    """Le nom de caisse (nom affiché) d'un utilisateur, comme la page le fait."""
    exclus_u, exclus_e = CL._exclusions()
    employees = [e for e in frappe.db.sql(
        """SELECT e.name AS employee_id, e.employee_name, e.user_id AS user_email
           FROM `tabEmployee` e""", as_dict=True)
        if e.employee_id not in exclus_e and (e.user_email or "") not in exclus_u]
    for e in employees:
        if (e.user_email or "") == user:
            return e.employee_name
    full = frappe.db.get_value("User", user, "full_name")
    return full or None


# ── Calculs purs ─────────────────────────────────────────────────────────────

def peut_agir_sur(cl, user=None):
    """Qui répond, rouvre ou annule un comptage : la personne qui a compté, le PROPRIÉTAIRE de la
    caisse (même si quelqu'un d'autre a compté pour lui), la direction."""
    user = user or frappe.session.user
    if cl.valide_par == user or CL._est_direction():
        return True
    if cl.caisse and cl.caisse in perimetre_sous_traitants(user):
        return True
    return bool(cl.caisse) and cl.caisse == _caisse_de(user)


def ecart_remise(declare, recu):
    """(espèces reçues − espèces remises), 3 décimales."""
    return round(float(recu or 0) - float(declare or 0), 3)


def remise_identique(declare, recu):
    """Vrai quand le responsable a reçu exactement ce que l'employé déclare :
    espèces à 0,001 près ET mêmes nombres de chèques et de traites — et, quand l'employé a écrit leurs montants
    (25/11/2026), mêmes montants."""
    if not (abs(ecart_remise(declare["especes"], recu["especes"])) < 0.0005
            and int(declare.get("nb_cheques") or 0) == int(recu.get("nb_cheques") or 0)
            and int(declare.get("nb_traites") or 0) == int(recu.get("nb_traites") or 0)):
        return False
    for cle in ("montant_cheques", "montant_traites"):
        if declare.get(cle) and abs(float(declare.get(cle) or 0) - float(recu.get(cle) or 0)) > 0.0005:
            return False
    return True


def bloque_collecte(cl):
    """Ce qui empêche de collecter ce comptage maintenant (25/11/2026) : un comptage PLUS ANCIEN de la même caisse
    attend encore (les comptages se collectent dans l'ordre, sinon le fond de départ du suivant peut devenir faux), ou
    son fond de départ ne correspond plus à ce que le comptage d'avant a laissé. -> le message, ou None."""
    avant = frappe.db.sql(
        """SELECT name, date_cloture FROM `tabCloture Caisse` WHERE caisse = %s AND docstatus = 0 AND statut IN %s
             AND date_cloture < %s ORDER BY date_cloture LIMIT 1""",
        (cl.caisse, tuple(STATUTS_EN_ATTENTE), cl.date_cloture), as_dict=True)
    if avant and cl.caisse != CL.CAISSE_GLOBALE:
        return _("Collectez d'abord la caisse de {0} du {1} ({2}) : les comptages d'une caisse se collectent dans "
                 "l'ordre.").format(cl.caisse, getdate(avant[0].date_cloture).strftime("%d/%m/%Y"), avant[0].name)
    return CL.ouverture_a_jour(cl)


def pieces_saisies(texte, nb_defaut=0):
    """(nombre, montant, détail) depuis « 455+955 » ; sans texte : (nb_defaut, 0, ""). ValueError si un morceau
    n'est pas un montant."""
    if texte is None or not str(texte).strip():
        return cint(nb_defaut), 0.0, ""
    montants, total = CL.lire_montants(str(texte))
    return len(montants), total, CL.texte_montants(montants)


def fond_conserve(comptees, remises):
    return round(float(comptees or 0) - float(remises or 0), 3)


def controler_remise(comptees, remises):
    """La remise ne peut ni être négative ni dépasser le comptage."""
    if comptees is None:
        raise ValueError("Comptez d'abord les espèces (montant obligatoire).")
    if float(comptees) < 0:
        raise ValueError("Les espèces comptées ne peuvent pas être négatives : comptez ce qu'il y a "
                         "réellement dans la caisse (0 si rien), l'écart s'explique dans la note.")
    if remises is None:
        raise ValueError("Indiquez les espèces remises au responsable (0 si rien).")
    if float(remises) < 0:
        raise ValueError("Les espèces remises ne peuvent pas être négatives.")
    if float(remises) - float(comptees) > 0.0005:
        raise ValueError("Les espèces remises (%s) dépassent les espèces comptées (%s)."
                         % (remises, comptees))


def _ligne_echange(prefixe, texte):
    return "[%s] %s — %s" % (str(now_datetime())[:16], prefixe, (texte or "").strip() or "—")


# ── Notifications (jamais bloquantes) ────────────────────────────────────────

def _prevenir(user, sujet, doctype, name):
    if not user or user == frappe.session.user:
        return
    try:
        frappe.get_doc({"doctype": "Notification Log", "for_user": user, "type": "Alert",
                        "subject": sujet, "document_type": doctype, "document_name": name,
                        }).insert(ignore_permissions=True)
        frappe.publish_realtime(EVENEMENT_TEMPS_REEL, {"name": name}, user=user, after_commit=True)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "caisse_collecte: notification")


def _collecteurs():
    c = config()
    users = set(c["responsables"])
    users.update(c["delegues"])
    return users


def notifier_collecteurs(doc, rouverte=False):
    sujet = "%s : %s (%s) — %s DT remis" % (
        "Comptage modifié par l'employé, à recollecter" if rouverte else "Caisse à collecter",
        doc.caisse, doc.date_cloture, CL._fmt_montant(doc.especes_remises))
    for u in _collecteurs() | ({doc.get("collecte_par_precedent")} - {None}):
        _prevenir(u, sujet, "Cloture Caisse", doc.name)


def justifications_depuis_controles(texte):
    """Inverse du format stocké (« libellé\n  → justification ») : {libellé: justification},
    pour pré-remplir le dialogue à la réouverture. Fonction pure."""
    out, libelle = {}, None
    for ligne in (texte or "").splitlines():
        if ligne.startswith("  → "):
            if libelle:
                out[libelle] = ligne[4:].strip()
        elif ligne.strip():
            libelle = ligne.strip()
    return out


def controles_en_liste(texte):
    """Le texte stocké des points justifiés -> [{libelle, justification}] dans l'ordre, pour la carte
    de collecte. Fonction pure."""
    return [{"libelle": k, "justification": v} for k, v in justifications_depuis_controles(texte).items()]


def rouvrir_comptage(doc, valeurs):
    """L'employé rouvre son comptage (04/10/2026) : le brouillon garde son numéro, reprend les
    nouvelles valeurs, et tout ce que le collecteur avait saisi est effacé — il devra recollecter.
    Refusé dès que la clôture est validée (docstatus 1)."""
    if doc.docstatus != 0 or doc.statut not in STATUTS_EN_ATTENTE:
        frappe.throw(_("La clôture {0} est validée : elle ne se rouvre plus.").format(doc.name))
    avant = "remis %s DT, comptées %s DT, %s chèque(s), %s traite(s)" % (
        CL._fmt_montant(doc.especes_remises), CL._fmt_montant(doc.especes_comptees),
        cint(doc.nb_cheques_remis), cint(doc.nb_traites_remis))
    ancien_collecteur = doc.collecte_par
    justifs_modifiees = (valeurs.get("controles") or "") != (doc.controles or "")
    doc.update(valeurs)
    doc.collecte_par = None
    doc.collecte_le = None
    doc.especes_recues = 0
    doc.nb_cheques_recus = 0
    doc.nb_traites_recus = 0
    for champ in ("montant_cheques_recus", "montant_traites_recus"):
        doc.set(champ, 0)
    for champ in ("detail_cheques_recus", "detail_traites_recus"):
        doc.set(champ, "")
    doc.ecart_remise = 0
    doc.statut = STATUT_A_COLLECTER
    doc.echanges = ((doc.echanges or "") + "\n" + _ligne_echange(
        "↩ %s rouvre et modifie son comptage (avant : %s)" % (frappe.session.user, avant),
        "maintenant : remis %s DT, comptées %s DT, %s chèque(s), %s traite(s)" % (
            CL._fmt_montant(doc.especes_remises), CL._fmt_montant(doc.especes_comptees),
            cint(doc.nb_cheques_remis), cint(doc.nb_traites_remis))
        + (" · justifications modifiées" if justifs_modifiees else ""))).strip()
    doc.flags.ignore_permissions = True
    doc.save(ignore_permissions=True)
    doc.collecte_par_precedent = ancien_collecteur
    return doc


# ── Finalisation (la seule porte vers docstatus 1) ───────────────────────────

def finaliser(doc, mesures=None, rapprochement=None, validation_seule=False):
    """Soumet la clôture (deux signatures, ou une seule marquée) et attache le PDF."""
    if validation_seule:
        doc.validation_seule = 1
        doc.collecte_par = None
        doc.collecte_le = None
    else:
        if not doc.collecte_par:
            frappe.throw(_("Clôture {0} : aucun collecteur — soumission refusée.").format(doc.name))
        doc.collecte_le = now_datetime()
    doc.statut = STATUT_VALIDEE
    doc.flags.collecte_ok = True
    doc.flags.ignore_permissions = True
    doc.save(ignore_permissions=True)
    doc.submit()

    m = mesures or CL._mesures(doc.caisse, doc.date_cloture)
    rap = rapprochement
    if rap is None and doc.caisse == CL.CAISSE_GLOBALE:
        rap = CL._rapprochement(doc.date_cloture)
    from frappe.utils.pdf import get_pdf
    from frappe.utils.file_manager import save_file
    pdf = get_pdf(CL._html_instantane(doc, m["data"], rap), dict(CL.OPTIONS_PDF))
    save_file("caisse-%s-%s.pdf" % (doc.caisse.replace(" ", "_"), doc.date_cloture), pdf,
              "Cloture Caisse", doc.name, is_private=1)
    # Sous-traitant (31/10/2026) : l'argent change de mains — ses paiements quittent son compte et entrent,
    # à la date de réception, dans la caisse du collecteur sur nos comptes (après l'instantané PDF).
    if CL._est_caisse_sous_traitant(doc.caisse):
        from customization_app import sous_traitant_caisse
        sous_traitant_caisse.transferer(doc)
    if not validation_seule:
        _prevenir(doc.valide_par, "Caisse %s du %s validée par %s%s" % (
            doc.caisse, doc.date_cloture, doc.collecte_par,
            (" — écart de remise %s DT" % CL._fmt_montant(doc.ecart_remise)) if flt(doc.ecart_remise) else ""),
            "Cloture Caisse", doc.name)
    return doc


def cloture_caisse_before_submit(doc, method=None):
    """Garde-fou : une Clôture Caisse ne se soumet que par la page (collecte ou
    validation seule) — jamais depuis le formulaire, même en System Manager."""
    if doc.flags.get("collecte_ok"):
        return
    frappe.throw(_("Une clôture de caisse se valide depuis la page Caisse journalière "
                   "(comptage de l'employé puis collecte par le responsable), jamais depuis ce formulaire."))


def passation_caisse_before_submit(doc, method=None):
    if doc.flags.get("collecte_ok"):
        return
    frappe.throw(_("Une passation se valide depuis la page Caisse journalière "
                   "(réception par le responsable de collecte), jamais depuis ce formulaire."))


def enregistrer_photo_remise(doc, photo, photo_nom=None):
    """La photo de l'enveloppe / du bordereau (data URL base64) attachée à la clôture."""
    if not photo:
        return
    from frappe.utils.file_manager import save_file
    contenu = photo.split(",", 1)[-1]
    f = save_file(photo_nom or "remise-%s-%s.jpg" % (doc.caisse.replace(" ", "_"), doc.date_cloture),
                  base64.b64decode(contenu), "Cloture Caisse", doc.name, is_private=1)
    doc.db_set("photo_remise", f.file_url, update_modified=False)
    doc.photo_remise = f.file_url


# ── Contrôles de la caisse globale ───────────────────────────────────────────

def controles_globale(date, data):
    """Pour « Tous les employés » : chaque caisse qui a la MOINDRE action ce jour-là (encaissement
    quel que soit le mode, dette comprise, commande, dépense — règle du 06/10/2026 ; avant : les
    espèces seules) doit être VALIDÉE (collectée) ; sinon la direction justifie."""
    date = getdate(date)
    points = []
    etats = {r.caisse: r for r in frappe.get_all(
        "Cloture Caisse", filters={"date_cloture": date, "docstatus": ["<", 2]},
        fields=["caisse", "statut", "docstatus", "name"])}
    cfg = config()
    from customization_app import caisse_sans_client

    for caisse, act in sorted(activite_par_caisse(data, caisse_sans_client.apports(date, date)).items()):
        if caisse == CL.CAISSE_GLOBALE or not caisse_active(act):
            continue
        depart = date_depart_pour(caisse, cfg)
        if depart and date < getdate(depart):
            continue                # avant la date de départ de cette caisse : rien ne compte
        cl = etats.get(caisse)
        if cl and cl.docstatus == 1:
            continue
        if cl:
            libelle = "Caisse %s : %s — comptée mais pas encore collectée (%s, %s)" % (
                caisse, resume_activite(act), cl.name, cl.statut)
        else:
            libelle = "Caisse %s : %s — pas comptée ni collectée" % (caisse, resume_activite(act))
        points.append({"cle": "caisse_non_collectee:%s" % caisse, "type": "caisse_non_collectee",
                       "bloquant": 0, "caisse": caisse, "montant": flt(flt(act["par_mode"].get("Espèces")) + act.get("sans_client", 0), 3),
                       "libelle": libelle})
    return points


# ── Activité d'une caisse et état depuis la remise à zéro (06/10/2026) ───────
# Règle utilisateur : une caisse est À COLLECTER dès qu'elle a la moindre action dans le rapport du
# jour, dette comprise — pas seulement des espèces. Le collecteur voit, caisse par caisse et jour par
# jour depuis la date de départ, ce qui n'a été ni compté ni collecté.

ETAT_VIDE = "vide"                # aucune action, aucun comptage
ETAT_AVANT = "avant"              # avant la date de départ de cette caisse
ETAT_A_COMPTER = "a_compter"      # aujourd'hui : actions, pas encore comptée (pas un retard)
ETAT_NON_COMPTEE = "non_comptee"  # jour passé : actions, jamais comptée
ETAT_DE_STATUT = {STATUT_A_COLLECTER: "a_collecter", STATUT_ECART: "ecart", STATUT_JUSTIF: "justif",
                  STATUT_VALIDEE: "validee"}
ETATS_A_REGLER = ("non_comptee", "a_collecter", "ecart", "justif")
JOURS_MAX = 62                    # au-delà, la grille commence 62 jours avant la date affichée
JOURS_SANS_DEPART = 7             # sans date de départ réglée : la dernière semaine


def commande_active(o):
    """Une commande du rapport est une action de la caisse, sauf une tâche ANNULÉE sans paiement du
    jour (rendez-vous annulé : rien à compter). Une dette n'est jamais une avance : elle n'est jamais
    `hors_periode` (rapport_caisse_journaliere.MODES_PAS_AVANCE), donc elle compte. Fonction pure."""
    if o.get("tache_status") != "Cancelled":
        return True
    return any(a_compter(p) for p in o.get("payments") or [])


def activite_par_caisse(data, sans_client=()):
    """{caisse: {commandes, par_mode, anciens, depenses, nb_depenses}} depuis le rapport d'UN jour
    (`get_data` sur toutes les caisses). `par_mode` = le récapitulatif du rapport, anciennes
    commandes comprises, dette comprise. Fonction pure."""
    out = {}

    def acc(nom):
        return out.setdefault(nom, {"commandes": 0, "par_mode": {}, "anciens": 0, "depenses": 0.0, "nb_depenses": 0})

    for e in (data or {}).get("employees") or []:
        n = sum(1 for o in e.get("orders") or [] if commande_active(o))
        if n:
            acc(e["employe"])["commandes"] += n
    for r in ((data or {}).get("recap") or {}).get("par_employe") or []:
        for mode, v in (r.get("par_mode") or {}).items():
            v = round(float(v or 0), 3)
            if abs(v) > 0.0005:
                pm = acc(r["employe"])["par_mode"]
                pm[mode] = round(pm.get(mode, 0) + v, 3)
    for p in ((data or {}).get("anciens") or {}).get("paiements") or []:
        if a_compter(p):
            acc(p.get("saisi_par") or "—")["anciens"] += 1
    for l in ((data or {}).get("depenses") or {}).get("lignes") or []:
        # La caisse du payeur quand un collègue a payé (« Payée de la caisse de », 24/11/2026).
        a = acc(l.get("caisse") or l.get("saisi_par") or "—")
        a["depenses"] = round(a["depenses"] + float(l.get("montant") or 0), 3)
        a["nb_depenses"] += 1
    # Une entrée seule suffit à rendre la journée à compter, sans créer un faux paiement client.
    for apport in sans_client:
        a = acc(apport["caisse"])
        a["sans_client"] = round(a.get("sans_client", 0) + apport["montant"], 3)
    out.pop("—", None)
    return out


def caisse_active(act):
    return bool(act) and bool(act.get("sans_client") or act.get("commandes") or act.get("par_mode") or act.get("anciens")
                              or act.get("nb_depenses"))


def resume_activite(act):
    """« 15,000 DT Espèces · 441,000 DT Dette non payée · 2 commande(s) · 3 dépense(s) 2 556,245 DT ». Pure."""
    if not act:
        return "aucune action"
    ordre = ["Espèces", "Chèque", "Traite bancaire LC", "Virement", "Carte de crédit", "Dette non payée"]
    modes = sorted(act.get("par_mode") or {}, key=lambda m: (ordre.index(m) if m in ordre else len(ordre), m))
    bouts = ["%s DT %s" % (CL._fmt_montant(act["par_mode"][m]), m) for m in modes]
    if act.get("sans_client"):
        bouts.append("%s DT sans client" % CL._fmt_montant(act["sans_client"]))
    if act.get("commandes"):
        bouts.append("%s commande(s)" % act["commandes"])
    if act.get("anciens"):
        bouts.append("%s paiement(s) hors des commandes de cette caisse" % act["anciens"])
    if act.get("nb_depenses"):
        bouts.append("%s dépense(s) %s DT" % (act["nb_depenses"], CL._fmt_montant(act.get("depenses"))))
    return " · ".join(bouts) or "aucune action"


def _activite_du_jour(jour, rafraichir=False):
    """L'activité de TOUTES les caisses un jour donné, depuis le même rapport que la page. En cache : une minute pour
    aujourd'hui, dix pour hier, six heures au-delà — et la tâche horaire (calculer_rappels) RECALCULE les jours passés
    à chaque passage (`rafraichir`), si bien que ce cache ne refroidit jamais.
    Avant le 25/11/2026, il durait une heure : la tâche le trouvait encore valide et ne recalculait rien, puis il
    expirait — la grille « État des caisses » et la collecte relisaient alors le rapport des 54 jours (40 s)."""
    from customization_app.rapport_caisse_journaliere import PEUVENT_VOIR_ECONOMIQ
    jour = getdate(jour)
    # Economiq n'apparaît qu'à la direction : deux vues, deux caches. La vue complète, tenue chaude par la tâche de
    # fond, sert aussi à l'employé : sa grille ne montre que SA caisse, et c'est la vue de ses rappels.
    vue = "dir" if frappe.session.user in PEUVENT_VOIR_ECONOMIQ else "std"
    cache = frappe.cache()
    if not rafraichir:
        for v in dict.fromkeys(("dir", vue)):
            act = cache.get_value("caisse_activite|%s|%s" % (v, jour))
            if act is not None:
                return act
    avant = frappe.flags.get("caisse_vue_complete")
    # Vue complète même pour un employé : on filtre ensuite sur SA caisse (rien d'autre ne sort).
    frappe.flags.caisse_vue_complete = True
    try:
        from customization_app import caisse_sans_client

        act = activite_par_caisse(CL.get_data(str(jour), str(jour), employe=""),
                                  caisse_sans_client.apports(jour, jour))
    finally:
        frappe.flags.caisse_vue_complete = avant
    age = date_diff(nowdate(), jour)
    cle = "caisse_activite|%s|%s" % (vue, jour)
    cache.set_value(cle, act, expires_in_sec=60 if age <= 0 else 600 if age == 1 else 6 * 3600)
    # set_value avec expiration n'écrit pas le cache de la requête : un « rien » lu plus tôt dans la même requête
    # masquerait la valeur (constaté : deux grilles de suite, 40 s chacune).
    frappe.local.cache[cache.make_key(cle)] = act
    return act


def etat_de_cellule(jour, aujourdhui, depart, cloture, act):
    """L'état d'une caisse un jour donné. `cloture` = {statut, docstatus} ou None. Tout part de la
    date de départ de la caisse (« from the starting day », 06/10/2026) : avant, rien ne compte,
    même un comptage. Fonction pure."""
    jour, aujourdhui = getdate(jour), getdate(aujourdhui)
    if depart and jour < getdate(depart):
        return ETAT_AVANT
    if cloture:
        return "validee" if cint(cloture.get("docstatus")) == 1 else ETAT_DE_STATUT.get(cloture.get("statut"), "a_collecter")
    if not caisse_active(act):
        return ETAT_VIDE
    return ETAT_A_COMPTER if jour >= aujourdhui else ETAT_NON_COMPTEE


def bornes_etat(fin, departs, jours_max=JOURS_MAX):
    """(début, tronqué) : la plus ancienne date de départ, au plus `jours_max` jours avant `fin`.
    Sans date de départ : la dernière semaine. Fonction pure."""
    fin = getdate(fin)
    dates = sorted(getdate(d) for d in departs if d)
    debut = dates[0] if dates else add_days(fin, -(JOURS_SANS_DEPART - 1))
    if debut > fin:
        debut = fin
    if date_diff(fin, debut) >= jours_max:
        return getdate(add_days(fin, -(jours_max - 1))), True
    return getdate(debut), False


def _etat(fin=None, rafraichir=False):
    """`rafraichir` (tâche horaire seulement) : recalcule l'activité des jours passés au lieu de la lire en cache."""
    fin = getdate(fin or nowdate())
    aujourdhui = getdate(nowdate())
    cfg = config()
    tout_voir = peut_voir_toutes_les_caisses()
    ma_caisse = None if tout_voir else _caisse_de(frappe.session.user)
    # Responsable sous-traitant sans autre droit : sa caisse + celles des sous-traitants (31/10/2026).
    perimetre = set() if tout_voir else perimetre_sous_traitants()
    if not tout_voir and not ma_caisse and not perimetre:
        return {"restreint": True, "jours": [], "caisses": [], "a_regler": [], "compteurs": {}}
    miennes = ({ma_caisse} if ma_caisse else set()) | perimetre
    departs = ([date_depart_pour(c, cfg) for c in miennes] if miennes
               else [cfg.get("date_depart")] + list((cfg.get("departs") or {}).values()))
    debut, tronque = bornes_etat(fin, departs)
    jours = [getdate(add_days(debut, i)) for i in range(date_diff(fin, debut) + 1)]

    filtres = {"date_cloture": ["between", [debut, fin]], "docstatus": ["<", 2], "caisse": ["!=", CL.CAISSE_GLOBALE]}
    if miennes:
        filtres["caisse"] = ["in", sorted(miennes)]
    clotures = {}
    for c in frappe.get_all("Cloture Caisse", filters=filtres, order_by="docstatus asc, creation asc",
                            fields=["name", "caisse", "date_cloture", "statut", "docstatus", "valide_par",
                                    "collecte_par", "especes_remises", "validation_seule"]):
        clotures[(c.caisse, getdate(c.date_cloture))] = c     # la soumise l'emporte (triée après)
    activites = {j: _activite_du_jour(j, rafraichir=rafraichir and date_diff(aujourdhui, j) >= 2) for j in jours}

    # Les clôtures d'une caisse que l'utilisateur ne voit pas (Economiq hors direction) restent cachées.
    from customization_app.rapport_caisse_journaliere import noms_caisses as _noms_visibles
    visibles = set(_noms_visibles())
    noms = {c for c, _j in clotures if c in visibles}
    for act in activites.values():
        noms.update(n for n, a in act.items() if caisse_active(a))
    if miennes:
        noms = set(miennes)
    noms.discard(CL.CAISSE_GLOBALE)
    noms -= caisses_partenaires() | CAISSES_TECHNIQUES   # partenaire, robots : rien à compter (10/11/2026)

    caisses, a_regler = [], []
    compteurs = {"non_comptee": 0, "a_collecter": 0, "a_compter": 0}
    for caisse in sorted(noms):
        depart = date_depart_pour(caisse, cfg)
        cellules = {}
        for j in jours:
            cl = clotures.get((caisse, j))
            act = activites[j].get(caisse)
            etat = etat_de_cellule(j, aujourdhui, depart, cl, act)
            cell = {"etat": etat, "resume": resume_activite(act) if caisse_active(act) and etat != ETAT_AVANT else ""}
            if cl and etat != ETAT_AVANT:
                cell.update({"cloture": cl.name, "statut": cl.statut, "valide_par": cl.valide_par,
                             "collecte_par": cl.collecte_par, "validation_seule": cint(cl.validation_seule),
                             "especes_remises": flt(cl.especes_remises, 3)})
            cellules[str(j)] = cell
            if etat in ETATS_A_REGLER or etat == ETAT_A_COMPTER:
                a_regler.append(dict(cell, caisse=caisse, date=str(j), depart=str(depart) if depart else None))
                compteurs["non_comptee" if etat == ETAT_NON_COMPTEE else
                          "a_compter" if etat == ETAT_A_COMPTER else "a_collecter"] += 1
        if not miennes and all(c["etat"] in (ETAT_AVANT, ETAT_VIDE) for c in cellules.values()):
            continue
        caisses.append({"caisse": caisse, "depart": str(depart) if depart else None, "cellules": cellules,
                        "non_comptees": sum(1 for c in cellules.values() if c["etat"] == ETAT_NON_COMPTEE),
                        "en_attente": sum(1 for c in cellules.values() if c["etat"] in ("a_collecter", "ecart", "justif"))})
    a_regler.sort(key=lambda x: (x["date"], x["caisse"]))
    return {"restreint": not tout_voir, "debut": str(debut), "fin": str(fin), "aujourdhui": str(aujourdhui),
            "tronque": tronque, "date_depart": cfg.get("date_depart"), "jours": [str(j) for j in jours],
            # Les dates de départ propres à une caisse affichée (le message les cite à côté de la générale).
            "departs": {c["caisse"]: c["depart"] for c in caisses
                        if c["depart"] and c["depart"] != cfg.get("date_depart")},
            "ma_caisse": ma_caisse, "mon_depart": (str(date_depart_pour(ma_caisse, cfg) or "") or None) if ma_caisse else None,
            "caisses": caisses, "a_regler": a_regler, "compteurs": compteurs}


# ── Rappel à l'écran : « comptez vos caisses non comptées » (20/11/2026) ─────
#
# Demande : « je vois des utilisateurs qui n'ont pas compté leur caisse, je veux un message intrusif dans leur
# session disant de compter les caisses non comptées ». La règle est celle de la grille « état des caisses »
# (❌ Pas comptée) : un jour PASSÉ, depuis la date de départ de la caisse, où elle a eu la moindre action et
# aucun comptage. Aujourd'hui n'est pas un retard. Chacun n'est rappelé que pour SA caisse. Ne sont jamais
# rappelés : les partenaires et les comptes techniques (rien à compter — la grille les écarte déjà), ni les
# sous-traitants (ils comptent et remettent par période, quand on les voit : leurs jours passés ne sont pas des
# oublis).
#
# POURQUOI UNE TÂCHE DE FOND : la grille relit le rapport de caisse de CHAQUE jour depuis la date de départ
# (0,7 s par jour, 34 s pour 48 jours quand rien n'est en mémoire). L'alerte est demandée par chaque session, à
# chaque ouverture : la calculer là occuperait un serveur pendant une demi-minute par personne, tous ensemble le
# matin. Une tâche (`calculer_rappels`, toutes les heures) fait donc le calcul UNE fois pour toutes les caisses —
# la grille elle-même, vue par la direction — et le range en mémoire ; la session ne fait que lire. Un comptage
# qui naît retire son jour tout de suite, sans recalcul.

CLE_RAPPELS = "caisse_non_comptees_tout"
CLE_VERROU_RAPPELS = "caisse_non_comptees_calcul"
RAPPELS_PERIMES_H = 3            # au-delà, la session redemande un calcul (et sert l'ancien en attendant)


def non_comptees_par_caisse(a_regler, exclues=(), derniers=None) -> dict:
    """{caisse: [{date, resume}]} depuis les lignes « à régler » de la grille : seulement les jours PASSÉS jamais
    comptés, les plus anciens d'abord, sans les caisses écartées. `derniers` {caisse: date du dernier comptage} :
    un jour AVANT le dernier comptage ne se compte plus (on compte dans l'ordre, 25/11/2026) — il n'est plus rappelé
    (la grille le montre toujours à la direction). Fonction pure."""
    par = {}
    for x in sorted(a_regler or [], key=lambda x: x["date"]):
        if (derniers or {}).get(x.get("caisse")) and x["date"] < str(derniers[x["caisse"]]):
            continue
        if x.get("etat") == ETAT_NON_COMPTEE and x.get("caisse") not in exclues:
            par.setdefault(x["caisse"], []).append({"date": x["date"], "resume": x.get("resume") or ""})
    return par


def calculer_rappels():
    """Tâche de fond (toutes les heures) : les jours non comptés de TOUTES les caisses, d'après la grille « état des
    caisses » telle que la direction la voit. Rangé en mémoire pour `mes_caisses_non_comptees`."""
    # La grille ENTIÈRE, et telle que la direction la voit : certaines pièces (Economiq) ne sortent du rapport que
    # pour elle, et font pourtant un jour « non compté » (constaté : Wassim Koubaa, 16/11/2026, une traite). La
    # tâche tourne donc au nom d'un membre actif de la direction ; à défaut, Administrator.
    avant = frappe.session.user
    direction = next((u for u in CL.DIRECTION if frappe.db.get_value("User", u, "enabled")), None)
    frappe.set_user(direction or "Administrator")
    try:
        etat = _etat(rafraichir=True)
    finally:
        frappe.set_user(avant)
    derniers = {c["caisse"]: max((j for j, cell in c["cellules"].items() if cell.get("cloture")), default=None)
                for c in etat.get("caisses") or []}
    par = non_comptees_par_caisse(etat.get("a_regler"), caisses_sous_traitants(), derniers)
    frappe.cache().set_value(CLE_RAPPELS, {"le": str(now_datetime()), "jour": nowdate(), "caisses": par},
                             expires_in_sec=26 * 3600)
    frappe.cache().delete_value(CLE_VERROU_RAPPELS)
    return {"caisses": len(par), "jours": sum(len(v) for v in par.values())}


def _demander_calcul():
    """Lance le calcul en tâche de fond, une seule fois à la fois. Jamais dans la requête de l'utilisateur."""
    cache = frappe.cache()
    if cache.get_value(CLE_VERROU_RAPPELS):
        return
    cache.set_value(CLE_VERROU_RAPPELS, 1, expires_in_sec=600)
    try:
        frappe.enqueue("customization_app.caisse_collecte.calculer_rappels", queue="long",
                       job_id="caisse_rappels_non_comptees", deduplicate=True)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "caisse_collecte : rappel des caisses non comptées")


def rappels_perimes(etat, maintenant, jour) -> bool:
    """Faut-il redemander un calcul ? Rien en mémoire, calcul d'un autre jour, ou trop vieux. Fonction pure."""
    if not etat or etat.get("jour") != str(jour):
        return True
    return (frappe.utils.get_datetime(maintenant) - frappe.utils.get_datetime(etat["le"])).total_seconds() > RAPPELS_PERIMES_H * 3600


@frappe.whitelist()
def mes_caisses_non_comptees():
    """Pour l'alerte qui s'impose à l'écran : les jours où MA caisse n'a pas été comptée.
    -> {caisse, n, jours: [{date, resume}]} ; null pour qui n'a pas de caisse à compter (l'écran ne redemande plus).
    Ne calcule rien : lit ce que la tâche de fond a rangé (et la relance si c'est vide ou trop vieux)."""
    user = frappe.session.user
    if user in ("Guest", "Administrator") or not set(frappe.get_roles(user)) & set(CL.ROLES):
        return None
    caisse = _caisse_de(user)
    if not caisse or caisse in caisses_partenaires() | CAISSES_TECHNIQUES | caisses_sous_traitants():
        return None
    etat = frappe.cache().get_value(CLE_RAPPELS)
    if rappels_perimes(etat, now_datetime(), nowdate()):
        _demander_calcul()
    jours = ((etat or {}).get("caisses") or {}).get(caisse) or []
    return {"caisse": caisse, "n": len(jours), "jours": jours}


def oublier_rappels(doc=None, method=None):
    """Hook de la Clôture Caisse. Un comptage vient de NAÎTRE : son jour sort tout de suite du rappel de sa caisse,
    sans recalcul. Un comptage SUPPRIMÉ : le jour redevient peut-être « non compté » — on redemande le calcul."""
    try:
        cache = frappe.cache()
        if method == "after_insert" and doc is not None:
            etat = cache.get_value(CLE_RAPPELS)
            jours = ((etat or {}).get("caisses") or {}).get(doc.caisse)
            if jours:
                etat["caisses"][doc.caisse] = [j for j in jours if j["date"] != str(getdate(doc.date_cloture))]
                cache.set_value(CLE_RAPPELS, etat, expires_in_sec=26 * 3600)
        else:
            cache.delete_value(CLE_VERROU_RAPPELS)
            _demander_calcul()
    except Exception:
        pass


@frappe.whitelist()
def etat_caisses(date=None):
    """La grille « état des caisses » : chaque caisse, chaque jour depuis la date de départ, jusqu'à
    `date`. Collecteurs / direction : toutes les caisses ; un employé : la sienne."""
    frappe.only_for(CL.ROLES)
    return _etat(date)


# ── Côté collecteur ──────────────────────────────────────────────────────────

def _resume_pointage(c):
    """« il manque 1 chèque (654,000) » ou "" — lu sur la clôture."""
    try:
        from customization_app import caisse_pointage as PP
        return PP.resume(PP.lire(c.get("pointage_pieces"))) if cint(c.get("pointage_ecarts")) else ""
    except Exception:
        return ""


def _dict_cloture(c):
    d = {
        "name": c.name, "caisse": c.caisse, "date": str(c.date_cloture), "statut": c.statut,
        "valide_par": c.valide_par, "valide_par_nom": frappe.utils.get_fullname(c.valide_par) or c.valide_par,
        "compte_le": str(c.compte_le or "")[:16],
        "especes_comptees": flt(c.especes_comptees, 3), "solde_theorique": flt(c.solde_theorique, 3),
        "ecart": flt(c.ecart, 3),
        "especes_remises": flt(c.especes_remises, 3), "fond_conserve": flt(c.fond_conserve, 3),
        "nb_cheques_remis": cint(c.nb_cheques_remis), "nb_traites_remis": cint(c.nb_traites_remis),
        # Les montants des pièces (25/11/2026) : « 455,000 + 955,000 » écrit par l'employé au comptage.
        "montant_cheques_remis": flt(c.get("montant_cheques_remis"), 3), "detail_cheques_remis": c.get("detail_cheques_remis") or "",
        "montant_traites_remis": flt(c.get("montant_traites_remis"), 3), "detail_traites_remis": c.get("detail_traites_remis") or "",
        "total_cheques": flt(c.total_cheques, 3), "photo_remise": c.photo_remise,
        # Pointage des pièces (27/11/2026) : ce que l'employé déclare remettre en face de ce qu'il a encaissé.
        "pointage_pieces": _resume_pointage(c),
        # Les colonnes Currency valent 0 tant que personne n'a saisi : « reçu » n'existe qu'après un passage du collecteur.
        "especes_recues": flt(c.especes_recues, 3) if c.collecte_par else None,
        "nb_cheques_recus": cint(c.nb_cheques_recus), "nb_traites_recus": cint(c.nb_traites_recus),
        "ecart_remise": flt(c.ecart_remise, 3), "tours_ecart": cint(c.tours_ecart),
        "echanges": c.echanges or "", "collecte_par": c.collecte_par, "note": c.note or "",
        "mienne": c.valide_par == frappe.session.user or c.caisse == _caisse_de(frappe.session.user),
        # Les points de contrôle et leurs justifications : le collecteur les LIT avant de confirmer.
        "controles": controles_en_liste(c.controles),
        "justif_contestee": c.statut == STATUT_JUSTIF,
        # Revue des dépenses déjà faite par le collecteur (24/11/2026) : {pièce: {verdict, commentaire, par, le}}.
        "revue": CR.lire_revue(c.get("revue_depenses")),
    }
    d["forcable"] = cint(c.tours_ecart) >= 1 and c.statut == STATUT_A_COLLECTER
    return d


@frappe.whitelist()
def a_collecter(date=None):
    """Les clôtures en attente de collecte (toutes dates ≤ `date`) + les caisses qui ont eu la
    moindre action sans avoir compté, depuis la date de départ."""
    frappe.only_for(CL.ROLES)
    perimetre = perimetre_sous_traitants()
    role = "titulaire" if perimetre else _exiger_collecteur()
    date = getdate(date or nowdate())
    filtres = {"docstatus": 0, "statut": ["in", STATUTS_EN_ATTENTE], "date_cloture": ["<=", date]}
    if perimetre:
        filtres["caisse"] = ["in", sorted(perimetre)]   # Responsable sous-traitant : leurs caisses seulement
    rows = frappe.get_all("Cloture Caisse", filters=filtres, fields=["*"], order_by="date_cloture asc, compte_le asc")
    clotures = [_dict_cloture(frappe._dict(r)) for r in rows]
    for c in clotures:
        # Caisse comptée par le collecteur lui-même (pour un employé absent, ou la sienne) :
        #   - délégué / direction : versée telle quelle dans sa passation ;
        #   - titulaire : validation DIRECTE, sans seconde signature (demande 04/10/2026).
        role_c = role_collecte_pour(c["caisse"])     # titulaire sur la caisse d'un sous-traitant (31/10/2026)
        c["auto_passation"] = c["mienne"] and role_c != "titulaire"
        c["validation_directe"] = c["mienne"] and role_c == "titulaire"
        c["par_delegation"] = role_c != "titulaire"
        c["collectable"] = True
        # Revue des dépenses (24/11/2026) : celles de la caisse, à voir ou contester — sauf sa propre caisse.
        c["depenses"] = [] if c["caisse"] == _caisse_de(frappe.session.user) else CR.depenses_a_revoir(c["caisse"], c["date"])

    # Pas comptées : depuis la date de départ, toute caisse qui a eu la moindre action (dette
    # comprise) sans comptage — les jours passés d'abord (06/10/2026 ; avant : le jour même, espèces seules).
    etat = _etat(date)
    non_comptees = [{"caisse": c["caisse"], "date": c["date"], "resume": c["resume"], "depart": c.get("depart"),
                     "aujourdhui": c["etat"] == ETAT_A_COMPTER}
                    for c in etat["a_regler"] if c["etat"] in (ETAT_NON_COMPTEE, ETAT_A_COMPTER)
                    and (not perimetre or c["caisse"] in perimetre)]
    return {"role": role, "date": str(date), "clotures": clotures, "non_comptees": non_comptees,
            "debut": etat.get("debut"), "date_depart": etat.get("date_depart"), "departs": etat.get("departs") or {},
            "par_delegation": role != "titulaire"}


def _passation_ouverte(delegue):
    nom = frappe.db.get_value("Passation Caisse", {"delegue": delegue, "docstatus": 0,
                                                    "statut": ["in", (PAS_OUVERTE, PAS_A_REMETTRE, PAS_ECART)]})
    if nom:
        return frappe.get_doc("Passation Caisse", nom)
    doc = frappe.get_doc({"doctype": "Passation Caisse", "delegue": delegue,
                          "responsable": config()["responsable"], "statut": PAS_OUVERTE,
                          "date_debut": nowdate()})
    doc.insert(ignore_permissions=True)
    return doc


def _recalculer_passation(p):
    p.total_especes = flt(sum(flt(l.especes) for l in p.clotures), 3)
    p.total_cheques = sum(cint(l.nb_cheques) for l in p.clotures)
    p.total_traites = sum(cint(l.nb_traites) for l in p.clotures)
    p.date_fin = max([getdate(l.date_cloture) for l in p.clotures] or [getdate(nowdate())])


def _verser_dans_passation(cl, delegue):
    p = _passation_ouverte(delegue)
    if p.statut in (PAS_A_REMETTRE, PAS_ECART):
        # Une passation déjà annoncée au titulaire repart « Ouverte » : son total change.
        p.statut = PAS_OUVERTE
        p.echanges = ((p.echanges or "") + "\n" + _ligne_echange(
            "Caisse ajoutée après l'annonce de remise", "%s (%s)" % (cl.caisse, cl.date_cloture))).strip()
    p.append("clotures", {"cloture": cl.name, "caisse": cl.caisse, "date_cloture": cl.date_cloture,
                          "employe": cl.valide_par, "especes": flt(cl.especes_recues, 3),
                          "nb_cheques": cint(cl.nb_cheques_recus), "nb_traites": cint(cl.nb_traites_recus)})
    _recalculer_passation(p)
    p.save(ignore_permissions=True)
    cl.par_delegation = 1
    cl.passation = p.name
    return p


@frappe.whitelist()
def collecter(name, especes_recues, nb_cheques_recus=0, nb_traites_recus=0, commentaire=None, forcer=0, revue=None,
              cheques_recus=None, traites_recus=None):
    """Le responsable (ou un délégué) saisit ce qu'il a REÇU. Identique au
    déclaré -> validée ; différent -> « Écart de remise » renvoyé à l'employé ;
    `forcer` (après au moins un tour d'écart) -> le responsable tranche.
    `cheques_recus` / `traites_recus` (25/11/2026) : les montants reçus, « 455+955 » — le nombre en découle."""
    frappe.only_for(CL.ROLES)
    cl = frappe.get_doc("Cloture Caisse", name)
    role = _exiger_collecteur(cl.caisse)
    if cl.docstatus != 0 or cl.statut not in STATUTS_EN_ATTENTE:
        frappe.throw(_("La clôture {0} n'est pas en attente de collecte ({1}).").format(name, cl.statut))
    bloque = bloque_collecte(cl)
    if bloque:
        frappe.throw(bloque)
    try:
        nb_ch, mt_ch, det_ch = pieces_saisies(cheques_recus, nb_cheques_recus)
        nb_tr, mt_tr, det_tr = pieces_saisies(traites_recus, nb_traites_recus)
    except ValueError as exc:
        frappe.throw(_("« {0} » n'est pas un montant : un montant par pièce, séparés par « + » (ex. 455+955).").format(exc))
    moi = frappe.session.user
    auto = cl.valide_par == moi or cl.caisse == _caisse_de(moi)
    # Revue des dépenses (24/11/2026) : chacune vue ou contestée avant de recevoir l'argent — sauf sa propre caisse.
    if cl.caisse != _caisse_de(moi):
        CR.appliquer_revue(cl, revue, moi)
    if auto and role == "titulaire":
        # Le responsable a compté lui-même (employé absent) : il valide DIRECTEMENT, une seule
        # signature, tracée comme telle — la remise n'a pas de sens, l'argent est déjà chez lui.
        cl.echanges = ((cl.echanges or "") + "\n" + _ligne_echange(
            "✅ %s valide directement (comptée par lui-même, sans seconde signature)" % moi, commentaire)).strip()
        cl.collecte_par = moi
        finaliser(cl, validation_seule=True)
        cl.db_set("collecte_par", moi, update_modified=False)
        cl.db_set("collecte_le", now_datetime(), update_modified=False)
        frappe.db.commit()
        return {"name": cl.name, "statut": cl.statut, "ecart_remise": 0, "validation_directe": True}

    recu = {"especes": flt(especes_recues, 3), "nb_cheques": nb_ch, "nb_traites": nb_tr,
            "montant_cheques": mt_ch, "montant_traites": mt_tr, "detail_cheques": det_ch, "detail_traites": det_tr}
    declare = {"especes": flt(cl.especes_remises, 3), "nb_cheques": cint(cl.nb_cheques_remis),
               "nb_traites": cint(cl.nb_traites_remis),
               "montant_cheques": flt(cl.get("montant_cheques_remis"), 3),
               "montant_traites": flt(cl.get("montant_traites_remis"), 3),
               "detail_cheques": cl.get("detail_cheques_remis") or "", "detail_traites": cl.get("detail_traites_remis") or ""}
    if auto:
        # Sa propre caisse versée dans la passation : rien à confronter, le titulaire tranchera à la remise.
        recu = dict(declare)

    cl.especes_recues = recu["especes"]
    cl.nb_cheques_recus = recu["nb_cheques"]
    cl.nb_traites_recus = recu["nb_traites"]
    cl.montant_cheques_recus, cl.detail_cheques_recus = recu["montant_cheques"], recu["detail_cheques"]
    cl.montant_traites_recus, cl.detail_traites_recus = recu["montant_traites"], recu["detail_traites"]
    cl.ecart_remise = ecart_remise(declare["especes"], recu["especes"])
    cl.collecte_par = moi
    identique = remise_identique(declare, recu)
    if cl.statut == STATUT_JUSTIF:
        cl.echanges = ((cl.echanges or "") + "\n" + _ligne_echange(
            "📋 %s collecte quand même" % moi, "justifications acceptées en l'état")).strip()

    if not identique and not (cint(forcer) and cint(cl.tours_ecart) >= 1):
        cl.statut = STATUT_ECART
        cl.tours_ecart = cint(cl.tours_ecart) + 1
        cl.echanges = ((cl.echanges or "") + "\n" + _ligne_echange(
            "⚠️ %s a reçu %s DT, %s chèque(s), %s traite(s) au lieu de %s DT, %s, %s%s" % (
                moi, CL._fmt_montant(recu["especes"]), recu["nb_cheques"], recu["nb_traites"],
                CL._fmt_montant(declare["especes"]), declare["nb_cheques"], declare["nb_traites"],
                "".join(" — %s reçus %s DT au lieu de %s DT" % (nom, CL._fmt_montant(recu[cle]), CL._fmt_montant(declare[cle]))
                        for cle, nom in (("montant_cheques", "chèques"), ("montant_traites", "traites"))
                        if declare.get(cle) and abs(flt(recu[cle]) - flt(declare[cle])) > 0.0005)),
            commentaire)).strip()
        cl.flags.ignore_permissions = True
        cl.save(ignore_permissions=True)
        _prevenir(cl.valide_par, "Remise contestée — caisse %s du %s : %s a reçu %s DT au lieu de %s" % (
            cl.caisse, cl.date_cloture, moi, CL._fmt_montant(recu["especes"]),
            CL._fmt_montant(declare["especes"])), "Cloture Caisse", cl.name)
        frappe.db.commit()
        return {"name": cl.name, "statut": cl.statut, "ecart_remise": cl.ecart_remise}

    if not identique:
        cl.echanges = ((cl.echanges or "") + "\n" + _ligne_echange(
            "⚖️ %s tranche : écart de remise %s DT retenu" % (moi, CL._fmt_montant(cl.ecart_remise)),
            commentaire)).strip()
    elif commentaire:
        cl.echanges = ((cl.echanges or "") + "\n" + _ligne_echange("✅ %s" % moi, commentaire)).strip()

    if role != "titulaire":
        _verser_dans_passation(cl, moi)
    finaliser(cl)
    frappe.db.commit()
    return {"name": cl.name, "statut": cl.statut, "ecart_remise": cl.ecart_remise,
            "passation": cl.passation}


@frappe.whitelist()
def contester_justifications(name, commentaire):
    """Le collecteur conteste les justifications des points de contrôle (05/10/2026) : la clôture
    passe « Justification contestée », l'employé est prévenu, rouvre son comptage et les corrige
    (retour « À collecter »). Le collecteur garde le dernier mot : collecter = les accepter."""
    frappe.only_for(CL.ROLES)
    cl = frappe.get_doc("Cloture Caisse", name)
    _exiger_collecteur(cl.caisse)
    if cl.docstatus != 0 or cl.statut != STATUT_A_COLLECTER:
        frappe.throw(_("La clôture {0} n'attend pas la collecte ({1}) : rien à contester.").format(name, cl.statut))
    if not (cl.controles or "").strip():
        frappe.throw(_("La clôture {0} n'a aucun point de contrôle justifié.").format(name))
    moi = frappe.session.user
    if cl.valide_par == moi:
        frappe.throw(_("Vous avez compté cette caisse vous-même : rouvrez votre comptage pour corriger."))
    commentaire = " ".join((commentaire or "").split())
    if len(commentaire) < 5:
        frappe.throw(_("Dites à l'employé ce qui ne va pas (commentaire obligatoire)."))
    cl.statut = STATUT_JUSTIF
    cl.echanges = ((cl.echanges or "") + "\n" + _ligne_echange(
        "📋 %s conteste les justifications" % moi, commentaire)).strip()
    cl.flags.ignore_permissions = True
    cl.save(ignore_permissions=True)
    _prevenir(cl.valide_par, "Justifications contestées — caisse %s du %s : %s" % (
        cl.caisse, cl.date_cloture, commentaire[:80]), "Cloture Caisse", cl.name)
    frappe.db.commit()
    return {"name": cl.name, "statut": cl.statut}


@frappe.whitelist()
def repondre_ecart(name, accepter, commentaire=None):
    """L'employé répond à un écart de remise : accepte le chiffre du responsable
    (-> validée, l'écart reste tracé) ou maintient son comptage (-> le
    responsable revalide et tranche)."""
    frappe.only_for(CL.ROLES)
    cl = frappe.get_doc("Cloture Caisse", name)
    if not peut_agir_sur(cl):
        frappe.throw(_("Seul {0} (ou le titulaire de la caisse) peut répondre à cet écart.").format(cl.valide_par))
    if cl.docstatus != 0 or cl.statut != STATUT_ECART:
        frappe.throw(_("La clôture {0} n'est pas en écart de remise.").format(name))
    if cint(accepter):
        cl.echanges = ((cl.echanges or "") + "\n" + _ligne_echange(
            "✅ %s accepte le chiffre du responsable (%s DT, %s chèque(s), %s traite(s))" % (
                frappe.session.user, CL._fmt_montant(cl.especes_recues), cint(cl.nb_cheques_recus),
                cint(cl.nb_traites_recus)), commentaire)).strip()
        # L'écart reste tracé (ecart_remise) ; le fond conservé suit ce qui est réellement parti.
        cl.fond_conserve = fond_conserve(cl.especes_comptees, cl.especes_recues)
        if cl.collecte_par and role_collecte(cl.collecte_par) != "titulaire":
            _verser_dans_passation(cl, cl.collecte_par)
        finaliser(cl)
        frappe.db.commit()
        return {"name": cl.name, "statut": cl.statut}
    cl.statut = STATUT_A_COLLECTER
    cl.echanges = ((cl.echanges or "") + "\n" + _ligne_echange(
        "✋ %s maintient son comptage (%s DT remis)" % (frappe.session.user, CL._fmt_montant(cl.especes_remises)),
        commentaire)).strip()
    cl.flags.ignore_permissions = True
    cl.save(ignore_permissions=True)
    _prevenir(cl.collecte_par, "Caisse %s du %s : %s maintient son comptage — à trancher" % (
        cl.caisse, cl.date_cloture, frappe.session.user), "Cloture Caisse", cl.name)
    frappe.db.commit()
    return {"name": cl.name, "statut": cl.statut}


@frappe.whitelist()
def annuler_comptage(name):
    """L'employé reprend son comptage tant que personne ne l'a touché."""
    frappe.only_for(CL.ROLES)
    cl = frappe.get_doc("Cloture Caisse", name)
    if not peut_agir_sur(cl):
        frappe.throw(_("Seul {0} (ou le titulaire de la caisse) peut annuler ce comptage.").format(cl.valide_par))
    if cl.docstatus != 0 or cl.statut != STATUT_A_COLLECTER or cint(cl.tours_ecart):
        frappe.throw(_("Ce comptage a déjà été traité par le responsable : il ne s'annule plus."))
    CL.retirer_justifications(name)
    frappe.delete_doc("Cloture Caisse", name, ignore_permissions=True, force=True)
    frappe.db.commit()
    return {"supprimee": name}


# ── Passation délégué -> titulaire ───────────────────────────────────────────

def _dict_passation(p):
    return {
        "name": p.name, "delegue": p.delegue, "delegue_nom": frappe.utils.get_fullname(p.delegue) or p.delegue,
        "responsable": p.responsable, "statut": p.statut,
        "date_debut": str(p.date_debut or ""), "date_fin": str(p.date_fin or ""),
        "total_especes": flt(p.total_especes, 3), "total_cheques": cint(p.total_cheques),
        "total_traites": cint(p.total_traites),
        "especes_recues": flt(p.especes_recues, 3) if cint(p.tours_ecart) or p.statut == PAS_VALIDEE else None,
        "nb_cheques_recus": cint(p.nb_cheques_recus), "nb_traites_recus": cint(p.nb_traites_recus),
        "ecart": flt(p.ecart, 3), "tours_ecart": cint(p.tours_ecart), "echanges": p.echanges or "",
        "lignes": [{"cloture": l.cloture, "caisse": l.caisse, "date": str(l.date_cloture),
                    "employe": l.employe, "employe_nom": frappe.utils.get_fullname(l.employe) or l.employe,
                    "especes": flt(l.especes, 3),
                    "nb_cheques": cint(l.nb_cheques), "nb_traites": cint(l.nb_traites)}
                   for l in p.clotures],
        "mienne": p.delegue == frappe.session.user,
        "forcable": cint(p.tours_ecart) >= 1 and p.statut in (PAS_OUVERTE, PAS_A_REMETTRE),
    }


@frappe.whitelist()
def passations():
    """Les passations en cours : celles que je dois remettre (délégué) et celles
    que je dois recevoir (titulaire / direction)."""
    frappe.only_for(CL.ROLES)
    role = role_collecte()
    if not role:
        return {"role": None, "a_remettre": [], "a_recevoir": []}
    rows = frappe.get_all("Passation Caisse", filters={"docstatus": 0}, fields=["name"],
                          order_by="date_debut asc")
    docs = [frappe.get_doc("Passation Caisse", r.name) for r in rows]
    moi = frappe.session.user
    a_remettre = [_dict_passation(p) for p in docs if p.delegue == moi]
    a_recevoir = [_dict_passation(p) for p in docs
                  if p.delegue != moi and role in ("titulaire", "direction")]
    return {"role": role, "a_remettre": a_remettre, "a_recevoir": a_recevoir}


@frappe.whitelist()
def remettre_passation(name, note=None):
    """Le délégué annonce qu'il remet le tout au titulaire."""
    frappe.only_for(CL.ROLES)
    p = frappe.get_doc("Passation Caisse", name)
    if p.delegue != frappe.session.user:
        frappe.throw(_("Seul le délégué {0} peut remettre cette passation.").format(p.delegue))
    if p.docstatus != 0 or p.statut not in (PAS_OUVERTE, PAS_ECART):
        frappe.throw(_("La passation {0} n'est pas remettable ({1}).").format(name, p.statut))
    p.statut = PAS_A_REMETTRE
    p.remise_le = now_datetime()
    if note:
        p.note = ((p.note or "") + "\n" + note.strip()).strip()
    p.flags.ignore_permissions = True
    p.save(ignore_permissions=True)
    for u in set(config()["responsables"]) | {p.responsable} | set(CL.DIRECTION):
        _prevenir(u, "Passation %s : %s remet %s DT, %s chèque(s), %s traite(s)" % (
            p.name, p.delegue, CL._fmt_montant(p.total_especes), cint(p.total_cheques), cint(p.total_traites)),
            "Passation Caisse", p.name)
    frappe.db.commit()
    return _dict_passation(p)


@frappe.whitelist()
def valider_passation(name, especes_recues, nb_cheques_recus=0, nb_traites_recus=0, commentaire=None, forcer=0):
    """Le titulaire (ou la direction) reçoit du délégué. Même boucle que la collecte."""
    frappe.only_for(CL.ROLES)
    role = _exiger_collecteur()
    p = frappe.get_doc("Passation Caisse", name)
    if p.delegue == frappe.session.user:
        frappe.throw(_("Vous ne pouvez pas recevoir votre propre passation."))
    if role not in ("titulaire", "direction"):
        frappe.throw(_("Seul le responsable de collecte (ou la direction) reçoit une passation."))
    if p.docstatus != 0 or p.statut == PAS_VALIDEE:
        frappe.throw(_("La passation {0} n'est pas en attente.").format(name))
    if not p.clotures:
        frappe.throw(_("La passation {0} est vide.").format(name))
    moi = frappe.session.user
    recu = {"especes": flt(especes_recues, 3), "nb_cheques": cint(nb_cheques_recus),
            "nb_traites": cint(nb_traites_recus)}
    declare = {"especes": flt(p.total_especes, 3), "nb_cheques": cint(p.total_cheques),
               "nb_traites": cint(p.total_traites)}
    p.especes_recues, p.nb_cheques_recus, p.nb_traites_recus = recu["especes"], recu["nb_cheques"], recu["nb_traites"]
    p.ecart = ecart_remise(declare["especes"], recu["especes"])
    p.responsable = moi
    identique = remise_identique(declare, recu)
    if not identique and not (cint(forcer) and cint(p.tours_ecart) >= 1):
        p.statut = PAS_ECART
        p.tours_ecart = cint(p.tours_ecart) + 1
        p.echanges = ((p.echanges or "") + "\n" + _ligne_echange(
            "⚠️ %s a reçu %s DT, %s chèque(s), %s traite(s) au lieu de %s DT, %s, %s" % (
                moi, CL._fmt_montant(recu["especes"]), recu["nb_cheques"], recu["nb_traites"],
                CL._fmt_montant(declare["especes"]), declare["nb_cheques"], declare["nb_traites"]),
            commentaire)).strip()
        p.flags.ignore_permissions = True
        p.save(ignore_permissions=True)
        _prevenir(p.delegue, "Passation %s contestée : %s a reçu %s DT au lieu de %s" % (
            p.name, moi, CL._fmt_montant(recu["especes"]), CL._fmt_montant(declare["especes"])),
            "Passation Caisse", p.name)
        frappe.db.commit()
        return _dict_passation(p)
    if not identique:
        p.echanges = ((p.echanges or "") + "\n" + _ligne_echange(
            "⚖️ %s tranche : écart %s DT retenu" % (moi, CL._fmt_montant(p.ecart)), commentaire)).strip()
    elif commentaire:
        p.echanges = ((p.echanges or "") + "\n" + _ligne_echange("✅ %s" % moi, commentaire)).strip()
    _soumettre_passation(p)
    frappe.db.commit()
    return _dict_passation(p)


def _soumettre_passation(p):
    p.statut = PAS_VALIDEE
    p.validee_le = now_datetime()
    if not p.date_fin:
        p.date_fin = nowdate()
    p.flags.collecte_ok = True
    p.flags.ignore_permissions = True
    p.save(ignore_permissions=True)
    p.submit()
    _prevenir(p.delegue, "Passation %s validée par %s%s" % (
        p.name, p.responsable, (" — écart %s DT" % CL._fmt_montant(p.ecart)) if flt(p.ecart) else ""),
        "Passation Caisse", p.name)


@frappe.whitelist()
def repondre_ecart_passation(name, accepter, commentaire=None):
    frappe.only_for(CL.ROLES)
    p = frappe.get_doc("Passation Caisse", name)
    if p.delegue != frappe.session.user:
        frappe.throw(_("Seul le délégué {0} peut répondre à cet écart.").format(p.delegue))
    if p.docstatus != 0 or p.statut != PAS_ECART:
        frappe.throw(_("La passation {0} n'est pas en écart.").format(name))
    if cint(accepter):
        p.echanges = ((p.echanges or "") + "\n" + _ligne_echange(
            "✅ %s accepte le chiffre du responsable (%s DT)" % (frappe.session.user, CL._fmt_montant(p.especes_recues)),
            commentaire)).strip()
        _soumettre_passation(p)
        frappe.db.commit()
        return _dict_passation(p)
    p.statut = PAS_A_REMETTRE
    p.echanges = ((p.echanges or "") + "\n" + _ligne_echange(
        "✋ %s maintient ses totaux (%s DT)" % (frappe.session.user, CL._fmt_montant(p.total_especes)),
        commentaire)).strip()
    p.flags.ignore_permissions = True
    p.save(ignore_permissions=True)
    _prevenir(p.responsable, "Passation %s : %s maintient ses totaux — à trancher" % (p.name, p.delegue),
              "Passation Caisse", p.name)
    frappe.db.commit()
    return _dict_passation(p)


# ── Résumés pour les bandeaux (page caisse, Ma journée) ──────────────────────

@frappe.whitelist()
def contexte(date=None):
    """Ce que la page doit afficher pour l'utilisateur connecté : son rôle de
    collecte, le nombre de caisses à collecter, ses propres clôtures contestées,
    les passations à remettre / à recevoir."""
    frappe.only_for(CL.ROLES)
    return resume(frappe.session.user, date)


def resume(user, date=None):
    role = role_collecte(user)
    perimetre = perimetre_sous_traitants(user)
    if not role and perimetre:
        role = "titulaire"      # Responsable sous-traitant : la collecte de LEURS caisses lui est ouverte
    date = getdate(date or nowdate())
    out = {"role": role, "photo_obligatoire": config()["photo_obligatoire"],
           "responsable": config()["responsable"],
           "a_collecter": 0, "mes_ecarts": [], "passations_a_remettre": 0, "passations_a_recevoir": 0,
           # Bouton « Où est l'argent liquide » (24/11/2026) : exactement ceux qui peuvent ouvrir la page —
           # voir toutes les caisses (argent_liquide.situation) ET un rôle de la page (Accounts / System Manager).
           "argent_liquide": peut_voir_toutes_les_caisses(user)
           and bool({"Accounts Manager", "System Manager"} & set(frappe.get_roles(user)))}
    if role:
        filtres = {"docstatus": 0, "statut": ["in", STATUTS_EN_ATTENTE], "valide_par": ["!=", user],
                   "date_cloture": ["<=", date]}
        if perimetre and not role_collecte(user):
            filtres["caisse"] = ["in", sorted(perimetre)]
        out["a_collecter"] = frappe.db.count("Cloture Caisse", filtres)
        out["a_collecter"] += frappe.db.count("Cloture Caisse", {
            "docstatus": 0, "statut": STATUT_A_COLLECTER, "valide_par": user,
            "date_cloture": ["<=", date]}) if role != "titulaire" else 0
        pas = frappe.get_all("Passation Caisse", filters={"docstatus": 0}, fields=["delegue", "statut"])
        out["passations_a_remettre"] = sum(1 for p in pas if p.delegue == user)
        if role in ("titulaire", "direction"):
            out["passations_a_recevoir"] = sum(1 for p in pas if p.delegue != user)
    out["mes_ecarts"] = [
        {"name": c.name, "caisse": c.caisse, "date": str(c.date_cloture),
         "especes_remises": flt(c.especes_remises, 3), "especes_recues": flt(c.especes_recues, 3),
         "collecte_par": c.collecte_par}
        for c in frappe.get_all("Cloture Caisse",
                                filters={"docstatus": 0, "statut": STATUT_ECART, "valide_par": user},
                                fields=["name", "caisse", "date_cloture", "especes_remises",
                                        "especes_recues", "collecte_par"])]
    ma_caisse = _caisse_de(user)
    out["mes_justifs"] = [
        {"name": c.name, "caisse": c.caisse, "date": str(c.date_cloture)}
        for c in frappe.get_all("Cloture Caisse", filters={"docstatus": 0, "statut": STATUT_JUSTIF},
                                fields=["name", "caisse", "date_cloture", "valide_par"])
        if c.valide_par == user or (ma_caisse and c.caisse == ma_caisse)]
    out["mes_passations_ecart"] = [
        {"name": p.name, "total_especes": flt(p.total_especes, 3), "especes_recues": flt(p.especes_recues, 3)}
        for p in frappe.get_all("Passation Caisse", filters={"docstatus": 0, "statut": PAS_ECART, "delegue": user},
                                fields=["name", "total_especes", "especes_recues"])]
    return out


def plancher_report(date, date_depart):
    """La date à partir de laquelle une clôture peut servir de report pour une
    clôture datée `date` : la date de départ si elle est fixée et atteinte, sinon
    rien (tout l'historique compte). Fonction pure."""
    if not date_depart:
        return None
    if getdate(date) < getdate(date_depart):
        return None
    return getdate(date_depart)
